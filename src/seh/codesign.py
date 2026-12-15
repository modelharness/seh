"""Graph-bound hardware/software co-design analysis.

A resource study (``schemas/resource-study.schema.json``) binds numbers to
explicit Capella Physical Architecture UUIDs:

- resource demands and worst-case execution times of PhysicalFunctions,
- resource capacities and reserves of PA NODE components,
- data rates of ExchangeItems (or FunctionalExchange overrides),
- bandwidth and latency of PhysicalLinks,
- end-to-end latency chains with deadlines.

Allocation (function -> behavior component), deployment (behavior -> node) and
routing (node -> PhysicalLink -> node) are always read from the saved model
graph, never from the study. Changing a deployment or link in Capella and
re-running the analysis therefore recomputes every margin.

All results are deterministic draft estimates. They do not replace timing
analysis, hardware measurement or engineering review.
"""
from __future__ import annotations

from collections import defaultdict, deque
from dataclasses import dataclass
import json
from pathlib import Path
from typing import Any

from . import architecture, evidence
from .inspection import InspectionError, inside

SEVERITIES: tuple[str, ...] = ("error", "warning", "info")


@dataclass(frozen=True)
class FindingSpec:
    code: str
    severity: str
    title: str
    remediation: str


FINDINGS: dict[str, FindingSpec] = {
    spec.code: spec
    for spec in (
        FindingSpec("CD-001", "error", "Node resource capacity exceeded",
                    "Redeploy behavior components, reduce function demand or select a node with more capacity."),
        FindingSpec("CD-002", "error", "Physical link bandwidth exceeded",
                    "Co-locate communicating functions, reduce data rates or add/upgrade PhysicalLinks."),
        FindingSpec("CD-003", "error", "Latency chain misses its deadline",
                    "Reduce execution time, co-locate chain functions or use lower-latency links."),
        FindingSpec("CD-004", "error", "Cross-node exchange has no physical route",
                    "Add a PhysicalLink path between the hosting nodes or co-locate the functions."),
        FindingSpec("CD-005", "warning", "Function with demand is not deployed",
                    "Allocate the PhysicalFunction to a behavior component and deploy it onto a NODE."),
        FindingSpec("CD-006", "warning", "Deployed function has no resource demand",
                    "Add a function_demands entry so node load is not underestimated."),
        FindingSpec("CD-007", "warning", "Missing capacity for a loaded resource",
                    "Declare the capacity (node) or bandwidth (link) for every resource that carries load."),
        FindingSpec("CD-008", "warning", "Cross-node exchange has unknown data rate",
                    "Declare ExchangeItem rates or an exchange_rates_kbps override for this exchange."),
        FindingSpec("CD-009", "error", "Stale or invalid model binding",
                    "Update the study so the UUID references an existing element of the expected kind."),
        FindingSpec("CD-010", "info", "Binding name differs from model",
                    "Confirm the UUID still refers to the intended element and update the name hint."),
        FindingSpec("CD-011", "warning", "Latency chain step without functional exchange",
                    "Order chain functions along modeled FunctionalExchanges or add the missing exchange."),
        FindingSpec("CD-012", "warning", "Engineering reserve consumed",
                    "Load is within raw capacity but above the declared reserve; review margin policy."),
    )
}


def _pct(load: float, capacity: float | None) -> float | None:
    if capacity is None or capacity <= 0:
        return None
    return round(100.0 * load / capacity, 4)


def _status(load: float, capacity: float | None, usable: float | None) -> str:
    if capacity is None:
        return "unknown" if load > 0 else "unused"
    if load > capacity + 1e-12:
        return "over"
    if usable is not None and load > usable + 1e-12:
        return "reserve"
    return "within"


def _shortest_route(
    start: str, goal: str, adjacency: dict[str, list[tuple[str, str]]]
) -> list[str] | None:
    """Deterministic BFS over the undirected PhysicalLink graph. Returns link IDs."""
    if start == goal:
        return []
    previous: dict[str, tuple[str, str]] = {}
    seen = {start}
    queue: deque[str] = deque([start])
    while queue:
        current = queue.popleft()
        for neighbor, link_id in sorted(adjacency.get(current, [])):
            if neighbor in seen:
                continue
            seen.add(neighbor)
            previous[neighbor] = (current, link_id)
            if neighbor == goal:
                route: list[str] = []
                cursor = goal
                while cursor != start:
                    parent, lid = previous[cursor]
                    route.append(lid)
                    cursor = parent
                return list(reversed(route))
            queue.append(neighbor)
    return None


