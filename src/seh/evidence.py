"""M3 evidence and draft proposals. No model mutation or proposal application."""
from collections import deque
import hashlib
from importlib.resources import files
import json
import posixpath
import re
import tomllib
from urllib.parse import unquote

from jsonschema import Draft202012Validator, FormatChecker

from .inspection import InspectionError, hashes, verify_reference
from .lifecycle import load_state, snapshot


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def schema_errors(data, name):
    schema = json.loads(files("seh").joinpath("schemas", name + ".schema.json").read_text())
    validator = Draft202012Validator(schema, format_checker=FormatChecker())
    return [f"{'.'.join(map(str, error.absolute_path)) or '$'}: {error.message}"
            for error in sorted(validator.iter_errors(data), key=lambda error: str(error.absolute_path))]


def capella_model_context(root, workcopy=None):
    if workcopy:
        folder, state, before = load_state(root, workcopy, strict=False)
        project = folder / "project"
    else:
        config = tomllib.loads((root / "config/model.toml").read_text(encoding="utf-8"))["reference_model"]
        entry, before = verify_reference(root, config)
        project = entry.parent
    structure = snapshot(project)["semantic"]
    if hashes(project) != before:
        raise InspectionError("Model changed while building evidence context")
    nodes, keys = {}, {}
    for key, item in structure.items():
        attrs = item["attributes"]
        identity = attrs.get("id") or attrs.get("uid") or attrs.get("{http://www.omg.org/XMI}id")
        if identity:
            if identity in nodes:
                raise InspectionError(f"Ambiguous semantic model UUID: {identity}")
            nodes[identity] = {"id": identity, "name": attrs.get("name", ""),
                               "type": attrs.get("{http://www.w3.org/2001/XMLSchema-instance}type", item["tag"]),
                               "resource": key.split("#", 1)[0], "nature": attrs.get("nature", "UNSET")}
            if attrs.get("actor") in ("true", "1"):
                nodes[identity]["is_actor"] = True
            keys[key] = identity
    edges, unresolved = [], []
    for key, item in structure.items():
        owner = key
        while owner not in keys and owner in structure:
            owner = structure[owner]["parent"]
        if owner not in keys:
            continue
        source = keys[owner]
        parent = item["parent"]
        while parent not in keys and parent in structure:
            parent = structure[parent]["parent"]
        if key in keys and parent in keys:
            edges.append({"source": keys[parent], "target": source, "relation": "contains"})
        resource = nodes[source]["resource"]
        for attribute, value in item["attributes"].items():
            if attribute in ("name", "description", "summary", "documentation"):
                continue
            # Only explicit serialized fragment references count as graph edges.
            for token in value.split():
                if not re.fullmatch(r"(?:[^#\s]+\.(?:capella|capellafragment))?#[A-Za-z0-9_-]+", token):
                    continue
                location, target = token.rsplit("#", 1)
                resolved = posixpath.normpath(posixpath.join(posixpath.dirname(resource), unquote(location))) if location else resource
                if target in nodes and nodes[target]["resource"] == resolved:
                    edges.append({"source": source, "target": target, "relation": attribute})
                else:
                    unresolved.append({"source": source, "attribute": attribute, "reference": token})
    unique = {json.dumps(edge, sort_keys=True): edge for edge in edges}
    return {"base_digest": digest(before), "nodes": nodes,
            "edges": [unique[key] for key in sorted(unique)],
            "unresolved_references": sorted(unresolved, key=lambda x: (x["source"], x["attribute"], x["reference"]))}


def model_context(root, workcopy=None):
    from .backends import backend_for_project

    cfg, backend = backend_for_project(root, require_reference=workcopy is None)
    if cfg.backend == "capella":
        return capella_model_context(root, workcopy=workcopy)
    return backend.model_context(root, workcopy=workcopy)


