"""Tests for Phase 1 canonical Architecture IR, ModelBackend registry, and federated composition."""
from __future__ import annotations

import json
from pathlib import Path
import shutil
from typing import Any

import pytest

from seh import backends, evidence, inspection, ir
from seh.backends import (
    BackendCapabilities,
    CapellaBackend,
    ModelBackend,
    backend_for_project,
    get_backend,
    list_backends,
    load_federated_graph,
    load_project_config,
    register_backend,
    unregister_backend,
)
from seh.inspection import InspectionError
from seh.ir import ArchitectureGraph, BoundaryBinding, compose

REPO = Path(__file__).resolve().parents[1]


class _MockSysMLv2Backend:
    """Minimal in-memory SysML v2 backend stub verifying backend dispatch & federation."""

    name: str = "sysmlv2_stub"
    capabilities: BackendCapabilities = BackendCapabilities(
        supports_layers=False,
        supports_native_validation=False,
        supports_native_diagrams=False,
        supports_bounded_edits=True,
        supports_federated_subsystems=True,
    )

    def inspect(self, root: Path, workcopy: str | None = None) -> dict[str, Any]:
        cfg = load_project_config(root)
        return {
            "schema_version": 1,
            "model": {"name": cfg.name, "backend": self.name, "entrypoint": cfg.entrypoint},
            "element_count": 2,
            "checks": {"source_unchanged": True},
        }

    def model_context(self, root: Path, workcopy: str | None = None) -> dict[str, Any]:
        # Supports either a full project root or a mounted subsystem directory.
        sysml_files = sorted(root.glob("*.sysml"))
        digest_seed = [p.read_text(encoding="utf-8") for p in sysml_files] or [root.name]
        return {
            "base_digest": evidence.digest(digest_seed),
            "nodes": {
                "sysml::dsp_root": {
                    "id": "sysml::dsp_root",
                    "name": "AudioDSPSubsystem",
                    "type": "sysml:PartDefinition",
                    "category": "component",
                    "attributes": {"compute_mmac_s": 90.0, "ram_kib": 384.0},
                },
                "sysml::dsp_pcm_in": {
                    "id": "sysml::dsp_pcm_in",
                    "name": "pcm_in",
                    "type": "sysml:PortUsage",
                    "category": "component",
                    "parent": "sysml::dsp_root",
                    "attributes": {"direction": "in", "item_type": "AudioFramePCM"},
                },
                "sysml::dsp_filter": {
                    "id": "sysml::dsp_filter",
                    "name": "runFilter",
                    "type": "sysml:ActionUsage",
                    "category": "function",
                    "parent": "sysml::dsp_root",
                    "attributes": {"wcet_ms": 1.8},
                },
            },
            "edges": [
                {"source": "sysml::dsp_root", "target": "sysml::dsp_filter", "relation": "allocate"}
            ],
            "unresolved_references": [],
        }

    def project(
        self,
        context: dict[str, Any],
        *,
        model_id: str = ir.DEFAULT_MODEL_ID,
    ) -> ArchitectureGraph:
        elements = {
            uid: {
                "id": uid,
                "name": node["name"],
                "type": node["type"],
                "category": node["category"],
                "parent": node.get("parent"),
                "layer": None,
                "attributes": node.get("attributes", {}),
            }
            for uid, node in context["nodes"].items()
        }
        relations = [
            {
                "id": "sysml::alloc_1",
                "type": "SysMLAllocation",
                "name": "allocate runFilter",
                "source": "sysml::dsp_root",
                "target": "sysml::dsp_filter",
                "layer": None,
            }
        ]
        return ArchitectureGraph.from_projection(
            backend=self.name,
            model_digest=context["base_digest"],
            elements=elements,
            relations=relations,
            layers=(),
            model_id=model_id,
        )

    def extract_viewpoints(self, context: dict[str, Any]) -> tuple[dict[str, Any], list[str]]:
        return {"scenarios": {}, "machines": {}, "capabilities": {}}, []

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
        return {"status": "stubbed", "workcopy": workcopy}


