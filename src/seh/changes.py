"""Bounded OA/SA/LA/PA architecture edits, committed only as a new workcopy."""
import copy
import json
from pathlib import Path
import shutil
import tempfile
import tomllib
from uuid import UUID, uuid5

import capellambse
from capellambse.metamodel import oa, sa, la, pa, fa, cs, information

from .evidence import digest, model_context, operation_requirements, validate_proposal, validate_records
from .inspection import InspectionError, element_xtype, hashes, verify_reference
from . import hardware, refactor
from .lifecycle import (compare, differences, directory, library_warnings, load_state,
                        publish, restore_eol_only_changes, snapshot, write_json)

NAMESPACE = UUID("a301fc89-5dfe-44aa-922c-0c21e22670ba")


def _resolve(model, created, ref):
    return model.by_uuid(created[ref[1:]]) if ref.startswith("@") else model.by_uuid(ref)


FUNCTIONS = (oa.OperationalActivity, sa.SystemFunction, la.LogicalFunction, pa.PhysicalFunction)
COMPONENTS = (oa.Entity, sa.SystemComponent, la.LogicalComponent, pa.PhysicalComponent)
PACKAGES = (oa.EntityPkg, sa.SystemComponentPkg, la.LogicalComponentPkg, pa.PhysicalComponentPkg)
ARCHITECTURES = (oa.OperationalAnalysis, sa.SystemAnalysis, la.LogicalArchitecture, pa.PhysicalArchitecture)


def layer_index(obj, classes):
    for i, cls in enumerate(classes):
        if isinstance(obj, cls):
            return i
    raise InspectionError(f"Unsupported model type: {type(obj).__name__}")


def architecture(obj):
    while obj is not None:
        if isinstance(obj, ARCHITECTURES):
            return obj.uuid
        obj = obj.parent
    raise InspectionError("Element is outside a supported architecture")


def child_functions(obj):
    # 0.8.1 PhysicalFunction.functions incorrectly declares physical components.
    # Use the library's base containment API, without changing library classes/XML.
    return fa.AbstractFunction.functions.__get__(obj, type(obj)) if isinstance(obj, pa.PhysicalFunction) else obj.functions


def allocations(obj):
    return obj.activities if isinstance(obj, oa.Entity) else obj.allocated_functions


def _unique(collection, name):
    if any(item.name.casefold().strip() == name.casefold().strip() for item in collection):
        raise InspectionError(f"Duplicate sibling name: {name}")


def exchange_pairs(model, exchange, upstream):
    """Capella TC_DF_14 requires the port owner's direct function realization."""
    pairs = [("exchange", exchange, upstream)]
    for side in ("source", "target"):
        port, previous = getattr(exchange, side), getattr(upstream, side)
        higher = previous if isinstance(previous, oa.OperationalActivity) else previous.parent
        leaf = port.parent
        if (layer_index(leaf, FUNCTIONS) != layer_index(higher, FUNCTIONS) + 1
                or model.by_uuid(architecture(leaf)).parent.uuid != model.by_uuid(architecture(higher)).parent.uuid):
            raise InspectionError("Exchange realization must stay within adjacent layers of one system")
        if higher.uuid not in {target.uuid for target in leaf.realized_functions}:
            raise InspectionError(f"Unaligned exchange {side} function realization")
        if previous is not higher:
            if type(previous) is not type(port):
                raise InspectionError("Incompatible port directions")
            pairs.append((side, port, previous))
    return pairs


