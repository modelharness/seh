"""Draft intake and one-layer planning through the audited SEH workflow."""
import json
import re

from . import architecture, evidence, workflow
from .inspection import InspectionError, inside
from .lifecycle import directory


def read_records(root, path, workcopy=None):
    if path is None and workcopy:
        folder = directory(root, workcopy)
        linked = folder / "linked-evidence.json"
        receipt = folder / "application.json"
        if not receipt.exists():
            receipt = folder / "capture.json"
        if receipt.exists():
            expected = json.loads(receipt.read_bytes()).get("linked_evidence_digest")
            if expected:
                records = json.loads(linked.read_bytes())
                if evidence.digest(records) != expected:
                    raise InspectionError("Linked evidence changed. Review it and supply an explicit --records path.")
                return records
    if path is None:
        return dict(schema_version=1, sources=[], assumptions=[], needs=[], requirements=[], decisions=[], links=[])
    return json.loads(inside(root, path).read_bytes())


def checked(records, context):
    result = evidence.validate_records(records, context)
    if not result["passed"]:
        raise InspectionError("; ".join(result["errors"]))
    return result


def capture(root, args):
    records = read_records(root, args.records, args.workcopy)
    context = evidence.model_context(root, args.workcopy)
    checked(records, context)
    if not re.fullmatch("[A-Za-z0-9_-]+", args.id) or not args.statement.strip() or not args.locator.strip():
        raise InspectionError("Use a simple ID, a verbatim stakeholder statement and a source locator")
    if bool(args.requirement) != bool(args.criterion) or any(
        not text.strip() for text in (args.criterion or []) + ([args.requirement] if args.requirement is not None else [])
    ):
        raise InspectionError("Provide a draft requirement together with one or more nonblank --criterion values")
    source, need = "SRC-" + args.id, "NEED-" + args.id
    records["sources"].append(dict(id=source, status="draft", kind=args.kind,
                                   locator=args.locator, excerpt=args.statement))
    records["needs"].append(dict(id=need, status="draft", statement=args.statement,
                                 source_ids=[source], assumption_ids=[]))
    if args.requirement:
        records["requirements"].append(dict(id="REQ-" + args.id, status="draft", statement=args.requirement,
            source_ids=[source], need_ids=[need], assumption_ids=[], acceptance_criteria=args.criterion))
    result = checked(records, context)
    target = inside(root, args.output)
    if target.parent != root / "needs" or target.suffix != ".json":
        raise InspectionError("Choose a new needs/<file>.json")
    target.parent.mkdir(exist_ok=True)
    workflow.store(target, records)
    return dict(result, output=target.relative_to(root).as_posix(), need_id=need)


def plan(root, args):
    context = evidence.model_context(root, args.workcopy)
    records = read_records(root, args.records, args.workcopy)
    proposal = draft_layer(context, records, args)
    run = workflow.run(root, args.run_id, args.request, records, proposal, workcopy=args.workcopy)
    return dict(passed=run["passed"], status=run["status"], workcopy=args.workcopy,
                inputs=f"runs/{args.run_id}/inputs", explanation=f"runs/{args.run_id}/explanation.md",
                proposal=proposal, human_review=run["human_review"])