def test_capella_backend_registered_and_satisfies_protocol() -> None:
    listed = list_backends()
    assert "capella" in listed
    assert listed["capella"]["capabilities"]["supports_layers"] is True
    assert listed["capella"]["capabilities"]["supports_native_validation"] is True

    backend = get_backend("capella")
    assert isinstance(backend, CapellaBackend)
    assert isinstance(backend, ModelBackend)

    cfg, resolved = backend_for_project(REPO)
    assert cfg.backend == "capella"
    assert cfg.name == "Generic System"
    assert cfg.subsystems == ()
    assert resolved.name == "capella"

    inv = backend.inspect(REPO)
    assert inv["model"]["backend"] == "capella"
    assert inv["model"]["name"] == "Generic System"

    ctx = backend.model_context(REPO)
    graph = backend.project(ctx)
    assert graph.backend == "capella"
    assert graph.model_id == "system"
    assert graph.layers == ("OA", "SA", "LA", "PA")
    assert graph.elements
    assert all(e["model_id"] == "system" for e in graph.elements.values())
    assert all(r["model_id"] == "system" for r in graph.relations)
    assert graph.to_dict()["schema_version"] == ir.IR_SCHEMA_VERSION


def test_custom_backend_registration_and_dispatch(tmp_path: Path) -> None:
    stub = _MockSysMLv2Backend()
    register_backend(stub, replace=True)
    try:
        (tmp_path / "config").mkdir()
        (tmp_path / "model").mkdir()
        (tmp_path / "model/demo.sysml").write_text("package Demo {}\n", encoding="utf-8")
        (tmp_path / "config/model-manifest.json").write_text('{"files": []}\n', encoding="utf-8")
        (tmp_path / "config/model.toml").write_text(
            '[reference_model]\n'
            'backend = "sysmlv2_stub"\n'
            'name = "Demo SysML v2"\n'
            'entrypoint = "model/demo.sysml"\n'
            'manifest = "config/model-manifest.json"\n',
            encoding="utf-8",
        )

        inv = inspection.inspect_project(tmp_path)
        assert inv["model"]["backend"] == "sysmlv2_stub"
        assert inv["model"]["name"] == "Demo SysML v2"

        ctx = evidence.model_context(tmp_path)
        assert "sysml::dsp_root" in ctx["nodes"]

        graph = load_federated_graph(tmp_path)
        assert graph.backend == "sysmlv2_stub"
        assert graph.layers == ()
        assert graph.elements["sysml::dsp_root"]["layer"] is None
        assert graph.elements["sysml::dsp_root"]["attributes"]["compute_mmac_s"] == 90.0
    finally:
        unregister_backend(stub.name)

    with pytest.raises(InspectionError, match="Unknown model backend"):
        get_backend("sysmlv2_stub")


