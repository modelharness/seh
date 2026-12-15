"""Semantic symbol resolution, exact reference tracking, and canonical IR projection for SysML v2.

Key guarantees:
- Unified multi-file resolution: all ``.sysml`` files in a verified project
  directory are parsed and resolved together in deterministic sorted order.
- Collision protection: both duplicate qualified names and duplicate explicit
  ``@seh::id`` values are rejected before insertion, emitting ``SYS-008`` with
  both source spans rather than silently overwriting a symbol.
- Token-exact reference tracking: every resolved type, specialization,
  allocation, perform, flow, interface, satisfy, verify, transition, and
  use-case reference records exact source offsets for refactoring and LSP.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from ...ir import ArchitectureGraph, DEFAULT_MODEL_ID
from .parser import ParseResult, Span, SyntaxDiagnostic, SysMLNode, parse_text


@dataclass
class SymbolEntry:
    """A resolved named declaration inside a SysML v2 model."""

    id: str
    qualified_name: str
    name: str
    kind: str
    is_definition: bool
    node: SysMLNode
    parent_id: str | None
    scope: str
    has_explicit_id: bool = False
    attributes: dict[str, Any] = field(default_factory=dict)
    units: dict[str, str] = field(default_factory=dict)
    resolved_types: list[str] = field(default_factory=list)
    resolved_specializes: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class RefOccurrence:
    """Exact token span of a resolved reference segment inside a ``.sysml`` source file."""

    target_id: str
    file: str
    start: int
    end: int
    raw_text: str
    ref_kind: str  # typed_by | specializes | redefines | allocate | perform | flow | satisfy | verify | transition | include_use_case
    is_short_name: bool = False


@dataclass
class SemanticDiagnostic:
    """Semantic validation issue with exact source location."""

    code: str
    severity: str  # error | warning | info
    file: str
    line: int
    col: int
    element_id: str
    message: str
    related_span: dict[str, Any] | None = None

    def to_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "code": self.code,
            "severity": self.severity,
            "file": self.file,
            "line": self.line,
            "col": self.col,
            "element_id": self.element_id,
            "message": self.message,
        }
        if self.related_span is not None:
            payload["related_span"] = self.related_span
        return payload


@dataclass
class ResolvedModel:
    """Fully parsed and resolved SysML v2 workspace."""

    files: list[str]
    parse_results: list[ParseResult]
    symbols: dict[str, SymbolEntry]  # element_id -> SymbolEntry
    by_qname: dict[str, str]  # qualified_name -> element_id
    by_short_name: dict[str, str]  # short_name -> element_id
    imports_by_scope: dict[str, list[str]]
    syntax_diagnostics: list[SyntaxDiagnostic]
    semantic_diagnostics: list[SemanticDiagnostic]
    links: list[dict[str, Any]]
    references: list[RefOccurrence] = field(default_factory=list)
    source_texts: dict[str, str] = field(default_factory=dict)


_NAMED_KINDS = frozenset(
    {
        "package",
        "part",
        "action",
        "port",
        "item",
        "interface",
        "connection",
        "allocation",
        "requirement",
        "state",
        "use_case",
        "actor",
        "subject",
        "verification",
        "constraint",
        "calc",
        "metadata",
        "view",
        "viewpoint",
        "occurrence",
        "enumeration",
    }
)
_LINK_KINDS = frozenset({"allocate", "flow", "perform", "satisfy", "verify", "transition", "include_use_case"})
_BUILTIN_TYPES = frozenset(
    {
        "Real",
        "Integer",
        "Boolean",
        "String",
        "ScalarValues::Real",
        "ScalarValues::Integer",
        "ScalarValues::Boolean",
        "ScalarValues::String",
        "ISQ",
        "SI",
    }
)


def _explicit_seh_id(node: SysMLNode) -> str | None:
    """Read an optional ``@seh::id { value = "..."; }`` override from child annotations."""
    for child in node.children:
        if child.kind == "metadata_annotation" and child.name in ("seh::id", "id"):
            for inner in child.children:
                if (
                    inner.kind in ("assignment", "attribute")
                    and inner.name in ("value", "id")
                    and isinstance(inner.value, str)
                    and inner.value.strip()
                ):
                    return inner.value.strip()
    return None


def _is_hardware_node(entry: SymbolEntry) -> bool:
    tags = {t.lower().rsplit("::", 1)[-1] for t in entry.node.tags}
    if tags & {"hardware", "hardwarenode", "node", "hw"}:
        return True
    specs = {s.lower().rsplit("::", 1)[-1] for s in (*entry.node.specializes, *entry.node.typed_by)}
    return bool(specs & {"hardwarenode", "processingnode", "computingnode"})


def _is_actor(entry: SymbolEntry) -> bool:
    if entry.kind == "actor":
        return True
    tags = {t.lower().rsplit("::", 1)[-1] for t in entry.node.tags}
    return "actor" in tags


def _layer_tag(entry: SymbolEntry) -> str | None:
    for tag in entry.node.tags:
        short = tag.upper().rsplit("::", 1)[-1]
        if short in ("OA", "SA", "LA", "PA"):
            return short
    return None


def _split_ref_segments(text: str, span: Span) -> list[tuple[str, int, int, str]]:
    """Split a source reference slice (e.g. ``A::'My Part'.port``) into ``(name, start, end, sep)``."""
    raw = text[span.start : span.end]
    segments: list[tuple[str, int, int, str]] = []
    i = 0
    n = len(raw)
    sep = ""
    while i < n:
        if raw[i] in " \t\r\n":
            i += 1
            continue
        if raw[i : i + 2] == "::":
            sep = "::"
            i += 2
            continue
        if raw[i] == ".":
            sep = "."
            i += 1
            continue
        seg_start = i
        if raw[i] == "'":
            i += 1
            buf: list[str] = []
            while i < n:
                if raw[i] == "\\" and i + 1 < n:
                    i += 1
                    buf.append(raw[i])
                    i += 1
                    continue
                if raw[i] == "'":
                    i += 1
                    break
                buf.append(raw[i])
                i += 1
            segments.append(("".join(buf), span.start + seg_start, span.start + i, sep))
            sep = ""
            continue
        while i < n and raw[i] not in ":. \t\r\n":
            i += 1
        segments.append((raw[seg_start:i], span.start + seg_start, span.start + i, sep))
        sep = ""
    return segments


def resolve_ref_in_scope(
    symbols: dict[str, SymbolEntry],
    by_qname: dict[str, str],
    by_short: dict[str, str],
    imports_by_scope: dict[str, list[str]],
    ref: str,
    scope: str,
) -> tuple[str | None, list[tuple[str, str]]]:
    """Resolve ``ref`` inside lexical ``scope`` and return ``(target_id, [(seg_name, resolved_id), ...])``."""
    ref = ref.strip()
    if not ref:
        return None, []
    if ref in symbols:
        return ref, [(ref, ref)]
    if ref in by_qname:
        uid = by_qname[ref]
        # Map prefix segments too when qualified (e.g. AudioTypes::AudioFramePCM)
        if "::" in ref:
            segs: list[tuple[str, str]] = []
            parts = ref.split("::")
            for k in range(1, len(parts) + 1):
                sub = "::".join(parts[:k])
                if sub in by_qname:
                    segs.append((parts[k - 1], by_qname[sub]))
            return uid, segs
        return uid, [(ref, uid)]
    if ref in by_short:
        return by_short[ref], []  # Short name matched (do not rewrite short name on identifier rename)

    # Dotted feature chain: e.g. `dsp.pcm_in` or `AudioDSP::audioDsp.pcm_in`
    if "." in ref:
        head, *rest = ref.split(".")
        cur_id, head_segs = resolve_ref_in_scope(symbols, by_qname, by_short, imports_by_scope, head, scope)
        if cur_id is None:
            return None, []
        chain_segs = list(head_segs)
        for seg in rest:
            cur_sym = symbols[cur_id]
            cand = f"{cur_sym.qualified_name}::{seg}"
            if cand in by_qname:
                cur_id = by_qname[cand]
                chain_segs.append((seg, cur_id))
                continue
            found: str | None = None
            for type_ref in (*cur_sym.node.typed_by, *cur_sym.node.specializes):
                type_id, _ = resolve_ref_in_scope(
                    symbols, by_qname, by_short, imports_by_scope, type_ref, cur_sym.scope
                )
                if type_id is not None:
                    t_sym = symbols[type_id]
                    t_cand = f"{t_sym.qualified_name}::{seg}"
                    if t_cand in by_qname:
                        found = by_qname[t_cand]
                        break
            if found is None:
                return None, []
            cur_id = found
            chain_segs.append((seg, cur_id))
        return cur_id, chain_segs

    # Walk enclosing lexical scopes + their wildcard/direct imports
    parts = scope.split("::") if scope else []
    for depth in range(len(parts), -1, -1):
        prefix = "::".join(parts[:depth])
        cand = f"{prefix}::{ref}" if prefix else ref
        if cand in by_qname:
            uid = by_qname[cand]
            if "::" in ref:
                segs = []
                rparts = ref.split("::")
                for k in range(1, len(rparts) + 1):
                    sub = "::".join([*(parts[:depth]), *rparts[:k]])
                    if sub in by_qname:
                        segs.append((rparts[k - 1], by_qname[sub]))
                return uid, segs
            return uid, [(ref, uid)]
        for imp in imports_by_scope.get(prefix, []):
            if imp.endswith("::*") or imp.endswith("::**"):
                base = imp.rsplit("::", 1)[0]
                imp_cand = f"{base}::{ref}"
                if imp_cand in by_qname:
                    return by_qname[imp_cand], [(ref, by_qname[imp_cand])]
            elif imp.rsplit("::", 1)[-1] == ref and imp in by_qname:
                return by_qname[imp], [(ref, by_qname[imp])]
    return None, []


def resolve_files(sources: list[tuple[str, str]]) -> ResolvedModel:
    """Parse and semantically resolve a deterministic list of ``(rel_path, text)`` SysML v2 files."""
    parse_results: list[ParseResult] = []
    syntax_diags: list[SyntaxDiagnostic] = []
    semantic_diags: list[SemanticDiagnostic] = []
    symbols: dict[str, SymbolEntry] = {}
    by_qname: dict[str, str] = {}
    by_short: dict[str, str] = {}
    imports_by_scope: dict[str, list[str]] = {}
    raw_links: list[tuple[str, str | None, SysMLNode]] = []
    references: list[RefOccurrence] = []
    source_texts = {rel_path: text for rel_path, text in sources}

    for rel_path, text in sources:
        pr = parse_text(text, rel_path)
        parse_results.append(pr)
        syntax_diags.extend(pr.diagnostics)

    def _register_symbol(
        node: SysMLNode,
        *,
        kind: str,
        is_def: bool,
        qname: str,
        parent_id: str | None,
        scope: str,
    ) -> SymbolEntry | None:
        explicit_id = _explicit_seh_id(node)
        eid = explicit_id or qname

        if qname in by_qname:
            first = symbols[by_qname[qname]]
            semantic_diags.append(
                SemanticDiagnostic(
                    code="SYS-008",
                    severity="error",
                    file=node.span.file,
                    line=node.span.line,
                    col=node.span.col,
                    element_id=eid,
                    message=(
                        f"Duplicate qualified SysML v2 symbol '{qname}' "
                        f"(first declared at {first.node.span.file}:{first.node.span.line}:{first.node.span.col})"
                    ),
                    related_span=first.node.span.to_dict(),
                )
            )
            return None

        if eid in symbols:
            first = symbols[eid]
            semantic_diags.append(
                SemanticDiagnostic(
                    code="SYS-008",
                    severity="error",
                    file=node.span.file,
                    line=node.span.line,
                    col=node.span.col,
                    element_id=eid,
                    message=(
                        f"Duplicate SysML v2 @seh::id '{eid}' on '{qname}' "
                        f"(already assigned to '{first.qualified_name}' at "
                        f"{first.node.span.file}:{first.node.span.line}:{first.node.span.col})"
                    ),
                    related_span=first.node.span.to_dict(),
                )
            )
            return None

        entry = SymbolEntry(
            id=eid,
            qualified_name=qname,
            name=node.name,
            kind=kind,
            is_definition=is_def,
            node=node,
            parent_id=parent_id,
            scope=scope,
            has_explicit_id=explicit_id is not None,
        )
        symbols[eid] = entry
        by_qname[qname] = eid
        if node.short_name:
            if node.short_name in by_short:
                first_s = symbols[by_short[node.short_name]]
                semantic_diags.append(
                    SemanticDiagnostic(
                        code="SYS-008",
                        severity="error",
                        file=node.span.file,
                        line=node.span.line,
                        col=node.span.col,
                        element_id=eid,
                        message=(
                            f"Duplicate short name '<{node.short_name}>' on '{qname}' "
                            f"(first declared at {first_s.node.span.file}:{first_s.node.span.line}:{first_s.node.span.col})"
                        ),
                        related_span=first_s.node.span.to_dict(),
                    )
                )
            else:
                by_short[node.short_name] = eid
        return entry

    # Pass 1: Collect symbols, imports, inline attributes, and raw relationship nodes.
    def visit(node: SysMLNode, scope: str, parent_id: str | None) -> None:
        if node.kind == "import":
            imports_by_scope.setdefault(scope, []).append(node.name)
            return

        if node.kind == "attribute" and not node.is_definition and parent_id and parent_id in symbols:
            parent_sym = symbols[parent_id]
            if node.name:
                parent_sym.attributes[node.name] = node.value
                if node.unit:
                    parent_sym.units[node.name] = node.unit
            return

        if node.kind in _LINK_KINDS:
            raw_links.append((scope, parent_id, node))
            if node.kind == "perform" and node.props.get("inline_action") and node.name:
                qname = f"{scope}::{node.name}" if scope else node.name
                entry = _register_symbol(
                    node,
                    kind="action",
                    is_def=False,
                    qname=qname,
                    parent_id=parent_id,
                    scope=scope,
                )
                if entry is not None:
                    for child in node.children:
                        visit(child, qname, entry.id)
            return

        if node.kind in ("interface", "connection") and not node.is_definition and "source" in node.props:
            raw_links.append((scope, parent_id, node))
            return

        if node.kind in _NAMED_KINDS and node.name:
            qname = f"{scope}::{node.name}" if scope else node.name
            entry = _register_symbol(
                node,
                kind=node.kind,
                is_def=node.is_definition,
                qname=qname,
                parent_id=parent_id,
                scope=scope,
            )
            if entry is not None:
                for child in node.children:
                    visit(child, qname, entry.id)
            return

        for child in node.children:
            visit(child, scope, parent_id)

    for pr in parse_results:
        for top in pr.nodes:
            visit(top, "", None)

    def _record_ref_spans(
        span: Span | None,
        seg_targets: list[tuple[str, str]],
        ref_kind: str,
    ) -> None:
        if span is None or not seg_targets:
            return
        src_text = source_texts.get(span.file, "")
        if not src_text:
            return
        parsed_segs = _split_ref_segments(src_text, span)
        # Match resolved segments onto parsed source segments from the right (or aligned index)
        if len(parsed_segs) == len(seg_targets):
            for (_, s_start, s_end, _), (_, tgt_id) in zip(parsed_segs, seg_targets):
                references.append(
                    RefOccurrence(
                        target_id=tgt_id,
                        file=span.file,
                        start=s_start,
                        end=s_end,
                        raw_text=src_text[s_start:s_end],
                        ref_kind=ref_kind,
                    )
                )
        elif parsed_segs and len(seg_targets) == 1:
            _, s_start, s_end, _ = parsed_segs[-1]
            _, tgt_id = seg_targets[0]
            references.append(
                RefOccurrence(
                    target_id=tgt_id,
                    file=span.file,
                    start=s_start,
                    end=s_end,
                    raw_text=src_text[s_start:s_end],
                    ref_kind=ref_kind,
                )
            )

    def resolve_and_track(ref: str, scope: str, span: Span | None, ref_kind: str) -> str | None:
        uid, seg_targets = resolve_ref_in_scope(symbols, by_qname, by_short, imports_by_scope, ref, scope)
        if uid is not None:
            _record_ref_spans(span, seg_targets, ref_kind)
        return uid

    # Pass 2: Resolve typing (:), specialization (:>), redefinition (:>>), and port item_types.
    for sym in symbols.values():
        type_spans = sym.node.ref_spans.get("typed_by", [])
        for idx_t, tref in enumerate(sym.node.typed_by):
            if tref in _BUILTIN_TYPES:
                continue
            sp = type_spans[idx_t] if idx_t < len(type_spans) else None
            tid = resolve_and_track(tref, sym.scope, sp, "typed_by")
            if tid is None:
                semantic_diags.append(
                    SemanticDiagnostic(
                        code="SYS-002",
                        severity="error",
                        file=sp.file if sp else sym.node.span.file,
                        line=sp.line if sp else sym.node.span.line,
                        col=sp.col if sp else sym.node.span.col,
                        element_id=sym.id,
                        message=f"Unresolved type reference '{tref}' on {sym.kind} '{sym.qualified_name}'",
                    )
                )
            else:
                sym.resolved_types.append(tid)

        spec_spans = sym.node.ref_spans.get("specializes", [])
        for idx_s, sref in enumerate(sym.node.specializes):
            sp = spec_spans[idx_s] if idx_s < len(spec_spans) else None
            sid = resolve_and_track(sref, sym.scope, sp, "specializes")
            if sid is None:
                semantic_diags.append(
                    SemanticDiagnostic(
                        code="SYS-002",
                        severity="error",
                        file=sp.file if sp else sym.node.span.file,
                        line=sp.line if sp else sym.node.span.line,
                        col=sp.col if sp else sym.node.span.col,
                        element_id=sym.id,
                        message=f"Unresolved specialization '{sref}' on {sym.kind} '{sym.qualified_name}'",
                    )
                )
            else:
                sym.resolved_specializes.append(sid)

    # Infer port item_type from its PortDefinition's `item` child (or direct ItemDefinition typing).
    for sym in symbols.values():
        if sym.kind == "port" and not sym.is_definition:
            sym.attributes.setdefault("direction", sym.node.direction or "inout")
            sym.attributes.setdefault("conjugated", sym.node.conjugated)
            for tid in sym.resolved_types:
                tsym = symbols[tid]
                if tsym.kind == "item":
                    sym.attributes["item_type"] = tsym.name
                    break
                if tsym.kind == "port":
                    for child in tsym.node.children:
                        if child.kind == "item" and child.typed_by:
                            # Prefer the resolved item symbol's current name when resolved
                            child_qname = f"{tsym.qualified_name}::{child.name}"
                            child_sym = symbols.get(by_qname.get(child_qname, ""))
                            if child_sym and child_sym.resolved_types:
                                sym.attributes["item_type"] = symbols[child_sym.resolved_types[0]].name
                            else:
                                sym.attributes["item_type"] = child.typed_by[0].rsplit("::", 1)[-1]
                            if not sym.node.direction and child.direction:
                                d = child.direction
                                if sym.node.conjugated and d in ("in", "out"):
                                    d = "out" if d == "in" else "in"
                                sym.attributes["direction"] = d
                            break

    def _first_span(node: SysMLNode, key: str) -> Span | None:
        spans = node.ref_spans.get(key)
        return spans[0] if spans else None

    # Pass 3: Resolve relationships and record exact reference spans.
    links: list[dict[str, Any]] = []
    for idx, (scope, parent_id, node) in enumerate(raw_links, start=1):
        lid = _explicit_seh_id(node) or f"{scope or 'root'}::{node.kind}#{idx}"
        span = node.span

        if node.kind == "allocate":
            src_ref = str(node.props.get("source", ""))
            dst_ref = str(node.props.get("target", ""))
            src_sp = _first_span(node, "source")
            dst_sp = _first_span(node, "target")
            src_id = resolve_and_track(src_ref, scope, src_sp, "allocate")
            dst_id = resolve_and_track(dst_ref, scope, dst_sp, "allocate")
            if src_id is None or dst_id is None:
                semantic_diags.append(
                    SemanticDiagnostic(
                        code="SYS-002",
                        severity="error",
                        file=span.file,
                        line=span.line,
                        col=span.col,
                        element_id=lid,
                        message=f"Unresolved allocate endpoint: '{src_ref}' -> '{dst_ref}'",
                    )
                )
                continue
            links.append({"id": lid, "kind": "allocate", "source": src_id, "target": dst_id, "name": node.name, "span": span.to_dict()})

        elif node.kind == "perform":
            tgt_sp = _first_span(node, "target")
            act_id = resolve_and_track(node.name, scope, tgt_sp, "perform")
            if act_id is None:
                semantic_diags.append(
                    SemanticDiagnostic(
                        code="SYS-002",
                        severity="error",
                        file=span.file,
                        line=span.line,
                        col=span.col,
                        element_id=lid,
                        message=f"Unresolved performed action '{node.name}'",
                    )
                )
                continue
            if parent_id and parent_id in symbols:
                links.append(
                    {"id": lid, "kind": "perform", "source": parent_id, "target": act_id, "name": f"perform {node.name}", "span": span.to_dict()}
                )

        elif node.kind in ("flow", "interface", "connection"):
            src_ref = str(node.props.get("source", ""))
            dst_ref = str(node.props.get("target", ""))
            src_sp = _first_span(node, "source")
            dst_sp = _first_span(node, "target")
            item_sp = _first_span(node, "item_type")
            src_id = resolve_and_track(src_ref, scope, src_sp, node.kind)
            dst_id = resolve_and_track(dst_ref, scope, dst_sp, node.kind)
            item_ref = node.props.get("item_type")
            item_id = resolve_and_track(str(item_ref), scope, item_sp, "flow_item") if item_ref else None
            if src_id is None or dst_id is None:
                semantic_diags.append(
                    SemanticDiagnostic(
                        code="SYS-002",
                        severity="error",
                        file=span.file,
                        line=span.line,
                        col=span.col,
                        element_id=lid,
                        message=f"Unresolved {node.kind} endpoint: '{src_ref}' -> '{dst_ref}'",
                    )
                )
                continue
            if item_ref and item_id is None and str(item_ref) not in _BUILTIN_TYPES:
                semantic_diags.append(
                    SemanticDiagnostic(
                        code="SYS-002",
                        severity="error",
                        file=item_sp.file if item_sp else span.file,
                        line=item_sp.line if item_sp else span.line,
                        col=item_sp.col if item_sp else span.col,
                        element_id=lid,
                        message=f"Unresolved flow item type '{item_ref}'",
                    )
                )
            resolved_item_name = (
                symbols[item_id].name
                if item_id and item_id in symbols
                else (str(item_ref).rsplit("::", 1)[-1] if item_ref else None)
            )
            links.append(
                {
                    "id": lid,
                    "kind": node.kind,
                    "source": src_id,
                    "target": dst_id,
                    "name": node.name,
                    "item_type": resolved_item_name,
                    "item_id": item_id,
                    "span": span.to_dict(),
                }
            )

        elif node.kind in ("satisfy", "verify"):
            req_ref = str(node.props.get("requirement", ""))
            tgt_ref = str(node.props.get("target", ""))
            req_sp = _first_span(node, "requirement")
            tgt_sp = _first_span(node, "target")
            req_id = resolve_and_track(req_ref, scope, req_sp, node.kind)
            tgt_id = resolve_and_track(tgt_ref, scope, tgt_sp, node.kind) if tgt_ref else parent_id
            if req_id is None or tgt_id is None:
                semantic_diags.append(
                    SemanticDiagnostic(
                        code="SYS-002",
                        severity="error",
                        file=span.file,
                        line=span.line,
                        col=span.col,
                        element_id=lid,
                        message=f"Unresolved {node.kind} relationship: requirement='{req_ref}', target='{tgt_ref}'",
                    )
                )
                continue
            links.append(
                {
                    "id": lid,
                    "kind": node.kind,
                    "source": tgt_id,
                    "target": req_id,
                    "name": node.name,
                    "span": span.to_dict(),
                }
            )

        elif node.kind == "transition":
            src_ref = str(node.props.get("source", ""))
            dst_ref = str(node.props.get("target", ""))
            src_sp = _first_span(node, "source")
            dst_sp = _first_span(node, "target")
            src_id = resolve_and_track(src_ref, scope, src_sp, "transition")
            dst_id = resolve_and_track(dst_ref, scope, dst_sp, "transition")
            if src_id is None or dst_id is None:
                semantic_diags.append(
                    SemanticDiagnostic(
                        code="SYS-006",
                        severity="error",
                        file=span.file,
                        line=span.line,
                        col=span.col,
                        element_id=lid,
                        message=f"Unresolved state transition endpoint: '{src_ref}' -> '{dst_ref}'",
                    )
                )
                continue
            links.append(
                {
                    "id": lid,
                    "kind": "transition",
                    "machine": parent_id,
                    "source": src_id,
                    "target": dst_id,
                    "name": node.name,
                    "trigger": node.props.get("trigger"),
                    "guard": node.props.get("guard"),
                    "span": span.to_dict(),
                }
            )

        elif node.kind == "include_use_case":
            tgt_ref = str(node.props.get("target", ""))
            tgt_sp = _first_span(node, "target")
            tgt_id = resolve_and_track(tgt_ref, scope, tgt_sp, "include_use_case")
            if tgt_id is None:
                semantic_diags.append(
                    SemanticDiagnostic(
                        code="SYS-002",
                        severity="error",
                        file=span.file,
                        line=span.line,
                        col=span.col,
                        element_id=lid,
                        message=f"Unresolved included use case '{tgt_ref}'",
                    )
                )
                continue
            if parent_id:
                links.append(
                    {"id": lid, "kind": "include_use_case", "source": parent_id, "target": tgt_id, "name": node.name, "span": span.to_dict()}
                )

    return ResolvedModel(
        files=[p for p, _ in sources],
        parse_results=parse_results,
        symbols=symbols,
        by_qname=by_qname,
        by_short_name=by_short,
        imports_by_scope=imports_by_scope,
        syntax_diagnostics=syntax_diags,
        semantic_diagnostics=semantic_diags,
        links=links,
        references=references,
        source_texts=source_texts,
    )


def collect_project_sysml_files(source_dir: Path) -> list[Path]:
    """Canonical project source-set collector: all ``.sysml`` files under ``source_dir``, sorted."""
    base = source_dir.parent if source_dir.is_file() else source_dir
    return sorted(p for p in base.rglob("*.sysml") if p.is_file())


def resolve_path(entry_or_dir: Path) -> ResolvedModel:
    """Resolve the complete project ``.sysml`` file set under ``entry_or_dir``'s directory.

    Always resolves all ``.sysml`` files in the verified project directory so
    ``inspect``, ``model_context``, ``lint``, ``writer``, ``syson``, and ``lsp``
    operate on the exact same multi-file source set.
    """
    base = entry_or_dir.parent if entry_or_dir.is_file() else entry_or_dir
    files = collect_project_sysml_files(base)
    sources = [(p.relative_to(base).as_posix(), p.read_bytes().decode("utf-8")) for p in files]
    return resolve_files(sources)


def scope_at_offset(resolved: ResolvedModel, rel_file: str, offset: int) -> str:
    """Return the innermost lexical scope (qualified name) enclosing ``offset`` in ``rel_file``."""
    best_scope = ""
    best_len: int | None = None
    for sym in resolved.symbols.values():
        sp = sym.node.span
        if sp.file != rel_file:
            continue
        if sp.start <= offset <= sp.end:
            span_len = sp.end - sp.start
            if best_len is None or span_len < best_len:
                best_len = span_len
                best_scope = sym.qualified_name if sp.body_start is not None and sp.body_start <= offset else sym.scope
    return best_scope


def project_to_ir(
    resolved: ResolvedModel,
    *,
    model_digest: str,
    model_id: str = DEFAULT_MODEL_ID,
) -> ArchitectureGraph:
    """Project a ResolvedModel into SEH's canonical ArchitectureGraph IR."""
    elements: dict[str, dict[str, Any]] = {}
    relations: list[dict[str, Any]] = []
    layers_seen: list[str] = []

    def owner_of_port(uid: str) -> str:
        sym = resolved.symbols.get(uid)
        if sym and sym.kind == "port" and sym.parent_id and sym.parent_id in elements:
            return sym.parent_id
        return uid

    for sym in resolved.symbols.values():
        if sym.kind == "package":
            continue
        layer = _layer_tag(sym)
        if layer and layer not in layers_seen:
            layers_seen.append(layer)

        if sym.kind in ("part", "actor", "port"):
            cat = "component"
            nature = "NODE" if _is_hardware_node(sym) else ("BEHAVIOR" if sym.kind == "part" and not sym.is_definition else "UNSET")
            sysml_type = f"SysML:{sym.kind.title()}{'Definition' if sym.is_definition else 'Usage'}"
        elif sym.kind == "action":
            cat = "function"
            nature = "UNSET"
            sysml_type = f"SysML:Action{'Definition' if sym.is_definition else 'Usage'}"
        elif sym.kind == "requirement":
            cat = "requirement"
            nature = "UNSET"
            sysml_type = f"SysML:Requirement{'Definition' if sym.is_definition else 'Usage'}"
        elif sym.kind == "item":
            cat = "item"
            nature = "UNSET"
            sysml_type = f"SysML:Item{'Definition' if sym.is_definition else 'Usage'}"
        else:
            continue

        attrs = dict(sym.attributes)
        if sym.units:
            attrs["_units"] = dict(sym.units)
        if sym.node.short_name:
            attrs["short_name"] = sym.node.short_name
        if sym.node.doc:
            attrs["doc"] = sym.node.doc
        if sym.resolved_types:
            attrs["typed_by"] = list(sym.resolved_types)
        attrs["is_definition"] = sym.is_definition
        attrs["qualified_name"] = sym.qualified_name
        attrs["has_explicit_id"] = sym.has_explicit_id
        attrs["span"] = sym.node.span.to_dict()

        elements[sym.id] = {
            "id": sym.id,
            "name": sym.name,
            "type": sysml_type,
            "category": cat,
            "parent": sym.parent_id if sym.parent_id in resolved.symbols else None,
            "layer": layer,
            "system": None,
            "nature": nature,
            "is_actor": _is_actor(sym),
            "model_id": model_id,
            "backend": "sysmlv2",
            "attributes": attrs,
        }

    for link in resolved.links:
        kind = link["kind"]
        if kind == "allocate":
            src = resolved.symbols.get(link["source"])
            dst = resolved.symbols.get(link["target"])
            if not src or not dst:
                continue
            if src.kind == "action" and dst.kind in ("part", "actor"):
                relations.append(
                    {
                        "id": link["id"],
                        "type": "ComponentFunctionalAllocation",
                        "name": link["name"],
                        "source": dst.id,
                        "target": src.id,
                        "source_endpoint": dst.id,
                        "target_endpoint": src.id,
                        "layer": _layer_tag(dst),
                        "attributes": {"sysml_kind": "allocate"},
                    }
                )
            elif src.kind == "part" and dst.kind == "part" and _is_hardware_node(dst):
                relations.append(
                    {
                        "id": link["id"],
                        "type": "PartDeploymentLink",
                        "name": link["name"],
                        "source": src.id,
                        "target": dst.id,
                        "source_endpoint": src.id,
                        "target_endpoint": dst.id,
                        "layer": _layer_tag(dst),
                        "attributes": {"sysml_kind": "allocate"},
                    }
                )
            else:
                relations.append(
                    {
                        "id": link["id"],
                        "type": "SysMLAllocation",
                        "name": link["name"],
                        "source": src.id,
                        "target": dst.id,
                        "source_endpoint": src.id,
                        "target_endpoint": dst.id,
                        "layer": _layer_tag(src),
                        "attributes": {"sysml_kind": "allocate"},
                    }
                )

        elif kind == "perform":
            relations.append(
                {
                    "id": link["id"],
                    "type": "ComponentFunctionalAllocation",
                    "name": link["name"],
                    "source": link["source"],
                    "target": link["target"],
                    "source_endpoint": link["source"],
                    "target_endpoint": link["target"],
                    "layer": elements.get(link["source"], {}).get("layer"),
                    "attributes": {"sysml_kind": "perform"},
                }
            )

        elif kind in ("flow", "interface", "connection"):
            src_owner = owner_of_port(link["source"])
            dst_owner = owner_of_port(link["target"])
            src_cat = elements.get(src_owner, {}).get("category")
            dst_cat = elements.get(dst_owner, {}).get("category")
            rel_type = "FunctionalExchange" if (src_cat == "function" and dst_cat == "function") else "ComponentExchange"
            relations.append(
                {
                    "id": link["id"],
                    "type": rel_type,
                    "name": link["name"],
                    "source": src_owner,
                    "target": dst_owner,
                    "source_endpoint": link["source"],
                    "target_endpoint": link["target"],
                    "layer": elements.get(src_owner, {}).get("layer"),
                    "attributes": {
                        "sysml_kind": kind,
                        **({"item_type": link["item_type"]} if link.get("item_type") else {}),
                        **({"item_id": link["item_id"]} if link.get("item_id") else {}),
                    },
                }
            )

        elif kind in ("satisfy", "verify"):
            relations.append(
                {
                    "id": link["id"],
                    "type": "SysMLSatisfy" if kind == "satisfy" else "SysMLVerify",
                    "name": link["name"],
                    "source": link["source"],
                    "target": link["target"],
                    "source_endpoint": link["source"],
                    "target_endpoint": link["target"],
                    "layer": elements.get(link["source"], {}).get("layer"),
                    "attributes": {"sysml_kind": kind},
                }
            )

    vp_data, vp_issues = extract_viewpoints(resolved)
    issues = [
        *[f"Syntax error {d.file}:{d.line}:{d.col}: {d.message}" for d in resolved.syntax_diagnostics],
        *[f"{d.code} {d.file}:{d.line}:{d.col}: {d.message}" for d in resolved.semantic_diagnostics],
        *vp_issues,
    ]
    return ArchitectureGraph.from_projection(
        backend="sysmlv2",
        model_digest=model_digest,
        elements=elements,
        relations=relations,
        issues=issues,
        viewpoints=vp_data,
        unresolved_references=[d.to_dict() for d in resolved.semantic_diagnostics if d.code == "SYS-002"],
        layers=tuple(layers_seen),
        model_id=model_id,
    )


