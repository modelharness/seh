"""Revision-bound test evidence for individual requirement acceptance criteria."""
from collections import Counter
from datetime import datetime
import hashlib
import json
from pathlib import Path
import tempfile

from . import evidence, guided, workflow
from .inspection import inside, InspectionError


def criteria(records):
    return {evidence.digest([r["id"], text]): dict(requirement_id=r["id"], criterion=text,
            need_ids=r["need_ids"], source_ids=r["source_ids"])
            for r in records["requirements"] if r["status"] != "rejected"
            for text in r["acceptance_criteria"]}


def read_result(root, path, context, records, inputs):
    path = inside(root, path)
    blob = path.read_bytes()
    result = json.loads(blob)
    if result.get("kind") != "criterion_result" or result.get("schema_version") != 1:
        raise InspectionError("Expected an SEH criterion_result")
    if result.get("model_digest") != context["base_digest"] or result.get("evidence_digest") != evidence.digest(records):
        raise InspectionError("Stale model or evidence revision for " + str(path))
    criterion = criteria(records).get(result.get("criterion_id"))
    if not criterion or result.get("requirement_ids") != [criterion["requirement_id"]]:
        raise InspectionError("Unknown criterion or wrong requirement binding")
    if result.get("status") not in ("passed","failed","blocked","inconclusive"):
        raise InspectionError("Unsupported test status")
    for field in ("test_id", "method", "observed", "executed_at", "artifact"):
        if not isinstance(result.get(field), str) or not result[field].strip():
            raise InspectionError("Missing test result field " + field)
    if datetime.fromisoformat(result["executed_at"]).tzinfo is None:
        raise InspectionError("Test time requires a timezone")
    if result.get("scenario_id") is not None:
        node = context["nodes"].get(result["scenario_id"])
        if not node or node["type"].split(":")[-1] != "Scenario":
            raise InspectionError("Unknown or wrong-kind scenario UUID")
    raw_path = inside(root, result["artifact"])
    raw = raw_path.read_bytes()
    if not raw or raw_path == path or hashlib.sha256(raw).hexdigest() != result.get("artifact_sha256"):
        raise InspectionError("Missing or modified test artifact")
    inputs[path], inputs[raw_path] = blob, raw
    return {**result, "review_status":"unreviewed", "path":path.relative_to(root).as_posix(),
            "sha256":hashlib.sha256(blob).hexdigest()}


def record(root, args):
    context = evidence.model_context(root, args.workcopy)
    records = guided.read_records(root, args.records, args.workcopy)
    guided.checked(records, context)
    artifact = inside(root, args.artifact)
    result = dict(schema_version=1, kind="criterion_result", test_id=args.test_id, method=args.method,
                  requirement_ids=[args.requirement], criterion_id=args.criterion_id, status=args.status,
                  artifact=artifact.relative_to(root).as_posix(), artifact_sha256=hashlib.sha256(artifact.read_bytes()).hexdigest(),
                  observed=args.observed, executed_at=args.executed_at, scenario_id=args.scenario,
                  model_digest=args.model_digest, evidence_digest=args.evidence_digest)
    output = inside(root, args.output)
    if root / "verification" not in output.parents or output.suffix != ".json":
        raise InspectionError("Choose a new verification/<file>.json")
    output.parent.mkdir(exist_ok=True, parents=True)
    with tempfile.TemporaryDirectory(dir=output.parent) as temp:
        staged = Path(temp) / "result.json"
        workflow.store(staged, result)
        read_result(root, staged, context, records, {})
        workflow.store(output, result)
    return dict(output=output.relative_to(root).as_posix(), **result)


def matrix(records, results):
    entries = {uid: dict(criterion_id=uid, **row, results=[]) for uid, row in criteria(records).items()}
    seen = set()
    for result in results:
        key = (result["criterion_id"], result["test_id"], result["executed_at"])
        if key in seen:
            raise InspectionError("Duplicate test execution for criterion")
        seen.add(key)
        entries[result["criterion_id"]]["results"].append(result)
    def status(values):
        return next((s for s in ("failed", "blocked", "inconclusive", "not_run") if s in values),
                    "passed" if values else "not_run")
    by_requirement = {}
    for row in entries.values():
        row["status"] = status([r["status"] for r in row["results"]])
        by_requirement.setdefault(row["requirement_id"], []).append(row["status"])
    summary = {rid:status(values) for rid,values in by_requirement.items()}
    return dict(criteria=list(entries.values()), requirements=summary, counts=dict(Counter(summary.values())),
                status=status(list(summary.values())), basis="Supplied test results only. Engineering review pending.")