def test_federated_arcadia_system_plus_sysmlv2_subsystem_composition(tmp_path: Path) -> None:
    # Copy Generic System fixture into an isolated temp project and mount a SysML v2 subsystem.
    shutil.copytree(REPO / "model/Generic System", tmp_path / "model/Generic System")
    shutil.copytree(REPO / "config", tmp_path / "config")

    # Find a real PA PhysicalComponent UUID in Generic System to refine with SysML v2.
    cap = get_backend("capella")
    base_ctx = cap.model_context(tmp_path)
    base_graph = cap.project(base_ctx)
    pa_comp_id = next(
        uid
        for uid, elem in base_graph.elements.items()
        if elem["layer"] == "PA" and elem["category"] == "component" and not elem.get("is_actor")
    )

    (tmp_path / "subsystems/audio_dsp").mkdir(parents=True)
    (tmp_path / "subsystems/audio_dsp/audio_dsp.sysml").write_text(
        "package AudioDSP { part def AudioDSPSubsystem {} }\n", encoding="utf-8"
    )
    (tmp_path / "config/audio_dsp_boundary.json").write_text(
        json.dumps(
            {
                "bindings": [
                    {
                        "id": "BIND-IF-PCM-IN",
                        "kind": "interface_flow",
                        "system_element_id": pa_comp_id,
                        "subsystem_element_id": "sysml::dsp_pcm_in",
                        "expected_item_type": "AudioFramePCM",
                        "description": "Capella PA PCM exchange binds to SysML v2 pcm_in port",
                    }
                ]
            },
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )

    model_toml = (tmp_path / "config/model.toml").read_text(encoding="utf-8")
    model_toml += (
        "\n[[subsystems]]\n"
        'id = "audio_dsp"\n'
        'backend = "sysmlv2_stub"\n'
        'entrypoint = "subsystems/audio_dsp/audio_dsp.sysml"\n'
        f'refines_component_id = "{pa_comp_id}"\n'
        'root_element_id = "sysml::dsp_root"\n'
        'boundary_contract = "config/audio_dsp_boundary.json"\n'
    )
    (tmp_path / "config/model.toml").write_text(model_toml, encoding="utf-8")

    stub = _MockSysMLv2Backend()
    register_backend(stub, replace=True)
    try:
        cfg = load_project_config(tmp_path)
        assert cfg.backend == "capella"
        assert len(cfg.subsystems) == 1
        assert cfg.subsystems[0].model_id == "subsys:audio_dsp"

        fed = load_federated_graph(tmp_path)
        assert fed.backend == "federated"
        assert fed.issues == []
        assert len(fed.subsystems) == 1
        assert fed.subsystems[0]["backend"] == "sysmlv2_stub"
        assert pa_comp_id in fed.elements
        assert "sysml::dsp_root" in fed.elements
        assert fed.elements[pa_comp_id]["model_id"] == "system"
        assert fed.elements["sysml::dsp_root"]["model_id"] == "subsys:audio_dsp"

        boundary_rels = {r["id"]: r for r in fed.relations if r["backend"] == "federated"}
        assert boundary_rels["BIND-REFINE-audio_dsp"]["type"] == "BoundaryRefinement"
        assert boundary_rels["BIND-REFINE-audio_dsp"]["source"] == "sysml::dsp_root"
        assert boundary_rels["BIND-REFINE-audio_dsp"]["target"] == pa_comp_id
        assert boundary_rels["BIND-IF-PCM-IN"]["type"] == "BoundaryInterfaceLink"
        assert boundary_rels["BIND-IF-PCM-IN"]["source"] == "sysml::dsp_pcm_in"
    finally:
        unregister_backend(stub.name)


def test_compose_detects_boundary_drift_and_collisions() -> None:
    root = ArchitectureGraph.from_projection(
        backend="capella",
        model_digest="d-root",
        elements={"SYS-1": {"id": "SYS-1", "name": "DSP Node", "type": "PhysicalComponent", "category": "component", "layer": "PA"}},
        relations=[],
        layers=("OA", "SA", "LA", "PA"),
        model_id="system",
    )
    sub = ArchitectureGraph.from_projection(
        backend="sysmlv2",
        model_digest="d-sub",
        elements={
            "SYS-1": {"id": "SYS-1", "name": "Collision", "type": "PartDef", "category": "component"},
            "SUB-PORT": {
                "id": "SUB-PORT",
                "name": "pcm_in",
                "type": "PortUsage",
                "category": "component",
                "attributes": {"item_type": "WrongFrameType"},
            },
        },
        relations=[],
        model_id="subsys:dsp",
    )
    bindings = [
        BoundaryBinding(
            id="BIND-DRIFT",
            subsystem_model_id="subsys:dsp",
            system_element_id="SYS-1",
            subsystem_element_id="SUB-PORT",
            kind="interface_flow",
            expected_item_type="AudioFramePCM",
        ),
        BoundaryBinding(
            id="BIND-MISSING",
            subsystem_model_id="subsys:dsp",
            system_element_id="NO-SUCH-SYS",
            subsystem_element_id="SUB-PORT",
            kind="refines_component",
        ),
    ]
    fed = compose(root, [sub], bindings)
    assert any("Element ID collision" in msg for msg in fed.issues)
    assert any("Boundary contract mismatch" in msg for msg in fed.issues)
    assert any("missing system element 'NO-SUCH-SYS'" in msg for msg in fed.issues)


def test_load_project_config_rejects_duplicate_subsystem_ids(tmp_path: Path) -> None:
    (tmp_path / "config").mkdir()
    (tmp_path / "config/model.toml").write_text(
        '[reference_model]\n'
        'name = "DupTest"\n'
        'entrypoint = "model/a.aird"\n'
        'manifest = "config/m.json"\n\n'
        '[[subsystems]]\n'
        'id = "dsp"\n'
        'backend = "capella"\n'
        'entrypoint = "sub/a.aird"\n\n'
        '[[subsystems]]\n'
        'id = "dsp"\n'
        'backend = "capella"\n'
        'entrypoint = "sub/b.aird"\n',
        encoding="utf-8",
    )
    with pytest.raises(InspectionError, match="Duplicate subsystem id"):
        backends.load_project_config(tmp_path)