def extract_viewpoints(resolved: ResolvedModel) -> tuple[dict[str, Any], list[str]]:
    """Project SysML v2 use cases and state machines into SEH's viewpoint schema."""
    capabilities: dict[str, Any] = {}
    machines: dict[str, Any] = {}
    scenarios: dict[str, Any] = {}
    issues: list[str] = []

    for sym in resolved.symbols.values():
        if sym.kind == "use_case":
            involved: list[dict[str, Any]] = []
            for child in sym.node.children:
                if child.kind in ("actor", "subject") and child.name:
                    involved.append(
                        {
                            "link_id": f"{sym.id}::{child.kind}:{child.name}",
                            "id": f"{sym.id}::{child.name}",
                            "type": f"SysML:{child.kind.title()}",
                            "name": child.name,
                            "layer": _layer_tag(sym),
                        }
                    )
            capabilities[sym.id] = {
                "id": sym.id,
                "type": "SysML:UseCase",
                "name": sym.name,
                "layer": _layer_tag(sym),
                "involved": involved,
                "realizes": [],
                "includes": [],
                "scenarios": [],
            }
        elif sym.kind == "state":
            child_states = [s for s in resolved.symbols.values() if s.kind == "state" and s.parent_id == sym.id]
            child_trans = [lk for lk in resolved.links if lk["kind"] == "transition" and lk.get("machine") == sym.id]
            if child_states or child_trans:
                machines[sym.id] = {
                    "id": sym.id,
                    "type": "SysML:StateMachine",
                    "name": sym.name,
                    "layer": _layer_tag(sym),
                    "owner": sym.parent_id,
                    "states": {
                        st.id: {
                            "id": st.id,
                            "type": "SysML:State",
                            "name": st.name,
                            "layer": _layer_tag(st),
                            "region": sym.id,
                            "parent": None,
                            "referenced_states": [],
                        }
                        for st in child_states
                    },
                    "transitions": [
                        {
                            "id": tr["id"],
                            "name": tr["name"],
                            "source": tr["source"],
                            "target": tr["target"],
                            "triggers": [{"name": tr["trigger"]}] if tr.get("trigger") else [],
                            "guard": {"name": tr["guard"]} if tr.get("guard") else None,
                        }
                        for tr in child_trans
                    ],
                }

    for link in resolved.links:
        if link["kind"] == "include_use_case" and link["source"] in capabilities:
            capabilities[link["source"]]["includes"].append({"id": link["id"], "target": link["target"]})

    return {"scenarios": scenarios, "machines": machines, "capabilities": capabilities}, issues
