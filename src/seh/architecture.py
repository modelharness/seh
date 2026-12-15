"""Read-only, UUID-based projection of the saved semantic graph."""
from collections import defaultdict
from itertools import product

from .evidence import validate_records
from .inspection import InspectionError

LAYERS = ("OA", "SA", "LA", "PA")
FUNCTIONS = dict(zip(("OperationalActivity", "SystemFunction", "LogicalFunction", "PhysicalFunction"), LAYERS))
COMPONENTS = dict(zip(("Entity", "SystemComponent", "LogicalComponent", "PhysicalComponent"), LAYERS))
ARCHITECTURES = dict(zip(("OperationalAnalysis", "SystemAnalysis", "LogicalArchitecture", "PhysicalArchitecture"), LAYERS))
ENDPOINTS = {
    "FunctionRealization": ("sourceElement", "targetElement"),
    "ComponentRealization": ("sourceElement", "targetElement"),
    "ComponentFunctionalAllocation": ("sourceElement", "targetElement"),
    "FunctionalExchange": ("source", "target"),
    "ComponentExchange": ("source", "target"),
    "PartDeploymentLink": ("deployedElement", "location"),
    "PhysicalLink": ("linkEnds", "linkEnds"),
}
ANCHORS = {"candidate_target", "allocated_to", "satisfied_by"}


def project(context, *, model_id="system"):
    """Resolve ports and parts to owners, retaining the actual endpoint IDs."""
    nodes = context["nodes"]
    types = {uid: node["type"].rsplit(":", 1)[-1] for uid, node in nodes.items()}
    refs = defaultdict(lambda: defaultdict(list))
    parents = {}
    for edge in context["edges"]:
        if edge["relation"] == "contains":
            parents[edge["target"]] = edge["source"]
        else:
            refs[edge["source"]][edge["relation"]].append(edge["target"])

    def one(uid, field):
        values = refs[uid][field]
        return values[0] if len(values) == 1 else None

    def owner(uid):
        if types.get(uid) == "PhysicalLinkEnd":
            port = one(uid, "port")
            return parents.get(port) if types.get(port) == "PhysicalPort" else None
        if types.get(uid) in ("ComponentPort", "FunctionInputPort", "FunctionOutputPort", "PhysicalPort"):
            return parents.get(uid)
        if types.get(uid) == "Part":
            return one(uid, "abstractType")
        return uid

    elements, relations, issues = {}, [], []
    for uid, kind in sorted(types.items()):
        layer = FUNCTIONS.get(kind) or COMPONENTS.get(kind)
        if not layer:
            continue
        cursor = parents.get(uid)
        while cursor and types[cursor] not in ARCHITECTURES:
            cursor = parents.get(cursor)
        system = parents.get(cursor)
        if ARCHITECTURES.get(types.get(cursor)) != layer or types.get(system) != "SystemEngineering":
            issues.append(f"Check architecture containment of {uid}")
            continue
        elements[uid] = dict(id=uid, type=kind, layer=layer, system=system, model_id=model_id,
                             category="function" if kind in FUNCTIONS else "component",
                             parent=parents.get(uid), name=nodes[uid]["name"],
                             nature=nodes[uid].get("nature", "UNSET"), is_actor=nodes[uid].get("is_actor", False))
    for uid, kind in sorted(types.items()):
        if kind not in ENDPOINTS:
            continue
        if kind == "PhysicalLink":
            ends = refs[uid]["linkEnds"]
            a, b = ends if len(ends) == 2 else (None, None)
        else:
            a, b = (one(uid, field) for field in ENDPOINTS[kind])
        src, dst = owner(a), owner(b)
        if src not in elements or dst not in elements:
            issues.append(f"Unresolved {kind} endpoints on {uid}")
            continue
        s, t = elements[src], elements[dst]
        delta = LAYERS.index(s["layer"]) - LAYERS.index(t["layer"])
        expected = "function" if kind.startswith("Function") else "component"
        target_kind = "function" if kind == "ComponentFunctionalAllocation" else expected
        valid = s["system"] == t["system"] and s["category"] == expected and t["category"] == target_kind
        if kind.endswith("Realization") or kind == "ComponentFunctionalAllocation":
            valid &= (a, b) == (src, dst)
        if not valid or delta != int(kind.endswith("Realization")):
            issues.append(f"Invalid {kind} direction, type or layer on {uid}")
            continue
        relations.append(dict(id=uid, type=kind, name=nodes[uid]["name"], source=src, target=dst,
                              source_endpoint=a, target_endpoint=b, layer=s["layer"], model_id=model_id))
    # Preserve native exchange refinements separately from the function path graph.
    flows = {r["id"]: r for r in relations if r["type"] == "FunctionalExchange"}
    for uid, kind in sorted(types.items()):
        if kind != "FunctionalExchangeRealization":
            continue
        lower, higher = (flows.get(one(uid, attr)) for attr in ("sourceElement", "targetElement"))
        if not lower or not higher:
            issues.append(f"Unresolved exchange realization {uid}")
            continue
        for row, other, key in ((lower, higher, "realizes"), (higher, lower, "realized_by")):
            row.setdefault(key, []).append(dict(id=uid, exchange=other["id"]))
    return elements, relations, issues


