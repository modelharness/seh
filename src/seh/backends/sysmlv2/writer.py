"""Bounded, comment- and formatting-preserving CST byte-span writer for SysML v2.

Enforces the exact same proposal integrity contract across CLI, ``run-workflow``,
``apply-change``, and ``compare-alternatives``:
- Requires explicit ``base_digest`` and (in audited mode) validated ``records``,
  matching ``evidence_digest``, ``requirement_ids``, ``operation_requirements``,
  and declared ``affected_ids`` + requirement-to-model trace links.
- Supports an explicit ``standalone=True`` mode (distinctly labeled
  ``"standalone_unlinked"`` in receipts) when editing without evidence records,
  still requiring explicit ``base_digest``, valid operation schemas, unique
  operation IDs, and verified targets.
- Replaces global text substitutions with token-exact edits at resolved
  declaration (``name_span``) and reference (``RefOccurrence``) spans, preserving
  comments, strings, shadowed identifiers, CRLF/LF endings, and unrelated bytes.
- Persists stable ``@seh::id`` on name-derived symbols during ``rename_element``
  (or refuses if identity cannot be preserved).
- Compares pre/post diagnostics by identity and severity; rejects any newly
  introduced error (``SYS-001``, ``SYS-002``, ``SYS-006``, ``SYS-008``, etc.),
  unexpected deletions, or outcomes that fail to resolve on reload.
"""
from __future__ import annotations

from collections import defaultdict
from pathlib import Path
import re
import shutil
import tempfile
from typing import Any
from uuid import UUID, uuid5

from ...evidence import digest, operation_requirements, validate_records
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
        "set_attribute",
        "add_allocation",
        "add_flow",
        "add_requirement",
        "add_satisfy",
        "add_state",
        "add_transition",
        "rename_element",
    }
)

_REQUIRED_FIELDS: dict[str, tuple[str, ...]] = {
    "add_part": ("parent_id", "name"),
    "add_action": ("parent_id", "name"),
    "add_port": ("parent_id", "name"),
    "add_item": ("parent_id", "name"),
    "add_attribute": ("parent_id", "name", "value"),
    "set_attribute": ("target_id", "attribute", "expected_prior_value", "new_value"),
    "add_allocation": ("parent_id", "source_id", "target_id"),
    "add_flow": ("parent_id", "source_id", "target_id"),
    "add_requirement": ("parent_id", "name"),
    "add_satisfy": ("parent_id", "requirement_id", "target_id"),
    "add_state": ("parent_id", "name"),
    "add_transition": ("parent_id", "source_id", "target_id"),
    "rename_element": ("target_id", "name"),
}

_ELEMENT_CREATING_ACTIONS: frozenset[str] = frozenset(
    {"add_part", "add_action", "add_port", "add_item", "add_requirement", "add_state"}
)


def _ident(name: str) -> str:
    """Format a SysML v2 identifier (quote as unrestricted name if needed)."""
    if re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", name):
        return name
    escaped = name.replace("\\", "\\\\").replace("'", "\\'")
    return f"'{escaped}'"


def _newline_style(text: str) -> str:
    return "\r\n" if "\r\n" in text else "\n"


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
    """Surgically insert formatted lines at the end of ``sym``'s body preserving line endings and existing lines."""
    nl = _newline_style(text)
    span = sym.node.span
    parent_indent = _line_indent(text, span.start)
    child_indent = parent_indent + "    "
    rendered = nl.join(f"{child_indent}{line}" if line else "" for line in snippet_lines)

    if span.body_end is not None:
        pos = span.body_end
        prefix = text[:pos]
        suffix = text[pos:]
        last_nl = prefix.rfind("\n")
        if last_nl != -1 and prefix[last_nl + 1 :].strip() == "":
            prefix = prefix[: last_nl + 1]
        elif not prefix.endswith("\n"):
            prefix += nl
        return f"{prefix}{rendered}{nl}{parent_indent}{suffix}"

    end = span.end
    if end > 0 and text[end - 1] == ";":
        prefix = text[: end - 1].rstrip(" \t")
        suffix = text[end:]
        return f"{prefix} {{{nl}{rendered}{nl}{parent_indent}}}{suffix}"
    raise InspectionError(f"Cannot insert child into '{sym.qualified_name}': unsupported block termination")


