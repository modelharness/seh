# From a product trade study to a Capella decision proposal

This guide covers turning an eligible configuration from SEH's **Trade study** (`seh variant-trade` / Explorer **Trade study** tab) into a frozen Capella decision proposal (`seh plan-decision`). For runnable examples, see the [Generic System demo](../README.md#quickstart) or the companion [Hearing Aid Product Family showcase](https://github.com/modelharness/seh-examples).

## Review a choice (Phase F Pareto, sweeps & limits)

Run `seh variant-trade` (or open **Trade study** in Explorer) to evaluate candidate product + upgrade-axis configurations. Hard budget limits, required providers, user `Max`/`Min` bounds, and any active federated or external-validation gates exclude infeasible or blocked candidates **before** Pareto evaluation and weighted scoring (`trade-report.json`, `trade-report.md`, and order-invariant `replay_digest`).

In Explorer's **Trade study** tab, choose a priority profile, inspect the **Pareto frontier** plot and **Deterministic sensitivity sweeps**, and adjust scoring weights or `Max`/`Min` limits. Under **Architecture decision**, select an eligible configuration. The preview shows the physical parent, provider components, affected requirements, planned checks, resource margins and exchanges retained by the variant. Review the alternative even when it ranks first. Write down why this choice is preferable, what was rejected and what still needs measurement. Select **Download draft decision**.

The exported selection preserves the original trade study digest, edited preferences, candidate ID, variant digest, parent UUID and rationale. It is a draft. Keep the original study as the `--trade-offs` input. The planner uses the preferences in the selection to recompute eligibility and ranking. A new study or architecture revision requires a new selection.

## Freeze and inspect

For the local demo, save the download as `work/hearing-family/config/decision-draft.json`. Use a new run ID for each alternative. Use the project directory that contains the original variant and budget files.

```powershell
$seh = '.\.venv\Scripts\seh.exe'
$project = 'work/hearing-family'
& $seh plan-decision host-plan --project-root $project --workcopy platform --selection config/decision-draft.json --variants config/variants-platform.json --budgets config/budgets-platform.json --trade-offs config/trade-platform.json
& $seh show-run host-plan --project-root $project
Get-Content "$project/runs/host-plan/inputs/proposal.json"
```

The planner checks the source workcopy, family, budgets, study and selected providers. It rejects failed limits, unknown costs, missing required features, incompatible physical parents, stale inputs and missing rationale. It allows an eligible alternative below the top score. The Essential example illustrates selecting more runtime under the affordability profile.

The proposal adds one PA hardware node under the common physical parent of the chosen providers. The description records capacity, energy and processing assumptions. Existing functions, allocations, diagrams and unselected design options remain available. The proposal does not assign behavior to hardware, change deployment, remove alternatives, or establish requirement satisfaction.

## Apply an authorized experiment

Save and close the source in Capella. Use a [private native runner](native-diagrams.md). Select an unused destination. Reuse the frozen inputs without editing them.

```powershell
& $seh run-workflow host-trial --project-root $project --request "Evaluate the selected host" --workcopy platform --records runs/host-plan/inputs/evidence.json --proposal runs/host-plan/inputs/proposal.json --destination host-trial --allow-draft --capella work/diagram-runner/capella/capellac.exe --open-session
& $seh show-run host-trial --project-root $project
& $seh explore --project-root $project --workcopy host-trial --strict --native-report reports/native-validation/host-trial/comparison.json --output reports/host-trial
```

Review the **Review** tab for decision links to the new node, parent and provider components. To recover the original project in a new copy use `seh restore-change host-trial host-restored --project-root work/hearing-family`. Keep the plan, application receipt and comparison together. Review attestations remain separate.

Continue with [physical deployment](physical-deployment.md) to place the selected behavior components on the new host and inspect their capacity margins.

## Example evidence

The Flex plan follows the illustrative provider-choice preference. The decision packet records both providers, the 80 mWh cell, 1024 KiB RAM, scores, alternative exclusions, four traced requirements and eight pending checks. These inputs are synthetic. No engineer selection or approval was recorded.

The experimental run created `Flex hardware (DEC-flex-plan)`. Search for UUID `43493130-2961-56d9-9b4b-b9a24843ffce` in the explorer. Import the ZIP into a fresh Capella workspace because it retains the family project name. The original seven diagrams are unchanged. Inspect the new node under Physical Architecture > Structure > Physical System.

The native comparison found zero errors and 67 warnings, including two new warnings. Review logical component realization (TC_DC_09) and configuration item coverage (TJ_PA_09) before considering promotion. The receipt binds the resulting UUID to the frozen decision and affected requirement IDs.
