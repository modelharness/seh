"""Create or extend native Capella diagrams via the installed Sirius command."""
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import xml.etree.ElementTree as ET

from . import architecture, diagram_gallery, evidence, layout, lifecycle, native
from .inspection import InspectionError, hashes

TYPES = {
    "OA": ("OAIB", "Operational Activity Interaction Blank"),
    "SA": ("SDFB", "System Data Flow Blank"),
    "LA": ("LDFB", "Logical Data Flow Blank"),
    "PA": ("PDFB", "Physical Data Flow Blank"),
}

ARCH_TYPES = {
    "OA": ("OAB", "Operational Entity Blank"),
    "SA": ("SAB", "System Architecture Blank"),
    "LA": ("LAB", "Logical Architecture Blank"),
    "PA": ("PAB", "Physical Architecture Blank"),
}


def source_state(root, workcopy):
    """A fresh plan can incorporate a saved layout. Never absorb untracked semantic edits."""
    folder, state, actual = lifecycle.load_state(root, workcopy, strict=False)
    expected = state["hashes"]
    if set(expected) != set(actual) or any(
            actual[k] != v for k,v in expected.items() if k != state["entrypoint"]):
        raise InspectionError("Audit and reconcile non-AIRD workcopy changes before diagram planning")
    return folder, state, actual


