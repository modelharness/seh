"""Bidirectional cross-model change impact & witness-path analysis (SYS-13).

Uses the exact same frozen ``FederatedBundle`` and cross-boundary budget engine
to trace changes in either direction (SysML v2 -> Capella or Capella -> SysML v2)
with cycle detection, ordered witness paths, relationship provenance, affected
requirements & acceptance criteria, affected vs. unaffected product variants,
and explicit separation between predicted violations and recorded test evidence.
"""
from __future__ import annotations

from collections import defaultdict, deque
import json
from pathlib import Path
from typing import Any

from . import evidence, guided, verification
from .backends import FederatedBundle, load_federated_bundle
from .federation_budgets import evaluate_federated_codesign
from .inspection import InspectionError, inside


def _build_adjacency(
    bundle: FederatedBundle,
    mapping_spec: dict[str, Any] | None,
) -> dict[str, list[dict[str, Any]]]:
    """Build bidirectional typed adjacency list across Capella, SysML v2, boundaries, and budget mappings."""
    adj: dict[str, list[dict[str, Any]]] = defaultdict(list)
    graph = bundle.composed_graph

    for rel in graph.relations:
        src = str(rel.get("source") or "")
        dst = str(rel.get("target") or "")
        if not src or not dst:
            continue
        meta = {
            "relation_id": str(rel["id"]),
            "relation_type": str(rel["type"]),
            "provenance_kind": str(rel.get("provenance_kind", "native_model")),
            "name": str(rel.get("name", "")),
        }
        adj[src].append({"to": dst, "direction": "forward", **meta})
        adj[dst].append({"to": src, "direction": "reverse", **meta})

    # Containment edges (element <-> parent)
    for uid, elem in graph.elements.items():
        parent = elem.get("parent")
        if parent and parent in graph.elements:
            meta = {
                "relation_id": f"contains:{parent}->{uid}",
                "relation_type": "Containment",
                "provenance_kind": "native_model",
                "name": "contains",
            }
            adj[parent].append({"to": uid, "direction": "forward", **meta})
            adj[uid].append({"to": parent, "direction": "reverse", **meta})

    # Explicit cross-boundary budget mapping edges (SysML contributor <-> Capella PA function)
    if mapping_spec is not None:
        for entry in mapping_spec.get("mappings", []):
            mid = str(entry.get("id", ""))
            sys_eid = str(entry.get("system_element_id", ""))
            metric = str(entry.get("metric", ""))
            mode = str(entry.get("mode", ""))
            for c in entry.get("contributions", []):
                sub_eid = str(c.get("element_id", ""))
                if not sub_eid or not sys_eid:
                    continue
                meta = {
                    "relation_id": f"{mid}:{sub_eid}",
                    "relation_type": "BudgetContributionMapping",
                    "provenance_kind": "user_selected_link",
                    "name": f"{metric} ({mode})",
                }
                adj[sub_eid].append({"to": sys_eid, "direction": "forward", **meta})
                adj[sys_eid].append({"to": sub_eid, "direction": "reverse", **meta})

    return adj


