"""Freeze a draft variant decision and a bounded physical-node proposal."""
import json
from html import escape

from . import architecture, budgets, evidence, guided, lifecycle, trades, variants, verification, workflow
from .inspection import InspectionError, inside


def require(ok, message):
    if not ok:
        raise InspectionError("Decision: " + message)


def plan(root, args):
    def read(path):
        return json.loads(inside(root, path).read_bytes())

    selection = read(args.selection)
    spec, study, options = map(read, (args.variants, args.budgets, args.trade_offs))
    lifecycle.load_state(root, args.workcopy)
    context = evidence.model_context(root, args.workcopy)
    records = guided.read_records(root, args.records, args.workcopy)
    data = architecture.build(context, records)
    data["verification"] = verification.matrix(records, [])
    family = variants.compile_family(spec, data)
    report = budgets.evaluate(study, family)
    require(set(selection) == {"schema_version","study_digest","profile","preferences","alternative",
                               "rationale","parent_id","configuration_digest"} and selection["schema_version"] == 1,
            "unexpected selection fields")
    require(selection["study_digest"] == evidence.digest(options), "stale trade study")
    profile = selection["profile"]
    require(profile in options["profiles"], "unknown stakeholder profile")
    rationale = selection["rationale"]
    require(isinstance(rationale,str) and rationale.strip(), "give a selection rationale")
    if options.get("schema_version") == 2:
        require(
            "weights" in selection["preferences"]
            and set(selection["preferences"]) <= {"weights", "required_providers", "ceilings", "floors"},
            "invalid preferences",
        )
    else:
        require(set(selection["preferences"]) == {"weights", "required", "cost_cap"}, "invalid preferences")
    effective = {**options,"profiles":{profile:selection["preferences"]}}
    trade = trades.evaluate(effective,family,report)
    result = trade["profiles"][profile]
    key = selection["alternative"]
    eligible = {r["alternative_id"]:r["score"] for r in result["rankings"]}
    require(key in eligible, "alternative excluded or unknown")
    candidates = {c["id"]:c for c in trade["candidates"]}
    require(len(candidates) >= 2, "a decision needs alternatives")
    chosen = candidates[key]
    config = next(p for p in family["products"] if p["id"] == chosen["product"])
    require(selection["configuration_digest"] == config["configuration_digest"], "stale product revision")
    parent = selection["parent_id"]
    components = [family["providers"][k]["component"] for k in config["providers"]]
    nodes = data["elements"]
    require(parent in nodes and nodes[parent]["layer"] == "PA" and nodes[parent]["category"] == "component"
            and not nodes[parent]["is_actor"] and all(nodes[c]["parent"] == parent for c in components),
            "expected the shared physical parent of the selected providers")
    # Only bind requirements with a retained path through a selected processing function.
    functions = {fn for path in config["modes"].values() for fn in path}
    impacted = [t for t in config["traces"] if any(p["steps"]["PA"] in functions for p in t["paths"])]
    ids = sorted(t["requirement_id"] for t in impacted)
    require(ids, "no traced requirements in the selected path")
    did = "DEC-" + args.run_id
    source = "SRC-" + did
    packet = dict(selection=selection, variants=spec, budgets=study, options=options,
                  model_digest=data["model_digest"], evidence_digest=data["evidence_digest"],
                  decision_id=did, status="draft", effective_digest=trade["study_digest"],
                  ranking=result, selected=chosen, impact=dict(requirements=ids, paths=impacted,
                      criteria=[c for c in config["criteria"] if c["requirement_id"] in ids],
                      retained_exchanges=config["exchanges"], excluded_from_variant=config["excluded"],
                      modes=config["modes"], provider_components=components))
    records["sources"].append(dict(id=source,status="draft",kind="document",
        locator=f"runs/{args.run_id}/inputs/decision.json",excerpt=f"{profile} / {key}. {options['basis']}"))
    reqs = [r for r in records["requirements"] if r["id"] in ids]
    records["decisions"].append(dict(id=did,status="draft",question="Which physical configuration should be evaluated?",
        alternatives=sorted(candidates), selected_alternative=key, rationale=rationale,source_ids=[source],
        assumption_ids=sorted({i for r in reqs for i in r["assumption_ids"]})))
    for record,target in [(rid,parent) for rid in ids] + [(did,i) for i in [parent,*components]]:
        records["links"].append(dict(id="LINK-"+evidence.digest([did,record,target])[:24],status="draft",
            record_id=record,model_id=target,relation="placement",rationale=f"Candidate scope of {did}"))
    summary = budgets.describe_inputs(chosen["inputs"], report.get("model"))
    description = (f"{did} draft. {key}. Default {config['default']}. Providers {', '.join(config['providers'])}. "
                   f"{summary} Deployment pending. Unverified assumptions.")
    operation = dict(id="OP-HOST",action="add_component",parent_id=parent,nature="NODE",
                     name=f"{config['id']} hardware ({did})",description=escape(description))
    proposal = dict(schema_version=1,id="PROP-"+did,status="draft",review_required=True,
                    decision=dict(id=did,run=args.run_id,digest=evidence.digest(packet)),
                    base_digest=context["base_digest"],evidence_digest=evidence.digest(records),
                    requirement_ids=ids,operations=[operation],operation_requirements={"OP-HOST":ids},
                    affected_ids=sorted({parent,*components,*functions}),rationale=rationale,
                    expected_checks=["Check host identity, provider eligibility and preserved shared behavior.",
                                     "Review deployment, physical fit, cost and measured performance separately."])
    run = workflow.run(root,args.run_id,"Evaluate "+key,records,proposal,workcopy=args.workcopy,decision_packet=packet)
    return dict(passed=run["passed"],status=run["status"],decision=did,alternative=key,
                leaders=result["leading_candidates"],score=eligible[key],requirements=ids,
                inputs=f"runs/{args.run_id}/inputs",human_review=run["human_review"])


def check_frozen(root, proposal, records, workcopy):
    ref = proposal["decision"]
    folder, run = workflow.read_run(root,ref["run"])
    packet = json.loads((folder/"inputs/decision.json").read_bytes())
    require(run["status"] == "proposal_ready" and run["workcopy"] == workcopy
            and run["proposal_digest"] == evidence.digest(proposal)
            and run["evidence_digest"] == evidence.digest(records)
            and ref["digest"] == evidence.digest(packet) and ref["id"] == packet["decision_id"],
            "selection or proposal differs from the frozen plan")