def plan(root, args):
    """Resolve an explicit list of exchange UUIDs and freeze a revision-bound diagram proposal."""
    from . import guided, workflow
    from .inspection import inside
    if not args.workcopy or not args.request.strip():
        raise InspectionError("Specify a saved source workcopy and request")
    folder, state, current = source_state(root,args.workcopy)
    context = evidence.model_context(root,args.workcopy)
    if context["base_digest"] != evidence.digest(current):
        raise InspectionError("Source changed during diagram planning")
    records = guided.read_records(root,args.records,args.workcopy)
    guided.checked(records, context)
    spec = json.loads(inside(root,args.spec).read_bytes())
    inventory = representation_inventory(folder / "project" / state["entrypoint"])
    existing = {}
    if args.extend:
        if not state.get("origin","").startswith("diagram:"):
            raise InspectionError("Extend requires a previous diagram workcopy")
        _, prior_run = workflow.read_run(root,state["origin"].split(":",1)[1])
        receipt = json.loads((folder/"application.json").read_bytes())
        previous = json.loads((folder/"proposal.json").read_bytes())
        if (previous.get("kind") != "diagram_set" or receipt["proposal_digest"] != evidence.digest(previous)
                or not prior_run["passed"] or prior_run["destination"] != args.workcopy
                or prior_run["application_digest"] != evidence.digest(receipt)):
            raise InspectionError("Extend requires the matching diagram application receipt")
        existing = {item["operation"]:item["id"] for item in receipt["outcomes"]}
    elements, relations, _ = architecture.project(context)
    flows = {r["id"]: r for r in relations if r["type"] == "FunctionalExchange"}
    comp_flows = {r["id"]: r for r in relations if r["type"] == "ComponentExchange"}
    phys_links = {r["id"]: r for r in relations if r["type"] == "PhysicalLink"}
    allocs = {r["target"]: r["source"] for r in relations if r["type"] == "ComponentFunctionalAllocation"}
    deployments = {r["source"]: r["target"] for r in relations if r["type"] == "PartDeploymentLink"}
    affected = set()
    for view in spec["views"]:
        kind = view.get("kind", "dataflow")
        if kind not in ("dataflow", "architecture"):
            raise InspectionError("Unsupported diagram kind: " + str(kind))
        allowed_fields = (
            {"key", "kind", "layer", "title", "root", "nodes", "exchanges", "descriptor_id"}
            if kind == "dataflow"
            else {"key", "kind", "layer", "title", "root", "components", "functions", "exchanges", "physical_links", "boxes", "descriptor_id"}
        )
        if set(view) - allowed_fields:
            raise InspectionError("Unrecognized diagram field")
        if args.extend:
            key = view["key"]
            if key not in existing or view.get("descriptor_id", existing[key]) != existing[key]:
                raise InspectionError("Missing or conflicting descriptor for " + key)
            view["descriptor_id"] = existing[key]
        if view["layer"] not in TYPES:
            raise InspectionError("Unsupported diagram layer")
        mapping_table = ARCH_TYPES if kind == "architecture" else TYPES
        title = "[" + mapping_table[view["layer"]][0] + "] " + view["title"]
        matches = [k for k, v in inventory.items() if v[0] == title]
        if matches != ([view["descriptor_id"]] if "descriptor_id" in view else []):
            raise InspectionError("Missing or conflicting diagram identity for " + title)
        if kind == "dataflow":
            nodes = view.setdefault("nodes", {})
            ordered_nodes = list(nodes)
            flow_edges = []
            for eid in view["exchanges"]:
                if eid not in flows:
                    raise InspectionError("Unknown functional exchange " + eid)
                flow_edges.append((flows[eid]["source"], flows[eid]["target"]))
                for role in ("source", "target"):
                    uid = flows[eid][role]
                    if uid not in ordered_nodes:
                        ordered_nodes.append(uid)
            view["nodes"] = layout.compute_layered_layout(ordered_nodes, flow_edges, existing_nodes=nodes)
            affected.update([view["root"], *view["nodes"], *view["exchanges"]])
        else:
            comps = list(dict.fromkeys(view.get("components", [])))
            funcs = list(dict.fromkeys(view.get("functions", [])))
            exchanges = list(dict.fromkeys(view.get("exchanges", [])))
            plinks = list(dict.fromkeys(view.get("physical_links", [])))
            for eid in exchanges:
                if eid in flows:
                    for role in ("source", "target"):
                        fid = flows[eid][role]
                        if fid not in funcs:
                            funcs.append(fid)
                        owner = allocs.get(fid)
                        if owner and owner not in comps:
                            comps.append(owner)
                elif eid in comp_flows:
                    for role in ("source", "target"):
                        cid = comp_flows[eid][role]
                        if cid not in comps:
                            comps.append(cid)
                else:
                    raise InspectionError("Unknown exchange " + eid)
            for pid in plinks:
                if pid not in phys_links:
                    raise InspectionError("Unknown physical link " + pid)
                for role in ("source", "target"):
                    cid = phys_links[pid][role]
                    if cid not in comps:
                        comps.append(cid)
            for fid in funcs:
                owner = allocs.get(fid)
                if owner and owner not in comps:
                    comps.append(owner)
            parent_map = {cid: elements[cid]["parent"] for cid in comps if cid in elements}
            deployed_map = {cid: deployments[cid] for cid in comps if cid in deployments}
            alloc_map = {}
            for fid in funcs:
                owner = allocs.get(fid)
                if owner in comps:
                    alloc_map.setdefault(owner, []).append(fid)
            comp_edges = []
            for eid in exchanges:
                if eid in flows:
                    a, b = allocs.get(flows[eid]["source"]), allocs.get(flows[eid]["target"])
                    if a and b:
                        comp_edges.append((a, b))
                elif eid in comp_flows:
                    comp_edges.append((comp_flows[eid]["source"], comp_flows[eid]["target"]))
            for pid in plinks:
                comp_edges.append((phys_links[pid]["source"], phys_links[pid]["target"]))
            view["components"] = comps
            view["functions"] = funcs
            view["exchanges"] = exchanges
            if plinks or "physical_links" in view:
                view["physical_links"] = plinks
            view["boxes"] = layout.compute_architecture_layout(
                comps, parent_map, deployed_map, alloc_map, comp_edges, existing_boxes=view.get("boxes")
            )
            affected.update([view["root"], *comps, *funcs, *exchanges, *plinks])
    proposal = dict(id="VIEWS-"+args.run_id,schema_version=1,kind="diagram_set",status="draft",
                    review_required=True,base_digest=context["base_digest"],evidence_digest=evidence.digest(records),
                    requirement_ids=spec["requirement_ids"],views=spec["views"],affected_ids=sorted(affected))
    validate(proposal,records,context)
    result = workflow.run(root,args.run_id,args.request,records,proposal,workcopy=args.workcopy)
    return dict(passed=result["passed"],status=result["status"],inputs=f"runs/{args.run_id}/inputs",
                views=len(spec["views"]),human_review=result["human_review"])


