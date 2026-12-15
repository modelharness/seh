"""Tamper-evident hash-chained audit ledger, OpenSSH cryptographic signing,
baseline promotion manifests, and native validation PR comment formatting.

Zero external Python dependencies: cryptographic signing uses standard OpenSSH
``ssh-keygen -Y sign`` / ``ssh-keygen -Y verify`` (built into Windows 10/11,
Linux, and macOS).
"""
from __future__ import annotations

from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import shutil
import subprocess
import tempfile
from typing import Any

from . import evidence, lifecycle, native as native_mod
from .inspection import InspectionError, inside

CHAIN_REL_PATH = "runs/audit-chain.jsonl"
GENESIS_HASH = "0" * 64
SSHSIG_NAMESPACE = "seh-attestation"


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _sha256_bytes(blob: bytes) -> str:
    return hashlib.sha256(blob).hexdigest()


def _sha256_file(path: Path) -> str:
    return _sha256_bytes(path.read_bytes())


def _canonical_entry_hash(entry: dict[str, Any]) -> str:
    body = {k: v for k, v in entry.items() if k != "entry_sha256"}
    return evidence.digest(body)


def _ssh_keygen_bin() -> str:
    exe = shutil.which("ssh-keygen")
    if not exe:
        raise InspectionError("OpenSSH ssh-keygen is required for cryptographic signing/verification")
    return exe


def _read_chain_lines(chain_path: Path) -> list[dict[str, Any]]:
    if not chain_path.is_file():
        return []
    entries: list[dict[str, Any]] = []
    for line_no, raw in enumerate(chain_path.read_text(encoding="utf-8").splitlines(), 1):
        line = raw.strip()
        if not line:
            continue
        try:
            obj = json.loads(line)
        except json.JSONDecodeError as exc:
            raise InspectionError(f"Audit chain corrupted at line {line_no}: {exc}") from exc
        if not isinstance(obj, dict):
            raise InspectionError(f"Audit chain entry at line {line_no} must be a JSON object")
        entries.append(obj)
    return entries


def _write_chain_atomic(chain_path: Path, entries: list[dict[str, Any]]) -> None:
    chain_path.parent.mkdir(parents=True, exist_ok=True)
    text = "".join(json.dumps(e, sort_keys=True, separators=(",", ":")) + "\n" for e in entries)
    with tempfile.TemporaryDirectory(dir=chain_path.parent, prefix=".seh-chain-") as tmp:
        staged = Path(tmp) / "audit-chain.jsonl"
        staged.write_text(text, encoding="utf-8")
        staged.replace(chain_path)


def append_entry(
    root: Path,
    *,
    event_type: str,
    run_id: str,
    payload_path: Path,
    signature_path: Path | None = None,
    timestamp_utc: str | None = None,
) -> dict[str, Any]:
    """Append one tamper-evident hash-chained entry to ``runs/audit-chain.jsonl``."""
    if event_type not in ("run", "review", "baseline_promotion"):
        raise InspectionError(f"Unsupported audit event_type: {event_type}")
    resolved_payload = inside(root, str(payload_path)) if not payload_path.is_absolute() else payload_path.resolve()
    if not resolved_payload.is_relative_to(root.resolve()) or not resolved_payload.is_file():
        raise InspectionError(f"Audit payload file not found inside repository: {payload_path}")

    sig_rel: str | None = None
    if signature_path is not None:
        resolved_sig = inside(root, str(signature_path)) if not signature_path.is_absolute() else signature_path.resolve()
        if not resolved_sig.is_relative_to(root.resolve()) or not resolved_sig.is_file():
            raise InspectionError(f"Signature file not found inside repository: {signature_path}")
        sig_rel = resolved_sig.relative_to(root.resolve()).as_posix()

    chain_path = root.resolve() / CHAIN_REL_PATH
    entries = _read_chain_lines(chain_path)
    if entries:
        last = entries[-1]
        if last.get("entry_sha256") != _canonical_entry_hash(last):
            raise InspectionError("Existing audit chain head is corrupted; refusing to append")
        prev_hash = str(last["entry_sha256"])
        seq = int(last.get("seq", len(entries))) + 1
    else:
        prev_hash = GENESIS_HASH
        seq = 1

    entry: dict[str, Any] = {
        "schema_version": 1,
        "seq": seq,
        "timestamp_utc": timestamp_utc or _utc_now(),
        "event_type": event_type,
        "run_id": run_id,
        "payload_path": resolved_payload.relative_to(root.resolve()).as_posix(),
        "payload_sha256": _sha256_file(resolved_payload),
        "signature_path": sig_rel,
        "previous_entry_sha256": prev_hash,
    }
    entry["entry_sha256"] = _canonical_entry_hash(entry)
    entries.append(entry)
    _write_chain_atomic(chain_path, entries)
    return entry


