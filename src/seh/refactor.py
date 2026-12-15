"""One explicitly scoped, reversible function refactoring per proposal."""
import copy
from uuid import UUID, uuid5

from . import architecture, evidence, guided, workflow
from .inspection import InspectionError

ACTIONS = ("rename_function", "split_leaf")


def inspect_operation(context, op):
    nodes = context["nodes"]
    target = op["function_id"]
    def kind(uid):
        return nodes.get(uid, {}).get("type", "").split(":")[-1]
    if kind(target) not in architecture.FUNCTIONS or context["unresolved_references"]:
        raise InspectionError("Refactoring needs a known function and resolved model references")
    if nodes[target]["name"] != op["expected_name"]:
        raise InspectionError("Refactoring name precondition failed")
    edges = context["edges"]
    parents = {e["target"]: e["source"] for e in edges if e["relation"] == "contains"}
    if target not in parents or not op["name"].strip():
        raise InspectionError("Refactoring needs a named function with a known parent")
    if op["action"] == "rename_function":
        if any(kind(i) == kind(target) and parents.get(i) == parents[target] and
               n["name"].strip().casefold() == op["name"].strip().casefold() for i,n in nodes.items()):
            raise InspectionError("Unchanged or duplicate sibling name")
        return [target]
    if kind(target) == "OperationalActivity" or any(kind(i) == kind(target) for i,p in parents.items() if p == target):
        raise InspectionError("Only SA, LA or PA leaf functions with explicit ports can be split")
    if not op["second_name"].strip() or op["name"].strip().casefold() == op["second_name"].strip().casefold():
        raise InspectionError("Supply two distinct child names")
    ports = {i for i,p in parents.items() if p == target and kind(i) in ("FunctionInputPort", "FunctionOutputPort")}
    specified = op["first_ports"] + op["second_ports"]
    if ports != set(specified) or len(specified) != len(ports):
        raise InspectionError("Assign every existing port UUID to exactly one child")
    for e in edges:
        if e["target"] == target and e["relation"] != "contains" and kind(e["source"]) not in (
                "ComponentFunctionalAllocation", "FunctionRealization"):
            raise InspectionError("Manual review required for function dependency " + e["source"] + " (" + kind(e["source"]) + ")")
    elements, relations, issues = architecture.project(context)
    allocations = [r for r in relations if r["type"] == "ComponentFunctionalAllocation" and r["target"] == target]
    if issues or len(allocations) != 1:
        raise InspectionError("Split requires one existing allocation and valid native endpoints")
    allocation = allocations[0]
    if kind(target) == "PhysicalFunction" and elements[allocation["source"]]["nature"] != "BEHAVIOR":
        raise InspectionError("Split requires a physical BEHAVIOR owner")
    exchanges = [r for r in relations if r["type"] == "FunctionalExchange" and target in (r["source"],r["target"])]
    for r in exchanges:
        if any(r[side] == target and r[side + "_endpoint"] not in ports for side in ("source","target")):
            raise InspectionError("Unsupported direct exchange endpoint")
    return [target, allocation["id"], allocation["source"], *sorted(ports), *[r["id"] for r in exchanges]]


def plan(root, args):
    context = evidence.model_context(root, args.workcopy)
    records = guided.read_records(root, args.records, args.workcopy)
    guided.checked(records, context)
    target = args.target
    if not args.rationale.strip() or not args.request.strip():
        raise InspectionError("A request and rationale are required")
    op = dict(id="OP-REFACTOR", action=args.action, function_id=target,
              expected_name=context["nodes"].get(target, {}).get("name",""), name=args.name)
    if args.action == "split_leaf":
        op.update(second_name=args.second_name or "", first_ports=args.first_port, second_ports=args.second_port)
    elif args.second_name or args.first_port or args.second_port:
        raise InspectionError("Port assignments and a second child apply only to a split")
    affected = inspect_operation(context, op)
    matches = [l for l in records["links"] if l["record_id"] == args.requirement and l["model_id"] == target]
    if any(l["status"] == "rejected" for l in matches):
        raise InspectionError("Resolve rejected placement before refactoring")
    if not matches:
        records["links"].append(dict(id="LINK-" + evidence.digest([args.requirement,target])[:24],
            status="draft", record_id=args.requirement, model_id=target, relation="placement", rationale=args.rationale))
    proposal = dict(schema_version=1, id="PROP-" + args.run_id, status="draft",
        base_digest=context["base_digest"], evidence_digest=evidence.digest(records),
        requirement_ids=[args.requirement], affected_ids=affected, operations=[op], review_required=True,
        rationale=args.rationale, expected_checks=["Review affected UUIDs and ownership",
        "Preserve exchange IDs, existing links and manual changes", "Compare native findings and inspect diagrams"])
    result = workflow.run(root, args.run_id, args.request, records, proposal, workcopy=args.workcopy)
    return dict(passed=result["passed"], status=result["status"], inputs=f"runs/{args.run_id}/inputs",
                proposal=proposal, workcopy=args.workcopy, human_review=result["human_review"])


