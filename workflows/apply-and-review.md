# Apply a bounded experimental change

User task: Apply <proposal> to an isolated model for review.

1. Read AGENTS.md and the exact proposal/evidence. Confirm the session authorizes experimental application; do not ask again if already authorized.
2. Save manual edits before using an existing model as input. Resolve current hashes and refresh/review stale proposals; preserve manual work.
3. Run `run-workflow RUN_ID --request "user request" --records PATH --proposal PATH --destination NEW_NAME --allow-draft`. Add `--workcopy SOURCE_NAME` for incremental changes. For automatic native validation, close the project and add `--capella PATH` as described in [engineering checks](../docs/engineering-checks.md). Supply provider/model only if known.
4. Examine the recorded tool outcomes and application receipt. Stop on failures; do not manually patch native XML or retry with changed digests to bypass validation.
5. Summarize exactly what changed, the created UUIDs, model/reference preservation checks, test evidence, and native validation status. Link runs/RUN_ID/explanation.md and output model.
6. Have the engineer review placement, allocations/exchanges, diagrams and native Capella validation. Use `review-run` only for an explicit human review instruction, preserving their wording and identity. Never impersonate a reviewer.
7. Baseline acceptance requires accepted evidence and a revision-bound native comparison with zero errors and no detected disabled rules. An experimental output alone is not an accepted baseline.
