# Engineering checks and bounded refactoring

Run from the repository root after [environment setup](environment.md). All examples use fresh output names. The [Codex workflow](../workflows/refactor-and-verify.md) separates evidence, candidate decisions and engineering review.

## Automated quality, co-design, federation & trade checks

Alongside behavioral inspection and native Capella comparison below, SEH provides deterministic engineering checks across both Capella and experimental SysML v2 models:

- `seh lint --records needs/generic-system.json --format text|json|markdown|sarif` — 16 Arcadia quality rules (`ARC-*`) or SysML v2 / federation rules (`SYS-*`, `FED-*`) with a 0–100 Health Scorecard.
- `seh codesign --study decisions/generic-system-resources.json` — graph-bound PA node utilization, physical link bandwidth, and real-time latency chain rollups (add `--mapping` for federated Capella + SysML v2 rollups).
- `seh compare-alternatives --records needs/generic-system.json --proposal a=proposals/a.json --proposal b=proposals/b.json` — ephemeral multi-proposal comparison without mutating the project.
- `seh federated-impact` — bidirectional Capella + SysML v2 witness-path impact and product-variant breakdown.
- `seh variant-trade` — Phase F constraint-aware variant trade studies, Pareto frontier, and deterministic sensitivity sweeps (see [specifications-and-trade-studies.md](specifications-and-trade-studies.md)).

## Inspect behavior

```powershell
$seh = ".\.venv\Scripts\seh.exe"
& $seh explore --records needs/generic-system.json --output reports/behavior
```

Open `reports/behavior/index.html` locally. All views are report artifacts. The AIRD file remains unchanged.

- **Capabilities** connects operational capabilities, system capabilities and capability realizations. Select a related capability, participant, involved function or owned scenario to follow its native UUID.
- **Scenarios** shows message direction and participant roles. Click a role to filter, then expand a message for its send and receive fragments, operation and functional exchange. The order follows saved send fragments. Branches and loops are flattened. No timing or executable behavior is implied.
- **State machines** shows transitions, triggers, guards, regions and nesting. Select a state to inspect its incoming and outgoing transitions and navigate to adjacent states. A guard identifier alone does not provide its expression.
- **Verification** connects each criterion to its requirement, needs, sources, supplied tests and optional native scenario. **Review** shows structural findings and any supplied native comparison. Missing downstream realizations of children are flagged even when a grouping function has a complete path.

## Compare native findings

Save and close the relevant project in Capella Desktop first. The local runner uses the installed Capella 7.1.0 command-line validator and an isolated temporary project and workspace per run. It compares an applied workcopy's original full checkpoint with its current saved files. It checks source hashes before and after validation.

```powershell
$capella = "C:\path\to\capella\capellac.exe"
& $seh native-compare --workcopy WORKCOPY --capella $capella --output reports/native-review
& $seh explore --workcopy WORKCOPY --records needs/records.json --native-report reports/native-review/comparison.json --output reports/current-review
```

Replace WORKCOPY and the evidence path with the actual inputs. For a guided application, omit `--records` to use its digest-checked linked evidence. Add `--capella $capella` to an authorized `run-workflow` application to perform comparison automatically and record the result in the audit trail. An unsuccessful native check marks the workflow failed and retains the experimental output and recoverable checkpoint for diagnosis.

Read `summary.md`, `comparison.json`, native HTML and logs together. The comparison counts repeated findings using severity, rule, origin, resource and message. Time is excluded. Capella's HTML does not provide a reliable affected-object UUID column. A path or name change can remove one finding and introduce another. SEH never guesses an ID from a label. Use the semantic diff and native IDs alongside the findings.

- New errors, detected disabled constraints, unreadable reports, changed inputs or validator failure return a nonzero exit. Existing errors remain visible. A delta with no new errors can still have warnings and pre-existing errors.
- Live comparisons carry both project digests, both raw HTML hashes and the validator executable hash. The explorer and human review workflow recheck the bound model digests and recompute the findings. An accepted baseline requires accepted evidence, an unchanged applied output, explicit human instruction and a bound comparison with zero errors and no detected disabled rules. No run issues a review automatically.
- For historical HTML, use `seh compare-findings --before BEFORE.html --after AFTER.html --output reports/history`. Archive comparisons have no verified model revisions and cannot establish acceptance. The local runner is optional. CI uses deterministic fixtures and does not require Capella or a model provider.

### Full Sirius session for IFE

In the 7.1.0 installation used for [the playback experiment](ife-playback-architecture.md), the stock command line loaded the AIRD without opening the Sirius session needed for rich-text image and hyperlink checks. The SEH extension opens that session, runs the same native validation command and closes the session without saving. It does not change rule preferences. Run the following once from the repository root with a new destination name and space for a local copy of the installed toolchain.

```powershell
.\tools\session-validation\prepare.ps1 -Installation C:\path\to\capella -Name session-validator
$validator = "work/session-validator/capella/capellac.exe"
& $seh native-compare --workcopy vod-final --capella $validator --open-session --output reports/native-session-recheck
```

The builder uses the Capella 7.1.0 distribution's bundled JDK and the SEH source under `tools/session-validation`. Only the isolated installation receives the extension. Keep the local distribution under ignored `work/` and out of published artifacts. On the first start, Eclipse may take several minutes to rebuild caches. Both `native-compare` and `run-workflow` support `--open-session` with `--capella`. The runner records the extension hash and checks for session confirmation in both logs. Compare like-for-like runs. A comparison between a stock CLI result and an open-session result can reflect validator context alone.

