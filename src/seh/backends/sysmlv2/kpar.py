"""Clean-room OMG KerML / SysML v2 Project Archive (``.kpar``) loader, verifier, and builder.

A ``.kpar`` archive is a standard ZIP package (compatible with Sysand and the
OMG Systems Modeling API & Services project interchange specification) containing:
- ``.project.json`` — project identity (``name``, ``version``, ``description``, ``license``),
- ``.meta.json`` — interchange index (top-level package -> file path) and file checksums,
- ``.sysml`` and/or ``.kerml`` textual model source files.

Security and determinism guarantees:
- Rejects ZipSlip traversal (``..``, absolute paths, backslashes), symlinks,
  duplicate normalized entries, and oversized archives (> 64 MiB uncompressed).
- Verifies all checksums declared in ``.meta.json`` and every ``index`` target.
- Produces deterministic, byte-identical ``.kpar`` archives from a source folder.
"""
from __future__ import annotations

from dataclasses import dataclass
import hashlib
import json
from pathlib import Path, PurePosixPath
from typing import Any
import zipfile

from ...inspection import InspectionError
from .parser import parse_text

_MAX_UNCOMPRESSED_BYTES = 64 * 1024 * 1024  # 64 MiB safety limit
_FIXED_ZIP_TIME: tuple[int, int, int, int, int, int] = (2026, 1, 1, 0, 0, 0)
_ALLOWED_HASH_ALGS: dict[str, str] = {
    "SHA256": "sha256",
    "SHA-256": "sha256",
    "SHA512": "sha512",
    "SHA-512": "sha512",
    "SHA1": "sha1",
    "SHA-1": "sha1",
    "MD5": "md5",
}


@dataclass(frozen=True)
class KparProject:
    """Verified, in-memory representation of a KerML / SysML v2 ``.kpar`` archive."""

    path: Path
    name: str
    version: str
    archive_sha256: str
    project_meta: dict[str, Any]
    interchange_meta: dict[str, Any]
    member_hashes: dict[str, str]  # POSIX relative path -> SHA-256 hex
    sources: list[tuple[str, str]]  # deterministic sorted [(rel_path, utf8_text), ...]


def _validate_zip_member(info: zipfile.ZipInfo) -> str | None:
    """Validate one ZIP member against ZipSlip, symlinks, and invalid paths.

    Returns the normalized POSIX path for regular files, or ``None`` for directories.
    """
    raw = info.filename
    if info.is_dir():
        return None
    # Reject Unix symlinks stored in ZIP external_attr
    mode = (info.external_attr >> 16) & 0o170000
    if mode == 0o120000:
        raise InspectionError(f"Unsupported symlink entry in .kpar archive: '{raw}'")
    if "\\" in raw:
        raise InspectionError(f"Unsafe backslash path in .kpar archive: '{raw}'")
    if raw.startswith("/") or (len(raw) >= 2 and raw[1] == ":" and raw[0].isalpha()):
        raise InspectionError(f"Absolute path rejected in .kpar archive (ZipSlip): '{raw}'")
    pure = PurePosixPath(raw)
    if any(part in ("..", "") for part in pure.parts):
        raise InspectionError(f"Path traversal rejected in .kpar archive (ZipSlip): '{raw}'")
    return pure.as_posix()


def _strip_common_root(raw_files: dict[str, bytes]) -> dict[str, bytes]:
    """Strip an optional single top-level wrapper folder if ``.project.json`` lives directly inside it."""
    if ".project.json" in raw_files:
        return raw_files
    prefixes = {p.split("/", 1)[0] for p in raw_files if "/" in p}
    if len(prefixes) == 1:
        prefix = next(iter(prefixes)) + "/"
        if all(p.startswith(prefix) for p in raw_files) and (prefix + ".project.json") in raw_files:
            return {p[len(prefix) :]: data for p, data in raw_files.items()}
    return raw_files


def _digest_bytes(data: bytes, algorithm: str) -> str:
    alg_key = _ALLOWED_HASH_ALGS.get(algorithm.strip().upper())
    if alg_key is None:
        raise InspectionError(f"Unsupported checksum algorithm '{algorithm}' in .kpar .meta.json")
    return hashlib.new(alg_key, data).hexdigest()