def execute_operations(model, proposal):
    created, outcomes = {}, []
    for operation in proposal["operations"]:
        action, op_id = operation["action"], operation["id"]
        uid = str(uuid5(NAMESPACE, proposal["id"] + ":" + op_id + ":" + proposal["base_digest"]))
        if "name" in operation and not operation["name"].strip():
            raise InspectionError("Operation name must not be whitespace")
        if action in refactor.ACTIONS:
            outcomes.append(refactor.execute(model, operation, uid))
        elif action in ("add_function", "add_component"):
            parent = _resolve(model, created, operation["parent_id"])
            options = {}
            if action == "add_function":
                index = layer_index(parent, FUNCTIONS)
                children = child_functions(parent)
                typehint = FUNCTIONS[index].__name__
            else:
                index = layer_index(parent, tuple((c, p) for c, p in zip(COMPONENTS, PACKAGES)))
                children = parent.entities if index == 0 else parent.owned_components if isinstance(parent, pa.PhysicalComponent) else parent.components
                typehint = COMPONENTS[index].__name__
                if "is_actor" in operation:
                    options["is_actor"] = operation["is_actor"]
                if index == 3:
                    options["nature"] = operation["nature"]
            _unique(children, operation["name"])
            obj = children.create(typehint, name=operation["name"], description=operation["description"], uuid=uid, **options)
            created[op_id] = obj.uuid
            outcomes.append({"operation": op_id, "action": action, "id": obj.uuid,
                             "parent_id": parent.uuid, "name": obj.name, "description": operation["description"],
                             "type": element_xtype(obj), "attributes": options})
        elif action == "allocate_function":
            component = _resolve(model, created, operation["component_id"])
            function = _resolve(model, created, operation["function_id"])
            if layer_index(component, COMPONENTS) != layer_index(function, FUNCTIONS) or architecture(component) != architecture(function):
                raise InspectionError("Allocation must stay within one architecture")
            if isinstance(component, pa.PhysicalComponent) and component.nature != "BEHAVIOR":
                raise InspectionError("Only BEHAVIOR physical components may allocate functions")
            if child_functions(function):
                raise InspectionError("Only leaf functions can be allocated by M4")
            if function.owner is not None:
                raise InspectionError("Function already allocated; reassignment is unsupported")
            allocations(component).append(function)
            allocation, = (link for link in component.functional_allocations if link.target.uuid == function.uuid)
            outcomes.append({"operation": op_id, "action": action, "id": allocation.uuid,
                             "component_id": component.uuid, "function_id": function.uuid})
        elif action == "add_realization":
            realizing = _resolve(model, created, operation["realizing_id"])
            realized = _resolve(model, created, operation["realized_id"])
            if any(isinstance(realizing, source_cls) and isinstance(realized, target_cls) for source_cls, target_cls in ((sa.SystemFunction, oa.OperationalActivity), (la.LogicalFunction, sa.SystemFunction), (pa.PhysicalFunction, la.LogicalFunction))):
                links, targets = realizing.function_realizations, realizing.realized_functions
                kind = "function"
            elif isinstance(realizing, pa.PhysicalComponent) and isinstance(realized, la.LogicalComponent):
                links, targets = realizing.component_realizations, realizing.realized_components
                kind = "component"
                if realizing.is_actor != realized.is_actor:
                    raise InspectionError("Realization must preserve component actor role")
            else:
                raise InspectionError("add_realization requires adjacent function layers (SA realizing OA, LA realizing SA, PA realizing LA) or matching PA/LA component types")
            if model.by_uuid(architecture(realizing)).parent.uuid != model.by_uuid(architecture(realized)).parent.uuid:
                raise InspectionError("Realization endpoints must belong to the same SystemEngineering")
            if any(obj.uuid == realized.uuid for obj in targets):
                raise InspectionError("Duplicate native realization")
            relation = links.create(source=realizing, target=realized, uuid=uid)
            created[op_id] = relation.uuid
            outcomes.append({"operation": op_id, "action": action, "id": relation.uuid,
                             "realizing_id": realizing.uuid, "realized_id": realized.uuid, "kind": kind})
        elif action in hardware.ACTIONS:
            outcomes.append(hardware.execute(operation, lambda key: _resolve(model, created, operation[key]), uid))
        elif action == "deploy_component":
            host = model.by_uuid(operation["host_id"])
            component = model.by_uuid(operation["component_id"])
            if (not isinstance(host,pa.PhysicalComponent) or not isinstance(component,pa.PhysicalComponent)
                    or host.nature != "NODE" or component.nature != "BEHAVIOR"
                    or host.is_actor or component.is_actor or architecture(host) != architecture(component)
                    or len(host.representing_parts) != 1 or len(component.representing_parts) != 1):
                raise InspectionError("Deployment needs a unique behavior part and hardware part")
            location, = host.representing_parts
            part, = component.representing_parts
            if any(l.deployed_element == part for l in model.search("PartDeploymentLink")):
                raise InspectionError("Part already deployed")
            link = location.deployment_links.create("PartDeploymentLink", uuid=uid,
                                                   deployed_element=part, location=location)
            outcomes.append(dict(operation=op_id, action=action, id=link.uuid, name=component.name,
                                 component_id=component.uuid, host_id=host.uuid,
                                 deployed_part=part.uuid, host_part=location.uuid))
        elif action == "add_exchange":
            parent = _resolve(model, created, operation["parent_id"])
            source = _resolve(model, created, operation["source_function_id"])
            target = _resolve(model, created, operation["target_function_id"])
            if len({layer_index(obj, FUNCTIONS) for obj in (parent, source, target)}) != 1:
                raise InspectionError("Exchange must stay within one layer")
            if source.uuid == target.uuid:
                raise InspectionError("Self exchanges are unsupported")
            descendants = {obj.uuid for obj in model.search(below=parent)}
            if source.uuid not in descendants or target.uuid not in descendants:
                raise InspectionError("Exchange endpoints must be descendants of its owner function")
            if child_functions(source) or child_functions(target):
                raise InspectionError("Exchange endpoints must be leaf functions")
            _unique(parent.exchanges, operation["name"])
            direct = isinstance(source, oa.OperationalActivity)
            output = source if direct else source.outputs.create(name=operation["name"] + " output")
            input_port = target if direct else target.inputs.create(name=operation["name"] + " input")
            exchange = parent.exchanges.create(name=operation["name"], description=operation["description"],
                                               source=output, target=input_port, uuid=uid)
            created[op_id] = exchange.uuid
            outcomes.append({"operation": op_id, "action": action, "id": exchange.uuid,
                             "source_function_id": source.uuid, "target_function_id": target.uuid,
                             "source_port_id": output.uuid, "target_port_id": input_port.uuid, "direct_endpoints": direct})
            if "realizes_exchange_id" in operation:
                upstream = model.by_uuid(operation["realizes_exchange_id"])
                links = {}
                for role, lower, higher in exchange_pairs(model, exchange, upstream):
                    collection = lower.functional_exchange_realizations if role == "exchange" else lower.port_realizations
                    link = collection.create(source=lower, target=higher, uuid=str(uuid5(UUID(uid), role)))
                    links[role] = link.uuid
                outcomes[-1].update(realizes_exchange_id=upstream.uuid, realization_ids=links)
        elif action == "add_exchange_item":
            parent = _resolve(model, created, operation["parent_id"])
            if not isinstance(parent, (information.DataPkg, cs.InterfacePkg)):
                raise InspectionError("add_exchange_item requires a DataPkg or InterfacePkg parent")
            _unique(parent.exchange_items, operation["name"])
            mechanism = operation.get("mechanism", "FLOW")
            item = parent.exchange_items.create(
                name=operation["name"],
                description=operation["description"],
                exchange_mechanism=mechanism,
                uuid=uid,
            )
            parent_se = model.by_uuid(architecture(parent)).parent.uuid
            attached = []
            for ex_ref in operation.get("exchange_ids", []):
                ex = _resolve(model, created, ex_ref)
                if not isinstance(ex, fa.FunctionalExchange):
                    raise InspectionError("exchange_ids must reference FunctionalExchange elements")
                if model.by_uuid(architecture(ex)).parent.uuid != parent_se:
                    raise InspectionError("ExchangeItem attachment must stay within the same SystemEngineering")
                if item.uuid not in {existing.uuid for existing in ex.exchanged_items}:
                    ex.exchanged_items.append(item)
                attached.append(ex.uuid)
            created[op_id] = item.uuid
            outcomes.append({
                "operation": op_id,
                "action": action,
                "id": item.uuid,
                "parent_id": parent.uuid,
                "name": item.name,
                "description": operation["description"],
                "mechanism": mechanism,
                "type": element_xtype(item),
                "exchange_ids": attached,
            })
        else:
            raise InspectionError(f"Unsupported operation: {action}")
    return outcomes


