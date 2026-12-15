"""Single-host deployment of a frozen product choice through native PA part links."""
from collections import defaultdict
import json

from . import architecture, budgets, decisions, evidence, guided, lifecycle, workflow
from .inspection import InspectionError


def require(ok, message):
    if not ok:
        raise InspectionError("Deployment: " + message)


def validate_scope(context, proposal, operations):
    if (not operations or len(operations) != len(proposal["operations"]) or "deployment" not in proposal
            or "decision" in proposal or len({o["host_id"] for o in operations}) != 1):
        return ["Use a dedicated deployment plan with one host"]
    elements, relations, issues = architecture.project(context)
    assigned = {r["source"] for r in relations if r["type"] == "PartDeploymentLink"}
    parts = defaultdict(list)
    for edge in context["edges"]:
        if (edge["relation"] == "abstractType" and
                context["nodes"][edge["source"]]["type"].endswith(":Part")):
            parts[edge["target"]].append(edge["source"])
    errors = list(issues)
    for op in operations:
        cid, hid = op["component_id"], op["host_id"]
        c, h = elements.get(cid), elements.get(hid)
        if (not c or not h or c["nature"] != "BEHAVIOR" or h["nature"] != "NODE"
                or c["type"] != "PhysicalComponent" or h["type"] != "PhysicalComponent"
                or c["is_actor"] or h["is_actor"] or c["parent"] != h["parent"]
                or len(parts[cid]) != 1 or len(parts[hid]) != 1):
            errors.append("Expected sibling PA behavior and host with unique parts")
        if cid in assigned:
            errors.append("Duplicate or existing deployment for "+cid)
        assigned.add(cid)
    return errors


def frozen(root, proposal, records, workcopy):
    ref = proposal["deployment"]
    folder, run = workflow.read_run(root,ref["run"])
    packet = json.loads((folder/"inputs/deployment.json").read_bytes())
    require(run["status"] == "proposal_ready" and run["workcopy"] == workcopy
            and run["proposal_digest"] == evidence.digest(proposal)
            and run["evidence_digest"] == evidence.digest(records)
            and evidence.digest(packet) == ref["digest"] and packet["decision_id"] == ref["decision_id"],
            "inputs differ from the original deployment plan")
    return packet


