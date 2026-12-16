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

from collections import deque
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from ...ir import ArchitectureGraph, DEFAULT_MODEL_ID
from .kerml_expr import (
    EvalValue,
    ExprEvalError,
    Quantity,
    evaluate_expression,
    extract_expression_refs,
    quantity_to_python,
)
from .kerml_units import is_standard_library_type
from .parser import ParseResult, Span, SyntaxDiagnostic, SysMLNode, parse_text


@dataclass
class SymbolEntry:
    """A resolved named declaration inside a SysML v2 / KerML model."""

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
    expressions: dict[str, str] = field(default_factory=dict)
    expression_spans: dict[str, Span] = field(default_factory=dict)
    resolved_types: list[str] = field(default_factory=list)
    resolved_specializes: list[str] = field(default_factory=list)
    resolved_redefines: list[str] = field(default_factory=list)
    effective_supertypes: list[str] = field(default_factory=list)
    inherited_attributes: list[str] = field(default_factory=list)
    redefined_attributes: set[str] = field(default_factory=set)
    inherited_ports: list[dict[str, Any]] = field(default_factory=list)
    evaluated_constraints: list[dict[str, Any]] = field(default_factory=list)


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
    calc_results: list[dict[str, Any]] = field(default_factory=list)
    constraint_results: list[dict[str, Any]] = field(default_factory=list)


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
        # KerML named declarations
        "classifier",
        "struct",
        "datatype",
        "class",
        "behavior",
        "function",
        "step",
    }
)
_LINK_KINDS = frozenset({"allocate", "flow", "perform", "satisfy", "verify", "transition", "include_use_case"})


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


def _is_hardware_node(entry: SymbolEntry, symbols: dict[str, SymbolEntry] | None = None) -> bool:
    tags = {t.lower().rsplit("::", 1)[-1] for t in entry.node.tags}
    if tags & {"hardware", "hardwarenode", "node", "hw"}:
        return True
    specs = {s.lower().rsplit("::", 1)[-1] for s in (*entry.node.specializes, *entry.node.typed_by)}
    if specs & {"hardwarenode", "processingnode", "computingnode"}:
        return True
    if symbols:
        for sup_id in entry.effective_supertypes:
            sup = symbols.get(sup_id)
            if sup is not None:
                sup_tags = {t.lower().rsplit("::", 1)[-1] for t in sup.node.tags}
                if sup_tags & {"hardware", "hardwarenode", "node", "hw"}:
                    return True
    return False


