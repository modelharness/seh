"""Shared structured blocks for all human-readable report formats."""

TEMPLATE_VERSION = "sss-ssdd-3"


def paragraph(text):
    return dict(kind="paragraph", text=text)


def table(headers, rows, widths=None):
    return dict(kind="table", headers=headers, rows=[[str(v) if v is not None else "Not supplied" for v in row] for row in rows], widths=widths)


def documents(data, profile):
    nodes, records = data["nodes"], data["records"]

    def model_name(uid):
        if not uid:
            return "Not linked"
        n = nodes[uid]
        return n["label"] + " " + (n["name"] or n["type"])

    def authored(key, default):
        item = profile.get("narratives", {}).get(key)
        if not item:
            return default
        refs = item["source_ids"] + [model_name(uid) for uid in item["model_ids"]]
        return item["text"] + " Basis: " + "; ".join(refs) + "."

    system = [r for r in records["requirements"] if profile["requirements"][r["id"]]["classification"] == "system"]
    process = [r for r in records["requirements"] if profile["requirements"][r["id"]]["classification"] == "modeling_obligation"]
    visible = [nodes[uid] for uid in data["visible_ids"]]
    scope = set(data["visible_ids"])
    relations = [r for r in data["relations"] if r["source_owner_id"] in scope and r["target_owner_id"] in scope]
    common = dict(status=data["status"], project=data["project"], revision=data["revision"], model_digest=data["model_digest"],
        evidence_digest=data["evidence_digest"], profile_digest=data["profile_digest"], template_version=TEMPLATE_VERSION,
        native_capella_validation=data["native_capella_validation"], engineering_approval="pending")
    front = [paragraph("Draft for engineering review. These documents describe proposed requirements and the saved architecture. Requirement acceptance, native Capella validation and behavioral verification are separate review activities."),
             paragraph("Document revision " + data["revision"] + ". Saved model revision " + data["model_digest"][:16] + ". Complete input and artifact hashes are in manifest.json.")]
    references = []
    for r in records["sources"]:
        references += [paragraph(r["id"] + " | " + r["kind"] + " | " + r["status"] + " | " + r["locator"]), paragraph(r["excerpt"])]
    references.append(table(["Need", "Statement", "Sources", "Status"], [[r["id"], r["statement"], ", ".join(r["source_ids"]), r["status"]] for r in records["needs"]], [1.05,3.1,1.25,0.6]))
    assumptions = []
    for r in records["assumptions"]:
        assumptions += [paragraph(r["id"] + " (" + r["status"] + "): " + r["statement"]), paragraph("Resolution question: " + r["resolution_question"] + " Sources: " + ", ".join(r["source_ids"]))]
    for gap in data["gaps"]:
        assumptions.append(paragraph(gap["id"] + ": " + gap["text"]))
    def section(identifier, title, blocks, landscape=False):
        return dict(id=identifier, title=title, blocks=blocks, landscape=landscape)
    sss = dict(**common, document_id=profile["documents"]["SSS"], title=data["project"] + " System Subsystem Specification", front=front, sections=[])
    sss["sections"] += [
        section("sss-scope", "1 Purpose scope and boundary", [paragraph(authored("scope", "The reporting profile has not supplied a system scope narrative.")), paragraph(authored("boundary", "System boundary narrative not supplied.")), dict(kind="figure", figure_id="context", caption="Generated report view in System Architecture Blank style")]),
        section("sss-sources", "2 Sources and stakeholder needs", references),
    ]
    # Reporting categories are project choices, not a prescribed Arcadia taxonomy.
    groups = [
        ('functional', '3.1 Functional requirements', 'No separately classified functional requirements are supplied.'),
        ('data', '3.2 Data requirements', 'No separately classified data requirements are supplied. Data-related behavior is addressed by functional requirements where applicable; data formats and schemas remain unresolved.'),
        ('interface', '3.3 Interface requirements', 'No separately classified interface requirements are supplied. The modeled external exchanges and unresolved interface details are described in section 4.'),
        ('nonfunctional', '3.4 Nonfunctional requirements', 'No separately classified nonfunctional requirements are supplied. Performance and other quality targets remain unresolved; see section 5.'),
        ('constraint', '3.5 Design and implementation constraints', 'No separately classified system constraints are supplied. Boundary assumptions and unresolved implementation choices are identified in sections 4, 5 and 8.'),
    ]
    if any(not profile['requirements'][r['id']].get('report_type') for r in system):
        groups.append(('unclassified','3.6 Requirements awaiting type classification',''))
    requirements = [paragraph('These project reporting groups organize the proposed system needs using Arcadia system analysis perspectives. Their names are a document convention, not a prescribed Arcadia requirement taxonomy. Requirements, sources and approval status remain unchanged.')]
    for group, title, empty in groups:
        requirements.append(dict(kind='subheading', id='sss-req-'+group, text=title))
        members=[r for r in system if (profile['requirements'][r['id']].get('report_type') or 'unclassified')==group]
        if not members:
            requirements.append(paragraph(empty))
        for r in members:
            meta = profile["requirements"][r["id"]]
            requirements += [dict(kind="requirement_heading", text=r["id"] + " " + meta["category"]), paragraph(r["statement"]),
                paragraph("Status: " + r["status"] + ". Needs: " + ", ".join(r["need_ids"]) + ". Sources: " + ", ".join(r["source_ids"]) + ". Assumptions: " + ", ".join(r["assumption_ids"]) + "."),
                paragraph("Candidate SA anchor: " + model_name(meta["sa_anchor_id"]) + ". This trace does not establish satisfaction.")]
            for criterion in r["acceptance_criteria"]:
                requirements.append(paragraph("Proposed acceptance criterion: " + criterion))
    sss["sections"].append(section("sss-requirements", "3 Proposed system requirements", requirements))
    # Actor ownership is explicit allocation, not a name heuristic.
    actors = {n["id"] for n in visible if n.get("is_actor")}
    actor_functions = {r["target_id"] for r in relations if r["type"] == "ComponentFunctionalAllocation" and r["source_id"] in actors}
    interfaces = [r for r in relations if r["type"] == "FunctionalExchange" and r["layer"] == "SA" and (r["source_owner_id"] in actor_functions or r["target_owner_id"] in actor_functions)]
    sss["sections"] += [
        section("sss-interfaces", "4 Data interfaces and constraints", [paragraph(authored("interfaces", "Interface formats, semantics and timing constraints have not been supplied.")), table(["Reported interface", "From", "To"], [[r["name"] or r["id"], model_name(r["source_owner_id"]), model_name(r["target_owner_id"])] for r in interfaces]), paragraph("Exchange existence records architecture intent. It does not establish an interface contract or verified interoperability.")]),
        section("sss-nonfunctional", "5 Nonfunctional requirements and unresolved constraints", [paragraph(authored("nonfunctional", "Performance, capacity, safety, security, reliability and environmental requirements are not specified in the current evidence. No values are inferred from the model."))]),
        section("sss-verification", "6 Acceptance and verification planning", [paragraph("Criteria below are planned requirements evidence. Successful model load/save checks are not behavioral test outcomes."), table(["Requirement", "Planned method", "Behavioral result"], [[r["id"], profile["requirements"][r["id"]].get("verification_method") or "Not supplied", verification_status(data,r["id"])] for r in system]), *[paragraph("Supplied evidence: " + e["kind"] + " | " + e["path"] + " | " + e["status"] + " | review " + e["review_status"]) for e in data.get("verification_evidence", [])]]),
        section("sss-source-trace", "7 Requirement to source traceability", [table(["Requirement", "Stakeholder needs", "Sources", "Status"], [[r["id"], ", ".join(r["need_ids"]), ", ".join(r["source_ids"]), r["status"]] for r in system])]),
        section("sss-gaps", "8 Assumptions open issues and approval", assumptions),
        section("sss-process", "Appendix A Modeling obligations", [paragraph("These records govern construction and review of the architecture model; they are not classified as product system requirements."), *[paragraph(r["id"] + " (" + r["status"] + "): " + r["statement"]) for r in process]]),
    ]
    ssdd = dict(**common, document_id=profile["documents"]["SSDD"], title=data["project"] + " System Subsystem Design Description", front=front, sections=[])
    ssdd["sections"].append(section("ssdd-overview", "1 Design overview and system boundary", [paragraph(authored("design", "Architecture descriptions are extracted from the saved model; implementation details not present in evidence remain unresolved.")), paragraph(authored("boundary", "System boundary narrative not supplied.")), dict(kind="figure",figure_id="context",caption="Generated report view in System Architecture Blank style")]))
    for number, layer in enumerate(("OA","SA","LA","PA"),2):
        elements = [n for n in visible if n["layer"]==layer]
        blocks = [paragraph({"OA":"Operational participants and activities are candidate responsibilities for stakeholder review.","SA":"System functions and external actor functions define the proposed recording and reporting boundary.","LA":"Logical components allocate functional responsibilities. Allocation records do not prove completeness or implementation correctness.","PA":"Physical BEHAVIOR components represent candidate processing responsibilities. Hardware hosts, runtime, deployment and physical links remain unresolved unless explicitly present in the model."}[layer]),
            dict(kind="figure",figure_id="layer-"+layer,caption="Generated report view in " + layer + " Architecture Blank style"),
            paragraph("Blue boxes show actual components or operational entities. Nested boxes show native component containment. Dashed green arrows project the named functional exchanges through recorded ownership; they are not native component exchanges or physical links. Allocation relationships are listed in the table below; no allocation arrows are drawn."),
            paragraph("Native component exchanges in this layer: "+str(sum(r['type']=='ComponentExchange' and r['layer']==layer for r in relations))+". The view supplies no additional physical interfaces or deployment links."),
            dict(kind="subheading",text=layer+" function allocation table"),
            table(["Component or entity", "Allocated function or activity", "Native allocation UUID"],[[model_name(r['source_id']),model_name(r['target_id']),r['id']] for r in relations if r['type']=='ComponentFunctionalAllocation' and r['layer']==layer],[2.7,4.0,3.6]),
            dict(kind="subheading",text=layer+" functional exchange flow"),
            dict(kind="figure",figure_id="flow-"+layer,caption="Generated report view of " + layer + " functions and directed native exchanges"),
            paragraph("Function blocks and arrows use Capella dataflow notation. Small green squares show actual function ports. Operational activities have direct interaction endpoints. Repeated function IDs connect continuation views. Functional exchanges express the modeled data flow; realization links between layers are listed separately in the traceability matrix. No missing inputs, control sequence or behavioral results are inferred."),
            paragraph("No native FunctionalChain object is defined in this layer. These are generated functional flow views, not native Functional Chain Description diagrams." if not any(n['type']=='FunctionalChain' and n['layer']==layer for n in nodes.values()) else "Native FunctionalChain objects exist in this layer; these views show functional exchanges independently of chain involvement or sequencing definitions."),
            dict(kind="subheading",text=layer+" model element inventory"),
            table(["Element", "Kind", "Native parent"], [[model_name(n["id"]), n["type"] + (" actor" if n.get("is_actor") else "") + (" " + str(n["nature"]) if n.get("nature") else ""),model_name(n["parent_id"])] for n in elements],[2.5,1.5,2.8])]
        for n in elements:
            if n["description"]:
                blocks.append(paragraph(model_name(n["id"]) + ": " + n["description"]))
        ssdd["sections"].append(section("ssdd-"+layer, str(number)+" "+layer+" architecture and responsibilities",blocks,landscape=True))
    exchanges = [r for r in relations if r["type"] in ("FunctionalExchange","ComponentExchange")]
    ssdd["sections"] += [section("ssdd-flows", "6 Interfaces and exchanged data", [paragraph("The following exchanges are native serialized relationships. Data schemas, units, update rates and timing obligations require separately reviewed interface definitions."), table(["Layer and exchange", "Source", "Target"], [[r["layer"]+" "+(r["name"] or r["id"]),model_name(r["source_owner_id"]),model_name(r["target_owner_id"])] for r in exchanges])],landscape=True),
        section("ssdd-decisions", "7 Decisions assumptions and verification obligations", [*[paragraph(r["id"]+" ("+r["status"]+"): "+r["question"]+" Candidate selection: "+str(r["selected_alternative"])+". "+r["rationale"]) for r in records["decisions"]], *assumptions],landscape=True),
        section("ssdd-trace", "8 Requirement to design traceability", [paragraph("Rows use explicit requirement-to-SA anchors and actual native realization links. These cross-layer mappings are not functional exchange chains. Every row remains a candidate design trace; neither allocation nor realization proves requirement satisfaction."), table(["Requirement", "OA", "SA", "LA", "PA"], [[t["requirement_id"],model_name(t["oa_id"]),model_name(t["sa_id"]),model_name(t["la_id"]),model_name(t["pa_id"])] for t in data["traces"]])], landscape=True),
        section("ssdd-native-links", "Appendix A Native realizations", [table(["Link UUID", "Realizing element", "Realized element"], [[r["id"],model_name(r["source_id"]),model_name(r["target_id"])] for r in relations if r["type"] in ("FunctionRealization","ComponentRealization")])], landscape=True),
    ]
    if data["native_diagrams"]:
        ssdd["sections"].append(section("ssdd-native-diagrams","Appendix B Existing Capella diagram exports", [dict(kind="figure",figure_id=d["id"],caption="Native Capella diagram export: "+d["name"]) for d in data["native_diagrams"]]))
    candidate_rows = [[l["id"],l["record_id"],l["relation"],model_name(l["model_id"]),l["status"]] for l in records["links"]]
    for key, doc in (("SSS",sss),("SSDD",ssdd)):
        doc["sections"].append(section(key.lower()+"-candidates","Appendix C Explicit candidate evidence links",[paragraph("This complete register retains the supplied sidecar relationships, including placement candidates and links to native relationship records. The named relation and draft status must not be interpreted as proof of satisfaction."),table(["Link", "Record", "Relation", "Model target", "Status"],candidate_rows,[2.4,1.0,1.4,4.7,0.8])],landscape=True))
        doc["sections"].append(section(key.lower()+"-ids","Appendix D Model identifier index",[table(["Label", "Element name", "Full model UUID"],[[nodes[uid]["label"],nodes[uid]["name"] or nodes[uid]["type"],uid] for uid in data['identifier_ids']],[0.7,2.6,3.5])],landscape=True))
        doc["sections"].append(section(key.lower()+"-provenance","Appendix E Revision and generation provenance",[paragraph("Model resource digest: "+data["model_digest"]),paragraph("Evidence digest: "+data["evidence_digest"]),paragraph("Profile digest: "+data["profile_digest"]),paragraph("Template version: "+TEMPLATE_VERSION+". Full renderer and artifact hashes are in manifest.json."),paragraph("Native Capella validation: "+str(data["native_capella_validation"])+". Engineering approval: pending. Document edits must be transferred into versioned report inputs before regeneration.")],landscape=True))
        letter = ord("A")
        for item in doc["sections"]:
            if item["title"].startswith("Appendix "):
                item["title"] = "Appendix " + chr(letter) + item["title"][10:]
                letter += 1
    if any(row["results"] for row in data.get("verification", {}).get("criteria", [])):
        blocks = next(s["blocks"] for s in sss["sections"] if s["id"] == "sss-verification")
        blocks.append(table(["Requirement", "Criterion", "Supplied test ID", "Outcome", "Evidence"],
            [[row["requirement_id"], row["criterion"], test.get("test_id", "Unassigned"),
              test.get("status", "Not run"), test.get("path","")] for row in data["verification"]["criteria"]
             for test in row["results"] or [{}]]))
    return {"SSS": sss, "SSDD": ssdd}


def verification_status(data, req):
    status = data.get("verification", {}).get("requirements", {}).get(req)
    if status and status != "not_run":
        return status + " (supplied criterion results, unreviewed)"
    results = [e for e in data.get("verification_evidence", []) if e["kind"] == "scenario_result" and req in e["requirement_ids"]]
    return "; ".join(e["status"] + " (supplied evidence; " + e["review_status"] + ")" for e in results) if results else "Not run"
