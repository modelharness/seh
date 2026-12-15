"""Bounded, comment- and formatting-preserving CST byte-span writer for SysML v2.

Applies reviewed SEH proposals to isolated ``work/<destination>/`` copies of
``.sysml`` models by inserting or patching exact source spans from ``parser.py``:
- Never regenerates untouched files, comments, blank lines, or formatting.
- Assigns deterministic UUID5 ``@seh::id`` metadata to newly added elements.
- Re-parses and semantically validates after editing; refuses to publish if any
  syntax error is introduced.
- Preserves a full recoverable ``checkpoint/`` and writes ``state.json`` +
  ``application.json`` + ``semantic-diff.json`` matching SEH's audit contract.
"""
from __future__ import annotations

from pathlib import Path
import re
import shutil
import tempfile
from typing import Any
from uuid import UUID, uuid5

from ...evidence import digest
from ...inspection import InspectionError, hashes, verify_reference
from ...lifecycle import directory, load_state, write_json
from ..base import load_project_config
from .diff import diff_graphs
from .resolver import ResolvedModel, SymbolEntry, project_to_ir, resolve_path

SYSML_NAMESPACE = UUID("8b6b8e30-6a9c-4e11-94c2-119b40f0c3a1")

SUPPORTED_ACTIONS: frozenset[str] = frozenset(
    {
        "add_part",
        "add_action",
        "add_port",
        "add_item",
        "add_attribute",
        "add_allocation",
        "add_flow",
        "add_requirement",
        "add_satisfy",
        "add_state",
        "add_transition",
        "rename_element",
    }
)


def _ident(name: str) -> str:
    """Format a SysML v2 identifier (quote as unrestricted name if needed)."""
    if re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", name):
        return name
    escaped = name.replace("\\", "\\\\").replace("'", "\\'")
    return f"'{escaped}'"


def _format_value(value: Any, unit: str | None = None) -> str:
    if isinstance(value, bool):
        raw = "true" if value else "false"
    elif isinstance(value, (int, float)):
        raw = str(value)
    elif isinstance(value, str):
        escaped = value.replace("\\", "\\\\").replace('"', '\\"')
        raw = f'"{escaped}"'
    else:
        raw = str(value)
    return f"{raw} [{unit}]" if unit else raw


def _line_indent(text: str, offset: int) -> str:
    line_start = text.rfind("\n", 0, offset) + 1
    ws = []
    for ch in text[line_start:offset]:
        if ch in (" ", "\t"):
            ws.append(ch)
        else:
            break
    return "".join(ws)


def _insert_into_block(text: str, sym: SymbolEntry, snippet_lines: list[str]) -> str:
    """Surgically insert formatted lines at the end of ``sym``'s body without touching existing lines."""
    span = sym.node.span
    parent_indent = _line_indent(text, span.start)
    child_indent = parent_indent + "    "
    rendered = "\n".join(f"{child_indent}{line}" if line else "" for line in snippet_lines)

    if span.body_end is not None:
        # Insert cleanly before closing brace `}`
        pos = span.body_end
        prefix = text[:pos]
        suffix = text[pos:]
        # Trim trailing spaces on the closing-brace line so indentation stays crisp
        last_nl = prefix.rfind("\n")
        if last_nl != -1 and prefix[last_nl + 1 :].strip() == "":
            prefix = prefix[: last_nl + 1]
            closing_indent = parent_indent
        else:
            if not prefix.endswith("\n"):
                prefix += "\n"
            closing_indent = parent_indent
        return f"{prefix}{rendered}\n{closing_indent}{suffix}"

    # Semicolon-terminated declaration (`part foo;`) -> expand to `{ ... }` in place!
    end = span.end
    if end > 0 and text[end - 1] == ";":
        prefix = text[: end - 1].rstrip()
        suffix = text[end:]
        return f"{prefix} {{\n{rendered}\n{parent_indent}}}{suffix}"
    raise InspectionError(f"Cannot insert child into '{sym.qualified_name}': unsupported block termination")


def _rename_symbol(text: str, sym: SymbolEntry, new_name: str) -> str:
    """Surgically replace the declared identifier token inside ``sym``'s header span."""
    span = sym.node.span
    header_end = span.body_start if span.body_start is not None else span.end
    header = text[span.start : header_end]
    old_token = _ident(sym.name)
    new_token = _ident(new_name)
    idx = header.find(old_token)
    if idx == -1:
        idx = header.find(sym.name)
        old_token = sym.name
    if idx == -1:
        raise InspectionError(f"Unable to locate identifier '{sym.name}' in header of '{sym.qualified_name}'")
    abs_start = span.start + idx
    abs_end = abs_start + len(old_token)
    return text[:abs_start] + new_token + text[abs_end:]