def verify_outcomes(model, outcomes):
    for outcome in outcomes:
        action = outcome["action"]
        if action in refactor.ACTIONS:
            refactor.verify(model, outcome)
        elif action in ("add_function", "add_component"):
            obj = model.by_uuid(outcome["id"])
            if obj.name != outcome["name"] or obj.parent.uuid != outcome["parent_id"] or str(obj.description) != outcome["description"]:
                raise InspectionError("Created element failed reload checks")
            if element_xtype(obj) != outcome["type"] or any(getattr(obj, key) != value for key, value in outcome["attributes"].items()):
                raise InspectionError("Created element type/attributes failed reload checks")
            if action == "add_component" and not isinstance(obj, oa.Entity) and len(obj.representing_parts) != 1:
                raise InspectionError("Component must have one representing part")
        elif action in hardware.ACTIONS:
            hardware.verify(model, outcome)
        elif action == "deploy_component":
            host = model.by_uuid(outcome["host_id"])
            link = model.by_uuid(outcome["id"])
            if (not isinstance(link,pa.deployment.PartDeploymentLink)
                    or link.parent.uuid != outcome["host_part"] or link.location.uuid != outcome["host_part"]
                    or link.deployed_element.uuid != outcome["deployed_part"]
                    or link.deployed_element.type.uuid != outcome["component_id"]
                    or link.location.type.uuid != host.uuid
                    or outcome["component_id"] not in {c.uuid for c in host.deployed_components}):
                raise InspectionError("Native deployment failed reload checks")
        elif action == "allocate_function":
            component = model.by_uuid(outcome["component_id"])
            link = model.by_uuid(outcome["id"])
            if (link.source.uuid != component.uuid or link.target.uuid != outcome["function_id"]
                    or outcome["function_id"] not in {obj.uuid for obj in allocations(component)}):
                raise InspectionError("Allocation failed reload checks")
        elif action == "add_realization":
            relation = model.by_uuid(outcome["id"])
            realizing, realized = model.by_uuid(outcome["realizing_id"]), model.by_uuid(outcome["realized_id"])
            links = realizing.function_realizations if outcome["kind"] == "function" else realizing.component_realizations
            targets = realizing.realized_functions if outcome["kind"] == "function" else realizing.realized_components
            if (relation.parent.uuid != realizing.uuid or relation.source.uuid != realizing.uuid
                    or relation.target.uuid != realized.uuid or relation.uuid not in {obj.uuid for obj in links}
                    or realized.uuid not in {obj.uuid for obj in targets}):
                raise InspectionError("Native realization failed reload checks")
        elif action == "add_exchange_item":
            item = model.by_uuid(outcome["id"])
            mech = item.exchange_mechanism.name if hasattr(item.exchange_mechanism, "name") else str(item.exchange_mechanism)
            if (item.name != outcome["name"] or item.parent.uuid != outcome["parent_id"]
                    or str(item.description) != outcome["description"] or mech != outcome["mechanism"]):
                raise InspectionError("ExchangeItem failed reload checks")
            for ex_id in outcome.get("exchange_ids", []):
                ex = model.by_uuid(ex_id)
                if item.uuid not in {ei.uuid for ei in ex.exchanged_items}:
                    raise InspectionError("ExchangeItem attachment failed reload checks")
        else:
            obj = model.by_uuid(outcome["id"])
            if obj.source.uuid != outcome["source_port_id"] or obj.target.uuid != outcome["target_port_id"]:
                raise InspectionError("Exchange failed reload checks")
            source_owner = obj.source if outcome.get("direct_endpoints") else obj.source.parent
            target_owner = obj.target if outcome.get("direct_endpoints") else obj.target.parent
            if source_owner.uuid != outcome["source_function_id"] or target_owner.uuid != outcome["target_function_id"]:
                raise InspectionError("Exchange endpoint ownership failed reload checks")
            if "realizes_exchange_id" in outcome:
                upstream = model.by_uuid(outcome["realizes_exchange_id"])
                for role, lower, higher in exchange_pairs(model, obj, upstream):
                    link = model.by_uuid(outcome["realization_ids"][role])
                    if (link.parent.uuid, link.source.uuid, link.target.uuid) != (lower.uuid, lower.uuid, higher.uuid):
                        raise InspectionError("Exchange or port realization failed reload checks")


