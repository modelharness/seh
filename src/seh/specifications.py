"""Reproducible draft specifications and transparent preference calculations."""
from decimal import Decimal
import json

from . import evidence
from .inspection import InspectionError
from .lifecycle import load_state


def decimal(value):
    number = Decimal(str(value))
    if not number.is_finite():
        raise InspectionError("Analysis values must be finite")
    return number


def trade_study(study, records, context):
    errors = evidence.schema_errors(study, "trade-study")
    validation = evidence.validate_records(records, context)
    if errors or not validation["passed"]:
        raise InspectionError("; ".join(errors + validation["errors"]))
    decisions = {row["id"] for row in records["decisions"]}
    if study["decision_id"] not in decisions:
        raise InspectionError("Unknown decision ID")
    for identity in study["model_ids"]:
        if identity not in context["nodes"]:
            raise InspectionError("Unknown model UUID: " + identity)
    def index(rows):
        result = {row["id"]: row for row in rows}
        if len(result) != len(rows):
            raise InspectionError("Duplicate study ID")
        return result
    sources, criteria, alternatives = (index(study[key]) for key in ("sources", "criteria", "alternatives"))
    weights = {key: decimal(row["weight"]) for key, row in criteria.items()}
    if abs(sum(weights.values()) - Decimal(1)) > Decimal("1e-12"):
        raise InspectionError("Criterion weights must sum to 1")
    missing = []
    for criterion in criteria.values():
        if criterion["source_id"] not in sources:
            raise InspectionError("Unknown weight source")
    for alternative in alternatives.values():
        if set(alternative["scores"]) != set(criteria):
            raise InspectionError("Each alternative must score exactly the declared criteria")
        for key, cell in alternative["scores"].items():
            if cell["source_id"] not in sources:
                raise InspectionError("Unknown score source")
            if cell["value"] is None:
                missing.append(alternative["id"] + ":" + key)
            else:
                decimal(cell["value"])
    result = {"id": study["id"], "base_digest": context["base_digest"], "evidence_digest": evidence.digest(records),
              "study_digest": evidence.digest(study), "method": "Weighted sum of declared 0-100 preference scores; no physical performance prediction",
              "decision_id": study["decision_id"], "model_ids": study["model_ids"],
              "approved_for_decision": all(row["approved"] for row in criteria.values()) and all(row["accepted"] and row["kind"] != "assumption" for row in sources.values()) and all(row["status"] == "accepted" for key, rows in records.items() if key != "schema_version" for row in rows),
              "missing_scores": sorted(missing), "rankings": [], "sensitivity": [],
              "status": "incomplete" if missing else "calculated", "decision_updated": False}
    if missing:
        result["approved_for_decision"] = False
        return result
    result.update(weighted_ranking(weights,alternatives))
    return result


def weighted_ranking(weights, alternatives):
    """Rank complete preference matrices using Decimal weights and retain ties."""
    criteria = weights.keys()
    result = {"sensitivity": []}
    def rank(current):
        scored = [(sum(current[key] * decimal(row["scores"][key]["value"]) for key in criteria), identity) for identity, row in alternatives.items()]
        return [{"alternative_id": identity, "score": float(score)} for score, identity in sorted(scored, key=lambda item: (-item[0], item[1]))]
    def leaders(current):
        scores = {identity: sum(current[key] * decimal(row["scores"][key]["value"]) for key in criteria) for identity, row in alternatives.items()}
        best = max(scores.values())
        return sorted(identity for identity, value in scores.items() if value == best)
    result["rankings"] = rank(weights)
    result["leading_candidates"] = leaders(weights)
    if len(criteria) > 1:
        for key in criteria:
            others = [item for item in criteria if item != key]
            old_total = sum(weights[item] for item in others)
            for value in (Decimal(0), Decimal("0.25"), Decimal("0.5"), Decimal("0.75"), Decimal(1)):
                varied = {key: value}
                for item in others:
                    varied[item] = (1-value) * (weights[item]/old_total if old_total else Decimal(1)/len(others))
                result["sensitivity"].append({"criterion": key, "weight": float(value), "weights": {k: float(v) for k,v in varied.items()}, "leaders": leaders(varied), "rankings": rank(varied)})
    return result


