"""Repeatable engineering runs and append-only human review attestations."""
from datetime import datetime, timezone
from importlib.metadata import version
import json
from pathlib import Path
import re
from uuid import uuid4

from . import changes, evidence, native as validation
from .inspection import InspectionError, hashes, inside
from .lifecycle import directory, load_state


def now():
    return datetime.now(timezone.utc).isoformat()


def store(path, value):
    """Serialize JSON completely in memory, stage to a temp file, and publish atomically.

    Never leaves a 0-byte or partially written file if JSON serialization fails.
    """
    if path.exists():
        raise FileExistsError(f"Refusing to overwrite existing audit file: {path}")
    payload = json.dumps(value, indent=2, sort_keys=True) + "\n"
    tmp = path.parent / f".{path.name}.{uuid4().hex[:8]}.tmp"
    try:
        with tmp.open("x", encoding="utf-8") as stream:
            stream.write(payload)
        tmp.rename(path)
    except Exception:
        if tmp.exists():
            tmp.unlink()
        raise


def run_folder(root, name):
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}", name):
        raise InspectionError("Invalid run name")
    return inside(root, "runs/" + name)


def run(root, name, request, records, proposal, destination=None, workcopy=None,
        allow_draft=False, provider=None, model=None, capella=None, *, open_session=False, decision_packet=None, deployment_packet=None):
    if open_session and not capella:
        raise InspectionError("--open-session requires --capella")
    if capella and not destination:
        raise InspectionError("Native comparison requires an experimental destination")
    folder = run_folder(root, name)
    folder.mkdir(parents=True, exist_ok=False)
    inputs = folder / "inputs"
    inputs.mkdir()
    store(inputs / "evidence.json", records)
    store(inputs / "proposal.json", proposal)
    if deployment_packet is not None:
        store(inputs / "deployment.json", deployment_packet)
    if decision_packet is not None:
        store(inputs / "decision.json", decision_packet)
    store(inputs / "request.json", {"text": request, "provider": provider, "model": model})
    steps = []
    record = {"schema_version": 1, "run_id": name, "started_at": now(),
              "request": request, "ai": {"provider": provider, "model": model,
              "provenance": "caller-reported; null means unavailable"},
              "tool_versions": {"seh": version("seh"), "capellambse": version("capellambse")},
              "workcopy": workcopy, "destination": destination,
              "proposal_digest": evidence.digest(proposal), "evidence_digest": evidence.digest(records),
              "steps": steps, "human_review": "pending", "native_validation": "not_run"}

    def step(tool, action):
        try:
            result = action()
            failed = result.get("passed") is False
            entry = {"tool": tool, "status": "failed" if failed else "passed", "result": result}
        except Exception as error:
            entry = {"tool": tool, "status": "failed", "error_type": type(error).__name__, "error": str(error)}
        steps.append(entry)
        if entry["status"] == "failed":
            raise InspectionError("Workflow stopped at " + tool)
        return entry["result"]

    try:
        from .backends import load_federated_bundle, verify_frozen_bundle, verify_proposal_federation
        from .ir import compute_analysis_digest

        context = step("model_context", lambda: evidence.model_context(root, workcopy))
        record["input_revision"] = context["base_digest"]
        frozen_bundle = load_federated_bundle(root, workcopy=workcopy, records=records)
        record["federation_digest"] = frozen_bundle.federation_digest
        record["root_only_scope"] = bool(proposal.get("root_only_scope") is True)
        record["input_digests"] = {
            "model_digest": context["base_digest"],
            "federation_digest": frozen_bundle.federation_digest,
            "evidence_digest": record["evidence_digest"],
            "proposal_digest": record["proposal_digest"],
            "subsystems": frozen_bundle.subsystem_digests(),
        }
        record["analysis_digest"] = compute_analysis_digest(
            federation_digest=frozen_bundle.federation_digest,
            evidence_digest=record["evidence_digest"],
            tool_versions=record["tool_versions"],
        )
        fed_check = verify_proposal_federation(
            root, proposal, workcopy=workcopy, records=records, bundle=frozen_bundle
        )
        if not fed_check["passed"] or frozen_bundle.config.subsystems or proposal.get("federation_digest"):
            step("verify_federation_digest", lambda: fed_check)

        step("validate_records", lambda: evidence.validate_records(records, context))
        is_diagram = proposal.get("kind") == "diagram_set"
        if is_diagram:
            from . import diagrams
            step("validate_diagrams", lambda: diagrams.validate(proposal, records, context))
        else:
            step("validate_proposal", lambda: evidence.validate_proposal(proposal, records, context))
        for identity in proposal["affected_ids"]:
            step("impact:" + identity, lambda identity=identity: evidence.impact(context, identity, 2))
        if destination:
            # INT-01 / R2: Re-verify frozen federation inputs before mutating/publishing!
            pre_check = verify_frozen_bundle(root, frozen_bundle, workcopy=workcopy, records=records)
            if not pre_check["passed"]:
                step("verify_frozen_inputs", lambda: pre_check)
            if is_diagram:
                step("apply_diagrams", lambda: diagrams.apply(
                    root, records, proposal, destination, workcopy, allow_draft, capella, name, open_session=open_session))
            else:
                step("apply_change", lambda: changes.apply_change(root, records, proposal, destination, workcopy, allow_draft))
            post_check = verify_frozen_bundle(root, frozen_bundle, workcopy=workcopy, records=records)
            if not post_check["passed"]:
                step("verify_frozen_inputs_post", lambda: post_check)
            published = json.loads((directory(root, destination) / "application.json").read_text())
            record["application_digest"] = evidence.digest(published)
            cand_bundle = load_federated_bundle(root, workcopy=destination, records=records)
            record["candidate_federation_digest"] = cand_bundle.federation_digest
            if capella:
                record["native_validation"] = "execution_failed"
                def compare_output():
                    result = validation.generate(root, Path("reports/native-validation") / name,
                                                 workcopy=destination, capella=capella, open_session=open_session)
                    _, _, checked = load_state(root, destination)
                    if (result["before_digest"] != record["input_revision"]
                            or result["after_digest"] != evidence.digest(checked)):
                        raise InspectionError("Native revisions differ from workflow input or output")
                    record["native_validation"] = result["status"]
                    record["native_report"] = result["output"]
                    record["native_report_sha256"] = validation.sha((root / result["output"]).read_bytes())
                    return result
                step("native_compare", compare_output)
        record["passed"] = True
        record["status"] = "experiment_applied" if destination else "proposal_ready"
    except InspectionError as error:
        record["passed"] = False
        record["status"] = "failed"
        record["error"] = str(error)
    record["finished_at"] = now()
    record["input_files"] = hashes(inputs)
    store(folder / "run.json", record)
    explanation = explain(record, records)
    (folder / "explanation.md").write_text(explanation, encoding="utf-8")
    from . import provenance
    provenance.append_entry(root, event_type="run", run_id=name, payload_path=folder / "run.json")
    return record