def init_chain(root: Path) -> dict[str, Any]:
    """Initialize ``runs/audit-chain.jsonl`` from existing historical runs and reviews."""
    root_res = root.resolve()
    chain_path = root_res / CHAIN_REL_PATH
    if chain_path.exists():
        raise InspectionError(f"Audit chain already exists: {CHAIN_REL_PATH}")

    runs_dir = root_res / "runs"
    discovered: list[tuple[str, str, str, Path, Path | None]] = []
    if runs_dir.is_dir():
        for run_json in sorted(runs_dir.glob("*/run.json")):
            doc = json.loads(run_json.read_text(encoding="utf-8"))
            run_id = str(doc.get("run_id") or run_json.parent.name)
            ts = str(doc.get("finished_at") or doc.get("started_at") or "1970-01-01T00:00:00+00:00")
            discovered.append((ts, "0_run", run_id, run_json, None))
            rev_dir = run_json.parent / "reviews"
            if rev_dir.is_dir():
                for rev_json in sorted(rev_dir.glob("*.json")):
                    rdoc = json.loads(rev_json.read_text(encoding="utf-8"))
                    rts = str(rdoc.get("created_at") or ts)
                    sig_candidate = Path(str(rev_json) + ".sig")
                    discovered.append((rts, "1_review", run_id, rev_json, sig_candidate if sig_candidate.is_file() else None))

    discovered.sort(key=lambda item: (item[0], item[1], item[3].as_posix()))
    entries: list[dict[str, Any]] = []
    prev_hash = GENESIS_HASH
    for seq, (ts, kind_tag, run_id, payload_path, sig_path) in enumerate(discovered, 1):
        event_type = "run" if kind_tag == "0_run" else "review"
        entry: dict[str, Any] = {
            "schema_version": 1,
            "seq": seq,
            "timestamp_utc": ts,
            "event_type": event_type,
            "run_id": run_id,
            "payload_path": payload_path.relative_to(root_res).as_posix(),
            "payload_sha256": _sha256_file(payload_path),
            "signature_path": sig_path.relative_to(root_res).as_posix() if sig_path else None,
            "previous_entry_sha256": prev_hash,
        }
        entry["entry_sha256"] = _canonical_entry_hash(entry)
        prev_hash = entry["entry_sha256"]
        entries.append(entry)

    _write_chain_atomic(chain_path, entries)
    return {
        "passed": True,
        "chain_path": CHAIN_REL_PATH,
        "entries_written": len(entries),
        "chain_head": prev_hash if entries else GENESIS_HASH,
    }


def sign_file(
    payload_path: Path,
    private_key_path: Path,
    *,
    namespace: str = SSHSIG_NAMESPACE,
) -> dict[str, Any]:
    """Create a detached OpenSSH ``SSHSIG`` armored signature (``<payload>.sig``)."""
    if not payload_path.is_file():
        raise InspectionError(f"Payload file not found: {payload_path}")
    if not private_key_path.is_file():
        raise InspectionError(f"Signing private key not found: {private_key_path}")

    ssh_keygen = _ssh_keygen_bin()
    sig_target = Path(str(payload_path) + ".sig")
    if sig_target.exists():
        raise InspectionError(f"Signature file already exists: {sig_target}")

    payload_bytes = payload_path.read_bytes()
    with tempfile.TemporaryDirectory(dir=payload_path.parent, prefix=".seh-sign-") as tmp:
        staged_payload = Path(tmp) / payload_path.name
        staged_payload.write_bytes(payload_bytes)
        proc = subprocess.run(
            [ssh_keygen, "-Y", "sign", "-f", str(private_key_path), "-n", namespace, str(staged_payload)],
            capture_output=True,
            text=True,
            check=False,
        )
        if proc.returncode != 0:
            raise InspectionError(f"OpenSSH signing failed: {proc.stderr.strip() or proc.stdout.strip()}")
        staged_sig = Path(str(staged_payload) + ".sig")
        if not staged_sig.is_file():
            raise InspectionError("OpenSSH did not emit expected .sig file")
        sig_bytes = staged_sig.read_bytes()
        staged_sig.replace(sig_target)

    # Best-effort public key fingerprint for audit metadata.
    fp_proc = subprocess.run(
        [ssh_keygen, "-lf", str(private_key_path)],
        capture_output=True,
        text=True,
        check=False,
    )
    fingerprint = fp_proc.stdout.strip().split()[1] if fp_proc.returncode == 0 and len(fp_proc.stdout.split()) >= 2 else None

    return {
        "scheme": "openssh-sshsig",
        "namespace": namespace,
        "payload_path": str(payload_path),
        "payload_sha256": _sha256_bytes(payload_bytes),
        "signature_path": str(sig_target),
        "signature_sha256": _sha256_bytes(sig_bytes),
        "signer_fingerprint": fingerprint,
    }