def validate_records(records, context):
    errors = schema_errors(records, "records")
    if errors:
        return {"passed": False, "errors": errors}
    index = {}
    kinds = {}
    for kind, rows in records.items():
        if kind == "schema_version":
            continue
        for row in rows:
            if row["id"] in index:
                errors.append(f"Duplicate evidence ID: {row['id']}")
            index[row["id"]] = row
            kinds[row["id"]] = kind
    ref_fields = {"source_ids": "sources", "assumption_ids": "assumptions", "need_ids": "needs"}
    for identity, row in index.items():
        for field, kind in ref_fields.items():
            for target in row.get(field, []):
                if kinds.get(target) != kind:
                    errors.append(f"{identity}: dangling or wrong-kind {field}: {target}")
                elif row["status"] == "accepted" and index[target]["status"] != "accepted":
                    errors.append(f"{identity}: accepted record depends on unaccepted evidence {target}")
        if kinds[identity] == "decisions":
            selected = row["selected_alternative"]
            if selected is not None and selected not in row["alternatives"]:
                errors.append(f"{identity}: selected alternative is not listed")
            if row["status"] == "accepted" and selected is None:
                errors.append(f"{identity}: accepted decision requires a selected alternative")
        if kinds[identity] == "links":
            if kinds.get(row["record_id"]) not in ("needs", "requirements", "decisions"):
                errors.append(f"{identity}: dangling or wrong-kind record_id")
            elif row["status"] == "accepted" and index[row["record_id"]]["status"] != "accepted":
                errors.append(f"{identity}: accepted link references an unaccepted record")
            if row["model_id"] not in context["nodes"]:
                errors.append(f"{identity}: dangling model UUID {row['model_id']}")
    return {"passed": not errors, "errors": sorted(errors), "records": len(index),
            "base_digest": context["base_digest"], "evidence_digest": digest(records),
            "review_pending": sorted(key for key, value in index.items() if value["status"] == "draft"),
            "meaning": "Schema/reference consistency only; not stakeholder approval or engineering validation"}


def impact(context, identity, depth=1):
    if identity not in context["nodes"]:
        raise InspectionError(f"Unknown semantic UUID: {identity}")
    if not 1 <= depth <= 3:
        raise InspectionError("Impact depth must be between 1 and 3")
    distances = {identity: 0}
    queue = deque([identity])
    while queue:
        current = queue.popleft()
        if distances[current] >= depth:
            continue
        for edge in context["edges"]:
            neighbor = edge["target"] if edge["source"] == current else edge["source"] if edge["target"] == current else None
            if neighbor is not None and neighbor not in distances:
                distances[neighbor] = distances[current] + 1
                queue.append(neighbor)
    return {"target": context["nodes"][identity], "base_digest": context["base_digest"],
            "depth": depth, "candidates": [{**context["nodes"][key], "distance": distances[key]} for key in sorted(distances)],
            "edges": [edge for edge in context["edges"] if edge["source"] in distances and edge["target"] in distances],
            "unresolved_references": context["unresolved_references"],
            "scope": "Undirected traversal of explicit semantic references and containment; candidates for review, not proven change impacts. Diagram references excluded."}


def operation_requirements(proposal):
    """Only a single-requirement proposal has an unambiguous default scope."""
    if "operation_requirements" in proposal:
        return proposal["operation_requirements"]
    if len(proposal["requirement_ids"]) == 1:
        return {op["id"]: proposal["requirement_ids"] for op in proposal["operations"]}
    return {}


