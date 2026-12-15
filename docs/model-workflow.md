# Model editing and review workflow

1. Verify baseline hashes and load the intended project revision.
2. Copy the entire reference project to an isolated work directory for experiments.
3. Save and close the model in Capella before any external write. A file hash alone does not detect unsaved in-memory changes.
4. Inspect current model state and prepare a bounded change proposal with explicit target UUIDs.
5. Record the base hash/revision, checkpoint the entire project, apply supported semantic operations, and reload.
6. Inspect the semantic change report and custom check results. Reject unexplained changes.
7. Open the result in Capella, inspect relationships, add/update diagram representations manually, and run native validation.
8. Save manual work and close Capella before subsequent external writes or branch changes.
9. Commit complete model resources and associated needs/decisions together. Baseline acceptance includes recorded native validation and engineering review.

## Source of truth
Accepted Capella project files contain architecture semantics and diagrams. Versioned needs/decision records carry source evidence and rationale. Generated reports are derived artifacts. Proposed links and assumptions must be distinguishable from accepted engineering facts.

## Failure handling
Do not retry a partially applied operation blindly. Work on isolated copies, inspect the report, and restore the complete checkpoint where needed. Preserve the last accepted baseline. Implement this lifecycle in M2/M4 before enabling model writes through the assistant.
