"""OMG ReqIF 1.2 import and export for SEH engineering evidence records.

Implements deterministic ReqIF 1.2 XML serialization and parsing using only the
Python standard library (``xml.etree.ElementTree``).

Governance rules (per AGENTS.md):
- Newly imported items ALWAYS enter SEH with ``status: "draft"`` and without
  fabricated human ``review`` attestations.
- Every imported external requirement/need gets an explicit ``document`` source
  pointing to its ReqIF file and foreign ID.
- Merging into an existing records file never overwrites or downgrades existing
  records; colliding IDs are preserved and reported as skipped.
"""
from __future__ import annotations

from html import unescape
import json
from pathlib import Path
import re
import tempfile
from typing import Any
from uuid import UUID, uuid5
import xml.etree.ElementTree as ET

from . import evidence
from .inspection import InspectionError

REQIF_NS = "http://www.omg.org/spec/ReqIF/20110401/reqif.xsd"
XHTML_NS = "http://www.w3.org/1999/xhtml"
UUID_NAMESPACE = UUID("6a8f1b52-4c77-4c32-a5c8-18e3b0f5b221")
DEFAULT_TIMESTAMP = "1970-01-01T00:00:00Z"

ET.register_namespace("", REQIF_NS)
ET.register_namespace("xhtml", XHTML_NS)


def _reqif_id(kind: str, key: str) -> str:
    """Return an XML-NCName-valid deterministic ReqIF identifier."""
    return "_" + str(uuid5(UUID_NAMESPACE, f"{kind}:{key}"))


def _tag(name: str) -> str:
    return f"{{{REQIF_NS}}}{name}"


def _xtag(name: str) -> str:
    return f"{{{XHTML_NS}}}{name}"


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1] if "}" in tag else tag


def _sanitize_id(raw: str, prefix: str) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9_-]+", "-", raw.strip()).strip("-")
    if not cleaned:
        cleaned = str(uuid5(UUID_NAMESPACE, f"id:{prefix}:{raw}"))[:12]
    if not cleaned[0].isalpha():
        cleaned = f"{prefix}-{cleaned}"
    if len(cleaned) < 2:
        cleaned = f"{prefix}-{cleaned}"
    return cleaned


def _plain_text(element: ET.Element | None) -> str:
    if element is None:
        return ""
    text = "".join(element.itertext())
    return re.sub(r"\s+", " ", unescape(text)).strip()


def _make_xhtml_value(attr_def_ref: str, text: str) -> ET.Element:
    val = ET.Element(_tag("ATTRIBUTE-VALUE-XHTML"))
    defn = ET.SubElement(val, _tag("DEFINITION"))
    ET.SubElement(defn, _tag("ATTRIBUTE-DEFINITION-XHTML-REF")).text = attr_def_ref
    the_val = ET.SubElement(val, _tag("THE-VALUE"))
    div = ET.SubElement(the_val, _xtag("div"))
    for line in (text.splitlines() or [""]):
        p = ET.SubElement(div, _xtag("p"))
        p.text = line
    return val


def _make_string_value(attr_def_ref: str, text: str) -> ET.Element:
    val = ET.Element(_tag("ATTRIBUTE-VALUE-STRING"), {"THE-VALUE": text})
    defn = ET.SubElement(val, _tag("DEFINITION"))
    ET.SubElement(defn, _tag("ATTRIBUTE-DEFINITION-STRING-REF")).text = attr_def_ref
    return val


def _add_spec_object_type(
    spec_types: ET.Element,
    type_name: str,
    timestamp: str,
    string_attrs: list[str],
    xhtml_attrs: list[str],
    dt_string_id: str,
    dt_xhtml_id: str,
) -> tuple[str, dict[str, str]]:
    tid = _reqif_id("spec-object-type", type_name)
    sot = ET.SubElement(
        spec_types,
        _tag("SPEC-OBJECT-TYPE"),
        {"IDENTIFIER": tid, "LAST-CHANGE": timestamp, "LONG-NAME": type_name},
    )
    attrs_el = ET.SubElement(sot, _tag("SPEC-ATTRIBUTES"))
    attr_ids: dict[str, str] = {}
    for name in string_attrs:
        aid = _reqif_id("attr-str", f"{type_name}:{name}")
        attr_ids[name] = aid
        ad = ET.SubElement(
            attrs_el,
            _tag("ATTRIBUTE-DEFINITION-STRING"),
            {"IDENTIFIER": aid, "LAST-CHANGE": timestamp, "LONG-NAME": name},
        )
        t_el = ET.SubElement(ad, _tag("TYPE"))
        ET.SubElement(t_el, _tag("DATATYPE-DEFINITION-STRING-REF")).text = dt_string_id
    for name in xhtml_attrs:
        aid = _reqif_id("attr-xhtml", f"{type_name}:{name}")
        attr_ids[name] = aid
        ad = ET.SubElement(
            attrs_el,
            _tag("ATTRIBUTE-DEFINITION-XHTML"),
            {"IDENTIFIER": aid, "LAST-CHANGE": timestamp, "LONG-NAME": name},
        )
        t_el = ET.SubElement(ad, _tag("TYPE"))
        ET.SubElement(t_el, _tag("DATATYPE-DEFINITION-XHTML-REF")).text = dt_xhtml_id
    return tid, attr_ids


