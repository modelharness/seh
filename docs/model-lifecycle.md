# M2: isolated model lifecycle

Implemented 2026-10-22. Commands run from the repository root or accept `--project-root PATH`.

```powershell
.\.venv\Scripts\seh.exe prepare-workcopy ife-experiment
.\.venv\Scripts\seh.exe verify-noop ife-experiment
.\.venv\Scripts\seh.exe checkpoint ife-experiment ife-baseline
.\.venv\Scripts\seh.exe diff ife-experiment
.\.venv\Scripts\seh.exe restore ife-baseline ife-recovered
```

Each workcopy is a bundle under `work/NAME/`: `project/` contains all eight native model/resources files, `state.json` records file hashes and entrypoint, and `snapshot.json` records model structure. Open the AIRD file under `project/` in Capella. Copies retain the Eclipse project name: use a separate Capella workspace if the reference project is already imported, to avoid duplicate-name conflicts. The original IFE reference is never the destination.

## Command behavior
- `prepare-workcopy`: verifies the reference manifest and copies the complete project. Existing destinations are rejected.
- `verify-noop`: checks the workcopy against its recorded base, copies it to a disposable temporary project, loads/saves/reloads through py-capellambse, and compares UUID/type identities, file hashes, and model structure. Writes occur only in the temporary copy. A failed check exits with status 1.
- `checkpoint`: requires an unchanged recorded base and creates a complete verified copy at a new workcopy name. Keep that checkpoint closed and unedited in Capella.
- `diff`: reads a changed workcopy and compares it with its recorded snapshot. Reports added, removed, and changed elements keyed by resource plus stable ID, with before/after attributes (including relationship references), containment and text. Changes in diagrams are reported separately.
- `restore`: verifies the checkpoint, then restores into a NEW destination. It never overwrites the potentially damaged project. This preserves evidence and avoids destructive rollback.

All lifecycle commands emit JSON. Each accepts `--json` for consistency with inspect. Setup/runtime errors exit with status 1. A diff reports changes without treating them as a command failure.

## Copy and recovery safeguards
New bundles are staged beside their target, checked against source hashes, and published by directory rename. A failed copy leaves no accepted destination. Hash mismatches reject stale workcopies before checkpoint or no-op verification. Model directories with symlinks or junctions are unsupported.

This is a single-writer workflow: save and close Capella before reading a baseline for external operations or switching projects. These commands never update an existing model in place, and cannot detect unsaved Capella buffers or prevent a manual editor from writing. On-disk checks detect changes observed during copying/diffing, not every possible concurrent edit. Automated in-place mutation, fresh baseline adoption after reviewed edits, and stronger concurrency controls belong to the later write workflow.

## Snapshot scope
Snapshots read native XML without modifying it. They compare structural semantic attributes, references, literal text and containment, with separate representation and metadata groups. They ignore formatting whitespace and XML attribute order. Anonymous nodes use containment paths; repeated non-unique AIRD IDs use paths as well. They do not resolve reference equivalence, prove engineering correctness, or perform native Capella validation. Review structural changes rather than treating every difference as a functional architecture change.

## Verified IFE result
Python 3.13.7 / capellambse 0.8.1 no-op load/save/reload preserved all 5,592 searchable object identities and all eight resource hashes. Structural semantic, representation, and metadata differences were empty. The existing unsupported catalog/reuse type warnings remain recorded.

Example workcopy: `work/ife-m2/project/`.
Evidence: `reports/m2-noop.json`, `reports/m2-checkpoint.json`, `reports/m2-restore.json` (local artifacts).

Native Capella opening and validation of the workcopy remain manual acceptance checks. This result demonstrates no-op persistence only, not correctness of arbitrary future edits.

Verification: 17 tests cover inspection, real IFE no-op persistence/recovery, semantic attribute/reference changes, stale bases, complete-resource restore, failed-copy cleanup, existing-destination protection, and path validation.
