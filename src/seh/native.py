"""Isolated Capella 7.1 validation and lossless before/after finding comparisons."""
from collections import Counter
import hashlib
import json
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import xml.etree.ElementTree as ET

from .evidence import digest
from .inspection import InspectionError, hashes, inside
from .lifecycle import load_state, write_json

FIELDS = ("message", "level", "rule", "origin", "resource")
LEVELS = ("Error", "Warning", "Info")


def sha(data):
    return hashlib.sha256(data).hexdigest()


def parse(blob):
    # Capella 7.1 emits raw message text, no closing table tag and one row per marker.
    text = blob.decode("utf-8-sig")
    head, sep, body = text.partition("</tr>")
    headings = [x.strip() for x in re.findall(r"<th>(.*?)</th>", head, re.S)]
    if not sep or headings != ["Message", "Level", "Rule id", "Origin", "Resource", "Time"]:
        raise InspectionError("Unrecognized Capella validation header")
    rows = Counter()
    for row in body.split("</tr>")[:-1]:
        row = row.strip()
        if not row.startswith("<tr><td>") or not row.endswith("</td>"):
            raise InspectionError("Malformed Capella finding")
        cells = row[8:-5].split("</td><td>")
        if len(cells) != 6 or cells[1] not in LEVELS or not cells[0].strip():
            raise InspectionError("Invalid Capella finding columns or severity")
        rows[tuple(c.strip() for c in cells[:5])] += 1
    if body.rsplit("</tr>", 1)[-1].strip():
        raise InspectionError("Truncated Capella report")
    return rows


def totals(rows):
    return {level: sum(count for row, count in rows.items() if row[1] == level) for level in LEVELS}


def details(rows):
    return [dict(zip(FIELDS, row), count=count) for row, count in sorted(rows.items())]


def compare(before, after):
    a, b = parse(before), parse(after)
    return dict(before=totals(a), after=totals(b), added=totals(b-a), removed=totals(a-b),
                introduced=details(b-a), resolved=details(a-b), unchanged=totals(a & b),
                before_report_sha256=sha(before), after_report_sha256=sha(after))


def disabled_rules(out):
    log = "\n".join(f.read_text(encoding="utf-8", errors="replace") for f in out.iterdir()
                    if f.name in ("console.log", "workspace.log", "capella-log.html"))
    return sorted({line.strip() for line in log.splitlines()
                   if re.search(r"(constraint|rule).*(disabl|deactivat)|(disabl|deactivat).*(constraint|rule)", line, re.I)})


def outcome(delta, disabled):
    return ("new_errors" if delta["added"]["Error"] else "incomplete" if any(disabled.values())
            else "existing_errors" if delta["after"]["Error"] else "no_errors")


def verify_report(path, document, before_digest, after_digest):
    if (document.get("kind") != "native_comparison" or document.get("archived")
            or document.get("before_digest") != before_digest or document.get("after_digest") != after_digest):
        raise InspectionError("Stale or unbound native comparison")
    folders = {k: path.parent / k for k in ("before", "after")}
    if not all((f / "console.log").is_file() for f in folders.values()):
        raise InspectionError("Missing native validation logs")
    if document.get("session_extension_sha256") and not all(
            b"SEH Sirius session opened for " in (f / "console.log").read_bytes() for f in folders.values()):
        raise InspectionError("Missing session validation confirmation")
    delta = compare(*[(f / "validation-results.html").read_bytes() for f in folders.values()])
    disabled = {k: disabled_rules(f) for k,f in folders.items()}
    if (any(document.get(k) != v for k,v in delta.items()) or document.get("disabled_constraints") != disabled
            or document.get("status") != outcome(delta, disabled)):
        raise InspectionError("Native comparison differs from saved findings")


