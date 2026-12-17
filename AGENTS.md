# SEH project instructions

## Purpose
Build a usable assistant that creates and maintains Arcadia architecture through supported Python model operations. The initial AI workspace is VS Code with Codex; Pi and multi-model routing are future scope.

## Model handling
- Treat `model/Generic System/` (and optional `examples/ife/model/IFE_samplemodel/`) as immutable reference fixtures. Perform mutation tests on complete copies under `work/` (or `work/examples/` for optional examples) or temporary directories.
- Read `config/model.toml` for the model entrypoint. Resolve paths relative to the repository root.
- Use py-capellambse APIs for supported semantic edits. Do not generate or patch native model XML directly as the normal write path.
- Preserve stable UUIDs and manual changes. Do not regenerate an architecture wholesale from needs.
- Save and close the project in Capella before external writes or Git checkout. Do not automate writes to a project being edited in Capella.
- Python-generated views (Explorer, Graphviz figures) are report artifacts, not persisted editable AIRD diagrams; persisted editable `OAIB`/`OAB`/`SDFB`/`SAB`/`LDFB`/`LAB`/`PDFB`/`PAB` AIRD diagrams are created/extended only via `seh plan-diagrams` + headless Capella (`tools/native-diagrams`), with manual layout polish in Capella desktop.
- Work on isolated copies, verify base revision/hash before applying a change, and keep a recoverable full-project checkpoint.

## Engineering evidence
- Distinguish stakeholder needs, proposed requirements, assumptions, decisions, and verified facts.
- Traceability must use explicit source and model IDs. Never infer accepted relationships from list position or matching priorities.
- Unknown metrics remain unknown. Record validation failures and unsupported operations explicitly.
- Passing XML parsing or Python model loading is not native Capella validation or engineering correctness.

## Implementation
- Follow `docs/implementation-plan.md`; mark progress only with evidence.
- Pin a compatible Python/py-capellambse environment after testing against Capella 7.1.0, rather than guessing dependency versions.
- Give model-changing operations meaningful tests for identity preservation, idempotency, invalid references, and preservation of manual edits.
- Keep CI deterministic and independent of paid AI calls. Record native validation separately until a tested runner exists.
- Record model provenance and redistribution rights before publishing the supplied sample.

## Codex engineering workflows (M5)
Follow `docs/modelling-guideline.md` for the end-to-end Arcadia lifecycle, User / Agent / Deterministic SW responsibility boundaries, and Capella well-formedness rules. Use `workflows/inspect.md`, `clarify-and-propose.md`, `apply-and-review.md`, `explain-results.md`, `needs-to-architecture.md`, and `refactor-and-verify.md` for the corresponding task. Execute the SEH CLI and ground explanations in its outputs. Use `run-workflow` for proposal/application audit trails. Do not execute arbitrary model-writing scripts instead of supported tools. Provider/model metadata must be known or left unavailable. Never create a human approval event without an explicit human review instruction. Session authorization to create experimental workcopies does not imply baseline approval. Unsigned review records are attestations, not authenticated signatures (use `--sign-key` / `verify-audit-chain` for optional OpenSSH `SSHSIG` signatures).
