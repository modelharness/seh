# Security Policy

## Scope

SEH operates on local engineering models, executes deterministic Python validation/transforms, optionally invokes Eclipse Capella 7.1.0 (with custom Java OSGi plugins) in isolated workcopies, and optionally invokes OpenSSH `ssh-keygen` for detached `SSHSIG` attestations.

Security-sensitive boundaries include:
- Path containment (`seh.inspection.inside`) preventing directory traversal outside the repository or workspace.
- Strict Content Security Policy (`default-src 'none'`; `connect-src 'self'` only in local `seh serve` sessions bound to `127.0.0.1` with session token check) and safe JSON escaping (`<` → `\u003c`) in the offline Architecture Explorer (`src/seh/explorer.html`, `src/seh/workbench.py`).
- MCP governance boundaries (`src/seh/mcp_server.py`) keeping model mutations (`apply-change`, `update-model`) and human attestations (`review-run`, `promote-baseline`) excluded from autonomous MCP execution.
- Tamper-evident audit chains (`runs/audit-chain.jsonl`) and OpenSSH `SSHSIG` verification (`src/seh/provenance.py`).
- Safe archive extraction and checksum enforcement in `scripts/fetch_ife_example.py`, `src/seh/ci.py`, and `.kpar` archive reading (`src/seh/backends/sysmlv2/kpar.py`, ZipSlip & symlink rejection).
- Safe zero-`eval` / zero-`exec` recursive-descent KerML expression evaluation with bounded length/depth (`src/seh/backends/sysmlv2/kerml_expr.py`).
- Capability-gated remote writes in `src/seh/backends/sysmlv2/syson.py` (disabled unless `--confirm-remote-write` is explicitly passed and server capabilities & base commit match).

## Reporting a Vulnerability

Please **do not** open a public GitHub issue for security vulnerabilities. Instead, use GitHub's private Security Advisory reporting feature (**Security → Advisories → Report a vulnerability**) with:
- Affected file(s) and command(s)
- Minimal reproduction steps
- Potential impact assessment

We aim to acknowledge reports within 5 business days and publish a coordinated fix.
