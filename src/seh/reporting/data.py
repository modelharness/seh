"""Extract a typed report dataset from a frozen Capella project."""
from html.parser import HTMLParser
import re
import warnings

import capellambse
from capellambse.metamodel import capellacore, cs, fa, la, oa, pa, sa

from ..evidence import digest, validate_records
from ..architecture import ANCHORS
from ..inspection import InspectionError

LAYERS = {"OA": oa.OperationalAnalysis, "SA": sa.SystemAnalysis, "LA": la.LogicalArchitecture, "PA": pa.PhysicalArchitecture}
FUNCTIONS = (oa.OperationalActivity, sa.SystemFunction, la.LogicalFunction, pa.PhysicalFunction)
COMPONENTS = (oa.Entity, sa.SystemComponent, la.LogicalComponent, pa.PhysicalComponent)
RELATIONS = (fa.ComponentFunctionalAllocation, fa.FunctionRealization, cs.ComponentRealization, fa.FunctionalExchange, fa.ComponentExchange)


class PlainHTML(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parts = []
        self.hidden = 0

    def handle_starttag(self, tag, attrs):
        if tag in ("script", "style"):
            self.hidden += 1
        elif not self.hidden and tag in ("p", "br", "li", "div"):
            self.parts.append("\n")

    def handle_endtag(self, tag):
        if tag in ("script", "style"):
            self.hidden = max(0, self.hidden - 1)
        elif not self.hidden and tag in ("p", "li", "div"):
            self.parts.append("\n")

    def handle_data(self, text):
        if not self.hidden:
            self.parts.append(text)


def plain(value):
    parser = PlainHTML()
    parser.feed(str(value or ""))
    return re.sub(r"\s+", " ", "".join(parser.parts)).strip()


def extract(entry, records, profile, model_digest):
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        model = capellambse.MelodyModel(entry)
        roots = profile["roots"]
        system = model.by_uuid(roots["system"])
        if type(system).__name__ != "SystemEngineering":
            raise InspectionError("Report system UUID must identify SystemEngineering")
        architectures = {}
        for layer, cls in LAYERS.items():
            obj = model.by_uuid(roots[layer])
            if not isinstance(obj, cls) or obj.parent.uuid != system.uuid:
                raise InspectionError("Incorrect architecture root or SystemEngineering for " + layer)
            architectures[obj.uuid] = layer
        objects = {}
        for obj in model.search():
            if obj.uuid in objects:
                raise InspectionError("Duplicate model UUID: " + obj.uuid)
            objects[obj.uuid] = obj
        nodes = {}
        for uid, obj in sorted(objects.items()):
            parent = getattr(obj, "parent", None)
            cursor = obj
            layer = None
            seen = set()
            while cursor is not None and cursor.uuid not in seen:
                seen.add(cursor.uuid)
                if cursor.uuid in architectures:
                    layer = architectures[cursor.uuid]
                    break
                cursor = getattr(cursor, "parent", None)
            named = isinstance(obj, capellacore.NamedElement)
            name = plain(obj.name) if named else ""
            description = plain(obj.description) if named else ""
            nodes[uid] = dict(id=uid, name=name, description=description, type=type(obj).__name__,
                layer=layer, parent_id=parent.uuid if parent is not None else None,
                category="function" if isinstance(obj, FUNCTIONS) else "component" if isinstance(obj, COMPONENTS) else "other")
            if isinstance(obj, COMPONENTS):
                nodes[uid]["is_actor"] = bool(obj.is_actor)
                nodes[uid]["nature"] = str(obj.nature) if isinstance(obj, pa.PhysicalComponent) else None
        relations = []
        edges = []
        for uid, obj in sorted(objects.items()):
            if nodes[uid]["parent_id"]:
                edges.append(dict(source=nodes[uid]["parent_id"], target=uid, relation="contains"))
            if isinstance(obj, RELATIONS):
                source, target = obj.source, obj.target
                if source is None or target is None or source.uuid not in nodes or target.uuid not in nodes:
                    raise InspectionError("Broken relationship endpoint: " + uid)
                source_owner = source.parent if isinstance(source, (fa.FunctionPort, fa.ComponentPort)) else source
                target_owner = target.parent if isinstance(target, (fa.FunctionPort, fa.ComponentPort)) else target
                if source_owner is None or target_owner is None:
                    raise InspectionError("Broken relationship owner: " + uid)
                relations.append(dict(id=uid, type=type(obj).__name__, name=nodes[uid]["name"],
                    source_id=source.uuid, target_id=target.uuid, source_owner_id=source_owner.uuid, target_owner_id=target_owner.uuid,
                    layer=nodes[uid]["layer"]))
                edges += [dict(source=uid, target=source.uuid, relation="sourceElement"), dict(source=uid, target=target.uuid, relation="targetElement")]
        context = dict(base_digest=model_digest, nodes=nodes, edges=edges, unresolved_references=[])
        validation = validate_records(records, context)
        if not validation["passed"]:
            raise InspectionError("; ".join(validation["errors"]))
        metadata = profile["requirements"]
        if set(metadata) != {r["id"] for r in records["requirements"]}:
            raise InspectionError("Every requirement needs exactly one explicit reporting classification")
        source_ids = {r["id"] for r in records["sources"]}
        for section in profile.get("narratives", {}).values():
            if not section["source_ids"] and not section["model_ids"]:
                raise InspectionError("Authored text needs source or model references")
            if set(section["source_ids"]) - source_ids or set(section["model_ids"]) - nodes.keys():
                raise InspectionError("Invalid authored-text reference")
        included = set(profile.get("include_ids", []))
        if included - nodes.keys():
            raise InspectionError("Report scope contains unknown model UUIDs")
        def in_scope(uid):
            return not included or uid in included
        visible = [n for n in nodes.values() if n["layer"] and n["category"] != "other" and in_scope(n["id"])]
        # Keep deterministic short labels for readable tables, with full UUIDs in the appendix.
        index = {n["id"]: f"M{i:03}" for i, n in enumerate(sorted(visible, key=lambda n: (n["layer"], n["category"], n["name"], n["id"])), 1)}
        for uid in nodes:
            nodes[uid]["label"] = index.get(uid, uid[:8])
        allocations = {r["target_id"]: r["source_id"] for r in relations if r["type"] == "ComponentFunctionalAllocation"}
        allocation_records = [r for r in relations if r["type"] == "ComponentFunctionalAllocation"]
        if len(allocations) != len(allocation_records):
            raise InspectionError("Ambiguous function allocation ownership")
        for relation in allocation_records:
            owner, target = nodes[relation["source_id"]], nodes[relation["target_id"]]
            if owner["category"] != "component" or target["category"] != "function" or owner["layer"] != target["layer"]:
                raise InspectionError("Invalid allocation ownership: " + relation["id"])
        traces, gaps = [], []
        realizations = [r for r in relations if r["type"] == "FunctionRealization"]
        for req in records["requirements"]:
            meta = metadata[req["id"]]
            anchor = meta.get("sa_anchor_id")
            if meta["classification"] == "system":
                if anchor not in nodes or nodes[anchor]["type"] != "SystemFunction" or nodes[anchor]["layer"] != "SA":
                    raise InspectionError("Invalid explicit requirement-to-SA anchor: " + req["id"])
                if req["status"] == "rejected" or not any(
                    l["record_id"] == req["id"] and l["model_id"] == anchor
                    and l["status"] != "rejected" and l["relation"] in ANCHORS for l in records["links"]
                ):
                    raise InspectionError("Requirement anchor lacks an explicit evidence link: " + req["id"])
                upstream = [r for r in realizations if r["source_id"] == anchor and nodes[r["target_id"]]["layer"] == "OA"]
                downstream = [r for r in realizations if r["target_id"] == anchor and nodes[r["source_id"]]["layer"] == "LA"]
                for oa_link in upstream or [None]:
                    for la_link in downstream or [None]:
                        la_id = la_link["source_id"] if la_link else None
                        physical = [r for r in realizations if r["target_id"] == la_id and nodes[r["source_id"]]["layer"] == "PA"] if la_id else []
                        for pa_link in physical or [None]:
                            traces.append(dict(requirement_id=req["id"], status="candidate_design_trace", oa_id=oa_link["target_id"] if oa_link else None,
                                sa_id=anchor, la_id=la_id, pa_id=pa_link["source_id"] if pa_link else None,
                                realization_ids=[r["id"] for r in (oa_link, la_link, pa_link) if r],
                                la_owner_id=allocations.get(la_id), pa_owner_id=allocations.get(pa_link["source_id"]) if pa_link else None))
                if not upstream or not downstream or any(t["requirement_id"] == req["id"] and not t["pa_id"] for t in traces):
                    gaps.append(dict(id="GAP-TRACE-" + req["id"], text="Incomplete native OA SA LA PA chain for " + req["id"]))
                if not meta.get("verification_method"):
                    gaps.append(dict(id="GAP-VERIFY-" + req["id"], text="Verification method and behavioral result not supplied for " + req["id"]))
        for i, text in enumerate(profile.get("gaps", []), 1):
            gaps.append(dict(id=f"GAP-PROFILE-{i:02}", text=text))
        diagrams = []
        for i, diagram in enumerate(model.diagrams):
            if not included or diagram.target.uuid in included:
                diagrams.append(dict(id=diagram.uuid, name=diagram.name, filename=f"figures/native-{i+1:02}.png"))
        if not diagrams:
            gaps.append(dict(id="GAP-DIAGRAMS", text="No native Capella diagrams are available in the reporting scope. Figures are generated report views."))
        referenced = set(index) | {l["model_id"] for l in records["links"]} | set(roots.values())
        referenced |= {nodes[uid]["parent_id"] for uid in index if nodes[uid]["parent_id"]}
        data = dict(schema_version=1, status="draft_not_approved", project=profile["project"], revision=profile["revision"],
            model_digest=model_digest, evidence_digest=digest(records), profile_digest=digest(profile), records=records,
            requirement_metadata=metadata, nodes=nodes, visible_ids=sorted(index), identifier_ids=sorted(referenced), relations=relations, traces=traces, gaps=gaps,
            native_diagrams=diagrams, native_capella_validation="not_run", engineering_approval="pending",
            behavioral_verification="not_run", library_warnings=sorted({str(w.message) for w in caught}))
        return data, model