def paths(elements, relations, anchors):
    """Walk each direction independently. Never jump sideways via a shared ancestor."""
    up, down = defaultdict(list), defaultdict(list)
    for link in relations:
        if link["type"] in ("FunctionRealization", "ComponentRealization"):
            up[link["source"]].append((link["target"], link["id"]))
            down[link["target"]].append((link["source"], link["id"]))

    def branches(uid, graph):
        if not graph[uid]:
            yield (), ()
        for other, rid in graph[uid]:
            for ids, links in branches(other, graph):
                yield (other, *ids), (rid, *links)

    unique = {}
    for link in anchors:
        uid = link["model_id"]
        for (earlier, left), (later, right) in product(branches(uid, up), branches(uid, down)):
            chain = (*reversed(earlier), uid, *later)
            realizations = (*reversed(left), *right)
            ids = unique.setdefault((chain, realizations), [])
            if "id" in link:
                ids.append(link["id"])
    for (chain, realizations), ids in sorted(unique.items()):
        steps = {elements[i]["layer"]: i for i in chain}
        yield dict(steps=steps, realization_ids=list(realizations), anchor_ids=sorted(ids),
                   missing=[layer for layer in LAYERS if layer not in steps])


def build(context, records):
    check = validate_records(records, context)
    if not check["passed"]:
        raise InspectionError("; ".join(check["errors"]))
    elements, relations, issues = project(context)
    rows, gaps = [], []
    owners = defaultdict(list)
    children = defaultdict(list)
    for uid, node in elements.items():
        if node["category"] == "function" and node["parent"] in elements:
            children[node["parent"]].append(uid)
    for uid in children:
        elements[uid]["group"] = True
    realized = {r["target"] for r in relations if r["type"] == "FunctionRealization"}
    for rel in relations:
        if rel["type"] == "ComponentFunctionalAllocation":
            owners[rel["target"]].append(rel["id"])
    needs = {n["id"]: n for n in records["needs"]}
    sources = {s["id"] for s in records["sources"] if s["status"] != "rejected" and s["kind"] != "model_context"}
    rejected = {r["id"] for key, group in records.items() if key != "schema_version"
                for r in group if r["status"] == "rejected"}
    used = set()
    for req in records["requirements"]:
        rid = req["id"]
        if rid in rejected:
            continue
        used.update(req["need_ids"])
        links = [link for link in records["links"] if link["record_id"] == rid and link["relation"] in ANCHORS
                 and link["status"] != "rejected" and elements.get(link["model_id"], {}).get("category") == "function"]
        chains = list(paths(elements, relations, links))
        for nid in req["need_ids"]:
            need = needs[nid]
            if not sources.intersection(need["source_ids"]):
                gaps.append(dict(id=rid, text=f"Provide a stakeholder or document source for {nid}."))
            dependencies = {nid, *need["source_ids"], *need["assumption_ids"], *req["source_ids"], *req["assumption_ids"]}
            for dep in sorted(dependencies & rejected):
                gaps.append(dict(id=rid, text=f"Resolve rejected evidence {dep}."))
        if not chains:
            gaps.append(dict(id=rid, text="Choose an explicit function or activity anchor."))
        for branch in chains:
            if branch["missing"]:
                gaps.append(dict(id=rid, text="Missing " + ", ".join(branch["missing"]) + " on this branch.",
                                 steps=branch["steps"]))
        traced = {i for branch in chains for i in branch["steps"].values()}
        scope = set(traced)
        pending = list(traced)
        while pending:
            for child in children[pending.pop()]:
                if child not in scope:
                    scope.add(child)
                    pending.append(child)
        # Descendants are structural review candidates. Do not add them to the requirement path.
        for uid in sorted(scope):
            expected = 0 if children[uid] else 1
            if len(owners[uid]) != expected:
                gaps.append(dict(id=rid, model_id=uid, text=f"Review allocation of {elements[uid]['name']} ({len(owners[uid])} owners)."))
            if uid not in traced and not children[uid] and uid not in realized and elements[uid]["layer"] != "PA":
                gaps.append(dict(id=rid, model_id=uid, text="Review missing downstream realization of child " + elements[uid]["name"] + "."))
        rows.append(dict(requirement_id=rid, paths=chains, all_layers=bool(chains) and all(not p["missing"] for p in chains)))
    for nid in sorted(needs.keys() - used - rejected):
        gaps.append(dict(id=nid, text="Draft a requirement for this need."))
    if not rows:
        gaps.append(dict(id="Scope", text="No active requirements supplied."))
    # Start at the earliest element of every connected realization path.
    realizing = {r["source"] for r in relations if r["type"].endswith("Realization")}
    starts = [{"model_id": uid} for uid in elements if uid not in realizing]
    return dict(schema_version=1, status="candidate_design", model_digest=context["base_digest"],
                model_paths=list(paths(elements, relations, starts)),
                evidence_digest=check["evidence_digest"], records=records, elements=elements,
                relations=relations, traces=rows, gaps=gaps, issues=issues,
                unresolved_references=context["unresolved_references"],
                native_capella_validation="not_run", behavioral_verification="not_run", engineering_approval="pending")
