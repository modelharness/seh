"""SysML v2 ModelBackend adapter for standard ``.sysml`` textual models.

Guarantees:
- Unified multi-file project resolution: all ``.sysml`` files in the verified
  project directory are resolved together; ``files_verified`` and
  ``files_analyzed`` are reported separately.
- Pure JSON-serializable ``model_context``: parsed ``ResolvedModel`` instances
  remain in an in-memory cache keyed by ``base_digest`` so workflow/audit
  serialization never fails on non-JSON Python objects.
"""
from __future__ import annotations

from collections import Counter
from pathlib import Path
import platform
from typing import Any

from ...evidence import digest
from ...inspection import InspectionError, hashes, verify_reference
from ...ir import ArchitectureGraph, DEFAULT_MODEL_ID
from ..base import BackendCapabilities, load_project_config
from .kpar import kpar_verified_hashes, read_kpar
from .resolver import (
    ResolvedModel,
    collect_project_sysml_files,
    extract_viewpoints as resolve_viewpoints,
    project_to_ir,
    resolve_path,
)
from .writer import apply_sysmlv2_proposal

# Process-local cache of parsed ResolvedModel objects keyed by deterministic base_digest.
# Keeps `model_context` 100% JSON-serializable for workflow runs and audit chains.
_RESOLVED_CACHE: dict[str, ResolvedModel] = {}


def cache_resolved_model(base_digest: str, resolved: ResolvedModel) -> None:
    """Store a parsed ResolvedModel in the in-memory cache (bounded to 64 entries)."""
    if len(_RESOLVED_CACHE) >= 64 and base_digest not in _RESOLVED_CACHE:
        _RESOLVED_CACHE.pop(next(iter(_RESOLVED_CACHE)))
    _RESOLVED_CACHE[base_digest] = resolved


def get_resolved_model(context: dict[str, Any]) -> ResolvedModel:
    """Retrieve the parsed ResolvedModel corresponding to a JSON-serializable SysML v2 context."""
    base_digest = str(context.get("base_digest", ""))
    cached = _RESOLVED_CACHE.get(base_digest)
    if cached is not None:
        return cached
    raise InspectionError(
        f"Resolved SysML v2 model for digest '{base_digest[:16]}' is not in memory; "
        "call SysMLv2Backend.model_context(root, workcopy) first."
    )


