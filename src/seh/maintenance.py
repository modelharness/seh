"""Saved-model audit, explicit proposal rebasing, and automated M6 exercise."""
import copy
import json
import re
from urllib.parse import unquote

import capellambse

from . import evidence, changes
from .inspection import InspectionError, hashes
from .lifecycle import load_state, snapshot, compare, differences, publish, library_warnings, write_json


def audit(root, name, records, proposal=None):
    folder, state, actual = load_state(root, name, strict=False)
    previous = json.loads((folder / "snapshot.json").read_text())
    current = snapshot(folder / "project")
    context = evidence.model_context(root, name)
    renamed = []
    removed = []
    for key, old in previous["semantic"].items():
        identity = old["attributes"].get("id")
        if not identity:
            continue
        if key not in current["semantic"]:
            removed.append(identity)
        else:
            new_name = current["semantic"][key]["attributes"].get("name", "")
            old_name = old["attributes"].get("name", "")
            if new_name != old_name:
                renamed.append({"id": identity, "before": old_name, "after": new_name})
    diagram_references = []
    for key, record in current["representation"].items():
        for attribute, value in record["attributes"].items():
            if attribute not in ("href", "target", "semanticElements"):
                continue
            for token in value.split():
                if not re.fullmatch(r"[^#\s]+\.(?:capella|capellafragment)#[A-Za-z0-9_-]+", token):
                    continue
                location, identity = token.rsplit("#", 1)
                diagram_references.append({"representation": key, "attribute": attribute, "model_id": identity,
                                           "resource": unquote(location), "resolved": identity in context["nodes"]})
    validation = evidence.validate_records(records, context)
    links = [{**link, "target_exists": link["model_id"] in context["nodes"],
              "renamed": any(item["id"] == link["model_id"] for item in renamed)} for link in records.get("links", [])]
    if hashes(folder / "project") != actual:
        raise InspectionError("Model changed during maintenance audit")
    return {"name": name, "base_digest": evidence.digest(actual),
            "recorded_base_digest": evidence.digest(state["hashes"]),
            "files": differences(state["hashes"], actual), "model": compare(previous, current),
            "renamed": renamed, "removed_ids": sorted(removed), "traceability": links,
            "evidence_validation": validation,
            "proposal_validation": evidence.validate_proposal(proposal, records, context) if proposal else None,
            "diagram_references": diagram_references,
            "dangling_diagram_references": [item for item in diagram_references if not item["resolved"]],
            "native_capella_validation": "not_run",
            "scope": "Saved files only; no inference of human authorship or native validity"}


def rebase(root, name, records, proposal, new_id):
    if new_id == proposal["id"]:
        raise InspectionError("A rebased proposal requires a new ID")
    # Validate the original structure/evidence before changing only its revision.
    context = evidence.model_context(root, name)
    old_context = dict(context, base_digest=proposal.get("base_digest"))
    result = evidence.validate_proposal(proposal, records, old_context)
    if not result["passed"]:
        raise InspectionError("; ".join(result["errors"]))
    rebased = copy.deepcopy(proposal)
    rebased["id"] = new_id
    rebased["base_digest"] = context["base_digest"]
    rebased["rationale"] += " Rebased from " + proposal["id"] + "; review saved model changes before application."
    result = evidence.validate_proposal(rebased, records, context)
    if not result["passed"]:
        raise InspectionError("; ".join(result["errors"]))
    return rebased


def exercise(root, source_name, destination_prefix, records):
    source, state, actual = load_state(root, source_name)
    edited_name = destination_prefix + "-edited"
    final_name = destination_prefix + "-result"
    publish(root, edited_name, source / "project", state["entrypoint"], actual, "automated-maintenance-fixture:" + source_name)
    edited, _, _ = load_state(root, edited_name)
    target = "faf3223f-3f47-4ad6-9c58-353b34e1a30f"
    original_context = evidence.model_context(root, edited_name)
    proposal = evidence.propose(records, original_context, "REQ-001", target,
                                "Report Passenger Playback Errors", "Experimental error-feedback decomposition; thresholds and allocation pending review.", "PROP-M6-BEFORE")
    with library_warnings():
        model = capellambse.MelodyModel(edited / "project" / state["entrypoint"])
        function = model.by_uuid(target)
        function.name += " (M6 exercise)"
        function.description = "Automated M6 fixture: simulate a saved engineer documentation edit; not a human-authored change."
        diagram = model.diagrams[0]
        diagram_name = diagram.name + " (M6 exercise)"
        diagram.name = diagram_name
        diagram_id = diagram.uuid
        # A scratch leaf and sidecar link exercise deletion without damaging existing architecture.
        scratch = function.functions.create(name="M6 disposable trace target")
        scratch_id = scratch.uuid
        model.save()
        scratch_index = next(i for i, item in enumerate(function.functions) if item.uuid == scratch_id)
        del function.functions[scratch_index]
        model.save()
    deleted_records = copy.deepcopy(records)
    deleted_records["links"].append({"id": "LINK-M6-DELETED", "status": "draft", "record_id": "REQ-001",
                                    "model_id": scratch_id, "relation": "candidate_target", "rationale": "Automated deleted-target test"})
    deleted_audit = audit(root, edited_name, deleted_records)
    before_audit = audit(root, edited_name, records, proposal)
    if before_audit["proposal_validation"]["passed"]:
        raise InspectionError("Exercise expected stale proposal rejection")
    rebased = rebase(root, edited_name, records, proposal, "PROP-M6-REBASED")
    changes.apply_change(root, records, rebased, final_name, edited_name, True)
    final, _, _ = load_state(root, final_name)
    with library_warnings():
        model = capellambse.MelodyModel(final / "project" / state["entrypoint"])
        if model.by_uuid(target).name != before_audit["renamed"][0]["after"] or model.diagrams.by_uuid(diagram_id).name != diagram_name:
            raise InspectionError("Exercise edits were not preserved")
    if hashes(source / "project") != actual:
        raise InspectionError("Source changed during exercise")
    report = {"exercise": "automated_only", "passed": True, "source": source_name,
              "edited": edited_name, "result": final_name, "stale_proposal_rejected": True,
              "deleted_trace_target_detected": not deleted_audit["evidence_validation"]["passed"],
              "rename_uuid_preserved": True, "diagram_metadata_preserved": True,
              "source_unchanged": True, "native_capella_validation": "not_run", "human_manual_acceptance": "pending"}
    write_json(final / "maintenance-exercise.json", report)
    write_json(final / "maintenance-audit.json", before_audit)
    write_json(final / "deleted-target-audit.json", deleted_audit)
    return report