def draft_layer(context, records, args):
    """Build a proposal, appending draft placements to the supplied evidence copy."""
    checked(records, context)
    req = next((r for r in records["requirements"] if r["id"] == args.requirement and r["status"] != "rejected"), None)
    if not req or not args.name.strip() or not args.description.strip() or not args.request.strip():
        raise InspectionError("Specify an active requirement, function name and description")
    elements, relations, issues = architecture.project(context)
    parent = elements.get(args.parent)
    if not parent or parent["category"] != "function" or parent["layer"] != args.layer:
        raise InspectionError("Select a parent activity/function in " + args.layer)
    if issues or context["unresolved_references"]:
        raise InspectionError("Resolve model reference or endpoint issues before planning. Run seh explore for details.")
    if any(r["type"] in {"ComponentFunctionalAllocation", "FunctionalExchange"} and
           args.parent in (r["source"], r["target"]) for r in relations):
        raise InspectionError("Parent has an allocation or exchange. Choose a grouping function or refactor in Capella.")
    if any(n["parent"] == args.parent and n["name"].strip().casefold() == args.name.strip().casefold()
           for n in elements.values()):
        raise InspectionError("Duplicate sibling name")
    op = "OP-" + args.layer
    operations = [dict(id=op, action="add_function", parent_id=args.parent,
                       name=args.name, description=args.description)]
    placements = [args.parent]
    if args.create_owner is not None:
        if args.owner or not args.create_owner.strip() or not args.owner_parent:
            raise InspectionError("Use --create-owner with --owner-parent and omit --owner")
        parents = {e["target"]: e["source"] for e in context["edges"] if e["relation"] == "contains"}
        def layer_root(uid):
            while uid in parents:
                if context["nodes"][uid]["type"].rsplit(":", 1)[-1] in architecture.ARCHITECTURES:
                    return uid
                uid = parents[uid]
        if layer_root(args.owner_parent) != layer_root(args.parent):
            raise InspectionError("Choose an owner parent in the same architecture")
        placements.append(args.owner_parent)
        operations.append(dict(id="OP-OWNER", action="add_component", parent_id=args.owner_parent,
            name=args.create_owner, description=args.description, is_actor=args.actor,
            **({"nature": "BEHAVIOR"} if args.layer == "PA" else {})))
        operations.append(dict(id="OP-ALLOCATE", action="allocate_function", function_id="@" + op, component_id="@OP-OWNER"))
    elif args.owner_parent or args.actor:
        raise InspectionError("--owner-parent and --actor require --create-owner")
    if args.owner:
        owner = elements.get(args.owner)
        if not owner or owner["category"] != "component" or owner["system"] != parent["system"] or owner["layer"] != args.layer:
            raise InspectionError("Choose an entity or component in the same architecture")
        placements.append(args.owner)
        operations.append(dict(id="OP-ALLOCATE", action="allocate_function", function_id="@" + op, component_id=args.owner))
    if args.layer == "OA":
        if args.realizes:
            raise InspectionError("OA is the first layer and cannot realize another function")
    else:
        previous = architecture.LAYERS[architecture.LAYERS.index(args.layer) - 1]
        upstream = elements.get(args.realizes)
        if (not upstream or upstream["category"] != "function" or upstream["system"] != parent["system"]
                or upstream["layer"] != previous or not any(
                    l["record_id"] == args.requirement and l["model_id"] == args.realizes
                    and l["status"] != "rejected" and l["relation"] in architecture.ANCHORS for l in records["links"])):
            raise InspectionError(f"--realizes must identify an explicit {previous} function anchor for {args.requirement}")
        operations.append(dict(id="OP-REALIZE", action="add_realization", realizing_id="@" + op, realized_id=args.realizes))
    propose_placements(records, args.requirement, placements, f"Proposed {args.layer} placement for {args.name}.")
    proposal = dict(schema_version=1, id="PROP-" + args.run_id, status="draft",
        base_digest=context["base_digest"], evidence_digest=evidence.digest(records),
        requirement_ids=[args.requirement], affected_ids=placements + ([args.realizes] if args.realizes else []),
        operations=operations, anchor_operations=[op], review_required=True,
        rationale=args.description, expected_checks=["Review scope, assumptions and alternatives with the engineer",
            "Check function ownership, interactions and realization direction", "Preserve existing UUIDs and saved edits",
            "Compare native Capella findings with the input and review diagrams"])
    validation = evidence.validate_proposal(proposal, records, context)
    if not validation["passed"]:
        raise InspectionError("; ".join(validation["errors"]))
    return proposal


def propose_placements(records, requirement, placements, rationale):
    for uid in placements:
        matches = [l for l in records["links"] if l["record_id"] == requirement and l["model_id"] == uid]
        if any(l["status"] == "rejected" for l in matches):
            raise InspectionError("Placement previously rejected. Resolve evidence before proceeding.")
        if not any(l["relation"] == "placement" for l in matches):
            records["links"].append(dict(id="LINK-" + evidence.digest([requirement, uid])[:24],
                status="draft", record_id=requirement, model_id=uid, relation="placement",
                rationale=rationale))