def build_reqif_xml(
    records: dict[str, Any],
    *,
    title: str = "SEH Engineering Evidence",
    source_tool: str = "SEH",
    comment: str | None = None,
    creation_time: str | None = None,
) -> str:
    """Serialize a validated SEH records document into deterministic ReqIF 1.2 XML."""
    errors = evidence.schema_errors(records, "records")
    if errors:
        raise InspectionError("Invalid SEH records for ReqIF export: " + "; ".join(errors))

    timestamp = creation_time or DEFAULT_TIMESTAMP
    root_el = ET.Element(_tag("REQ-IF"))

    # Header
    header_wrap = ET.SubElement(root_el, _tag("THE-HEADER"))
    header = ET.SubElement(
        header_wrap,
        _tag("REQ-IF-HEADER"),
        {"IDENTIFIER": _reqif_id("header", evidence.digest(records))},
    )
    ET.SubElement(header, _tag("COMMENT")).text = (
        comment or "Exported from SEH (Systems Engineering Helper) engineering evidence store."
    )
    ET.SubElement(header, _tag("CREATION-TIME")).text = timestamp
    ET.SubElement(header, _tag("REQ-IF-TOOL-ID")).text = source_tool
    ET.SubElement(header, _tag("REQ-IF-VERSION")).text = "1.2"
    ET.SubElement(header, _tag("SOURCE-TOOL-ID")).text = source_tool
    ET.SubElement(header, _tag("TITLE")).text = title

    # Core content
    core_wrap = ET.SubElement(root_el, _tag("CORE-CONTENT"))
    core = ET.SubElement(core_wrap, _tag("REQ-IF-CONTENT"))

    # Datatypes
    datatypes = ET.SubElement(core, _tag("DATATYPES"))
    dt_string_id = _reqif_id("datatype", "string")
    dt_xhtml_id = _reqif_id("datatype", "xhtml")
    ET.SubElement(
        datatypes,
        _tag("DATATYPE-DEFINITION-STRING"),
        {"IDENTIFIER": dt_string_id, "LAST-CHANGE": timestamp, "LONG-NAME": "String", "MAX-LENGTH": "16384"},
    )
    ET.SubElement(
        datatypes,
        _tag("DATATYPE-DEFINITION-XHTML"),
        {"IDENTIFIER": dt_xhtml_id, "LAST-CHANGE": timestamp, "LONG-NAME": "XHTML"},
    )

    # Spec types
    spec_types = ET.SubElement(core, _tag("SPEC-TYPES"))
    type_defs: dict[str, tuple[str, dict[str, str]]] = {}
    type_specs: list[tuple[str, list[str], list[str]]] = [
        ("SEH_Source", ["ReqIF.ForeignID", "ReqIF.Name", "SEH.Status", "SEH.Kind", "SEH.Locator", "SEH.Review"], ["ReqIF.Text"]),
        ("SEH_Assumption", ["ReqIF.ForeignID", "ReqIF.Name", "SEH.Status", "SEH.ResolutionQuestion", "SEH.Review"], ["ReqIF.Text"]),
        ("SEH_Need", ["ReqIF.ForeignID", "ReqIF.Name", "SEH.Status", "SEH.Review"], ["ReqIF.Text"]),
        ("SEH_Requirement", ["ReqIF.ForeignID", "ReqIF.Name", "SEH.Status", "SEH.AcceptanceCriteria", "SEH.Review"], ["ReqIF.Text"]),
        (
            "SEH_Decision",
            ["ReqIF.ForeignID", "ReqIF.Name", "SEH.Status", "SEH.Alternatives", "SEH.SelectedAlternative", "SEH.Rationale", "SEH.Review"],
            ["ReqIF.Text"],
        ),
        (
            "SEH_ModelLink",
            ["ReqIF.ForeignID", "ReqIF.Name", "SEH.Status", "SEH.RecordID", "SEH.ModelUUID", "SEH.Relation", "SEH.Review"],
            ["ReqIF.Text"],
        ),
    ]
    for type_name, s_attrs, x_attrs in type_specs:
        type_defs[type_name] = _add_spec_object_type(
            spec_types, type_name, timestamp, s_attrs, x_attrs, dt_string_id, dt_xhtml_id
        )

    rel_type_ids: dict[str, str] = {}
    for rel_name in ("SEH_DerivedFromSource", "SEH_DerivedFromNeed", "SEH_DependsOnAssumption", "SEH_TracesToModelLink"):
        rtid = _reqif_id("spec-relation-type", rel_name)
        rel_type_ids[rel_name] = rtid
        ET.SubElement(
            spec_types,
            _tag("SPEC-RELATION-TYPE"),
            {"IDENTIFIER": rtid, "LAST-CHANGE": timestamp, "LONG-NAME": rel_name},
        )

    spec_type_id = _reqif_id("specification-type", "SEH_Specification")
    ET.SubElement(
        spec_types,
        _tag("SPECIFICATION-TYPE"),
        {"IDENTIFIER": spec_type_id, "LAST-CHANGE": timestamp, "LONG-NAME": "SEH_Specification"},
    )

    # Spec objects
    spec_objects = ET.SubElement(core, _tag("SPEC-OBJECTS"))
    obj_id_by_record: dict[str, str] = {}
    grouped_obj_ids: dict[str, list[str]] = {
        "sources": [],
        "assumptions": [],
        "needs": [],
        "requirements": [],
        "decisions": [],
        "links": [],
    }

    def add_obj(group: str, type_name: str, record_id: str, str_values: dict[str, str], xhtml_text: str) -> str:
        oid = _reqif_id("spec-object", record_id)
        obj_id_by_record[record_id] = oid
        grouped_obj_ids[group].append(oid)
        tid, attr_map = type_defs[type_name]
        so = ET.SubElement(
            spec_objects,
            _tag("SPEC-OBJECT"),
            {"IDENTIFIER": oid, "LAST-CHANGE": timestamp, "LONG-NAME": record_id},
        )
        vals = ET.SubElement(so, _tag("VALUES"))
        for aname, aval in str_values.items():
            if aname in attr_map and aval is not None:
                vals.append(_make_string_value(attr_map[aname], aval))
        vals.append(_make_xhtml_value(attr_map["ReqIF.Text"], xhtml_text))
        t_el = ET.SubElement(so, _tag("TYPE"))
        ET.SubElement(t_el, _tag("SPEC-OBJECT-TYPE-REF")).text = tid
        return oid

    def review_json(row: dict[str, Any]) -> str:
        return json.dumps(row["review"], sort_keys=True) if "review" in row else ""

    for src in records.get("sources", []):
        add_obj(
            "sources",
            "SEH_Source",
            src["id"],
            {
                "ReqIF.ForeignID": src["id"],
                "ReqIF.Name": src["id"],
                "SEH.Status": src["status"],
                "SEH.Kind": src["kind"],
                "SEH.Locator": src["locator"],
                "SEH.Review": review_json(src),
            },
            src["excerpt"],
        )

    for asm in records.get("assumptions", []):
        add_obj(
            "assumptions",
            "SEH_Assumption",
            asm["id"],
            {
                "ReqIF.ForeignID": asm["id"],
                "ReqIF.Name": asm["id"],
                "SEH.Status": asm["status"],
                "SEH.ResolutionQuestion": asm["resolution_question"],
                "SEH.Review": review_json(asm),
            },
            asm["statement"],
        )

    for need in records.get("needs", []):
        add_obj(
            "needs",
            "SEH_Need",
            need["id"],
            {
                "ReqIF.ForeignID": need["id"],
                "ReqIF.Name": need["id"],
                "SEH.Status": need["status"],
                "SEH.Review": review_json(need),
            },
            need["statement"],
        )

    for req in records.get("requirements", []):
        add_obj(
            "requirements",
            "SEH_Requirement",
            req["id"],
            {
                "ReqIF.ForeignID": req["id"],
                "ReqIF.Name": req["id"],
                "SEH.Status": req["status"],
                "SEH.AcceptanceCriteria": json.dumps(req["acceptance_criteria"]),
                "SEH.Review": review_json(req),
            },
            req["statement"],
        )

    for dec in records.get("decisions", []):
        add_obj(
            "decisions",
            "SEH_Decision",
            dec["id"],
            {
                "ReqIF.ForeignID": dec["id"],
                "ReqIF.Name": dec["id"],
                "SEH.Status": dec["status"],
                "SEH.Alternatives": json.dumps(dec["alternatives"]),
                "SEH.SelectedAlternative": "" if dec["selected_alternative"] is None else dec["selected_alternative"],
                "SEH.Rationale": dec["rationale"],
                "SEH.Review": review_json(dec),
            },
            dec["question"],
        )

    for link in records.get("links", []):
        add_obj(
            "links",
            "SEH_ModelLink",
            link["id"],
            {
                "ReqIF.ForeignID": link["id"],
                "ReqIF.Name": f"{link['record_id']} -> {link['model_id']}",
                "SEH.Status": link["status"],
                "SEH.RecordID": link["record_id"],
                "SEH.ModelUUID": link["model_id"],
                "SEH.Relation": link["relation"],
                "SEH.Review": review_json(link),
            },
            link["rationale"],
        )

    # Spec relations (explicit trace links between spec objects)
    spec_relations = ET.SubElement(core, _tag("SPEC-RELATIONS"))

    def add_rel(rel_type: str, source_rec_id: str, target_rec_id: str) -> None:
        src_oid = obj_id_by_record.get(source_rec_id)
        tgt_oid = obj_id_by_record.get(target_rec_id)
        if not src_oid or not tgt_oid:
            return
        rid = _reqif_id("spec-relation", f"{rel_type}:{source_rec_id}:{target_rec_id}")
        sr = ET.SubElement(
            spec_relations,
            _tag("SPEC-RELATION"),
            {"IDENTIFIER": rid, "LAST-CHANGE": timestamp},
        )
        t_el = ET.SubElement(sr, _tag("TYPE"))
        ET.SubElement(t_el, _tag("SPEC-RELATION-TYPE-REF")).text = rel_type_ids[rel_type]
        s_el = ET.SubElement(sr, _tag("SOURCE"))
        ET.SubElement(s_el, _tag("SPEC-OBJECT-REF")).text = src_oid
        d_el = ET.SubElement(sr, _tag("TARGET"))
        ET.SubElement(d_el, _tag("SPEC-OBJECT-REF")).text = tgt_oid

    for group in ("assumptions", "needs", "requirements", "decisions"):
        for row in records.get(group, []):
            for sid in row.get("source_ids", []):
                add_rel("SEH_DerivedFromSource", row["id"], sid)
            for aid in row.get("assumption_ids", []):
                add_rel("SEH_DependsOnAssumption", row["id"], aid)
            for nid in row.get("need_ids", []):
                add_rel("SEH_DerivedFromNeed", row["id"], nid)

    for link in records.get("links", []):
        add_rel("SEH_TracesToModelLink", link["record_id"], link["id"])

    # Specifications (hierarchies per evidence group)
    specifications = ET.SubElement(core, _tag("SPECIFICATIONS"))
    for group_key, spec_title in (
        ("sources", "Sources"),
        ("needs", "Stakeholder Needs"),
        ("requirements", "Requirements"),
        ("assumptions", "Assumptions"),
        ("decisions", "Decisions"),
        ("links", "Capella Model Trace Links"),
    ):
        oids = grouped_obj_ids[group_key]
        if not oids:
            continue
        spec_el = ET.SubElement(
            specifications,
            _tag("SPECIFICATION"),
            {
                "IDENTIFIER": _reqif_id("specification", group_key),
                "LAST-CHANGE": timestamp,
                "LONG-NAME": spec_title,
            },
        )
        t_el = ET.SubElement(spec_el, _tag("TYPE"))
        ET.SubElement(t_el, _tag("SPECIFICATION-TYPE-REF")).text = spec_type_id
        children = ET.SubElement(spec_el, _tag("CHILDREN"))
        for idx, oid in enumerate(oids):
            sh = ET.SubElement(
                children,
                _tag("SPEC-HIERARCHY"),
                {"IDENTIFIER": _reqif_id("spec-hierarchy", f"{group_key}:{idx}:{oid}"), "LAST-CHANGE": timestamp},
            )
            obj_el = ET.SubElement(sh, _tag("OBJECT"))
            ET.SubElement(obj_el, _tag("SPEC-OBJECT-REF")).text = oid

    ET.indent(root_el, space="  ")
    return '<?xml version="1.0" encoding="UTF-8"?>\n' + ET.tostring(root_el, encoding="unicode") + "\n"