def execute(exe, source, entry, expected, out, *, open_session=False):
    out.mkdir()
    with tempfile.TemporaryDirectory(prefix="seh-native-") as temp:
        temp = Path(temp)
        name = ET.parse(source / ".project").findtext("name")
        if not name or name in (".", "..") or re.search(r'[\\/:|]', name):
            raise InspectionError("Invalid Eclipse project name")
        copy = temp / name
        shutil.copytree(source, copy)
        if hashes(copy) != expected:
            raise InspectionError("Native input changed while staging")
        if any(copy.rglob("validation-results.html")):
            raise InspectionError("Source already contains a validation report. Use a clean project copy.")
        workspace = temp / "workspace"
        command = [str(exe), "-nosplash", "-consolelog", "-application",
                   "org.polarsys.capella.core.commandline.core", "-appid",
                   "seh.validation.session" if open_session else "org.polarsys.capella.core.validation.commandline",
                   "-data", str(workspace),
                   "-import", str(copy), "-input", f"/{name}/{entry}",
                   "-outputfolder", f"/{name}/seh-validation", "-logfile", str(out / "capella-log.html")]
        result = subprocess.run(command, cwd=exe.parent, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                timeout=600, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        (out / "console.log").write_bytes(result.stdout)
        if (workspace / ".metadata/.log").is_file():
            shutil.copyfile(workspace / ".metadata/.log", out / "workspace.log")
        reports = list(temp.rglob("validation-results.html"))
        if result.returncode or len(reports) != 1:
            raise InspectionError(f"Capella exit {result.returncode}, found {len(reports)} reports")
        if open_session and b"SEH Sirius session opened for " not in result.stdout:
            raise InspectionError("Sirius session opening not confirmed")
        blob = reports[0].read_bytes()
        (out / "validation-results.html").write_bytes(blob)
        parse(blob)
        return blob, disabled_rules(out)


def generate(root, output, *, workcopy=None, capella=None, before=None, after=None, open_session=False):
    output = inside(root, output)
    if root / "reports" not in output.parents or output.exists():
        raise InspectionError("Choose a new native report directory under reports/")
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=output.parent, prefix=".native-") as temp:
        stage = Path(temp) / "bundle"
        stage.mkdir()
        disabled = {}
        if workcopy:
            exe = Path(capella).resolve(strict=True)
            folder, state, current = load_state(root, workcopy, strict=False)
            checkpoint = folder / "checkpoint"
            if state["origin"].startswith("saved:"):
                capture = json.loads((folder / "capture.json").read_bytes())
                parent, _, original = load_state(root, capture["parent"])
                if digest(original) != capture["base_digest"] or state["origin"] != "saved:" + capture["parent"]:
                    raise InspectionError("Capture parent mismatch")
                checkpoint = parent / "project"
            else:
                original = json.loads((folder / "application.json").read_bytes())["checkpoint_hashes"]
            if not checkpoint.is_dir() or hashes(checkpoint) != original:
                raise InspectionError("Workcopy checkpoint differs from its receipt")
            binding = dict(workcopy=workcopy, before_digest=digest(original), after_digest=digest(current),
                           validator=str(exe), executable_sha256=sha(exe.read_bytes()))
            try:
                if open_session:
                    extension = exe.parent / "plugins/seh.validation.session_1.0.0.jar"
                    binding.update(session_extension_sha256=sha(extension.read_bytes()))
                a, disabled["before"] = execute(exe, checkpoint, state["entrypoint"], original, stage / "before", open_session=open_session)
                b, disabled["after"] = execute(exe, folder / "project", state["entrypoint"], current, stage / "after", open_session=open_session)
                if open_session and sha(extension.read_bytes()) != binding["session_extension_sha256"]:
                    raise InspectionError("Session extension changed during validation")
                if hashes(checkpoint) != original or hashes(folder / "project") != current:
                    raise InspectionError("Inputs changed during native validation")
            except Exception as exc:
                write_json(stage / "failure.json", dict(status="execution_failed", error=str(exc), **binding))
                stage.rename(output)
                raise InspectionError(f"{exc}. Diagnostics in {output}") from exc
        else:
            a, b = inside(root, before).read_bytes(), inside(root, after).read_bytes()
            binding = dict(before_digest=None, after_digest=None, archived=True)
        delta = compare(a, b)
        status = outcome(delta, disabled)
        report = dict(schema_version=1, kind="native_comparison", status=status, disabled_constraints=disabled,
                      passed=not delta["added"]["Error"] and not any(disabled.values()), **binding, **delta)
        write_json(stage / "comparison.json", report)
        lines = ["# Capella validation comparison", "", "Outcome — " + status, "",
                 "| Severity | Before | After | Introduced | Removed |", "|---|---:|---:|---:|---:|"]
        for level in LEVELS:
            lines.append("| " + level + " | " + " | ".join(str(delta[k][level]) for k in ("before","after","added","removed")) + " |")
        if not workcopy:
            lines += ["", "Archived reports only. Model revisions and rule execution are unverified."]
        if any(disabled.values()):
            lines += ["", "Some constraints were disabled. See comparison.json and the captured logs."]
        for key in ("introduced", "resolved"):
            lines += ["", "## " + key.title(), ""]
            for row in delta[key]:
                lines.append("    " + json.dumps(row, ensure_ascii=False))
        (stage / "summary.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
        stage.rename(output)
    return dict(output=(output / "comparison.json").relative_to(root).as_posix(),
                **{k: v for k,v in report.items() if k not in ("introduced", "resolved")})