def verify_signature(
    payload_path: Path,
    signature_path: Path,
    allowed_signers_path: Path,
    *,
    principal: str | None = None,
    namespace: str = SSHSIG_NAMESPACE,
) -> dict[str, Any]:
    """Verify a detached OpenSSH ``SSHSIG`` signature against an ``allowed_signers`` file."""
    for label, path in (
        ("Payload", payload_path),
        ("Signature", signature_path),
        ("Allowed signers", allowed_signers_path),
    ):
        if not path.is_file():
            raise InspectionError(f"{label} file not found: {path}")

    ssh_keygen = _ssh_keygen_bin()
    payload_bytes = payload_path.read_bytes()

    resolved_principal = principal
    if not resolved_principal:
        find_proc = subprocess.run(
            [ssh_keygen, "-Y", "find-principals", "-f", str(allowed_signers_path), "-s", str(signature_path)],
            capture_output=True,
            text=True,
            check=False,
        )
        if find_proc.returncode != 0 or not find_proc.stdout.strip():
            return {
                "passed": False,
                "scheme": "openssh-sshsig",
                "namespace": namespace,
                "principal": None,
                "payload_sha256": _sha256_bytes(payload_bytes),
                "detail": find_proc.stderr.strip() or "Signer key not found in allowed_signers",
            }
        resolved_principal = find_proc.stdout.strip().splitlines()[0].strip()

    ver_proc = subprocess.run(
        [
            ssh_keygen,
            "-Y",
            "verify",
            "-f",
            str(allowed_signers_path),
            "-I",
            resolved_principal,
            "-n",
            namespace,
            "-s",
            str(signature_path),
        ],
        input=payload_bytes,
        capture_output=True,
        check=False,
    )
    passed = ver_proc.returncode == 0
    detail = (ver_proc.stdout.decode("utf-8", errors="replace") + ver_proc.stderr.decode("utf-8", errors="replace")).strip()
    return {
        "passed": passed,
        "scheme": "openssh-sshsig",
        "namespace": namespace,
        "principal": resolved_principal,
        "payload_sha256": _sha256_bytes(payload_bytes),
        "detail": detail,
    }