def export_reqif(
    records: dict[str, Any],
    output_path: Path,
    *,
    title: str = "SEH Engineering Evidence",
    source_tool: str = "SEH",
    comment: str | None = None,
    overwrite: bool = False,
) -> dict[str, Any]:
    """Export SEH records to a ReqIF 1.2 file atomically."""
    if output_path.exists() and not overwrite:
        raise InspectionError(f"Output file already exists: {output_path}")
    xml_text = build_reqif_xml(records, title=title, source_tool=source_tool, comment=comment)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=output_path.parent, prefix=".seh-reqif-") as tmp:
        staged = Path(tmp) / "export.reqif"
        staged.write_text(xml_text, encoding="utf-8")
        staged.replace(output_path)
    return {
        "passed": True,
        "output": str(output_path),
        "evidence_digest": evidence.digest(records),
        "counts": {
            key: len(records.get(key, []))
            for key in ("sources", "needs", "requirements", "assumptions", "decisions", "links")
        },
        "reqif_version": "1.2",
    }


def _parse_json_list(raw: str) -> list[str]:
    if not raw.strip():
        return []
    try:
        parsed = json.loads(raw)
        if isinstance(parsed, list):
            return [str(x).strip() for x in parsed if str(x).strip()]
    except json.JSONDecodeError:
        pass
    return [line.strip() for line in raw.splitlines() if line.strip()]