def design(plan, records, context):
    if (plan.get("schema_version") != 1 or plan.get("kind") != "diagram_set"
            or plan.get("status") != "draft" or plan.get("review_required") is not True
            or plan.get("base_digest") != context["base_digest"]
            or plan.get("evidence_digest") != evidence.digest(records)):
        raise InspectionError("Stale or invalid diagram proposal")
    active = {r["id"] for r in records["requirements"] if r["status"] != "rejected"}
    if not plan["requirement_ids"] or set(plan["requirement_ids"]) - active:
        raise InspectionError("Missing or rejected diagram requirement")
    elements, relations, issues = architecture.project(context)
    if issues or context["unresolved_references"]:
        raise InspectionError("Resolve invalid native references before creating diagrams")
    flows = {r["id"]: r for r in relations if r["type"] == "FunctionalExchange"}
    comp_flows = {r["id"]: r for r in relations if r["type"] == "ComponentExchange"}
    phys_links = {r["id"]: r for r in relations if r["type"] == "PhysicalLink"}
    allocs = {r["target"]: r["source"] for r in relations if r["type"] == "ComponentFunctionalAllocation"}
    deployments = {r["source"]: r["target"] for r in relations if r["type"] == "PartDeploymentLink"}
    lines, scope, keys, names = [], set(), [], set()
    for view in plan["views"]:
        key, layer, root = view["key"], view["layer"], view["root"]
        kind = view.get("kind", "dataflow")
        if layer not in TYPES or kind not in ("dataflow", "architecture"):
            raise InspectionError("Unsupported diagram layer or kind")
        mapping, title = (ARCH_TYPES if kind == "architecture" else TYPES)[layer]
        name = "[" + mapping + "] " + view["title"]
        uid = view.get("descriptor_id", "")
        if (not re.fullmatch("[A-Za-z][A-Za-z0-9_-]{0,47}", key) or key.lower() in keys
                or name in names or not re.fullmatch(r"[\w .()&+-]{1,100}", view["title"])
                or ("descriptor_id" in view and not re.fullmatch("[A-Za-z0-9_-]+", uid))):
            raise InspectionError("Unsafe or duplicate diagram identifier")
        keys.append(key.lower())
        names.add(name)
        if kind == "architecture":
            comps = view.get("components", [])
            funcs = view.get("functions", [])
            edges = view.get("exchanges", [])
            plinks = view.get("physical_links", [])
            boxes = view.get("boxes", {})
            if not comps or len(comps) != len(set(comps)) or len(funcs) != len(set(funcs)) or len(edges) != len(set(edges)) or len(plinks) != len(set(plinks)):
                raise InspectionError("Declare nonempty architecture views with unique components, functions, exchanges, and links")
            if any(not re.fullmatch(r"[A-Za-z0-9_-]+", s) for s in [root, *comps, *funcs, *edges, *plinks]):
                raise InspectionError("Unsafe model identifier")
            if root not in context["nodes"]:
                raise InspectionError("Missing architecture diagram root " + root)
            for cid in comps:
                obj = elements.get(cid)
                if not obj or obj["layer"] != layer or obj["category"] != "component":
                    raise InspectionError("Wrong layer or missing component " + cid)
            for fid in funcs:
                obj = elements.get(fid)
                if not obj or obj["layer"] != layer or obj["category"] != "function":
                    raise InspectionError("Wrong layer or missing function " + fid)
                if allocs.get(fid) not in comps:
                    raise InspectionError("Architecture view function must be allocated to an included component: " + fid)
            scope.update([root, *comps, *funcs, *edges, *plinks])
            owners = [f"{fid}:{allocs[fid]}" for fid in funcs]
            deploy_pairs = [f"{cid}:{deployments[cid]}" for cid in comps if deployments.get(cid) in comps]
            settings = dict(
                kind="architecture",
                type=title,
                mapping=mapping,
                root=root,
                name=name,
                uid=uid,
                components=",".join(comps),
                functions=",".join(funcs),
                owners=",".join(owners),
                deployments=",".join(deploy_pairs),
                edges=",".join(edges),
                physical_links=",".join(plinks),
            )
            for nid in [*comps, *funcs]:
                rect = boxes.get(nid)
                if not rect or len(rect) != 4 or not all(type(n) is int and 0 <= n <= 10000 for n in rect):
                    raise InspectionError("Invalid architecture diagram box coordinates for " + nid)
                settings[nid] = f"{rect[0]},{rect[1]},{rect[2]},{rect[3]}"
            comp_set = set(comps)
            def abs_box(nid):
                x, y, w, h = boxes[nid]
                cur = nid
                seen = {cur}
                while True:
                    if cur in allocs and allocs[cur] in boxes:
                        parent_id = allocs[cur]
                    elif cur in deployments and deployments[cur] in boxes:
                        parent_id = deployments[cur]
                    elif cur in elements and elements[cur]["parent"] in comp_set and elements[cur]["parent"] in boxes:
                        parent_id = elements[cur]["parent"]
                    else:
                        break
                    if parent_id in seen:
                        break
                    seen.add(parent_id)
                    px, py, _, _ = boxes[parent_id]
                    x += px
                    y += py
                    cur = parent_id
                return x, y, w, h

            arch_ports = {}
            for eid in edges:
                flow = flows.get(eid) or comp_flows.get(eid)
                if not flow or flow["layer"] != layer:
                    raise InspectionError("Wrong layer or unknown exchange " + eid)
                if flow["type"] == "FunctionalExchange" and {flow["source"], flow["target"]} - set(funcs):
                    raise InspectionError("Functional exchange needs both endpoint functions in view: " + eid)
                if flow["type"] == "ComponentExchange" and {flow["source"], flow["target"]} - set(comps):
                    raise InspectionError("Component exchange needs both endpoint components in view: " + eid)
                settings[eid] = flow["source_endpoint"] + "," + flow["target_endpoint"]
                settings["kind-" + eid] = flow["type"]
                if flow["type"] == "FunctionalExchange" and layer != "OA":
                    sx, sy, sw, sh = abs_box(flow["source"])
                    tx, ty, tw, th = abs_box(flow["target"])
                    dx, dy = (tx + tw / 2) - (sx + sw / 2), (ty + th / 2) - (sy + sh / 2)
                    for end, sign in (("source", 1), ("target", -1)):
                        owner = flow[end]
                        ow, oh = boxes[owner][2], boxes[owner][3]
                        ddx, ddy = dx * sign, dy * sign
                        side = ("right" if ddx >= 0 else "left") if abs(ddx) >= abs(ddy) else ("bottom" if ddy >= 0 else "top")
                        arch_ports.setdefault((owner, side, ow, oh), {})[flow[end + "_endpoint"]] = ddy if side in ("left", "right") else ddx
            for pid in plinks:
                plink = phys_links.get(pid)
                if not plink or layer != "PA" or {plink["source"], plink["target"]} - set(comps):
                    raise InspectionError("Physical link requires PA layer and both endpoint nodes in view: " + pid)
                settings[pid] = plink["source_endpoint"] + "," + plink["target_endpoint"]
                sx, sy, sw, sh = abs_box(plink["source"])
                tx, ty, tw, th = abs_box(plink["target"])
                dx, dy = (tx + tw / 2) - (sx + sw / 2), (ty + th / 2) - (sy + sh / 2)
                for end, sign in (("source", 1), ("target", -1)):
                    owner = plink[end]
                    ow, oh = boxes[owner][2], boxes[owner][3]
                    ddx, ddy = dx * sign, dy * sign
                    side = ("right" if ddx >= 0 else "left") if abs(ddx) >= abs(ddy) else ("bottom" if ddy >= 0 else "top")
                    arch_ports.setdefault((owner, side, ow, oh), {})[plink[end + "_endpoint"]] = ddy if side in ("left", "right") else ddx
            for (_, side, ow, oh), group in arch_ports.items():
                for index, port_uid in enumerate(sorted(group, key=group.get), 1):
                    t = index / (len(group) + 1)
                    px = {"left": -5, "right": ow - 5}.get(side, round(ow * t) - 5)
                    py = {"top": -5, "bottom": oh - 5}.get(side, round(oh * t) - 5)
                    settings[port_uid] = f"{px},{py},10,10"
            lines.extend(f"{key}.{k}={v}" for k, v in settings.items())
            continue
        nodes, edges = view["nodes"], view["exchanges"]
        if not edges or len(edges) != len(set(edges)) or not nodes:
            raise InspectionError("Declare nonempty diagrams with unique exchanges")
        if any(not re.fullmatch(r"[A-Za-z0-9_-]+", s) for s in [root, *nodes, *edges]):
            raise InspectionError("Unsafe model identifier")
        for i in [root, *nodes]:
            obj = elements.get(i)
            if not obj or obj["layer"] != layer or obj["category"] != "function":
                raise InspectionError("Wrong layer or missing function " + i)
        for i in nodes:
            cursor = elements[i]["parent"]
            while cursor in elements and cursor != root:
                cursor = elements[cursor]["parent"]
            if cursor != root:
                raise InspectionError("Function outside the diagram root: " + i)
        scope.update([root, *nodes, *edges])
        settings = dict(kind="dataflow", type=title, mapping=mapping, root=root, name=name, uid=uid,
                        nodes=",".join(nodes), edges=",".join(edges))
        ports = {}
        for i, xy in nodes.items():
            if len(xy) != 2 or not all(type(n) is int and 0 <= n <= 10000 for n in xy):
                raise InspectionError("Invalid diagram coordinates")
            settings[i] = f"{xy[0]},{xy[1]},290,110"
        for eid in edges:
            flow = flows.get(eid)
            if not flow or flow["layer"] != layer or {flow["source"],flow["target"]} - nodes.keys():
                raise InspectionError("Exchange needs both endpoint functions in this layer: " + eid)
            if any(not re.fullmatch(r"[A-Za-z0-9_-]+", flow[k]) for k in ("source_endpoint","target_endpoint")):
                raise InspectionError("Unsafe endpoint identifier")
            settings[eid] = flow["source_endpoint"] + "," + flow["target_endpoint"]
            x1, y1 = nodes[flow["source"]]
            x2, y2 = nodes[flow["target"]]
            if y1 == y2:
                shift = -24
            elif x1 == x2:
                shift = -185 if y2 > y1 else 185
            else:
                shift = -152 if y2 < y1 and abs(y2-y1) > 300 else -94
            settings["edge-"+eid] = f"{shift},{int(x2>x1)}"
            if layer == "OA":
                continue
            for end, other in (("source","target"),("target","source")):
                owner = flow[end]
                x, y = nodes[owner]
                dx, dy = nodes[flow[other]][0]-x, nodes[flow[other]][1]-y
                side = ("right" if dx>0 else "left") if abs(dx)>abs(dy) else ("bottom" if dy>0 else "top")
                ports.setdefault((owner,side), {})[flow[end+"_endpoint"]] = dy if side in ("left","right") else dx
        for (_, side), group in ports.items():
            for index, port in enumerate(sorted(group,key=group.get),1):
                t = index/(len(group)+1)
                x = {"left":-5, "right":285}.get(side,round(290*t)-5)
                y = {"top":-5, "bottom":105}.get(side,round(110*t)-5)
                settings[port] = f"{x},{y},10,10"
        lines.extend(f"{key}.{k}={v}" for k,v in settings.items())
    if not keys or scope != set(plan["affected_ids"]):
        raise InspectionError("Diagram scope mismatch")
    return "views=" + ",".join(v["key"] for v in plan["views"]) + "\n" + "\n".join(lines) + "\n"


