"""Freeze inputs once, render both reports, verify preservation, publish atomically."""
import csv
import hashlib
from importlib.resources import files
import json
from pathlib import Path
import shutil
import tempfile
import traceback
from uuid import uuid4

from jsonschema import Draft202012Validator

from .. import evidence
from .. import verification as tests
from ..inspection import InspectionError, hashes, inside
from ..lifecycle import load_state
from . import content, data, render


def write_json(path, value):
    path.write_text(json.dumps(value, indent=2, sort_keys=True, ensure_ascii=False) + "\n", encoding="utf-8")


def validate_profile(profile):
    schema = json.loads(files("seh").joinpath("schemas", "report-profile.schema.json").read_text())
    errors = sorted(Draft202012Validator(schema).iter_errors(profile), key=lambda e: str(e.path))
    if errors:
        raise InspectionError("Invalid reporting profile: " + "; ".join(str(e.message) for e in errors))


def check_unchanged(project, original_hashes, inputs):
    if hashes(project) != original_hashes:
        raise InspectionError("Model changed during report generation; output not published")
    for path, value in inputs.items():
        if not path.is_file() or path.read_bytes() != value:
            raise InspectionError("Reporting input changed during generation: " + str(path))


def generate(root, profile_path, output, workcopy=None, records_path=None, formats=None):
    root = root.resolve()
    output = output.resolve()
    allowed = (root / "reports").resolve()
    if not output.is_relative_to(allowed) or output == allowed:
        raise InspectionError("Report output must be a new directory below reports/")
    if output.exists():
        raise InspectionError("Report output already exists; previous reports are never overwritten")
    try:
        return _generate(root, profile_path, output, workcopy, records_path, formats)
    except Exception as error:
        failures = allowed / "report-failures"
        failures.mkdir(parents=True, exist_ok=True)
        log = failures / (str(uuid4()) + ".json")
        write_json(
            log,
            dict(
                status="failed_not_published",
                requested_output=str(output),
                error=str(error),
                error_type=type(error).__name__,
                traceback=traceback.format_exc(),
            ),
        )
        raise InspectionError(str(error) + "; diagnostics: " + str(log)) from error


