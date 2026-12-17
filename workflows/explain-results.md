# Explain a run and review outcome

User task: Explain engineering run <run ID>.

1. Run `show-run RUN_ID` and read the frozen evidence, proposal and generated explanation.
2. Distinguish tool success, human review, and native validation. Failed runs remain failed; show the failing tool and its recorded error.
3. Trace each applied operation to its proposal, requirement, need/source, model UUID and input revision using frozen inputs and application results.
4. State pending assumptions and expected checks. Do not claim behavioral correctness from a graph traversal or Python reload.
5. Unsigned human review events are caller-supplied attestations (check `verify-audit-chain` / `verify-signature` when `--sign-key` OpenSSH `SSHSIG` signatures are present). Explain the latest event without overwriting prior events or modifying `run.json`.