def _format_attrs_lines(attributes: dict[str, Any] | None, units: dict[str, str] | None = None) -> list[str]:
    lines: list[str] = []
    unit_map = units or {}
    for k, v in (attributes or {}).items():
        if k.startswith("_"):
            continue
        lines.append(f"    attribute {_ident(k)} = {_format_value(v, unit_map.get(k))};")
    return lines


def _render_operation(
    op: dict[str, Any],
    *,
    elem_uid: str,
    resolved: ResolvedModel,
    resolve_ref_id: Any,
) -> tuple[SymbolEntry, list[str], str | None]:
    """Return ``(parent_symbol, snippet_lines, rename_target_name)`` for one bounded operation."""
    action = str(op.get("action", ""))
    if action not in SUPPORTED_ACTIONS:
        raise InspectionError(f"Unsupported SysML v2 operation action: '{action}'")

    if action == "rename_element":
        target_id = resolve_ref_id(op.get("target_id"))
        sym = resolved.symbols.get(target_id)
        if sym is None:
            raise InspectionError(f"Unknown SysML v2 target_id: '{op.get('target_id')}'")
        new_name = str(op.get("name", "")).strip()
        if not new_name:
            raise InspectionError("rename_element requires a non-empty 'name'")
        return sym, [], new_name

    parent_id = resolve_ref_id(op.get("parent_id"))
    parent_sym = resolved.symbols.get(parent_id)
    if parent_sym is None:
        raise InspectionError(f"Unknown SysML v2 parent_id: '{op.get('parent_id')}'")

    if action == "add_part":
        name = str(op["name"]).strip()
        prefix = ""
        if op.get("hardware"):
            prefix += "#hardware "
        if op.get("actor"):
            prefix += "#actor "
        kw = "part def" if op.get("is_definition") else "part"
        type_clause = f" : {op['type_name']}" if op.get("type_name") else ""
        body: list[str] = [f'    @seh::id {{ value = "{elem_uid}"; }}']
        if op.get("doc"):
            body.append(f"    doc /* {op['doc']} */")
        body.extend(_format_attrs_lines(op.get("attributes"), op.get("units")))
        return parent_sym, [f"{prefix}{kw} {_ident(name)}{type_clause} {{", *body, "}"], None

    if action == "add_action":
        name = str(op["name"]).strip()
        if op.get("perform"):
            kw = "perform action"
        elif op.get("is_definition"):
            kw = "action def"
        else:
            kw = "action"
        type_clause = f" : {op['type_name']}" if op.get("type_name") else ""
        body = [f'    @seh::id {{ value = "{elem_uid}"; }}']
        if op.get("doc"):
            body.append(f"    doc /* {op['doc']} */")
        body.extend(_format_attrs_lines(op.get("attributes"), op.get("units")))
        return parent_sym, [f"{kw} {_ident(name)}{type_clause} {{", *body, "}"], None

    if action == "add_port":
        name = str(op["name"]).strip()
        direction = f"{op['direction']} " if op.get("direction") else ""
        conj = "~" if op.get("conjugated") else ""
        type_clause = f" : {conj}{op['type_name']}" if op.get("type_name") else ""
        body = [f'    @seh::id {{ value = "{elem_uid}"; }}']
        return parent_sym, [f"{direction}port {_ident(name)}{type_clause} {{", *body, "}"], None

    if action == "add_item":
        name = str(op["name"]).strip()
        kw = "item def" if op.get("is_definition", True) else "item"
        body = [f'    @seh::id {{ value = "{elem_uid}"; }}']
        if op.get("doc"):
            body.append(f"    doc /* {op['doc']} */")
        return parent_sym, [f"{kw} {_ident(name)} {{", *body, "}"], None

    if action == "add_attribute":
        name = str(op["name"]).strip()
        type_clause = f" : {op['type_name']}" if op.get("type_name") else ""
        val_str = _format_value(op["value"], op.get("unit"))
        return parent_sym, [f"attribute {_ident(name)}{type_clause} = {val_str};"], None

    if action == "add_allocation":
        src_sym = resolved.symbols.get(resolve_ref_id(op.get("source_id")))
        dst_sym = resolved.symbols.get(resolve_ref_id(op.get("target_id")))
        if src_sym is None or dst_sym is None:
            raise InspectionError(f"Unresolved add_allocation endpoints: {op.get('source_id')} -> {op.get('target_id')}")
        return parent_sym, [f"allocate {src_sym.qualified_name} to {dst_sym.qualified_name};"], None

    if action == "add_flow":
        src_sym = resolved.symbols.get(resolve_ref_id(op.get("source_id")))
        dst_sym = resolved.symbols.get(resolve_ref_id(op.get("target_id")))
        if src_sym is None or dst_sym is None:
            raise InspectionError(f"Unresolved add_flow endpoints: {op.get('source_id')} -> {op.get('target_id')}")
        name_part = f" {_ident(str(op['name']))}" if op.get("name") else ""
        of_part = f" of {op['item_type']}" if op.get("item_type") else ""
        return parent_sym, [f"flow{name_part}{of_part} from {src_sym.qualified_name} to {dst_sym.qualified_name};"], None

    if action == "add_requirement":
        name = str(op["name"]).strip()
        short_part = f" <'{op['short_name']}'>" if op.get("short_name") else ""
        body = [f'    @seh::id {{ value = "{elem_uid}"; }}']
        if op.get("doc"):
            body.append(f"    doc /* {op['doc']} */")
        return parent_sym, [f"requirement{short_part} {_ident(name)} {{", *body, "}"], None

    if action == "add_satisfy":
        req_sym = resolved.symbols.get(resolve_ref_id(op.get("requirement_id")))
        tgt_sym = resolved.symbols.get(resolve_ref_id(op.get("target_id")))
        if req_sym is None or tgt_sym is None:
            raise InspectionError(f"Unresolved add_satisfy endpoints: {op.get('requirement_id')} by {op.get('target_id')}")
        return parent_sym, [f"satisfy requirement {req_sym.qualified_name} by {tgt_sym.qualified_name};"], None

    if action == "add_state":
        name = str(op["name"]).strip()
        body = [f'    @seh::id {{ value = "{elem_uid}"; }}']
        return parent_sym, [f"state {_ident(name)} {{", *body, "}"], None

    if action == "add_transition":
        src_sym = resolved.symbols.get(resolve_ref_id(op.get("source_id")))
        dst_sym = resolved.symbols.get(resolve_ref_id(op.get("target_id")))
        if src_sym is None or dst_sym is None:
            raise InspectionError(f"Unresolved add_transition endpoints: {op.get('source_id')} -> {op.get('target_id')}")
        tname = f" {_ident(str(op['name']))}" if op.get("name") else ""
        trig = f" accept {op['trigger']}" if op.get("trigger") else ""
        guard = f" if {op['guard']}" if op.get("guard") else ""
        return parent_sym, [f"transition{tname} first {src_sym.qualified_name}{trig}{guard} then {dst_sym.qualified_name};"], None

    raise InspectionError(f"Unhandled SysML v2 action: '{action}'")