### Trace individual exchanges

For `add_exchange`, use optional `realizes_exchange_id` with the UUID of an existing functional exchange one layer earlier. Include that UUID in the affected scope and supply explicit evidence links. Both endpoint functions must directly realize their corresponding earlier functions before exchange creation. The workflow creates native exchange realizations and, where both layers have ports, aligned port realizations. Reload checks cover the new relationship UUIDs, direction, containment and endpoints. Navigate both directions under **Interfaces -> Exchange realizations**. Internal flows can remain unmapped for review.

## Bind an observed test result

The explorer writes `verification-plan.json` with exact model and evidence digests. Each criterion ID hashes the requirement ID and exact criterion text. Changing a criterion or switching models invalidates the corresponding input binding. Preserve the plan used for the actual test.

For the following command, supply the observed test data, the exact criterion ID from the plan, and a real test artifact inside the project. Use an ISO 8601 timestamp with a timezone. These variables represent test inputs, never defaults.

```powershell
$plan = Get-Content -Raw reports/behavior/verification-plan.json | ConvertFrom-Json
& $seh record-test --records needs/generic-system.json --requirement REQ-001 --criterion-id $criterionId --model-digest $plan.model_digest --evidence-digest $plan.evidence_digest --test-id $testId --method $method --status $status --observed $observation --executed-at $timestamp --artifact $evidenceFile --output verification/result.json
& $seh explore --records needs/generic-system.json --results verification/result.json --require-verified --output reports/verified-view
```

Use the same `--workcopy` throughout when testing a saved variant. Add `--scenario UUID` for an explicitly associated native scenario. `record-test` validates and records a supplied observation. It does not run a simulator, infer success from a test log or sign the observation. Keep project integrity checks and native validation separate from behavioral results.

Repeat `--results` for every applicable observation, including failures. A result is identified by criterion, test ID and execution time. Duplicate executions, missing or modified artifacts, stale revisions, unknown criteria and mismatched requirements fail validation. The output freezes the supplied records and raw artifacts. Only supplied results count. A later pass cannot hide an included failure. The aggregate prioritizes failed, blocked, inconclusive, not run, then passed. Use `--require-verified` to require all active criteria to pass and `--strict` for structural gaps. Without results the status remains `not_run`.

To include criterion results in the SSS and SSDD bundle, add each to the profile's `verification_evidence` array with its exact requirement ID.

```json
{"kind":"criterion_result","path":"verification/result.json","requirement_ids":["REQ-001"]}
```

## Refactor an allocated function

Use `plan-refactor` for a single function rename or two-child split. It creates a frozen review packet. A separate authorized `run-workflow` application is required. The CLI checks the model and evidence revisions, original name, scope, complete port assignments and supported dependencies. Use `impact` and the explorer to inspect affected IDs before planning.

The following example uses only the dedicated synthetic fixture. The CLI selects the exact operation by ID. It does not infer relationships by name or order.

```powershell
$root = "work/refactor-demo"
.\.venv\Scripts\python.exe scripts/prepare_reporting_demo.py $root
$receipt = Get-Content -Raw "$root/work/demo/application.json" | ConvertFrom-Json
$leaf = ($receipt.outcomes | Where-Object operation -eq OP-LA).id
$port = ($receipt.outcomes | Where-Object operation -eq OP-ELA).source_port_id
& $seh impact $leaf --project-root $root --workcopy demo --depth 2
& $seh plan-refactor split-plan --project-root $root --workcopy demo --records needs/records.json --requirement REQ-DEMO --target $leaf --action split_leaf --name "Publish stored observation" --second-name "Maintain observation history" --first-port $port --request "Synthetic split test" --rationale "Separate publication from retention for an isolated refactoring test."
```

Inspect `runs/split-plan/inputs/` under the demo root. To rename instead, use `--action rename_function --name "New name"` with no child or port options. Review the plan before application. With the relevant project closed, apply the authorized fixture change and review the output.

```powershell
& $seh run-workflow split-check --project-root $root --workcopy demo --destination split-checked --allow-draft --request "Synthetic split test" --proposal runs/split-plan/inputs/proposal.json --records runs/split-plan/inputs/evidence.json --capella $capella
& $seh show-run split-check --project-root $root
& $seh explore --project-root $root --workcopy split-checked --native-report reports/native-validation/split-check/comparison.json --output reports/split-review
```

For recovery use `seh restore-change split-checked restored --project-root $root`. All destinations must be new. Exact retries on unchanged outputs are idempotent.

**Supported boundary.** Rename preserves the activity or function UUID. Splitting requires a single allocated SA, LA or PA leaf. Repeat `--first-port` or `--second-port` for every port exactly once. The parent remains as a grouping function with its original realizations. Its original allocation is retargeted to the first child. A new allocation binds the second child to the same owner. Existing ports move by containment with their UUIDs and exchange endpoints intact. SEH checks the reloaded model and permits only the declared field, ownership and addition changes. It preserves saved manual changes outside that scope.

**Manual review.** The split refuses unsupported incoming dependencies such as functional-chain involvement or interaction-state references. OA interactions, deletion, arbitrary owner changes, child realization choices, internal exchanges and diagram layout require separate engineering work. A child without ports may need an explicit interface proposal. Native validation, behavior tests and visual review remain independent.