def _best_route(
    sources: list[str], targets: list[str], adjacency: dict[str, list[tuple[str, str]]]
) -> tuple[str, str, list[str]] | None:
    best: tuple[int, str, str, list[str]] | None = None
    for s in sources:
        for t in targets:
            route = _shortest_route(s, t, adjacency)
            if route is None:
                continue
            key = (len(route), s, t, route)
            if best is None or key[:3] < best[:3]:
                best = key
    return None if best is None else (best[1], best[2], best[3])


def evaluate(context: dict[str, Any], spec: dict[str, Any]) -> dict[str, Any]:
    """Evaluate a resource study against the saved Physical Architecture graph."""
    errors = evidence.schema_errors(spec, "resource-study")
    if errors:
        raise InspectionError("Resource study: " + "; ".join(errors))
    resources: dict[str, dict[str, str]] = spec["resources"]
    resource_keys = sorted(resources)
    default_reserve = float(spec.get("default_reserve_pct", 0))

    raw_nodes: dict[str, dict[str, Any]] = context["nodes"]
    types = {uid: node["type"].rsplit(":", 1)[-1] for uid, node in raw_nodes.items()}
    elements, relations, projection_issues = architecture.project(context)

    findings: list[dict[str, Any]] = []

    def add(code: str, message: str, *, element_id: str | None = None, element_name: str = "",
            related_ids: list[str] | None = None) -> None:
        f = FINDINGS[code]
        item: dict[str, Any] = {
            "code": code, "severity": f.severity, "title": f.title, "message": message,
            "element_id": element_id, "element_name": element_name, "remediation": f.remediation,
        }
        if related_ids:
            item["related_ids"] = sorted(set(related_ids))
        findings.append(item)

    def name_of(uid: str) -> str:
        if uid in elements:
            return str(elements[uid]["name"])
        return str(raw_nodes.get(uid, {}).get("name") or uid)

    # --- Model graph (PA only) ---
    pa_funcs = {u: e for u, e in elements.items() if e["layer"] == "PA" and e["category"] == "function"}
    pa_comps = {u: e for u, e in elements.items() if e["layer"] == "PA" and e["category"] == "component"}
    hw_nodes = sorted(u for u, e in pa_comps.items() if e.get("nature") == "NODE")
    parents_of_funcs = {e["parent"] for e in pa_funcs.values() if e.get("parent") in pa_funcs}
    leaf_funcs = sorted(
        u for u, e in pa_funcs.items()
        if u not in parents_of_funcs and e.get("parent") in pa_funcs
    )

    allocations: dict[str, list[str]] = defaultdict(list)  # function -> components
    deployments: dict[str, list[str]] = defaultdict(list)  # component -> nodes
    fe_rels: list[dict[str, Any]] = []
    link_rels: list[dict[str, Any]] = []
    for rel in relations:
        if rel["layer"] != "PA":
            continue
        if rel["type"] == "ComponentFunctionalAllocation":
            allocations[rel["target"]].append(rel["source"])
        elif rel["type"] == "PartDeploymentLink":
            deployments[rel["source"]].append(rel["target"])
        elif rel["type"] == "FunctionalExchange":
            fe_rels.append(rel)
        elif rel["type"] == "PhysicalLink":
            link_rels.append(rel)
    fe_rels.sort(key=lambda r: r["id"])
    link_rels.sort(key=lambda r: r["id"])

    def component_hosts(comp: str) -> list[str]:
        if pa_comps.get(comp, {}).get("nature") == "NODE":
            return [comp]
        hosts = {n for n in deployments.get(comp, []) if n in pa_comps}
        if hosts:
            return sorted(hosts)
        cursor = pa_comps.get(comp, {}).get("parent")
        while cursor in pa_comps:
            if pa_comps[cursor].get("nature") == "NODE":
                return [cursor]
            if deployments.get(cursor):
                return sorted(deployments[cursor])
            cursor = pa_comps[cursor].get("parent")
        return []

    def function_hosts(fn: str) -> list[str]:
        return sorted({h for c in allocations.get(fn, []) for h in component_hosts(c)})

    adjacency: dict[str, list[tuple[str, str]]] = defaultdict(list)
    for link in link_rels:
        adjacency[link["source"]].append((link["target"], link["id"]))
        adjacency[link["target"]].append((link["source"], link["id"]))

    conveyed: dict[str, list[str]] = defaultdict(list)
    for edge in context["edges"]:
        if edge["relation"] == "exchangedItems":
            conveyed[edge["source"]].append(edge["target"])

    # --- Binding validation ---
    fe_ids = {r["id"] for r in fe_rels}
    link_ids = {r["id"] for r in link_rels}

    def check(uid: str, valid: bool, kind: str, hint: str | None) -> bool:
        if uid not in raw_nodes:
            add("CD-009", f"{kind} binding '{hint or uid}' references UUID {uid} which is not in the model.",
                element_id=uid, element_name=hint or uid)
            return False
        if not valid:
            add("CD-009", f"{kind} binding {uid} references a {types.get(uid)} ('{name_of(uid)}'), not a {kind}.",
                element_id=uid, element_name=name_of(uid))
            return False
        if hint and hint.strip() != name_of(uid):
            add("CD-010", f"{kind} binding name hint '{hint}' differs from model name '{name_of(uid)}'.",
                element_id=uid, element_name=name_of(uid))
        return True

    demands: dict[str, dict[str, Any]] = {}
    for uid, entry in sorted(spec["function_demands"].items()):
        if check(uid, uid in pa_funcs, "PhysicalFunction", entry.get("name")):
            unknown_keys = sorted(set(entry["demand"]) - set(resources))
            if unknown_keys:
                raise InspectionError(f"Resource study: undeclared resource(s) {unknown_keys} on function {uid}")
            demands[uid] = entry
    capacities: dict[str, dict[str, Any]] = {}
    for uid, entry in sorted(spec["node_capacities"].items()):
        if check(uid, uid in pa_comps and pa_comps[uid].get("nature") == "NODE", "PA NODE", entry.get("name")):
            unknown_keys = sorted(set(entry["capacity"]) - set(resources))
            if unknown_keys:
                raise InspectionError(f"Resource study: undeclared resource(s) {unknown_keys} on node {uid}")
            capacities[uid] = entry
    item_rates: dict[str, float] = {}
    for uid, item_rate in sorted(spec.get("exchange_item_rates_kbps", {}).items()):
        if check(uid, types.get(uid) == "ExchangeItem", "ExchangeItem", None):
            item_rates[uid] = float(item_rate)
    fe_overrides: dict[str, float] = {}
    for uid, fe_rate in sorted(spec.get("exchange_rates_kbps", {}).items()):
        if check(uid, uid in fe_ids, "PA FunctionalExchange", None):
            fe_overrides[uid] = float(fe_rate)
    link_props: dict[str, dict[str, Any]] = {}
    for uid, entry in sorted(spec.get("link_properties", {}).items()):
        if check(uid, uid in link_ids, "PhysicalLink", entry.get("name")):
            link_props[uid] = entry

    # --- Node rollup ---
    hosted_funcs: dict[str, list[str]] = defaultdict(list)
    hosted_comps: dict[str, set[str]] = defaultdict(set)
    for fn in leaf_funcs:
        for host in function_hosts(fn):
            hosted_funcs[host].append(fn)
            hosted_comps[host].update(c for c in allocations.get(fn, []) if host in component_hosts(c))

    for fn in sorted(demands):
        if not function_hosts(fn):
            reason = "not allocated to a behavior component" if not allocations.get(fn) else "its component is not deployed on a NODE"
            add("CD-005", f"PhysicalFunction '{name_of(fn)}' has a resource demand but is {reason}.",
                element_id=fn, element_name=name_of(fn))
    for fn in leaf_funcs:
        if fn not in demands and function_hosts(fn):
            add("CD-006", f"PhysicalFunction '{name_of(fn)}' is deployed but has no resource demand.",
                element_id=fn, element_name=name_of(fn))

    def node_report(node: str, funcs: list[str]) -> dict[str, Any]:
        cap_entry = capacities.get(node)
        reserve = float(cap_entry.get("reserve_pct", default_reserve)) if cap_entry else default_reserve
        res_rows: dict[str, dict[str, Any]] = {}
        for key in resource_keys:
            load = round(sum(float(demands[f]["demand"].get(key, 0.0)) for f in funcs if f in demands), 6)
            capacity = float(cap_entry["capacity"][key]) if cap_entry and key in cap_entry["capacity"] else None
            usable = round(capacity * (1 - reserve / 100.0), 6) if capacity is not None else None
            res_rows[key] = {
                "load": load, "capacity": capacity, "usable": usable,
                "utilization_pct": _pct(load, capacity),
                "margin": None if usable is None else round(usable - load, 6),
                "status": _status(load, capacity, usable),
            }
        statuses = [r["status"] for r in res_rows.values()]
        overall = ("over" if "over" in statuses else "reserve" if "reserve" in statuses
                   else "unknown" if "unknown" in statuses else "within")
        return {"reserve_pct": reserve, "resources": res_rows, "status": overall}

    node_rows: dict[str, dict[str, Any]] = {}
    for node in hw_nodes:
        funcs = sorted(hosted_funcs.get(node, []))
        rep = node_report(node, funcs)
        node_rows[node] = {
            "id": node, "name": name_of(node),
            "components": sorted(hosted_comps.get(node, set())),
            "functions": funcs,
            "unknown_demand_functions": [f for f in funcs if f not in demands],
            **rep,
        }
        for key, row in rep["resources"].items():
            label = resources[key]["label"]
            unit = resources[key]["unit"]
            if row["status"] == "over":
                add("CD-001", f"Node '{name_of(node)}' {label} load {row['load']:g} {unit} exceeds capacity {row['capacity']:g} {unit}.",
                    element_id=node, element_name=name_of(node), related_ids=funcs)
            elif row["status"] == "reserve":
                add("CD-012", f"Node '{name_of(node)}' {label} load {row['load']:g} {unit} exceeds usable {row['usable']:g} {unit} ({rep['reserve_pct']:g}% reserve).",
                    element_id=node, element_name=name_of(node), related_ids=funcs)
            elif row["status"] == "unknown":
                add("CD-007", f"Node '{name_of(node)}' carries {label} load {row['load']:g} {unit} but declares no capacity.",
                    element_id=node, element_name=name_of(node))

    # --- Exchange routing & link rollup ---
    link_load: dict[str, float] = defaultdict(float)
    link_exchanges: dict[str, list[str]] = defaultdict(list)
    exchange_rows: list[dict[str, Any]] = []
    for fe in fe_rels:
        items = sorted(set(conveyed.get(fe["id"], [])))
        if fe["id"] in fe_overrides:
            rate: float | None = fe_overrides[fe["id"]]
            rate_source = "override"
        elif items and all(i in item_rates for i in items):
            rate = round(sum(item_rates[i] for i in items), 6)
            rate_source = "exchange_items"
        else:
            rate = None
            rate_source = "unknown"
        src_hosts = function_hosts(fe["source"])
        dst_hosts = function_hosts(fe["target"])
        route: list[str] = []
        if not src_hosts or not dst_hosts:
            status = "unbound"
        elif set(src_hosts) & set(dst_hosts):
            status = "local"
        else:
            best = _best_route(src_hosts, dst_hosts, adjacency)
            if best is None:
                status = "unroutable"
                add("CD-004", f"Exchange '{fe['name']}' between '{name_of(fe['source'])}' and '{name_of(fe['target'])}' has no PhysicalLink path between their nodes.",
                    element_id=fe["id"], element_name=fe["name"], related_ids=src_hosts + dst_hosts)
            else:
                status = "routed"
                route = best[2]
                for lid in route:
                    link_exchanges[lid].append(fe["id"])
                    if rate is not None:
                        link_load[lid] += rate
                if rate is None:
                    add("CD-008", f"Cross-node exchange '{fe['name']}' has no declared data rate.",
                        element_id=fe["id"], element_name=fe["name"])
        exchange_rows.append({
            "id": fe["id"], "name": fe["name"], "source": fe["source"], "target": fe["target"],
            "source_nodes": src_hosts, "target_nodes": dst_hosts, "exchange_items": items,
            "rate_kbps": rate, "rate_source": rate_source, "status": status, "route": route,
        })

    link_rows: dict[str, dict[str, Any]] = {}
    for link in link_rels:
        props = link_props.get(link["id"], {})
        bandwidth = float(props["bandwidth_kbps"]) if "bandwidth_kbps" in props else None
        reserve = float(props.get("reserve_pct", default_reserve))
        usable = round(bandwidth * (1 - reserve / 100.0), 6) if bandwidth is not None else None
        load = round(link_load.get(link["id"], 0.0), 6)
        status = _status(load, bandwidth, usable)
        link_rows[link["id"]] = {
            "id": link["id"], "name": link["name"] or name_of(link["id"]),
            "endpoints": [link["source"], link["target"]],
            "bandwidth_kbps": bandwidth, "usable_kbps": usable, "reserve_pct": reserve,
            "latency_ms": float(props["latency_ms"]) if "latency_ms" in props else None,
            "load_kbps": load, "utilization_pct": _pct(load, bandwidth),
            "margin_kbps": None if usable is None else round(usable - load, 6),
            "exchanges": sorted(link_exchanges.get(link["id"], [])), "status": status,
        }
        lname = link_rows[link["id"]]["name"]
        if status == "over":
            add("CD-002", f"PhysicalLink '{lname}' load {load:g} kbps exceeds bandwidth {bandwidth:g} kbps.",
                element_id=link["id"], element_name=lname, related_ids=link_rows[link["id"]]["exchanges"])
        elif status == "reserve":
            add("CD-012", f"PhysicalLink '{lname}' load {load:g} kbps exceeds usable {usable:g} kbps ({reserve:g}% reserve).",
                element_id=link["id"], element_name=lname)
        elif status == "unknown" and link_exchanges.get(link["id"]):
            add("CD-007", f"PhysicalLink '{lname}' carries {load:g} kbps but declares no bandwidth.",
                element_id=link["id"], element_name=lname)

    # --- Latency chains ---
    flows = {(r["source"], r["target"]) for r in fe_rels}
    chain_rows: dict[str, dict[str, Any]] = {}
    for cid, chain in sorted(spec.get("latency_chains", {}).items()):
        chain_funcs: list[str] = chain["functions"]
        valid = all([check(f, f in pa_funcs, "PhysicalFunction", None) for f in chain_funcs])
        steps: list[dict[str, Any]] = []
        total = 0.0
        unknown = not valid
        if valid:
            for i, fn in enumerate(chain_funcs):
                wcet = demands.get(fn, {}).get("wcet_ms")
                if wcet is None:
                    unknown = True
                else:
                    total += float(wcet)
                steps.append({"kind": "function", "id": fn, "name": name_of(fn),
                              "nodes": function_hosts(fn), "ms": wcet})
                if i + 1 == len(chain_funcs):
                    continue
                nxt = chain_funcs[i + 1]
                if (fn, nxt) not in flows:
                    add("CD-011", f"Chain '{cid}' step '{name_of(fn)}' -> '{name_of(nxt)}' has no modeled FunctionalExchange.",
                        element_id=fn, element_name=name_of(fn), related_ids=[nxt])
                hs, ht = function_hosts(fn), function_hosts(nxt)
                if not hs or not ht:
                    unknown = True
                    steps.append({"kind": "gap", "reason": "undeployed function", "ms": None})
                    continue
                if set(hs) & set(ht):
                    continue
                best = _best_route(hs, ht, adjacency)
                if best is None:
                    unknown = True
                    steps.append({"kind": "gap", "reason": "no physical route", "ms": None})
                    add("CD-004", f"Chain '{cid}' step '{name_of(fn)}' -> '{name_of(nxt)}' has no PhysicalLink path.",
                        element_id=fn, element_name=name_of(fn), related_ids=[nxt])
                    continue
                for lid in best[2]:
                    lat = link_rows[lid]["latency_ms"]
                    if lat is None:
                        unknown = True
                    else:
                        total += lat
                    steps.append({"kind": "link", "id": lid, "name": link_rows[lid]["name"], "ms": lat})
        deadline = float(chain["deadline_ms"])
        total = round(total, 6)
        if unknown:
            status = "unknown"
        elif total > deadline + 1e-12:
            status = "missed"
            add("CD-003", f"Chain '{chain.get('label') or cid}' latency {total:g} ms exceeds deadline {deadline:g} ms.",
                element_id=chain_funcs[0], element_name=chain.get("label") or cid, related_ids=chain_funcs)
        else:
            status = "met"
        chain_rows[cid] = {
            "id": cid, "label": chain.get("label") or cid, "functions": chain_funcs,
            "requirement_ids": chain.get("requirement_ids", []), "deadline_ms": deadline,
            "total_ms": total, "slack_ms": round(deadline - total, 6), "status": status, "steps": steps,
        }

    suggestions = _rebalance(node_rows, capacities, demands, allocations, component_hosts,
                             fe_rels, function_hosts, adjacency, resource_keys, default_reserve, name_of)

    sev_order = {s: i for i, s in enumerate(SEVERITIES)}
    findings.sort(key=lambda f: (sev_order[f["severity"]], f["code"], f["element_name"], f.get("element_id") or "", f["message"]))
    counts = {s: sum(1 for f in findings if f["severity"] == s) for s in SEVERITIES}
    node_utils = [r["utilization_pct"] for n in node_rows.values() for r in n["resources"].values()
                  if r["utilization_pct"] is not None]
    link_utils = [r["utilization_pct"] for r in link_rows.values() if r["utilization_pct"] is not None]
    slacks = [c["slack_ms"] for c in chain_rows.values() if c["status"] != "unknown"]
    return {
        "schema_version": 1,
        "model_digest": context["base_digest"],
        "study_digest": evidence.digest(spec),
        "basis": spec["basis"],
        "resources": resources,
        "nodes": node_rows,
        "links": link_rows,
        "exchanges": exchange_rows,
        "chains": chain_rows,
        "suggestions": suggestions,
        "findings": findings,
        "counts": {"total": len(findings), **counts},
        "summary": {
            "nodes": len(node_rows),
            "nodes_over": sum(1 for n in node_rows.values() if n["status"] == "over"),
            "links": len(link_rows),
            "links_over": sum(1 for lk in link_rows.values() if lk["status"] == "over"),
            "routed_exchanges": sum(1 for e in exchange_rows if e["status"] == "routed"),
            "local_exchanges": sum(1 for e in exchange_rows if e["status"] == "local"),
            "chains_met": sum(1 for c in chain_rows.values() if c["status"] == "met"),
            "chains_missed": sum(1 for c in chain_rows.values() if c["status"] == "missed"),
            "chains_unknown": sum(1 for c in chain_rows.values() if c["status"] == "unknown"),
            "max_node_utilization_pct": max(node_utils) if node_utils else None,
            "max_link_utilization_pct": max(link_utils) if link_utils else None,
            "worst_slack_ms": min(slacks) if slacks else None,
        },
        "projection_issues": projection_issues,
        "finding_catalog": {c: {"severity": f.severity, "title": f.title, "remediation": f.remediation}
                            for c, f in FINDINGS.items()},
        "method": ("Node load = sum of demands of leaf PhysicalFunctions allocated to behavior components deployed on "
                   "the node. Cross-node FunctionalExchanges are routed over the shortest PhysicalLink path (hop count, "
                   "ties broken by UUID); link load is the aggregate rate of routed exchanges (half-duplex, conservative). "
                   "Chain latency = sum of function WCETs plus per-hop link latency. Usable = capacity x (1 - reserve)."),
        "verification": "not_run",
        "engineering_approval": "pending",
    }


