"""Cross-platform deterministic builder for SEH Capella 7.1.0 OSGi plugins.

Builds reproducible JARs (fixed ZIP timestamps, sorted entries) for:
- ``seh.validation.session_1.0.0.jar`` (tools/session-validation)
- ``seh.diagrams_1.0.0.jar`` (tools/native-diagrams)

Works identically on Windows and Linux and emits ``plugins-manifest.json``
with SHA-256 checksums of every source file and built JAR.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
from typing import Any
import zipfile

REPO_ROOT = Path(__file__).resolve().parents[1]
FIXED_ZIP_TIME = (1980, 1, 1, 0, 0, 0)

DIAGRAM_LIB_PATTERN = re.compile(
    r"^(org\.eclipse\.(core\.(resources|runtime|jobs|commands)"
    r"|equinox\.(common|app|registry|preferences)|osgi|gmf\.runtime\.notation"
    r"|emf\.(common|ecore|edit|transaction|ecore\.xmi)"
    r"|sirius(\.common|\.model|\.ui|\.diagram|\.diagram\.model|\.diagram\.ui)?"
    r"|ui|ui\.workbench|jface)"
    r"|org\.polarsys\.capella\.core\.(commandline\.core(\.ui)?|validation\.commandline|sirius\.analysis))_"
)

PLUGINS: tuple[dict[str, Any], ...] = (
    {
        "bundle_id": "seh.validation.session",
        "version": "1.0.0",
        "source_dir": "tools/session-validation",
        "java_file": "SessionValidation.java",
        "use_all_plugins": True,
    },
    {
        "bundle_id": "seh.diagrams",
        "version": "1.0.0",
        "source_dir": "tools/native-diagrams",
        "java_file": "Diagrams.java",
        "use_all_plugins": False,
    },
)


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _find_javac(capella_dir: Path) -> Path:
    for rel in ("jre/bin/javac.exe", "jre/bin/javac", "jdk/bin/javac.exe", "jdk/bin/javac"):
        candidate = capella_dir / rel
        if candidate.is_file():
            return candidate
    raise FileNotFoundError(f"Bundled JDK javac not found under {capella_dir}")


def _classpath_for(plugins_dir: Path, use_all: bool) -> str:
    if use_all:
        return str(plugins_dir / "*")
    jars = sorted(plugins_dir.glob("*.jar"), key=lambda p: p.name)
    jars = [p for p in jars if DIAGRAM_LIB_PATTERN.match(p.name)]
    if not jars:
        raise RuntimeError(f"No matching Capella plugin JARs found in {plugins_dir}")
    return os.pathsep.join(str(p) for p in jars)


def _write_deterministic_jar(
    jar_path: Path,
    manifest_path: Path,
    plugin_xml_path: Path,
    classes_dir: Path,
) -> None:
    """Package an OSGi JAR with fixed timestamps and sorted entries for reproducible SHA-256."""
    jar_path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=jar_path.parent, prefix=".seh-jar-") as tmp:
        staged = Path(tmp) / jar_path.name
        with zipfile.ZipFile(staged, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=9) as zf:
            def add_bytes(arcname: str, data: bytes) -> None:
                info = zipfile.ZipInfo(filename=arcname, date_time=FIXED_ZIP_TIME)
                info.compress_type = zipfile.ZIP_DEFLATED
                info.external_attr = 0o100644 << 16
                zf.writestr(info, data)

            # META-INF/MANIFEST.MF first per JAR specification.
            manifest_bytes = manifest_path.read_bytes().replace(b"\r\n", b"\n")
            if not manifest_bytes.endswith(b"\n"):
                manifest_bytes += b"\n"
            add_bytes("META-INF/MANIFEST.MF", manifest_bytes)
            add_bytes("plugin.xml", plugin_xml_path.read_bytes().replace(b"\r\n", b"\n"))

            class_files = sorted(
                (p for p in classes_dir.rglob("*") if p.is_file()),
                key=lambda p: p.relative_to(classes_dir).as_posix(),
            )
            for cf in class_files:
                add_bytes(cf.relative_to(classes_dir).as_posix(), cf.read_bytes())
        staged.replace(jar_path)


def _detect_capella_version(plugins_dir: Path) -> str:
    matches = sorted(plugins_dir.glob("org.polarsys.capella.core.validation.commandline_*.jar"))
    if not matches:
        raise RuntimeError(f"Capella validation plugin not found in {plugins_dir}")
    stem = matches[0].stem
    return stem.split("_", 1)[1] if "_" in stem else stem


def build_all(
    capella_dir: Path,
    output_dir: Path,
    *,
    repo_root: Path = REPO_ROOT,
    install_into: Path | None = None,
) -> dict[str, Any]:
    """Compile and package both SEH OSGi plugins deterministically."""
    capella_res = capella_dir.resolve()
    plugins_dir = capella_res / "plugins"
    if not plugins_dir.is_dir():
        raise FileNotFoundError(f"Capella plugins directory not found: {plugins_dir}")

    javac = _find_javac(capella_res)
    capella_ver = _detect_capella_version(plugins_dir)
    if not capella_ver.startswith("7.1.0"):
        raise RuntimeError(f"Expected Capella 7.1.0, found {capella_ver}")

    ver_proc = subprocess.run([str(javac), "-version"], capture_output=True, text=True, check=True)
    javac_ver = (ver_proc.stdout or ver_proc.stderr).strip()

    output_dir.mkdir(parents=True, exist_ok=True)
    manifest_plugins: dict[str, Any] = {}

    for spec in PLUGINS:
        bundle_id = str(spec["bundle_id"])
        bundle_ver = str(spec["version"])
        src_dir = repo_root / str(spec["source_dir"])
        java_file = src_dir / str(spec["java_file"])
        manifest_file = src_dir / "MANIFEST.MF"
        plugin_xml = src_dir / "plugin.xml"
        jar_name = f"{bundle_id}_{bundle_ver}.jar"
        jar_out = output_dir / jar_name

        classpath = _classpath_for(plugins_dir, bool(spec["use_all_plugins"]))
        with tempfile.TemporaryDirectory(prefix=".seh-javac-") as tmp:
            classes = Path(tmp) / "classes"
            classes.mkdir()
            cp_args: list[str]
            if spec["use_all_plugins"]:
                cp_args = ["-classpath", classpath]
            else:
                argfile = Path(tmp) / "javac.args"
                cp_escaped = classpath.replace("\\", "\\\\").replace('"', '\\"')
                argfile.write_text(f'-classpath\n"{cp_escaped}"\n', encoding="utf-8")
                cp_args = [f"@{argfile}"]
            cmd = [
                str(javac),
                "-encoding",
                "UTF-8",
                "-proc:none",
                "--release",
                "17",
                *cp_args,
                "-d",
                str(classes),
                str(java_file),
            ]
            proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
            if proc.returncode != 0:
                raise RuntimeError(f"javac failed for {java_file.name}:\n{proc.stderr}\n{proc.stdout}")
            _write_deterministic_jar(jar_out, manifest_file, plugin_xml, classes)

        bundles_info_line = f"{bundle_id},{bundle_ver},plugins/{jar_name},4,false"
        manifest_plugins[bundle_id] = {
            "version": bundle_ver,
            "jar": jar_name,
            "sha256": _sha256(jar_out),
            "bundles_info_line": bundles_info_line,
            "sources": {
                java_file.relative_to(repo_root).as_posix(): _sha256(java_file),
                manifest_file.relative_to(repo_root).as_posix(): _sha256(manifest_file),
                plugin_xml.relative_to(repo_root).as_posix(): _sha256(plugin_xml),
            },
        }

        if install_into is not None:
            target_plugins = install_into.resolve() / "plugins"
            target_plugins.mkdir(parents=True, exist_ok=True)
            (target_plugins / jar_name).write_bytes(jar_out.read_bytes())
            cfg = install_into.resolve() / "configuration/org.eclipse.equinox.simpleconfigurator/bundles.info"
            if cfg.is_file():
                existing = cfg.read_text(encoding="ascii", errors="replace").splitlines()
                if not any(line.startswith(bundle_id + ",") for line in existing):
                    existing.append(bundles_info_line)
                    cfg.write_text("\n".join(existing) + "\n", encoding="ascii")

    manifest: dict[str, Any] = {
        "schema_version": 1,
        "java_release": 17,
        "javac_version": javac_ver,
        "capella_validation_plugin": capella_ver,
        "plugins": manifest_plugins,
    }
    manifest_out = output_dir / "plugins-manifest.json"
    manifest_out.write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return manifest


def verify_manifest(output_dir: Path) -> dict[str, Any]:
    """Verify built JARs in ``output_dir`` match their pinned SHA-256 digests."""
    manifest_path = output_dir / "plugins-manifest.json"
    if not manifest_path.is_file():
        raise FileNotFoundError(f"Plugin manifest not found: {manifest_path}")
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    errors: list[str] = []
    for bundle_id, info in manifest.get("plugins", {}).items():
        jar_path = output_dir / info["jar"]
        if not jar_path.is_file():
            errors.append(f"Missing JAR for {bundle_id}: {jar_path}")
            continue
        actual = _sha256(jar_path)
        if actual != info["sha256"]:
            errors.append(f"SHA-256 mismatch for {bundle_id}: expected {info['sha256']}, got {actual}")
    return {"passed": not errors, "errors": errors, "plugin_count": len(manifest.get("plugins", {}))}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Build or verify deterministic SEH Capella 7.1.0 OSGi plugins")
    parser.add_argument("--capella-dir", type=Path, help="Capella 7.1.0 installation directory")
    parser.add_argument("--output-dir", type=Path, required=True, help="Directory for built JARs and plugins-manifest.json")
    parser.add_argument("--install-into", type=Path, help="Optional isolated Capella copy to install JARs & bundles.info")
    parser.add_argument("--verify", action="store_true", help="Verify existing JARs against plugins-manifest.json")
    args = parser.parse_args(argv)

    try:
        if args.verify:
            result = verify_manifest(args.output_dir)
            print(json.dumps(result, indent=2, sort_keys=True))
            return 0 if result["passed"] else 1
        if not args.capella_dir:
            raise ValueError("--capella-dir is required unless --verify is passed")
        manifest = build_all(args.capella_dir, args.output_dir, install_into=args.install_into)
        print(json.dumps(manifest, indent=2, sort_keys=True))
        return 0
    except Exception as exc:
        print(f"build_plugins: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
