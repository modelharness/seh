"""SysML v2 ModelBackend adapter for standard ``.sysml`` textual models.

Implements the ``ModelBackend`` protocol using SEH's zero-dependency SysML v2
CST parser and semantic resolver — providing SysIDE-like syntax/semantic
validation, IR projection, viewpoint extraction, and federated composition with
Arcadia/Capella models out of the box.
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
from .resolver import ResolvedModel, extract_viewpoints as resolve_viewpoints, project_to_ir, resolve_path
from .writer import apply_sysmlv2_proposal


def _sysml_files_under(directory: Path) -> list[Path]:
    return sorted(p for p in directory.rglob("*.sysml") if p.is_file())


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

    def _load_target(self, root: Path, workcopy: str | None = None) -> tuple[Path, dict[str, str], str]:
        """Resolve entrypoint path, verified SHA-256 hashes, and display name."""
        root = root.resolve()
        cfg_file = root / "config/model.toml"
        if cfg_file.is_file():
            cfg = load_project_config(root, require_reference=workcopy is None)
            if workcopy is not None:
                from ...lifecycle import load_state

                folder, state, actual = load_state(root, workcopy, strict=False)
                entry = folder / "project" / state["entrypoint"]
                return entry, actual, cfg.name or entry.stem
            entry, actual = verify_reference(root, cfg.raw["reference_model"])
            return entry, actual, cfg.name

        # Mounted federated subsystem directory (no nested config/model.toml required)
        sysml_files = _sysml_files_under(root)
        if not sysml_files:
            raise InspectionError(f"No .sysml model files found under {root}")
        actual = hashes(root)
        return root, actual, root.name

    def inspect(self, root: Path, workcopy: str | None = None) -> dict[str, Any]:
        entry, before, model_name = self._load_target(root, workcopy=workcopy)
        source_dir = entry.parent if entry.is_file() else entry
        resolved = resolve_path(entry if entry.is_file() else source_dir)
        if hashes(source_dir) != before:
            raise InspectionError("Source .sysml files changed during inspection")

        elements = sorted(
            (
                {
                    "id": sym.id,
                    "name": sym.name,
                    "qualified_name": sym.qualified_name,
                    "type": f"sysml:{sym.kind}{'_def' if sym.is_definition else ''}",
                    "file": sym.node.span.file,
                    "line": sym.node.span.line,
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
        return {
            "schema_version": 1,
            "model": {
                "name": model_name,
                "id": f"sysmlv2:{digest(before)[:16]}",
                "backend": self.name,
                "entrypoint": rel_entry,
                "files": resolved.files,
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
            "checks": {
                "baseline_hashes": "passed",
                "inspection": "parsed_sysmlv2_cst",
                "syntax_valid": not resolved.syntax_diagnostics,
                "semantic_valid": not resolved.semantic_diagnostics,
                "source_unchanged": True,
                "engineering_validation": "not_run",
            },
            "warnings": [],
        }

    def model_context(self, root: Path, workcopy: str | None = None) -> dict[str, Any]:
        entry, before, _ = self._load_target(root, workcopy=workcopy)
        source_dir = entry.parent if entry.is_file() else entry
        resolved = resolve_path(entry if entry.is_file() else source_dir)
        if hashes(source_dir) != before:
            raise InspectionError("Source .sysml files changed while building evidence context")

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
            }
            if sym.parent_id and sym.parent_id in resolved.symbols:
                edges.append({"source": sym.parent_id, "target": sym.id, "relation": "contains"})
        for link in resolved.links:
            if "source" in link and "target" in link:
                edges.append({"source": link["source"], "target": link["target"], "relation": link["kind"]})

        return {
            "base_digest": digest(before),
            "backend": self.name,
            "nodes": nodes,
            "edges": edges,
            "unresolved_references": [d.to_dict() for d in resolved.semantic_diagnostics if d.code == "SYS-002"],
            "sysml_model": resolved,
        }

    def project(
        self,
        context: dict[str, Any],
        *,
        model_id: str = DEFAULT_MODEL_ID,
    ) -> ArchitectureGraph:
        resolved = context.get("sysml_model")
        if not isinstance(resolved, ResolvedModel):
            raise InspectionError("SysMLv2Backend.project requires a context created by SysMLv2Backend.model_context")
        return project_to_ir(resolved, model_digest=str(context["base_digest"]), model_id=model_id)

    def extract_viewpoints(
        self,
        context: dict[str, Any],
    ) -> tuple[dict[str, Any], list[str]]:
        resolved = context.get("sysml_model")
        if not isinstance(resolved, ResolvedModel):
            raise InspectionError("SysMLv2Backend.extract_viewpoints requires a SysML v2 context")
        return resolve_viewpoints(resolved)

    def apply_proposal(
        self,
        root: Path,
        records: dict[str, Any],
        proposal: dict[str, Any],
        workcopy: str,
        source_workcopy: str | None = None,
        *,
        allow_draft: bool = False,
    ) -> dict[str, Any]:
        return apply_sysmlv2_proposal(
            root,
            records,
            proposal,
            workcopy,
            source_workcopy,
            allow_draft=allow_draft,
        )