def _persist_explicit_id_edit(text: str, sym: SymbolEntry) -> str:
    """Persist ``@seh::id { value = "<sym.id>"; }`` inside ``sym`` so its identity survives rename."""
    escaped = sym.id.replace("\\", "\\\\").replace('"', '\\"')
    return _insert_into_block(text, sym, [f'@seh::id {{ value = "{escaped}"; }}'])


def _apply_span_replacements(text: str, edits: list[tuple[int, int, str]]) -> str:
    """Apply non-overlapping ``(start, end, replacement)`` edits in reverse offset order."""
    ordered = sorted(edits, key=lambda item: (item[0], item[1]), reverse=True)
    last_start: int | None = None
    out = text
    for start, end, repl in ordered:
        if last_start is not None and end > last_start:
            raise InspectionError(f"Overlapping token edit spans: [{start}:{end}] overlaps [{last_start}:...]")
        out = out[:start] + repl + out[end:]
        last_start = start
    return out


def _format_attrs_lines(attributes: dict[str, Any] | None, units: dict[str, str] | None = None) -> list[str]:
    lines: list[str] = []
    unit_map = units or {}
    for k, v in (attributes or {}).items():
        if k.startswith("_"):
            continue
        lines.append(f"    attribute {_ident(k)} = {_format_value(v, unit_map.get(k))};")
    return lines