def validate(plan, records, context):
    design(plan, records, context)
    return {"passed": True, "views": len(plan["views"]), "review_required": True}


def run_command(exe, project, entry, job, mode):
    with tempfile.TemporaryDirectory(prefix="seh-diagram-") as workspace:
        command = [str(exe), "-nosplash", "-consolelog", "-application",
                   "org.polarsys.capella.core.commandline.core", "-appid", "seh.diagrams",
                   "-data", workspace, "-import", str(project), "-input", f"/{project.name}/{entry}",
                   "-outputfolder", f"/{project.name}/seh-diagram-output", "-logfile", str(job / (mode+".html"))]
        result = subprocess.run(command, cwd=exe.parent, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            timeout=600, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            env={**os.environ, "SEH_DIAGRAM_JOB":str(job), "SEH_DIAGRAM_MODE":mode})
        (job / (mode+".log")).write_bytes(result.stdout)
        log = Path(workspace)/".metadata/.log"
        if log.is_file():
            shutil.copyfile(log, job / (mode+"-workspace.log"))
        if result.returncode or b"SEH diagrams complete:" not in result.stdout:
            raise InspectionError(f"Capella {mode} failed, see {job}")
        return result.stdout

def representation_inventory(path, requested=None):
    """Read-only structural fingerprints. Disregard AIRD indentation and attribute order."""
    root = ET.parse(path).getroot()
    entries = {}
    representations = {r.get("uid"):r for r in root if r.get("uid")}
    for d in root.iter("ownedRepresentationDescriptors"):
        uid = d.get("uid")
        rep = representations.get(d.get("repPath", "").removeprefix("#"))
        if not uid or uid in entries or rep is None:
            raise InspectionError("Unresolvable AIRD descriptor. Only local representations are supported.")
        signature = []
        fixed = {}
        # Only the specific hidden endpoints and exchanges named in the update
        # may lose a HideFilter. Their hidden default bounds can be positioned.
        allowed = (requested or {}).get(uid, set())
        reveal = {n.get("uid") for n in rep.iter()
                  if n.get("visible") == "false" and n.get("uid")
                  and any(t.get("href","").split("#")[-1] in allowed for t in n.findall("target"))}
        notation = {n.get("{http://www.omg.org/XMI}id") for n in rep.iter()
                    if n.get("element") in reveal and n.get("{http://www.omg.org/XMI}id")}

        def visit(n, parent):
            key = n.get("uid") or n.get("{http://www.omg.org/XMI}id")
            attrs = sorted(n.attrib.items())
            signature.append((n.tag,attrs,(n.text or "").strip(),len(n)))
            if key:
                # An update may add connections to a node but must preserve existing
                # GMF geometry, identity, styles and semantic target references.
                mutable = {"incomingEdges","outgoingEdges","sourceEdges","targetEdges"}
                if key in reveal or key in notation:
                    mutable.add("visible")
                if parent in notation and n.tag == "layoutConstraint":
                    mutable.update(("x", "y", "width", "height"))
                if not (parent in reveal and n.get("{http://www.omg.org/XMI}type") == "diagram:HideFilter"):
                    fixed[key] = (parent, n.tag, {k:v for k,v in attrs if k not in mutable},
                                  [e.get("href") for e in n.findall("target")], mutable)
            for child in n:
                visit(child,key or parent)
        visit(rep,None)
        entries[uid] = (d.get("name"),rep.get("uid"),evidence.digest(signature),fixed)
    return entries