def explain(record, records):
    lines = ["# Engineering run " + record["run_id"], "", record["request"], "",
             "Tool outcome: " + record["status"] + ". Human review: pending. Native Capella validation: " + record["native_validation"].replace("_"," ") + ".", "",
             "## Evidence", ""]
    for choice in records.get("decisions", []):
        lines.append(f"- {choice['id']} ({choice['status']}) — {choice['selected_alternative']} · {choice['rationale']}")
    for requirement in records.get("requirements", []):
        lines.append(f"- {requirement['id']} ({requirement['status']}): {requirement['statement']}")
    for need in records.get("needs", []):
        lines.append(f"- {need['id']} ({need['status']}): {need['statement']}; sources: {', '.join(need['source_ids'])}; assumptions: {', '.join(need['assumption_ids'])}")
    for source in records.get("sources", []):
        lines.append(f"- {source['id']}: {source['locator']} — {source['excerpt']}")
    for assumption in records.get("assumptions", []):
        lines.append(f"- {assumption['id']} ({assumption['status']}): {assumption['statement']}")
    lines += ["", "## Tool outcomes", ""]
    for step in record["steps"]:
        lines.append("- " + step["tool"] + ": " + step["status"])
        if step["tool"] == "native_compare" and "result" in step:
            result = step["result"]
            lines.append(f"  - {result['added']['Error']} new errors and {result['added']['Warning']} new warnings. See {result['output']}.")
        if "error" in step:
            lines.append("  - " + step["error"])
        for item in step.get("result", {}).get("outcomes", []):
            if item["action"] == "split_leaf":
                lines.append(f"  - Split {item['old_name']} [{item['id']}]. Retained the parent and its realizations.")
                for side, field in (("first","name"), ("second","second_name")):
                    lines.append(f"    - {item[field]} [{item[side+'_id']}] allocated to {item['owner_id']}. Ports — "
                                 + (", ".join(item[side+"_ports"]) or "none"))
                continue
            lines.append("  - " + item["action"] + ": " + item.get("name", item.get("function_id", "")) + " [" + item.get("id", item.get("function_id", "")) + "]")
    lines += ["", "## Pending engineering review", "",
              "Review draft needs, assumptions, selected alternatives, placement, allocations, exchanges and verification criteria. Structural graph candidates do not establish behavioral impact or requirement satisfaction. The generated explanation reports tool evidence only.", ""]
    return "\n".join(lines)


