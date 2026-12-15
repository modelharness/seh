"""Read-only projections of explicit Capella interaction, state and capability links."""
from collections import defaultdict

from .architecture import ARCHITECTURES

CAPABILITIES = {"OperationalCapability", "Capability", "CapabilityRealization"}


def extract(context):
    nodes = context["nodes"]
    types = {uid:n["type"].split(":")[-1] for uid,n in nodes.items()}
    parents, children = {}, defaultdict(list)
    refs = defaultdict(lambda: defaultdict(list))
    for e in context["edges"]:
        if e["relation"] == "contains":
            parents[e["target"]] = e["source"]
        else:
            refs[e["source"]][e["relation"]].append(e["target"])
    # model_context retains native containment order in nodes. Edge lists are sorted by UUID.
    for uid in nodes:
        children[parents.get(uid)].append(uid)

    def ancestor(uid, kinds):
        while uid is not None and types.get(uid) not in kinds:
            uid = parents.get(uid)
        return uid

    def one(uid, role):
        values = refs[uid][role]
        return values[0] if len(values) == 1 else None

    def info(uid):
        layer = ARCHITECTURES.get(types.get(ancestor(uid, ARCHITECTURES)))
        return dict(id=uid, type=types[uid], name=nodes[uid]["name"], layer=layer)

    def label(uid):
        return (nodes[uid]["name"] or types[uid]) if uid else "Unresolved"

    scenarios, machines, capabilities, issues = {}, {}, {}, []
    for uid, kind in types.items():
        if kind == "Scenario":
            scenarios[uid] = dict(**info(uid), capability=ancestor(uid,CAPABILITIES), roles={}, messages=[],
                                  fragments=[], realizes=[])
        elif kind == "StateMachine":
            machines[uid] = dict(**info(uid), owner=parents.get(uid), states={}, transitions=[])
        elif kind in CAPABILITIES:
            capabilities[uid] = dict(**info(uid), involved=[], realizes=[], includes=[], scenarios=[])
    for uid, scenario in scenarios.items():
        if scenario["capability"]:
            capabilities[scenario["capability"]]["scenarios"].append(uid)
        order = {i:j for j,i in enumerate(children[uid])}
        for i in children[uid]:
            if types[i] == "InstanceRole":
                instance = one(i,"representedInstance")
                element = one(instance,"abstractType") if types.get(instance) == "Part" else instance
                scenario["roles"][i] = dict(name=label(i), instance=instance, element=element)
            elif types[i] in ("CombinedFragment", "InteractionOperand"):
                scenario["fragments"].append(info(i))
            elif types[i] == "ScenarioRealization":
                scenario["realizes"].append(dict(id=i, target=one(i,"targetElement")))
        for i in children[uid]:
            if types[i] != "SequenceMessage":
                continue
            send, receive = one(i,"sendingEnd"), one(i,"receivingEnd")
            actor, recipient = one(send,"coveredInstanceRoles"), one(receive,"coveredInstanceRoles")
            sent = one(one(send,"event"),"operation")
            received = one(one(receive,"event"),"operation")
            if (actor not in scenario["roles"] or recipient not in scenario["roles"]
                    or send not in order or receive not in order or sent != received):
                issues.append("Check scenario message endpoints or operation " + i)
            scenario["messages"].append(dict(id=i, name=nodes[i]["name"] or label(sent),
                sender=actor, receiver=recipient, send=send, receive=receive,
                operation=sent, received_operation=received))
        scenario["messages"].sort(key=lambda m:order.get(m["send"],len(order)))

    for uid,kind in types.items():
        if kind in ("State","Mode","FinalState","StateTransition") or kind.endswith("PseudoState"):
            machine = machines.get(ancestor(uid, {"StateMachine"}))
            if machine is None:
                continue
            if kind == "StateTransition":
                source, target = one(uid,"source"), one(uid,"target")
                guard = one(uid,"guard")
                machine["transitions"].append(dict(id=uid, name=nodes[uid]["name"], source=source, target=target,
                    triggers=[info(i) for i in refs[uid]["triggers"]], guard=info(guard) if guard else None))
            else:
                machine["states"][uid] = dict(**info(uid), region=parents.get(uid),
                    parent=ancestor(parents.get(uid),{"State","Mode"}), referenced_states=refs[uid]["referencedStates"])
    for machine in machines.values():
        for t in machine["transitions"]:
            if t["source"] not in machine["states"] or t["target"] not in machine["states"]:
                issues.append("Check state transition endpoints " + t["id"])
    for uid, capability in capabilities.items():
        for i in children[uid]:
            if types[i].endswith("Involvement"):
                target = one(i,"involved")
                if target:
                    capability["involved"].append(dict(link_id=i, **info(target)))
                else:
                    issues.append("Check capability involvement " + i)
            elif types[i] in ("AbstractCapabilityRealization","AbstractCapabilityInclude"):
                realizes = types[i] == "AbstractCapabilityRealization"
                target = one(i,"targetElement" if realizes else "included")
                if target not in capabilities or (realizes and one(i,"sourceElement") != uid):
                    issues.append("Check capability relationship " + i)
                    continue
                capability["realizes" if realizes else "includes"].append(dict(id=i, target=target))
    return dict(scenarios=scenarios, machines=machines, capabilities=capabilities), issues