def verify_chain(
    root: Path,
    *,
    allowed_signers: Path | None = None,
    require_signatures_for_reviews: bool = False,
) -> dict[str, Any]:
    """Verify hash continuity, payload digests, and optional SSH signatures across ``runs/audit-chain.jsonl``."""
    root_res = root.resolve()
    chain_path = root_res / CHAIN_REL_PATH
    if not chain_path.is_file():
        return {
            "passed": False,
            "chain_path": CHAIN_REL_PATH,
            "chain_head": None,
            "entries_checked": 0,
            "verified_signatures": 0,
            "errors": [f"Audit chain not found: {CHAIN_REL_PATH}. Run 'seh init-audit-chain' to initialize."],
            "unchained_artifacts": [],
        }

    try:
        entries = _read_chain_lines(chain_path)
    except InspectionError as exc:
        return {
            "passed": False,
            "chain_path": CHAIN_REL_PATH,
            "chain_head": None,
            "entries_checked": 0,
            "verified_signatures": 0,
            "errors": [str(exc)],
            "unchained_artifacts": [],
        }

    errors: list[str] = []
    verified_sigs = 0
    chained_payloads: set[str] = set()
    prev_hash = GENESIS_HASH

    for idx, entry in enumerate(entries, 1):
        if entry.get("seq") != idx:
            errors.append(f"Entry {idx}: expected seq {idx}, found {entry.get('seq')}")
        if entry.get("previous_entry_sha256") != prev_hash:
            errors.append(f"Entry {idx} ({entry.get('run_id')}): broken previous_entry_sha256 link")
        expected_hash = _canonical_entry_hash(entry)
        if entry.get("entry_sha256") != expected_hash:
            errors.append(f"Entry {idx} ({entry.get('run_id')}): entry_sha256 tampered")
        prev_hash = str(entry.get("entry_sha256", ""))

        rel_payload = str(entry.get("payload_path", ""))
        chained_payloads.add(rel_payload)
        try:
            payload_file = inside(root_res, rel_payload)
        except InspectionError as exc:
            errors.append(f"Entry {idx}: invalid payload_path ({exc})")
            continue
        if not payload_file.is_file():
            errors.append(f"Entry {idx}: missing payload file {rel_payload}")
            continue
        actual_sha = _sha256_file(payload_file)
        if actual_sha != entry.get("payload_sha256"):
            errors.append(f"Entry {idx}: payload SHA-256 mismatch for {rel_payload} (tampered after recording)")

        sig_rel = entry.get("signature_path")
        if require_signatures_for_reviews and entry.get("event_type") in ("review", "baseline_promotion") and not sig_rel:
            errors.append(f"Entry {idx} ({entry.get('event_type')}): missing required cryptographic signature")
        if sig_rel:
            try:
                sig_file = inside(root_res, str(sig_rel))
            except InspectionError as exc:
                errors.append(f"Entry {idx}: invalid signature_path ({exc})")
                continue
            if not sig_file.is_file():
                errors.append(f"Entry {idx}: missing signature file {sig_rel}")
            elif allowed_signers is not None:
                res = verify_signature(payload_file, sig_file, allowed_signers)
                if res["passed"]:
                    verified_sigs += 1
                else:
                    errors.append(f"Entry {idx}: signature verification failed for {rel_payload}: {res['detail']}")

    # Report any unchained runs/reviews under runs/.
    unchained: list[str] = []
    runs_dir = root_res / "runs"
    if runs_dir.is_dir():
        for artifact in sorted(list(runs_dir.glob("*/run.json")) + list(runs_dir.glob("*/reviews/*.json"))):
            rel = artifact.relative_to(root_res).as_posix()
            if rel not in chained_payloads:
                unchained.append(rel)

    return {
        "passed": not errors,
        "chain_path": CHAIN_REL_PATH,
        "chain_head": entries[-1]["entry_sha256"] if entries else GENESIS_HASH,
        "entries_checked": len(entries),
        "verified_signatures": verified_sigs,
        "errors": errors,
        "unchained_artifacts": unchained,
    }


def promote_baseline(
    root: Path,
    run_id: str,
    output_path: Path,
    *,
    reviewer: str,
    rationale: str,
    sign_key: Path | None = None,
) -> dict[str, Any]:
    """Create an immutable, hash-bound baseline promotion manifest for an accepted run."""
    from . import workflow

    if not reviewer.strip() or not rationale.strip():
        raise InspectionError("Reviewer and rationale are required for baseline promotion")

    root_res = root.resolve()
    target = inside(root_res, str(output_path)) if not output_path.is_absolute() else output_path.resolve()
    if not target.is_relative_to(root_res):
        raise InspectionError("Baseline promotion manifest must reside inside the repository")
    if target.exists():
        raise InspectionError(f"Baseline promotion manifest already exists: {target}")

    shown = workflow.show(root_res, run_id)
    run_rec = shown["run"]
    reviews: list[dict[str, Any]] = shown["reviews"]

    if not run_rec.get("passed") or not run_rec.get("destination"):
        raise InspectionError("Only a passed run with an applied destination workcopy can be promoted")

    accepted = [
        rev
        for rev in reviews
        if rev.get("outcome") == "accepted_baseline"
        and (rev.get("native_validation") or {}).get("status") == "no_errors"
    ]
    if not accepted:
        raise InspectionError(
            "Baseline promotion requires an 'accepted_baseline' review backed by a 'no_errors' native comparison"
        )
    latest_accepted = accepted[-1]

    dest_name = str(run_rec["destination"])
    dest_folder, _, dest_hashes = lifecycle.load_state(root_res, dest_name)
    app_receipt = json.loads((dest_folder / "application.json").read_text(encoding="utf-8"))
    if evidence.digest(app_receipt) != run_rec.get("application_digest"):
        raise InspectionError("Destination application receipt does not match the reviewed run")

    rev_file = workflow.run_folder(root_res, run_id) / "reviews" / (latest_accepted["review_id"] + ".json")
    native_info = latest_accepted["native_validation"]
    native_report_path = inside(root_res, native_info["path"])
    native_doc = json.loads(native_report_path.read_bytes())
    native_mod.verify_report(native_report_path, native_doc, run_rec["input_revision"], evidence.digest(dest_hashes))

    chain_path = root_res / CHAIN_REL_PATH
    chain_entries = _read_chain_lines(chain_path)
    chain_head = chain_entries[-1]["entry_sha256"] if chain_entries else None

    manifest: dict[str, Any] = {
        "schema_version": 1,
        "kind": "seh_baseline_promotion",
        "run_id": run_id,
        "workcopy": dest_name,
        "input_revision": run_rec["input_revision"],
        "output_revision": evidence.digest(dest_hashes),
        "proposal_digest": run_rec["proposal_digest"],
        "evidence_digest": run_rec["evidence_digest"],
        "application_digest": run_rec["application_digest"],
        "accepted_review_id": latest_accepted["review_id"],
        "accepted_review_sha256": _sha256_file(rev_file),
        "native_validation": native_info,
        "audit_chain_head_before_promotion": chain_head,
        "promoted_by": reviewer.strip(),
        "rationale": rationale.strip(),
        "promoted_at": _utc_now(),
    }

    target.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=target.parent, prefix=".seh-promote-") as tmp:
        staged = Path(tmp) / "manifest.json"
        staged.write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        staged.replace(target)

    sig_info: dict[str, Any] | None = None
    sig_path: Path | None = None
    if sign_key is not None:
        sig_info = sign_file(target, sign_key)
        sig_path = Path(sig_info["signature_path"])

    chain_entry = append_entry(
        root_res,
        event_type="baseline_promotion",
        run_id=run_id,
        payload_path=target,
        signature_path=sig_path,
    )

    return {
        "passed": True,
        "manifest_path": target.relative_to(root_res).as_posix(),
        "manifest_sha256": _sha256_file(target),
        "signature": sig_info,
        "audit_chain_entry": chain_entry,
        "manifest": manifest,
    }


