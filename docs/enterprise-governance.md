# Enterprise Governance, Cryptographic Provenance & Headless Capella CI

This guide covers SEH's Pillar 4 production-readiness controls: tamper-evident audit chains, OpenSSH cryptographic review signing, baseline promotion manifests, reproducible cross-platform Java plugin builds, and headless Linux Capella 7.1.0 CI execution.

## 1. Tamper-Evident Audit Chain (`runs/audit-chain.jsonl`)

Every new `seh run-workflow`, `seh review-run`, and `seh promote-baseline` event automatically appends a SHA-256 hash-chained record to `runs/audit-chain.jsonl`:

- Each entry binds `seq`, `timestamp_utc`, `event_type`, `run_id`, `payload_path`, `payload_sha256`, optional `signature_path`, `previous_entry_sha256`, and `entry_sha256`.
- For repositories with existing pre-chain runs under `runs/`, initialize the chain once:
  ```powershell
  .\.venv\Scripts\seh.exe init-audit-chain --json
  ```
- Verify chain continuity, payload integrity, and unchained artifacts at any time (or via MCP `seh_verify_audit_chain`):
  ```powershell
  .\.venv\Scripts\seh.exe verify-audit-chain --json
  ```

## 2. Cryptographic Signing (`OpenSSH SSHSIG`) & Baseline Promotion

Zero additional Python crypto dependencies are required — signing uses standard OpenSSH `ssh-keygen -Y sign` / `-Y verify` with namespace `seh-attestation`.

1. **Maintain an `allowed_signers` file** mapping reviewer principals to Ed25519 public keys:
   ```text
   lead.engineer@company.com ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAI...
   ```
2. **Sign a human review event:**
   ```powershell
   .\.venv\Scripts\seh.exe review-run my-run `
     --reviewer "Lead Systems Engineer" `
     --outcome accepted_baseline `
     --rationale "Native comparison clean; all criteria verified." `
     --native-report reports/native/comparison.json `
     --sign-key C:\Users\you\.ssh\id_ed25519
   ```
   This emits `<review_id>.json.sig` beside the review event and binds its path into `runs/audit-chain.jsonl`.
3. **Verify signatures across the entire audit chain:**
   ```powershell
   .\.venv\Scripts\seh.exe verify-audit-chain --allowed-signers config/allowed_signers --require-signatures --json
   ```
4. **Promote an accepted baseline to an immutable manifest:**
   ```powershell
   .\.venv\Scripts\seh.exe promote-baseline my-run `
     --reviewer "Release Authority" `
     --rationale "Approved baseline v1.0" `
     --output releases/v1.0-baseline.json `
     --sign-key C:\Users\you\.ssh\id_ed25519
   ```
   Promotion refuses any run that lacks an `accepted_baseline` review backed by a verified `no_errors` native comparison report.

## 3. Reproducible Cross-Platform Java Plugin Builds

Build byte-for-byte deterministic OSGi plugin JARs (`seh.validation.session_1.0.0.jar` and `seh.diagrams_1.0.0.jar`) on Windows or Linux with fixed ZIP timestamps and SHA-256 manifests:

```powershell
.\.venv\Scripts\python.exe tools\build_plugins.py `
  --capella-dir /path/to/capella `
  --output-dir work\plugins-out
.\.venv\Scripts\python.exe tools\build_plugins.py --verify --output-dir work\plugins-out
```

Pass `--install-into <isolated-capella-copy>` to install both JARs and register them in `bundles.info` inside an isolated copy without touching the user's primary Capella installation.

## 4. Native comparisons on Linux

Configure a dedicated runner labelled `self-hosted`, `linux` and `capella-7.1.0` with Xvfb, xauth and a Linux Capella 7.1.0 distribution including its JDK in `CAPELLA_HOME` (default `/opt/capella`). Restrict runner access to trusted workflows.

Dispatch the [native comparison](../.github/workflows/native-capella-validation.yml) from the default branch. The workflow builds plugins in a separate installation, applies the selected draft to an isolated reference copy and opens Sirius sessions to compare native results. Inspect the job summary and uploaded logs. The default inputs use Generic System. Pull requests run the hosted model checks.

For local container use, see the [Dockerfile](../docker/capella-runner/Dockerfile) and [entrypoint](../docker/capella-runner/entrypoint.sh). Supply a Capella Linux archive within the build context using the `CAPELLA_ARCHIVE` build argument, or mount the distribution at `/opt/capella` at runtime.