def execute(model, op, uid):
    from .changes import child_functions
    parent = model.by_uuid(op["function_id"])
    outcome = dict(operation=op["id"], action=op["action"], id=parent.uuid, old_name=parent.name, name=op["name"])
    if parent.name != op["expected_name"]:
        raise InspectionError("Unexpected function name")
    if op["action"] == "rename_function":
        parent.name = op["name"]
        return outcome
    owner = parent.owner
    if owner is None or child_functions(parent):
        raise InspectionError("Expected an allocated leaf")
    allocation, = [a for a in owner.functional_allocations if a.target.uuid == parent.uuid]
    first = child_functions(parent).create(type(parent).__name__, name=op["name"], uuid=uid)
    second = child_functions(parent).create(type(parent).__name__, name=op["second_name"],
                                            uuid=str(uuid5(UUID(uid), "second")))
    allocation.target = first
    other = owner.functional_allocations.create(source=owner, target=second, uuid=str(uuid5(UUID(uid), "allocation")))
    for group in ("inputs", "outputs"):
        for port in list(getattr(parent, group)):
            child = first if port.uuid in op["first_ports"] else second
            getattr(child, group).append(port)
    outcome.update(owner_id=owner.uuid, allocation_id=allocation.uuid, second_allocation_id=other.uuid,
                   first_id=first.uuid, second_id=second.uuid, second_name=second.name,
                   first_ports=op["first_ports"], second_ports=op["second_ports"])
    return outcome


def verify(model, item):
    from .changes import child_functions
    parent = model.by_uuid(item["id"])
    if item["action"] == "rename_function":
        if parent.name != item["name"]:
            raise InspectionError("Rename failed reload check")
        return
    if parent.owner or parent.inputs or parent.outputs or len(child_functions(parent)) != 2:
        raise InspectionError("Split left parent responsibilities or unexpected children")
    for key, name, allocation in (("first","name","allocation_id"), ("second","second_name","second_allocation_id")):
        child = model.by_uuid(item[key+"_id"])
        link = model.by_uuid(item[allocation])
        if (child.parent.uuid != parent.uuid or child.name != item[name] or type(child) is not type(parent)
            or child.owner.uuid != item["owner_id"] or link.target.uuid != child.uuid
            or link.source.uuid != item["owner_id"]
            or {p.uuid for p in [*child.inputs,*child.outputs]} != set(item[key+"_ports"])):
            raise InspectionError("Split ownership or port routing failed reload check")


def expected_snapshot(before, outcomes):
    """Only the named field, allocation endpoint and specified port parents may differ."""
    if not outcomes or outcomes[0]["action"] not in ACTIONS:
        return before
    expected = copy.deepcopy(before)
    records = expected["semantic"]
    by_id = {r["attributes"].get("id"):k for k,r in records.items()}
    item = outcomes[0]
    parent = by_id[item["id"]]
    if item["action"] == "rename_function":
        records[parent]["attributes"]["name"] = item["name"]
    else:
        prefix = parent.rsplit("#",1)[0] + "#"
        records[by_id[item["allocation_id"]]]["attributes"]["targetElement"] = "#" + item["first_id"]
        for key in ("first","second"):
            for port in item[key+"_ports"]:
                records[by_id[port]]["parent"] = prefix + item[key+"_id"]
    return expected
