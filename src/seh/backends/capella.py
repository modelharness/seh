"""Eclipse Capella / Arcadia ModelBackend adapter.

Wraps SEH's proven Capella/py-capellambse inspection, semantic graph extraction,
Arcadia projection, behavioral viewpoint extraction, and bounded change
application behind the backend-neutral ``ModelBackend`` protocol.
"""
from __future__ import annotations

from pathlib import Path
from typing import Any

from .. import architecture, changes, evidence, inspection, viewpoints
from ..ir import ARCADIA_LAYERS, ArchitectureGraph, DEFAULT_MODEL_ID
from .base import BackendCapabilities


class CapellaBackend:
    """ModelBackend implementation for Eclipse Capella 7.1.0 / Arcadia projects."""

    name: str = "capella"
    capabilities: BackendCapabilities = BackendCapabilities(
        supports_layers=True,
        supports_native_validation=True,
        supports_native_diagrams=True,
        supports_bounded_edits=True,
        supports_federated_subsystems=True,
    )

    def inspect(self, root: Path, workcopy: str | None = None) -> dict[str, Any]:
        return inspection.inspect_capella_project(root, workcopy=workcopy)

    def model_context(self, root: Path, workcopy: str | None = None) -> dict[str, Any]:
        return evidence.capella_model_context(root, workcopy=workcopy)

    def project(
        self,
        context: dict[str, Any],
        *,
        model_id: str = DEFAULT_MODEL_ID,
    ) -> ArchitectureGraph:
        elements, relations, issues = architecture.project(context, model_id=model_id)
        vp_data, vp_issues = viewpoints.extract(context)
        return ArchitectureGraph.from_projection(
            backend=self.name,
            model_digest=str(context["base_digest"]),
            elements=elements,
            relations=relations,
            issues=[*issues, *vp_issues],
            viewpoints=vp_data,
            unresolved_references=list(context.get("unresolved_references", [])),
            layers=ARCADIA_LAYERS,
            model_id=model_id,
        )

    def extract_viewpoints(
        self,
        context: dict[str, Any],
    ) -> tuple[dict[str, Any], list[str]]:
        return viewpoints.extract(context)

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
        return changes.apply_change(
            root,
            records,
            proposal,
            workcopy,
            source_workcopy,
            allow_draft=allow_draft,
        )
