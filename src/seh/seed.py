"""Initialize a new, named project from a manifest-verified empty Capella seed."""
import json
from pathlib import Path
import re
import shutil
import tempfile
import xml.etree.ElementTree as ET

import capellambse

from . import diagrams, lifecycle
from .inspection import InspectionError, hashes, inside


def checked_name(name):
    if (not name or name != name.strip() or len(name) > 64
            or not re.fullmatch(r"[\w][\w .()-]*", name) or name.endswith(".")
            or re.fullmatch(r"(CON|PRN|AUX|NUL|COM[1-9]|LPT[1-9])(\..*)?", name, re.I)):
        raise InspectionError("Use a valid project name of 1 to 64 letters, numbers, spaces, dots, parentheses, underscores or hyphens")
    return name


def initialize(root, destination, name, capella=None, *, workspace=None):
    name = checked_name(name)
    base = workspace or inside(root, "work")
    target = inside(base, destination)
    if target == base or target.exists():
        raise InspectionError("Choose an unused project destination under work/")
    seed = root / "tests/fixtures/platform-seed"
    original = json.loads((seed/"manifest.json").read_bytes())["files"]
    if hashes(seed/"project") != original:
        raise InspectionError("Empty seed manifest mismatch")
    target.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=target.parent) as temp, lifecycle.library_warnings():
        stage = Path(temp)/"new"
        project = stage/"model"/name
        shutil.copytree(seed/"project", project)
        if hashes(project) != original:
            raise InspectionError("Seed changed while copying")
        # Eclipse metadata is distinct from the native Capella and Sirius resources.
        metadata = ET.parse(project/".project")
        metadata.find("name").text = name
        metadata.write(project/".project", encoding="utf-8", xml_declaration=True)
        old = next(project.glob("*.aird"))
        entry = project/(name+".aird") if capella else old
        model = capellambse.MelodyModel(old)
        roots = (model.project.uuid, model.sa.parent.uuid)
        model.project.name = name
        model.sa.parent.name = name
        model.save()
        if capella and old.stem != name:
            job = stage/"reports/seed"
            job.mkdir(parents=True)
            (job/"plan.properties").write_text("name="+name+"\n", encoding="utf-8")
            try:
                diagrams.run_command(Path(capella).resolve(strict=True), project, old.name, job, "seed")
            except InspectionError as exc:
                diagnostic = Path(temp).name + "-seed-failure"
                shutil.copytree(job, base/diagnostic)
                raise InspectionError(f"Seed generation failed. See {base/diagnostic}") from exc
            for suffix in (".afm",".capella"):
                old.with_suffix(suffix).rename(project/(name+suffix))
        if old.name != entry.name:
            old.rename(entry)
        loaded = capellambse.MelodyModel(entry)
        if (loaded.project.name != name or loaded.sa.parent.name != name or len(loaded.diagrams)
                or (loaded.project.uuid, loaded.sa.parent.uuid) != roots):
            raise InspectionError("Project identity check failed")
        config = stage/"config"
        config.mkdir()
        path = entry.relative_to(stage).as_posix()
        (config/"model.toml").write_text(
            f'[reference_model]\nname="{name}"\ncapella_version="7.1.0"\nentrypoint="{path}"\n'
            'manifest="config/model-manifest.json"\n[workspace]\nwork_directory="work"\nreports_directory="reports"\n',
            encoding="utf-8")
        files = [dict(path=f"model/{name}/{k}",sha256=v) for k,v in hashes(project).items()]
        lifecycle.write_json(config/"model-manifest.json",dict(files=files))
        lifecycle.write_json(config/"seed.json",dict(name=name, original=original, roots=roots))
        (stage/"README.md").write_text("# "+name+"\n",encoding="utf-8")
        if hashes(seed/"project") != original:
            raise InspectionError("Seed changed during initialization")
        stage.rename(target)
    return dict(passed=True,project=name,destination=str(target),entrypoint=path)
