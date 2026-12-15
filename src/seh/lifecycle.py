"""Isolated model lifecycle. Existing project directories are never overwritten."""
from contextlib import contextmanager
import json
import logging
from pathlib import Path
import re
import shutil
import tempfile
import tomllib
import xml.etree.ElementTree as ET

import capellambse

from .inspection import InspectionError, WarningCollector, hashes, inside, verify_reference


def write_json(path, data):
    path.write_text(json.dumps(data, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def directory(root, name):
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}", name):
        raise InspectionError("Use a simple workcopy name (letters, digits, underscore, hyphen)")
    config = tomllib.loads((root / "config/model.toml").read_text(encoding="utf-8"))
    base = inside(root, config["workspace"]["work_directory"])
    # Only the dedicated workspace may contain writable lifecycle artifacts.
    if base != (root / "work").resolve():
        raise InspectionError("Lifecycle operations require the dedicated project work/ directory")
    base.mkdir(exist_ok=True)
    target = inside(base, name)
    if target.parent != base:
        raise InspectionError("Invalid workcopy location")
    return target


def load_state(root, name, strict=True):
    folder = directory(root, name)
    state = json.loads((folder / "state.json").read_text(encoding="utf-8"))
    project = folder / "project"
    entry = inside(project, state["entrypoint"])
    if entry.parent != project or not entry.is_file():
        raise InspectionError("Invalid workcopy entrypoint")
    actual = hashes(project)
    if strict and actual != state["hashes"]:
        raise InspectionError("Stale workcopy: files differ from the recorded base; inspect the diff before proceeding")
    return folder, state, actual


def snapshot(project):
    """Structural semantic snapshot, not a full interpretation of Capella semantics.

    Preserve all attributes (including references), containment order and literal
    text; ignore XML formatting whitespace and attribute order. AIRD has a
    separate representation snapshot. No XML writes are performed here.
    """
    records = {"semantic": {}, "representation": {}, "metadata": {}}
    for path in sorted(project.rglob("*")):
        if path.suffix not in (".capella", ".capellafragment", ".aird", ".airdfragment", ".afm"):
            continue
        group = "representation" if path.suffix in (".aird", ".airdfragment") else "metadata" if path.suffix == ".afm" else "semantic"
        document = ET.parse(path).getroot()
        resource = path.relative_to(project).as_posix()

        from collections import Counter
        identifier_counts = Counter(value for node in document.iter() for value in [node.get("id") or node.get("uid") or node.get("{http://www.omg.org/XMI}id")] if value)

        def visit(node, parent, position):
            identity = node.get("id") or node.get("uid") or node.get("{http://www.omg.org/XMI}id")
            if group == "representation" and identity and identifier_counts[identity] > 1:
                identity = None
            key = resource + "#" + identity if identity else parent + "/" + str(position) + ":" + node.tag
            if key in records[group]:
                raise InspectionError(f"Duplicate model identity: {key}")
            records[group][key] = {"tag": node.tag, "attributes": dict(sorted(node.attrib.items())),
                                   "text": node.text if node.text and node.text.strip() else "",
                                   "parent": parent, "position": position}
            for index, child in enumerate(node):
                visit(child, key, index)
        visit(document, resource, 0)
    return records


def differences(before, after):
    return {"added": sorted(after.keys() - before.keys()),
            "removed": sorted(before.keys() - after.keys()),
            "changed": {key: {"before": before[key], "after": after[key]}
                        for key in sorted(before.keys() & after.keys()) if before[key] != after[key]}}


def compare(before, after):
    return {group: differences(before[group], after[group]) for group in before}


def changed(diff):
    return any(group[category] for group in diff.values() for category in ("added", "removed", "changed"))


def publish(root, name, source, entrypoint, expected, origin):
    target = directory(root, name)
    if target.exists():
        raise InspectionError(f"Destination already exists: {target}")
    # Staging lives on the destination volume; rename publishes a complete bundle.
    with tempfile.TemporaryDirectory(prefix=".seh-stage-", dir=target.parent) as temp:
        stage = Path(temp) / "bundle"
        stage.mkdir()
        shutil.copytree(source, stage / "project")
        if hashes(stage / "project") != expected or hashes(source) != expected:
            raise InspectionError("Source changed during copy")
        write_json(stage / "snapshot.json", snapshot(stage / "project"))
        write_json(stage / "state.json", {"schema_version": 1, "entrypoint": entrypoint,
                                         "hashes": expected, "origin": origin})
        stage.rename(target)
    return {"name": name, "entrypoint": (target / "project" / entrypoint).relative_to(root).as_posix(),
            "files": len(expected), "origin": origin}


def prepare(root, name):
    config = tomllib.loads((root / "config/model.toml").read_text(encoding="utf-8"))["reference_model"]
    entry, expected = verify_reference(root, config)
    return publish(root, name, entry.parent, entry.name, expected, "reference")


def checkpoint(root, name, destination):
    folder, state, actual = load_state(root, name)
    return publish(root, destination, folder / "project", state["entrypoint"], actual, "checkpoint:" + name)


def restore(root, checkpoint_name, destination):
    # Recover into a new location so even partially edited projects remain available.
    folder, state, actual = load_state(root, checkpoint_name)
    return publish(root, destination, folder / "project", state["entrypoint"], actual, "restored:" + checkpoint_name)


def diff_workcopy(root, name):
    folder, state, actual = load_state(root, name, strict=False)
    current = snapshot(folder / "project")
    before = json.loads((folder / "snapshot.json").read_text(encoding="utf-8"))
    if hashes(folder / "project") != actual:
        raise InspectionError("Model changed while computing diff")
    return {"name": name, "files": differences(state["hashes"], actual), "model": compare(before, current),
            "scope": "Structural semantic attributes/references and containment; representations reported separately"}


@contextmanager
def library_warnings():
    collector = WarningCollector()
    logger = logging.getLogger("capellambse")
    old = logger.propagate
    logger.propagate = False
    logger.addHandler(collector)
    try:
        yield collector.messages
    finally:
        logger.removeHandler(collector)
        logger.propagate = old


def restore_eol_only_changes(original_dir: Path, updated_dir: Path, before_hashes: dict, *, only_non_semantic: bool = False) -> dict:
    """Restore exact bytes for files whose content changed only in CRLF <-> LF line endings.

    capellambse serializes all loaded XML trees with ``os.linesep``, which flips
    line endings on untouched files when a project saved on one OS is saved on
    another. Restoring exact original bytes prevents spurious diffs while still
    catching any genuine content change.
    """
    after_hashes = hashes(updated_dir)
    for key in list(differences(before_hashes, after_hashes)["changed"]):
        if only_non_semantic and key.endswith((".capella", ".capellafragment")):
            continue
        orig_path = original_dir / key
        new_path = updated_dir / key
        if not orig_path.is_file() or not new_path.is_file():
            continue
        orig_bytes = orig_path.read_bytes()
        new_bytes = new_path.read_bytes()
        if new_bytes.replace(b"\r\n", b"\n") == orig_bytes.replace(b"\r\n", b"\n"):
            new_path.write_bytes(orig_bytes)
    return hashes(updated_dir)


def verify_noop(root, name):
    folder, state, before_hashes = load_state(root, name)
    with tempfile.TemporaryDirectory(prefix="seh-noop-") as temporary, library_warnings() as warnings:
        project = Path(temporary) / "project"
        shutil.copytree(folder / "project", project)
        if hashes(project) != before_hashes:
            raise InspectionError("Source changed during copy")
        before = snapshot(project)
        model = capellambse.MelodyModel(project / state["entrypoint"])
        ids_before = sorted((obj.uuid, type(obj).__module__, type(obj).__qualname__) for obj in model.search())
        model.save()
        after_hashes = restore_eol_only_changes(folder / "project", project, before_hashes)
        reloaded = capellambse.MelodyModel(project / state["entrypoint"])
        ids_after = sorted((obj.uuid, type(obj).__module__, type(obj).__qualname__) for obj in reloaded.search())
        delta = compare(before, snapshot(project))
        result = {"name": name, "passed": not changed(delta) and ids_before == ids_after,
                  "files": differences(before_hashes, after_hashes), "model": delta,
                  "identities_preserved": ids_before == ids_after,
                  "object_count": len(ids_after), "warnings": sorted(warnings),
                  "native_capella_validation": "not_run", "writes": "temporary_copy_only"}
    if hashes(folder / "project") != before_hashes:
        raise InspectionError("Workcopy changed during verification")
    return result