def _rebalance(
    node_rows: dict[str, dict[str, Any]],
    capacities: dict[str, dict[str, Any]],
    demands: dict[str, dict[str, Any]],
    allocations: dict[str, list[str]],
    component_hosts: Any,
    fe_rels: list[dict[str, Any]],
    function_hosts: Any,
    adjacency: dict[str, list[tuple[str, str]]],
    resource_keys: list[str],
    default_reserve: float,
    name_of: Any,
) -> list[dict[str, Any]]:
    """Greedy, deterministic advisory redeployment of behavior components off overloaded nodes."""
    loads = {n: {k: r["resources"][k]["load"] for k in resource_keys} for n, r in node_rows.items()}
    usable: dict[str, dict[str, float | None]] = {
        n: {k: r["resources"][k]["usable"] for k in resource_keys} for n, r in node_rows.items()
    }

    comp_funcs: dict[str, list[str]] = defaultdict(list)
    for fn, comps in allocations.items():
        for c in comps:
            comp_funcs[c].append(fn)

    def comp_demand(comp: str) -> dict[str, float]:
        return {k: sum(float(demands[f]["demand"].get(k, 0.0)) for f in comp_funcs.get(comp, []) if f in demands)
                for k in resource_keys}

    def over_usable(node: str) -> bool:
        return any(usable[node][k] is not None and loads[node][k] > (usable[node][k] or 0) + 1e-12 for k in resource_keys)

    placement: dict[str, list[str]] = {}
    suggestions: list[dict[str, Any]] = []
    for node in sorted(node_rows):
        if node not in capacities or not over_usable(node):
            continue
        movable = sorted(node_rows[node]["components"],
                         key=lambda c: (-sum(comp_demand(c).values()), c))
        for comp in movable:
            if not over_usable(node):
                break
            need = comp_demand(comp)
            if not any(need.values()):
                continue
            candidates = []
            for target in sorted(node_rows):
                if target == node or target not in capacities:
                    continue
                fits = all(usable[target][k] is None and need[k] == 0
                           or (usable[target][k] is not None and loads[target][k] + need[k] <= (usable[target][k] or 0) + 1e-12)
                           for k in resource_keys)
                if not fits:
                    continue
                placement[comp] = [target]
                routable = True
                for fe in fe_rels:
                    if fe["source"] in comp_funcs.get(comp, []) or fe["target"] in comp_funcs.get(comp, []):
                        def hosts(fn: str) -> list[str]:
                            cs = allocations.get(fn, [])
                            return sorted({h for c in cs for h in (placement.get(c) or component_hosts(c))})
                        s, t = hosts(fe["source"]), hosts(fe["target"])
                        if s and t and not set(s) & set(t) and _best_route(s, t, adjacency) is None:
                            routable = False
                            break
                del placement[comp]
                if not routable:
                    continue
                headroom = min((((usable[target][k] or 0) - loads[target][k] - need[k]) / (usable[target][k] or 1)
                                for k in resource_keys if usable[target][k] is not None), default=0.0)
                candidates.append((-headroom, target))
            if not candidates:
                continue
            target = sorted(candidates)[0][1]
            placement[comp] = [target]
            for k in resource_keys:
                loads[node][k] = round(loads[node][k] - need[k], 6)
                loads[target][k] = round(loads[target][k] + need[k], 6)
            suggestions.append({
                "component": comp, "component_name": name_of(comp),
                "from_node": node, "from_name": name_of(node),
                "to_node": target, "to_name": name_of(target),
                "moved_demand": need,
                "resulting_load": {node: dict(loads[node]), target: dict(loads[target])},
                "status": "draft",
                "note": "Advisory only. Redeploy in Capella (or via a reviewed proposal) and re-run the analysis.",
            })
    return suggestions