def plan(root, args):
    host_run = workflow.show(root,args.host_run)["run"]
    require(host_run["passed"] and host_run["destination"] == args.workcopy, "wrong host application")
    folder, _, files = lifecycle.load_state(root,args.workcopy)
    receipt = json.loads((folder/"application.json").read_bytes())
    require(evidence.digest(receipt) == host_run["application_digest"] and "decision" in receipt,
            "host decision receipt mismatch")
    original = json.loads((folder/"proposal.json").read_bytes())
    decisions.check_frozen(root,original,json.loads((folder/"evidence.json").read_bytes()),host_run["workcopy"])
    ref = receipt["decision"]
    choice = json.loads((workflow.run_folder(root,ref["run"])/"inputs/decision.json").read_bytes())
    require(evidence.digest(choice)==ref["digest"], "host selection was changed")
    host, = receipt["outcomes"]
    require(host["action"]=="add_component" and host["attributes"]["nature"]=="NODE", "expected NODE")
    hid = host["id"]
    context = evidence.model_context(root,args.workcopy)
    require(context["base_digest"] == evidence.digest(files), "source changed")
    records = guided.read_records(root,None,args.workcopy)
    nodes, relations, issues = architecture.project(context)
    require(not issues and not context["unresolved_references"], "resolve model references first")
    impact, selected = choice["impact"], choice["selected"]
    modes = impact["modes"]
    budget_model = choice["budgets"].get("model")
    capacity = budgets.compare(
        dict(id=selected["product"], modes=modes, configuration_digest=selected["configuration_digest"]),
        selected["inputs"],
        model=budget_model,
    )
    require(capacity == selected["budget"] and capacity["status"]=="within",
            "unknown, exceeded or inconsistent host budget")
    owners, requirements = defaultdict(set), defaultdict(set)
    for edge in relations:
        if edge["type"] == "ComponentFunctionalAllocation" and edge["layer"]=="PA":
            owners[edge["target"]].add(edge["source"])
    for trace in impact["paths"]:
        for path in trace["paths"]:
            requirements[path["steps"]["PA"]].add(trace["requirement_id"])
    groups = defaultdict(list)
    for fn in sorted(requirements):
        require(len(owners[fn]) == 1, "ambiguous allocation for "+fn)
        cid, = owners[fn]
        if nodes[cid]["is_actor"]:
            continue
        require(cid not in impact["excluded_from_variant"] and nodes[cid]["nature"]=="BEHAVIOR",
                "unexpected component in selected path")
        groups[cid].append(fn)
    included = {f for fns in groups.values() for f in fns}
    require(set(impact["provider_components"]) <= groups.keys()
            and all(set(path)<=included for path in modes.values()), "incomplete mode coverage")
    require(not any(r["type"]=="PartDeploymentLink" and r["target"]==hid for r in relations),
            "host already has an unbudgeted deployment")
    require(all(fn in included for fn,cs in owners.items() if cs.intersection(groups)),
            "unaccounted function on a selected component")
    operations, bindings, affected = [], {}, {hid,*included}
    for cid in sorted(groups):
        oid = "OP-DEPLOY-"+cid
        operations.append(dict(id=oid,action="deploy_component",component_id=cid,host_id=hid))
        bindings[oid] = sorted({rid for fn in groups[cid] for rid in requirements[fn]})
        affected.add(cid)
        for rid in bindings[oid]:
            for target in (cid,hid):
                if not any(l["model_id"]==target and l["record_id"]==rid and l["status"]!="rejected"
                           for l in records["links"]):
                    records["links"].append(dict(id="LINK-"+evidence.digest([rid,target,args.run_id])[:24],
                        status="draft",record_id=rid,model_id=target,relation="placement",
                        rationale="Proposed hosting of traced PA functions for "+ref["id"]))
    packet = dict(decision_id=ref["id"],host_run=args.host_run,host=hid,components=dict(groups),
                  id=selected["product"],choice=selected["id"],modes=modes,configuration_digest=selected["configuration_digest"],
                  inputs=selected["inputs"],capacity=capacity,basis=choice["budgets"]["basis"])
    if budget_model is not None:
        packet["model"] = budget_model
    proposal = dict(schema_version=1,id="DEPLOY-"+args.run_id,status="draft",review_required=True,
                    deployment=dict(run=args.run_id,digest=evidence.digest(packet),decision_id=ref["id"]),
                    base_digest=context["base_digest"],evidence_digest=evidence.digest(records),
                    requirement_ids=sorted({r for rs in bindings.values() for r in rs}),
                    operations=operations,operation_requirements=bindings,affected_ids=sorted(affected),
                    rationale="Host the selected behavior parts on the decision node while preserving function ownership.",
                    expected_checks=["Verify native deployment endpoints, unchanged allocations and selected host capacity."])
    run = workflow.run(root,args.run_id,"Plan physical deployment for "+ref["id"],records,proposal,
                       workcopy=args.workcopy,deployment_packet=packet)
    return dict(passed=run["passed"],status=run["status"],components=len(groups),functions=len(included),
                capacity=capacity,inputs=f"runs/{args.run_id}/inputs",human_review=run["human_review"],
                errors=run["steps"][-1].get("result",{}).get("errors",[]))


def review(root, workcopy, data):
    folder, _, files = lifecycle.load_state(root,workcopy)
    require(data["model_digest"] == evidence.digest(files),"model changed")
    visited = set()
    while (folder / "capture.json").exists():
        require(folder not in visited, "capture lineage cycle")
        visited.add(folder)
        capture = json.loads((folder / "capture.json").read_bytes())
        folder, state, parent = lifecycle.load_state(root, capture["parent"])
        require(evidence.digest(parent) == capture["base_digest"]
                and files.keys() == parent.keys()
                and all(files[k] == parent[k] for k in files if k != state["entrypoint"]),
                "semantic changes require deployment review")
        files = parent
    receipt = json.loads((folder/"application.json").read_bytes())
    proposal = json.loads((folder/"proposal.json").read_bytes())
    require("deployment" in proposal and evidence.digest(proposal)==receipt["proposal_digest"],
            "expected an applied deployment")
    expected = workflow.read_run(root,proposal["deployment"]["run"])[1]
    packet = frozen(root,proposal,data["records"],expected["workcopy"])
    host = packet["host"]
    actual = {r["source"]:r["id"] for r in data["relations"]
              if r["type"]=="PartDeploymentLink" and r["target"]==host}
    require(actual == {o["component_id"]:o["id"] for o in receipt["outcomes"]}
            and actual.keys() == packet["components"].keys(), "deployment set differs from plan")
    for cid, functions in packet["components"].items():
        require({r["target"] for r in data["relations"] if r["type"]=="ComponentFunctionalAllocation"
                 and r["source"]==cid} == set(functions),"allocation mismatch")
    computed = budgets.compare(packet, packet["inputs"], model=packet.get("model"))
    require(computed==packet["capacity"],"budget mismatch")
    return dict(**packet,links=actual,model_digest=data["model_digest"],verification="not_run")
