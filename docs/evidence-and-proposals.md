# Evidence and proposals

Start with the [Generic System evidence](../needs/generic-system.json) and the [proposed logical function](../proposals/generic-system-proposal.json). From the repository root with the environment activated, check the record and inspect the affected parent.

```sh
seh validate-records --records needs/generic-system.json --proposal proposals/generic-system-proposal.json
seh impact 98b79e49-c14f-4d87-ae36-08eaf0be94b1 --depth 2
```

## Record validation
JSON Schema Draft 2020-12 schemas are packaged under `src/seh/schemas/`. `records.schema.json` defines source, assumption, need, requirement, decision, and traceability-link records through reusable definitions. Unknown fields, invalid statuses, empty evidence lists for needs/requirements, and missing mandatory fields fail validation.

Cross-record checks enforce globally unique IDs, correctly typed evidence references, valid model UUIDs, decision alternative consistency, and an explicit requirement-to-model link for operation parents. Accepted records require a reviewer, date and rationale and cannot depend on draft/rejected evidence. This records an attestation; it does not authenticate the reviewer or establish truth. Draft validation is not approval.

## Proposal contract
The proposal includes an ID, model-base digest (all project resource hashes), evidence digest, requirement IDs, affected existing UUIDs, a bounded operation list, rationale, expected checks, and mandatory review. See [bounded changes](apply-changes.md) for supported operations.

Any model/resource or evidence change makes the corresponding proposal stale. Regenerate and review it; do not edit the digests to bypass review. Native Capella validation and satisfaction claims remain separate from schema/reference checks.

## Impact-query scope
The read-only query uses the existing structural snapshot to index semantic UUIDs and explicit local fragment references, together with containment edges. It traverses these edges in both directions to depth 1-3 and returns the actual edge labels. These are candidates for engineer review, not proven behavioral impacts.

Only supported local `.capella`/`.capellafragment` fragment references are traversed. External/standard-library URIs, diagrams, free-text descriptions and implied relationships are excluded. Unresolved supported references are reported, not guessed. Typed associations, ports and allocation objects can require depth 2 or 3 to reach their engineering endpoints. No name similarity, priority matching, or list position creates a traceability relationship.

## Review

Check the source wording, alternative placements, existing allocations and measurable acceptance criteria before applying a draft. Resolve unknown values with the stakeholder. Use the [review workflow](../workflows/clarify-and-propose.md) to preserve the evidence behind each change.