def _generate(root, profile_path, output, workcopy, records_path, formats):
    profile_path = inside(root, str(profile_path))
    profile_bytes = profile_path.read_bytes()
    profile = json.loads(profile_bytes.decode("utf-8-sig"))
    validate_profile(profile)
    selected = workcopy or profile["workcopy"]
    records_path = inside(root, str(records_path or profile["records"]))
    records_bytes = records_path.read_bytes()
    records = json.loads(records_bytes.decode("utf-8-sig"))
    requested = list(dict.fromkeys(formats or profile["formats"]))
    if not requested or set(requested) - {"md", "json", "docx", "pdf"}:
        raise InspectionError("Formats must be a nonempty selection of md,json,docx,pdf")
    tools, versions = render.preflight(profile, requested)
    source, state, original_hashes = load_state(root, selected, strict=False)
    project = source / "project"
    inputs = {profile_path: profile_bytes, records_path: records_bytes}
    for path in (root / "config/model.toml", source / "state.json"):
        inputs[path] = path.read_bytes()
    # Freeze local documentary sources as well as the structured evidence.
    for row in records["sources"]:
        locator = row["locator"]
        if "://" not in locator:
            try:
                candidate = inside(root, locator)
            except (InspectionError, OSError, ValueError):
                if row["kind"] == "document":
                    raise InspectionError("Invalid local document source: " + locator)
                continue
            if candidate.is_file():
                inputs[candidate] = candidate.read_bytes()
            elif row["kind"] == "document":
                raise InspectionError("Missing local document source: " + locator)
    verification = []
    criterion_refs = []
    for ref in profile.get("verification_evidence", []):
        if ref["kind"] == "criterion_result":
            criterion_refs.append(ref)
            continue
        path = inside(root, ref["path"])
        blob = path.read_bytes()
        inputs[path] = blob
        artifact = json.loads(blob.decode("utf-8-sig"))
        if artifact.get("model_digest", artifact.get("base_digest")) != evidence.digest(original_hashes):
            raise InspectionError("Stale or unbound verification evidence: " + ref["path"])
        if artifact.get("kind") != ref["kind"] or artifact.get("status") not in ("passed", "failed", "not_run", "planned"):
            raise InspectionError("Verification evidence kind/status is inconsistent: " + ref["path"])
        if set(ref["requirement_ids"]) - {r["id"] for r in records["requirements"]}:
            raise InspectionError("Unknown verification requirement ID")
        if "requirement_ids" in artifact and set(ref["requirement_ids"]) - set(artifact["requirement_ids"]):
            raise InspectionError("Verification evidence requirement references disagree: " + ref["path"])
        verification.append(
            dict(
                **ref,
                status=artifact["status"],
                review_status=artifact.get("review_status", "unreviewed"),
                sha256=hashlib.sha256(blob).hexdigest(),
            )
        )
    if criterion_refs:
        current = evidence.model_context(root, selected)
        if current["base_digest"] != evidence.digest(original_hashes):
            raise InspectionError("Model changed while binding test results")
        for ref in criterion_refs:
            result = tests.read_result(root, ref["path"], current, records, inputs)
            if result["requirement_ids"] != ref["requirement_ids"]:
                raise InspectionError("Test result requirement references disagree")
            verification.append(result)
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".seh-report-", dir=output.parent) as temporary:
        stage = Path(temporary) / "bundle"
        stage.mkdir()
        frozen = Path(temporary) / "snapshot"
        copied = frozen / "work" / "input" / "project"
        shutil.copytree(project, copied)
        if hashes(copied) != original_hashes:
            raise InspectionError("Model changed while freezing report inputs")
        (frozen / "config").mkdir(parents=True)
        (frozen / "config/model.toml").write_text('[workspace]\nwork_directory="work"\n', encoding="utf-8")
        write_json(copied.parent / "state.json", dict(entrypoint=state["entrypoint"], hashes=original_hashes))
        context = evidence.model_context(frozen, "input")
        if context["unresolved_references"]:
            raise InspectionError("Broken native references prevent report generation: " + str(context["unresolved_references"]))
        frozen_inputs = stage / "inputs"
        frozen_inputs.mkdir()
        input_manifest = []
        for path, blob in sorted(inputs.items(), key=lambda item: str(item[0])):
            relative = path.relative_to(root)
            target = frozen_inputs / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(blob)
            input_manifest.append(dict(path=relative.as_posix(), sha256=hashlib.sha256(blob).hexdigest()))
        dataset, model = data.extract(copied / state["entrypoint"], records, profile, evidence.digest(original_hashes))
        dataset["verification_evidence"] = verification
        dataset["verification"] = tests.matrix(records, [v for v in verification if v["kind"] == "criterion_result"])
        dataset["behavioral_verification"] = dataset["verification"]["status"]
        native = [e for e in verification if e["kind"] == "native_validation"]
        if native:
            dataset["native_capella_validation"] = "supplied " + native[-1]["status"] + " (" + native[-1]["review_status"] + " evidence)"
        figures = render.views(dataset, stage, tools, profile.get("figures", True))
        for item in dataset["native_diagrams"]:
            try:
                blob = model.diagrams.by_uuid(item["id"]).render("png")
                (stage / item["filename"]).write_bytes(blob)
                figures[item["id"]] = dict(png=item["filename"], status="native_export")
            except Exception as error:
                item["export_error"] = str(error)
                figures[item["id"]] = dict(png=item["filename"], status="disabled_by_profile")
                dataset["gaps"].append(
                    dict(id="GAP-NATIVE-" + item["id"], text="Native diagram export unavailable: " + item["name"] + ". " + str(error))
                )
        docs = content.documents(dataset, profile)
        # Canonical JSON is always retained as the audit source of exported formats.
        write_json(stage / "report-data.json", dataset)
        write_json(stage / "figures.json", figures)
        with (stage / "traceability.csv").open("w", encoding="utf-8", newline="") as stream:
            fields = ["requirement_id", "status", "oa_id", "sa_id", "la_id", "pa_id", "la_owner_id", "pa_owner_id", "realization_ids"]
            writer = csv.DictWriter(stream, fieldnames=fields)
            writer.writeheader()
            for row in dataset["traces"]:
                writer.writerow({k: ";".join(row[k]) if isinstance(row[k], list) else row[k] for k in fields})
        with (stage / "candidate-links.csv").open("w", encoding="utf-8", newline="") as stream:
            writer = csv.DictWriter(
                stream,
                fieldnames=["id", "record_id", "model_id", "relation", "status", "rationale"],
                extrasaction="ignore",
            )
            writer.writeheader()
            writer.writerows(records["links"])
        checks = dict(
            source_preserved=True,
            input_consistency="passed",
            model_revision=dataset["model_digest"],
            evidence_consistency="passed",
            native_capella_validation=dataset["native_capella_validation"],
            engineering_approval="pending",
            visual_review="not_run",
            documents={},
        )
        for name, doc in docs.items():
            write_json(stage / (name + ".json"), doc)
            if "md" in requested:
                (stage / (name + ".md")).write_text(render.markdown(doc, figures), encoding="utf-8")
            if set(requested) & {"docx", "pdf"}:
                render.word(doc, figures, stage / (name + ".docx"))
            if "pdf" in requested:
                validation = render.pdf_and_pages(stage / (name + ".docx"), tools, stage)
                for req, meta in profile["requirements"].items():
                    if meta["classification"] == "system" and req not in validation["pdf_text"]:
                        raise InspectionError("Requirement missing from rendered PDF: " + name + " " + req)
                del validation["pdf_text"]
                checks["documents"][name] = validation
                if "docx" not in requested:
                    (stage / (name + ".docx")).unlink()
        check_unchanged(project, original_hashes, inputs)
        write_json(stage / "checks.json", checks)
        template = files("seh.reporting").joinpath("templates", "report.md.j2").read_bytes()
        tool_hashes = {name: hashlib.sha256(Path(path).read_bytes()).hexdigest() for name, path in tools.items()}
        implementation_hashes = {
            name: hashlib.sha256(files("seh.reporting").joinpath(name).read_bytes()).hexdigest()
            for name in ("data.py", "content.py", "render.py", "views.py", "service.py", "templates/report.md.j2")
        }
        manifest = dict(
            schema_version=1,
            status="rendered_draft" if "pdf" in requested else "generated_draft",
            project=profile["project"],
            revision=profile["revision"],
            resolved_workcopy=selected,
            resolved_entrypoint=(project / state["entrypoint"]).relative_to(root).as_posix(),
            resolved_profile=profile_path.relative_to(root).as_posix(),
            resolved_records=records_path.relative_to(root).as_posix(),
            formats=requested,
            model_digest=dataset["model_digest"],
            model_resources=original_hashes,
            evidence_digest=dataset["evidence_digest"],
            profile_digest=dataset["profile_digest"],
            input_files=input_manifest,
            template_version=content.TEMPLATE_VERSION,
            template_sha256=hashlib.sha256(template).hexdigest(),
            implementation_hashes=implementation_hashes,
            renderers=versions,
            renderer_binary_hashes=tool_hashes,
            saved_workcopy_matches_application_state=original_hashes == state["hashes"],
            native_capella_validation=dataset["native_capella_validation"],
            engineering_approval="pending",
            visual_review="not_run",
            artifact_hashes=hashes(stage),
        )
        write_json(stage / "manifest.json", manifest)
        check_unchanged(project, original_hashes, inputs)
        if output.exists():
            raise InspectionError("Output appeared during generation; nothing overwritten")
        stage.rename(output)
    return dict(
        status=manifest["status"],
        output=output.relative_to(root).as_posix(),
        model_digest=dataset["model_digest"],
        evidence_digest=dataset["evidence_digest"],
        documents=list(docs),
        formats=requested,
        checks=checks,
    )
