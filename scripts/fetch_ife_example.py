"""Download or extract the optional Eclipse Capella 7.1.0 IFE sample into examples/ife/.

Keeps the main SEH repository lightweight and free of third-party EPL-2.0 model
archives. Supports either:
  1. Extracting directly from a local Capella 7.1.0 installation
     (``--from-capella <dir>``, looking for ``samples/IFE_samplemodel.zip``)
  2. Extracting from a local ``IFE_samplemodel.zip`` archive (``--zip <file>``)
  3. Downloading from an explicit URL (``--url <https-url>``)

Every extracted file is verified against the pinned SHA-256 manifest of the
official Eclipse Capella 7.1.0.202606231255 IFE sample model.
"""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import shutil
import sys
import tempfile
import urllib.request
import zipfile

REPO_ROOT = Path(__file__).resolve().parents[1]

# Pinned SHA-256 hashes from official Eclipse Capella 7.1.0.202606231255 IFE_samplemodel.zip (EPL-2.0).
EXPECTED_FILES: dict[str, str] = {
    "model/IFE_samplemodel/In-Flight Entertainment System/.project": "d954897fee940779d62dea980cd431d6b48a3f7916d26ee4f6ac8ad85563630d",
    "model/IFE_samplemodel/In-Flight Entertainment System/images/info.jpg": "b8c6ee47eb27f75138df562d2b485468c4d91d6ef6ac1a14ad70b19a5812336a",
    "model/IFE_samplemodel/In-Flight Entertainment System/images/Operator context.jpg": "a1617b16bf11c5c7ace7e638ff05665b1581436650556b6c6953a42e9b9e701d",
    "model/IFE_samplemodel/In-Flight Entertainment System/images/Operator.svg": "90a990a163f682043c7f129c996f1df432ace1249f06fbe1bbeffde23014762a",
    "model/IFE_samplemodel/In-Flight Entertainment System/images/Overview.png": "c9956cf5c3a5ce3dc000e57000f6686db68f9b60edc962dd849ce0c1ace889fc",
    "model/IFE_samplemodel/In-Flight Entertainment System/In-Flight Entertainment System.afm": "f533c502773ce6f6f89b7b9a8213df01283944de2a2ad64940ea91f5a0a04620",
    "model/IFE_samplemodel/In-Flight Entertainment System/In-Flight Entertainment System.aird": "e59407925a95bd91d6391a4cd5a48e7b002a4f26fd419db09f1e71072b6cde63",
    "model/IFE_samplemodel/In-Flight Entertainment System/In-Flight Entertainment System.capella": "ea4290bbe5094b24c60b18a24260bb45b9363fad6283fbe0ea23f14e450b3e0e",
}


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


PROJECT = Path("model/IFE_samplemodel/In-Flight Entertainment System")


def _stage_model(archive: Path, stage: Path, verify_hashes: bool) -> list[dict[str, str]]:
    expected = {Path(name).relative_to(PROJECT).as_posix(): name for name in EXPECTED_FILES}
    with zipfile.ZipFile(archive) as bundle:
        members = [info for info in bundle.infolist() if not info.is_dir()]
        entries = [info for info in members if info.filename.endswith(PROJECT.name + ".aird")]
        if len(entries) != 1:
            raise ValueError("Expected exactly one IFE project entrypoint")
        prefix = entries[0].filename.removesuffix(PROJECT.name + ".aird")
        names = {prefix + key for key in expected}
        if len(members) != len(names) or {info.filename for info in members} != names:
            raise ValueError("Archive must contain exactly the eight IFE project files")
        files = []
        for key, relative in sorted(expected.items()):
            path = stage / relative
            path.parent.mkdir(parents=True, exist_ok=True)
            with bundle.open(prefix + key) as source, path.open("xb") as target:
                shutil.copyfileobj(source, target)
            digest = _sha256(path)
            if verify_hashes and digest != EXPECTED_FILES[relative]:
                raise ValueError(f"SHA-256 mismatch in {relative}")
            files.append({"path": relative, "sha256": digest})
        return files