def _active_imports(scope: str, imports_by_scope: dict[str, list[str]]) -> list[str]:
    """Collect all imports visible from lexical ``scope`` (innermost to root)."""
    result: list[str] = []
    parts = scope.split("::") if scope else []
    for depth in range(len(parts), -1, -1):
        prefix = "::".join(parts[:depth])
        result.extend(imports_by_scope.get(prefix, ()))
    return result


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
            queue: deque[SymbolEntry] = deque([cur_sym])
            seen_types: set[str] = {cur_sym.id}
            while queue and found is None:
                base_sym = queue.popleft()
                for type_ref in (*base_sym.node.typed_by, *base_sym.node.specializes):
                    type_id, _ = resolve_ref_in_scope(
                        symbols, by_qname, by_short, imports_by_scope, type_ref, base_sym.scope
                    )
                    if type_id is not None and type_id not in seen_types:
                        seen_types.add(type_id)
                        t_sym = symbols[type_id]
                        t_cand = f"{t_sym.qualified_name}::{seg}"
                        if t_cand in by_qname:
                            found = by_qname[t_cand]
                            break
                        queue.append(t_sym)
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
    anon_counter = 0

    def visit(node: SysMLNode, scope: str, parent_id: str | None) -> None:
        nonlocal anon_counter
        if node.kind == "import":
            imports_by_scope.setdefault(scope, []).append(node.name)
            return

        if node.kind in ("attribute", "feature") and not node.is_definition and parent_id and parent_id in symbols:
            parent_sym = symbols[parent_id]
            attr_name = node.name or (node.redefines[0].rsplit("::", 1)[-1] if node.redefines else "")
            if attr_name:
                if node.props.get("is_expression"):
                    parent_sym.expressions[attr_name] = str(node.value)
                    if isinstance(node.props.get("expr_span"), Span):
                        parent_sym.expression_spans[attr_name] = node.props["expr_span"]
                parent_sym.attributes[attr_name] = node.value
                if node.unit:
                    parent_sym.units[attr_name] = node.unit
                if node.redefines:
                    parent_sym.redefined_attributes.add(attr_name)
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

        if node.kind in _NAMED_KINDS:
            eff_name = node.name
            if not eff_name and node.kind in ("constraint", "calc") and not node.is_definition:
                anon_counter += 1
                eff_name = f"{node.kind}#{anon_counter}"
            if eff_name:
                qname = f"{scope}::{eff_name}" if scope else eff_name
                entry = _register_symbol(
                    node,
                    kind=node.kind,
                    is_def=node.is_definition,
                    qname=qname,
                    parent_id=parent_id,
                    scope=scope,
                )
                if entry is not None:
                    if not entry.name:
                        entry.name = eff_name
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

    # Pass 2: Resolve typing (:), specialization (:>), redefinition (:>>), cycles, and inheritance.
    unresolved_type_symbols: set[str] = set()
    for sym in symbols.values():
        scope_imports = _active_imports(sym.scope, imports_by_scope)
        type_spans = sym.node.ref_spans.get("typed_by", [])
        for idx_t, tref in enumerate(sym.node.typed_by):
            if is_standard_library_type(tref, scope_imports):
                continue
            sp = type_spans[idx_t] if idx_t < len(type_spans) else None
            tid = resolve_and_track(tref, sym.scope, sp, "typed_by")
            if tid is None:
                unresolved_type_symbols.add(sym.id)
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
            if is_standard_library_type(sref, scope_imports):
                continue
            sp = spec_spans[idx_s] if idx_s < len(spec_spans) else None
            sid = resolve_and_track(sref, sym.scope, sp, "specializes")
            if sid is None:
                unresolved_type_symbols.add(sym.id)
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

        redef_spans = sym.node.ref_spans.get("redefines", [])
        for idx_r, rref in enumerate(sym.node.redefines):
            sp = redef_spans[idx_r] if idx_r < len(redef_spans) else None
            rid = resolve_and_track(rref, sym.scope, sp, "redefines")
            if rid is not None:
                sym.resolved_redefines.append(rid)

    # Pass 2b: Detect KerML/SysML specialization & definition typing cycles (SYS-009).
    color: dict[str, int] = {}  # 0=unvisited, 1=visiting, 2=done
    reported_cycles: set[tuple[str, ...]] = set()

    def _direct_parents(s: SymbolEntry) -> list[str]:
        parents = list(s.resolved_specializes)
        if s.is_definition:
            for tid in s.resolved_types:
                if tid not in parents:
                    parents.append(tid)
        return parents

    def _dfs_cycle(uid: str, stack: list[str]) -> None:
        color[uid] = 1
        stack.append(uid)
        sym_cur = symbols[uid]
        for pid in _direct_parents(sym_cur):
            if pid not in symbols:
                continue
            st = color.get(pid, 0)
            if st == 1:
                cycle_start = stack.index(pid)
                cycle_ids = stack[cycle_start:]
                canon = tuple(sorted(cycle_ids))
                if canon not in reported_cycles:
                    reported_cycles.add(canon)
                    chain = " -> ".join([*(symbols[c].qualified_name for c in cycle_ids), symbols[pid].qualified_name])
                    first_sym = symbols[cycle_ids[0]]
                    semantic_diags.append(
                        SemanticDiagnostic(
                            code="SYS-009",
                            severity="error",
                            file=first_sym.node.span.file,
                            line=first_sym.node.span.line,
                            col=first_sym.node.span.col,
                            element_id=first_sym.id,
                            message=f"Specialization cycle detected: {chain}",
                        )
                    )
            elif st == 0:
                _dfs_cycle(pid, stack)
        stack.pop()
        color[uid] = 2

    for uid in sorted(symbols):
        if color.get(uid, 0) == 0:
            _dfs_cycle(uid, [])

    # Pass 2c: Compute transitive effective supertypes (cycle-safe BFS) and inherit attributes/units/expressions.
    local_attrs_by_id: dict[str, dict[str, Any]] = {uid: dict(s.attributes) for uid, s in symbols.items()}
    local_units_by_id: dict[str, dict[str, str]] = {uid: dict(s.units) for uid, s in symbols.items()}
    local_exprs_by_id: dict[str, dict[str, str]] = {uid: dict(s.expressions) for uid, s in symbols.items()}

    for sym in symbols.values():
        ancestors: list[str] = []
        seen_anc: set[str] = {sym.id}
        q_anc: deque[str] = deque([*sym.resolved_specializes, *sym.resolved_types])
        while q_anc:
            aid = q_anc.popleft()
            if aid in seen_anc or aid not in symbols:
                continue
            seen_anc.add(aid)
            ancestors.append(aid)
            asym = symbols[aid]
            for next_id in (*asym.resolved_specializes, *asym.resolved_types):
                if next_id not in seen_anc:
                    q_anc.append(next_id)
        sym.effective_supertypes = ancestors

    for sym in symbols.values():
        if not sym.effective_supertypes:
            continue
        merged_attrs: dict[str, Any] = {}
        merged_units: dict[str, str] = {}
        merged_exprs: dict[str, str] = {}
        # Farthest ancestor -> closest parent -> local overrides/redefinitions
        for aid in reversed(sym.effective_supertypes):
            a_attrs = local_attrs_by_id.get(aid, {})
            a_exprs = local_exprs_by_id.get(aid, {})
            merged_attrs.update(a_attrs)
            merged_units.update(local_units_by_id.get(aid, {}))
            for ak in a_attrs:
                if ak in a_exprs:
                    merged_exprs[ak] = a_exprs[ak]
                else:
                    merged_exprs.pop(ak, None)
        own_attrs = local_attrs_by_id[sym.id]
        own_units = local_units_by_id[sym.id]
        own_exprs = local_exprs_by_id[sym.id]
        merged_attrs.update(own_attrs)
        merged_units.update(own_units)
        for ok in own_attrs:
            if ok in own_exprs:
                merged_exprs[ok] = own_exprs[ok]
            else:
                merged_exprs.pop(ok, None)
        sym.inherited_attributes = sorted(k for k in merged_attrs if k not in own_attrs)
        sym.attributes = merged_attrs
        sym.units = merged_units
        sym.expressions = merged_exprs

    # Pass 2d: Infer port item_type, item_supertypes, direction (including inherited PortDefinitions),
    # and propagate inherited ports onto specializing/typed parts.
    def _port_item_info(port_sym: SymbolEntry) -> tuple[str | None, str | None, str | None]:
        """Return ``(item_type_name, item_type_id, child_direction)`` for a port usage."""
        candidates = [*port_sym.resolved_types, *port_sym.effective_supertypes]
        for tid in candidates:
            tsym = symbols.get(tid)
            if tsym is None:
                continue
            if tsym.kind in ("item", "datatype", "struct", "classifier"):
                return tsym.name, tsym.id, None
            if tsym.kind == "port":
                # Check direct children of PortDefinition (and its supertypes via BFS order already in candidates)
                for child in tsym.node.children:
                    if child.kind == "item" and child.typed_by:
                        child_qname = f"{tsym.qualified_name}::{child.name}"
                        child_sym = symbols.get(by_qname.get(child_qname, ""))
                        if child_sym and child_sym.resolved_types:
                            resolved_item = symbols[child_sym.resolved_types[0]]
                            return resolved_item.name, resolved_item.id, child.direction
                        return child.typed_by[0].rsplit("::", 1)[-1], None, child.direction
                if not tsym.is_definition and tsym.attributes.get("item_type"):
                    return (
                        str(tsym.attributes["item_type"]),
                        tsym.attributes.get("item_type_id"),
                        tsym.attributes.get("direction"),
                    )
        return None, None, None

    for sym in symbols.values():
        if sym.kind == "port" and not sym.is_definition:
            sym.attributes.setdefault("direction", sym.node.direction or "inout")
            sym.attributes.setdefault("conjugated", sym.node.conjugated)
            item_name, item_uid, child_dir = _port_item_info(sym)
            if item_name is not None:
                sym.attributes["item_type"] = item_name
            if item_uid is not None and item_uid in symbols:
                sym.attributes["item_type_id"] = item_uid
                item_sym = symbols[item_uid]
                sup_names: list[str] = []
                for sid in item_sym.effective_supertypes:
                    if sid in symbols:
                        sup_names.append(symbols[sid].name)
                        if symbols[sid].qualified_name not in sup_names:
                            sup_names.append(symbols[sid].qualified_name)
                if sup_names:
                    sym.attributes["item_supertypes"] = sup_names
            if not sym.node.direction and child_dir:
                d = child_dir
                if sym.node.conjugated and d in ("in", "out"):
                    d = "out" if d == "in" else "in"
                sym.attributes["direction"] = d

    ports_by_owner: dict[str, list[SymbolEntry]] = {}
    for sym in symbols.values():
        if sym.kind == "port" and not sym.is_definition and sym.parent_id:
            ports_by_owner.setdefault(sym.parent_id, []).append(sym)

    for sym in symbols.values():
        if sym.kind == "port" or not sym.effective_supertypes:
            continue
        local_port_names = {p.name for p in ports_by_owner.get(sym.id, ())}
        inherited: list[dict[str, Any]] = []
        seen_pnames = set(local_port_names)
        for aid in sym.effective_supertypes:
            for p_sym in ports_by_owner.get(aid, ()):
                if p_sym.name in seen_pnames:
                    continue
                seen_pnames.add(p_sym.name)
                inherited.append(
                    {
                        "name": p_sym.name,
                        "source_port_id": p_sym.id,
                        "source_owner_id": aid,
                        "direction": p_sym.attributes.get("direction", "inout"),
                        "item_type": p_sym.attributes.get("item_type"),
                    }
                )
        if inherited:
            sym.inherited_ports = inherited

    # Pass 2e: Safe, deterministic KerML expression, `calc`, and `constraint` evaluation (Phase B).
    attr_eval_cache: dict[tuple[str, str], EvalValue] = {}
    attr_in_progress: set[tuple[str, str]] = set()
    calc_eval_cache: dict[str, EvalValue] = {}
    calc_in_progress: set[str] = set()
    calc_results: list[dict[str, Any]] = []
    constraint_results: list[dict[str, Any]] = []

    def _literal_to_eval_val(raw_val: Any, unit: str | None) -> EvalValue:
        if isinstance(raw_val, bool):
            return raw_val
        if isinstance(raw_val, (int, float)):
            return Quantity(float(raw_val), unit)
        if isinstance(raw_val, str):
            return raw_val
        raise ExprEvalError(f"Unsupported literal value {raw_val!r}")

    def _find_body_expr(sym: SymbolEntry) -> tuple[str | None, Any, str | None, bool]:
        """Return ``(expr_str_or_none, literal_val, unit, is_expr)`` for a calc/constraint body."""
        candidates = [sym, *(symbols[aid] for aid in sym.effective_supertypes if aid in symbols)]
        for cand in candidates:
            for ch in cand.node.children:
                if ch.kind in ("return_expr", "result_expr") and ch.value is not None:
                    if ch.props.get("is_expression"):
                        return str(ch.value), None, ch.unit, True
                    return None, ch.value, ch.unit, False
        return None, None, None, False

    def _collect_param_nodes(sym: SymbolEntry) -> list[SysMLNode]:
        """Collect ``in`` parameter declarations on a calc/constraint definition (including supertypes)."""
        seen: set[str] = set()
        params: list[SysMLNode] = []
        candidates = [*(symbols[aid] for aid in reversed(sym.effective_supertypes) if aid in symbols), sym]
        for cand in candidates:
            for ch in cand.node.children:
                if (
                    ch.kind in ("param", "attribute", "feature")
                    and ch.direction == "in"
                    and ch.name
                    and ch.name not in seen
                ):
                    seen.add(ch.name)
                    params.append(ch)
        return params

    def _eval_attr_on_sym(target_sym: SymbolEntry, attr_name: str, depth: int) -> EvalValue:
        key = (target_sym.id, attr_name)
        if key in attr_eval_cache:
            return attr_eval_cache[key]
        if key in attr_in_progress:
            raise ExprEvalError(f"Circular expression dependency on '{target_sym.qualified_name}.{attr_name}'")
        if attr_name in target_sym.expressions:
            attr_in_progress.add(key)
            try:
                val = _eval_expr_in_sym(target_sym.expressions[attr_name], target_sym, {}, depth + 1)
                attr_eval_cache[key] = val
                py_val, unit = quantity_to_python(val)
                target_sym.attributes[attr_name] = py_val
                if unit is not None:
                    target_sym.units[attr_name] = unit
                return val
            finally:
                attr_in_progress.discard(key)
        if attr_name in target_sym.attributes and target_sym.attributes[attr_name] is not None:
            val = _literal_to_eval_val(target_sym.attributes[attr_name], target_sym.units.get(attr_name))
            attr_eval_cache[key] = val
            return val
        if attr_name == "result" and target_sym.kind == "calc" and not target_sym.is_definition:
            return _eval_calc_usage(target_sym, depth + 1)
        raise ExprEvalError(f"Attribute '{attr_name}' is not defined on '{target_sym.qualified_name}'")

    def _resolve_var_in_sym(ref: str, owner_sym: SymbolEntry, local_env: dict[str, EvalValue], depth: int) -> EvalValue:
        if ref in local_env:
            return local_env[ref]
        if "." not in ref and "::" not in ref:
            # 1. Direct attribute on owner_sym
            if ref in owner_sym.expressions or (ref in owner_sym.attributes and owner_sym.attributes[ref] is not None):
                return _eval_attr_on_sym(owner_sym, ref, depth)
            # 2. Direct child calc usage on owner_sym
            child_q = f"{owner_sym.qualified_name}::{ref}"
            if child_q in by_qname:
                csym = symbols[by_qname[child_q]]
                if csym.kind == "calc" and not csym.is_definition:
                    return _eval_calc_usage(csym, depth + 1)
            # 3. Walk enclosing lexical parent symbols (for inline constraints/calcs inside parts)
            cur_pid = owner_sym.parent_id
            while cur_pid and cur_pid in symbols:
                psym = symbols[cur_pid]
                if ref in psym.expressions or (ref in psym.attributes and psym.attributes[ref] is not None):
                    return _eval_attr_on_sym(psym, ref, depth)
                sib_q = f"{psym.qualified_name}::{ref}"
                if sib_q in by_qname:
                    ssym = symbols[by_qname[sib_q]]
                    if ssym.kind == "calc" and not ssym.is_definition:
                        return _eval_calc_usage(ssym, depth + 1)
                cur_pid = psym.parent_id

        # 4. Dotted feature chain: e.g. `step1.execution_time` or `host.step1.active_power`
        if "." in ref:
            parts = ref.split(".")
            attr_name = parts[-1]
            prefix = ".".join(parts[:-1])
            # Search inside owner_sym first, then enclosing lexical scopes
            target_uid: str | None = None
            for search_scope in (owner_sym.qualified_name, owner_sym.scope):
                uid_cand, _ = resolve_ref_in_scope(
                    symbols, by_qname, by_short, imports_by_scope, prefix, search_scope
                )
                if uid_cand is not None:
                    target_uid = uid_cand
                    break
            if target_uid is not None and target_uid in symbols:
                return _eval_attr_on_sym(symbols[target_uid], attr_name, depth)

        # 5. Qualified symbol reference (e.g. `Pkg::total_power` calc usage)
        for search_scope in (owner_sym.qualified_name, owner_sym.scope):
            uid_cand, _ = resolve_ref_in_scope(symbols, by_qname, by_short, imports_by_scope, ref, search_scope)
            if uid_cand is not None and uid_cand in symbols:
                tsym = symbols[uid_cand]
                if tsym.kind == "calc" and not tsym.is_definition:
                    return _eval_calc_usage(tsym, depth + 1)
                if "value" in tsym.attributes and tsym.attributes["value"] is not None:
                    return _eval_attr_on_sym(tsym, "value", depth)
        raise ExprEvalError(f"Unresolved identifier '{ref}' in expression")

    def _call_calc_def(
        calc_ref: str,
        pos_args: list[EvalValue],
        kw_args: dict[str, EvalValue],
        caller_sym: SymbolEntry,
        depth: int,
    ) -> EvalValue:
        calc_uid: str | None = None
        for search_scope in (caller_sym.qualified_name, caller_sym.scope):
            uid_cand, _ = resolve_ref_in_scope(
                symbols, by_qname, by_short, imports_by_scope, calc_ref, search_scope
            )
            if uid_cand is not None:
                calc_uid = uid_cand
                break
        if calc_uid is None or calc_uid not in symbols:
            raise ExprEvalError(f"Unresolved calc definition '{calc_ref}'")
        calc_def = symbols[calc_uid]
        if calc_def.kind not in ("calc", "function"):
            raise ExprEvalError(f"'{calc_ref}' is a {calc_def.kind}, not a calc definition")

        params = _collect_param_nodes(calc_def)
        param_names = [p.name for p in params]
        if len(pos_args) > len(params):
            raise ExprEvalError(
                f"Calc '{calc_def.qualified_name}' takes at most {len(params)} arguments, got {len(pos_args)}"
            )
        env: dict[str, EvalValue] = {}
        for pnode, arg_val in zip(params, pos_args):
            env[pnode.name] = arg_val
        for k, v in kw_args.items():
            if param_names and k not in param_names:
                raise ExprEvalError(f"Unknown parameter '{k}' for calc '{calc_def.qualified_name}'")
            if k in env:
                raise ExprEvalError(f"Duplicate argument '{k}' for calc '{calc_def.qualified_name}'")
            env[k] = v
        # Fill default values for any unbound `in` params
        for pnode in params:
            if pnode.name not in env:
                if pnode.value is not None:
                    if pnode.props.get("is_expression"):
                        env[pnode.name] = _eval_expr_in_sym(str(pnode.value), calc_def, env, depth + 1)
                    else:
                        env[pnode.name] = _literal_to_eval_val(pnode.value, pnode.unit)
                else:
                    raise ExprEvalError(
                        f"Missing required parameter '{pnode.name}' for calc '{calc_def.qualified_name}'"
                    )
        # Evaluate intermediate local attributes inside calc_def
        for ch in calc_def.node.children:
            if ch.kind in ("attribute", "feature", "assignment") and ch.direction != "in" and ch.name and ch.value is not None:
                if ch.props.get("is_expression"):
                    env[ch.name] = _eval_expr_in_sym(str(ch.value), calc_def, env, depth + 1)
                else:
                    env[ch.name] = _literal_to_eval_val(ch.value, ch.unit)

        expr_str, lit_val, lit_unit, is_expr = _find_body_expr(calc_def)
        if is_expr and expr_str is not None:
            return _eval_expr_in_sym(expr_str, calc_def, env, depth + 1)
        if lit_val is not None:
            return _literal_to_eval_val(lit_val, lit_unit)
        raise ExprEvalError(f"Calc definition '{calc_def.qualified_name}' has no return expression")

    def _eval_expr_in_sym(expr_str: str, owner_sym: SymbolEntry, local_env: dict[str, EvalValue], depth: int) -> EvalValue:
        return evaluate_expression(
            expr_str,
            lambda r: _resolve_var_in_sym(r, owner_sym, local_env, depth),
            call_calc=lambda cname, pargs, kwargs, d: _call_calc_def(cname, pargs, kwargs, owner_sym, d),
            depth=depth,
        )

    def _gather_usage_bindings(sym: SymbolEntry, depth: int) -> dict[str, EvalValue]:
        env: dict[str, EvalValue] = {}
        for ch in sym.node.children:
            if ch.kind in ("param", "attribute", "feature", "assignment") and ch.name and ch.value is not None:
                if ch.props.get("is_expression"):
                    env[ch.name] = _eval_expr_in_sym(str(ch.value), sym, env, depth + 1)
                else:
                    env[ch.name] = _literal_to_eval_val(ch.value, ch.unit)
        return env

    def _eval_calc_usage(sym: SymbolEntry, depth: int) -> EvalValue:
        if sym.id in calc_eval_cache:
            return calc_eval_cache[sym.id]
        if sym.id in calc_in_progress:
            raise ExprEvalError(f"Circular calc dependency involving '{sym.qualified_name}'")
        calc_in_progress.add(sym.id)
        try:
            env = _gather_usage_bindings(sym, depth)
            # Check if typed by a calc def
            calc_def_sym: SymbolEntry | None = None
            for tid in (*sym.resolved_types, *sym.effective_supertypes):
                cand = symbols.get(tid)
                if cand is not None and cand.kind in ("calc", "function") and cand.is_definition:
                    calc_def_sym = cand
                    break
            if calc_def_sym is not None:
                val = _call_calc_def(calc_def_sym.qualified_name, [], env, sym, depth + 1)
            else:
                expr_str, lit_val, lit_unit, is_expr = _find_body_expr(sym)
                if is_expr and expr_str is not None:
                    val = _eval_expr_in_sym(expr_str, sym, env, depth + 1)
                elif lit_val is not None:
                    val = _literal_to_eval_val(lit_val, lit_unit)
                else:
                    raise ExprEvalError(f"Calc usage '{sym.qualified_name}' has no return expression or calc def")
            calc_eval_cache[sym.id] = val
            return val
        finally:
            calc_in_progress.discard(sym.id)

    # Evaluate derived attribute expressions on all symbols (usages strictly, definitions opportunistically)
    for sym in symbols.values():
        if not sym.expressions:
            continue
        for attr_name, expr_str in list(sym.expressions.items()):
            try:
                _eval_attr_on_sym(sym, attr_name, 0)
            except ExprEvalError as exc:
                # On definitions, allow unresolved template parameters without false SYS-011;
                # still flag genuine dimensional/math errors even on definitions!
                if sym.is_definition and "Unresolved identifier" in str(exc):
                    continue
                semantic_diags.append(
                    SemanticDiagnostic(
                        code="SYS-011",
                        severity="error",
                        file=sym.node.span.file,
                        line=sym.node.span.line,
                        col=sym.node.span.col,
                        element_id=sym.id,
                        message=(
                            f"Expression evaluation failed for '{sym.qualified_name}.{attr_name}' "
                            f"(`{expr_str}`): {exc}"
                        ),
                    )
                )

    # Evaluate calc usages
    for sym in symbols.values():
        if sym.kind == "calc" and not sym.is_definition:
            calc_expr, _, _, _ = _find_body_expr(sym)
            try:
                val = _eval_calc_usage(sym, 0)
                py_val, unit = quantity_to_python(val)
                sym.attributes["result"] = py_val
                if unit is not None:
                    sym.units["result"] = unit
                if calc_expr:
                    sym.expressions["result"] = calc_expr
                calc_results.append(
                    {
                        "id": sym.id,
                        "qualified_name": sym.qualified_name,
                        "name": sym.name,
                        "value": py_val,
                        "unit": unit,
                        "expression": calc_expr,
                        "status": "evaluated",
                        "span": sym.node.span.to_dict(),
                    }
                )
            except ExprEvalError as exc:
                calc_results.append(
                    {
                        "id": sym.id,
                        "qualified_name": sym.qualified_name,
                        "name": sym.name,
                        "value": None,
                        "unit": None,
                        "expression": calc_expr,
                        "status": "error",
                        "error": str(exc),
                        "span": sym.node.span.to_dict(),
                    }
                )
                semantic_diags.append(
                    SemanticDiagnostic(
                        code="SYS-011",
                        severity="error",
                        file=sym.node.span.file,
                        line=sym.node.span.line,
                        col=sym.node.span.col,
                        element_id=sym.id,
                        message=f"Calc '{sym.qualified_name}' evaluation error: {exc}",
                    )
                )

    # Index expression identifier & calc-call references for safe renaming/LSP (P2.1).
    indexed_expr_ref_keys: set[tuple[str, int, int, str]] = set()

    def _index_expression_refs(
        expr_str: str,
        expr_span: Span | None,
        owner_sym: SymbolEntry,
        shadowed_names: set[str],
    ) -> None:
        if expr_span is None:
            return
        src_text = source_texts.get(expr_span.file, "")
        if not src_text:
            return
        # Match the trimmed slice start offset inside the original source file
        raw_slice = src_text[expr_span.start : expr_span.end]
        lead_ws = len(raw_slice) - len(raw_slice.lstrip())
        base_offset = expr_span.start + lead_ws
        trimmed = raw_slice.strip()
        if not trimmed:
            return

        for ref_name, rel_start, rel_end, ref_kind in extract_expression_refs(trimmed):
            abs_start = base_offset + rel_start
            abs_end = base_offset + rel_end
            sub_span = Span(
                file=expr_span.file,
                start=abs_start,
                end=abs_end,
                line=expr_span.line,
                col=expr_span.col,
                end_line=expr_span.end_line,
                end_col=expr_span.end_col,
            )
            if ref_kind == "expr_calc":
                for search_scope in (owner_sym.qualified_name, owner_sym.scope):
                    uid, segs = resolve_ref_in_scope(
                        symbols, by_qname, by_short, imports_by_scope, ref_name, search_scope
                    )
                    if uid is not None and segs:
                        _record_expr_segs(sub_span, segs, "expr_calc")
                        break
                continue

            # Unqualified single identifier: respect parameter & local attribute shadowing
            if "." not in ref_name and "::" not in ref_name:
                if ref_name in shadowed_names or ref_name in owner_sym.attributes or ref_name in owner_sym.expressions:
                    continue
                # Check if shadowed by an enclosing symbol's attribute
                shadowed_by_attr = False
                cur_p = owner_sym.parent_id
                while cur_p and cur_p in symbols:
                    ps = symbols[cur_p]
                    if ref_name in ps.attributes or ref_name in ps.expressions:
                        shadowed_by_attr = True
                        break
                    cur_p = ps.parent_id
                if shadowed_by_attr:
                    continue
                for search_scope in (owner_sym.qualified_name, owner_sym.scope):
                    uid, segs = resolve_ref_in_scope(
                        symbols, by_qname, by_short, imports_by_scope, ref_name, search_scope
                    )
                    if uid is not None and segs:
                        _record_expr_segs(sub_span, segs, "expr")
                        break
                continue

            # Dotted feature chain (e.g. `host.E`, `dsp_stage.step1.wcet`): resolve longest symbol prefix
            if "." in ref_name:
                parts = ref_name.split(".")
                if parts[0] in shadowed_names:
                    continue
                for k in range(len(parts), 0, -1):
                    cand_prefix = ".".join(parts[:k])
                    found_uid: str | None = None
                    found_segs: list[tuple[str, str]] = []
                    for search_scope in (owner_sym.qualified_name, owner_sym.scope):
                        uid, segs = resolve_ref_in_scope(
                            symbols, by_qname, by_short, imports_by_scope, cand_prefix, search_scope
                        )
                        if uid is not None and segs:
                            found_uid = uid
                            found_segs = segs
                            break
                    if found_uid is not None:
                        # Narrow span to the resolved symbol prefix segments only (leave trailing `.attr` untouched!)
                        parsed_segs = _split_ref_segments(src_text, sub_span)
                        if len(parsed_segs) >= len(found_segs):
                            prefix_end = parsed_segs[len(found_segs) - 1][2]
                            prefix_span = Span(
                                file=expr_span.file,
                                start=abs_start,
                                end=prefix_end,
                                line=expr_span.line,
                                col=expr_span.col,
                                end_line=expr_span.end_line,
                                end_col=expr_span.end_col,
                            )
                            _record_expr_segs(prefix_span, found_segs, "expr")
                        break
                continue

            # Qualified `Pkg::Sym` reference
            for search_scope in (owner_sym.qualified_name, owner_sym.scope):
                uid, segs = resolve_ref_in_scope(
                    symbols, by_qname, by_short, imports_by_scope, ref_name, search_scope
                )
                if uid is not None and segs:
                    _record_expr_segs(sub_span, segs, "expr")
                    break

    def _record_expr_segs(span: Span, seg_targets: list[tuple[str, str]], ref_kind: str) -> None:
        src_text = source_texts.get(span.file, "")
        if not src_text:
            return
        parsed_segs = _split_ref_segments(src_text, span)
        if len(parsed_segs) == len(seg_targets):
            pairs = list(zip(parsed_segs, seg_targets))
        elif parsed_segs and len(seg_targets) == 1:
            pairs = [(parsed_segs[-1], seg_targets[0])]
        else:
            return
        for (_, s_start, s_end, _), (_, tgt_id) in pairs:
            key = (span.file, s_start, s_end, tgt_id)
            if key in indexed_expr_ref_keys:
                continue
            indexed_expr_ref_keys.add(key)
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

    for sym in symbols.values():
        param_shadow = {p.name for p in _collect_param_nodes(sym)}
        for aname, aspan in sym.expression_spans.items():
            if aname in sym.expressions:
                _index_expression_refs(sym.expressions[aname], aspan, sym, param_shadow)
        for ch in sym.node.children:
            if ch.kind in ("param", "assignment", "return_expr", "result_expr") and ch.props.get("is_expression"):
                ch_span = ch.props.get("expr_span")
                if isinstance(ch_span, Span):
                    # Binding expressions on a usage evaluate in the usage's scope (not shadowed by def params)
                    sh = param_shadow if sym.is_definition else set()
                    _index_expression_refs(str(ch.value), ch_span, sym, sh)

    # Evaluate constraint / assert constraint / require constraint usages:
    # - Standalone / usage-owned constraints evaluate once in their owner context.
    # - Definition-owned template constraints evaluate per concrete usage (including transitive specialization).
    # - Missing bodies or unresolved constraint definition types stay visible as `indeterminate` + `SYS-011`.
    def _eval_constraint_in_context(
        c_sym: SymbolEntry,
        eval_owner: SymbolEntry,
        usage_id: str,
    ) -> dict[str, Any]:
        asserted = ("assert" in c_sym.node.modifiers) or ("require" in c_sym.node.modifiers)
        negated = "not" in c_sym.node.modifiers
        declaration_id = c_sym.id
        result_id = declaration_id if usage_id == declaration_id else f"{usage_id}::{c_sym.name}"
        base_rec: dict[str, Any] = {
            "id": result_id,
            "declaration_id": declaration_id,
            "usage_id": usage_id,
            "qualified_name": c_sym.qualified_name,
            "name": c_sym.name,
            "asserted": asserted,
            "negated": negated,
            "span": c_sym.node.span.to_dict(),
        }

        if c_sym.id in unresolved_type_symbols:
            err_msg = f"Constraint '{c_sym.qualified_name}' references an unresolved constraint definition type"
            if asserted:
                semantic_diags.append(
                    SemanticDiagnostic(
                        code="SYS-011",
                        severity="error",
                        file=c_sym.node.span.file,
                        line=c_sym.node.span.line,
                        col=c_sym.node.span.col,
                        element_id=result_id,
                        message=err_msg,
                    )
                )
            return {**base_rec, "status": "indeterminate", "expression": None, "error": err_msg}

        cons_expr, lit_val, _, is_expr = _find_body_expr(c_sym)
        if not is_expr and lit_val is None:
            if asserted:
                err_msg = f"Asserted constraint '{c_sym.qualified_name}' has no evaluable body expression"
                semantic_diags.append(
                    SemanticDiagnostic(
                        code="SYS-011",
                        severity="error",
                        file=c_sym.node.span.file,
                        line=c_sym.node.span.line,
                        col=c_sym.node.span.col,
                        element_id=result_id,
                        message=err_msg,
                    )
                )
                return {**base_rec, "status": "indeterminate", "expression": None, "error": err_msg}
            return {**base_rec, "status": "unevaluated", "expression": None}

        try:
            # Evaluate usage bindings (`in x = ...`) in eval_owner's context
            env: dict[str, EvalValue] = {}
            for ch in c_sym.node.children:
                if ch.kind in ("param", "attribute", "feature", "assignment") and ch.name and ch.value is not None:
                    if ch.props.get("is_expression"):
                        env[ch.name] = _eval_expr_in_sym(str(ch.value), eval_owner, env, 1)
                    else:
                        env[ch.name] = _literal_to_eval_val(ch.value, ch.unit)
            # Fill any default parameters from constraint def supertypes
            for aid in c_sym.effective_supertypes:
                anc_sym = symbols.get(aid)
                if anc_sym and anc_sym.kind == "constraint" and anc_sym.is_definition:
                    for pnode in _collect_param_nodes(anc_sym):
                        if pnode.name not in env and pnode.value is not None:
                            if pnode.props.get("is_expression"):
                                env[pnode.name] = _eval_expr_in_sym(str(pnode.value), anc_sym, env, 1)
                            else:
                                env[pnode.name] = _literal_to_eval_val(pnode.value, pnode.unit)
            if is_expr and cons_expr is not None:
                eval_res = _eval_expr_in_sym(cons_expr, eval_owner, env, 0)
            else:
                eval_res = _literal_to_eval_val(lit_val, None)
            if not isinstance(eval_res, bool):
                raise ExprEvalError(
                    f"Constraint expression must evaluate to a boolean, got {type(eval_res).__name__}"
                )
            effective_ok = (not eval_res) if negated else eval_res
            status_str = "passed" if effective_ok else "failed"
            if asserted and not effective_ok:
                ctx_suffix = f" on usage '{usage_id}'" if usage_id != declaration_id else ""
                semantic_diags.append(
                    SemanticDiagnostic(
                        code="SYS-010",
                        severity="error",
                        file=c_sym.node.span.file,
                        line=c_sym.node.span.line,
                        col=c_sym.node.span.col,
                        element_id=result_id,
                        message=(
                            f"Asserted constraint '{c_sym.qualified_name}'{ctx_suffix} violated: "
                            f"{'not (' + cons_expr + ')' if (negated and cons_expr) else (cons_expr or '<expr>')}"
                        ),
                    )
                )
            return {**base_rec, "status": status_str, "expression": cons_expr}
        except ExprEvalError as exc:
            err_msg = f"Constraint '{c_sym.qualified_name}' evaluation error: {exc}"
            semantic_diags.append(
                SemanticDiagnostic(
                    code="SYS-011",
                    severity="error",
                    file=c_sym.node.span.file,
                    line=c_sym.node.span.line,
                    col=c_sym.node.span.col,
                    element_id=result_id,
                    message=err_msg,
                )
            )
            return {**base_rec, "status": "error", "expression": cons_expr, "error": str(exc)}

    def_constraints_by_owner: dict[str, list[SymbolEntry]] = {}
    local_constraints_by_owner: dict[str, set[str]] = {}
    for sym in symbols.values():
        if sym.kind == "constraint" and not sym.is_definition:
            parent_sym = symbols.get(sym.parent_id or "")
            if parent_sym is not None:
                local_constraints_by_owner.setdefault(parent_sym.id, set()).add(sym.name)
            if parent_sym is not None and parent_sym.is_definition:
                def_constraints_by_owner.setdefault(parent_sym.id, []).append(sym)
                sym.attributes["is_template_constraint"] = True
                sym.attributes["asserted"] = ("assert" in sym.node.modifiers) or ("require" in sym.node.modifiers)
                sym.attributes["declaration_id"] = sym.id
            else:
                usage_id = (
                    parent_sym.id
                    if (parent_sym is not None and parent_sym.kind != "package")
                    else sym.id
                )
                rec = _eval_constraint_in_context(sym, sym, usage_id)
                sym.attributes["constraint_status"] = rec["status"]
                sym.attributes["asserted"] = rec["asserted"]
                sym.attributes["negated"] = rec["negated"]
                sym.attributes["declaration_id"] = rec["declaration_id"]
                sym.attributes["usage_id"] = rec["usage_id"]
                if rec.get("expression"):
                    sym.attributes["expression"] = rec["expression"]
                if rec.get("error"):
                    sym.attributes["error"] = rec["error"]
                constraint_results.append(rec)

    # Evaluate inherited definition-owned constraints in each concrete usage's context (P1.1)
    instantiated_defs: set[str] = set()
    for u_sym in symbols.values():
        if u_sym.is_definition or u_sym.kind in ("package", "constraint", "calc") or not u_sym.effective_supertypes:
            continue
        seen_cnames = set(local_constraints_by_owner.get(u_sym.id, set()))
        for aid in u_sym.effective_supertypes:
            if aid in def_constraints_by_owner:
                instantiated_defs.add(aid)
            for c_sym in def_constraints_by_owner.get(aid, ()):
                if c_sym.name in seen_cnames:
                    continue
                seen_cnames.add(c_sym.name)
                rec = _eval_constraint_in_context(c_sym, u_sym, u_sym.id)
                u_sym.evaluated_constraints.append(rec)
                constraint_results.append(rec)

    # For uninstantiated definitions with broken/empty asserted template constraints, keep them visible too
    for def_id, c_list in def_constraints_by_owner.items():
        if def_id in instantiated_defs:
            continue
        for c_sym in c_list:
            asserted = ("assert" in c_sym.node.modifiers) or ("require" in c_sym.node.modifiers)
            if not asserted:
                continue
            cons_expr, lit_val, _, is_expr = _find_body_expr(c_sym)
            if c_sym.id in unresolved_type_symbols or (not is_expr and lit_val is None):
                rec = _eval_constraint_in_context(c_sym, c_sym, c_sym.id)
                c_sym.attributes["constraint_status"] = rec["status"]
                if rec.get("error"):
                    c_sym.attributes["error"] = rec["error"]
                constraint_results.append(rec)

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
            if item_ref and item_id is None and not is_standard_library_type(str(item_ref), _active_imports(scope, imports_by_scope)):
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
        calc_results=calc_results,
        constraint_results=constraint_results,
    )


