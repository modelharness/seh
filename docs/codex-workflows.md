# M5: Codex-assisted engineering workflow

Implemented 2026-10-23. Codex uses the existing SEH CLI from VS Code; no embedded LLM SDK, paid API calls, Pi dependency or hidden autonomous approval loop is introduced.

## Repeatable tasks
The six files in `workflows/` (`inspect.md`, `clarify-and-propose.md`, `apply-and-review.md`, `explain-results.md`, `needs-to-architecture.md`, and `refactor-and-verify.md`) cover inspection, elicitation, clarification/proposals, application/review, refactoring, and result explanations. AGENTS.md directs Codex to these tasks and establishes evidence/approval rules. Example user prompt:

> Read workflows/clarify-and-propose.md. Prepare a logical refinement for REQ-001 using needs/generic-system.json. Explain assumptions and placement choices before any accepted baseline.

For experimental application:

> Read workflows/apply-and-review.md. Apply the starter logical function proposal to a new workcopy and record the run. Keep stakeholder and native validation reviews pending.

## CLI

```powershell
seh run-workflow generic-review --request "Prepare a logical refinement for REQ-001" --records needs/generic-system.json --proposal proposals/generic-system-proposal.json
seh run-workflow generic-experiment --request "Create a logical function for experimental review" --records needs/generic-system.json --proposal proposals/generic-system-proposal.json --destination generic-trial --allow-draft
seh show-run generic-experiment
```

Run names and new destinations must be unique. Add `--workcopy NAME` to use current saved manual changes. Supply `--provider` and `--model` only when known. Null metadata means unavailable; SEH cannot automatically inspect the VS Code extension's active model. The request is captured as intent; Codex performs reasoning and prepares structured proposals. SEH does not independently translate arbitrary natural language into architecture.

Each run stores frozen request/evidence/proposal inputs and their hashes, timestamps, input model digest, library/tool versions, ordered tool outcomes, application receipt digest when applicable, and `explanation.md`. Failure stops subsequent steps, records the failing tool and returns exit code 1. A failed run never becomes successful through a review. New runs never overwrite previous run directories.

`explanation.md` is a deterministic template grounded in recorded results, not a claim that a second model verified correctness. It reports created IDs, requirements and pending review. `show-run` verifies frozen input hashes and reviewed-record digests. For tamper-evident hash chaining across runs and optional detached OpenSSH `SSHSIG` cryptographic signing (`--sign-key`, `seh verify-audit-chain`), see [enterprise governance](enterprise-governance.md).

## Human review
Only execute these commands for an explicit human review instruction:

```powershell
seh review-run generic-experiment --reviewer "Engineer name" --outcome approved_experiment --rationale "Actual engineer review statement"
seh show-run generic-experiment
```

Outcomes are `approved_experiment`, `changes_requested`, `rejected`, and `accepted_baseline`. Reviews are separate append-only JSON events; the initial run and pending review fields are preserved as historical facts. The latest event is returned by `show-run`. Unsigned reviews are caller-supplied attestations; pass `--sign-key` and verify with `seh verify-audit-chain --allowed-signers ... --require-signatures` when cryptographic reviewer authentication is required (see [enterprise governance](enterprise-governance.md)).

Baseline acceptance additionally requires an applied unchanged output, accepted evidence records and `--native-report RELATIVE_PATH` identifying a stored native-validation report. SEH checks the [bound comparison](engineering-checks.md) against model revisions, raw findings and available logs. Baseline acceptance requires zero remaining errors and no detected disabled constraints. Other attachments remain unverified. Do not call a dummy file validation evidence. A draft experiment cannot be promoted by overriding these checks. Baseline tagging/publication is not performed by review-run.

## Demonstration and limits
The historical M5 IFE experiment (`runs/m5-playback-feedback/`, `work/ife-m5-feedback/project/`) demonstrated the workflow with human review pending; for the tracked starter project, run the `Generic System` commands above or `python scripts/demo.py`. Keep explicit source-to-need-to-requirement evidence and operation-to-model links; never fabricate human reviews. Native Capella opening/validation and accepted engineering baseline remain explicit review steps.

Run records contain project context and should be reviewed before publication. Their directory is intended for version control in M7; model workcopies remain ignored. There are no network calls in workflow execution or required tests.

Verification: seven M5 tests passed; actual run-workflow and show-run CLI calls succeeded; original reference hashes remain unchanged; pip check passed. Existing upstream library deprecation warnings remain.