def read_run(root, name):
    folder = run_folder(root, name)
    record = json.loads((folder / "run.json").read_text())
    if hashes(folder / "inputs") != record["input_files"]:
        raise InspectionError("Run input artifacts have changed")
    return folder, record


def review(root, name, reviewer, outcome, rationale, native_report=None, *, sign_key=None):
    if not reviewer.strip() or not rationale.strip():
        raise InspectionError("Reviewer and rationale are required")
    if outcome not in ("approved_experiment", "changes_requested", "rejected", "accepted_baseline"):
        raise InspectionError("Unknown review outcome")
    folder, record = read_run(root, name)
    if not record["passed"] and outcome in ("approved_experiment", "accepted_baseline"):
        raise InspectionError("A failed run cannot be approved")
    native = None
    if native_report:
        report_path = inside(root, native_report)
        native = {"path": report_path.relative_to(root).as_posix(),
                  "sha256": __import__("hashlib").sha256(report_path.read_bytes()).hexdigest(),
                  "status": "supplied_unverified"}
    if outcome == "accepted_baseline":
        records = json.loads((folder / "inputs/evidence.json").read_text())
        if not record.get("destination") or native is None:
            raise InspectionError("Baseline acceptance requires an applied output and native validation evidence")
        if any(row["status"] != "accepted" for key, rows in records.items() if key != "schema_version" for row in rows):
            raise InspectionError("Baseline acceptance requires accepted evidence records; this run contains drafts or rejected evidence")
    if native_report and report_path.suffix.lower() == ".json":
        document = json.loads(report_path.read_bytes())
        if document.get("kind") == "native_comparison":
            if not record.get("destination"):
                raise InspectionError("Native comparison needs an applied run")
            _, _, actual = load_state(root, record["destination"])
            validation.verify_report(report_path, document, record["input_revision"], evidence.digest(actual))
            native["status"] = document["status"]
    if outcome == "accepted_baseline" and native["status"] != "no_errors":
        raise InspectionError("Baseline acceptance requires a current native comparison without errors or disabled rules")
    if record.get("destination") and outcome in ("approved_experiment", "accepted_baseline"):
        output = directory(root, record["destination"])
        load_state(root, record["destination"])
        receipt = json.loads((output / "application.json").read_text())
        if evidence.digest(receipt) != record["application_digest"]:
            raise InspectionError("Applied output receipt differs from run")
    reviews = folder / "reviews"
    reviews.mkdir(exist_ok=True)
    event = {"schema_version": 1, "review_id": str(uuid4()), "run_id": name,
             "record_digest": evidence.digest(record), "reviewer": reviewer,
             "outcome": outcome, "rationale": rationale, "created_at": now(),
             "native_validation": native, "provenance": "Human attestation supplied by CLI caller; not authenticated by SEH"}
    review_path = reviews / (event["review_id"] + ".json")
    store(review_path, event)
    from . import provenance
    sig_info = None
    sig_path = None
    if sign_key is not None:
        sig_info = provenance.sign_file(review_path, Path(sign_key))
        sig_path = Path(sig_info["signature_path"])
    provenance.append_entry(root, event_type="review", run_id=name, payload_path=review_path, signature_path=sig_path)
    if sig_info is not None:
        return {**event, "signature": sig_info}
    return event


def show(root, name):
    folder, record = read_run(root, name)
    reviews = sorted((json.loads(path.read_text()) for path in (folder / "reviews").glob("*.json")), key=lambda item: (item["created_at"], item["review_id"]))
    if any(item["record_digest"] != evidence.digest(record) for item in reviews):
        raise InspectionError("Run record differs from the reviewed version")
    return {"run": record, "reviews": reviews, "latest_review": reviews[-1] if reviews else None}
