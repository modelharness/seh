"""Build the shipped Generic System Capella 7.1.0 starter project.

Creates a minimal, domain-agnostic Arcadia architecture with 3 elements per
view (3 sources, 3 needs, 3 requirements, 3 OA entities/activities, 3 SA
components/functions, 3 LA components/functions/exchange items, 3 PA behavior
components/nodes/functions, plus cross-layer realizations, deployments, and
physical links) named simply by type and number.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import shutil
import tempfile
from uuid import UUID, uuid5

import capellambse
from capellambse.metamodel import fa

from seh import evidence, lifecycle, seed
from seh.inspection import hashes

REPO_ROOT = Path(__file__).resolve().parents[1]
NS = UUID("2e7794a1-4b3b-47ea-8c04-c309b5e6c4b1")
PROJECT_NAME = "Generic System"


def _uid(key: str) -> str:
    return str(uuid5(NS, key))


def _write_json(path: Path, data: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def build_generic_starter(repo_root: Path, *, capella: Path | None = None) -> dict[str, object]:
    """Generate model/Generic System, config/model.toml, manifest, needs, proposal, and trade study."""
    with tempfile.TemporaryDirectory(prefix="seh-generic-build-") as td:
        tmp = Path(td)
        seed.initialize(repo_root, "staged", PROJECT_NAME, capella=capella, workspace=tmp)
        staged_project = tmp / "staged" / "model" / PROJECT_NAME
        entry = next(staged_project.glob("*.aird"))

        with lifecycle.library_warnings():
            model = capellambse.MelodyModel(entry)

            # --- OA: 3 Entities, 3 Operational Activities, 2 Exchanges ---
            oa_root_act = model.oa.activity_pkg.activities[0]
            oa_ent_pkg = model.oa.entity_pkg
            oa_entities = []
            oa_activities = []
            for i in (1, 2, 3):
                ent = oa_ent_pkg.entities.create(
                    "Entity",
                    name=f"Operational Entity {i}",
                    description=f"Generic operational entity {i}.",
                    uuid=_uid(f"oa:entity:{i}"),
                    is_actor=(i in (1, 3)),
                )
                act = oa_root_act.activities.create(
                    "OperationalActivity",
                    name=f"Operational Activity {i}",
                    description=f"Generic operational activity {i}.",
                    uuid=_uid(f"oa:activity:{i}"),
                )
                ent.activities.append(act)
                oa_entities.append(ent)
                oa_activities.append(act)

            oa_exchanges = []
            for i in (1, 2):
                ex = oa_root_act.exchanges.create(
                    name=f"Operational Exchange {i}",
                    description=f"Generic operational exchange {i}.",
                    source=oa_activities[i - 1],
                    target=oa_activities[i],
                    uuid=_uid(f"oa:exchange:{i}"),
                )
                oa_exchanges.append(ex)

            # --- SA: 3 Components (System Component 1 + System Actor 1 & 2), 3 System Functions, 2 Exchanges ---
            sa_root_fn = model.sa.root_function
            sa_sys = model.sa.root_component
            sa_sys.name = "System Component 1"
            sa_comp_pkg = model.sa.component_pkg
            sa_actor_1 = sa_comp_pkg.components.create(
                "SystemComponent",
                name="System Actor 1",
                description="Generic external system actor 1.",
                uuid=_uid("sa:actor:1"),
                is_actor=True,
            )
            sa_actor_2 = sa_comp_pkg.components.create(
                "SystemComponent",
                name="System Actor 2",
                description="Generic external system actor 2.",
                uuid=_uid("sa:actor:2"),
                is_actor=True,
            )
            sa_owners = [sa_actor_1, sa_sys, sa_actor_2]
            sa_functions = []
            for i in (1, 2, 3):
                fn = sa_root_fn.functions.create(
                    "SystemFunction",
                    name=f"System Function {i}",
                    description=f"Generic system function {i}.",
                    uuid=_uid(f"sa:function:{i}"),
                )
                sa_owners[i - 1].allocated_functions.append(fn)
                fn.function_realizations.create(
                    source=fn,
                    target=oa_activities[i - 1],
                    uuid=_uid(f"sa:fn_real:{i}"),
                )
                sa_functions.append(fn)

            sa_exchanges = []
            for i in (1, 2):
                out_p = sa_functions[i - 1].outputs.create(
                    name=f"System Exchange {i} output",
                    uuid=_uid(f"sa:fop:{i}"),
                )
                in_p = sa_functions[i].inputs.create(
                    name=f"System Exchange {i} input",
                    uuid=_uid(f"sa:fip:{i}"),
                )
                ex = sa_root_fn.exchanges.create(
                    name=f"System Exchange {i}",
                    description=f"Generic system exchange {i}.",
                    source=out_p,
                    target=in_p,
                    uuid=_uid(f"sa:exchange:{i}"),
                )
                ex.functional_exchange_realizations.create(
                    source=ex,
                    target=oa_exchanges[i - 1],
                    uuid=_uid(f"sa:ex_real:{i}"),
                )
                sa_exchanges.append(ex)

            # --- LA: 3 Logical Components, 3 Logical Functions, 2 Exchanges, 3 ExchangeItems ---
            la_root_fn = model.la.root_function
            la_root_comp = model.la.root_component
            la_data_pkg = model.la.data_pkg
            la_components = []
            la_functions = []
            for i in (1, 2, 3):
                comp = la_root_comp.components.create(
                    "LogicalComponent",
                    name=f"Logical Component {i}",
                    description=f"Generic logical component {i}.",
                    uuid=_uid(f"la:component:{i}"),
                )
                fn = la_root_fn.functions.create(
                    "LogicalFunction",
                    name=f"Logical Function {i}",
                    description=f"Generic logical function {i}.",
                    uuid=_uid(f"la:function:{i}"),
                )
                comp.allocated_functions.append(fn)
                fn.function_realizations.create(
                    source=fn,
                    target=sa_functions[i - 1],
                    uuid=_uid(f"la:fn_real:{i}"),
                )
                la_components.append(comp)
                la_functions.append(fn)

            exchange_items = []
            for i, mech in ((1, "FLOW"), (2, "EVENT"), (3, "SHARED_DATA")):
                ei = la_data_pkg.exchange_items.create(
                    name=f"Exchange Item {i}",
                    description=f"Generic exchange item {i}.",
                    exchange_mechanism=mech,
                    uuid=_uid(f"la:exchange_item:{i}"),
                )
                exchange_items.append(ei)

            la_exchanges = []
            for i in (1, 2):
                out_p = la_functions[i - 1].outputs.create(
                    name=f"Logical Exchange {i} output",
                    uuid=_uid(f"la:fop:{i}"),
                )
                in_p = la_functions[i].inputs.create(
                    name=f"Logical Exchange {i} input",
                    uuid=_uid(f"la:fip:{i}"),
                )
                out_p.port_realizations.create(
                    source=out_p,
                    target=sa_exchanges[i - 1].source,
                    uuid=_uid(f"la:fop_real:{i}"),
                )
                in_p.port_realizations.create(
                    source=in_p,
                    target=sa_exchanges[i - 1].target,
                    uuid=_uid(f"la:fip_real:{i}"),
                )
                ex = la_root_fn.exchanges.create(
                    name=f"Logical Exchange {i}",
                    description=f"Generic logical exchange {i}.",
                    source=out_p,
                    target=in_p,
                    uuid=_uid(f"la:exchange:{i}"),
                )
                ex.exchanged_items.append(exchange_items[i - 1])
                ex.functional_exchange_realizations.create(
                    source=ex,
                    target=sa_exchanges[i - 1],
                    uuid=_uid(f"la:ex_real:{i}"),
                )
                la_exchanges.append(ex)

            # --- PA: 3 Behavior Components, 3 Node Components, 3 Physical Functions, 2 Exchanges, 2 Physical Links ---
            pa_root_fn = model.pa.root_function
            pa_root_comp = model.pa.root_component
            pa_fn_children = fa.AbstractFunction.functions.__get__(pa_root_fn, type(pa_root_fn))
            pa_behaviors = []
            pa_nodes = []
            pa_functions = []
            for i in (1, 2, 3):
                beh = pa_root_comp.owned_components.create(
                    "PhysicalComponent",
                    name=f"Physical Component {i}",
                    description=f"Generic behavior physical component {i}.",
                    nature="BEHAVIOR",
                    uuid=_uid(f"pa:behavior:{i}"),
                )
                beh.component_realizations.create(
                    source=beh,
                    target=la_components[i - 1],
                    uuid=_uid(f"pa:comp_real:{i}"),
                )
                node = pa_root_comp.owned_components.create(
                    "PhysicalComponent",
                    name=f"Physical Node {i}",
                    description=f"Generic hardware physical node {i}.",
                    nature="NODE",
                    uuid=_uid(f"pa:node:{i}"),
                )
                loc = node.representing_parts[0]
                part = beh.representing_parts[0]
                loc.deployment_links.create(
                    "PartDeploymentLink",
                    deployed_element=part,
                    location=loc,
                    uuid=_uid(f"pa:deploy:{i}"),
                )
                fn = pa_fn_children.create(
                    "PhysicalFunction",
                    name=f"Physical Function {i}",
                    description=f"Generic physical function {i}.",
                    uuid=_uid(f"pa:function:{i}"),
                )
                beh.allocated_functions.append(fn)
                fn.function_realizations.create(
                    source=fn,
                    target=la_functions[i - 1],
                    uuid=_uid(f"pa:fn_real:{i}"),
                )
                pa_behaviors.append(beh)
                pa_nodes.append(node)
                pa_functions.append(fn)

            for i in (1, 2):
                out_p = pa_functions[i - 1].outputs.create(
                    name=f"Physical Exchange {i} output",
                    uuid=_uid(f"pa:fop:{i}"),
                )
                in_p = pa_functions[i].inputs.create(
                    name=f"Physical Exchange {i} input",
                    uuid=_uid(f"pa:fip:{i}"),
                )
                out_p.port_realizations.create(
                    source=out_p,
                    target=la_exchanges[i - 1].source,
                    uuid=_uid(f"pa:fop_real:{i}"),
                )
                in_p.port_realizations.create(
                    source=in_p,
                    target=la_exchanges[i - 1].target,
                    uuid=_uid(f"pa:fip_real:{i}"),
                )
                ex = pa_root_fn.exchanges.create(
                    name=f"Physical Exchange {i}",
                    description=f"Generic physical exchange {i}.",
                    source=out_p,
                    target=in_p,
                    uuid=_uid(f"pa:exchange:{i}"),
                )
                ex.exchanged_items.append(exchange_items[2] if i == 2 else exchange_items[0])
                ex.functional_exchange_realizations.create(
                    source=ex,
                    target=la_exchanges[i - 1],
                    uuid=_uid(f"pa:ex_real:{i}"),
                )

                pp1 = pa_nodes[i - 1].physical_ports.create(
                    name=f"Physical Port {i}A",
                    uuid=_uid(f"pa:pp:{i}a"),
                )
                pp2 = pa_nodes[i].physical_ports.create(
                    name=f"Physical Port {i}B",
                    uuid=_uid(f"pa:pp:{i}b"),
                )
                pa_root_comp.physical_links.create(
                    name=f"Physical Link {i}",
                    description=f"Generic physical link {i}.",
                    ends=[pp1, pp2],
                    uuid=_uid(f"pa:link:{i}"),
                )

            model.save()
            la_root_fn_uuid = la_root_fn.uuid
            la_data_pkg_uuid = la_data_pkg.uuid
            ids_summary = {
                "oa_activities": [x.uuid for x in oa_activities],
                "sa_functions": [x.uuid for x in sa_functions],
                "la_functions": [x.uuid for x in la_functions],
                "pa_functions": [x.uuid for x in pa_functions],
                "la_root_fn": la_root_fn_uuid,
                "la_data_pkg": la_data_pkg_uuid,
            }

        # Copy completed generic project to model/Generic System/
        dest_model = repo_root / "model" / PROJECT_NAME
        if dest_model.exists():
            shutil.rmtree(dest_model)
        dest_model.parent.mkdir(parents=True, exist_ok=True)
        shutil.copytree(staged_project, dest_model)

    entry_rel = f"model/{PROJECT_NAME}/{entry.name}"
    file_hashes = hashes(dest_model)
    base_digest = evidence.digest(file_hashes)

    # Write config/model.toml, config/model-manifest.json, config/ci.toml
    (repo_root / "config/model.toml").write_text(
        f'[reference_model]\nname = "{PROJECT_NAME}"\ncapella_version = "7.1.0"\n'
        f'entrypoint = "{entry_rel}"\nmanifest = "config/model-manifest.json"\npolicy = "reference_fixture"\n\n'
        '[workspace]\nwork_directory = "work"\nreports_directory = "reports"\n',
        encoding="utf-8",
    )
    _write_json(
        repo_root / "config/model-manifest.json",
        {
            "project": PROJECT_NAME,
            "capella_version": "7.1.0",
            "files": [{"path": f"model/{PROJECT_NAME}/{k}", "sha256": v} for k, v in sorted(file_hashes.items())],
        },
    )
    (repo_root / "config/ci.toml").write_text(
        '[evidence]\nrecords = "needs/generic-system.json"\nproposal = "proposals/generic-system-proposal.json"\n',
        encoding="utf-8",
    )

    # Write starter needs/generic-system.json (3 sources, 3 needs, 3 requirements, 1 draft decision, explicit links)
    links = []
    for i in (1, 2, 3):
        links.append(
            {
                "id": f"LINK-OA-{i:03d}",
                "status": "draft",
                "record_id": f"REQ-{i:03d}",
                "model_id": ids_summary["oa_activities"][i - 1],
                "relation": "candidate_target",
                "rationale": f"Requirement {i} traces to Operational Activity {i}.",
            }
        )
        links.append(
            {
                "id": f"LINK-SA-{i:03d}",
                "status": "draft",
                "record_id": f"REQ-{i:03d}",
                "model_id": ids_summary["sa_functions"][i - 1],
                "relation": "candidate_target",
                "rationale": f"Requirement {i} traces to System Function {i}.",
            }
        )
        links.append(
            {
                "id": f"LINK-LA-{i:03d}",
                "status": "draft",
                "record_id": f"REQ-{i:03d}",
                "model_id": ids_summary["la_functions"][i - 1],
                "relation": "candidate_target",
                "rationale": f"Requirement {i} traces to Logical Function {i}.",
            }
        )
        links.append(
            {
                "id": f"LINK-PA-{i:03d}",
                "status": "draft",
                "record_id": f"REQ-{i:03d}",
                "model_id": ids_summary["pa_functions"][i - 1],
                "relation": "candidate_target",
                "rationale": f"Requirement {i} traces to Physical Function {i}.",
            }
        )
    links.append(
        {
            "id": "LINK-PLACE-001",
            "status": "draft",
            "record_id": "REQ-001",
            "model_id": ids_summary["la_root_fn"],
            "relation": "placement",
            "rationale": "Candidate logical function container for REQ-001 refinement.",
        }
    )

    records = {
        "schema_version": 1,
        "sources": [
            {
                "id": f"SRC-{i:03d}",
                "status": "draft",
                "kind": "user_statement",
                "locator": f"starter-brief:section-{i}",
                "excerpt": f"Stakeholder statement {i} describing generic capability {i}.",
            }
            for i in (1, 2, 3)
        ],
        "assumptions": [
            {
                "id": "ASM-001",
                "status": "draft",
                "statement": "Starter model represents a generic three-component architecture template.",
                "source_ids": ["SRC-001"],
                "resolution_question": "Replace generic placeholders with project-specific domain constraints.",
            }
        ],
        "needs": [
            {
                "id": f"NEED-{i:03d}",
                "status": "draft",
                "statement": f"Need {i}: the system shall support operational capability {i}.",
                "source_ids": [f"SRC-{i:03d}"],
                "assumption_ids": [],
            }
            for i in (1, 2, 3)
        ],
        "requirements": [
            {
                "id": f"REQ-{i:03d}",
                "status": "draft",
                "statement": f"Requirement {i}: the system shall perform function {i} within defined limits.",
                "need_ids": [f"NEED-{i:03d}"],
                "source_ids": [f"SRC-{i:03d}"],
                "assumption_ids": ["ASM-001"] if i == 1 else [],
                "acceptance_criteria": [f"Acceptance criterion {i}: verify function {i} behavior under nominal conditions."],
            }
            for i in (1, 2, 3)
        ],
        "decisions": [
            {
                "id": "DEC-001",
                "status": "draft",
                "question": "Select baseline implementation option for Logical Component 2",
                "alternatives": ["Option 1", "Option 2", "Option 3"],
                "selected_alternative": None,
                "rationale": "Template architectural decision awaiting domain trade study.",
                "source_ids": ["SRC-001", "SRC-002"],
                "assumption_ids": ["ASM-001"],
            }
        ],
        "links": links,
    }
    _write_json(repo_root / "needs/generic-system.json", records)

    # Write starter draft proposal proposals/generic-system-proposal.json
    proposal = {
        "schema_version": 1,
        "id": "PROP-GENERIC-001",
        "status": "draft",
        "base_digest": base_digest,
        "evidence_digest": evidence.digest(records),
        "requirement_ids": ["REQ-001"],
        "affected_ids": [ids_summary["la_root_fn"]],
        "operations": [
            {
                "id": "OP-001",
                "action": "add_function",
                "parent_id": ids_summary["la_root_fn"],
                "name": "Logical Function 4",
                "description": "Candidate refinement function for Requirement 1.",
            }
        ],
        "rationale": "Starter draft proposal demonstrating bounded additive editing on Generic System.",
        "expected_checks": [
            "Engineer reviews requirement and assumptions",
            "No duplicate function name",
            "Unrelated UUIDs preserved",
            "Native Capella validation compared with baseline",
        ],
        "review_required": True,
    }
    _write_json(repo_root / "proposals/generic-system-proposal.json", proposal)

    # Write starter trade study decisions/generic-system-trade-study.json (trade-study.schema.json compliant)
    trade_study = {
        "schema_version": 1,
        "id": "TRADE-GENERIC-001",
        "title": "Illustrative Generic System architecture trade study",
        "decision_id": "DEC-001",
        "model_ids": [ids_summary["la_functions"][0]],
        "sources": [
            {
                "id": "ASSUMED-SCORES",
                "kind": "assumption",
                "statement": "Synthetic preference scores solely to demonstrate trade-study calculation and sensitivity; not measured engineering data.",
                "locator": "Generic System starter fixture",
                "accepted": False,
            },
            {
                "id": "ASSUMED-WEIGHTS",
                "kind": "assumption",
                "statement": "Illustrative weighting: clarity 0.6, implementation simplicity 0.4. Requires engineer review.",
                "locator": "Generic System starter fixture",
                "accepted": False,
            },
        ],
        "criteria": [
            {
                "id": "clarity",
                "name": "Responsibility clarity",
                "weight": 0.6,
                "source_id": "ASSUMED-WEIGHTS",
                "approved": False,
                "scale": "0=least preferred; 100=most preferred",
            },
            {
                "id": "simplicity",
                "name": "Implementation simplicity",
                "weight": 0.4,
                "source_id": "ASSUMED-WEIGHTS",
                "approved": False,
                "scale": "0=least preferred; 100=most preferred",
            },
        ],
        "alternatives": [
            {
                "id": "ALT-1",
                "name": "Option 1",
                "scores": {
                    "clarity": {"value": 80, "source_id": "ASSUMED-SCORES", "rationale": "Synthetic illustrative preference, not a measurement"},
                    "simplicity": {"value": 50, "source_id": "ASSUMED-SCORES", "rationale": "Synthetic illustrative preference, not a measurement"},
                },
            },
            {
                "id": "ALT-2",
                "name": "Option 2",
                "scores": {
                    "clarity": {"value": 50, "source_id": "ASSUMED-SCORES", "rationale": "Synthetic illustrative preference, not a measurement"},
                    "simplicity": {"value": 80, "source_id": "ASSUMED-SCORES", "rationale": "Synthetic illustrative preference, not a measurement"},
                },
            },
        ],
    }
    _write_json(repo_root / "decisions/generic-system-trade-study.json", trade_study)

    return {
        "passed": True,
        "project": PROJECT_NAME,
        "entrypoint": entry_rel,
        "base_digest": base_digest,
        "ids": ids_summary,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Build the shipped Generic System Capella 7.1.0 starter project")
    parser.add_argument("--repo-root", type=Path, default=REPO_ROOT)
    parser.add_argument("--capella", type=Path, help="Optional Capella 7.1.0 capellac.exe with SEH plugins to rename AIRD natively")
    args = parser.parse_args()
    res = build_generic_starter(args.repo_root.resolve(), capella=args.capella)
    print(json.dumps(res, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
