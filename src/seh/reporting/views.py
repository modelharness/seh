"""Capella-style report views with explicit native versus projected semantics.

Allocation arrows are intentionally absent. Ownership is reported in tables.
These artifacts never write editable Capella diagrams or FunctionalChains.
"""
from collections import defaultdict, deque
from html import escape
import json
import textwrap


def build_views(data, directory, tools, enabled, command):
    folder = directory / "figures"
    folder.mkdir()
    nodes = data["nodes"]
    visible = set(data["visible_ids"])
    figures = {}
    allocations = {r["target_id"]: r["source_id"] for r in data["relations"] if r["type"] == "ComponentFunctionalAllocation"}

    def q(value):
        return json.dumps(value, ensure_ascii=False)

    def label(uid):
        return nodes[uid]["label"] + " " + (nodes[uid]["name"] or nodes[uid]["type"])

    def wrapped(text, width=23):
        return "\n".join(textwrap.wrap(text, width, break_long_words=False, break_on_hyphens=False))

    def component_parent(uid, scope):
        cursor = nodes[uid]["parent_id"]
        seen = set()
        while cursor and cursor not in seen:
            if cursor in scope:
                return cursor
            seen.add(cursor)
            cursor = nodes[cursor]["parent_id"] if cursor in nodes else None
        return None

    def publish(identifier, lines, metadata, part=1):
        name = identifier if part == 1 else identifier + f"-{part:02}"
        lines.append("}")
        dot = folder / (name + ".dot")
        dot.write_text("\n".join(lines) + "\n", encoding="utf-8")
        if enabled:
            for extension in ("svg", "png"):
                command([tools["dot"], "-T" + extension, "-Gdpi=160", str(dot), "-o", str(folder / (name + "." + extension))])
        item = dict(
            png="figures/" + name + ".png",
            svg="figures/" + name + ".svg",
            dot="figures/" + name + ".dot",
            status="generated" if enabled else "disabled_by_profile",
            **metadata,
        )
        figures[name] = item
        if part > 1:
            figures[identifier].setdefault("continuations", []).append(name)

    def start(title):
        return [
            "digraph report {",
            'graph [rankdir=LR, compound=true, newrank=true, bgcolor="white", pad="0.15", nodesep="0.35", ranksep="0.5", fontname="Liberation Sans", fontsize=11, labelloc=b, label='
            + q(title + "\nGenerated report view")
            + "];",
            'node [fontname="Liberation Sans", fontsize=12];',
            'edge [fontname="Liberation Sans", fontsize=10, arrowsize=0.75];',
        ]

    def architecture(identifier, layer, title):
        components = {uid for uid in visible if nodes[uid]["layer"] == layer and nodes[uid]["category"] == "component"}
        parents = {uid: component_parent(uid, components) for uid in components}
        children = defaultdict(list)
        for uid, parent in parents.items():
            children[parent].append(uid)
        lines = start(title)

        def cluster(uid):
            node = nodes[uid]
            kind = (
                "Actor"
                if node.get("is_actor")
                else "Operational Entity"
                if layer == "OA"
                else "Physical " + str(node.get("nature"))
                if layer == "PA"
                else layer + " Component"
            )
            color = "#dce9f8" if not node.get("is_actor") else "#edf4fc"
            if not children[uid]:
                lines.append(
                    q(uid)
                    + " [shape=box, label="
                    + q(kind + "\n" + wrapped(label(uid)))
                    + ', color="#35649b", penwidth=1.5, style=filled, fillcolor='
                    + q(color)
                    + ', margin="0.15,0.12"];'
                )
                return
            lines.extend([
                "subgraph " + q("cluster_" + uid) + " {",
                "graph [label="
                + q(kind + "\n" + wrapped(label(uid)))
                + ', color="#35649b", penwidth=1.5, style="filled", fillcolor='
                + q(color)
                + ", labelloc=t, margin=16];",
                q(uid) + ' [label="", shape=point, width=0.01, style=invis];',
            ])
            for child in sorted(children[uid], key=label):
                cluster(child)
            lines.append("}")

        for uid in sorted(children[None], key=label):
            cluster(uid)
        grid_root = next((uid for uid in components if len(children[uid]) >= 4 and len(children[uid]) == len(components) - 1), None)
        if grid_root:
            lines.append("graph [rankdir=TB, ranksep=0.8, nodesep=1.6];")

        def boundaries(a, b):
            return (", ltail=" + q("cluster_" + a) if children[a] else "") + (", lhead=" + q("cluster_" + b) if children[b] else "")

        projected = []
        internal = []
        native = []
        hidden = []
        groups = defaultdict(list)
        for relation in data["relations"]:
            if relation["layer"] != layer:
                continue
            if relation["type"] == "ComponentExchange":
                a, b = relation["source_owner_id"], relation["target_owner_id"]
                if a not in components or b not in components:
                    continue
                native.append(relation["id"])
                lines.append(
                    q(a)
                    + " -> "
                    + q(b)
                    + " [constraint="
                    + ("false" if grid_root else "true")
                    + boundaries(a, b)
                    + ', color="#35649b", penwidth=1.5, label='
                    + q(wrapped(relation["name"] or "Component exchange") + "\n" + relation["id"][:8])
                    + "];"
                )
            elif relation["type"] == "FunctionalExchange":
                source, target = relation["source_owner_id"], relation["target_owner_id"]
                a, b = allocations.get(source), allocations.get(target)
                if a not in components or b not in components:
                    hidden.append(relation["id"])
                    continue
                if a == b:
                    internal.append(relation["id"])
                    continue
                projected.append(
                    dict(
                        exchange_id=relation["id"],
                        source_component_id=a,
                        target_component_id=b,
                        source_function_id=source,
                        target_function_id=target,
                    )
                )
                groups[a, b].append(relation)
        # Group parallel projected flows so their labels cannot overlap.
        for (a, b), relations in sorted(groups.items()):
            text = "\n\n".join(wrapped(r["name"] or "Functional exchange", 20) + "\nFE " + r["id"][:8] for r in relations)
            lines.append(
                q(a)
                + " -> "
                + q(b)
                + " [constraint="
                + ("false" if grid_root else "true")
                + boundaries(a, b)
                + ', color="#258046", fontcolor="#246b3c", style=dashed, label='
                + q(text)
                + "];"
            )
        if grid_root:
            pending = set(children[grid_root])
            ordered = []
            while pending:
                candidates = sorted((uid for uid in pending if not any(b == uid and a in pending for a, b in groups)), key=label)
                uid = (candidates or sorted(pending, key=label))[0]
                ordered.append(uid)
                pending.remove(uid)
            rows = [ordered[i : i + 3] for i in range(0, len(ordered), 3)]
            for i, row in enumerate(rows):
                if i % 2:
                    row.reverse()
                lines.append("{rank=same; " + ";".join(q(uid) for uid in row) + ";}")
                for a, b in zip(row, row[1:]):
                    lines.append(q(a) + " -> " + q(b) + " [style=invis, weight=100];")
            for top, bottom in zip(rows, rows[1:]):
                lines.append(q(top[-1]) + " -> " + q(bottom[-1]) + " [style=invis, weight=100, minlen=2];")
        if not components:
            lines.append('empty [shape=note, label="No components in reporting scope"];')
        publish(
            identifier,
            lines,
            dict(
                kind="architecture_blank",
                layer=layer,
                component_ids=sorted(components),
                containment_pairs=sorted([[parent, uid] for uid, parent in parents.items() if parent]),
                native_component_exchange_ids=native,
                projected_functional_exchanges=projected,
                internal_functional_exchange_ids=internal,
                unprojected_functional_exchange_ids=hidden,
                legend="Blue boxes: native components/entities; nesting: native containment. Solid blue arrows: native component exchanges. Dashed green arrows: native functional exchanges projected through recorded ownership; no component ports or physical links are invented. Allocation records are in tables.",
            ),
        )

    def function_flows(layer):
        functions = {uid for uid in visible if nodes[uid]["layer"] == layer and nodes[uid]["category"] == "function"}
        # Abstract decomposition roots are not extra processing stages.
        parents = {nodes[uid]["parent_id"] for uid in functions}
        leaf = functions - parents
        exchanges = [
            r
            for r in data["relations"]
            if r["type"] == "FunctionalExchange" and r["layer"] == layer and r["source_owner_id"] in functions and r["target_owner_id"] in functions
        ]
        outgoing = defaultdict(list)
        indegree = {uid: 0 for uid in functions}
        for relation in exchanges:
            outgoing[relation["source_owner_id"]].append(relation)
            indegree[relation["target_owner_id"]] += 1
        pending = deque(sorted((uid for uid in functions if indegree[uid] == 0), key=label))
        order = []
        while pending:
            uid = pending.popleft()
            order.append(uid)
            for relation in sorted(outgoing[uid], key=lambda r: r["id"]):
                target = relation["target_owner_id"]
                indegree[target] -= 1
                if indegree[target] == 0:
                    pending.append(target)
        order += sorted(functions - set(order), key=label)  # Cycles retain native edges without invented ordering.
        position = {uid: i for i, uid in enumerate(order)}

        def depth(uid, trail=frozenset()):
            if uid in trail:
                return 0
            return max((1 + depth(r["target_owner_id"], trail | {uid}) for r in outgoing[uid]), default=0)

        # Follow native exchange connectivity for layout; do not add sequence/control links.
        ordered = []
        seen_edges = set()

        def walk(uid):
            for relation in sorted(outgoing[uid], key=lambda r: (-depth(r["target_owner_id"]), r["id"])):
                if relation["id"] in seen_edges:
                    continue
                seen_edges.add(relation["id"])
                ordered.append(relation)
                walk(relation["target_owner_id"])

        for uid in sorted(functions, key=lambda uid: (-depth(uid), label(uid))):
            walk(uid)
        exchanges = ordered
        groups = [exchanges[i : i + 3] for i in range(0, len(exchanges), 3)] or [[]]
        isolated = leaf - {uid for r in exchanges for uid in (r["source_owner_id"], r["target_owner_id"])}
        for part, group in enumerate(groups, 1):
            selected = {uid for r in group for uid in (r["source_owner_id"], r["target_owner_id"])}
            if part == 1:
                selected |= isolated
            lines = start(layer + " functional exchange flow" + (f" {part} of {len(groups)}" if len(groups) > 1 else ""))
            ports = defaultdict(lambda: dict(inputs=set(), outputs=set()))
            for relation in group:
                for endpoint, owner, direction in (("source_id", "source_owner_id", "outputs"), ("target_id", "target_owner_id", "inputs")):
                    if relation[endpoint] != relation[owner]:
                        ports[relation[owner]][direction].add(relation[endpoint])
            for uid in sorted(selected, key=lambda u: position[u]):
                color = "#f5dcb5" if layer == "OA" else "#d9edc4"
                if nodes.get(allocations.get(uid), {}).get("is_actor"):
                    color = "#dce9f8"
                ins = sorted(ports[uid]["inputs"])
                outs = sorted(ports[uid]["outputs"])
                rows = max(1, len(ins), len(outs))
                html = ['<TABLE BORDER="1" CELLBORDER="0" CELLSPACING="0" CELLPADDING="5" COLOR="#38733c" BGCOLOR="' + color + '">']
                for i in range(rows):
                    html.append("<TR>")

                    def port(ids):
                        if i >= len(ids):
                            return '<TD WIDTH="9"></TD>'
                        return (
                            '<TD PORT="p'
                            + ids[i].replace("-", "")
                            + '" CELLPADDING="0"><TABLE BORDER="0" CELLBORDER="1" CELLSPACING="0" CELLPADDING="0"><TR><TD BGCOLOR="#4d9d4d" WIDTH="8" HEIGHT="8" FIXEDSIZE="TRUE"></TD></TR></TABLE></TD>'
                        )

                    html.append(port(ins))
                    if i == 0:
                        html.append('<TD PORT="body" ROWSPAN="' + str(rows) + '">' + escape(wrapped(label(uid), 18)).replace("\n", "<BR/>") + "</TD>")
                    html.append(port(outs) + "</TR>")
                html.append("</TABLE>")
                lines.append(q(uid) + " [shape=plain, label=<" + "".join(html) + ">];")
            for relation in group:
                a, b = relation["source_owner_id"], relation["target_owner_id"]
                source = "body" if relation["source_id"] == a else "p" + relation["source_id"].replace("-", "")
                target = "body" if relation["target_id"] == b else "p" + relation["target_id"].replace("-", "")
                lines.append(
                    q(a)
                    + ":"
                    + source
                    + ":e -> "
                    + q(b)
                    + ":"
                    + target
                    + ':w [color="#27823c", fontcolor="#246b3c", penwidth=1.5, label='
                    + q(wrapped(relation["name"] or "Functional exchange", 18) + "\n" + relation["id"][:8])
                    + "];"
                )
            if not selected:
                lines.append('empty [shape=note, label="No leaf functions or exchanges in reporting scope"];')
            publish(
                "flow-" + layer,
                lines,
                dict(
                    kind="functional_exchange_flow",
                    layer=layer,
                    function_ids=sorted(selected),
                    exchange_ids=[r["id"] for r in group],
                    port_ids=sorted({p for uid in selected for side in ports[uid].values() for p in side}),
                    native_functional_chain_ids=sorted(uid for uid, n in nodes.items() if n["type"] == "FunctionalChain" and n["layer"] == layer),
                    legend="Functions/activities and directed exchanges are native model elements. Small squares represent actual functional ports; OA activity interactions have direct endpoints. Green: functions; blue: actor functions; orange: OA activities. Repeated function IDs join continuation views. Branches and missing inputs are not filled in. This view does not create a native FunctionalChain.",
                ),
                part,
            )

    architecture("context", "SA", "System Architecture Blank style context")
    for layer in ("OA", "SA", "LA", "PA"):
        architecture("layer-" + layer, layer, layer + " Architecture Blank style component view")
        function_flows(layer)
    return figures
