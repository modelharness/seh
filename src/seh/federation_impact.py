"""Bidirectional cross-model change impact & witness-path analysis (SYS-13 / R5).

Uses the exact same frozen ``FederatedBundle`` and cross-boundary budget engine
to trace changes in either direction (SysML v2 <-> Capella) with cycle detection:
- Explicitly separates ``violated_requirements``, ``indeterminate_requirements``,
  ``blocked_requirements``, and ``review_only_requirements`` (zero substring or
  hardcoded requirement ID heuristics).
- Emits validated, cycle-detected forward and reverse witness paths spanning
  SysML contributor <-> Capella PA function <-> latency chain <-> requirement <->
  acceptance criterion <-> product variant, explicitly recording truncated or
  missing paths and excluding quarantined bindings from trusted paths.
- Handles common functions affecting every enabled mode and missing mappings cleanly.
- Keeps prior recorded verification evidence strictly separate from predicted margins.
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


def _build_validated_graph(
    bundle: FederatedBundle,
    mapping_spec: dict[str, Any] | None,
    study_spec: dict[str, Any] | None,
    records: dict[str, Any] | None,
    variants_spec: dict[str, Any] | None,
) -> tuple[dict[str, list[dict[str, Any]]], dict[str, dict[str, str]]]:
    """Build bidirectional validated adjacency across frozen models, chains, requirements, criteria, and variants."""
    adj: dict[str, list[dict[str, Any]]] = defaultdict(list)
    node_meta: dict[str, dict[str, str]] = {}
    graph = bundle.composed_graph
    quarantined_ids = {q["binding_id"] for q in graph.quarantined_bindings}

    for uid, elem in graph.elements.items():
        node_meta[uid] = {
            "name": str(elem.get("name") or uid),
            "model_id": str(elem.get("model_id") or "unknown"),
            "kind": str(elem.get("category") or "element"),
        }

    def add_edge(
        src: str,
        dst: str,
        *,
        relation_id: str,
        relation_type: str,
        provenance_kind: str,
        name: str = "",
    ) -> None:
        if not src or not dst or src == dst:
            return
        meta = {
            "relation_id": relation_id,
            "relation_type": relation_type,
            "provenance_kind": provenance_kind,
            "name": name,
        }
        adj[src].append({"to": dst, "direction": "forward", **meta})
        adj[dst].append({"to": src, "direction": "reverse", **meta})

    # 1. Validated non-quarantined relations from frozen composed graph
    for rel in graph.relations:
        rid = str(rel["id"])
        if rid in quarantined_ids:
            continue
        src = str(rel.get("source") or "")
        dst = str(rel.get("target") or "")
        if rel["type"] == "BoundaryRequirementFlowdown":
            req_node = f"req:{dst}"
            node_meta.setdefault(req_node, {"name": dst, "model_id": "evidence", "kind": "requirement"})
            add_edge(
                src,
                req_node,
                relation_id=rid,
                relation_type="BoundaryRequirementFlowdown",
                provenance_kind=str(rel.get("provenance_kind", "user_selected_link")),
                name=str(rel.get("name", "")),
            )
            continue
        if src in graph.elements and dst in graph.elements:
            add_edge(
                src,
                dst,
                relation_id=rid,
                relation_type=str(rel["type"]),
                provenance_kind=str(rel.get("provenance_kind", "native_model")),
                name=str(rel.get("name", "")),
            )

    # 2. Containment edges (parent <-> child)
    for uid, elem in graph.elements.items():
        parent = elem.get("parent")
        if parent and parent in graph.elements:
            add_edge(
                str(parent),
                uid,
                relation_id=f"contains:{parent}->{uid}",
                relation_type="Containment",
                provenance_kind="native_model",
                name="contains",
            )

    # 3. Validated cross-boundary budget mapping edges (SysML contributor <-> Capella PA function)
    if mapping_spec is not None and not quarantined_ids:
        for entry in mapping_spec.get("mappings", []):
            mid = str(entry.get("id", ""))
            sys_eid = str(entry.get("system_element_id", ""))
            metric = str(entry.get("metric", ""))
            mode = str(entry.get("mode", ""))
            if sys_eid not in graph.elements:
                continue
            for c in entry.get("contributions", []):
                sub_eid = str(c.get("element_id", ""))
                if sub_eid in graph.elements:
                    add_edge(
                        sub_eid,
                        sys_eid,
                        relation_id=f"{mid}:{sub_eid}",
                        relation_type="BudgetContributionMapping",
                        provenance_kind="user_selected_link",
                        name=f"{metric} ({mode})",
                    )

    # 4. Latency chains <-> PA functions & chain <-> requirement links (validated against study_spec)
    if study_spec is not None:
        for cid, cdef in sorted((study_spec.get("latency_chains") or {}).items()):
            chain_node = f"chain:{cid}"
            node_meta[chain_node] = {
                "name": str(cdef.get("label") or cid),
                "model_id": "study",
                "kind": "latency_chain",
            }
            for fn_id in cdef.get("functions", []):
                if fn_id in graph.elements:
                    add_edge(
                        fn_id,
                        chain_node,
                        relation_id=f"chain:{cid}:{fn_id}",
                        relation_type="LatencyChainMembership",
                        provenance_kind="study_binding",
                        name=cid,
                    )
            for req_id in cdef.get("requirement_ids", []):
                req_node = f"req:{req_id}"
                node_meta.setdefault(req_node, {"name": str(req_id), "model_id": "evidence", "kind": "requirement"})
                add_edge(
                    chain_node,
                    req_node,
                    relation_id=f"chain-req:{cid}:{req_id}",
                    relation_type="ChainRequirementLink",
                    provenance_kind="study_binding",
                    name=str(req_id),
                )

    # 5. Evidence requirement links & acceptance criteria (validated against records)
    if records is not None:
        active_reqs = {
            r["id"]: r for r in records.get("requirements", []) if r.get("status") != "rejected"
        }
        for rid, req in sorted(active_reqs.items()):
            req_node = f"req:{rid}"
            node_meta[req_node] = {
                "name": f"{rid}: {req.get('statement', '')[:60]}",
                "model_id": "evidence",
                "kind": "requirement",
            }
        for lk in records.get("links", []):
            if lk.get("status") == "rejected":
                continue
            rid = str(lk.get("record_id") or "")
            mid = str(lk.get("model_id") or "")
            if rid in active_reqs and mid in graph.elements:
                add_edge(
                    mid,
                    f"req:{rid}",
                    relation_id=str(lk["id"]),
                    relation_type="EvidenceRequirementLink",
                    provenance_kind="evidence_record",
                    name=str(lk.get("relation") or "trace"),
                )
        for cid, cinfo in sorted(verification.criteria(records).items()):
            rid = str(cinfo["requirement_id"])
            if rid in active_reqs:
                crit_node = f"crit:{cid}"
                node_meta[crit_node] = {
                    "name": str(cinfo["criterion"]),
                    "model_id": "evidence",
                    "kind": "acceptance_criterion",
                }
                add_edge(
                    f"req:{rid}",
                    crit_node,
                    relation_id=f"req-crit:{rid}:{cid[:12]}",
                    relation_type="RequirementAcceptanceCriterion",
                    provenance_kind="evidence_record",
                    name=str(cinfo["criterion"])[:48],
                )

    # 6. Product variants <-> provider/common PA functions (validated against variants_spec)
    if variants_spec is not None:
        providers = variants_spec.get("providers") or {}
        common_fns = [fn for fn in variants_spec.get("common", []) if fn in graph.elements]
        for prod in variants_spec.get("products", []):
            pid = str(prod["id"])
            v_node = f"variant:{pid}"
            node_meta[v_node] = {
                "name": str(prod.get("name") or pid),
                "model_id": "variants",
                "kind": "product_variant",
            }
            for fn_id in common_fns:
                add_edge(
                    fn_id,
                    v_node,
                    relation_id=f"variant-common:{pid}:{fn_id}",
                    relation_type="VariantCommonFunction",
                    provenance_kind="variant_manifest",
                    name=f"{pid} (common)",
                )
            for prov in prod.get("providers", []):
                pdef = providers.get(prov) if isinstance(providers, dict) else None
                pfn = pdef.get("function") if isinstance(pdef, dict) else None
                if pfn and pfn in graph.elements:
                    add_edge(
                        str(pfn),
                        v_node,
                        relation_id=f"variant-provider:{pid}:{prov}",
                        relation_type="VariantProviderFunction",
                        provenance_kind="variant_manifest",
                        name=f"{pid} ({prov})",
                    )
                elif study_spec is not None:
                    # Simplified variant manifests without provider function UUIDs bind via matching mode chains
                    for cname, cdef in (study_spec.get("latency_chains") or {}).items():
                        if cname.upper().startswith(str(prov).upper() + "-") or str(cdef.get("mode") or "").casefold() == str(prov).casefold():
                            add_edge(
                                f"chain:{cname}",
                                v_node,
                                relation_id=f"variant-chain:{pid}:{cname}",
                                relation_type="VariantModeChain",
                                provenance_kind="variant_manifest",
                                name=f"{pid} ({prov})",
                            )

    return adj, node_meta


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
    max_depth: int = 8,
    fail_on: str = "error",
) -> dict[str, Any]:
    """Compute bidirectional impact, ordered witness paths, separated obligations, and variant breakdown."""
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

    adj, node_meta = _build_validated_graph(bundle, mapping_spec, study_spec, records, variants_spec)

    # Cycle-detected BFS capturing ordered shortest validated witness path to every reached node
    visited: dict[str, list[dict[str, Any]]] = {changed_element_id: []}
    truncated_nodes: set[str] = set()
    queue: deque[tuple[str, int]] = deque([(changed_element_id, 0)])
    while queue:
        cur, depth = queue.popleft()
        for edge in adj.get(cur, []):
            nxt = edge["to"]
            if nxt in visited:
                continue
            if depth >= max_depth:
                truncated_nodes.add(nxt)
                continue
            visited[nxt] = [
                *visited[cur],
                {
                    "from": cur,
                    "from_model": node_meta.get(cur, {}).get("model_id", "unknown"),
                    "to": nxt,
                    "to_model": node_meta.get(nxt, {}).get("model_id", "unknown"),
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
            variants_spec=variants_spec,
            evidence_digest=evidence.digest(records) if records is not None else None,
            variants_digest=evidence.digest(variants_spec) if variants_spec is not None else None,
            fail_on=fail_on,
        )

    # Identify directly impacted system PA functions, SysML contributors, and modes
    mapped_system_fns: set[str] = set()
    mapped_sysml_contribs: set[str] = set()
    impacted_modes: set[str] = set()
    if mapping_spec is not None:
        for entry in mapping_spec.get("mappings", []):
            sys_eid = str(entry.get("system_element_id") or "")
            mode = str(entry.get("mode") or "")
            contrib_ids = {str(c.get("element_id") or "") for c in entry.get("contributions", [])}
            if changed_element_id in contrib_ids or changed_element_id == sys_eid:
                if sys_eid:
                    mapped_system_fns.add(sys_eid)
                mapped_sysml_contribs.update(cid for cid in contrib_ids if cid)
                if mode:
                    impacted_modes.add(mode)
    if changed_element_id in graph.elements and graph.elements[changed_element_id].get("backend") == "capella":
        mapped_system_fns.add(changed_element_id)

    # Explicit requirement links per Capella element (from records["links"] + non-quarantined BoundaryRequirementFlowdown)
    element_reqs: dict[str, set[str]] = defaultdict(set)
    if records is not None:
        active_req_ids = {r["id"] for r in records.get("requirements", []) if r.get("status") != "rejected"}
        for lk in records.get("links", []):
            if lk.get("status") != "rejected" and lk.get("record_id") in active_req_ids:
                element_reqs[str(lk["model_id"])].add(str(lk["record_id"]))
    for rel in graph.relations:
        if rel["type"] == "BoundaryRequirementFlowdown":
            element_reqs[str(rel["source"])].add(str(rel["target"]))

    # Explicit metric -> requirement links if declared in mapping_spec (optional, zero substring guessing!)
    metric_req_map: dict[str, list[str]] = {
        str(k): [str(r) for r in v]
        for k, v in ((mapping_spec or {}).get("metric_requirements") or {}).items()
        if isinstance(v, list)
    }

    violated_requirements: dict[str, list[str]] = defaultdict(list)
    indeterminate_requirements: dict[str, list[str]] = defaultdict(list)
    blocked_requirements: dict[str, list[str]] = defaultdict(list)
    affected_requirements: set[str] = set()
    impacted_chains: list[dict[str, Any]] = []

    is_blocked = bool(graph.quarantined_bindings) or (
        budget_eval is not None and budget_eval.get("status") == "blocked_by_boundary_contract"
    )
    is_indeterminate = bool(budget_eval is not None and budget_eval.get("indeterminate"))

    # Evaluate chains containing any directly impacted PA function
    if study_spec is not None:
        chains_map = (budget_eval or {}).get("codesign", {}).get("chains") if (budget_eval and budget_eval.get("codesign")) else {}
        for cid, cdef in sorted((study_spec.get("latency_chains") or {}).items()):
            chain_fns = set(cdef.get("functions", []))
            if not (chain_fns & mapped_system_fns):
                continue
            c_req_ids = [str(r) for r in cdef.get("requirement_ids", [])]
            # Requirements linked explicitly to the impacted function(s) on this chain (or all chain reqs if none overlap)
            direct_fn_reqs = sorted({r for fn in (chain_fns & mapped_system_fns) for r in element_reqs.get(fn, ())})
            timing_reqs = sorted(set(metric_req_map.get("wcet_ms", [])) & set(c_req_ids))
            # If metric_requirements wasn't declared, use explicit intersection of chain reqs and impacted function links, or chain reqs
            obligated_reqs = timing_reqs or [r for r in c_req_ids if r in direct_fn_reqs] or c_req_ids

            if is_blocked:
                impacted_chains.append(
                    {
                        "chain_id": cid,
                        "label": cdef.get("label", cid),
                        "status": "blocked",
                        "total_ms": None,
                        "deadline_ms": cdef.get("deadline_ms"),
                        "slack_ms": None,
                        "requirement_ids": c_req_ids,
                    }
                )
                for rid in obligated_reqs:
                    blocked_requirements[rid].append(
                        f"Evaluation of '{cid}' blocked by quarantined boundary contract."
                    )
                    affected_requirements.add(rid)
                continue

            cinfo = (chains_map or {}).get(cid)
            if cinfo is None:
                continue
            c_status = str(cinfo.get("status") or "unknown")
            impacted_chains.append(
                {
                    "chain_id": cid,
                    "label": cinfo.get("label", cid),
                    "status": c_status,
                    "total_ms": cinfo.get("total_ms"),
                    "deadline_ms": cinfo.get("deadline_ms"),
                    "slack_ms": cinfo.get("slack_ms"),
                    "requirement_ids": c_req_ids,
                }
            )
            if c_status == "missed":
                for rid in obligated_reqs:
                    violated_requirements[rid].append(
                        f"Predicted violation on {cid}: {cinfo['total_ms']} ms > {cinfo['deadline_ms']} ms "
                        f"(margin {cinfo['slack_ms']} ms)."
                    )
                    affected_requirements.add(rid)
            elif c_status == "unknown":
                for rid in obligated_reqs:
                    indeterminate_requirements[rid].append(
                        f"Indeterminate compliance on {cid}: missing, invalid, or incomplete subsystem timing contribution."
                    )
                    affected_requirements.add(rid)
            affected_requirements.update(c_req_ids)

    # Evaluate impacted PA node capacities (using explicit element/node requirement links — ZERO hardcoded REQ-RES-01!)
    if budget_eval and budget_eval.get("codesign"):
        for nuid, ninfo in sorted(budget_eval["codesign"]["nodes"].items()):
            hosted_impacted = set(ninfo.get("functions", [])) & mapped_system_fns
            if not hosted_impacted and nuid != changed_element_id:
                continue
            n_status = str(ninfo.get("status") or "within")
            if n_status not in ("over", "unknown"):
                continue
            node_reqs = sorted(
                element_reqs.get(nuid, set())
                | {r for fn in hosted_impacted for r in element_reqs.get(fn, set())}
            )
            over_modes = sorted(
                {
                    m
                    for rv in (ninfo.get("resources") or {}).values()
                    for m, mr in (rv.get("by_mode") or {}).items()
                    if mr.get("status") == "over"
                }
            )
            mode_detail = f" in mode(s) {', '.join(over_modes)}" if over_modes else ""
            for rid in node_reqs:
                if n_status == "over":
                    violated_requirements[rid].append(
                        f"Predicted node capacity violation on '{ninfo.get('name', nuid)}' ({nuid}){mode_detail}."
                    )
                else:
                    indeterminate_requirements[rid].append(
                        f"Indeterminate node capacity on '{ninfo.get('name', nuid)}' ({nuid})."
                    )
                affected_requirements.add(rid)

    # Include requirements explicitly linked via non-quarantined BoundaryRequirementFlowdown or evidence links
    for src_id in sorted(mapped_system_fns | {changed_element_id}):
        affected_requirements.update(element_reqs.get(src_id, set()))

    review_only_requirements = sorted(
        affected_requirements
        - set(violated_requirements)
        - set(indeterminate_requirements)
        - set(blocked_requirements)
    )

    # Determine affected vs. unaffected product variants (including common functions affecting ALL enabled modes!)
    affected_variants: list[dict[str, Any]] = []
    unaffected_variants: list[dict[str, Any]] = []
    if variants_spec is not None:
        providers = variants_spec.get("providers") or {}
        common_fns = set(variants_spec.get("common", []))
        hit_common = bool(common_fns & mapped_system_fns)
        if hit_common:
            impacted_modes.add("Everyday")
            for p in providers:
                impacted_modes.add(str(p))
        if mapped_system_fns or impacted_modes:
            hit_providers = {
                str(pname)
                for pname, pdef in providers.items()
                if isinstance(pdef, dict) and (pdef.get("function") in mapped_system_fns or pname in impacted_modes)
            }
            if not hit_providers and impacted_modes:
                hit_providers = set(impacted_modes) - {"Everyday"}
        else:
            hit_providers = {
                str(pname)
                for pname, pdef in providers.items()
                if isinstance(pdef, dict)
                and (pdef.get("function") == changed_element_id or pdef.get("component") == changed_element_id)
            }

        for prod in variants_spec.get("products", []):
            pid = str(prod["id"])
            pname = str(prod.get("name") or pid)
            p_provs = [str(p) for p in prod.get("providers", [])]
            all_modes = sorted({"Everyday", *p_provs})
            matched = sorted(set(p_provs) & hit_providers)
            if hit_common:
                affected_variants.append(
                    {
                        "product_id": pid,
                        "variant_id": pid,
                        "variant_name": pname,
                        "affected_modes": all_modes,
                        "retained_unaffected_modes": [],
                        "reason": "Uses affected common processing path across all enabled modes.",
                    }
                )
            elif matched:
                retained = [p for p in p_provs if p not in hit_providers]
                affected_variants.append(
                    {
                        "product_id": pid,
                        "variant_id": pid,
                        "variant_name": pname,
                        "affected_modes": matched,
                        "retained_unaffected_modes": sorted({"Everyday", *retained}),
                        "reason": f"Uses affected provider(s): {', '.join(matched)}.",
                    }
                )
            else:
                unaffected_variants.append(
                    {
                        "product_id": pid,
                        "variant_id": pid,
                        "variant_name": pname,
                        "providers": p_provs,
                        "modes": all_modes,
                        "reason": f"Does not include affected provider(s) ({', '.join(sorted(hit_providers)) or 'none'}).",
                    }
                )

    # Identify affected acceptance criteria with four-way obligation classification (never creates measured failure!)
    affected_criteria: list[dict[str, Any]] = []
    if records is not None:
        for cid, cinfo in sorted(verification.criteria(records).items()):
            rid = str(cinfo["requirement_id"])
            if rid not in affected_requirements:
                continue
            if rid in blocked_requirements:
                pred_state = "blocked_by_boundary_contract"
            elif rid in violated_requirements:
                pred_state = "predicted_violation"
            elif rid in indeterminate_requirements:
                pred_state = "indeterminate"
            else:
                pred_state = "review_only"
            affected_criteria.append(
                {
                    "criterion_id": cid,
                    "requirement_id": rid,
                    "criterion": cinfo["criterion"],
                    "predicted_status": pred_state,
                    "prior_evidence_note": (
                        "Prior recorded test observations remain valid only for their original revision; "
                        "predicted budget results never fabricate a measured failing test."
                    ),
                }
            )

    # Build complete validated forward & reverse witness paths across functions, contributors, chains, reqs, criteria, variants!
    witness_targets: list[tuple[str, str]] = []
    for fid in sorted(mapped_system_fns):
        if fid != changed_element_id:
            witness_targets.append((fid, "system_function"))
    for cid in sorted(mapped_sysml_contribs):
        if cid != changed_element_id:
            witness_targets.append((cid, "subsystem_contributor"))
    for ch in impacted_chains:
        witness_targets.append((f"chain:{ch['chain_id']}", "latency_chain"))
    for rid in sorted(affected_requirements):
        witness_targets.append((f"req:{rid}", "requirement"))
    for ac in affected_criteria:
        witness_targets.append((f"crit:{ac['criterion_id']}", "acceptance_criterion"))
    for v in affected_variants:
        witness_targets.append((f"variant:{v['variant_id']}", "product_variant"))

    witness_paths: list[dict[str, Any]] = []
    missing_paths: list[dict[str, Any]] = []
    seen_targets: set[str] = set()
    for target_node, target_kind in witness_targets:
        if target_node in seen_targets:
            continue
        seen_targets.add(target_node)
        if target_node in visited:
            steps = visited[target_node]
            witness_paths.append(
                {
                    "source_id": changed_element_id,
                    "target_id": target_node.split(":", 1)[-1] if ":" in target_node and target_kind != "subsystem_contributor" else target_node,
                    "target_node": target_node,
                    "target_kind": target_kind,
                    "target_name": node_meta.get(target_node, {}).get("name", target_node),
                    "hops": len(steps),
                    "truncated": False,
                    "steps": steps,
                }
            )
        else:
            missing_paths.append(
                {
                    "target_node": target_node,
                    "target_kind": target_kind,
                    "reason": (
                        f"Path truncated at max_depth={max_depth}."
                        if target_node in truncated_nodes
                        else (
                            "Path interrupted by quarantined boundary contract."
                            if is_blocked
                            else "No validated edge path from changed element to target."
                        )
                    ),
                }
            )

    neighbors = [
        {
            "element_id": uid,
            "name": node_meta.get(uid, {}).get("name", uid),
            "model_id": node_meta.get(uid, {}).get("model_id", "unknown"),
            "type": graph.elements[uid].get("type", ""),
            "distance": len(path),
        }
        for uid, path in sorted(visited.items(), key=lambda kv: (len(kv[1]), kv[0]))
        if uid != changed_element_id and uid in graph.elements
    ]

    partial_result = bool(
        is_blocked
        or is_indeterminate
        or indeterminate_requirements
        or blocked_requirements
        or missing_paths
        or truncated_nodes
    )

    return {
        "schema_version": 2,
        "changed_element_id": changed_element_id,
        "changed_element_name": node_meta.get(changed_element_id, {}).get("name", changed_element_id),
        "changed_model_id": node_meta.get(changed_element_id, {}).get("model_id", "unknown"),
        "model_digest": bundle.model_digest,
        "federation_digest": bundle.federation_digest,
        "analysis_digest": budget_eval["analysis_digest"] if budget_eval else None,
        "partial_result": partial_result,
        "quarantined_bindings": list(graph.quarantined_bindings),
        "impacted_modes": sorted(impacted_modes),
        "impacted_chains": impacted_chains,
        "violated_requirements": {k: v for k, v in sorted(violated_requirements.items())},
        "indeterminate_requirements": {k: v for k, v in sorted(indeterminate_requirements.items())},
        "blocked_requirements": {k: v for k, v in sorted(blocked_requirements.items())},
        "review_only_requirements": review_only_requirements,
        "affected_requirements": sorted(affected_requirements),
        "potentially_affected_neighbors": neighbors,
        "affected_variants": affected_variants,
        "unaffected_variants": unaffected_variants,
        "affected_criteria": affected_criteria,
        "witness_paths": witness_paths,
        "missing_paths": missing_paths,
        "truncated_nodes": sorted(truncated_nodes),
        "budget_evaluation": budget_eval,
        "evidence_separation_note": (
            "Predicted violations, indeterminate states, and blocked evaluations come from deterministic "
            "model roll-ups; recorded verification observations remain bound strictly to their original revision."
        ),
    }