def specification(root, records, workcopy=None, study=None):
    context = evidence.model_context(root, workcopy)
    validation = evidence.validate_records(records, context)
    if not validation["passed"]:
        raise InspectionError("; ".join(validation["errors"]))
    relations = []
    for node in context["nodes"].values():
        if node["type"].endswith((":ComponentFunctionalAllocation", ":FunctionalExchange", ":ComponentExchange", ":FunctionRealization", ":ComponentRealization")):
            relations.append({"element": node, "references": [edge for edge in context["edges"] if edge["source"] == node["id"] and edge["relation"] != "contains"]})
    application = None
    if workcopy:
        folder, state, actual = load_state(root, workcopy, strict=False)
        path = folder / "application.json"
        if path.exists():
            receipt = json.loads(path.read_text())
            application = {"proposal_id": receipt["proposal_id"], "traceability": receipt["traceability"],
                           "receipt_matches_current_files": state["hashes"] == actual}
    result = {"schema_version": 1, "status": "draft_not_an_accepted_baseline", "base_digest": context["base_digest"],
              "evidence_digest": evidence.digest(records), "workcopy": workcopy,
              "native_capella_validation": "not_run", "records": records,
              "nodes": context["nodes"], "allocations_and_interfaces": sorted(relations, key=lambda item: item["element"]["id"]),
              "unresolved_model_references": context["unresolved_references"], "application": application,
              "trade_study": trade_study(study, records, context) if study else None,
              "pending_records": validation["review_pending"]}
    return result


def markdown(report):
    def text(value):
        return str(value).replace("|", r"\|").replace("\n", " ")
    lines = ["# Engineering specification", "", "Status: DRAFT — not an accepted engineering baseline.", "",
             "Model revision (resource-hash digest): `" + report["base_digest"] + "`", "",
             "Evidence digest: `" + report["evidence_digest"] + "`", "",
             "Native Capella validation: not run. Requirement satisfaction and completeness are not established.", ""]
    records = report["records"]
    for group in ("sources", "needs", "requirements", "assumptions", "decisions"):
        lines += ["## " + group.title(), ""]
        for row in records[group]:
            lines.append("### " + row["id"] + " (" + row["status"] + ")")
            lines += ["", row.get("statement", row.get("question", row.get("excerpt", ""))), ""]
            for field in ("locator", "source_ids", "need_ids", "assumption_ids", "resolution_question", "selected_alternative", "rationale"):
                if field in row:
                    lines.append("- " + field + ": " + text(row[field]))
            for criterion in row.get("acceptance_criteria", []):
                lines.append("- Verification criterion (not yet verified): " + criterion)
            for alternative in row.get("alternatives", []):
                lines.append("- Alternative: " + alternative)
            lines.append("")
    lines += ["## Explicit traceability", ""]
    for link in records["links"]:
        node = report["nodes"][link["model_id"]]
        lines.append(f"- {link['id']} ({link['status']}): {link['record_id']} -> {link['relation']} -> {node['name']} [{node['id']}]. {link['rationale']}")
    if report["application"]:
        lines += ["", "Applied proposal: " + report["application"]["proposal_id"], ""]
        for link in report["application"]["traceability"]:
            lines.append(f"- Proposed application link: {link['requirement_id']} -> {link['operation_id']} -> {link['model_id']}. No satisfaction claim.")
    lines += ["", "## Allocations, interfaces and realizations in the current model", "", "Serialized relationships, not verification of correct allocation or interface compatibility.", "", "| Type | Name | UUID | Explicit references |", "|---|---|---|---|"]
    for row in report["allocations_and_interfaces"]:
        node = row["element"]
        refs = "; ".join(edge["relation"] + " -> " + edge["target"] for edge in row["references"])
        lines.append("| " + " | ".join(text(value) for value in (node["type"].split(":")[-1], node["name"], node["id"], refs)) + " |")
    if report["trade_study"]:
        trade = report["trade_study"]
        lines += ["", "## Trade study " + trade["id"], "", trade["method"], "", "Approved inputs/criteria: " + str(trade["approved_for_decision"]), ""]
        for row in trade["rankings"]:
            lines.append(f"- {row['alternative_id']}: {row['score']}")
        lines += ["", "Sensitivity results and input provenance are in specification.json and trade-inputs.json. The calculation does not override the recorded architecture decision."]
    lines += ["", "## Unresolved items", "", "- Draft records: " + ", ".join(report["pending_records"]), "- Resolve the recorded assumptions and confirm requirement acceptance criteria.", "- Review function placement, allocations, exchanges and diagram content.", "- Run native Capella validation and record human acceptance.", ""]
    return "\n".join(lines)


def generate(root, records, output, workcopy=None, study=None):
    output = output.resolve()
    allowed = (root / "reports").resolve()
    if not output.is_relative_to(allowed) or output == allowed:
        raise InspectionError("Specification output must be below reports/")
    report = specification(root, records, workcopy, study)
    output.mkdir(parents=True, exist_ok=False)
    (output / "specification.json").write_text(json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    (output / "specification.md").write_text(markdown(report), encoding="utf-8")
    if study:
        (output / "trade-inputs.json").write_text(json.dumps(study, indent=2, sort_keys=True)+"\n", encoding="utf-8")
    return {"status": report["status"], "base_digest": report["base_digest"], "output": output.relative_to(root).as_posix(),
            "pending_records": report["pending_records"], "trade_study": report["trade_study"]}