def read_kpar(kpar_path: Path) -> KparProject:
    """Open, security-check, checksum-verify, and load a ``.kpar`` archive into memory."""
    path = kpar_path.resolve()
    if not path.is_file():
        raise InspectionError(f".kpar archive does not exist: {path}")

    raw_archive = path.read_bytes()
    archive_sha256 = hashlib.sha256(raw_archive).hexdigest()

    try:
        zf = zipfile.ZipFile(path, "r")
    except zipfile.BadZipFile as exc:
        raise InspectionError(f"Invalid .kpar ZIP archive '{path.name}': {exc}") from exc

    raw_files: dict[str, bytes] = {}
    total_size = 0
    with zf:
        for info in zf.infolist():
            norm = _validate_zip_member(info)
            if norm is None:
                continue
            if norm in raw_files:
                raise InspectionError(f"Duplicate entry '{norm}' in .kpar archive '{path.name}'")
            total_size += info.file_size
            if total_size > _MAX_UNCOMPRESSED_BYTES:
                raise InspectionError(f".kpar archive '{path.name}' exceeds {_MAX_UNCOMPRESSED_BYTES} byte limit")
            data = zf.read(info)
            if len(data) > _MAX_UNCOMPRESSED_BYTES:
                raise InspectionError(f".kpar member '{norm}' exceeds {_MAX_UNCOMPRESSED_BYTES} byte limit")
            raw_files[norm] = data

    files = _strip_common_root(raw_files)

    if ".project.json" not in files:
        raise InspectionError(f".kpar archive '{path.name}' is missing required '.project.json'")

    try:
        project_meta = json.loads(files[".project.json"].decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise InspectionError(f"Invalid '.project.json' in '{path.name}': {exc}") from exc
    if not isinstance(project_meta, dict) or not str(project_meta.get("name", "")).strip():
        raise InspectionError(f"'.project.json' in '{path.name}' must be an object with a non-empty 'name'")

    interchange_meta: dict[str, Any] = {}
    if ".meta.json" in files:
        try:
            parsed_meta = json.loads(files[".meta.json"].decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise InspectionError(f"Invalid '.meta.json' in '{path.name}': {exc}") from exc
        if not isinstance(parsed_meta, dict):
            raise InspectionError(f"'.meta.json' in '{path.name}' must be a JSON object")
        interchange_meta = parsed_meta

        # Verify declared checksums
        checksums = interchange_meta.get("checksum")
        if isinstance(checksums, dict):
            for rel_member, spec in sorted(checksums.items()):
                norm_member = PurePosixPath(str(rel_member)).as_posix()
                if norm_member not in files:
                    raise InspectionError(
                        f"KPAR checksum target '{norm_member}' listed in .meta.json is missing from '{path.name}'"
                    )
                if isinstance(spec, dict):
                    expected_hex = str(spec.get("value", "")).strip().lower()
                    alg = str(spec.get("algorithm", "SHA256"))
                elif isinstance(spec, str):
                    expected_hex = spec.strip().lower()
                    alg = "SHA256"
                else:
                    raise InspectionError(f"Invalid checksum entry for '{norm_member}' in .meta.json")
                actual_hex = _digest_bytes(files[norm_member], alg).lower()
                if actual_hex != expected_hex:
                    raise InspectionError(
                        f"KPAR checksum mismatch for '{norm_member}' in '{path.name}': "
                        f"expected {expected_hex[:16]}..., got {actual_hex[:16]}..."
                    )

        # Verify declared index entries exist
        index_map = interchange_meta.get("index")
        if isinstance(index_map, dict):
            for pkg_name, rel_member in sorted(index_map.items()):
                norm_member = PurePosixPath(str(rel_member)).as_posix()
                if norm_member not in files:
                    raise InspectionError(
                        f"KPAR index entry '{pkg_name}' points to missing file '{norm_member}' in '{path.name}'"
                    )

    member_hashes = {
        rel: hashlib.sha256(data).hexdigest()
        for rel, data in sorted(files.items())
    }

    sources: list[tuple[str, str]] = []
    for rel, data in sorted(files.items()):
        suffix = PurePosixPath(rel).suffix.lower()
        if suffix in (".sysml", ".kerml"):
            try:
                sources.append((rel, data.decode("utf-8")))
            except UnicodeDecodeError as exc:
                raise InspectionError(f"Non-UTF-8 source file '{rel}' in .kpar archive '{path.name}': {exc}") from exc

    if not sources:
        raise InspectionError(f".kpar archive '{path.name}' contains no .sysml or .kerml source files")

    return KparProject(
        path=path,
        name=str(project_meta["name"]).strip(),
        version=str(project_meta.get("version", "0.0.0")).strip(),
        archive_sha256=archive_sha256,
        project_meta=project_meta,
        interchange_meta=interchange_meta,
        member_hashes=member_hashes,
        sources=sources,
    )


def verify_kpar(kpar_path: Path) -> dict[str, Any]:
    """Verify a ``.kpar`` archive and return a JSON-serializable verification summary."""
    proj = read_kpar(kpar_path)
    return {
        "valid": True,
        "name": proj.name,
        "version": proj.version,
        "archive_sha256": proj.archive_sha256,
        "file_count": len(proj.member_hashes),
        "source_files": [rel for rel, _ in proj.sources],
        "checksums_verified": bool(proj.interchange_meta.get("checksum")),
    }


def kpar_verified_hashes(kpar: KparProject) -> dict[str, str]:
    """Build a deterministic hash dictionary covering both the ``.kpar`` archive and its internal members."""
    out: dict[str, str] = {kpar.path.name: kpar.archive_sha256}
    for rel, sha in sorted(kpar.member_hashes.items()):
        out[f"{kpar.path.name}!/{rel}"] = sha
    return out


def create_kpar(
    source_dir: Path,
    dest_kpar: Path,
    *,
    name: str,
    version: str = "0.1.0",
    description: str = "",
    license_id: str = "Apache-2.0",
    created: str = "2026-01-01T00:00:00Z",
) -> KparProject:
    """Package all ``.sysml`` and ``.kerml`` files under ``source_dir`` into a deterministic ``.kpar`` archive."""
    src_root = source_dir.resolve()
    if not src_root.is_dir():
        raise InspectionError(f"Source directory does not exist: {src_root}")

    src_files = sorted(
        (p for p in src_root.rglob("*") if p.is_file() and p.suffix.lower() in (".sysml", ".kerml")),
        key=lambda p: p.relative_to(src_root).as_posix(),
    )
    if not src_files:
        raise InspectionError(f"No .sysml or .kerml files found under {src_root}")

    project_meta: dict[str, Any] = {
        "name": name,
        "version": version,
        "description": description,
        "license": license_id,
        "usage": [],
    }
    index_map: dict[str, str] = {}
    checksum_map: dict[str, dict[str, str]] = {}
    file_payloads: list[tuple[str, bytes]] = []

    for fpath in src_files:
        rel = fpath.relative_to(src_root).as_posix()
        raw = fpath.read_bytes()
        text = raw.decode("utf-8")
        checksum_map[rel] = {"value": hashlib.sha256(raw).hexdigest(), "algorithm": "SHA256"}
        parsed = parse_text(text, rel)
        for node in parsed.nodes:
            if node.kind == "package" and node.name:
                index_map[node.name] = rel
        file_payloads.append((rel, raw))

    interchange_meta: dict[str, Any] = {
        "index": dict(sorted(index_map.items())),
        "created": created,
        "metamodel": "https://www.omg.org/spec/SysML/20250201",
        "includesDerived": False,
        "includesImplied": False,
        "checksum": dict(sorted(checksum_map.items())),
    }

    dest = dest_kpar.resolve()
    dest.parent.mkdir(parents=True, exist_ok=True)

    proj_bytes = (json.dumps(project_meta, indent=2, sort_keys=True) + "\n").encode("utf-8")
    meta_bytes = (json.dumps(interchange_meta, indent=2, sort_keys=True) + "\n").encode("utf-8")

    all_entries: list[tuple[str, bytes]] = [
        (".meta.json", meta_bytes),
        (".project.json", proj_bytes),
        *file_payloads,
    ]

    with zipfile.ZipFile(dest, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for arcname, data in all_entries:
            zi = zipfile.ZipInfo(filename=arcname, date_time=_FIXED_ZIP_TIME)
            zi.compress_type = zipfile.ZIP_DEFLATED
            zi.external_attr = 0o644 << 16
            zf.writestr(zi, data)

    return read_kpar(dest)
