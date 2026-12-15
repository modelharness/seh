# Security Policy

## Scope

SEH operates on local engineering models, executes deterministic Python validation/transforms, optionally invokes Eclipse Capella 7.1.0 (with custom Java OSGi plugins) in isolated workcopies, and optionally invokes OpenSSH `ssh-keygen` for detached `SSHSIG` attestations.

Security-sensitive boundaries include:
- Path containment (`seh.inspection.inside`) preventing directory traversal outside the repository or workspace.
- Strict Content Security Policy (`default-src 'none'`) and safe JSON escaping (`<` → `\u003c`) in the offline Architecture Explorer (`src/seh/explorer.html`).
- MCP governance boundaries (`src/seh/mcp_server.py`) keeping model mutations (`apply-change`, `update-model`) and human attestations (`review-run`, `promote-baseline`) excluded from autonomous MCP execution.
- Tamper-evident audit chains (`runs/audit-chain.jsonl`) and OpenSSH `SSHSIG` verification (`src/seh/provenance.py`).
- Safe archive extraction in `scripts/fetch_ife_example.py` and `src/seh/ci.py`.

## Reporting a Vulnerability

Please **do not** open a public GitHub issue for security vulnerabilities. Instead, use GitHub's private Security Advisory reporting feature (**Security → Advisories → Report a vulnerability**) with:
- Affected file(s) and command(s)
- Minimal reproduction steps
- Potential impact assessment

We aim to acknowledge reports within 5 business days and publish a coordinated fix.
