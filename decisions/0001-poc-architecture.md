# ADR 0001 — Capella-backed SEH proof of concept

Date: 2026-10-22
Status: accepted direction; implementation pending.

## Decision
Use VS Code with Codex as the initial AI interface, a Python SEH CLI/core, py-capellambse for supported semantic operations, and Capella desktop for model/diagram review and manual changes. Use the supplied IFE Capella 7.1.0 project as the reference fixture. Plan GitHub versioning and deterministic CI.

## Rationale
This establishes an Arcadia engineering workflow using an existing native model and avoids building a new modeling editor. The CLI boundary allows later Pi or alternative AI integrations without replacing model operations.

## Consequences
- Initialize projects with Capella or a verified complete seed project.
- Python-generated diagrams are not assumed to be persisted AIRD representations.
- Preserve stable IDs and manual edits through incremental changes.
- Keep the reference fixture separate from mutable work copies.
- Use explicit traceability sidecars initially, referencing model UUIDs; avoid inventing a universal modeling language.
- Native validation remains distinct from Python loading/custom checks.
- Pin compatible tool versions after integration testing.

## References
- https://github.com/dbinfrago/py-capellambse
- https://dbinfrago.github.io/py-capellambse/
- https://github.com/eclipse-capella/capella/wiki/FilesFormat
