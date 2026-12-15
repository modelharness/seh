"""Read-only inspection: verify the reference and load an isolated project copy."""
from collections import Counter
from importlib.metadata import version
import hashlib
import json
import logging
from pathlib import Path
import platform
import shutil
import tempfile
import tomllib
import xml.etree.ElementTree as ET

import capellambse
from capellambse import helpers as capella_helpers
from capellambse.metamodel import modellingcore

XSI_TYPE = "{http://www.w3.org/2001/XMLSchema-instance}type"


def element_name(obj) -> str:
    """Return an element's name without triggering capellambse FutureWarnings."""
    if isinstance(obj, modellingcore.AbstractNamedElement):
        return obj.name or ""
    return obj._element.attrib.get("name", "")


def element_xtype(obj) -> str:
    """Return a Capella element's prefix:LocalName type without triggering xtype deprecation warnings."""
    raw = obj._element.attrib.get(XSI_TYPE)
    if raw:
        return raw
    qt = capella_helpers.qtype_of(obj._element)
    if qt is not None:
        nsmap = getattr(obj._element, "nsmap", None) or {}
        prefix = next((k for k, v in nsmap.items() if v == qt.namespace and k), None)
        return f"{prefix}:{qt.localname}" if prefix else qt.localname
    return str(obj._element.tag)


class InspectionError(Exception):
    """A configuration, integrity, or model inspection failure."""


def inside(root: Path, relative: str) -> Path:
    path = (root / relative).resolve()
    if not path.is_relative_to(root.resolve()):
        raise InspectionError(f"Path escapes project root: {relative}")
    return path


def hashes(directory: Path) -> dict[str, str]:
    result = {}
    for path in sorted(directory.rglob("*")):
        if path.is_symlink() or path.is_junction():
            raise InspectionError(f"Symlinks are unsupported in the reference: {path}")
        if path.is_file():
            result[path.relative_to(directory).as_posix()] = hashlib.sha256(path.read_bytes()).hexdigest()
    return result


def verify_reference(root: Path, config: dict) -> tuple[Path, dict[str, str]]:
    entry = inside(root, config["entrypoint"])
    if not entry.is_file():
        raise InspectionError(f"Model entrypoint does not exist: {entry}")
    project = entry.parent
    manifest = json.loads(inside(root, config["manifest"]).read_text(encoding="utf-8"))
    expected = {}
    for item in manifest["files"]:
        path = inside(root, item["path"])
        if not path.is_relative_to(project):
            raise InspectionError("Manifest resource is outside the model project")
        key = path.relative_to(project).as_posix()
        if key in expected:
            raise InspectionError(f"Duplicate manifest entry: {key}")
        expected[key] = item["sha256"]
    actual = hashes(project)
    differences = sorted(k for k in actual.keys() | expected.keys() if actual.get(k) != expected.get(k))
    if differences:
        raise InspectionError("Reference integrity mismatch: " + ", ".join(differences))
    return entry, actual


class WarningCollector(logging.Handler):
    def __init__(self):
        super().__init__(logging.WARNING)
        self.messages = set()

    def emit(self, record):
        self.messages.add(record.getMessage())


def inspect_capella_project(root: Path, workcopy=None) -> dict:
    root = root.resolve()
    config = tomllib.loads((root / "config/model.toml").read_text(encoding="utf-8"))["reference_model"]
    if workcopy:
        from .lifecycle import load_state
        folder, state, before = load_state(root, workcopy)
        entry = folder / "project" / state["entrypoint"]
    else:
        entry, before = verify_reference(root, config)
    collector = WarningCollector()
    logger = logging.getLogger("capellambse")
    old_propagate = logger.propagate
    logger.addHandler(collector)
    logger.propagate = False
    try:
        with tempfile.TemporaryDirectory(prefix="seh-inspect-") as temporary:
            copy = Path(temporary) / "model"
            shutil.copytree(entry.parent, copy)
            if hashes(copy) != before:
                raise InspectionError("Model changed while preparing inspection copy")
            model = capellambse.MelodyModel(copy / entry.name)
            elements = sorted(
                ({"id": obj.uuid, "name": element_name(obj), "type": element_xtype(obj)}
                 for obj in model.search()),
                key=lambda obj: (obj["type"], obj["id"]),
            )
            layers = {}
            for name in ("oa", "sa", "la", "pa", "epbs"):
                try:
                    layer = getattr(model, name)
                except AttributeError:
                    layer = None
                layers[name.upper()] = None if layer is None else {"id": layer.uuid, "name": layer.name}
            counts = dict(sorted(Counter(obj["type"] for obj in elements).items()))
            metadata = ET.parse(copy / entry.with_suffix(".afm").name)
            viewpoints = sorted(
                ({"id": node.attrib["vpId"], "version": node.attrib.get("version", "unknown")}
                 for node in metadata.iter() if "vpId" in node.attrib),
                key=lambda item: item["id"],
            )
            checks: dict[str, object] = {
                "baseline_hashes": "passed",
                "inspection": "loaded_temporary_copy",
                "native_capella_validation": "not_run",
                "engineering_validation": "not_run",
            }
            result: dict[str, object] = {
                "schema_version": 1,
                "model": {"name": model.name, "id": model.uuid,
                          "backend": str(config.get("backend", "capella")).strip().lower(),
                          "entrypoint": entry.relative_to(root).as_posix(),
                          "configured_capella_version": config["capella_version"], "viewpoints": viewpoints},
                "environment": {"python": platform.python_version(), "capellambse": version("capellambse")},
                "layers": layers, "element_count": len(elements),
                "diagram_count": len(model.diagrams), "type_counts": counts,
                "elements": elements,
                "resources": [{"path": name, "sha256": digest} for name, digest in before.items()],
                "checks": checks,
            }
    finally:
        logger.removeHandler(collector)
        logger.propagate = old_propagate
        if hashes(entry.parent) != before:
            raise InspectionError("Source model files changed during inspection")
    if workcopy:
        result["workcopy"] = workcopy
        checks["snapshot_hashes"] = checks.pop("baseline_hashes")
    checks["source_unchanged"] = True
    result["warnings"] = sorted(collector.messages)
    return result


def inspect_project(root: Path, workcopy=None) -> dict:
    from .backends import backend_for_project

    cfg, backend = backend_for_project(root, require_reference=workcopy is None)
    if cfg.backend == "capella":
        return inspect_capella_project(root, workcopy=workcopy)
    return backend.inspect(root, workcopy=workcopy)
