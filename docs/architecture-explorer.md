# Architecture explorer and guided refinement

Use Codex in VS Code to elicit needs and compare alternatives. Use Explorer to review the saved Capella architecture and preview a scoped proposal. Capella owns graphical editing, layout and the saved diagrams. Both local sessions and offline reports contain project evidence.

## Review & Proposal Workbench

After [environment setup](environment.md), run `.\.venv\Scripts\seh.exe serve` on Windows or `.venv/bin/seh serve` on Linux or macOS. The browser opens on **Graph**. The service binds to `127.0.0.1:8765`. Keep the terminal running and use Ctrl+C to stop it. Use `--port` to choose a different port and `--no-browser` to print the URL only. Use a trusted workstation because local users who can open the URL can request previews.

### Try two proposals

1. In the starter graph select **Logical Component 1** and choose **Draft Proposal**. Select **REQ-001**, **Root Logical Function** and **System Function 1** as the SA anchor. Enter a proposed function name and explain the engineering rationale. **Check proposal** records a draft. Expand the affected UUIDs and evidence links before proceeding.
2. Choose **Run Local Preview**. Check that the diff adds one function, an allocation and a realization. The new branch still needs a PA realization. Review the finding before continuing.
3. To try an allocation, start a separate session after running the [demo](../README.md#quickstart). Use `seh serve --project-root work/demo --workcopy candidate --port 8766` in an activated environment. Select **Review gaps** and find **Logical Function 4**. Choose **Draft Proposal**, select the motivating requirement and an existing logical owner, then enter the rationale. Check the proposal and preview the allocation. The diff should show one added relationship with both endpoints. The source stays unchanged.

### Scope and evidence

- Each local session reviews one saved revision. The starter uses the records in `config/ci.toml`. A connected project defaults to its current captured workcopy. Use `--workcopy NAME` to choose a saved copy or `--records needs/file.json` to specify evidence relative to the project root. Workcopies use linked evidence when present or the recorded proposal inputs if the evidence digest matches. Use `seh serve --help` (or `seh explore --help`) for `--resources`, `--mapping`, `--impact-element`, `--budgets`, `--variants`, `--trade-offs`, `--require-within-budget`, `--deployment`, `--results`, `--require-verified`, `--native-report`, and comparison options.
- Interactive Arcadia drafting in `seh serve` is Capella-only and is explicitly disabled on standalone `sysmlv2` projects (submit SysML v2 proposals via `seh run-workflow` or `seh apply-change`).
- The two supported proposal types are a new activity or function with an existing owner, and assignment of an unallocated leaf to an existing owner. New functions after OA need a direct requirement anchor in the preceding layer. The workbench also lists unowned leaf functions outside the traced scope. Selecting a requirement proposes a placement for review and confers no acceptance or verification credit.
- Checks freeze the evidence and proposal in `runs/draft-…/inputs/`. Each preview consumes one checked draft, verifies input digests and runs the existing workflow and `apply-change` implementation. Find the isolated project and full checkpoint in `work/preview-…/` and the run explanation in `runs/preview-…/explanation.md`. A preview never advances the connected project or records human approval. Every alternative starts from the same source. Restart the service when source inputs change.
- The preview compares semantic changes and structural findings after reload. [Native validation](native-validation.md) and behavioral testing are separate. The service has no approval or installation endpoint. Follow the [working model procedure](working-model.md) for desktop updates.

## Open an offline snapshot

Run from the repository root after [environment setup](environment.md). Use fresh output names for each run.

```powershell
$seh = ".\.venv\Scripts\seh.exe"
& $seh explore --records needs/generic-system.json --output reports/generic-view --strict
```

Open `reports/generic-view/index.html` directly. The adjacent `architecture.json` contains the data, full UUIDs and model and evidence digests. `codex-brief.md` gives Codex the records, paths and gaps without loading every model object. Depending on the flags supplied (`--resources`, `--mapping`, `--budgets`, `--trade-offs`, `--compare-*`, `--deployment`, `--results`), `seh explore` also writes `quality-report.json`, `codesign-report.json`, `federation-report.json`, `trade-report.json`, `trade-report.md`, `budget-report.json`, `semantic-diff.json`, `deployment-report.json`, and `verification-plan.json`.

- **Overview** compares functions, entities or components, and exchanges across layers (or layerless summary on standalone SysML v2 models). Select a count to filter the model.
- **Trade study** *(shown when `--trade-offs` is supplied)* ranks eligible configurations under normalized priority weights and active `Max` / `Min` limits, renders an interactive **Pareto frontier** SVG plot (with numeric axis ticks, gridlines, selectable X/Y axes, and accessible status table), displays **Deterministic sensitivity sweeps**, and exports draft decision requests.
- **Variants** and **Budgets** *(shown when `--variants` / `--budgets` are supplied)* inspect product-family modes, active processing paths, and interactive v2 parametric resource budgets.
- **Traceability** shows source → need → requirement → candidate functions. Expand the sources and link evidence. Arrows point toward the realized function in the preceding layer. Selecting a function or component opens a detail panel with its UUID, hierarchy, relationships and reverse paths to requirements.
- **Graph** provides an interactive pan/zoom SVG architecture & traceability graph across `Requirements → OA → SA → LA → PA → PA Hosts → Verification`. Click any node to highlight its connected end-to-end path and dim unrelated elements, double-click a model node to inspect it, toggle allocations/hosts/verification or switch to model realizations, and export the view as standalone SVG.
- **Diff** displays a side-by-side semantic snapshot diff (`Added`, `Modified` with before/after fields, `Removed` elements, and relationship deltas). Embed a baseline comparison automatically via `seh explore --compare-workcopy NAME` or `--compare-reference` (which also writes `semantic-diff.json`), or load any two `architecture.json` snapshots locally in the browser offline.
- **Quality** displays the 0–100 Architecture Health Scorecard (`ARC-*` rules on Capella; `SYS-*` / `FED-*` rules on SysML v2 / federated models) with severity breakdown and per-finding remediation links.
- **Co-design** *(shown when `--resources` or `--mapping` is supplied)* displays graph-bound PA node utilization, physical link bandwidth, real-time end-to-end latency chains, and advisory redeployment hints.
- **Federation** *(shown when `[[subsystems]]`, `--mapping`, or `--impact-element` is active)* displays `federation_digest` / `analysis_digest`, mounted SysML v2 / KerML subsystems, `FED-*` boundary-contract quarantine, `FB-*` cross-boundary budget reconciliation, witness-path change impact, and the top-level engineering assessment banner.
- **Structure**, **Realizations**, **Interfaces**, and **Deployment** filter activities, functions, actors, components, native realizations, directed exchanges/ports, and physical deployments.
- **Capabilities**, **Scenarios**, **State machines**, and **Verification** inspect native behavioral viewpoints and criterion-level test observations (see [engineering checks](engineering-checks.md)).
- **Review** lists structural gaps, unresolved references, decisions, assumptions, native comparison findings, all evidence records, and an in-browser **Engineering Review Packet & Sign-Off** builder that exports draft `.md`/`.json` review packets and copies the exact local `seh review-run` CLI command (without writing to `runs/`).

The playback example has one explicit draft anchor, `LINK-001`. The saved realization path runs through SA, LA and PA. There is no OA link on that branch. Earlier [native validation](native-validation.md) found six new errors when the allocated LA leaf was split. The guided planner rejects a parent that already owns an allocation or participates in a functional exchange. Older general-purpose proposal commands remain available and require manual scrutiny.

## Enter a new need

Use **New need** to capture a verbatim statement and source locator. Optionally enter a proposed requirement and criteria. Download the new JSON into `needs/` under a fresh name. It includes the evidence in the current snapshot. To start with empty evidence, run `explore` against the reference without `--records`. The form never writes to Capella or sends content to a provider.

The CLI equivalent for a synthetic statement is

```powershell
& $seh capture-need --id RECALL --statement "I need to review my original observation after saving it." --locator "Example interview, observer" --output needs/recall.json
& $seh validate-records --records needs/recall.json
```

Add `--records needs/earlier.json` to extend an evidence set. Supply `--requirement "…"` with one or more `--criterion "…"` flags for a proposed requirement. Without them the new need remains open. Use `--kind document` for a document excerpt. Keep accepted evidence and its review history intact.

Suggested Codex request

> Follow workflows/needs-to-architecture.md for needs/recall.json. Explain the unresolved scope and propose measurable acceptance criteria without assuming thresholds. Identify existing activities and actors by UUID, compare reuse with new design, then stop for my review before OA.

## Plan one increment

After scope review, use an existing project and explicit UUIDs from inspection and impact queries. The following example uses PowerShell variables for engineer-selected UUIDs. The complete runnable fixture is below.

```powershell
& $seh plan-layer recall-oa --layer OA --records needs/recall.json --requirement REQ-RECALL --parent $oaRoot --owner $observer --name "Review a past observation" --description "The observer checks a prior record." --request "Draft the observer activity for review"
```

This requires a draft requirement already captured in the evidence. It freezes an audited proposal in `runs/recall-oa/inputs/` using the same workflow as `run-workflow` without a destination. Review the proposal and evidence together, including any existing functions that may fulfill this need. If an entity or component must be added, substitute `--create-owner "Observer" --owner-parent $entityPkg --actor` for `--owner`. New physical owners use BEHAVIOR. Omitting an owner leaves an allocation gap.

Only after authorization, with the project saved and closed in Capella, apply the frozen inputs to a new workcopy.

```powershell
& $seh run-workflow recall-oa-test --records runs/recall-oa/inputs/evidence.json --proposal runs/recall-oa/inputs/proposal.json --request "Exercise the proposed OA change" --destination recall-oa-test --allow-draft
& $seh show-run recall-oa-test
& $seh explore --workcopy recall-oa-test --output reports/oa-review
```

The input evidence remains frozen. The new `work/recall-oa-test/linked-evidence.json` contains a draft candidate link to the reloaded activity. Its digest is in the application receipt. Capture, plan and explore automatically check and use this linked evidence for guided workcopies. For other workcopies or deliberately revised evidence, pass `--records` explicitly.

After OA review, select the activity UUID from the receipt, then plan SA.

```powershell
& $seh plan-layer recall-sa --workcopy recall-oa-test --layer SA --requirement REQ-RECALL --parent $saRoot --owner $system --realizes $oaActivity --name "Present a saved observation" --description "Present the saved content on request." --request "Draft the system response for review"
```

Use the same `--workcopy` when applying this frozen proposal and a fresh destination. Repeat after review for LA realizing SA and PA realizing LA. The chosen upstream function must be explicitly anchored to the same requirement. For many-to-many refinements, exchanges, deployment and unsupported operations, follow [the modelling guideline](modelling-guideline.md) and [bounded operations](apply-changes.md). Deployment authoring and graphical layout stay in Capella.

## Exercise the whole flow

```powershell
.\.venv\Scripts\python.exe scripts/guided_demo.py work/recall-demo
```

Open `work/recall-demo/reports/recall/index.html`. The synthetic fixture runs four audited planning and application pairs against a manifest-checked test seed. Each application retains its own full checkpoint and the previous layer's links. The script supplies fixture-specific decisions only. No review events are created. This exercise tests model structure. Run native Capella validation and a behavioral scenario separately.

## Trace contract and checks

- `operation_requirements` explicitly maps each operation ID to a nonempty list of requirement IDs. Required for multiple requirements. The union must match the proposal's requirements. Each bound requirement must link to each existing target used by that operation. A single-requirement proposal defaults to that one requirement for all operations. Historical receipts are unchanged.
- `anchor_operations` lists the specific `add_function` operations that should yield draft candidate links. Only these functions become new evidence anchors. `placement` identifies design locations, so choosing a root as a parent never creates coverage by itself. Review older `candidate_target` records that were intended only as placements.
- Trace paths start from explicit, non-rejected requirement links to activities or functions with relation `candidate_target`, `allocated_to` or `satisfied_by`. Traversal uses adjacent typed native realizations within one SystemEngineering. It retains every branch and deduplicates identical paths by UUIDs. It never treats an exchange, a verification reference or a shared parent as a realization.
- `--strict` publishes the report and returns a failing status for structural gaps including missing source evidence, needs without active requirements, missing anchors or layers, ambiguous or missing allocations on traced functions, and model reference errors. Invalid evidence or dangling evidence UUIDs fail before publication. A strict pass can contain drafts and unresolved assumptions. It establishes neither stakeholder acceptance nor test results.
- Counts cover the saved OA, SA, LA and PA projection on Capella projects (or `layerless_sysmlv2` coverage on standalone SysML v2 projects). The explorer checks structural references, not all Capella or OMG SysML v2 constraints. See [engineering checks](engineering-checks.md) for capability, scenario, state-machine and verification views. AIRD diagrams, timing, nonfunctional behavior and EPBS require separate engineering review. This snapshot must be regenerated after saved edits.