def validate_sysmlv2_proposal(
    proposal: dict[str, Any],
    records: dict[str, Any] | None,
    context: dict[str, Any],
    *,
    standalone: bool = False,
) -> dict[str, Any]:
    """Validate a SysML v2 proposal against the strict SEH engineering contract.

    Shared by ``evidence.validate_proposal``, ``workflow.run``,
    ``changes.apply_change``, ``alternatives.compare_alternatives``, and
    ``apply_sysmlv2_proposal``.
    """
    errors: list[str] = []

    if not isinstance(proposal, dict):
        return {"passed": False, "errors": ["Proposal must be a JSON object"]}
    if proposal.get("schema_version") != 1:
        errors.append("Proposal schema_version must be 1")
    if not isinstance(proposal.get("id"), str) or not proposal["id"].strip():
        errors.append("Proposal must define a non-empty string 'id'")
    status = proposal.get("status")
    if status not in ("draft", "reviewed"):
        errors.append(f"Proposal status must be 'draft' or 'reviewed', got {status!r}")

    base_digest = proposal.get("base_digest")
    if not isinstance(base_digest, str) or not base_digest.strip():
        errors.append("Proposal missing required 'base_digest'")
    elif base_digest != context.get("base_digest"):
        errors.append("Stale proposal: model base digest differs")

    ops = proposal.get("operations")
    if not isinstance(ops, list) or not ops:
        errors.append("Proposal must define a non-empty 'operations' list")
        ops = []

    # Audited mode enforces full evidence digest, requirement scope, affected_ids, and trace links!
    bindings: dict[str, list[str]] = {}
    affected_set: set[str] = set()
    if not standalone:
        if records is None:
            errors.append("Audited proposal requires evidence records (or explicitly select standalone mode)")
        else:
            rec_check = validate_records(records, context)
            errors.extend(rec_check["errors"])
            ev_digest = proposal.get("evidence_digest")
            if not isinstance(ev_digest, str) or not ev_digest.strip():
                errors.append("Proposal missing required 'evidence_digest'")
            elif ev_digest != digest(records):
                errors.append("Stale proposal: evidence digest differs")

            req_ids = proposal.get("requirement_ids")
            if not isinstance(req_ids, list) or not req_ids:
                errors.append("Audited proposal must declare non-empty 'requirement_ids'")
            else:
                req_map = {row["id"]: row for row in records.get("requirements", [])}
                for rid in req_ids:
                    if rid not in req_map or req_map[rid].get("status") == "rejected":
                        errors.append(f"Unknown or rejected requirement: {rid}")
                if ops:
                    bindings = operation_requirements(proposal)
                    op_id_set = {str(op.get("id", "")) for op in ops if op.get("id")}
                    covered = {rid for ids in bindings.values() for rid in ids}
                    if set(bindings) != op_id_set or covered != set(req_ids):
                        errors.append(
                            "operation_requirements must map every operation and cover exactly the proposal requirements"
                        )

            affected = proposal.get("affected_ids")
            if not isinstance(affected, list) or not affected:
                errors.append("Audited proposal must declare non-empty 'affected_ids'")
            else:
                affected_set = set(affected)
                for aid in affected:
                    if aid not in context["nodes"]:
                        errors.append(f"Dangling affected model ID: {aid}")

    # Validate each operation schema, unique op IDs, and explicit @OP references
    seen_op_ids: set[str] = set()
    created_virtual: set[str] = set()
    nodes = context.get("nodes", {})

    for idx, op in enumerate(ops, start=1):
        if not isinstance(op, dict):
            errors.append(f"Operation #{idx} must be a JSON object")
            continue
        op_id = op.get("id")
        if not isinstance(op_id, str) or not op_id.strip():
            errors.append(f"Operation #{idx} missing required string 'id'")
            op_id = f"<op-{idx}>"
        elif op_id in seen_op_ids:
            errors.append(f"Duplicate operation ID: {op_id}")
        else:
            seen_op_ids.add(op_id)

        action = op.get("action")
        if not isinstance(action, str) or action not in SUPPORTED_ACTIONS:
            errors.append(f"{op_id}: unsupported SysML v2 action {action!r}")
            continue

        for req_field in _REQUIRED_FIELDS[action]:
            val = op.get(req_field)
            if val is None or (isinstance(val, str) and not val.strip()):
                errors.append(f"{op_id}: missing required field '{req_field}' for {action}")

        # Verify all *_id references resolve explicitly (no list-order guessing!)
        for field_name, val in op.items():
            if not field_name.endswith("_id") or not isinstance(val, str):
                continue
            if val.startswith("@"):
                ref_op = val[1:]
                if ref_op not in created_virtual:
                    errors.append(f"{op_id}: unknown or forward operation reference '{val}'")
                continue
            if val not in nodes:
                errors.append(f"{op_id}: unknown target ID '{val}' in '{field_name}'")
                continue
            if not standalone:
                if val not in affected_set:
                    errors.append(f"{op_id}: target missing from affected_ids: {val}")
                if records is not None:
                    for rid in bindings.get(op_id, []):
                        if not any(
                            lk["record_id"] == rid and lk["model_id"] == val and lk["status"] != "rejected"
                            for lk in records.get("links", [])
                        ):
                            errors.append(
                                f"{op_id}: target lacks explicit requirement-to-model link: {val} for {rid}"
                            )

        if action == "set_attribute":
            if "expected_prior_value" not in op:
                errors.append(f"{op_id}: set_attribute requires explicit 'expected_prior_value'")
            if "new_value" not in op:
                errors.append(f"{op_id}: set_attribute requires explicit 'new_value'")
        elif action == "rename_element":
            tid = op.get("target_id")
            if isinstance(tid, str) and tid in nodes:
                node_info = nodes[tid]
                if not node_info.get("has_explicit_id") and op.get("preserve_identity") is False:
                    errors.append(
                        f"{op_id}: refusing rename of name-derived element '{tid}' with preserve_identity=False"
                    )

        created_virtual.add(op_id)

    return {
        "passed": not errors,
        "errors": sorted(set(errors)),
        "backend": "sysmlv2",
        "mode": "standalone_unlinked" if standalone else "audited_engineering",
        "operations_count": len(ops),
        "base_digest": context.get("base_digest"),
        "evidence_digest": digest(records) if records is not None else None,
        "proposal_digest": digest(proposal),
    }


def _render_operation(
    op: dict[str, Any],
    *,
    elem_uid: str,
    resolved: ResolvedModel,
    resolve_ref_id: Any,
) -> tuple[SymbolEntry, list[str], str | None]:
    """Return ``(target_symbol, snippet_lines, rename_target_name)`` for one bounded operation."""
    action = str(op.get("action", ""))
    if action not in SUPPORTED_ACTIONS:
        raise InspectionError(f"Unsupported SysML v2 operation action: '{action}'")

    if action == "set_attribute":
        target_id = resolve_ref_id(op.get("target_id"))
        sym = resolved.symbols.get(target_id)
        if sym is None:
            raise InspectionError(f"Unknown SysML v2 target_id for set_attribute: '{op.get('target_id')}'")
        return sym, [], None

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