def collect_project_sysml_files(source_dir: Path) -> list[Path]:
    """Canonical project source-set collector: all ``.sysml`` and ``.kerml`` files under ``source_dir``, sorted."""
    base = source_dir.parent if source_dir.is_file() else source_dir
    files = [
        p
        for p in base.rglob("*")
        if p.is_file() and p.suffix.lower() in (".sysml", ".kerml")
    ]
    return sorted(files, key=lambda p: p.relative_to(base).as_posix())


def resolve_path(entry_or_dir: Path) -> ResolvedModel:
    """Resolve the complete project ``.sysml``/``.kerml`` file set (or ``.kpar`` archive).

    Always resolves all ``.sysml`` and ``.kerml`` files in the verified project
    directory (or inside a verified ``.kpar`` project archive) so ``inspect``,
    ``model_context``, ``lint``, ``writer``, ``syson``, and ``lsp`` operate on
    the exact same multi-file source set.
    """
    if entry_or_dir.is_file() and entry_or_dir.suffix.lower() == ".kpar":
        from .kpar import read_kpar

        kpar = read_kpar(entry_or_dir)
        return resolve_files(kpar.sources)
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

        if sym.kind in ("part", "actor", "port", "struct", "class", "classifier"):
            cat = "component"
            nature = (
                "NODE"
                if _is_hardware_node(sym, resolved.symbols)
                else ("BEHAVIOR" if sym.kind in ("part", "struct") and not sym.is_definition else "UNSET")
            )
            prefix = "KerML" if sym.kind in ("struct", "class", "classifier") else "SysML"
            suffix = "" if prefix == "KerML" else ("Definition" if sym.is_definition else "Usage")
            sysml_type = f"{prefix}:{sym.kind.title()}{suffix}"
        elif sym.kind in ("action", "behavior", "function", "step"):
            cat = "function"
            nature = "UNSET"
            if sym.kind == "action":
                sysml_type = f"SysML:Action{'Definition' if sym.is_definition else 'Usage'}"
            else:
                sysml_type = f"KerML:{sym.kind.title()}"
        elif sym.kind == "requirement":
            cat = "requirement"
            nature = "UNSET"
            sysml_type = f"SysML:Requirement{'Definition' if sym.is_definition else 'Usage'}"
        elif sym.kind in ("item", "datatype"):
            cat = "item"
            nature = "UNSET"
            sysml_type = (
                f"SysML:Item{'Definition' if sym.is_definition else 'Usage'}"
                if sym.kind == "item"
                else "KerML:DataType"
            )
        elif sym.kind == "calc":
            cat = "calculation"
            nature = "UNSET"
            sysml_type = f"SysML:Calc{'Definition' if sym.is_definition else 'Usage'}"
        elif sym.kind == "constraint":
            cat = "constraint"
            nature = "UNSET"
            sysml_type = f"SysML:Constraint{'Definition' if sym.is_definition else 'Usage'}"
        else:
            continue

        attrs = dict(sym.attributes)
        if sym.units:
            attrs["_units"] = dict(sym.units)
        if sym.expressions:
            attrs["_expressions"] = dict(sym.expressions)
        if sym.node.short_name:
            attrs["short_name"] = sym.node.short_name
        if sym.node.doc:
            attrs["doc"] = sym.node.doc
        if sym.resolved_types:
            attrs["typed_by"] = list(sym.resolved_types)
        if sym.effective_supertypes:
            attrs["supertypes"] = list(sym.effective_supertypes)
            attrs["supertype_names"] = [
                resolved.symbols[sid].name for sid in sym.effective_supertypes if sid in resolved.symbols
            ]
            attrs["supertype_qnames"] = [
                resolved.symbols[sid].qualified_name for sid in sym.effective_supertypes if sid in resolved.symbols
            ]
        if sym.inherited_attributes:
            attrs["inherited_attributes"] = list(sym.inherited_attributes)
        if sym.inherited_ports:
            attrs["inherited_ports"] = list(sym.inherited_ports)
        if sym.evaluated_constraints:
            attrs["evaluated_constraints"] = list(sym.evaluated_constraints)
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
            elif src.kind == "part" and dst.kind == "part" and _is_hardware_node(dst, resolved.symbols):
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
