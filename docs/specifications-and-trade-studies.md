# Specifications and trade studies (M8 & Phase F)

SEH supports two complementary trade-study workflows plus source-bound specification generation (`generate-spec`):

1. **M8 Qualitative / Preference Trade Studies (`seh generate-spec`, `seh trade-study`):** Source-bound Markdown/JSON specification bundles and fixed-scale preference trade studies (`specifications.py`).
2. **Phase F Constraint-Aware Parametric Variant Trade Studies (`seh variant-trade`):** Schema-driven `schema_version: 2` variant/upgrade-axis enumeration (`trades.py`, `budgets.py`) with hard feasibility & scoped federated/external-validation gating before scoring, exact **Pareto frontier** computation, **deterministic one-at-a-time sensitivity sweeps**, an order-invariant `replay_digest`, and `trade-report.json` + `trade-report.md` outputs (also rendered interactively in Explorer's **Trade study** tab).

All draft outputs remain explicitly labeled as draft until backed by accepted evidence, approved criteria, and independent verification.

## Commands

```powershell
# M8 specification & preference trade study (Generic System starter)
seh generate-spec --records needs/generic-system.json --study decisions/generic-system-trade-study.json --output reports/generic-spec
seh trade-study --records needs/generic-system.json --study decisions/generic-system-trade-study.json

# Phase F constraint-aware parametric trade study with Pareto & sensitivity sweeps
seh variant-trade --budgets decisions/generic-system-budget-v2.json --trade-offs decisions/generic-system-trade-v2.json --output reports/generic-variant-trade --json
```

For federated Capella + SysML v2 models, add `--resources <study.json> --mapping <mapping.json>` (and optionally `--variants`, `--sweeps`, `--external-validation`, or `--require-external-validation`) to gate candidate eligibility against live federated margins (`TRADE-FED-*`, `TRADE-KERML-CONSTRAINT`, `TRADE-RECON-DISAGREEMENT`, `TRADE-EXT-VAL-GAP`, `TRADE-STALE-FED`) before Pareto evaluation and weighted ranking.

Omit `--workcopy` to use the verified reference model, or omit `--study` for a specification without a trade study. Output paths must be new directories under `reports/`. Existing artifacts are not overwritten. Input paths are relative to the project root; all commands support `--project-root` and `--json` output. Generating reports never modifies the model, evidence or decision records.

## Specification contents
`specification.md` contains sources, needs, requirements, source/assumption links, decision alternatives and selected alternative, verification criteria (not yet verified), explicit model UUID traceability, proposed links from the applied change when available, and serialized allocations/interfaces. The JSON companion includes the complete semantic node index, relationship endpoints/ports, input model-resource digest and evidence digest. Functional/component exchanges and component-functional allocations are inventoried; this is not a proof of interface compatibility, correct allocation, or complete system specification.

When a workcopy contains application records, the report distinguishes whether the current files still match that application state. The input model digest always identifies the exact saved revision. Reproducing with identical model/evidence/study inputs produces identical artifacts. Report generation does not infer accepted status from native files or from a successful Python load.

The markdown specification includes a readable relationship inventory; use UUIDs and the JSON node index to resolve unnamed allocation/port endpoints. No missing engineering value is synthesized to complete the document. Unknown timing/accessibility criteria and native/human validation remain in unresolved items.

## Historical worked trade study (M8 IFE fixture)
The original M8 IFE fixture (`decisions/ife-playback-trade-study.json`, now superseded at the repository root by `decisions/generic-system-trade-study.json` and `decisions/generic-system-trade-v2.json`) compared a dedicated feedback subfunction with extending the display function. Each score and weight linked to a source statement with a locator and kind on a fixed 0-100 preference scale:
- responsibility clarity: weight 0.6; ALT-1 score 80, ALT-2 score 50;
- implementation simplicity: weight 0.4; ALT-1 score 50, ALT-2 score 80.

Weighted totals: ALT-1 = 0.6*80 + 0.4*50 = 68; ALT-2 = 0.6*50 + 0.4*80 = 62. These are preference scores, not latency, cost, reliability or validated design quality. The illustration does not justify or override DEC-001's user-selected alternative.

One-at-a-time sensitivity varies each criterion weight across 0, 0.25, 0.5, 0.75 and 1, renormalizing the others proportionally. At clarity weight 0.5 the alternatives tie; below it ALT-2 leads and above it ALT-1 leads. All ties are retained. JSON contains weights, scores and leaders for each case. This is a discrete sensitivity sweep, not uncertainty propagation or multi-objective optimization.

Inputs require unique IDs, exactly one score per criterion per alternative, finite values, valid source/decision/model references, 0-100 scores and nonnegative weights summing to 1. Null scores return an incomplete study with no ranking rather than filling a value. Calculation uses Decimal; JSON numeric results are rendered as numbers. Approval eligibility requires accepted evidence, approved criteria, and accepted non-assumption study sources. These are recorded attestations, not authenticated signatures. Computation itself does not approve a decision.

## Verification and acceptance
The original M8 IFE draft (`reports/m8-ife/`) was generated from the historical `ife-m6-result` workcopy; CI now validates the tracked `Generic System` reference (`decisions/generic-system-trade-study.json`, `decisions/generic-system-trade-v2.json`). Automated tests in `tests/unit/test_m8_spec_and_trade.py`, `tests/unit/test_parametric_engine.py`, and `tests/test_phase_f_trades_and_variants.py` cover independent weighted sums, rank changes/ties, hard-constraint exclusion before Pareto evaluation, deterministic sensitivity sweeps, row-order invariance (`replay_digest`), scoped federated gating, protected output paths, and source hash preservation.

Tooling is implemented; acceptance against reviewed needs, approved trade criteria/scores, and native validation remains project-specific and separate. Do not label draft outputs as released specifications.