def _error_keys(resolved: ResolvedModel) -> set[tuple[str, str, str]]:
    keys: set[tuple[str, str, str]] = set()
    for syn in resolved.syntax_diagnostics:
        keys.add(("SYS-001", f"{syn.file}:{syn.line}:{syn.col}", syn.message))
    for sem in resolved.semantic_diagnostics:
        if sem.severity == "error":
            keys.add((sem.code, sem.element_id, sem.message))
    return keys


def _perform_token_exact_rename(
    project_dir: Path,
    resolved: ResolvedModel,
    target_sym: SymbolEntry,
    new_name: str,
    *,
    preserve_identity: bool = True,
) -> None:
    """Rename ``target_sym`` using exact declaration ``name_span`` and resolved ``RefOccurrence`` spans.

    - Never performs global regex substitution (comments, strings, and shadowed
      identifiers in other packages remain byte-for-byte untouched).
    - Preserves ``\\r\\n`` vs ``\\n`` line endings byte-for-byte.
    - If ``target_sym`` or any of its descendants has a name-derived ID,
      persists its stable ``@seh::id`` inside the declaration first (or refuses
      when ``preserve_identity=False``) so no element identity is lost on rename.
    """
    if target_sym.node.name_span is None:
        raise InspectionError(f"Cannot rename '{target_sym.qualified_name}': declaration has no name token span")

    # Step A: Persist stable @seh::id on target_sym and any name-derived descendants (deepest first!)
    prefix_q = target_sym.qualified_name + "::"
    needs_id_ids = [
        sym.id
        for sym in resolved.symbols.values()
        if not sym.has_explicit_id
        and (sym.id == target_sym.id or sym.qualified_name.startswith(prefix_q))
    ]
    if needs_id_ids:
        if not preserve_identity:
            raise InspectionError(
                f"Refusing rename of '{target_sym.id}': name-derived identities would change ({', '.join(needs_id_ids)})."
            )
        # Persist from deepest child up to target_sym, re-resolving after each insertion so spans stay exact.
        ordered_ids = sorted(needs_id_ids, key=lambda sid: resolved.symbols[sid].qualified_name.count("::"), reverse=True)
        for sid in ordered_ids:
            cur_sym = resolved.symbols.get(sid)
            if cur_sym is None or cur_sym.has_explicit_id:
                continue
            fpath = project_dir / cur_sym.node.span.file
            raw_text = fpath.read_bytes().decode("utf-8")
            persisted = _persist_explicit_id_edit(raw_text, cur_sym)
            fpath.write_bytes(persisted.encode("utf-8"))
            resolved = resolve_path(project_dir)

        refreshed = resolved.symbols.get(target_sym.id)
        if refreshed is None or refreshed.node.name_span is None:
            raise InspectionError(f"Failed to preserve identity for '{target_sym.id}' during rename")
        target_sym = refreshed

    new_token = _ident(new_name)
    edits_by_file: dict[str, list[tuple[int, int, str]]] = defaultdict(list)

    # Declaration identifier token
    assert target_sym.node.name_span is not None
    decl_sp = target_sym.node.name_span
    edits_by_file[decl_sp.file].append((decl_sp.start, decl_sp.end, new_token))

    # Every resolved reference segment pointing at target_sym.id across ALL project files
    seen_spans: set[tuple[str, int, int]] = {(decl_sp.file, decl_sp.start, decl_sp.end)}
    for ref in resolved.references:
        if ref.target_id != target_sym.id or ref.is_short_name:
            continue
        key = (ref.file, ref.start, ref.end)
        if key in seen_spans:
            continue
        seen_spans.add(key)
        edits_by_file[ref.file].append((ref.start, ref.end, new_token))

    for rel_file, edits in sorted(edits_by_file.items()):
        fpath = project_dir / rel_file
        raw = fpath.read_bytes().decode("utf-8")
        fpath.write_bytes(_apply_span_replacements(raw, edits).encode("utf-8"))