def verify_preservation(before, after, outcomes, requested=None):
    previous, current = representation_inventory(before, requested), representation_inventory(after)
    created = {o["id"] for o in outcomes if o["action"]=="create_diagram"}
    modified = {o["id"] for o in outcomes if o["action"]=="update_diagram"}
    if current.keys()-previous.keys()!=created or not modified<=previous.keys() or previous.keys()-current.keys():
        raise InspectionError("Unexpected AIRD descriptor changes")
    changed = set()
    for uid, (name, rep, signature, items) in previous.items():
        title, identity, stamp, updated = current[uid]
        if (name,rep)!=(title,identity) or (uid not in modified and stamp!=signature):
            raise InspectionError("Unplanned diagram change: "+name)
        if uid in modified:
            for k, (parent, tag, attrs, targets, mutable) in items.items():
                now = updated.get(k)
                if (not now or (parent, tag, targets) != (now[0], now[1], now[3])
                        or {a:b for a,b in now[2].items() if a not in mutable} != attrs):
                    raise InspectionError(f"Existing layout, style or view changed: {name} {tag} {k}")
        if signature != stamp:
            changed.add(uid)
    for outcome in outcomes:
        if outcome["id"] in modified - changed:
            outcome["action"] = "unchanged_diagram"
    return dict(before=len(previous), after=len(current), created=len(created),
                updated=len(changed), unchanged=len(modified - changed))