def _inventory(folder: Path) -> dict[Path, str]:
    return {p.relative_to(folder): _sha256(p) for p in folder.rglob("*") if p.is_file()}


def _publish(stage: Path, target: Path) -> None:
    # Existing project content is immutable. An identical installation is a no-op.
    pending = []
    for name in ("model", "config"):
        dest = target / name
        if not dest.exists():
            pending.append(name)
            continue
        if _inventory(stage / name) != _inventory(dest):
            raise FileExistsError(f"Existing {dest} differs. Choose another --target to preserve local edits.")
    installed = []
    try:
        for name in pending:
            (stage / name).rename(target / name)
            installed.append(name)
    except OSError:
        for name in reversed(installed):
            (target / name).rename(stage / name)
        raise


def install_ife(
    target_root: Path,
    *,
    zip_path: Path | None = None,
    capella_dir: Path | None = None,
    url: str | None = None,
    verify_hashes: bool = True,
) -> dict[str, object]:
    """Install the optional IFE example project into ``target_root`` (default ``examples/ife``)."""
    sources = [x is not None for x in (zip_path, capella_dir, url)]
    if sum(sources) != 1:
        raise ValueError("Specify exactly one of --from-capella, --zip, or --url")

    target_root.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".seh-ife-", dir=target_root) as td:
        tmp = Path(td)
        if capella_dir is not None:
            candidate = capella_dir.resolve() / "samples/IFE_samplemodel.zip"
            if not candidate.is_file():
                raise FileNotFoundError(f"IFE sample archive not found at {candidate}")
            archive = candidate
        elif zip_path is not None:
            archive = zip_path.resolve()
            if not archive.is_file():
                raise FileNotFoundError(f"Archive not found: {archive}")
        else:
            assert url is not None
            if not url.startswith("https://"):
                raise ValueError("Only https:// URLs are supported for downloading the IFE sample archive")
            archive = tmp / "IFE_samplemodel.zip"
            urllib.request.urlretrieve(url, archive)

        actual_files = _stage_model(archive, tmp, verify_hashes)
        cfg_dir = tmp / "config"
        cfg_dir.mkdir(parents=True, exist_ok=True)
        (cfg_dir / "model.toml").write_text(
            '[reference_model]\n'
            'name = "In-Flight Entertainment System"\n'
            'capella_version = "7.1.0"\n'
            'entrypoint = "model/IFE_samplemodel/In-Flight Entertainment System/In-Flight Entertainment System.aird"\n'
            'manifest = "config/sample-model-manifest.json"\n'
            'policy = "reference_fixture"\n\n'
            '[workspace]\n'
            'work_directory = "work"\n'
            'reports_directory = "reports"\n',
            encoding="utf-8",
        )
        (cfg_dir / "sample-model-manifest.json").write_text(
            json.dumps({"project": "In-Flight Entertainment System", "files": actual_files}, indent=2, sort_keys=True) + "\n",
            encoding="utf-8",
        )
        _publish(tmp, target_root)
    return {
        "passed": True,
        "target_root": str(target_root),
        "file_count": len(actual_files),
        "hashes_verified": verify_hashes,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Fetch optional Eclipse Capella 7.1.0 IFE sample into examples/ife/")
    parser.add_argument("--from-capella", type=Path, help="Path to local Capella 7.1.0 installation directory")
    parser.add_argument("--zip", type=Path, dest="zip_path", help="Path to local IFE_samplemodel.zip archive")
    parser.add_argument("--url", help="HTTPS URL to IFE_samplemodel.zip archive")
    parser.add_argument("--target", type=Path, default=REPO_ROOT / "examples/ife", help="Destination project root")
    parser.add_argument("--skip-hash-check", action="store_true", help="Skip Capella 7.1.0 SHA-256 verification")
    args = parser.parse_args(argv)
    try:
        res = install_ife(
            args.target.resolve(),
            zip_path=args.zip_path,
            capella_dir=args.from_capella,
            url=args.url,
            verify_hashes=not args.skip_hash_check,
        )
        print(json.dumps(res, indent=2, sort_keys=True))
        return 0
    except Exception as exc:
        print(f"fetch_ife_example: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
