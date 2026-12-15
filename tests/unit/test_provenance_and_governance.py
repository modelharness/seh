"""Unit tests for Pillar 4: tamper-evident audit chain, OpenSSH signing,
baseline promotion manifests, PR delta formatting, and deterministic plugin builds.
"""
from __future__ import annotations

import json
from pathlib import Path
import shutil
import subprocess

import pytest

from seh import cli, evidence, lifecycle, native, provenance, workflow
from seh.inspection import InspectionError, hashes
from seh.mcp_server import SehMcpServer

REPO = Path(__file__).resolve().parents[2]


def _make_ssh_keypair(tmp_path: Path, principal: str = "lead@example.com") -> tuple[Path, Path]:
    ssh_keygen = shutil.which("ssh-keygen")
    if not ssh_keygen:
        pytest.skip("OpenSSH ssh-keygen not available")
    key = tmp_path / "id_ed25519"
    subprocess.run(
        [ssh_keygen, "-t", "ed25519", "-N", "", "-f", str(key), "-C", principal],
        capture_output=True,
        check=True,
    )
    pub_parts = key.with_suffix(".pub").read_text(encoding="utf-8").strip().split()
    allowed = tmp_path / "allowed_signers"
    allowed.write_text(f"{principal} {pub_parts[0]} {pub_parts[1]}\n", encoding="utf-8")
    return key, allowed


def _accepted_records() -> dict:
    review = {"reviewer": "Lead", "date": "2026-12-14", "rationale": "Accepted for baseline."}
    return {
        "schema_version": 1,
        "sources": [{"id": "SRC-1", "status": "accepted", "kind": "user_statement", "locator": "doc", "excerpt": "Need", "review": review}],
        "assumptions": [],
        "needs": [{"id": "NEED-1", "status": "accepted", "statement": "Need", "source_ids": ["SRC-1"], "assumption_ids": [], "review": review}],
        "requirements": [
            {
                "id": "REQ-1",
                "status": "accepted",
                "statement": "Req",
                "need_ids": ["NEED-1"],
                "source_ids": ["SRC-1"],
                "assumption_ids": [],
                "acceptance_criteria": ["Check 1"],
                "review": review,
            }
        ],
        "decisions": [],
        "links": [],
    }


def _setup_accepted_run_repo(tmp_path: Path) -> tuple[Path, str]:
    root = tmp_path / "repo"
    (root / "config").mkdir(parents=True)
    (root / "config/model.toml").write_text(
        '[reference_model]\nname = "Demo"\nentrypoint = "model/Demo/Demo.aird"\n\n[workspace]\nwork_directory = "work"\n',
        encoding="utf-8",
    )
    stage = root / "stage"
    stage.mkdir()
    (stage / ".project").write_text("<projectDescription><name>Demo</name></projectDescription>", encoding="utf-8")
    (stage / "Demo.aird").write_text("<DAnalysis/>", encoding="utf-8")
    (stage / "Demo.capella").write_text('<root id="r1" name="Demo"/>', encoding="utf-8")
    before_hashes = hashes(stage)
    before_digest = evidence.digest(before_hashes)

    (stage / "Demo.capella").write_text('<root id="r1" name="Demo"><fn id="f1" name="NewFn"/></root>', encoding="utf-8")
    after_hashes = hashes(stage)
    after_digest = evidence.digest(after_hashes)
    lifecycle.publish(root, "dest-1", stage, "Demo.aird", after_hashes, "test")

    receipt = {"proposal_id": "PROP-1", "base_digest": before_digest, "destination": "dest-1"}
    lifecycle.write_json(root / "work/dest-1/application.json", receipt)

    run_dir = root / "runs/run-1"
    (run_dir / "inputs").mkdir(parents=True)
    records = _accepted_records()
    proposal = {"id": "PROP-1"}
    workflow.store(run_dir / "inputs/evidence.json", records)
    workflow.store(run_dir / "inputs/proposal.json", proposal)
    workflow.store(run_dir / "inputs/request.json", {"text": "Promote baseline"})
    run_rec = {
        "schema_version": 1,
        "run_id": "run-1",
        "passed": True,
        "status": "experiment_applied",
        "destination": "dest-1",
        "input_revision": before_digest,
        "proposal_digest": evidence.digest(proposal),
        "evidence_digest": evidence.digest(records),
        "application_digest": evidence.digest(receipt),
        "input_files": hashes(run_dir / "inputs"),
        "native_validation": "no_errors",
        "started_at": "2026-12-14T10:00:00+00:00",
        "finished_at": "2026-12-14T10:01:00+00:00",
        "steps": [],
    }
    workflow.store(run_dir / "run.json", run_rec)

    # Create valid native comparison report (zero errors, verified hashes + logs).
    rep_dir = root / "reports/native-1"
    for side in ("before", "after"):
        (rep_dir / side).mkdir(parents=True)
        (rep_dir / side / "console.log").write_text("Capella validation complete.\n", encoding="utf-8")
        (rep_dir / side / "validation-results.html").write_text(
            "<html><body><table><tr><th>Message</th><th>Level</th><th>Rule id</th><th>Origin</th><th>Resource</th><th>Time</th></tr>",
            encoding="utf-8",
        )
    delta = native.compare(
        (rep_dir / "before/validation-results.html").read_bytes(),
        (rep_dir / "after/validation-results.html").read_bytes(),
    )
    disabled = {side: native.disabled_rules(rep_dir / side) for side in ("before", "after")}
    comp = {
        "kind": "native_comparison",
        "status": native.outcome(delta, disabled),
        "before_digest": before_digest,
        "after_digest": after_digest,
        "disabled_constraints": disabled,
        **delta,
    }
    lifecycle.write_json(rep_dir / "comparison.json", comp)
    return root, "reports/native-1/comparison.json"


