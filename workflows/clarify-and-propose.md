# Clarify needs and prepare a proposal

User task: Prepare an architecture change for <need>.

1. Read AGENTS.md and the current evidence records. Capture the user's actual statement with a source locator. Separate assumptions from confirmed intent.
2. Ask only questions needed for a decision; use explicit drafts for unresolved choices. Never invent quantitative thresholds or engineer approval.
3. Use inspection and impact queries to choose existing UUIDs. Add explicit candidate links and a decision record with alternatives.
4. Validate evidence with `validate-records --records PATH`.
5. Generate a bounded proposal with `propose-change`, or author a schema-valid multi-operation proposal. Validate it against current model and evidence. Preserve stale proposals for history rather than silently editing digests.
6. Run `run-workflow RUN_ID --request "user request" --records PATH --proposal PATH` without a destination to create an auditable read-only review packet.
7. Explain the proposal and pending decisions using generated results and source IDs. Do not describe a draft as accepted.