def _perform_set_attribute(
    project_dir: Path,
    target_sym: SymbolEntry,
    *,
    attr_name: str,
    expected_prior_value: Any,
    expected_unit: str | None,
    new_value: Any,
    new_unit: str | None,
) -> None:
    """Surgically update one numeric/typed attribute node after verifying prior value and unit."""
    attr_nodes = [
        child
        for child in target_sym.node.children
        if child.kind == "attribute" and not child.is_definition and child.name == attr_name
    ]
    if not attr_nodes:
        raise InspectionError(
            f"Attribute '{attr_name}' not found on SysML v2 element '{target_sym.id}' ({target_sym.qualified_name})"
        )
    if len(attr_nodes) > 1:
        raise InspectionError(
            f"Ambiguous attribute '{attr_name}' declared {len(attr_nodes)} times on '{target_sym.id}'"
        )
    anode = attr_nodes[0]
    if anode.value != expected_prior_value:
        raise InspectionError(
            f"Prior value mismatch on '{target_sym.id}.{attr_name}': "
            f"expected {expected_prior_value!r}, found {anode.value!r}"
        )
    if expected_unit is not None and anode.unit != expected_unit:
        raise InspectionError(
            f"Prior unit mismatch on '{target_sym.id}.{attr_name}': "
            f"expected {expected_unit!r}, found {anode.unit!r}"
        )
    effective_unit = new_unit if new_unit is not None else anode.unit
    type_clause = f" : {anode.typed_by[0]}" if anode.typed_by else ""
    replacement = f"attribute {_ident(attr_name)}{type_clause} = {_format_value(new_value, effective_unit)};"

    fpath = project_dir / anode.span.file
    raw = fpath.read_bytes().decode("utf-8")
    patched = _apply_span_replacements(raw, [(anode.span.start, anode.span.end, replacement)])
    fpath.write_bytes(patched.encode("utf-8"))


