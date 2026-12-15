"""Semantic symbol resolution and canonical IR projection for SysML v2 models.

Transforms span-tracked CSTs from ``parser.py`` into a resolved semantic graph:
- Lexically scoped symbol table with ``import Pkg::*`` and dotted port lookup.
- Explicit ``@seh::id`` metadata override or stable qualified-name identity.
- Attribute/unit extraction (``compute_mmac_s``, ``ram_kib``, ``wcet_ms``, etc.).
- Projection into SEH's canonical ``ArchitectureGraph`` IR (components,
  ``#hardware`` nodes, functions/actions, ports, flows, connections,
  allocations, deployments, requirements, states, and use cases).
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
    attributes: dict[str, Any] = field(default_factory=dict)
    units: dict[str, str] = field(default_factory=dict)
    resolved_types: list[str] = field(default_factory=list)
    resolved_specializes: list[str] = field(default_factory=list)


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

    def to_dict(self) -> dict[str, Any]:
        return {
            "code": self.code,
            "severity": self.severity,
            "file": self.file,
            "line": self.line,
            "col": self.col,
            "element_id": self.element_id,
            "message": self.message,
        }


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
    links: list[dict[str, Any]]  # resolved allocate/flow/connect/perform/satisfy/verify/transition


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
    {"Real", "Integer", "Boolean", "String", "ScalarValues::Real", "ScalarValues::Integer",
     "ScalarValues::Boolean", "ScalarValues::String", "ISQ", "SI"}
)


def _explicit_seh_id(node: SysMLNode) -> str | None:
    """Read an optional ``@seh::id { value = "..."; }`` override from child annotations."""
    for child in node.children:
        if child.kind == "metadata_annotation" and child.name in ("seh::id", "id"):
            for inner in child.children:
                if inner.kind in ("assignment", "attribute") and inner.name in ("value", "id") and isinstance(inner.value, str):
                    return inner.value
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

    for rel_path, text in sources:
        pr = parse_text(text, rel_path)
        parse_results.append(pr)
        syntax_diags.extend(pr.diagnostics)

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
            # Inline `perform action foo : Bar { ... }` also declares a local action usage if named!
            if node.kind == "perform" and node.props.get("inline_action") and node.name:
                qname = f"{scope}::{node.name}" if scope else node.name
                if qname not in by_qname:
                    eid = _explicit_seh_id(node) or qname
                    entry = SymbolEntry(
                        id=eid,
                        qualified_name=qname,
                        name=node.name,
                        kind="action",
                        is_definition=False,
                        node=node,
                        parent_id=parent_id,
                        scope=scope,
                    )
                    symbols[eid] = entry
                    by_qname[qname] = eid
                    for child in node.children:
                        visit(child, qname, eid)
            return

        # `interface` or `connection` with `connect a to b` acts as a link AND optional element.
        if node.kind in ("interface", "connection") and not node.is_definition and "source" in node.props:
            raw_links.append((scope, parent_id, node))
            return

        if node.kind in _NAMED_KINDS and node.name:
            qname = f"{scope}::{node.name}" if scope else node.name
            eid = _explicit_seh_id(node) or qname
            if qname in by_qname:
                semantic_diags.append(
                    SemanticDiagnostic(
                        code="SYS-008",
                        severity="error",
                        file=node.span.file,
                        line=node.span.line,
                        col=node.span.col,
                        element_id=eid,
                        message=f"Duplicate qualified SysML v2 symbol '{qname}'",
                    )
                )
            else:
                entry = SymbolEntry(
                    id=eid,
                    qualified_name=qname,
                    name=node.name,
                    kind=node.kind,
                    is_definition=node.is_definition,
                    node=node,
                    parent_id=parent_id,
                    scope=scope,
                )
                symbols[eid] = entry
                by_qname[qname] = eid
                if node.short_name:
                    by_short[node.short_name] = eid
                for child in node.children:
                    visit(child, qname, eid)
            return

        for child in node.children:
            visit(child, scope, parent_id)

    for pr in parse_results:
        for top in pr.nodes:
            visit(top, "", None)

    # Helper: resolve a reference string (qualified, local, imported, short-name, or dotted path `a.b`).
    def resolve_ref(ref: str, scope: str) -> str | None:
        ref = ref.strip()
        if not ref:
            return None
        if ref in symbols:
            return ref
        if ref in by_qname:
            return by_qname[ref]
        if ref in by_short:
            return by_short[ref]

        # Dotted feature chain: e.g. `dsp.pcm_in` or `afe.audio_out`
        if "." in ref:
            head, *rest = ref.split(".")
            cur_id = resolve_ref(head, scope)
            if cur_id is None:
                return None
            for seg in rest:
                cur_sym = symbols[cur_id]
                # 1. Direct child of cur_sym
                cand = f"{cur_sym.qualified_name}::{seg}"
                if cand in by_qname:
                    cur_id = by_qname[cand]
                    continue
                # 2. Child of cur_sym's type definition(s) or specializations
                found: str | None = None
                for type_ref in (*cur_sym.node.typed_by, *cur_sym.node.specializes):
                    type_id = resolve_ref(type_ref, cur_sym.scope)
                    if type_id is not None:
                        t_sym = symbols[type_id]
                        t_cand = f"{t_sym.qualified_name}::{seg}"
                        if t_cand in by_qname:
                            found = by_qname[t_cand]
                            break
                if found is None:
                    return None
                cur_id = found
            return cur_id

        # Walk enclosing lexical scopes + their wildcard/direct imports
        parts = scope.split("::") if scope else []
        for depth in range(len(parts), -1, -1):
            prefix = "::".join(parts[:depth])
            cand = f"{prefix}::{ref}" if prefix else ref
            if cand in by_qname:
                return by_qname[cand]
            for imp in imports_by_scope.get(prefix, []):
                if imp.endswith("::*") or imp.endswith("::**"):
                    base = imp.rsplit("::", 1)[0]
                    imp_cand = f"{base}::{ref}"
                    if imp_cand in by_qname:
                        return by_qname[imp_cand]
                elif imp.rsplit("::", 1)[-1] == ref and imp in by_qname:
                    return by_qname[imp]
        return None

    # Pass 2: Resolve typing (:), specialization (:>), and port item_types.
    for sym in symbols.values():
        for tref in sym.node.typed_by:
            if tref in _BUILTIN_TYPES:
                continue
            tid = resolve_ref(tref, sym.scope)
            if tid is None:
                semantic_diags.append(
                    SemanticDiagnostic(
                        code="SYS-002",
                        severity="error",
                        file=sym.node.span.file,
                        line=sym.node.span.line,
                        col=sym.node.span.col,
                        element_id=sym.id,
                        message=f"Unresolved type reference '{tref}' on {sym.kind} '{sym.qualified_name}'",
                    )
                )
            else:
                sym.resolved_types.append(tid)
        for sref in sym.node.specializes:
            sid = resolve_ref(sref, sym.scope)
            if sid is None:
                semantic_diags.append(
                    SemanticDiagnostic(
                        code="SYS-002",
                        severity="error",
                        file=sym.node.span.file,
                        line=sym.node.span.line,
                        col=sym.node.span.col,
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
                    # Look for `in item` / `out item` children inside the port def
                    for child in tsym.node.children:
                        if child.kind == "item" and child.typed_by:
                            sym.attributes["item_type"] = child.typed_by[0].rsplit("::", 1)[-1]
                            if not sym.node.direction and child.direction:
                                d = child.direction
                                if sym.node.conjugated and d in ("in", "out"):
                                    d = "out" if d == "in" else "in"
                                sym.attributes["direction"] = d
                            break

    # Pass 3: Resolve relationships (allocate, perform, flow, interface/connection, satisfy, verify, transition).
    links: list[dict[str, Any]] = []
    for idx, (scope, parent_id, node) in enumerate(raw_links, start=1):
        lid = _explicit_seh_id(node) or f"{scope or 'root'}::{node.kind}#{idx}"
        span: Span = node.span

        if node.kind == "allocate":
            src_ref = str(node.props.get("source", ""))
            dst_ref = str(node.props.get("target", ""))
            src_id = resolve_ref(src_ref, scope)
            dst_id = resolve_ref(dst_ref, scope)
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
            act_id = resolve_ref(node.name, scope)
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
            src_id = resolve_ref(src_ref, scope)
            dst_id = resolve_ref(dst_ref, scope)
            item_ref = node.props.get("item_type")
            item_id = resolve_ref(str(item_ref), scope) if item_ref else None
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
                        file=span.file,
                        line=span.line,
                        col=span.col,
                        element_id=lid,
                        message=f"Unresolved flow item type '{item_ref}'",
                    )
                )
            links.append(
                {
                    "id": lid,
                    "kind": node.kind,
                    "source": src_id,
                    "target": dst_id,
                    "name": node.name,
                    "item_type": str(item_ref).rsplit("::", 1)[-1] if item_ref else None,
                    "item_id": item_id,
                    "span": span.to_dict(),
                }
            )

        elif node.kind in ("satisfy", "verify"):
            req_ref = str(node.props.get("requirement", ""))
            tgt_ref = str(node.props.get("target", ""))
            req_id = resolve_ref(req_ref, scope)
            tgt_id = resolve_ref(tgt_ref, scope) if tgt_ref else parent_id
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
            src_id = resolve_ref(src_ref, scope)
            dst_id = resolve_ref(dst_ref, scope)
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
            tgt_id = resolve_ref(tgt_ref, scope)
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
    )


def resolve_path(entry: Path) -> ResolvedModel:
    """Resolve either a single ``.sysml`` file or all ``.sysml`` files under a directory."""
    if entry.is_file():
        root = entry.parent
        files = [entry]
    else:
        root = entry
        files = sorted(p for p in entry.rglob("*.sysml") if p.is_file())
    sources = [(p.relative_to(root).as_posix(), p.read_text(encoding="utf-8")) for p in files]
    return resolve_files(sources)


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

    # 1. Project components (parts, actors, ports), functions (actions), requirements, items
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

    # 2. Project links into canonical SEH relations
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

    # 3. Extract behavioral viewpoints (use cases -> capabilities, states -> machines)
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
            # A state with child states/transitions acts as a StateMachine container.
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
