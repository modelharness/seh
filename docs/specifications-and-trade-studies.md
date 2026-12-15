# M8: specifications and trade studies

Implemented 2026-10-23. Current project evidence remains draft and no accepted engineering baseline exists. Outputs explicitly remain draft; the worked trade study is illustrative and its scoring inputs are assumptions, not engineering measurements or approved criteria.

## Commands

```powershell
seh generate-spec --records needs/generic-system.json --study decisions/generic-system-trade-study.json --output reports/another-m8-spec
seh trade-study --records needs/generic-system.json --study decisions/generic-system-trade-study.json
```

Omit `--workcopy` to use the verified reference model, or omit `--study` for a specification without a trade study. Output paths must be new directories under reports/. Existing artifacts are not overwritten. Input paths are relative to the project root; all commands support --project-root and JSON output. Generating reports never modifies the model, evidence or decision records.

## Specification contents
`specification.md` contains sources, needs, requirements, source/assumption links, decision alternatives and selected alternative, verification criteria (not yet verified), explicit model UUID traceability, proposed links from the applied change when available, and serialized allocations/interfaces. The JSON companion includes the complete semantic node index, relationship endpoints/ports, input model-resource digest and evidence digest. Functional/component exchanges and component-functional allocations are inventoried; this is not a proof of interface compatibility, correct allocation, or complete system specification.

When a workcopy contains application records, the report distinguishes whether the current files still match that application state. The input model digest always identifies the exact saved revision. Reproducing with identical model/evidence/study inputs produces identical artifacts. Report generation does not infer accepted status from native files or from a successful Python load.

The markdown specification includes a readable relationship inventory; use UUIDs and the JSON node index to resolve unnamed allocation/port endpoints. No missing engineering value is synthesized to complete the document. Unknown timing/accessibility criteria and native/human validation remain in unresolved items.

## Worked trade study
`decisions/ife-playback-trade-study.json` compares a dedicated feedback subfunction with extending the display function. Each score and weight links to a source statement with a locator and kind. The fixture uses two **unapproved, synthetic** benefit criteria on a fixed 0-100 preference scale:
- responsibility clarity: weight 0.6; ALT-1 score 80, ALT-2 score 50;
- implementation simplicity: weight 0.4; ALT-1 score 50, ALT-2 score 80.

Weighted totals: ALT-1 = 0.6*80 + 0.4*50 = 68; ALT-2 = 0.6*50 + 0.4*80 = 62. These are preference scores, not latency, cost, reliability or validated design quality. The illustration does not justify or override DEC-001's user-selected alternative.

One-at-a-time sensitivity varies each criterion weight across 0, 0.25, 0.5, 0.75 and 1, renormalizing the others proportionally. At clarity weight 0.5 the alternatives tie; below it ALT-2 leads and above it ALT-1 leads. All ties are retained. JSON contains weights, scores and leaders for each case. This is a discrete sensitivity sweep, not uncertainty propagation or multi-objective optimization.

Inputs require unique IDs, exactly one score per criterion per alternative, finite values, valid source/decision/model references, 0-100 scores and nonnegative weights summing to 1. Null scores return an incomplete study with no ranking rather than filling a value. Calculation uses Decimal; JSON numeric results are rendered as numbers. Approval eligibility requires accepted evidence, approved criteria, and accepted non-assumption study sources. These are recorded attestations, not authenticated signatures. Computation itself does not approve a decision.

## Generated example and acceptance
`reports/m8-ife/specification.md`, `specification.json` and `trade-inputs.json` were generated from the actual `ife-m6-result` workcopy. The CI workflow also generates a draft from the tracked reference and uploads it with check artifacts. Eleven M8 tests cover independent weighted sums, rank changes/ties, missing and invalid inputs, deterministic artifact regeneration, protected output paths and source hash preservation.

M8 tooling and the illustrative example are complete. Acceptance against reviewed needs and an accepted native model, approved trade criteria/scores and native validation remains pending; do not label this draft as a released specification.
