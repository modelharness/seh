"""Bounded PA links and relocation of existing behavior deployments."""
from uuid import UUID, uuid5

from capellambse.metamodel import cs, pa

from .inspection import InspectionError

ACTIONS = {"add_physical_link", "move_deployment"}


def validate(operation, resolved):
    def is_type(field, kind, nature=None):
        node = resolved.get(field, {})
        return node.get("type", "").rsplit(":", 1)[-1] == kind and (
            nature is None or node.get("nature") == nature)

    if operation["action"] == "move_deployment":
        if not (is_type("deployment_id", "PartDeploymentLink")
                and is_type("old_host_id", "PhysicalComponent", "NODE")
                and is_type("host_id", "PhysicalComponent", "NODE")):
            return "Deployment relocation requires an existing deployment and two hardware nodes"
    elif not (is_type("parent_id", "PhysicalComponent")
              and is_type("first_id", "PhysicalComponent", "NODE")
              and is_type("second_id", "PhysicalComponent", "NODE")):
        return "Physical links require a PA owner and two hardware nodes"
    return None


def execute(operation, resolve, uid):
    action = operation["action"]
    common = dict(operation=operation["id"], action=action)
    if action == "move_deployment":
        link, old, host = (resolve(key) for key in ("deployment_id", "old_host_id", "host_id"))
        if (not isinstance(link, pa.deployment.PartDeploymentLink)
                or old == host or old.parent != host.parent and old != host.parent
                or any(not isinstance(node, pa.PhysicalComponent) or node.nature != "NODE"
                       or node.is_actor or len(node.representing_parts) != 1 for node in (old, host))):
            raise InspectionError("Deployment relocation requires distinct closely related NODE parts")
        previous, = old.representing_parts
        location, = host.representing_parts
        if (link.location != previous or link.parent != previous
                or link.deployed_element.type.nature != "BEHAVIOR" or link.deployed_element.type.is_actor):
            raise InspectionError("Unexpected existing behavior deployment")
        location.deployment_links.append(link)
        link.location = location
        return dict(common, id=link.uuid, old_part=previous.uuid, host_part=location.uuid,
                    deployed_part=link.deployed_element.uuid, component_id=link.deployed_element.type.uuid,
                    host_id=host.uuid)

    parent, first, second = (resolve(k) for k in ("parent_id", "first_id", "second_id"))
    if (first == second or not isinstance(parent, pa.PhysicalComponent)
            or any(not isinstance(node, pa.PhysicalComponent) or node.nature != "NODE"
                   or node.is_actor or node.parent != parent for node in (first, second))):
        raise InspectionError("Physical links require distinct node children of their owner")
    name = operation["name"]
    if any(item.name.casefold() == name.casefold() for item in parent.physical_links):
        raise InspectionError("Duplicate physical link name")
    ports = []
    for index, node in enumerate((first, second)):
        port = node.physical_ports.create("PhysicalPort", name=name,
                                         uuid=str(uuid5(UUID(uid), str(index))))
        ports.append(port)
    link = parent.physical_links.create("PhysicalLink", uuid=uid, name=name,
                                       description=operation["description"], ends=ports)
    return dict(common, id=link.uuid, name=name, parent_id=parent.uuid,
                endpoint_ids=[p.uuid for p in ports], node_ids=[first.uuid, second.uuid])


def verify(model, outcome):
    obj = model.by_uuid(outcome["id"])
    if outcome["action"] == "move_deployment":
        valid = (isinstance(obj, pa.deployment.PartDeploymentLink)
                 and obj.parent.uuid == obj.location.uuid == outcome["host_part"]
                 and obj.location.type.uuid == outcome["host_id"]
                 and obj.deployed_element.uuid == outcome["deployed_part"])
    else:
        valid = (isinstance(obj, cs.PhysicalLink) and obj.parent.uuid == outcome["parent_id"]
                 and [p.uuid for p in obj.ends] == outcome["endpoint_ids"]
                 and [p.parent.uuid for p in obj.ends] == outcome["node_ids"])
    if not valid:
        raise InspectionError("Hardware operation failed reload checks")


def expected_relocations(snapshot, outcomes):
    moves = {o["id"]: o for o in outcomes if o["action"] == "move_deployment"}
    for key, value in snapshot["semantic"].items():
        move = moves.get(value["attributes"].get("id"))
        if move:
            resource = key.rsplit("#", 1)[0]
            value["parent"] = resource + "#" + move["host_part"]
            value["attributes"]["location"] = "#" + move["host_part"]
    return snapshot