def evaluate_project(
    root: Path,
    study_path: Path,
    *,
    workcopy: str | None = None,
    fail_on: str = "error",
) -> dict[str, Any]:
    if fail_on not in ("none", "error", "warning"):
        raise InspectionError("fail_on must be one of: none, error, warning")
    spec = json.loads(inside(root, str(study_path)).read_text(encoding="utf-8-sig"))
    report = evaluate(evidence.model_context(root, workcopy), spec)
    passed = True
    if fail_on == "error" and report["counts"]["error"]:
        passed = False
    elif fail_on == "warning" and (report["counts"]["error"] + report["counts"]["warning"]):
        passed = False
    report.update(workcopy=workcopy or "reference", fail_on=fail_on, passed=passed,
                  study_path=Path(study_path).as_posix())
    return report


def _fmt(value: float | None, unit: str = "") -> str:
    if value is None:
        return "unknown"
    return f"{value:g}{(' ' + unit) if unit else ''}"


def format_text(report: dict[str, Any]) -> str:
    res = report["resources"]
    s = report["summary"]
    lines = [
        f"SEH HW/SW Co-design: {report['counts']['error']} error, {report['counts']['warning']} warning, {report['counts']['info']} info",
        f"Target: {report.get('workcopy', 'reference')} · Model digest: {report['model_digest'][:16]}",
        "",
        "Nodes:",
    ]
    for n in report["nodes"].values():
        parts = [f"{res[k]['label']} {_fmt(r['load'])}/{_fmt(r['usable'])} {res[k]['unit']} ({_fmt(r['utilization_pct'])}%)"
                 for k, r in n["resources"].items()]
        lines.append(f"  [{n['status'].upper():7s}] {n['name']}: " + " · ".join(parts))
    lines.append("Links:")
    for lk in report["links"].values():
        lines.append(f"  [{lk['status'].upper():7s}] {lk['name']}: {_fmt(lk['load_kbps'])}/{_fmt(lk['usable_kbps'])} kbps "
                     f"({_fmt(lk['utilization_pct'])}%), latency {_fmt(lk['latency_ms'], 'ms')}")
    if report["chains"]:
        lines.append("Latency chains:")
        for c in report["chains"].values():
            lines.append(f"  [{c['status'].upper():7s}] {c['label']}: {_fmt(c['total_ms'])} / {_fmt(c['deadline_ms'])} ms "
                         f"(slack {_fmt(c['slack_ms'])} ms)")
    lines.append(f"Exchanges: {s['routed_exchanges']} routed, {s['local_exchanges']} local")
    if report["findings"]:
        lines.append("")
        for f in report["findings"]:
            lines.append(f"  [{f['severity'].upper():7s}] {f['code']} {f['message']}")
    for sug in report["suggestions"]:
        lines.append(f"  Suggestion (draft): move '{sug['component_name']}' from '{sug['from_name']}' to '{sug['to_name']}'.")
    lines.append(f"Gate status: {'PASSED' if report.get('passed', True) else 'FAILED'}")
    return "\n".join(lines)