def parse_reqif(
    reqif_path: Path,
    *,
    locator_prefix: str | None = None,
    existing_records: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Parse a ReqIF 1.2 XML file into schema-valid draft SEH records.

    Supports both SEH-exported round-trip files and external ReqIF 1.2 files
    (DOORS Next, Jama, Polarion, Capella Requirements VP).
    """
    if not reqif_path.is_file():
        raise InspectionError(f"ReqIF file not found: {reqif_path}")
    try:
        tree = ET.parse(reqif_path)
    except ET.ParseError as exc:
        raise InspectionError(f"Malformed ReqIF XML: {exc}") from exc

    root_el = tree.getroot()
    if _local(root_el.tag) != "REQ-IF":
        raise InspectionError(f"Expected REQ-IF root element, found {_local(root_el.tag)}")

    prefix = locator_prefix or f"reqif:{reqif_path.name}"

    # 1. Index SPEC-OBJECT-TYPE, ATTRIBUTE-DEFINITION-*, and SPEC-RELATION-TYPE by IDENTIFIER.
    spec_obj_types: dict[str, str] = {}
    attr_defs: dict[str, str] = {}
    rel_types: dict[str, str] = {}
    enum_values: dict[str, str] = {}

    for elem in root_el.iter():
        lname = _local(elem.tag)
        ident = elem.attrib.get("IDENTIFIER", "")
        if not ident:
            continue
        if lname == "SPEC-OBJECT-TYPE":
            spec_obj_types[ident] = elem.attrib.get("LONG-NAME", ident)
        elif lname.startswith("ATTRIBUTE-DEFINITION-"):
            attr_defs[ident] = elem.attrib.get("LONG-NAME", ident)
        elif lname == "SPEC-RELATION-TYPE":
            rel_types[ident] = elem.attrib.get("LONG-NAME", ident)
        elif lname == "ENUM-VALUE":
            enum_values[ident] = elem.attrib.get("LONG-NAME", ident)

    # 2. Extract SPEC-OBJECTS.
    objects: dict[str, dict[str, Any]] = {}
    ordered_oids: list[str] = []
    for elem in root_el.iter():
        if _local(elem.tag) != "SPEC-OBJECT":
            continue
        oid = elem.attrib.get("IDENTIFIER", "")
        if not oid:
            continue
        type_name = ""
        attrs: dict[str, str] = {}
        for child in elem:
            cl = _local(child.tag)
            if cl == "TYPE":
                for ref in child:
                    if _local(ref.tag) == "SPEC-OBJECT-TYPE-REF" and ref.text:
                        type_name = spec_obj_types.get(ref.text.strip(), ref.text.strip())
            elif cl == "VALUES":
                for val_el in child:
                    vtag = _local(val_el.tag)
                    attr_name = ""
                    for sub in val_el:
                        if _local(sub.tag) == "DEFINITION":
                            for dref in sub:
                                if dref.text:
                                    attr_name = attr_defs.get(dref.text.strip(), dref.text.strip())
                    if not attr_name:
                        continue
                    if vtag == "ATTRIBUTE-VALUE-XHTML":
                        the_val = next((s for s in val_el if _local(s.tag) == "THE-VALUE"), None)
                        attrs[attr_name] = _plain_text(the_val)
                    elif vtag == "ATTRIBUTE-VALUE-ENUMERATION":
                        vals_node = next((s for s in val_el if _local(s.tag) == "VALUES"), None)
                        picked = [
                            enum_values.get((r.text or "").strip(), (r.text or "").strip())
                            for r in (vals_node or [])
                            if r.text
                        ]
                        attrs[attr_name] = ", ".join(picked)
                    else:
                        attrs[attr_name] = val_el.attrib.get("THE-VALUE", "").strip()
        objects[oid] = {
            "oid": oid,
            "long_name": elem.attrib.get("LONG-NAME", "").strip(),
            "type_name": type_name,
            "attrs": attrs,
        }
        ordered_oids.append(oid)

    # 3. Extract SPEC-RELATIONS.
    relations: list[tuple[str, str, str]] = []  # (rel_type_name, source_oid, target_oid)
    for elem in root_el.iter():
        if _local(elem.tag) != "SPEC-RELATION":
            continue
        rtype = ""
        src_oid = ""
        tgt_oid = ""
        for child in elem:
            cl = _local(child.tag)
            if cl == "TYPE":
                for ref in child:
                    if ref.text:
                        rtype = rel_types.get(ref.text.strip(), ref.text.strip())
            elif cl == "SOURCE":
                for ref in child:
                    if ref.text:
                        src_oid = ref.text.strip()
            elif cl == "TARGET":
                for ref in child:
                    if ref.text:
                        tgt_oid = ref.text.strip()
        if src_oid and tgt_oid:
            relations.append((rtype, src_oid, tgt_oid))

    # 4. Start from existing_records (if merging) or an empty schema-valid container.
    if existing_records is not None:
        base_errors = evidence.schema_errors(existing_records, "records")
        if base_errors:
            raise InspectionError("Existing records file is invalid: " + "; ".join(base_errors))
        result: dict[str, Any] = json.loads(json.dumps(existing_records))
    else:
        result = {
            "schema_version": 1,
            "sources": [],
            "assumptions": [],
            "needs": [],
            "requirements": [],
            "decisions": [],
            "links": [],
        }

    existing_ids: set[str] = set()
    for group in ("sources", "assumptions", "needs", "requirements", "decisions", "links"):
        for row in result[group]:
            existing_ids.add(row["id"])

    # Pre-assign record IDs for all spec objects so relation targets resolve cleanly.
    oid_to_rec_id: dict[str, str] = {}
    oid_to_kind: dict[str, str] = {}

    def classify(obj: dict[str, Any]) -> str:
        tname = obj["type_name"]
        if tname == "SEH_Source":
            return "sources"
        if tname == "SEH_Assumption":
            return "assumptions"
        if tname == "SEH_Need":
            return "needs"
        if tname == "SEH_Requirement":
            return "requirements"
        if tname == "SEH_Decision":
            return "decisions"
        if tname == "SEH_ModelLink":
            return "links"
        lower = tname.casefold()
        if "need" in lower or "stakeholder" in lower:
            return "needs"
        if "assumption" in lower:
            return "assumptions"
        if "decision" in lower:
            return "decisions"
        if "source" in lower:
            return "sources"
        return "requirements"

    prefix_for_kind = {
        "sources": "SRC",
        "assumptions": "ASM",
        "needs": "NEED",
        "requirements": "REQ",
        "decisions": "DEC",
        "links": "LINK",
    }

    for oid in ordered_oids:
        obj = objects[oid]
        kind = classify(obj)
        oid_to_kind[oid] = kind
        attrs = obj["attrs"]
        raw_id = (
            attrs.get("ReqIF.ForeignID")
            or attrs.get("ForeignID")
            or attrs.get("ID")
            or obj["long_name"]
            or oid
        )
        oid_to_rec_id[oid] = _sanitize_id(raw_id, prefix_for_kind[kind])

    # Build relation lookup maps: source_rec_id -> targets by relation kind.
    rel_sources: dict[str, list[str]] = {}
    rel_needs: dict[str, list[str]] = {}
    rel_assumptions: dict[str, list[str]] = {}
    for rtype, src_oid, tgt_oid in relations:
        src_id = oid_to_rec_id.get(src_oid)
        tgt_id = oid_to_rec_id.get(tgt_oid)
        tgt_kind = oid_to_kind.get(tgt_oid)
        if not src_id or not tgt_id:
            continue
        if rtype == "SEH_DerivedFromSource" or tgt_kind == "sources":
            rel_sources.setdefault(src_id, [])
            if tgt_id not in rel_sources[src_id]:
                rel_sources[src_id].append(tgt_id)
        elif rtype == "SEH_DerivedFromNeed" or tgt_kind == "needs":
            rel_needs.setdefault(src_id, [])
            if tgt_id not in rel_needs[src_id]:
                rel_needs[src_id].append(tgt_id)
        elif rtype == "SEH_DependsOnAssumption" or tgt_kind == "assumptions":
            rel_assumptions.setdefault(src_id, [])
            if tgt_id not in rel_assumptions[src_id]:
                rel_assumptions[src_id].append(tgt_id)

    imported_counts: dict[str, int] = {
        "sources": 0,
        "assumptions": 0,
        "needs": 0,
        "requirements": 0,
        "decisions": 0,
        "links": 0,
    }
    skipped_ids: list[str] = []
    added_ids: set[str] = set()

    def ensure_source_for_external(rec_id: str, foreign_id: str, excerpt: str) -> str:
        sid = _sanitize_id(f"SRC-{rec_id}", "SRC")
        if sid not in existing_ids and sid not in added_ids:
            result["sources"].append(
                {
                    "id": sid,
                    "status": "draft",
                    "kind": "document",
                    "locator": f"{prefix}#{foreign_id}",
                    "excerpt": excerpt or f"Imported ReqIF item {foreign_id}",
                }
            )
            added_ids.add(sid)
            imported_counts["sources"] += 1
        return sid

    def ensure_need_for_external(rec_id: str, statement: str, source_ids: list[str]) -> str:
        nid = _sanitize_id(f"NEED-{rec_id}", "NEED")
        if nid not in existing_ids and nid not in added_ids:
            result["needs"].append(
                {
                    "id": nid,
                    "status": "draft",
                    "statement": f"Imported stakeholder need backing {rec_id}: {statement}",
                    "source_ids": list(source_ids),
                    "assumption_ids": [],
                }
            )
            added_ids.add(nid)
            imported_counts["needs"] += 1
        return nid

    # Process in dependency order: sources -> assumptions -> needs -> requirements -> decisions -> links
    order_rank = {"sources": 0, "assumptions": 1, "needs": 2, "requirements": 3, "decisions": 4, "links": 5}
    sorted_oids = sorted(ordered_oids, key=lambda o: (order_rank[oid_to_kind[o]], ordered_oids.index(o)))

    for oid in sorted_oids:
        obj = objects[oid]
        kind = oid_to_kind[oid]
        rec_id = oid_to_rec_id[oid]
        if rec_id in existing_ids or rec_id in added_ids:
            skipped_ids.append(rec_id)
            continue

        attrs = obj["attrs"]
        foreign_id = attrs.get("ReqIF.ForeignID") or attrs.get("ForeignID") or obj["long_name"] or oid
        text = (
            attrs.get("ReqIF.Text")
            or attrs.get("ReqIF.Description")
            or attrs.get("Text")
            or attrs.get("ReqIF.Name")
            or obj["long_name"]
            or f"Imported ReqIF object {foreign_id}"
        ).strip()
        if not text:
            text = f"Imported ReqIF object {foreign_id}"

        is_seh_native = obj["type_name"].startswith("SEH_")

        if kind == "sources":
            src_kind = attrs.get("SEH.Kind", "document")
            if src_kind not in ("user_statement", "model_context", "document"):
                src_kind = "document"
            locator = attrs.get("SEH.Locator") or f"{prefix}#{foreign_id}"
            result["sources"].append(
                {
                    "id": rec_id,
                    "status": "draft",
                    "kind": src_kind,
                    "locator": locator,
                    "excerpt": text,
                }
            )
        elif kind == "assumptions":
            s_ids = list(rel_sources.get(rec_id, []))
            if not is_seh_native and not s_ids:
                s_ids = [ensure_source_for_external(rec_id, foreign_id, text)]
            res_q = attrs.get("SEH.ResolutionQuestion") or f"Confirm imported assumption {foreign_id} with stakeholders."
            result["assumptions"].append(
                {
                    "id": rec_id,
                    "status": "draft",
                    "statement": text,
                    "source_ids": s_ids,
                    "resolution_question": res_q,
                }
            )
        elif kind == "needs":
            s_ids = list(rel_sources.get(rec_id, []))
            a_ids = list(rel_assumptions.get(rec_id, []))
            if not s_ids and not a_ids:
                s_ids = [ensure_source_for_external(rec_id, foreign_id, text)]
            result["needs"].append(
                {
                    "id": rec_id,
                    "status": "draft",
                    "statement": text,
                    "source_ids": s_ids,
                    "assumption_ids": a_ids,
                }
            )
        elif kind == "requirements":
            s_ids = list(rel_sources.get(rec_id, []))
            a_ids = list(rel_assumptions.get(rec_id, []))
            n_ids = list(rel_needs.get(rec_id, []))
            if not s_ids and not a_ids:
                s_ids = [ensure_source_for_external(rec_id, foreign_id, text)]
            if not n_ids:
                n_ids = [ensure_need_for_external(rec_id, text, s_ids or [ensure_source_for_external(rec_id, foreign_id, text)])]
            raw_criteria = (
                attrs.get("SEH.AcceptanceCriteria")
                or attrs.get("Acceptance Criteria")
                or attrs.get("Verification Criteria")
                or ""
            )
            criteria = _parse_json_list(raw_criteria)
            if not criteria:
                criteria = [f"TBD: review and define verifiable acceptance criteria for imported item {foreign_id}"]
            result["requirements"].append(
                {
                    "id": rec_id,
                    "status": "draft",
                    "statement": text,
                    "need_ids": n_ids,
                    "source_ids": s_ids,
                    "assumption_ids": a_ids,
                    "acceptance_criteria": criteria,
                }
            )
        elif kind == "decisions":
            s_ids = list(rel_sources.get(rec_id, []))
            a_ids = list(rel_assumptions.get(rec_id, []))
            alts = _parse_json_list(attrs.get("SEH.Alternatives", ""))
            if len(alts) < 2:
                alts = ["Option A (imported)", "Option B (to be defined)"]
            selected_raw = attrs.get("SEH.SelectedAlternative", "").strip()
            selected = selected_raw if selected_raw and selected_raw in alts else None
            rationale = attrs.get("SEH.Rationale") or f"Imported from ReqIF item {foreign_id}; pending review."
            result["decisions"].append(
                {
                    "id": rec_id,
                    "status": "draft",
                    "question": text,
                    "alternatives": alts,
                    "selected_alternative": selected,
                    "rationale": rationale,
                    "source_ids": s_ids,
                    "assumption_ids": a_ids,
                }
            )
        elif kind == "links":
            rec_ref = attrs.get("SEH.RecordID", "").strip()
            model_uuid = attrs.get("SEH.ModelUUID", "").strip()
            rel_name = attrs.get("SEH.Relation", "candidate_target").strip()
            if rel_name not in ("candidate_target", "placement", "allocated_to", "satisfied_by", "verified_by"):
                rel_name = "candidate_target"
            if not rec_ref or not model_uuid:
                skipped_ids.append(rec_id)
                continue
            result["links"].append(
                {
                    "id": rec_id,
                    "status": "draft",
                    "record_id": rec_ref,
                    "model_id": model_uuid,
                    "relation": rel_name,
                    "rationale": text,
                }
            )

        added_ids.add(rec_id)
        imported_counts[kind] += 1

    schema_errs = evidence.schema_errors(result, "records")
    if schema_errs:
        raise InspectionError("Imported ReqIF produced invalid SEH records: " + "; ".join(schema_errs))

    return {
        "passed": True,
        "records": result,
        "summary": {
            "source_file": str(reqif_path),
            "imported_counts": imported_counts,
            "skipped_ids": sorted(skipped_ids),
            "total_records": sum(
                len(result[k]) for k in ("sources", "assumptions", "needs", "requirements", "decisions", "links")
            ),
            "evidence_digest": evidence.digest(result),
            "governance_note": "All newly imported records are marked draft; human review is required before acceptance.",
        },
    }


def import_reqif(
    reqif_path: Path,
    output_path: Path,
    *,
    merge_into: Path | None = None,
    locator_prefix: str | None = None,
    overwrite: bool = False,
) -> dict[str, Any]:
    """Import a ReqIF 1.2 file into a SEH records JSON file atomically."""
    if output_path.exists() and not overwrite:
        raise InspectionError(f"Output file already exists: {output_path}")
    existing = json.loads(merge_into.read_text(encoding="utf-8-sig")) if merge_into else None
    parsed = parse_reqif(reqif_path, locator_prefix=locator_prefix, existing_records=existing)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=output_path.parent, prefix=".seh-reqif-") as tmp:
        staged = Path(tmp) / "records.json"
        staged.write_text(json.dumps(parsed["records"], indent=2, sort_keys=True) + "\n", encoding="utf-8")
        staged.replace(output_path)
    return {
        "passed": True,
        "output": str(output_path),
        **parsed["summary"],
    }