def apply(root, records, plan, destination, workcopy, allow_draft, capella, run, *, open_session):
    if not open_session:
        raise InspectionError("Diagram application requires --open-session for native validation")
    if not (allow_draft and workcopy and capella):
        raise InspectionError("A diagram application needs --allow-draft, --workcopy and --capella")
    source, state, original = source_state(root, workcopy)
    target = lifecycle.directory(root, destination)
    if target.exists():
        raise InspectionError("Choose a new destination")
    context = evidence.model_context(root,workcopy)
    properties = design(plan,records,context)
    if evidence.digest(original) != plan["base_digest"]:
        raise InspectionError("Diagram input changed")
    exe = Path(capella).resolve(strict=True)
    plugin = exe.parent / "plugins/seh.diagrams_1.0.0.jar"
    fingerprint = native.sha(plugin.read_bytes())
    if not (exe.parent / "plugins/seh.validation.session_1.0.0.jar").is_file():
        raise InspectionError("Prepare the native diagram runner with session validation first")
    job = root / "reports/diagrams" / run
    job.mkdir(parents=True)
    (job / "plan.properties").write_text(properties,encoding="utf-8")
    entry = state["entrypoint"]
    project_name = ET.parse(source / "project/.project").findtext("name")
    if not project_name or project_name in (".","..") or re.search(r'[\\/:|]',project_name):
        raise InspectionError("Invalid Eclipse project name")
    with tempfile.TemporaryDirectory(prefix=".seh-diagram-",dir=target.parent) as temp:
        stage = Path(temp)/"output"
        project = Path(temp)/project_name
        stage.mkdir()
        shutil.copytree(source/"project", stage/"checkpoint")
        shutil.copytree(source/"project", project)
        if hashes(project) != original or hashes(stage/"checkpoint") != original:
            raise InspectionError("Project changed while staging")
        run_command(exe,project,entry,job,"write")
        saved = hashes(project)
        if set(saved)!=set(original) or any(v != saved[k] for k,v in original.items() if k!=entry):
            raise InspectionError("Capella modified files outside the AIRD")
        log = run_command(exe,project,entry,job,"verify").decode("utf-8",errors="replace")
        outcomes = []
        for view in plan["views"]:
            key = view["key"]
            matches = re.findall(r"SEH descriptor "+key+r" ([A-Za-z0-9_-]+)",log)
            if len(matches) != 1 or matches[0] != view.get("descriptor_id", matches[0]):
                raise InspectionError("Unexpected diagram descriptor for " + key)
            if not (job/(key+".png")).read_bytes().startswith(b"\x89PNG\r\n\x1a\n"):
                raise InspectionError("Missing diagram or preview "+key)
            outcomes.append(dict(operation=key,id=matches[0],action="update_diagram" if view.get("descriptor_id") else "create_diagram",name=view["title"]))
        if hashes(project)!=saved or hashes(source/"project")!=original or native.sha(plugin.read_bytes())!=fingerprint:
            raise InspectionError("Source, output or diagram extension changed during verification")
        flows = {r["id"]: r for r in architecture.project(context)[1] if r["type"] == "FunctionalExchange"}
        requested = {v["descriptor_id"]: {i for eid in v["exchanges"] for i in
                     (eid, flows[eid]["source_endpoint"], flows[eid]["target_endpoint"])}
                     for v in plan["views"] if v.get("descriptor_id") and v["layer"] != "OA"}
        inventory = verify_preservation(source/"project"/entry, project/entry, outcomes, requested)
        diagram_gallery.render(job, plan, outcomes, context)
        project.rename(stage/"project")
        receipt = dict(status="applied_experimental",proposal_id=plan["id"],destination=destination,
            base_digest=plan["base_digest"], proposal_digest=evidence.digest(plan), evidence_digest=evidence.digest(records),
            linked_evidence_digest=evidence.digest(records), extension_sha256=fingerprint,
            checkpoint_hashes=original, files=lifecycle.differences(original,saved), outcomes=outcomes,
            checks=dict(reload="passed",semantic_files_unchanged=True,engineering_approval="pending",diagrams=inventory),
            previews=job.relative_to(root).as_posix())
        for filename,content in [("state",dict(schema_version=1,entrypoint=entry,hashes=saved,origin="diagram:"+run)),
                ("application",receipt),("proposal",plan),("evidence",records),("linked-evidence",records),
                ("snapshot",lifecycle.snapshot(stage/"project"))]:
            lifecycle.write_json(stage/(filename+".json"),content)
        if (source/"application-history.json").exists():
            shutil.copyfile(source/"application-history.json",stage/"application-history.json")
        if hashes(source/"project") != original or hashes(stage/"checkpoint") != original:
            raise InspectionError("Source or checkpoint changed before publication")
        stage.rename(target)
    return receipt