def apply_sysmlv2_proposal(
    root: Path,
    records: dict[str, Any] | None,
    proposal: dict[str, Any],
    destination: str,
    source_workcopy: str | None = None,
    *,
    allow_draft: bool = False,
    standalone: bool = False,
) -> dict[str, Any]:
    """Apply a validated, bounded SysML v2 proposal into a brand-new isolated workcopy."""
    root = root.resolve()
    status = proposal.get("status", "draft")
    if status != "reviewed" and not (allow_draft and status == "draft"):
        raise InspectionError(f"Proposal status '{status}' cannot be applied (use reviewed status or allow_draft=True)")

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
    before_resolved = resolve_path(source_dir)
    before_graph = project_to_ir(before_resolved, model_digest=base_digest)
    before_errors = _error_keys(before_resolved)

    # Build strict validation context from the verified source
    val_context = {
        "base_digest": base_digest,
        "backend": "sysmlv2",
        "nodes": {
            sym.id: {
                "id": sym.id,
                "name": sym.name,
                "type": f"sysml:{sym.kind}{'_def' if sym.is_definition else ''}",
                "resource": sym.node.span.file,
                "qualified_name": sym.qualified_name,
                "has_explicit_id": sym.has_explicit_id,
            }
            for sym in before_resolved.symbols.values()
        },
        "edges": [],
        "unresolved_references": [],
    }
    check = validate_sysmlv2_proposal(proposal, records, val_context, standalone=standalone)
    if not check["passed"]:
        raise InspectionError("; ".join(check["errors"]))

    from ..base import load_federated_bundle, verify_frozen_bundle, verify_proposal_federation

    frozen_bundle = load_federated_bundle(root, workcopy=source_workcopy, records=records)
    fed_check = verify_proposal_federation(
        root, proposal, workcopy=source_workcopy, records=records, bundle=frozen_bundle
    )
    if not fed_check["passed"]:
        raise InspectionError("; ".join(fed_check["errors"]))

    with tempfile.TemporaryDirectory(prefix=".seh-sysml-stage-", dir=target.parent) as tmp:
        stage = Path(tmp) / "bundle"
        stage.mkdir()
        checkpoint_dir = stage / "checkpoint"
        project_dir = stage / "project"
        shutil.copytree(source_dir, checkpoint_dir)
        shutil.copytree(source_dir, project_dir)
        if hashes(checkpoint_dir) != before_hashes or hashes(project_dir) != before_hashes:
            raise InspectionError("Source .sysml files changed during staging")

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

        for op in proposal["operations"]:
            op_id = str(op["id"])
            action = str(op["action"])
            current_resolved = resolve_path(project_dir)
            elem_uid = str(uuid5(SYSML_NAMESPACE, f"{proposal['id']}:{op_id}:{base_digest}"))

            target_sym, snippet_lines, rename_to = _render_operation(
                op,
                elem_uid=elem_uid,
                resolved=current_resolved,
                resolve_ref_id=resolve_ref_id,
            )

            rel_file = target_sym.node.span.file
            if action == "set_attribute":
                _perform_set_attribute(
                    project_dir,
                    target_sym,
                    attr_name=str(op["attribute"]),
                    expected_prior_value=op["expected_prior_value"],
                    expected_unit=op.get("expected_unit"),
                    new_value=op["new_value"],
                    new_unit=op.get("unit"),
                )
                result_id = target_sym.id
            elif rename_to is not None:
                _perform_token_exact_rename(
                    project_dir,
                    current_resolved,
                    target_sym,
                    rename_to,
                    preserve_identity=bool(op.get("preserve_identity", True)),
                )
                result_id = target_sym.id
            else:
                file_path = project_dir / rel_file
                original_text = file_path.read_bytes().decode("utf-8")
                updated_text = _insert_into_block(original_text, target_sym, snippet_lines)
                file_path.write_bytes(updated_text.encode("utf-8"))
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

        # Post-write reload, diagnostic regression gate, and outcome resolution verification!
        after_resolved = resolve_path(project_dir)
        after_errors = _error_keys(after_resolved)
        introduced_errors = sorted(after_errors - before_errors)
        if introduced_errors:
            formatted = "; ".join(f"{code} ({loc}): {msg}" for code, loc, msg in introduced_errors[:5])
            raise InspectionError(f"Proposal introduced {len(introduced_errors)} SysML v2 error(s): {formatted}")

        # Verify every created/renamed element outcome resolves cleanly on reload!
        for outcome in outcomes:
            act = outcome["action"]
            oid = outcome["id"]
            if act in _ELEMENT_CREATING_ACTIONS or act in ("rename_element", "set_attribute"):
                if oid not in after_resolved.symbols:
                    raise InspectionError(
                        f"Outcome '{outcome['operation']}' ({act}) element ID '{oid}' did not resolve on reload"
                    )
        for op in proposal["operations"]:
            if op.get("action") == "set_attribute":
                tid = str(op["target_id"])
                aname = str(op["attribute"])
                reloaded_sym = after_resolved.symbols.get(tid)
                if reloaded_sym is None or reloaded_sym.attributes.get(aname) != op["new_value"]:
                    raise InspectionError(
                        f"set_attribute reload check failed on '{tid}.{aname}': expected {op['new_value']!r}"
                    )
                expected_new_unit = op.get("unit") if op.get("unit") is not None else op.get("expected_unit")
                if expected_new_unit is not None and reloaded_sym.units.get(aname) != expected_new_unit:
                    raise InspectionError(
                        f"set_attribute unit reload check failed on '{tid}.{aname}': "
                        f"expected unit {expected_new_unit!r}, got {reloaded_sym.units.get(aname)!r}"
                    )

        after_hashes = hashes(project_dir)
        after_digest = digest(after_hashes)
        after_graph = project_to_ir(after_resolved, model_digest=after_digest)
        sem_diff = diff_graphs(before_graph, after_graph, source_workcopy or "reference", destination)

        if sem_diff["summary"]["removed_elements"] > 0:
            removed_ids = [e["id"] for e in sem_diff["removed_elements"]]
            raise InspectionError(
                f"Unexpected element deletion during bounded SysML v2 application: {', '.join(removed_ids)}"
            )

        receipt: dict[str, Any] = {
            "schema_version": 1,
            "backend": "sysmlv2",
            "mode": "standalone_unlinked" if standalone else "audited_engineering",
            "proposal_id": proposal["id"],
            "proposal_digest": digest(proposal),
            "evidence_digest": digest(records) if records is not None else None,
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
        if frozen_bundle.config.subsystems and not proposal.get("root_only_scope"):
            post_fed = verify_frozen_bundle(root, frozen_bundle, workcopy=source_workcopy, records=records)
            if not post_fed["passed"]:
                raise InspectionError(
                    "Federated inputs changed during staging ("
                    + ", ".join(post_fed["changed_inputs"])
                    + "); result not published"
                )
        stage.rename(target)

    return receipt