def analyze_federated_impact(
    root: Path,
    changed_element_id: str,
    *,
    workcopy: str | None = None,
    study_path: Path | None = None,
    mapping_path: Path | None = None,
    records_path: Path | None = None,
    variants_path: Path | None = None,
    budget_path: Path | None = None,
    max_depth: int = 6,
) -> dict[str, Any]:
    """Compute bidirectional impact, ordered witness paths, violated vs. affected requirements, and variants."""
    root = root.resolve()
    records = guided.read_records(root, records_path, workcopy) if records_path else None
    bundle = load_federated_bundle(root, workcopy=workcopy, records=records)
    graph = bundle.composed_graph

    if changed_element_id not in graph.elements and changed_element_id not in graph.endpoints:
        raise InspectionError(f"Unknown element ID in federated graph: '{changed_element_id}'")

    study_spec = json.loads(inside(root, str(study_path)).read_text(encoding="utf-8-sig")) if study_path else None
    mapping_spec = json.loads(inside(root, str(mapping_path)).read_text(encoding="utf-8-sig")) if mapping_path else None
    variants_spec = json.loads(inside(root, str(variants_path)).read_text(encoding="utf-8-sig")) if variants_path else None
    budget_spec = json.loads(inside(root, str(budget_path)).read_text(encoding="utf-8-sig")) if budget_path else None

    adj = _build_adjacency(bundle, mapping_spec)

    # BFS with strict cycle detection capturing ordered shortest witness path to every reached node!
    visited: dict[str, list[dict[str, Any]]] = {changed_element_id: []}
    queue: deque[tuple[str, int]] = deque([(changed_element_id, 0)])
    while queue:
        cur, depth = queue.popleft()
        if depth >= max_depth:
            continue
        for edge in adj.get(cur, []):
            nxt = edge["to"]
            if nxt in visited:
                continue
            visited[nxt] = [
                *visited[cur],
                {
                    "from": cur,
                    "from_model": graph.elements.get(cur, {}).get("model_id", "unknown"),
                    "to": nxt,
                    "to_model": graph.elements.get(nxt, {}).get("model_id", "unknown"),
                    "relation_id": edge["relation_id"],
                    "relation_type": edge["relation_type"],
                    "provenance_kind": edge["provenance_kind"],
                    "direction": edge["direction"],
                    "name": edge["name"],
                },
            ]
            queue.append((nxt, depth + 1))

    # Run cross-boundary budget roll-up when study & mapping are provided
    budget_eval: dict[str, Any] | None = None
    if study_spec is not None and mapping_spec is not None:
        budget_eval = evaluate_federated_codesign(
            bundle,
            study_spec,
            mapping_spec,
            budget_spec=budget_spec,
            evidence_digest=evidence.digest(records) if records is not None else None,
            variants_digest=evidence.digest(variants_spec) if variants_spec is not None else None,
        )

    # Identify directly mapped Capella PA functions and impacted latency chains
    mapped_system_fns: set[str] = set()
    impacted_modes: set[str] = set()
    if mapping_spec is not None:
        for entry in mapping_spec.get("mappings", []):
            sys_eid = str(entry.get("system_element_id", ""))
            contrib_ids = {str(c.get("element_id", "")) for c in entry.get("contributions", [])}
            if changed_element_id in contrib_ids or changed_element_id == sys_eid:
                mapped_system_fns.add(sys_eid)
                if entry.get("mode"):
                    impacted_modes.add(str(entry["mode"]))
    if changed_element_id in graph.elements and graph.elements[changed_element_id]["model_id"] == "system":
        mapped_system_fns.add(changed_element_id)

    impacted_chains: list[dict[str, Any]] = []
    violated_requirements: dict[str, list[str]] = defaultdict(list)
    affected_requirements: set[str] = set()

    if study_spec is not None:
        cd_chains = (budget_eval.get("codesign") or {}).get("chains", {}) if budget_eval else {}
        for cname, cspec in sorted(study_spec.get("latency_chains", {}).items()):
            chain_fns = set(cspec.get("functions", []))
            if not (chain_fns & mapped_system_fns):
                continue
            cinfo = cd_chains.get(cname, {})
            cstatus = cinfo.get("status", "not_evaluated")
            impacted_chains.append(
                {
                    "chain": cname,
                    "label": cspec.get("label", cname),
                    "total_ms": cinfo.get("total_ms"),
                    "deadline_ms": cspec.get("deadline_ms"),
                    "slack_ms": cinfo.get("slack_ms"),
                    "status": cstatus,
                    "requirement_ids": list(cspec.get("requirement_ids", [])),
                }
            )
            for rid in cspec.get("requirement_ids", []):
                affected_requirements.add(str(rid))
            if cstatus == "missed":
                # Latency deadline violation specifically violates timing requirement(s) in this chain
                timing_reqs = [r for r in cspec.get("requirement_ids", []) if "TIME" in str(r)] or list(
                    cspec.get("requirement_ids", [])
                )
                for rid in timing_reqs:
                    violated_requirements[str(rid)].append(
                        f"Predicted violation on {cname}: {cinfo.get('total_ms')} ms > {cspec.get('deadline_ms')} ms "
                        f"(margin {cinfo.get('slack_ms')} ms)."
                    )
            elif cstatus == "unknown":
                timing_reqs = [r for r in cspec.get("requirement_ids", []) if "TIME" in str(r)] or list(
                    cspec.get("requirement_ids", [])
                )
                for rid in timing_reqs:
                    violated_requirements[str(rid)].append(
                        f"Indeterminate compliance on {cname}: missing or invalid subsystem timing contribution."
                    )

    # Check node capacity violations (e.g. NPU compute / SRAM overload -> REQ-RES-01)
    if budget_eval and budget_eval.get("codesign"):
        for nuid, ninfo in budget_eval["codesign"]["nodes"].items():
            if ninfo.get("status") == "over" and (nuid in visited or set(ninfo.get("functions", [])) & mapped_system_fns):
                violated_requirements["REQ-RES-01"].append(
                    f"Predicted node capacity violation on '{ninfo.get('name', nuid)}' ({nuid})."
                )
                affected_requirements.add("REQ-RES-01")

    # Add requirements reached via BoundaryRequirementFlowdown or evidence links
    for rel in graph.relations:
        if rel["type"] == "BoundaryRequirementFlowdown" and rel["source"] in visited:
            affected_requirements.add(str(rel["target"]))
    if records is not None:
        for lk in records.get("links", []):
            if lk.get("status") != "rejected" and lk.get("model_id") in (mapped_system_fns | {changed_element_id}):
                rid = str(lk["record_id"])
                if any(r["id"] == rid for r in records.get("requirements", [])):
                    affected_requirements.add(rid)

    # Determine affected vs. unaffected product variants!
    affected_variants: list[dict[str, Any]] = []
    unaffected_variants: list[dict[str, Any]] = []
    if variants_spec is not None:
        providers = variants_spec.get("providers", {})
        common_fns = set(variants_spec.get("common", []))
        hit_common = bool(common_fns & mapped_system_fns)
        if mapped_system_fns or impacted_modes:
            hit_providers = {
                pname
                for pname, pdef in providers.items()
                if pdef.get("function") in mapped_system_fns or pname in impacted_modes
            }
            if not hit_providers and impacted_modes:
                hit_providers = set(impacted_modes)
        else:
            hit_providers = {
                pname
                for pname, pdef in providers.items()
                if pdef.get("function") == changed_element_id or pdef.get("component") == changed_element_id
            }
        for prod in variants_spec.get("products", []):
            pid = str(prod["id"])
            pname = str(prod.get("name") or pid)
            p_provs = list(prod.get("providers", []))
            matched = sorted(set(p_provs) & hit_providers)
            if hit_common or matched:
                retained = [p for p in p_provs if p not in hit_providers]
                affected_variants.append(
                    {
                        "product_id": pid,
                        "variant_id": pid,
                        "variant_name": pname,
                        "affected_modes": sorted(set(matched) | ({"Everyday"} if hit_common else set())),
                        "retained_unaffected_modes": sorted(["Everyday", *retained]) if not hit_common else [],
                        "reason": (
                            f"Uses affected provider(s) {', '.join(matched)}"
                            if matched
                            else "Uses affected common processing path"
                        ),
                    }
                )
            else:
                unaffected_variants.append(
                    {
                        "product_id": pid,
                        "variant_id": pid,
                        "variant_name": pname,
                        "providers": p_provs,
                        "modes": sorted(["Everyday", *p_provs]),
                        "reason": f"Does not include affected provider(s) ({', '.join(sorted(hit_providers)) or 'none'}).",
                    }
                )

    # Identify affected acceptance criteria & checks requiring rerun (NEVER mutates recorded test evidence!)
    affected_criteria: list[dict[str, Any]] = []
    if records is not None:
        crit_map = verification.criteria(records)
        for cid, cinfo in sorted(crit_map.items()):
            rid = str(cinfo["requirement_id"])
            if rid in affected_requirements:
                affected_criteria.append(
                    {
                        "criterion_id": cid,
                        "requirement_id": rid,
                        "criterion": cinfo["criterion"],
                        "predicted_status": (
                            "predicted_violation_or_indeterminate"
                            if rid in violated_requirements
                            else "review_and_rerun_recommended"
                        ),
                        "prior_evidence_note": (
                            "Prior recorded test observations remain valid only for their original revision; "
                            "predicted budget changes do not fabricate a measured failing test."
                        ),
                    }
                )

    # Build ordered witness paths to key system targets (mapped PA functions & requirements)
    witness_paths: list[dict[str, Any]] = []
    for target_id in sorted(mapped_system_fns):
        if target_id in visited and target_id != changed_element_id:
            witness_paths.append(
                {
                    "source_id": changed_element_id,
                    "target_id": target_id,
                    "target_name": graph.elements.get(target_id, {}).get("name", target_id),
                    "hops": len(visited[target_id]),
                    "steps": visited[target_id],
                }
            )

    neighbors = [
        {
            "element_id": uid,
            "name": graph.elements.get(uid, {}).get("name", uid),
            "model_id": graph.elements.get(uid, {}).get("model_id", "unknown"),
            "type": graph.elements.get(uid, {}).get("type", ""),
            "distance": len(path),
        }
        for uid, path in sorted(visited.items(), key=lambda kv: (len(kv[1]), kv[0]))
        if uid != changed_element_id
    ]

    return {
        "schema_version": 1,
        "changed_element_id": changed_element_id,
        "changed_element_name": graph.elements.get(changed_element_id, {}).get("name", changed_element_id),
        "changed_model_id": graph.elements.get(changed_element_id, {}).get("model_id", "unknown"),
        "model_digest": bundle.model_digest,
        "federation_digest": bundle.federation_digest,
        "analysis_digest": budget_eval["analysis_digest"] if budget_eval else None,
        "partial_result": bool(graph.quarantined_bindings),
        "quarantined_bindings": graph.quarantined_bindings,
        "impacted_modes": sorted(impacted_modes),
        "impacted_chains": impacted_chains,
        "violated_requirements": {k: v for k, v in sorted(violated_requirements.items())},
        "affected_requirements": sorted(affected_requirements),
        "potentially_affected_neighbors": neighbors,
        "affected_variants": affected_variants,
        "unaffected_variants": unaffected_variants,
        "affected_criteria": affected_criteria,
        "witness_paths": witness_paths,
        "budget_evaluation": budget_eval,
        "evidence_separation_note": (
            "Predicted violations come from deterministic model roll-ups; recorded verification "
            "observations remain bound strictly to their original revision."
        ),
    }
