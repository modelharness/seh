# M6: saved edits and incremental maintenance

Automated exercise completed 2026-10-23 with explicit user authorization to simulate edits. Manual Capella editing and native validation remain pending.

## Audit a saved candidate

Run the [starter demo](../README.md#quickstart) first. From the repository root, use the project path printed by the demo.

```sh
seh audit-workcopy candidate --project-root work/demo --records needs/generic-system.json
```

For your own project, replace the workcopy name and supply a follow-up proposal and a new ID.

```sh
seh rebase-proposal WORKCOPY --records needs/generic-system.json --proposal proposals/FOLLOWUP.json --id PROP-NEW
```

Audit and rebase read saved files and emit JSON; they do not save a proposal or adopt a baseline. Save output to a new proposal file if needed. Rebase updates only the input model digest, assigns a new proposal ID and notes provenance in the rationale. Evidence edits require renewed proposal generation/review; rebase does not silently update an evidence digest. Deleted or wrong-type targets block rebasing. Existing UUID links survive a rename and are flagged for interpretation review.

`exercise-maintenance` is an explicitly automated IFE-specific test fixture, not a generic authoring command or a claim of human review. It makes isolated copies, uses supported Python APIs to change a function name/description and a diagram descriptor name, creates/deletes a scratch function to test dangling evidence, rejects a stale follow-up proposal, rebases it, applies a second additive change, and reloads to check preservation. Diagram metadata naming is not diagram layout authoring. This command cannot be rerun with the same destination prefix; existing directories are preserved. Failure leaves any previously completed fixture copies available for diagnosis, without altering the source.

## Generated outputs
- `work/ife-m6-edited/project/`: simulated saved edits based on the M5 result.
- `work/ife-m6-result/project/`: second incremental change, Report Passenger Playback Errors, preserving existing and simulated edits.
- `work/ife-m6-result/maintenance-exercise.json`: checks and explicit automated provenance.
- `maintenance-audit.json`: renamed elements, original/current revisions, changed resources, traceability, diagram references and stale-proposal result.
- `deleted-target-audit.json`: dangling sidecar link detection for the deleted scratch object.
- `application.json`, `proposal.json`, `evidence.json`, `checkpoint/`: M4 records and recovery resources.
- `reports/m6-cli.json`: exercise summary.

Audit compares current native snapshots with the recorded workcopy snapshot. It reports saved renames, removals, diagram fragment references, dangling targets and evidence/proposal validation. Diagram reference resolution covers supported fragment references and local model UUIDs; it is not native Sirius/Capella validation or a complete dependency checker. It does not determine authorship or infer engineering correctness from file changes.

## Verification
The real automated CLI exercise passed: source unchanged, old proposal rejected, deleted trace target detected, function UUID and diagram metadata preserved after the follow-up. Three new unit tests verify rename/rebase behavior, dangling traceability/diagram references after deletion, rejection of reused proposal IDs and changed evidence, and preservation of the original proposal object. The original eight sample file hashes remain unchanged.

## Manual acceptance still required
Import `work/ife-m6-result/project/` into a separate Capella workspace. Open the AIRD, inspect the logical functions and diagram metadata, and run native validation. To demonstrate actual human editing, save deliberate semantic and graphical changes in a working model, run audit-workcopy, generate/review a new proposal against that state, then apply it to a new destination. Compare native validation findings before and after. Do not mark M6 fully accepted until these real human/native steps have evidence.