def apply_change(root, records, proposal, destination, workcopy=None, allow_draft=False, *, standalone=False):
    if not allow_draft:
        raise InspectionError("M4 creates experimental workcopies only; use --allow-draft after reviewing the proposal")
    from .backends import backend_for_project, load_federated_bundle, verify_frozen_bundle, verify_proposal_federation

    cfg, backend = backend_for_project(root, require_reference=workcopy is None)
    frozen_bundle = load_federated_bundle(root, workcopy=workcopy, records=records)
    fed_check = verify_proposal_federation(root, proposal, workcopy=workcopy, records=records, bundle=frozen_bundle)
    if not fed_check["passed"]:
        raise InspectionError("; ".join(fed_check["errors"]))
    if cfg.backend != "capella":
        if cfg.backend == "sysmlv2":
            from .backends.sysmlv2.writer import apply_sysmlv2_proposal

            return apply_sysmlv2_proposal(
                root,
                records,
                proposal,
                destination,
                workcopy,
                allow_draft=allow_draft,
                standalone=standalone,
            )
        return backend.apply_proposal(
            root,
            records,
            proposal,
            destination,
            workcopy,
            allow_draft=allow_draft,
        )
    target = directory(root, destination)
    if "deployment" in proposal:
        from .deployment import frozen
        frozen(root,proposal,records,workcopy)
    if "decision" in proposal:
        from .decisions import check_frozen
        check_frozen(root,proposal,records,workcopy)
    fingerprint = digest(proposal)
    # Exact retries are no-ops only while the published result is unchanged.
    if target.exists():
        receipt_file = target / "application.json"
        if receipt_file.is_file():
            receipt = json.loads(receipt_file.read_text())
            if receipt["proposal_digest"] == fingerprint and receipt["evidence_digest"] == digest(records):
                load_state(root, destination)
                if "linked_evidence_digest" in receipt and digest(json.loads(
                        (target / "linked-evidence.json").read_bytes())) != receipt["linked_evidence_digest"]:
                    raise InspectionError("Linked evidence changed since application")
                return {**receipt, "status": "already_applied", "destination": destination}
        raise InspectionError("Destination exists or retry content differs; nothing overwritten")
    if workcopy:
        folder, state, before_hashes = load_state(root, workcopy, strict=False)
        source, entry = folder / "project", state["entrypoint"]
        history_file = folder / "application-history.json"
        history = json.loads(history_file.read_text()) if history_file.exists() else {}
    else:
        config = tomllib.loads((root / "config/model.toml").read_text())["reference_model"]
        path, before_hashes = verify_reference(root, config)
        source, entry, history = path.parent, path.name, {}
    if proposal["id"] in history:
        raise InspectionError("Proposal ID already applied in source lineage; use original destination for an exact retry")
    context = model_context(root, workcopy)
    result = validate_proposal(proposal, records, context)
    if not result["passed"]:
        raise InspectionError("; ".join(result["errors"]))
    if digest(before_hashes) != proposal["base_digest"]:
        raise InspectionError("Stale source before application")
    with tempfile.TemporaryDirectory(prefix=".seh-apply-", dir=target.parent) as temporary, library_warnings() as warnings:
        stage = Path(temporary) / "bundle"
        stage.mkdir()
        shutil.copytree(source, stage / "project")
        shutil.copytree(source, stage / "checkpoint")
        if hashes(stage / "project") != before_hashes or hashes(stage / "checkpoint") != before_hashes:
            raise InspectionError("Source changed during staging")
        before = snapshot(stage / "project")
        model = capellambse.MelodyModel(stage / "project" / entry)
        outcomes = execute_operations(model, proposal)
        model.save()
        reloaded = capellambse.MelodyModel(stage / "project" / entry)
        verify_outcomes(reloaded, outcomes)
        after = snapshot(stage / "project")
        delta = compare(before, after)
        # Refactorings allow only the declared field and ownership changes.
        preserved = True
        expected = refactor.expected_snapshot(before, outcomes)
        if any(o["action"] == "move_deployment" for o in outcomes):
            expected = hardware.expected_relocations(copy.deepcopy(expected), outcomes)
        if any(o["action"] == "add_exchange_item" and o.get("exchange_ids") for o in outcomes):
            expected = copy.deepcopy(expected)
            added_by_ex = {}
            for o in outcomes:
                if o["action"] == "add_exchange_item":
                    for ex_id in o.get("exchange_ids", []):
                        added_by_ex.setdefault(ex_id, []).append(o["id"])
            for key, entry_item in expected["semantic"].items():
                ex_uid = entry_item["attributes"].get("id")
                if ex_uid in added_by_ex and key in after["semantic"]:
                    old_tokens = entry_item["attributes"].get("exchangedItems", "").split()
                    new_tokens = after["semantic"][key]["attributes"].get("exchangedItems", "").split()
                    if len(new_tokens) == len(old_tokens) + len(added_by_ex[ex_uid]) and new_tokens[:len(old_tokens)] == old_tokens:
                        added_tokens = new_tokens[len(old_tokens):]
                        if all(tok.endswith("#" + uid) for tok, uid in zip(added_tokens, added_by_ex[ex_uid])):
                            entry_item["attributes"]["exchangedItems"] = after["semantic"][key]["attributes"]["exchangedItems"]
        moved = {o["id"] for o in outcomes if o["action"] == "move_deployment"}
        for group, previous in expected.items():
            current = after[group]
            if not previous.keys() <= current.keys():
                preserved = False
                break
            for key, value in previous.items():
                if {k: v for k, v in value.items() if k != "position"} != {k: v for k, v in current[key].items() if k != "position"}:
                    preserved = False
            from collections import defaultdict
            siblings = defaultdict(list)
            for key, value in previous.items():
                if value["attributes"].get("id") not in moved:
                    siblings[value["parent"]].append((value["position"], key))
            for members in siblings.values():
                old_order = sorted(members)
                new_order = sorted((current[key]["position"], key) for _, key in old_order)
                if [key for _, key in old_order] != [key for _, key in new_order]:
                    preserved = False
        if not preserved:
            raise InspectionError("Unexpected modification/removal of existing model content")
        if outcomes[0]["action"] in refactor.ACTIONS:
            item = outcomes[0]
            allowed = set()
            if item["action"] == "split_leaf":
                allowed = {item["first_id"], item["second_id"], item["second_allocation_id"]}
            created = [key.split("#",1)[-1] for group in delta.values() for key in group["added"]]
            if set(created) != allowed or len(created) != len(allowed):
                raise InspectionError("Unexpected refactoring additions")
        after_hashes = restore_eol_only_changes(
            stage / "checkpoint", stage / "project", before_hashes, only_non_semantic=True
        )
        file_delta = differences(before_hashes, after_hashes)
        if file_delta["removed"] or file_delta["added"] or any(not key.endswith((".capella", ".capellafragment")) for key in file_delta["changed"]):
            raise InspectionError("Unexpected non-semantic resource change")
        bindings = operation_requirements(proposal)
        receipt = {"status": "applied_experimental", "proposal_id": proposal["id"],
                   "proposal_digest": fingerprint, "evidence_digest": digest(records),
                   "base_digest": proposal["base_digest"], "destination": destination,
                   "outcomes": outcomes, "checks": {"reload": "passed", "existing_elements_preserved": True,
                   "native_capella_validation": "not_run", "engineering_approval": "pending"},
                   "warnings": sorted(warnings), "files": file_delta, "model": delta,
                   "checkpoint_hashes": before_hashes,
                   "traceability": [{"requirement_id": req, "operation_id": outcome["operation"],
                                      "model_id": outcome["id"], "status": "proposed"}
                                     for outcome in outcomes for req in bindings[outcome["operation"]]]}
        if outcomes[0]["action"] in refactor.ACTIONS:
            receipt["checks"]["change_scope"] = "declared_refactoring_only"
        if "deployment" in proposal:
            receipt["deployment"] = proposal["deployment"]
            write_json(stage/"linked-evidence.json", records)
            receipt["linked_evidence_digest"] = digest(records)
        if (proposal.get("decision") or proposal.get("anchor_operations") or outcomes[0]["action"] in refactor.ACTIONS
                or all(item["action"] == "add_realization" for item in outcomes)):
            linked = copy.deepcopy(records)
            if "decision" in proposal:
                ref = proposal["decision"]
                receipt["decision"] = ref
                for item in outcomes:
                    linked["links"].append(dict(id="LINK-"+digest([ref,item["id"]])[:24], status="draft",
                        record_id=ref["id"],model_id=item["id"],relation="candidate_target",
                        rationale="Experimental host for "+ref["id"]))
            for trace in receipt["traceability"]:
                op = trace["operation_id"]
                if op in proposal.get("anchor_operations", []):
                    linked["links"].append(dict(
                        id="LINK-" + digest(trace)[:24], status="draft",
                        record_id=trace["requirement_id"], model_id=trace["model_id"],
                        relation="candidate_target",
                        rationale=f"Candidate function from {proposal['id']} / {op}. Review before refinement."))
            # Every new anchor has passed verify_outcomes on the reloaded project.
            result = validate_records(linked, dict(context, nodes={
                **context["nodes"], **{row["id"]: row for row in outcomes if row["action"] in ("add_function","add_component")}}))
            if not result["passed"]:
                raise InspectionError("; ".join(result["errors"]))
            write_json(stage / "linked-evidence.json", linked)
            receipt["linked_evidence_digest"] = digest(linked)
        if any(o["action"] in hardware.ACTIONS for o in outcomes):
            linked_path = stage / "linked-evidence.json"
            linked = json.loads(linked_path.read_bytes()) if linked_path.exists() else copy.deepcopy(records)
            for item in outcomes:
                if item["action"] not in hardware.ACTIONS | {"add_component"}:
                    continue
                model_id = item["host_id"] if item["action"] == "move_deployment" else item["id"]
                for rid in bindings[item["operation"]]:
                    linked["links"].append(dict(id="LINK-" + digest([item["id"], rid])[:24],
                        status="draft", record_id=rid, model_id=model_id, relation="placement",
                        rationale="Candidate physical allocation or interface from " + proposal["id"]))
            result = validate_records(linked, {"nodes": {**context["nodes"],
                **{o["id"]: o for o in outcomes}}, "base_digest": digest(after_hashes)})
            if not result["passed"]:
                raise InspectionError("; ".join(result["errors"]))
            write_json(stage / "linked-evidence.json", linked)
            receipt["linked_evidence_digest"] = digest(linked)
        history[proposal["id"]] = fingerprint
        write_json(stage / "state.json", {"schema_version": 1, "entrypoint": entry, "hashes": after_hashes, "origin": "proposal:" + proposal["id"]})
        write_json(stage / "snapshot.json", after)
        write_json(stage / "application.json", receipt)
        write_json(stage / "application-history.json", history)
        write_json(stage / "proposal.json", proposal)
        write_json(stage / "evidence.json", records)
        if hashes(source) != before_hashes:
            raise InspectionError("Source changed during application; result not published")
        if frozen_bundle.config.subsystems and not proposal.get("root_only_scope"):
            post_fed = verify_frozen_bundle(root, frozen_bundle, workcopy=workcopy, records=records)
            if not post_fed["passed"]:
                raise InspectionError(
                    "Federated inputs changed during staging (" + ", ".join(post_fed["changed_inputs"]) + "); result not published"
                )
        stage.rename(target)
    return receipt


def restore_change(root, name, destination):
    folder, state, _ = load_state(root, name, strict=False)
    receipt = json.loads((folder / "application.json").read_text())
    checkpoint = folder / "checkpoint"
    if hashes(checkpoint) != receipt["checkpoint_hashes"]:
        raise InspectionError("Change checkpoint is damaged")
    return publish(root, destination, checkpoint, state["entrypoint"], receipt["checkpoint_hashes"], "before-change:" + name)