def format_markdown(report: dict[str, Any], *, title: str = "SEH HW/SW Co-design Margins") -> str:
    res = report["resources"]
    status = "PASS" if report.get("passed", True) else "FAIL"
    lines = [
        f"## {title} [{status}]", "",
        f"- **Target:** `{report.get('workcopy', 'reference')}` (`{report['model_digest'][:16]}`)",
        f"- **Findings:** `{report['counts']['error']}` error(s) · `{report['counts']['warning']}` warning(s) · `{report['counts']['info']}` info",
        "", "### Nodes", "",
        "| Node | Status | " + " | ".join(f"{res[k]['label']} ({res[k]['unit']})" for k in res) + " |",
        "| :--- | :---: | " + " | ".join(":---:" for _ in res) + " |",
    ]
    for n in report["nodes"].values():
        cells = [f"{_fmt(r['load'])} / {_fmt(r['usable'])} ({_fmt(r['utilization_pct'])}%)" for r in n["resources"].values()]
        lines.append(f"| {n['name']} | `{n['status']}` | " + " | ".join(cells) + " |")
    lines += ["", "### Physical links", "", "| Link | Status | Load / usable (kbps) | Utilization | Latency |",
              "| :--- | :---: | :---: | :---: | :---: |"]
    for lk in report["links"].values():
        lines.append(f"| {lk['name']} | `{lk['status']}` | {_fmt(lk['load_kbps'])} / {_fmt(lk['usable_kbps'])} | "
                     f"{_fmt(lk['utilization_pct'])}% | {_fmt(lk['latency_ms'], 'ms')} |")
    if report["chains"]:
        lines += ["", "### Latency chains", "", "| Chain | Status | Total / deadline (ms) | Slack (ms) |",
                  "| :--- | :---: | :---: | :---: |"]
        for c in report["chains"].values():
            lines.append(f"| {c['label']} | `{c['status']}` | {_fmt(c['total_ms'])} / {_fmt(c['deadline_ms'])} | {_fmt(c['slack_ms'])} |")
    if report["findings"]:
        lines += ["", "### Findings", "", "| Severity | Code | Message |", "| :--- | :--- | :--- |"]
        lines += [f"| `{f['severity']}` | `{f['code']}` | {f['message']} |" for f in report["findings"]]
    if report["suggestions"]:
        lines += ["", "### Draft redeployment suggestions", ""]
        lines += [f"- Move **{s['component_name']}** from **{s['from_name']}** to **{s['to_name']}** (advisory)."
                  for s in report["suggestions"]]
    lines += ["", "> *Deterministic draft estimates bound to Capella UUIDs. Not a substitute for timing analysis or measurement.*"]
    return "\n".join(lines) + "\n"