def apply_sysmlv2_proposal(
    root: Path,
    records: dict[str, Any] | None,
    proposal: dict[str, Any],
    destination: str,
    source_workcopy: str | None = None,
    *,
    allow_draft: bool = False,
) -> dict[str, Any]:
    """Apply a bounded SysML v2 proposal into a brand-new isolated workcopy."""
    root = root.resolve()
    status = proposal.get("status", "draft")
    if status != "reviewed" and not (allow_draft and status == "draft"):
        raise InspectionError(f"Proposal status '{status}' cannot be applied (use reviewed status or allow_draft=True)")
    if not proposal.get("id") or not isinstance(proposal.get("operations"), list) or not proposal["operations"]:
        raise InspectionError("SysML v2 proposal must define 'id' and a non-empty 'operations' list")

    target = directory(root, destination)
    if target.exists():
        raise InspectionError(f"Destination workcopy already exists: {target}")

    if source_workcopy:
        folder, state, before_hashes = load_state(root, source_workcopy)
        source_dir = folder / "project"
        entry_rel = str(state["entrypoint"])
        origin = f"workcopy:{source_workcopy}"
    else:
        cfg = load_project_config(root, require_reference=True)
        entry_path, before_hashes = verify_reference(root, cfg.raw["reference_model"])
        source_dir = entry_path.parent
        entry_rel = entry_path.name
        origin = "reference"

    base_digest = digest(before_hashes)
    if proposal.get("base_digest") and proposal["base_digest"] != base_digest:
        raise InspectionError(
            f"Stale proposal base_digest: expected {base_digest}, got {proposal['base_digest']}"
        )

    before_resolved = resolve_path(source_dir / entry_rel if (source_dir / entry_rel).is_file() else source_dir)
    before_graph = project_to_ir(before_resolved, model_digest=base_digest)

    with tempfile.TemporaryDirectory(prefix=".seh-sysml-stage-", dir=target.parent) as tmp:
        stage = Path(tmp) / "bundle"
        stage.mkdir()
        checkpoint_dir = stage / "checkpoint"
        project_dir = stage / "project"
        shutil.copytree(source_dir, checkpoint_dir)
        shutil.copytree(source_dir, project_dir)
        if hashes(checkpoint_dir) != before_hashes or hashes(project_dir) != before_hashes:
            raise InspectionError("Source .sysml files changed during staging")

        entry_file = project_dir / entry_rel
        op_created: dict[str, str] = {}
        outcomes: list[dict[str, Any]] = []

        def resolve_ref_id(raw: Any) -> str:
            val = str(raw or "")
            if val.startswith("@"):
                ref_op = val[1:]
                if ref_op not in op_created:
                    raise InspectionError(f"Unresolved operation reference '{val}'")
                return op_created[ref_op]
            return val

        for idx, op in enumerate(proposal["operations"], start=1):
            op_id = str(op.get("id") or f"OP-{idx:02d}")
            action = str(op.get("action", ""))
            # Re-parse current project state before each operation so byte spans stay exact!
            current_resolved = resolve_path(entry_file if entry_file.is_file() else project_dir)
            elem_uid = str(uuid5(SYSML_NAMESPACE, f"{proposal['id']}:{op_id}:{base_digest}"))

            target_sym, snippet_lines, rename_to = _render_operation(
                op,
                elem_uid=elem_uid,
                resolved=current_resolved,
                resolve_ref_id=resolve_ref_id,
            )

            rel_file = target_sym.node.span.file
            file_path = project_dir / rel_file
            original_text = file_path.read_text(encoding="utf-8")

            if rename_to is not None:
                updated_text = _rename_symbol(original_text, target_sym, rename_to)
                file_path.write_text(updated_text, encoding="utf-8")
                # Propagate qualified/dotted references across staged .sysml files (safe refactor!)
                old_qname = target_sym.qualified_name
                new_qname = f"{target_sym.scope}::{rename_to}" if target_sym.scope else rename_to
                ref_pairs: list[tuple[str, str]] = [(old_qname, new_qname)]
                if target_sym.parent_id and target_sym.parent_id in current_resolved.symbols:
                    p_name = current_resolved.symbols[target_sym.parent_id].name
                    ref_pairs.append((f"{p_name}.{target_sym.name}", f"{p_name}.{rename_to}"))
                for sysml_file in sorted(project_dir.rglob("*.sysml")):
                    body_txt = sysml_file.read_text(encoding="utf-8")
                    patched = body_txt
                    for old_ref, new_ref in ref_pairs:
                        patched = re.sub(rf"(?<![A-Za-z0-9_]){re.escape(old_ref)}(?![A-Za-z0-9_])", new_ref, patched)
                    if patched != body_txt:
                        sysml_file.write_text(patched, encoding="utf-8")
                result_id = target_sym.id
            else:
                updated_text = _insert_into_block(original_text, target_sym, snippet_lines)
                file_path.write_text(updated_text, encoding="utf-8")
                result_id = elem_uid
            op_created[op_id] = result_id
            outcomes.append(
                {
                    "operation": op_id,
                    "action": action,
                    "id": result_id,
                    "file": rel_file,
                    "name": op.get("name", ""),
                }
            )

        # Verify post-edit parse & semantic integrity before publishing!
        after_resolved = resolve_path(entry_file if entry_file.is_file() else project_dir)
        if after_resolved.syntax_diagnostics:
            first = after_resolved.syntax_diagnostics[0]
            raise InspectionError(
                f"Edited SysML v2 failed post-write syntax check at {first.file}:{first.line}:{first.col}: {first.message}"
            )
        after_hashes = hashes(project_dir)
        after_digest = digest(after_hashes)
        after_graph = project_to_ir(after_resolved, model_digest=after_digest)
        sem_diff = diff_graphs(before_graph, after_graph, source_workcopy or "reference", destination)

        receipt: dict[str, Any] = {
            "schema_version": 1,
            "backend": "sysmlv2",
            "proposal_id": proposal["id"],
            "workcopy": destination,
            "origin": origin,
            "base_digest": base_digest,
            "after_digest": after_digest,
            "checkpoint_hashes": before_hashes,
            "after_hashes": after_hashes,
            "outcomes": outcomes,
            "diff_summary": sem_diff["summary"],
            "semantic_diagnostics": [d.to_dict() for d in after_resolved.semantic_diagnostics],
        }

        write_json(
            stage / "state.json",
            {
                "schema_version": 1,
                "backend": "sysmlv2",
                "entrypoint": entry_rel,
                "hashes": after_hashes,
                "origin": f"proposal:{proposal['id']}",
            },
        )
        write_json(stage / "application.json", receipt)
        write_json(stage / "proposal.json", proposal)
        write_json(stage / "semantic-diff.json", sem_diff)
        if records is not None:
            write_json(stage / "evidence.json", records)

        if hashes(source_dir) != before_hashes:
            raise InspectionError("Source .sysml files changed during application; result not published")
        stage.rename(target)

    return receipt
