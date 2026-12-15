"""One Capella workspace project backed by immutable SEH snapshots."""
from contextlib import contextmanager
import json
import os
from pathlib import Path
import shutil
import tempfile
import tomllib
import uuid
import xml.etree.ElementTree as ET

from . import evidence, guided, lifecycle, native, workflow
from .inspection import InspectionError, hashes, inside

CONFIG = "config/working-model.json"
DIAGRAM_SUFFIXES = (".aird", ".airdfragment")
SEMANTIC_SUFFIXES = (".capella", ".capellafragment", ".afm")
MODEL_SUFFIXES = DIAGRAM_SUFFIXES + SEMANTIC_SUFFIXES
FRAGMENT_SUFFIXES = (".capellafragment", ".airdfragment")


def _is_model_resource(key, *, initial=False):
    suffix = Path(key).suffix.lower()
    return suffix in (DIAGRAM_SUFFIXES if initial else MODEL_SUFFIXES)


def require(condition, message):
    if not condition:
        raise InspectionError(message)


@contextmanager
def exclusive(project):
    # Hold Eclipse's workspace lock through the final revision check and swap.
    lock = project.parent / ".metadata/.lock"
    require(lock.is_file(), "Expected an existing Capella workspace lock file")
    with lock.open("r+b") as stream:
        try:
            if os.name == "nt":
                import msvcrt
                msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.lockf(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            raise InspectionError("Save and close the Capella workspace first") from exc
        yield


def check_project(root, project, state):
    config = tomllib.loads((root / "config/model.toml").read_text(encoding="utf8"))["reference_model"]
    name = config["name"]
    require(project.is_absolute() and project.resolve() == project
            and not project.is_relative_to(root) and not root.is_relative_to(project)
            and not any((p / "config/model.toml").exists() for p in project.parents)
            and project.name == name and state["entrypoint"] == name + ".aird"
            and ET.parse(project / ".project").findtext("name") == name,
            "Expected a separate workspace project matching the configured name")


def save(root, project, name, files, previous):
    data = dict(project=str(project), workcopy=name, revision=evidence.digest(files))
    path = root / CONFIG
    with tempfile.TemporaryDirectory(dir=path.parent) as temp:
        staged = Path(temp) / "pointer.json"
        lifecycle.write_json(staged, data)
        if previous is None:
            os.link(staged, path)
        else:
            require(json.loads(path.read_bytes()) == previous, "Working model pointer changed")
            os.replace(staged, path)
    return dict(**data, passed=True)


def status(root):
    data = json.loads((root / CONFIG).read_bytes())
    _, state, files = lifecycle.load_state(root, data["workcopy"])
    project = Path(data["project"])
    check_project(root, project, state)
    require(evidence.digest(files) == data["revision"], "Checkpoint changed")
    actual = hashes(project)
    return dict(**data, passed=actual == files, differences=lifecycle.differences(files, actual))


def current(root):
    data = status(root)
    require(data["passed"], "Saved project changed. Run capture-model and replan")
    return data["workcopy"]


def capture(root, project=None, parent=None):
    previous = None
    if project is None:
        previous = json.loads((root / CONFIG).read_bytes())
        project, parent = Path(previous["project"]), previous["workcopy"]
    else:
        require(not (root / CONFIG).exists(), "Already connected")
        project = project.resolve()
    folder, state, base = lifecycle.load_state(root, parent)
    check_project(root, project, state)
    entry = state["entrypoint"]
    with exclusive(project):
        files = hashes(project)
        require(previous is None or previous["revision"] == evidence.digest(base), "Checkpoint changed")
        diff = lifecycle.differences(base, files)
        if previous is None:
            valid_diff = (
                not diff["added"]
                and not diff["removed"]
                and all(_is_model_resource(k, initial=True) for k in diff["changed"])
            )
        else:
            valid_diff = (
                all(_is_model_resource(k) for k in [*diff["changed"], *diff["added"]])
                and all(Path(k).suffix.lower() in FRAGMENT_SUFFIXES for k in diff["removed"])
            )
        require(valid_diff, "Unexpected project differences. Check project identity and source revision")
        if files == base:
            return save(root, project, parent, files, previous)
        name = "saved-" + uuid.uuid4().hex[:12]
        lifecycle.publish(root, name, project, entry, files, "saved:" + parent)
        target = lifecycle.directory(root, name)
        records = guided.read_records(root, None, parent)
        guided.checked(records, evidence.model_context(root, name))
        before, after = [json.loads((f / "snapshot.json").read_bytes())["semantic"] for f in (folder, target)]
        require(all(after.get(k, {}).get("tag") == v["tag"] for k, v in before.items()
                    if v["attributes"].get("id")), "Removed or retyped identities require manual reconciliation")
        lifecycle.write_json(target / "linked-evidence.json", records)
        lifecycle.write_json(target / "capture.json", dict(parent=parent, base_digest=evidence.digest(base),
                             linked_evidence_digest=evidence.digest(records)))
        history = folder / "application-history.json"
        if history.exists():
            shutil.copyfile(history, target / history.name)
        require(hashes(project) == files, "Project changed during capture")
        return save(root, project, name, files, previous)


def update(root, run_id):
    previous = json.loads((root / CONFIG).read_bytes())
    project = Path(previous["project"])
    _, run = workflow.read_run(root, run_id)
    require(run["passed"] and run["destination"] and run["workcopy"] == previous["workcopy"]
            and run["input_revision"] == previous["revision"] and run["native_validation"] == "no_errors",
            "Expected a successful native-validated run based on the current project")
    source, state, base = lifecycle.load_state(root, run["workcopy"])
    folder, result, files = lifecycle.load_state(root, run["destination"])
    check_project(root, project, state)
    entry = state["entrypoint"]
    receipt = json.loads((folder / "application.json").read_bytes())
    require(result["entrypoint"] == entry and evidence.digest(base) == previous["revision"]
            and evidence.digest(receipt) == run["application_digest"]
            and receipt["base_digest"] == previous["revision"], "Revision or application mismatch")
    old = guided.read_records(root, None, run["workcopy"])
    new = guided.read_records(root, None, run["destination"])
    for key, rows in old.items():
        if key != "schema_version":
            require({row["id"] for row in rows} <= {row["id"] for row in new.get(key, [])},
                    "Update would lose existing evidence or trace links")
    report = inside(root, run["native_report"])
    raw = report.read_bytes()
    doc = json.loads(raw)
    require(native.sha(raw) == run["native_report_sha256"] and doc["status"] == "no_errors",
            "Native report changed")
    native.verify_report(report, doc, previous["revision"], evidence.digest(files))
    diff = lifecycle.differences(base, files)
    changed_keys = list(diff["changed"])
    added_keys = list(diff["added"])
    removed_keys = list(diff["removed"])
    require(
        bool(changed_keys or added_keys or removed_keys)
        and all(_is_model_resource(k) for k in changed_keys + added_keys)
        and all(Path(k).suffix.lower() in FRAGMENT_SUFFIXES for k in removed_keys),
        "Only Capella semantic, diagram, and fragment resources can be updated atomically",
    )
    with exclusive(project), tempfile.TemporaryDirectory(dir=project.parent, prefix=".seh-") as temp:
        temp_root = Path(temp)
        staged_map = {}
        backup_map = {}
        for idx, key in enumerate(changed_keys + added_keys):
            staged = temp_root / f"new-{idx}"
            shutil.copyfile(folder / "project" / key, staged)
            require(native.sha(staged.read_bytes()) == files[key], "Staged project file hash mismatch")
            staged_map[key] = staged
        for idx, key in enumerate(changed_keys + removed_keys):
            backup = temp_root / f"old-{idx}"
            shutil.copyfile(source / "project" / key, backup)
            require(native.sha(backup.read_bytes()) == base[key], "Backup project file hash mismatch")
            backup_map[key] = backup
        require(
            hashes(project) == base and json.loads((root / CONFIG).read_bytes()) == previous,
            "Project changed. Capture saved edits and replan",
        )
        replaced = []
        created_paths = []
        created_dirs = []
        removed_backups = []
        try:
            for key in changed_keys:
                target = project / key
                os.replace(staged_map[key], target)
                replaced.append((backup_map[key], target))
            for key in added_keys:
                target = project / key
                missing_parents = []
                cur = target.parent
                while cur != project and not cur.exists():
                    missing_parents.append(cur)
                    cur = cur.parent
                for parent_dir in reversed(missing_parents):
                    parent_dir.mkdir()
                    created_dirs.append(parent_dir)
                os.replace(staged_map[key], target)
                created_paths.append(target)
            for key in removed_keys:
                target = project / key
                target.unlink()
                removed_backups.append((backup_map[key], target))
            require(hashes(project) == files, "Project verification failed")
            return save(root, project, run["destination"], files, previous)
        except BaseException:
            for target in created_paths:
                if target.exists():
                    target.unlink()
            for backup, target in replaced:
                target.parent.mkdir(parents=True, exist_ok=True)
                if backup.exists():
                    os.replace(backup, target)
            for backup, target in removed_backups:
                target.parent.mkdir(parents=True, exist_ok=True)
                if backup.exists():
                    os.replace(backup, target)
            for created_dir in reversed(created_dirs):
                try:
                    created_dir.rmdir()
                except OSError:
                    pass
            raise