def test_audit_chain_ssh_signing_tamper_detection_and_baseline_promotion(tmp_path: Path) -> None:
    root, native_rel = _setup_accepted_run_repo(tmp_path)
    priv_key, allowed = _make_ssh_keypair(tmp_path)

    # 1. Initialize audit chain from pre-existing run-1.
    init_res = provenance.init_chain(root)
    assert init_res["passed"] is True
    assert init_res["entries_written"] == 1

    # Cannot re-initialize over existing chain.
    with pytest.raises(InspectionError, match="already exists"):
        provenance.init_chain(root)

    # 2. Record a cryptographically signed accepted_baseline review.
    rev = workflow.review(
        root,
        "run-1",
        "Lead Systems Engineer",
        "accepted_baseline",
        "Zero native errors and all criteria verified.",
        native_report=native_rel,
        sign_key=priv_key,
    )
    assert rev["outcome"] == "accepted_baseline"
    assert rev["signature"]["scheme"] == "openssh-sshsig"
    sig_path = Path(rev["signature"]["signature_path"])
    assert sig_path.is_file()

    # Verify standalone signature directly.
    rev_file = root / "runs/run-1/reviews" / f"{rev['review_id']}.json"
    ver_sig = provenance.verify_signature(rev_file, sig_path, allowed)
    assert ver_sig["passed"] is True
    assert ver_sig["principal"] == "lead@example.com"

    # 3. Promote to an immutable, signed baseline promotion manifest.
    promo = provenance.promote_baseline(
        root,
        "run-1",
        Path("releases/v1.0-baseline.json"),
        reviewer="Release Authority",
        rationale="Approved for baseline release v1.0.",
        sign_key=priv_key,
    )
    assert promo["passed"] is True
    assert promo["manifest"]["accepted_review_id"] == rev["review_id"]
    assert promo["signature"]["scheme"] == "openssh-sshsig"
    assert (root / "releases/v1.0-baseline.json.sig").is_file()

    # 4. Verify full audit chain with signature enforcement (3 entries: run, signed review, signed promotion).
    ver_chain = provenance.verify_chain(root, allowed_signers=allowed, require_signatures_for_reviews=True)
    assert ver_chain["passed"] is True
    assert ver_chain["entries_checked"] == 3
    assert ver_chain["verified_signatures"] == 2
    assert ver_chain["unchained_artifacts"] == []

    # 5. MCP tool seh_verify_audit_chain reads the chain cleanly.
    srv = SehMcpServer(root)
    mcp_res = srv.handle_request(
        {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "tools/call",
            "params": {"name": "seh_verify_audit_chain", "arguments": {}},
        }
    )
    assert mcp_res is not None and mcp_res["result"]["isError"] is False
    assert mcp_res["result"]["structuredContent"]["passed"] is True

    # 6. Tampering with the review JSON is caught by BOTH verify_signature AND verify_chain!
    orig_bytes = rev_file.read_bytes()
    tampered = json.loads(orig_bytes)
    tampered["rationale"] = "Tampered rationale"
    rev_file.write_text(json.dumps(tampered, indent=2, sort_keys=True) + "\n", encoding="utf-8")

    assert provenance.verify_signature(rev_file, sig_path, allowed)["passed"] is False
    bad_chain = provenance.verify_chain(root, allowed_signers=allowed)
    assert bad_chain["passed"] is False
    assert any("SHA-256 mismatch" in e for e in bad_chain["errors"])

    # Restore file and tamper directly with audit-chain.jsonl to test hash-link detection.
    rev_file.write_bytes(orig_bytes)
    chain_path = root / provenance.CHAIN_REL_PATH
    lines = chain_path.read_text(encoding="utf-8").splitlines()
    row0 = json.loads(lines[0])
    row0["run_id"] = "forged-run"
    lines[0] = json.dumps(row0)
    chain_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    broken = provenance.verify_chain(root)
    assert broken["passed"] is False
    assert any("entry_sha256 tampered" in e for e in broken["errors"])