def format_native_pr_comment(
    comparison: dict[str, Any],
    *,
    title: str = "Native Capella 7.1.0 Validation Delta",
) -> str:
    """Format a ``native.py`` comparison JSON document into a GitHub PR Markdown comment."""
    if comparison.get("kind") != "native_comparison":
        raise InspectionError("Expected a native_comparison JSON document")

    status = str(comparison.get("status", "unknown"))
    icon = {"no_errors": "✅", "existing_errors": "⚠️", "new_errors": "❌", "incomplete": "⚠️"}.get(status, "ℹ️")
    before = comparison.get("before", {})
    after = comparison.get("after", {})
    added = comparison.get("added", {})
    removed = comparison.get("removed", {})

    lines: list[str] = [
        f"## {icon} {title}",
        "",
        f"**Outcome:** `{status}`  ",
        f"**Before revision:** `{str(comparison.get('before_digest', ''))[:16]}` → **After revision:** `{str(comparison.get('after_digest', ''))[:16]}`",
        "",
        "| Severity | Before | After | Introduced | Resolved |",
        "| --- | ---: | ---: | ---: | ---: |",
    ]
    for sev in ("Error", "Warning", "Info"):
        lines.append(
            f"| {sev} | {before.get(sev, 0)} | {after.get(sev, 0)} | +{added.get(sev, 0)} | -{removed.get(sev, 0)} |"
        )

    disabled = comparison.get("disabled_constraints") or {}
    flat_disabled = [item for vals in disabled.values() for item in vals]
    if flat_disabled:
        lines.extend(["", f"> ⚠️ **Disabled constraints detected ({len(flat_disabled)}):** " + ", ".join(flat_disabled[:10])])

    introduced = comparison.get("introduced") or []
    if introduced:
        lines.extend(["", "<details>", f"<summary>Introduced findings ({len(introduced)})</summary>", ""])
        lines.append("| Level | Rule | Count | Message |")
        lines.append("| --- | --- | ---: | --- |")
        for f in introduced[:50]:
            msg = str(f.get("message", "")).replace("|", "\\|").replace("\n", " ")
            lines.append(f"| {f.get('level', '')} | `{f.get('rule', '')}` | {f.get('count', 1)} | {msg} |")
        if len(introduced) > 50:
            lines.append(f"\n_…and {len(introduced) - 50} more findings (see workflow artifact)._")
        lines.extend(["", "</details>"])
    else:
        lines.extend(["", "_No new native Capella validation findings introduced._"])

    lines.extend(["", "<!-- seh-native-capella-comment -->", ""])
    return "\n".join(lines)