def validate_proposal(proposal, records, context):
    if context.get("backend") == "sysmlv2":
        from .backends.sysmlv2.writer import validate_sysmlv2_proposal

        return validate_sysmlv2_proposal(proposal, records, context, standalone=False)
    result = validate_records(records, context)
    errors = result["errors"] + schema_errors(proposal, "proposal")
    if errors:
        return {"passed": False, "errors": errors}
    if proposal["base_digest"] != context["base_digest"]:
        errors.append("Stale proposal: model base digest differs")
    if proposal["evidence_digest"] != digest(records):
        errors.append("Stale proposal: evidence digest differs")
    requirements = {row["id"]: row for row in records["requirements"]}
    for identity in proposal["requirement_ids"]:
        if identity not in requirements or requirements[identity]["status"] == "rejected":
            errors.append(f"Unknown or rejected requirement: {identity}")
    for identity in proposal["affected_ids"]:
        if identity not in context["nodes"]:
            errors.append(f"Dangling affected UUID: {identity}")
    bindings = operation_requirements(proposal)
    if set(bindings) != {op["id"] for op in proposal["operations"]} or (
        {rid for ids in bindings.values() for rid in ids} != set(proposal["requirement_ids"])
    ):
        errors.append("operation_requirements must map every operation and cover exactly the proposal requirements")
    functions = {op["id"] for op in proposal["operations"] if op["action"] == "add_function"}
    if set(proposal.get("anchor_operations", [])) - functions:
        errors.append("anchor_operations must refer to add_function operations")
    deployment_ops = [o for o in proposal["operations"] if o["action"] == "deploy_component"]
    if deployment_ops or "deployment" in proposal:
        from .deployment import validate_scope
        errors.extend(validate_scope(context, proposal, deployment_ops))
    operation_ids = set()
    virtual = {}
    for operation in proposal["operations"]:
        op_id = operation["id"]
        if op_id in operation_ids:
            errors.append("Duplicate operation ID")
        operation_ids.add(op_id)
        refs = {key: value for key, value in operation.items() if key.endswith("_id")}
        resolved = {}
        for field, identity in refs.items():
            node = virtual.get(identity) if identity.startswith("@") else context["nodes"].get(identity)
            if node is None:
                errors.append(f"{op_id}: unknown or forward reference {identity}")
                continue
            resolved[field] = node
            if not identity.startswith("@"):
                if identity not in proposal["affected_ids"]:
                    errors.append(f"{op_id}: target missing from affected_ids: {identity}")
                for requirement in bindings.get(op_id, []):
                    if not any(link["record_id"] == requirement and link["model_id"] == identity and link["status"] != "rejected" for link in records["links"]):
                        errors.append(f"{op_id}: target lacks explicit requirement-to-model link: {identity} for {requirement}")
        action = operation["action"]
        function_types = ["OperationalActivity", "SystemFunction", "LogicalFunction", "PhysicalFunction"]
        component_types = ["Entity", "SystemComponent", "LogicalComponent", "PhysicalComponent"]
        def typename(node):
            return node.get("type", "").rsplit(":", 1)[-1]
        def layer(node, types):
            name = typename(node)
            return types.index(name) if name in types else None
        if action in ("rename_function", "split_leaf"):
            from .refactor import inspect_operation
            if len(proposal["operations"]) != 1:
                errors.append("Refactoring must be the only operation in a proposal")
            try:
                if set(inspect_operation(context, operation)) != set(proposal["affected_ids"]):
                    errors.append("Refactoring affected_ids must match the complete impact scope")
            except InspectionError as error:
                errors.append(str(error))
        elif action in ("add_physical_link", "move_deployment"):
            from .hardware import validate
            hw_error = validate(operation, resolved)
            if hw_error:
                errors.append(f"{op_id}: {hw_error}")
        elif action == "add_function":
            parent = resolved.get("parent_id", {})
            if layer(parent, function_types) is None:
                errors.append("add_function requires a supported existing function/activity parent")
            virtual["@" + op_id] = {"type": parent.get("type", "")}
        elif action == "add_component":
            name = typename(resolved.get("parent_id", {}))
            name = name.removesuffix("Pkg")
            if name not in component_types:
                errors.append("add_component requires an OA/SA/LA/PA component or component package parent")
            if name == "PhysicalComponent" and "nature" not in operation:
                errors.append("Physical components require explicit nature (BEHAVIOR or NODE)")
            if name != "PhysicalComponent" and "nature" in operation:
                errors.append("nature is only supported for physical components")
            virtual["@" + op_id] = {"type": "virtual:" + name, "nature": operation.get("nature", "UNSET")}
        elif action == "allocate_function":
            component = resolved.get("component_id", {})
            component_layer = layer(component, component_types)
            function_layer = layer(resolved.get("function_id", {}), function_types)
            if component_layer is None or component_layer != function_layer:
                errors.append("allocate_function requires component and function in the same OA/SA/LA/PA layer")
            if component_layer == 3 and component.get("nature") != "BEHAVIOR":
                errors.append("Only BEHAVIOR physical components may allocate functions")
        elif action == "add_realization":
            pair = (typename(resolved.get("realizing_id", {})), typename(resolved.get("realized_id", {})))
            if pair not in (("SystemFunction", "OperationalActivity"), ("LogicalFunction", "SystemFunction"), ("PhysicalFunction", "LogicalFunction"), ("PhysicalComponent", "LogicalComponent")):
                errors.append("add_realization requires adjacent function layers (SA realizing OA, LA realizing SA, PA realizing LA) or matching PA/LA component types")
            virtual["@" + op_id] = {"type": "fa:FunctionRealization" if pair[0] in function_types else "cs:ComponentRealization"}
        elif action == "add_exchange":
            layers = [layer(resolved.get(field, {}), function_types) for field in ("parent_id", "source_function_id", "target_function_id")]
            if None in layers or len(set(layers)) != 1:
                errors.append("add_exchange requires function/activity parent and endpoints in the same layer")
            if operation["source_function_id"] == operation["target_function_id"]:
                errors.append("Self exchanges are unsupported")
            if "realizes_exchange_id" in operation:
                from .architecture import LAYERS, project
                _, relations, _ = project(context)
                prior = next((r for r in relations if r["type"] == "FunctionalExchange"
                              and r["id"] == operation["realizes_exchange_id"]), None)
                if not prior or LAYERS.index(prior["layer"]) + 1 != layers[0]:
                    errors.append(f"{op_id}: exchange realization needs an existing exchange from the preceding layer")
            virtual["@" + op_id] = {"type": "fa:FunctionalExchange"}
        elif action == "add_exchange_item":
            parent_type = typename(resolved.get("parent_id", {}))
            if parent_type not in ("DataPkg", "InterfacePkg"):
                errors.append("add_exchange_item requires a DataPkg or InterfacePkg parent")
            for ex_ref in operation.get("exchange_ids", []):
                node = virtual.get(ex_ref) if ex_ref.startswith("@") else context["nodes"].get(ex_ref)
                if node is None:
                    errors.append(f"{op_id}: unknown or forward reference {ex_ref}")
                    continue
                if not ex_ref.startswith("@"):
                    if ex_ref not in proposal["affected_ids"]:
                        errors.append(f"{op_id}: target missing from affected_ids: {ex_ref}")
                    for requirement in bindings.get(op_id, []):
                        if not any(link["record_id"] == requirement and link["model_id"] == ex_ref and link["status"] != "rejected" for link in records["links"]):
                            errors.append(f"{op_id}: target lacks explicit requirement-to-model link: {ex_ref} for {requirement}")
                if typename(node) != "FunctionalExchange":
                    errors.append(f"{op_id}: exchange_ids must reference FunctionalExchange elements")
            virtual["@" + op_id] = {"type": "information:ExchangeItem"}
    return {"passed": not errors, "errors": sorted(errors), "review_required": True,
            "executable": False, "meaning": "Draft consistency only; explicit apply-change is separate"}


def propose(records, context, requirement_id, target, name, description, proposal_id):
    result = validate_records(records, context)
    if not result["passed"]:
        raise InspectionError("; ".join(result["errors"]))
    proposal = {"schema_version": 1, "id": proposal_id, "status": "draft",
                "base_digest": context["base_digest"], "evidence_digest": digest(records),
                "requirement_ids": [requirement_id], "affected_ids": [target],
                "operations": [{"id": "OP-001", "action": "add_function", "parent_id": target,
                                "name": name, "description": description}],
                "rationale": "Candidate decomposition for " + requirement_id + "; review placement, allocation, exchanges, and existing behavior before implementation.",
                "expected_checks": ["Engineer reviews requirement and assumptions", "No duplicate capability", "Allocation and exchanges reviewed", "Unrelated UUIDs and manual edits preserved", "Native Capella validation compared with baseline"],
                "review_required": True}
    result = validate_proposal(proposal, records, context)
    if not result["passed"]:
        raise InspectionError("; ".join(result["errors"]))
    return proposal