def test_format_native_pr_comment_and_cli(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    root = tmp_path / "repo"
    (root / "config").mkdir(parents=True)
    (root / "config/model.toml").write_text('[reference_model]\nname = "Demo"\n', encoding="utf-8")
    comp = {
        "kind": "native_comparison",
        "status": "new_errors",
        "before_digest": "a" * 64,
        "after_digest": "b" * 64,
        "before": {"Error": 0, "Warning": 10, "Info": 0},
        "after": {"Error": 2, "Warning": 11, "Info": 0},
        "added": {"Error": 2, "Warning": 1, "Info": 0},
        "removed": {"Error": 0, "Warning": 0, "Info": 0},
        "introduced": [{"level": "Error", "rule": "DWF_DC_09", "count": 2, "message": "Leaf split port check"}],
        "resolved": [],
        "disabled_constraints": {},
    }
    comp_path = root / "comparison.json"
    comp_path.write_text(json.dumps(comp), encoding="utf-8")

    code = cli.main(
        [
            "format-native-pr-comment",
            "--project-root",
            str(root),
            "--comparison",
            "comparison.json",
            "--output",
            "reports/pr-comment.md",
            "--json",
        ]
    )
    assert code == 0
    out = json.loads(capsys.readouterr().out)
    assert out["passed"] is True
    md = (root / "reports/pr-comment.md").read_text(encoding="utf-8")
    assert "`new_errors`" in md
    assert "| Error | 0 | 2 | +2 | -0 |" in md
    assert "DWF_DC_09" in md
    assert "<!-- seh-native-capella-comment -->" in md


def test_build_plugins_verify_manifest_and_deterministic_jar(tmp_path: Path) -> None:
    import importlib.util

    spec = importlib.util.spec_from_file_location("build_plugins", REPO / "tools/build_plugins.py")
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)

    # Deterministic JAR writer must produce byte-identical SHA-256 across repeated calls.
    classes = tmp_path / "classes"
    classes.mkdir()
    (classes / "A.class").write_bytes(b"\xca\xfe\xba\xbe\x00\x00\x00\x3d")
    manifest = tmp_path / "MANIFEST.MF"
    manifest.write_text("Manifest-Version: 1.0\r\nBundle-SymbolicName: test\r\n", encoding="utf-8")
    plugin_xml = tmp_path / "plugin.xml"
    plugin_xml.write_text("<plugin/>\n", encoding="utf-8")

    jar1, jar2 = tmp_path / "out1/test.jar", tmp_path / "out2/test.jar"
    mod._write_deterministic_jar(jar1, manifest, plugin_xml, classes)
    mod._write_deterministic_jar(jar2, manifest, plugin_xml, classes)
    assert mod._sha256(jar1) == mod._sha256(jar2)
