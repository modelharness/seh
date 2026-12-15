"""Deterministic CI checks and explicitly experimental model packages."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import subprocess
import tempfile
import tomllib
import zipfile

from .inspection import inspect_project, inside, verify_reference, hashes, InspectionError
from .evidence import model_context, validate_proposal
from .lifecycle import snapshot, compare, load_state


def write(path, value):
    path.write_text(json.dumps(value, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def git(root, *args):
    return subprocess.check_output(["git", "-C", str(root), *args], stderr=subprocess.PIPE)


def git_diff(root, base_ref):
    # Resolve to an object ID before using a user-provided ref in further commands.
    commit = git(root, "rev-parse", "--verify", base_ref + "^{commit}").decode().strip()
    with tempfile.TemporaryDirectory(prefix="seh-git-base-") as temp:
        old = Path(temp)
        paths = git(root, "ls-tree", "-r", "--name-only", "-z", commit, "--", "model").decode().split("\0")
        for relative in filter(None, paths):
            target = inside(old, relative)
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(git(root, "show", commit + ":" + relative))
        return {"base_commit": commit, "model": compare(snapshot(old / "model"), snapshot(root / "model"))}


def check(root, output, base_ref=None):
    output.mkdir(parents=True, exist_ok=True)
    steps = []
    def perform(name, action):
        try:
            value = action()
            write(output / (name + ".json"), value)
            steps.append({"name": name, "passed": value.get("passed", True)})
        except Exception as error:
            steps.append({"name": name, "passed": False, "error": str(error)})
    perform("inspection", lambda: inspect_project(root))
    def evidence_check():
        config = tomllib.loads((root / "config/ci.toml").read_text())
        context = model_context(root)
        records = json.loads(inside(root, config["evidence"]["records"]).read_text())
        proposal = json.loads(inside(root, config["evidence"]["proposal"]).read_text())
        return validate_proposal(proposal, records, context)
    perform("evidence", evidence_check)
    if base_ref:
        perform("semantic-diff", lambda: git_diff(root, base_ref))
    else:
        write(output / "semantic-diff.json", {"status": "not_requested", "reason": "No base commit supplied"})
    result = {"passed": all(step["passed"] for step in steps), "steps": steps,
              "native_capella_validation": "not_run", "engineering_acceptance": "pending"}
    write(output / "checks.json", result)
    (output / "summary.md").write_text("# SEH checks\n\n" + "\n".join(f"- {step['name']}: {'passed' if step['passed'] else 'failed'}" for step in steps) + "\n\nNative Capella validation: not run. Engineering acceptance: pending.\n", encoding="utf-8")
    return result


def package(root, output, workcopy=None):
    if output.exists():
        raise InspectionError("Package destination already exists")
    if workcopy:
        folder, state, expected = load_state(root, workcopy)
        project, entry = folder / "project", state["entrypoint"]
    else:
        config = tomllib.loads((root / "config/model.toml").read_text())["reference_model"]
        path, expected = verify_reference(root, config)
        project, entry = path.parent, path.name
    metadata = {"status": "experimental_not_accepted", "entrypoint": "model/" + entry,
                "files": expected, "native_capella_validation": "not_run", "redistribution_rights": "not_verified"}
    try:
        metadata["git_commit"] = git(root, "rev-parse", "--verify", "HEAD").decode().strip()
    except (subprocess.CalledProcessError, FileNotFoundError):
        metadata["git_commit"] = None
    # Snapshot all source bytes before opening the output to avoid packaging a changing model.
    payload = {name: inside(project, name).read_bytes() for name in expected}
    if {key: hashlib.sha256(value).hexdigest() for key, value in payload.items()} != expected or hashes(project) != expected:
        raise InspectionError("Model changed while preparing package")
    entries = {"model/" + name: content for name, content in payload.items()}
    entries["manifest.json"] = json.dumps(metadata, indent=2, sort_keys=True).encode()
    entries["OPEN-MODEL.txt"] = (
        b"Import model/ as an existing project in Capella 7.1.0. "
        b"Experimental package. Native validation and acceptance pending."
    )
    ci_cfg = tomllib.loads((root / "config/ci.toml").read_text(encoding="utf-8"))
    for field in ("records", "proposal"):
        path = inside(root, ci_cfg["evidence"][field])
        entries[path.relative_to(root).as_posix()] = path.read_bytes()
    for relative in ("docs/model-workflow.md", "LICENSE", "THIRD_PARTY_NOTICES.md"):
        path = inside(root, relative)
        if path.is_file():
            entries[relative] = path.read_bytes()
    if workcopy:
        for name in ("application.json", "proposal.json", "evidence.json", "linked-evidence.json"):
            path = inside(folder, name)
            if path.is_file():
                entries["change-records/" + name] = path.read_bytes()
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=output.parent, prefix=".seh-package-") as temp:
        staged = Path(temp) / "package.zip"
        with zipfile.ZipFile(staged, "x") as archive:
            for name, data in sorted(entries.items()):
                # Fixed ZIP timestamps, platform and permissions for identical inputs.
                info = zipfile.ZipInfo(name)
                info.create_system = 3
                info.external_attr = 0o100644 << 16
                archive.writestr(info, data, compress_type=zipfile.ZIP_DEFLATED)
        os.link(staged, output)
    return metadata


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("command", choices=("check", "package"))
    parser.add_argument("--project-root", type=Path, default=Path.cwd())
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--base-ref")
    parser.add_argument("--workcopy")
    args = parser.parse_args()
    try:
        root = args.project_root.resolve()
        # Reports and packages stay in their dedicated generated-artifact directories.
        output = (root / args.output).resolve()
        allowed = root / ("reports" if args.command == "check" else "dist")
        if not output.is_relative_to(allowed.resolve()) or output == allowed.resolve():
            raise InspectionError("Output must be below reports/ for checks or dist/ for packages")
        result = check(root, output, args.base_ref) if args.command == "check" else package(root, output, args.workcopy)
        print(json.dumps(result, indent=2))
        return 1 if result.get("passed") is False else 0
    except Exception as error:
        print(f"SEH CI error: {error}")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