class SysMLv2Backend:
    """ModelBackend implementation for OMG SysML v2 textual models (``.sysml``)."""

    name: str = "sysmlv2"
    capabilities: BackendCapabilities = BackendCapabilities(
        supports_layers=False,
        supports_native_validation=False,
        supports_native_diagrams=False,
        supports_bounded_edits=True,
        supports_federated_subsystems=True,
    )

    def _load_target(self, root: Path, workcopy: str | None = None) -> tuple[Path, Path, dict[str, str], str]:
        """Return ``(entry, source_dir_or_kpar, verified_hashes, model_name)``."""
        root = root.resolve()
        # Direct .kpar archive mount (e.g. federated subsystem pointing to a .kpar file)
        if root.is_file() and root.suffix.lower() == ".kpar":
            kpar = read_kpar(root)
            return root, root, kpar_verified_hashes(kpar), kpar.name

        cfg_file = root / "config/model.toml"
        if cfg_file.is_file():
            cfg = load_project_config(root, require_reference=workcopy is None)
            if workcopy is not None:
                from ...lifecycle import load_state

                folder, state, actual = load_state(root, workcopy, strict=False)
                project_dir = folder / "project"
                entry = project_dir / state["entrypoint"]
                if entry.is_file() and entry.suffix.lower() == ".kpar":
                    kpar = read_kpar(entry)
                    merged = dict(actual)
                    merged.update(kpar_verified_hashes(kpar))
                    return entry, entry, merged, cfg.name or kpar.name
                return entry, project_dir, actual, cfg.name or entry.stem
            entry, actual = verify_reference(root, cfg.raw["reference_model"])
            if entry.is_file() and entry.suffix.lower() == ".kpar":
                kpar = read_kpar(entry)
                merged = dict(actual)
                merged.update(kpar_verified_hashes(kpar))
                return entry, entry, merged, cfg.name or kpar.name
            return entry, entry.parent, actual, cfg.name

        # Mounted federated subsystem directory (no nested config/model.toml required)
        sysml_files = collect_project_sysml_files(root)
        if not sysml_files:
            raise InspectionError(f"No .sysml or .kerml model files found under {root}")
        actual = hashes(root)
        return root, root, actual, root.name

    @staticmethod
    def _recheck_hashes(source_target: Path, before: dict[str, str]) -> bool:
        if source_target.is_file() and source_target.suffix.lower() == ".kpar":
            fresh = kpar_verified_hashes(read_kpar(source_target))
            return all(before.get(k) == v for k, v in fresh.items())
        return hashes(source_target) == before

    def inspect(self, root: Path, workcopy: str | None = None) -> dict[str, Any]:
        entry, source_dir, before, model_name = self._load_target(root, workcopy=workcopy)
        resolved = resolve_path(source_dir)
        if not self._recheck_hashes(source_dir, before):
            raise InspectionError("Source .sysml/.kerml/.kpar files changed during inspection")

        base_digest = digest(before)
        cache_resolved_model(base_digest, resolved)

        elements = sorted(
            (
                {
                    "id": sym.id,
                    "name": sym.name,
                    "qualified_name": sym.qualified_name,
                    "type": f"sysml:{sym.kind}{'_def' if sym.is_definition else ''}",
                    "file": sym.node.span.file,
                    "line": sym.node.span.line,
                    "has_explicit_id": sym.has_explicit_id,
                }
                for sym in resolved.symbols.values()
            ),
            key=lambda item: (item["type"], item["id"]),
        )
        type_counts = dict(sorted(Counter(e["type"] for e in elements).items()))
        rel_entry = (
            entry.relative_to(root.resolve()).as_posix()
            if entry.is_relative_to(root.resolve())
            else entry.name
        )
        files_verified = sorted(before.keys())
        files_analyzed = list(resolved.files)
        return {
            "schema_version": 1,
            "model": {
                "name": model_name,
                "id": f"sysmlv2:{base_digest[:16]}",
                "backend": self.name,
                "entrypoint": rel_entry,
                "files": files_analyzed,
                "files_verified": files_verified,
                "files_analyzed": files_analyzed,
            },
            "environment": {"python": platform.python_version(), "parser": "seh.backends.sysmlv2"},
            "layers": {},
            "element_count": len(elements),
            "diagram_count": 0,
            "type_counts": type_counts,
            "elements": elements,
            "resources": [{"path": path, "sha256": sha} for path, sha in before.items()],
            "syntax_diagnostics": [d.to_dict() for d in resolved.syntax_diagnostics],
            "semantic_diagnostics": [d.to_dict() for d in resolved.semantic_diagnostics],
            "calc_results": list(resolved.calc_results),
            "constraint_results": list(resolved.constraint_results),
            "checks": {
                "baseline_hashes": "passed",
                "inspection": "parsed_sysmlv2_cst",
                "syntax_valid": not resolved.syntax_diagnostics,
                "semantic_valid": not resolved.semantic_diagnostics,
                "source_unchanged": True,
                "native_sysml_validation": "not_run",
                "engineering_validation": "not_run",
            },
            "warnings": [],
        }

    def model_context(self, root: Path, workcopy: str | None = None) -> dict[str, Any]:
        _, source_dir, before, _ = self._load_target(root, workcopy=workcopy)
        resolved = resolve_path(source_dir)
        if not self._recheck_hashes(source_dir, before):
            raise InspectionError("Source .sysml/.kerml/.kpar files changed while building evidence context")

        base_digest = digest(before)
        cache_resolved_model(base_digest, resolved)

        nodes: dict[str, dict[str, Any]] = {}
        edges: list[dict[str, str]] = []
        for sym in resolved.symbols.values():
            nodes[sym.id] = {
                "id": sym.id,
                "name": sym.name,
                "type": f"sysml:{sym.kind}{'_def' if sym.is_definition else ''}",
                "resource": sym.node.span.file,
                "nature": "UNSET",
                "qualified_name": sym.qualified_name,
                "has_explicit_id": sym.has_explicit_id,
            }
            if sym.parent_id and sym.parent_id in resolved.symbols:
                edges.append({"source": sym.parent_id, "target": sym.id, "relation": "contains"})
        for link in resolved.links:
            if "source" in link and "target" in link:
                edges.append({"source": link["source"], "target": link["target"], "relation": link["kind"]})

        # Strictly JSON-serializable summary (no Python objects in context!)
        return {
            "base_digest": base_digest,
            "backend": self.name,
            "nodes": nodes,
            "edges": edges,
            "unresolved_references": [d.to_dict() for d in resolved.semantic_diagnostics if d.code == "SYS-002"],
            "sysml_summary": {
                "files_verified": sorted(before.keys()),
                "files_analyzed": list(resolved.files),
                "artifact_hashes": dict(sorted(before.items())),
                "element_count": len(resolved.symbols),
                "link_count": len(resolved.links),
                "syntax_diagnostics": [d.to_dict() for d in resolved.syntax_diagnostics],
                "semantic_diagnostics": [d.to_dict() for d in resolved.semantic_diagnostics],
                "calc_results": list(resolved.calc_results),
                "constraint_results": list(resolved.constraint_results),
            },
        }

    def project(
        self,
        context: dict[str, Any],
        *,
        model_id: str = DEFAULT_MODEL_ID,
    ) -> ArchitectureGraph:
        resolved = get_resolved_model(context)
        return project_to_ir(resolved, model_digest=str(context["base_digest"]), model_id=model_id)

    def extract_viewpoints(
        self,
        context: dict[str, Any],
    ) -> tuple[dict[str, Any], list[str]]:
        resolved = get_resolved_model(context)
        return resolve_viewpoints(resolved)

    def apply_proposal(
        self,
        root: Path,
        records: dict[str, Any] | None,
        proposal: dict[str, Any],
        workcopy: str,
        source_workcopy: str | None = None,
        *,
        allow_draft: bool = False,
        standalone: bool = False,
    ) -> dict[str, Any]:
        return apply_sysmlv2_proposal(
            root,
            records,
            proposal,
            workcopy,
            source_workcopy,
            allow_draft=allow_draft,
            standalone=standalone,
        )
