# SEH implementation plan

Created: 2026-10-22

## Objective and acceptance scenario
Use the supplied IFE model to demonstrate a controlled architecture change driven by a stakeholder need, reviewed in Capella, with reproducible checks and traceability. The first scenario is an explicitly proposed IFE change, selected after model inventory; no stakeholder requirement is inferred from the example model without review.

Demonstration: inspect baseline -> capture need -> propose affected functions/components/exchanges -> apply a bounded change -> review in Capella -> make a manual edit -> apply a second AI-assisted change -> prove preservation of the manual edit and unrelated UUIDs -> publish a reviewed baseline and specification artifact.

## Current status
- [x] Guided refinement tooling. See [the explorer guide](architecture-explorer.md) and the integration evidence below.
- [ ] Engineer-led four-layer acceptance, including native validation, graphical review and verification of behavior.
- [x] Inspect supplied project files and recorded version (Capella 7.1.0).
- [x] Create repository structure, operating instructions, and implementation plan.
- [x] Capture baseline SHA-256 file inventory.
- [x] Install isolated Python 3.13.7 / capellambse 0.8.1 environment and pin dependencies.
- [x] Implement read-only `seh inspect`, baseline integrity checks, and deterministic JSON inventory.
- [x] Verify six tests and unchanged sample hashes; see `docs/environment.md`.
- [ ] Remaining M1: native Capella opening/validation and provenance review.
- [x] M2 tooling: workcopy, no-op save/reload, structural snapshots/diffs, stale-base checks, checkpoint and restore into a new destination.
- [ ] M2 manual acceptance: open the workcopy and run native Capella validation; provenance review remains pending.
- [x] M3 tooling: schemas, evidence/reference validation, impact queries, and model/evidence-bound draft proposals.
- [x] User selected passenger playback status and error feedback; prepared explicit draft records and candidate function decomposition.
- [ ] M3 engineering review: confirm assumptions, requirement criteria and candidate placement before accepting records.
- [x] M4 tooling: additive OA/SA/LA/PA functions/activities, components/entities, exchanges and allocations; isolated publication, retries, checkpoints and reload/preservation reports.
- [ ] M4 native acceptance: open output in Capella, review diagram insertion and allocation/exchange consequences, and compare native validation results.
- [x] M5 tooling: repeatable Codex tasks, workflow execution, frozen run evidence, explanations and append-only review attestations.
- [ ] M5 human acceptance: review experimental architecture and record actual outcome; native validation remains pending.
- [x] M6 automated exercise and maintenance tooling: saved-state audit, explicit rebase, rename/deletion checks, and second-change preservation.
- [ ] M6 manual/native acceptance: real Capella semantic/graphical edits and before/after validation evidence.
- [x] M7 local tooling: Git initialized, Actions workflow, model/evidence checks, Git semantic comparisons and experimental model packaging.
- [ ] M7 publication/acceptance: commit identity, GitHub destination/visibility, redistribution rights, native validation, remote workflow and accepted tagged release.
- [x] M8 tooling: reproducible draft specifications, sourced score/weight inputs, weighted sums and sensitivity analysis.
- [x] M8 illustrative IFE artifacts generated from ife-m6-result; eleven focused tests passed.
- [ ] M8 acceptance: accepted native baseline/reviewed requirements, approved analysis criteria and inputs, native validation and engineering acceptance.

## M1 — Reproducible environment and read-only inventory
Dependencies: none.
1. Confirm local Capella 7.1.0 installation and manually open the reference project without saving/migrating it.
2. Verify sample provenance/license and record allowed use before GitHub publication.
3. Choose supported Python and py-capellambse versions by testing the exact sample; pin dependencies and add packaging/lock files after compatibility is established.
4. Implement `seh inspect` using a root-relative configuration path. Inventory OA, SA, LA, PA, EPBS, model IDs, exchanges, allocations, scenarios, requirements extensions, and referenced resources actually present.
5. Capture pre-existing native validation findings as a baseline; do not attribute them to SEH.
6. Implement reference hash verification.
Acceptance: clean setup loads the sample, produces deterministic inventory, leaves all reference hashes unchanged, and records native validation status independently.

## M2 — Safe model lifecycle and semantic differences
Dependencies: M1.
1. Implement `seh prepare-workcopy` and explicit output locations, including all images/resources.
2. Verify load/save/reload on an isolated copy with no intended edit; quantify file and semantic changes.
3. Implement stable-ID semantic snapshots and change reports (elements, attributes, relationships).
4. Add base-hash checks, complete-project checkpoints, and failed-operation recovery.
5. Establish single-writer workflow with Capella closed for external edits.
Acceptance: no-op save has zero unexplained semantic changes; sample is untouched; stale input is rejected; restore reproduces the checkpoint.

## M3 — Needs, evidence, and proposed changes
Dependencies: M1; M2 for application.
1. Define validated JSON schemas for needs, source citations, assumptions, decision records, and change proposals.
2. Select one small IFE change with an engineer; record original versus proposed information.
3. Store traceability in a versioned sidecar initially, linking explicit model UUIDs; assess native Requirements/PVMT integration separately.
4. Implement read-only impact queries and structured proposals with base revision, affected IDs, operations, rationale, and expected checks.
Acceptance: every proposed requirement has an explicit source or assumption; dangling model references are reported; proposal generation alone does not modify a model.

## M4 — Bounded semantic editing
Dependencies: M2, M3.
1. Prototype supported function/component/exchange/allocation operations against the selected layers.
2. Expose reviewed operations through `seh apply-change`; avoid arbitrary XML editing.
3. Validate arguments and references before writes; make retries idempotent using proposal/operation IDs.
4. Produce before/after semantic reports and explicit unsupported-operation errors.
5. Open each resulting project in Capella and run native validation; document manual diagram insertion/layout steps.
Acceptance: changes survive reload; no unintended UUID replacement; repeated proposal application adds no duplicates; invalid proposals leave no accepted partial result; Capella opens the result.

## M5 — Codex-assisted engineering workflow
Dependencies: M4.
1. Document repeatable Codex tasks for inspection, clarification, proposal generation, application, and report explanation.
2. Have Codex call the CLI tools and use structured model context.
3. Require engineer review for architecture decisions and baseline acceptance; routine checks remain automatic.
4. Record proposal, input revision, tool outcomes, model/provider information when available, and human review outcome.
Acceptance: complete one change from a natural-language request with auditable source-to-model links and accurate explanations; no fabricated analysis results.

## M6 — Manual editing and incremental maintenance
Dependencies: M5.
1. Save an engineer-authored semantic and diagram change in Capella.
2. Reinspect the saved project and rebase the next proposal on its current state.
3. Apply a second bounded change and compare the results.
4. Exercise deletion/rename impact on traceability and existing diagram references.
Acceptance: deliberate manual work and unrelated IDs are preserved; stale proposals fail safely; native validation introduces no unexplained new errors. This is the core POC acceptance milestone.

## M7 — GitHub checks and baseline releases
Dependencies: M2 for basic checks; M6 for the demonstrated lifecycle.
1. Initialize Git on main, review exclusions, then configure the chosen GitHub repository and access policy after provenance review.
2. Commit complete native model projects and associated evidence together. Keep branches short and model writes sequential.
3. Add GitHub Actions for pinned installation, unit/integration tests, baseline hash verification, model loading, custom engineering checks, and semantic diff reports.
4. Upload reports/specifications as workflow artifacts. Do not use paid LLM calls in required CI checks.
5. Add native Capella validation only after proving the runner setup; until then require recorded manual validation for baseline acceptance.
6. Tag an accepted baseline and package model resources plus reports; review model conflicts with Capella-aware comparison.
Acceptance: a deliberately broken reference fails checks; a valid reviewed change passes; a tagged package opens in the pinned Capella version and identifies all validation results.

## M8 — Specifications and decision support
Dependencies: M3, M6.
1. Generate a specification from accepted model data and reviewed needs, including allocations, interfaces, assumptions, decisions, verification criteria, and unresolved items.
2. Demonstrate one explicit trade study with sourced inputs, approved criteria, calculations, and sensitivity analysis.
3. Link generated sections and decisions to model IDs and the baseline revision.
Acceptance: specifications reproduce from the baseline; changes are traceable; computed results agree with independent checks; unsupported claims remain visible.

## Planned test categories
- Unit: proposal schemas, reference resolution, operation validation, deterministic report generation.
- Integration: fixture load, copy/save/reload, supported edits, stable IDs, semantic diff, idempotency.
- Lifecycle: stale proposals, rollback, manual-edit preservation, renamed/deleted targets.
- Native/manual: project opens, diagrams remain usable, Capella validation findings compared to baseline.

## Deferred (remaining roadmap)
Pi and multi-provider AI routing, local inference, independent external OMG SysML v2 / KerML semantic validation (Phase C) and versioned standard library execution (Phase D), live-server Eclipse SysON verification, general AIRD authoring beyond the 8 supported dataflow & architecture-blank diagrams, concurrent multi-user modeling, and automatic bidirectional Capella/SysML synchronization.

## Historical initial-planning decisions (resolved)
*Recorded from initial M1 planning (resolved in `config/publication.json`, `requirements.lock.txt`, `THIRD_PARTY_NOTICES.md`, and the milestone logs below):* sample redistribution rights; installed Capella availability; exact Python/library versions; first IFE change; GitHub organization/repository (`modelharness/seh`) and visibility; native CI runner configuration.

## M2 implementation evidence
See `docs/model-lifecycle.md`. The real IFE no-op save/reload preserved all file hashes and 5,592 object identities with zero structural differences. Recovery preserves full project resources and never overwrites existing work. Model writes remain isolated; in-place engineering edits are deferred to M4.

## M3 implementation evidence
See `docs/evidence-and-proposals.md`, `needs/ife-playback-feedback.json`, and `proposals/ife-playback-feedback.json`. Model/evidence hashes bind draft proposals to exact inputs; no model edits are performed. Impact candidates use explicit references and containment only.

## M4 implementation evidence
See `docs/apply-changes.md` and the current test results. Proposal `PROP-M4-001` is an experimental child function based on the selected DEC-001 alternative. Records remain drafts; native validation is pending.

M4 verification (2026-10-23): 40 tests passed; reference hashes unchanged; CLI retry verified; IFE output generated at `work/ife-m4-feedback/project/`. Native review remains pending.

## M5 implementation evidence
See `docs/codex-workflows.md`, `workflows/` and `runs/m5-playback-feedback/`. The session executes the real playback-feedback workflow through CLI with a pending human review; provider is caller-reported and model version remains unavailable.

## M6 automated evidence
On 2026-10-23 the user selected an automated exercise because no manual edits had been made. `work/ife-m6-result/maintenance-exercise.json` records the passing automated result. See `docs/incremental-maintenance.md`. This does not complete the human/native acceptance requirement.

## M7 implementation evidence
See `docs/versioning-and-ci.md`. Local checks/package were exercised and the full suite is recorded in reports/ci/tests.xml. GitHub publication depends on missing user inputs and AGENTS.md sample-provenance requirements; no remote release is represented as complete.

## M8 implementation evidence
See `docs/specifications-and-trade-studies.md` and `reports/m8-ife/`. Drafts preserve unresolved assumptions and baseline status; synthetic trade inputs are explicitly distinguished from measurements. No decision or approval status was overwritten.


## OA/SA/PA editing extension

Bounded add-function/activity, add-component/entity/actor, leaf allocation and exchange operations now cover OA, SA, LA and PA. Nine integration change tests, 51 unit tests and an 18-operation CLI workflow passed in an isolated checkout. See `docs/apply-changes.md` and `reports/layer-extension-validation.json` for the PA library compatibility handling and the pre-existing working-tree reference hash mismatch. Native acceptance is still pending.


## Native realization operation

Bounded PA-to-LA function/component realization creation was added on 2026-10-26. Endpoint direction/kind checks, same-SystemEngineering and component actor-role checks, stable link UUIDs, duplicate rejection and reload verification are implemented. 56 unit tests and the focused integration test passed. Other layer transition automation and native Capella acceptance remain pending; see docs/apply-changes.md.


## Adjacent earlier-layer function realizations

On 2026-10-26, bounded add_realization support was extended to SA functions realizing OA activities and LA functions realizing SA functions. The existing PA-to-LA function/component support remains. 61 unit tests and three native-realization integration cases passed. Engineering acceptance and native Capella validation remain pending.


## Automated draft SSS and SSDD reporting

Implemented on 2026-10-26: `generate-reports`, strict separate project profiles, isolated verified snapshots, typed OA/SA/LA/PA extraction, native trace chains and allocations, shared structured content, deterministic JSON/Markdown, Graphviz views, DOCX/PDF rendering, atomic publication and integrity diagnostics. Existing `generate-spec` remains compatible. The pinned reporting/toolchain setup and manually dispatched fixture workflow are documented in `docs/reporting.md`. Fifteen reporting tests passed including real Office rendering. External acceptance verification confirmed 275 objects and seven native function chains across all four formats with unchanged model and evidence. Native Capella validation, behavioral verification, human approval and hosted workflow execution remain separate gates.


## Capella style reporting views

On 2026-10-27, template sss-ssdd-2 replaced allocation graphs with explicit native allocation tables and added component Architecture Blank style views and directed functional-exchange views with native port markers. Cross-layer realization mappings remain separate tables. Projected component flows are distinguished from native component exchanges, and absent FunctionalChain objects are reported explicitly. Sixteen reporting tests passed including real DOCX/PDF rendering. Research Draft 2 is reports/sss-ssdd/review-007, with all 25 exchanges and 28 allocations checked against actual UUIDs. Model and evidence revisions remain unchanged; native validation and engineering approval remain pending.


## SSS requirement groups

On 2026-10-27 template sss-ssdd-3 added profile-driven functional, data, interface, nonfunctional and constraint subsections, preserving unclassified legacy profiles and the modeling-obligations appendix. The research profile classifies seven existing system behaviors as functional and explicitly records missing categories. Seventeen reporting tests, including Office exports, passed; research Draft 3 is reports/sss-ssdd/review-008. Engineering approval and native Capella validation remain pending.


## Native Capella 7.1.0 headless validation and sample provenance

Recorded on 2026-12-11 (see `docs/native-validation.md` and `config/publication.json`):
- Sample provenance: all 8 reference fixture files match `<capella-install>\samples\IFE_samplemodel.zip` (Capella 7.1.0.202606231255) byte-for-byte via SHA-256; Eclipse Foundation Content is licensed under EPL-2.0.
- Native headless validation (`capellac.exe`, `org.polarsys.capella.core.validation.commandline`) exited with code 0 on isolated copies of the baseline reference (913 pre-existing findings: 112 Error, 800 Warning, 1 Info), `work/ife-m5-feedback` (921 findings: +6 Errors, +2 Warnings), and `work/ife-m6-result` (923 findings: +6 Errors, +4 Warnings net).
- The 6 new errors (`DWF_DC_09`, `DWF_DC_15`, 4× `DCOM_20`) confirm that decomposing the already-allocated leaf `Process VOD Movie Controls` requires exchange delegation and leaf reallocation. `seh review-run m5-playback-feedback` recorded `changes_requested` (`7a850733-aa6c-4c01-a486-fda17f0364b3`) on 2026-12-11; graphical diagram review and baseline acceptance remain pending.

## Guided refinement and architecture exploration

On 2026-12-13 the guided CLI exercise in `scripts/guided_demo.py` produced a draft source, need and requirement, four audited proposals and four isolated applications with checkpoints. The final workcopy had four explicit function anchors, three native function realizations and four allocations on a single complete path. The structural check passed. The synthetic exercise has no human attestations, native validation or behavioral result. Reproduce it with the [explorer guide](architecture-explorer.md).

Read-only IFE exploration resolved 335 activities, functions, entities and components and 672 native relationships. The explicit playback anchor reaches SA and PA from LA and leaves OA open. Five integration tests in `tests/integration/test_guided.py` cover the full chain, stale evidence, receipt bindings, deterministic publication, invalid references, partial branches and unsafe placement.

The local regression run with `SEH_REPORT_TOOLS` enabled recorded 107 passed, zero skipped and zero failed in `reports/arcadia-tests.xml`. The packaged wheel included the matching CLI modules, HTML template and evidence schemas. The final inspection verified all eight IFE reference hashes. These are software checks only.

### Engineering priorities implemented and checked locally

See [engineering checks](engineering-checks.md) for reproducible commands and boundaries.

1. **Native validation.** The optional Capella 7.1.0 runner compared isolated pre-change and post-change copies for the synthetic LA split. Errors stayed at zero. Warnings rose from 17 to 19. Two new children lacked PA realizations and an existing port warning changed path. See `work/quality-demo/reports/native-validation/split-check/summary.md`. The archived IFE comparison in `reports/native-m5-delta/summary.md` detected all six new errors. Its HTML lacks reliable affected UUIDs and revision bindings. The installed validator runs locally. CI uses fixtures.
2. **Verification evidence.** The explorer emits a criterion plan tied to model and evidence digests. Results retain artifact hashes and optional scenario UUIDs. The SSS and SSDD accept criterion evidence. No IFE behavioral test result was supplied. The three playback criteria remain untested.
3. **Viewpoints.** Read-only IFE checks covered 39 capabilities and realizations, 13 scenarios with 80 messages and 5 state machines with 85 transitions. Saved UUIDs drive navigation. Branch semantics, timing, scenario diagram authoring and visual comparison with engineer-selected Capella diagrams remain open.
4. **Bounded refactoring.** Codex can propose a function rename or a two-child leaf split. The isolated application checks identity, port partition, allocation migration, unchanged external content and reload. Tests cover unsafe dependencies, stale inputs, retries and checkpoint recovery. Deletion, arbitrary reassignment and decisions about new child realizations remain manual.

The regression suite recorded 107 passes in `reports/quality-regression.xml`. The focused suite in `reports/quality-features.xml` included 11 additional cases from `tests/integration/test_quality.py`, for 118 distinct passing cases. These checks do not confer engineering approval.

## Native diagram workflow, locally verified in Capella 7.1.0

[Generation and additive updates](native-diagrams.md) cover OAIB, SDFB, LDFB and PDFB on isolated projects. The playback runs created six views (`vod-drawings`), extended one PA view (`vod-views`) and made no file changes on repeat (`vod-replay`). Each before/after comparison retained zero errors and 827 warnings. The structural comparison preserved 118 original diagrams and one table. See `reports/diagram-tests-2.xml` for 32 focused software tests. Native execution remains separate from CI. Engineer review of diagram content and placement is pending.

## One working Capella project

[Working model workflow](working-model.md) connects a named project to a saved snapshot. The Hearing Aid Product Family v2 capture passed native session comparison with zero errors and 67 unchanged warnings. The previous deployment was replayed in a temporary workspace and a stale retry was blocked. See `reports/working-model-tests.xml` for 101 passing tests. The live workspace has only been read.

## Schema-driven parametric budgets, trades, and static analysis gates

On 2026-12-14, `src/seh/budgets.py` and `src/seh/trades.py` were generalized from Hearing-Aid-specific hardcoding into a schema-driven parametric engine (`schema_version: 2`, backed by `src/seh/schemas/budget-study.schema.json` and `src/seh/schemas/trade-options.schema.json`) while compiling `schema_version: 1` Hearing-Aid studies through the same engine for full backward compatibility. `decisions.py` and `deployment.py` now work with both v1 and v2 parametric models. Pinned `ruff==0.17.7` and `mypy==2.4.1` gates (with strict typing on `seh.budgets` and `seh.trades`) were added to `pyproject.toml`, `requirements.lock.txt`, and `.github/workflows/model-checks.yml`. Verification: `ruff check src tests` passed (0 errors), `mypy src/seh` passed (0 issues across 34 source files), `pip check` passed, and 98 unit + integration tests (including new cross-domain LEO smallsat parametric tests in `tests/unit/test_parametric_engine.py`, plus `test_hearing_demo.py`, `test_decisions.py`, `test_ci.py`, `test_specifications.py`, `test_workflow.py`) plus `test_inspect.py`/`test_evidence.py` passed.

## SEH MCP server, layered auto-layout, and Architecture Blank diagrams

On 2026-12-14, added:
- Zero-dependency MCP JSON-RPC 2.0 stdio server (`src/seh/mcp_server.py`, console script `seh-mcp`, documented in `docs/mcp-server.md`) exposing 12 typed read-only/planning tools (including bounded `seh_context_slice` for large models) and 4 resources while keeping `apply-change`, `update-model`, and `review-run` outside autonomous MCP execution.
- Deterministic Sugiyama layered auto-layout (`src/seh/layout.py`) replacing the fixed 4-column dataflow grid in `src/seh/diagrams.py` while preserving existing coordinates on `--extend`.
- Native Architecture Blank (`OAB`, `SAB`, `LAB`, `PAB`) planning and Capella 7.1.0 Sirius generation support in `src/seh/diagrams.py`, `src/seh/diagram_gallery.py`, and `tools/native-diagrams/Diagrams.java` (verified against Capella 7.1.0 `.odesign` mappings and compiled cleanly with Capella's bundled JDK 17 `javac`).
- Verification: `javac` exit 0 on `Diagrams.java`, `ruff check src tests` exit 0, `mypy src/seh` exit 0 across 36 source files (strict typing on `budgets`, `trades`, `layout`, `mcp_server`), 96 unit + diagram integration tests passing, and a live Capella 7.1.0 native `LAB` + `PAB` smoke test (`work/arch-diagram-smoke-113751`, `arch-apply-2`) passed reload, visual PNG inspection, and Sirius-session `native_compare` (`Outcome — no_errors`, `0 -> 0` errors, `17 -> 17` warnings, semantic files unchanged).

## Enterprise MBSE upgrades: ReqIF 1.2, ExchangeItems & ICD, Multi-Fragment Live Atomicity, and Explorer v2

On 2026-12-14, implemented four enterprise MBSE capabilities:
- **OMG ReqIF 1.2 Import / Export (`src/seh/reqif.py`, CLI `export-reqif` / `import-reqif`, MCP `seh_export_reqif` / `seh_import_reqif`):** Deterministic standard-library ReqIF 1.2 XML export/import preserving SEH evidence collections and Capella model trace links while supporting external DOORS/Jama/Polarion ReqIF files, safe `--merge-into` preservation, and strict draft-only import governance (no fabricated human reviews).
- **`ExchangeItem` Editing & Automated ICD Generator (`add_exchange_item` in `proposal.schema.json`/`evidence.py`/`changes.py` + `src/seh/icd.py`, CLI `generate-icd`, MCP `seh_extract_icd`):** Bounded additive `ExchangeItem` creation in `DataPkg`/`InterfacePkg` with `FunctionalExchange` attachment, reload verification, and strict existing-element preservation; read-only isolated ICD extraction across OA/SA/LA/PA publishing `ICD.json`, `ICD.md`, and `interfaces.csv` with explicit untyped-interface gap reporting.
- **Multi-Fragment Atomic Workspace Sync (`src/seh/live.py`):** Extended `capture()` and `update()` to support simultaneous `.capella`, `.capellafragment`, `.aird`, `.airdfragment`, and `.afm` changes/additions/fragment-removals with full transactional rollback across all modified/added/removed files and subdirectories on failure while preserving initial-connect diagram-only and non-model rejection guards.
- **Explorer v2 Parametric UI (`src/seh/explorer.html`, `src/seh/explorer.py`):** Upgraded the offline single-file Explorer (`Budgets`, `Trade study`, and `Deployment` tabs plus `budget-template.json` emission) to dynamically evaluate and render any `schema_version: 2` parametric model (all 8 formula kinds, arbitrary product/mode fields, dynamic criteria/ceilings/floors) while remaining 100% backward-compatible with `schema_version: 1` Hearing-Aid studies.
- Strict `mypy` overrides extended to `seh.reqif` and `seh.icd`. Verification: `ruff check src tests` exit 0, `mypy src/seh` exit 0 across 38 source files, 108/108 unit + hearing-demo + decision tests passed (including Node.js JS syntax & v2 formula parity checks on `explorer.html`, round-trip & DOORS-style ReqIF 1.2 tests, `add_exchange_item` + IFE ICD extraction tests, multi-fragment atomic update & rollback tests, and 15-tool MCP server tests), plus `seh inspect` verified all 8 IFE reference hashes unchanged.

## Explorer Visual Workbench (Pillar 3 completion)

On 2026-12-14, upgraded the offline Architecture Explorer (`src/seh/explorer.py`, `src/seh/explorer.html`, CLI `explore --compare-workcopy`/`--compare-reference`, MCP `seh_explore`) into a self-contained visual engineering workbench:
- **Interactive Pan/Zoom SVG Architecture & Traceability Graph (`Graph` tab):** Layered 7-column SVG topology (`Requirements → OA → SA → LA → PA → PA Hosts → Verification` plus model-realization mode), cursor-centered wheel zoom and pointer-drag pan, click-to-highlight end-to-end connected path with dimming of unrelated nodes/edges, double-click native inspector dialog, and standalone `.svg` export.
- **Side-by-Side Semantic Snapshot Diff Viewer (`Diff` tab):** Backend `explorer.semantic_diff` (`--compare-workcopy` / `--compare-reference`, emitting `semantic-diff.json` and summary in `codex-brief.md`) plus 100% offline in-browser `FileReader` comparison of any two `architecture.json` files with layer/kind/search filtering and before/after field tables.
- **In-Browser Review Packet & `seh review-run` Sign-Off Export (`Review` tab):** Composes digest-bound draft review packets (`.md` and `.json`) with one-click findings prefill and generates copy-ready, shell-escaped `seh review-run` CLI commands without bypassing human CLI attestation in `runs/`.
- Verification: `ruff check src tests` exit 0, `mypy src/seh` exit 0 across 38 source files, and 110/110 unit + hearing-demo + decision tests passed (including `tests/unit/test_explorer_workbench.py` exercising end-to-end `semantic_diff` / `semantic-diff.json`, Node.js JS syntax check, `connectedSubgraph`, `computeClientDiff`, and PowerShell-escaped `buildReviewCommand`).

## Enterprise Governance, Cryptographic Provenance & Headless Capella CI (Pillar 4)

On 2026-12-14, implemented Pillar 4 production-readiness controls (documented in `docs/enterprise-governance.md`):
- **Tamper-Evident Audit Chain & OpenSSH Signing (`src/seh/provenance.py`, `src/seh/workflow.py`, CLI `init-audit-chain` / `verify-audit-chain` / `verify-signature` / `promote-baseline` / `review-run --sign-key`, MCP `seh_verify_audit_chain`):** Hash-chains `runs/audit-chain.jsonl` automatically on every run, review, and baseline promotion; verifies payload SHA-256s and detached OpenSSH `SSHSIG` signatures (`namespace: seh-attestation`) with zero external Python crypto dependencies; enforces `accepted_baseline` + `no_errors` native comparison for immutable baseline promotion manifests.
- **Cross-Platform Deterministic Java Plugin Builder (`tools/build_plugins.py`):** Compiles `SessionValidation.java` and `Diagrams.java` (`--release 17`) and packages byte-for-byte reproducible OSGi JARs (`seh.validation.session_1.0.0.jar`, `seh.diagrams_1.0.0.jar`) with fixed ZIP timestamps and `plugins-manifest.json` SHA-256 verification.
- **Dockerized Headless Linux Capella 7.1.0 CI Runner & PR Delta Comments (`docker/capella-runner/Dockerfile`, `entrypoint.sh`, `.github/workflows/native-capella-validation.yml`, CLI `format-native-pr-comment`):** Runs Sirius-session validation under `xvfb-run` and posts/updates a formatted Markdown before/after finding delta table on pull requests.
- Strict `mypy` override extended to `seh.provenance`. Verification: `ruff check src tests tools/build_plugins.py` exit 0, `mypy src/seh` exit 0 across 39 source files, live byte-for-byte deterministic plugin builds against Capella 7.1.0 (`javac 21.0.11`, `--release 17`, identical SHA-256 across two independent builds: `seh.validation.session_1.0.0.jar` = `c9ced5695c56aa0d...`, `seh.diagrams_1.0.0.jar` = `912e708b00637007...`, `--verify` passed), and 114/114 unit + workflow + hearing-demo + decision tests passed (including live OpenSSH Ed25519 `SSHSIG` signing, verification, tamper detection, baseline promotion, PR comment formatting, and 16-tool MCP server tests).

## Generic Starter Project & Optional Examples Separation

On 2026-12-14, cleaned up the repository so SEH ships by default with a minimal, domain-agnostic Capella 7.1.0 starter project (`model/Generic System/`, generated reproducibly via `scripts/build_generic_project.py`) instead of IFE or Hearing Aid:
- **Default shipped project (`Generic System`):** 3 sources (`SRC-001..003`), 3 needs (`NEED-001..003`), 3 requirements (`REQ-001..003`), 3 OA entities & activities, 3 SA components (1 system + 2 actors) & functions, 3 LA components, functions & ExchangeItems, 3 PA behavior components, hardware nodes & functions, plus cross-layer realizations, deployments, physical links, starter proposal (`proposals/generic-system-proposal.json`), and starter trade study (`decisions/generic-system-trade-study.json`).
- **Live Capella 7.1.0 Sirius-session validation on `Generic System`:** `0` errors, `34` warnings, `0` info (`no_errors`), including 8 pre-generated native editable diagrams (`OAIB`, `OAB`, `SDFB`, `SAB`, `LDFB`, `LAB`, `PDFB`, `PAB`) with facing-edge function/physical port placement and SAB root layout polish in `src/seh/diagrams.py` and `tools/native-diagrams/Diagrams.java`.
- **Optional examples isolated under `examples/`:** Moved IFE (`examples/ife/` as a self-contained project root including its model, needs, proposals, decisions, manifest, and historical `runs/`) and Hearing Aid scripts (`examples/hearing-aid/`) out of the default root, with `work/` separated into normal workspace (`work/`) and optional example workspace (`work/examples/`).
- Verification: `ruff check src tests scripts/build_generic_project.py tools/build_plugins.py` exit 0, `mypy src/seh` exit 0 across 39 source files, and 126/126 unit + integration tests passed (including `tests/unit/test_generic_starter_project.py`, `test_ci.py`, `test_inspect.py`, `test_evidence.py`, `test_lifecycle.py`, `test_specifications.py`, `test_workflow.py`, `test_hearing_demo.py`, `test_decisions.py`, and `test_mcp_server.py`).

## Open-Source & GitHub Showcase Readiness (Pass A & Pass B)

On 2026-12-14, prepared the repository for public Apache-2.0 open-source publication:
- **Pass A (Committed locally `1f9a879`):** Removed the Eclipse IFE sample model and 142.7 MB of tracked `vod-*` diagram runs from `main`; added verified on-demand `scripts/fetch_ife_example.py` (all 8 SHA-256 hashes verified); scrubbed local path/project leaks; added `LICENSE` (Apache-2.0), `THIRD_PARTY_NOTICES.md`, `CONTRIBUTING.md`, `SECURITY.md`, `CHANGELOG.md`, GitHub issue/PR templates, and bumped `pyproject.toml` to `0.2.0`.
- **Pass B (Showcase, CI & Zero-Warning Polish):** Excluded `examples/hearing-aid/` from GitHub (preserving a local backup under Git-ignored `work/examples/hearing-aid/`); eliminated `capellambse` 0.8.1 `FutureWarning`/`DeprecationWarning` noise in `src/seh/inspection.py` and `src/seh/changes.py` (`seh inspect` now exits `0` with zero warnings); upgraded `.github/workflows/model-checks.yml` to a cross-platform `ubuntu-latest` + `windows-latest` matrix; added `.github/workflows/pages.yml` (live GitHub Pages Explorer demo) and `.github/workflows/release.yml` (tagged wheel + `generic-system-capella-7.1.0.zip` + ICD + `SHA256SUMS.txt`); exported 5 vector SVG diagram previews of `Generic System` to `docs/assets/`; created `docs/README.md` documentation hub; rewrote `README.md` with badges, Mermaid architecture diagram, embedded `LAB`/`PAB` SVG previews, comparison table, and PowerShell + Bash Quickstart.
- Verification: `ruff check src tests scripts/build_generic_project.py scripts/fetch_ife_example.py tools/build_plugins.py` exit 0, `mypy src/seh` exit 0 across 39 source files, `seh inspect` exit 0 with 0 warnings, `pages.yml` Explorer build smoke-tested end-to-end (`index.html` 150 KB + `semantic-diff.json`, `--strict` exit 0), all top-level Markdown links verified (0 broken), total tracked repository size **1.59 MB** (193 files), and full test suite **171 passed, 2 skipped, 0 failed** (`pytest -q -rs`).

## Public distribution review

A wheel build using the pinned setuptools version exposed a license metadata conflict. Removing the redundant classifier restored the build. The starter walkthrough in `scripts/demo.py` exercised the recorded workflow, Explorer diff, budget and trade checks, ICD and ReqIF outputs. An isolated Capella 7.1.0 Sirius comparison retained zero errors and increased warnings from 34 to 36. The new LA function still needs allocation and PA realization. See `work/demo/reports/native-ci/summary.md` on the validation workstation.

## Quality Linting, HW/SW Co-Design, Alternative Comparison & Experimental SysML v2 Backend

Implemented prior to the cross-backend integrity and KerML milestones:
- **Arcadia Quality Linter (`src/seh/linter.py`, CLI `seh lint`, Explorer `Quality` tab, MCP `seh_lint_architecture`):** 16 deterministic `ARC-*` rules, 0–100 Health Scorecard (Grades A–F), SARIF 2.1.0 / Markdown / JSON / text output.
- **Graph-Bound HW/SW Co-Design (`src/seh/codesign.py`, CLI `seh codesign`, Explorer `Co-design` tab, MCP `seh_codesign_analyze`):** PA node compute/RAM/power utilization, physical link bandwidth, real-time latency chain margins, and advisory redeployment hints.
- **Multi-Alternative Proposal Comparison & MCP Copilot Prompts (`src/seh/alternatives.py`, `src/seh/mcp_server.py`, CLI `seh compare-alternatives`):** Ephemeral comparison of 2+ candidate proposals in isolated workspaces; expanded `seh-mcp` to 19 tools, 5 guided copilot prompts, and 4 resources.
- **Experimental OMG SysML v2 Backend, LSP & SysON Bridge (`src/seh/backends/sysmlv2/`, CLI `seh backends`, `seh lsp`, `seh syson-projects/pull/diff/push`):** Zero-dependency CST parser, multi-file semantic resolver, LSP 3.17 stdio server, capability-gated Eclipse SysON REST adapter, and compliance matrix (`docs/sysmlv2-support-matrix.md`).

## Cross-backend integrity gates & federated Capella + SysML v2 review loop (INT-01..INT-03, SYS-11..SYS-13)

Implemented in two independently reviewable milestones while preserving Capella backward compatibility, single-writer safety, and the **experimental** designation for SysML v2:
- **Milestone 1 (`INT-01`..`INT-03`):** Added versioned `federation_digest` and `analysis_digest` binding over complete input sets (`src/seh/ir.py`, `src/seh/backends/base.py`, `src/seh/workflow.py`), unified `load_federated_bundle` / `verify_frozen_bundle` across lint, codesign, impact, workflow, and Explorer, added pre-merge ID collision rejection, Capella PA port/exchange endpoint projection (`src/seh/backends/capella.py`), boundary quarantine rules (`FED-001..FED-008`), distinct `BoundaryRequirementFlowdown` validation, and parameterized Capella + SysML v2 integration tests (`tests/test_integrity_gates.py`).
- **Milestone 2 (`SYS-11`..`SYS-13`):** Added cross-boundary HW/SW co-design roll-up (`src/seh/federation_budgets.py`, CLI `seh codesign --mapping [--budget] [--records] [--variants]`), bidirectional cycle-detected witness-path impact & variant breakdown (`src/seh/federation_impact.py`, CLI `seh federated-impact`), narrow audited SysML v2 `set_attribute` with prior value/unit/reload checks (`src/seh/backends/sysmlv2/writer.py`), accessible `Federation` table view in Explorer (`seh explore --mapping --impact-element`, `federation-report.json`), mandatory bare-core tests (`tests/test_federated_budgets_and_impact.py`), and the opt-in Federated Hearing Aid showcase in companion `seh-examples` (`hearing-aid/federation/`, `hearing-aid/docs/11-federated-subsystems.md`, `tests/test_federated_hearing_aid.py`).
- Native Capella validation, independent OMG SysML v2 conformance validation, and live external SysON server runs remain tracked separately as `not_run`; engineering approval remains `pending`.


The release workflow now depends on both model-check platforms. Native runner execution uses manual dispatch on the default branch. The release and Pages jobs reuse the documented demo. Local verification covered pinned IFE import, repeat installation, protection of local edits, identical model ZIP bytes on repeat builds, and local documentation targets. GitHub-hosted checks and the Linux container require separate execution.

## Interactive review and proposal workbench

The local `seh serve` session uses the Explorer graph and gap report to initiate scoped proposals. Capella owns diagram authoring. The browser can request a checked draft and one isolated preview of the frozen inputs. Native validation, desktop update and human review remain separate.

On 2026-12-14, browser checks on an isolated copy of the demo confirmed that allocating Logical Function 4 added one relationship and cleared the ownership finding. A separate LA refinement added one function and two relationships and exposed a missing PA realization. The integration tests in `tests/integration/test_workbench.py` cover input integrity, HTTP boundaries, source preservation, full checkpoints, pending review and proposal replay. The full suite passed 180 tests with the optional IFE fixture test skipped. The preview checks established structural results only.

## KerML Phase A — SI/ISQ dimensional algebra, inheritance semantics, and `.kpar` archive mounts

Implemented clean-room Apache-2.0 KerML foundations inside `src/seh/backends/sysmlv2/` while keeping `ArchitectureGraph` lean, preserving all Capella workflows and fixtures, and keeping SysML v2 labeled **experimental**:
- **SI/ISQ Dimensional Algebra & Standard Library Catalog (`src/seh/backends/sysmlv2/kerml_units.py`, wired into `src/seh/federation_budgets.py`):** Exact integer exponent-vector dimensional analysis `(L, M, T, I, Theta, Info, Ops)` supporting base, SI/IEC-prefixed, and compound derived units (`mW*h -> mWh`, `W*s -> J`, `KiB/s -> kbps`, `mA*V -> mW`, `MHz -> Hz`, `SI::ms -> us`) with strict dimensional mismatch rejection, plus clean-room recognition of standard OMG KerML/SysML v2 library namespaces (`ScalarValues`, `ISQ`, `SI`, `Quantities`, `Base`, etc.).
- **KerML `.kerml` Syntax, Transitive `:>`/`:>>` Inheritance, Cycle Detection (`SYS-009`), & Subtype-Aware `FED-002` (`parser.py`, `resolver.py`, `linter_rules.py`, `ir.py`):** Added `.kerml` multi-file discovery and KerML keywords (`classifier`, `struct`, `datatype`, `class`, `behavior`, `function`, `feature`, `step`, plus `specializes`/`subsets`/`redefines`/`typed by`); transitive attribute/unit/port/hardware-node inheritance with `:>>` redefinition overrides; cycle-safe DFS emitting `SYS-009` on circular specialization; and subtype-aware `FED-002` boundary checks accepting declared KerML subtypes (`EnhancedAudioFrame :> AudioFrame`) while still quarantining unrelated types.
- **Clean-Room `.kpar` Project Archive Mounts (`src/seh/backends/sysmlv2/kpar.py`, `backend.py`, `backends/base.py`):** Deterministic `.kpar` builder (`create_kpar`), security-hardened reader/verifier (`read_kpar`, `verify_kpar` with ZipSlip/symlink/checksum enforcement), direct `[reference_model]` and `[[subsystems]]` `.kpar` mounting, and SHA-256 drift binding in `federation_digest` and `verify_frozen_bundle`.
- Independent OMG KerML/SysML v2 conformance validation and native Capella validation remain tracked separately as `not_run`.

## KerML Phase B — Safe unit-aware expression evaluator, `calc`/`constraint` execution, and federated budget wiring

Implemented clean-room Apache-2.0 KerML expression and constraint evaluation inside `src/seh/backends/sysmlv2/` (zero EPL-2.0 code, zero external dependencies, zero `eval()`/`exec()`):
- **Parser Support (`parser.py`):** Added full KerML expression parsing after `=`, `return` statements, `in`/`out`/`inout` parameter declarations, `assert [not] constraint` / `require constraint` / `assume constraint`, and bare result expressions inside `calc` and `constraint` blocks.
- **Unit-Aware Expression Evaluator (`src/seh/backends/sysmlv2/kerml_expr.py`):** Recursive-descent AST evaluator with bounded length/depth supporting SI/ISQ dimensional arithmetic (`1.2 [ms] + 500 [us] -> 1.7 [ms]`, `1.8 [V] * 10 [mA] -> 0.018 [W]`, `(1.8 [V] * 10 [mA]) [mW] -> 18.0 [mW]`), dimensional comparisons (`2500 [us] <= 3.0 [ms]`), boolean/conditional (`if ... ? ... else ...`), safe math built-ins (`min`, `max`, `sum`, `abs`, `ceil`, `floor`, `round`, `sqrt`, `log10`), and user-defined `calc def` calls.
- **Resolver, Linter, & Federated Budget Gate (`resolver.py`, `linter_rules.py`, `federation_budgets.py`):** Evaluates derived attribute expressions (including inherited template expressions overridden via `:>>`), `calc` usages, and `constraint`/`assert constraint` usages with cycle detection; adds `SYS-010` (asserted constraint violated) and `SYS-011` (expression/unit evaluation error); feeds evaluated formulas directly into `federation_budgets.py` with expression provenance and `FB-011` subsystem constraint enforcement.
- Independent OMG KerML/SysML v2 conformance validation and native Capella validation remain tracked separately as `not_run`.

## Phase F — Constraint-aware variant trade studies, Pareto analysis, and deterministic sensitivity sweeps

Extended SEH's existing schema-driven parametric engine (`src/seh/budgets.py`, `src/seh/trades.py`, `src/seh/schemas/trade-options.schema.json`, `src/seh/cli.py`, `src/seh/explorer.py`, `src/seh/explorer.html`) without creating a second trade engine or breaking v1/v2 backward compatibility:
- **F1 (Candidate generation & hard filtering before scoring):** Stable canonical `key`s, explicit `base_inputs`, `applied_deltas`, `binding_margins`, `tightest_margin`, `eligibility_status`, and structured `exclusion_reasons`; strict share-total (`WEIGHT_TOTAL_ABS_TOL = 1e-8`), active-mode, and finite-value validation; scoped federated (`federated_report`) and optional external validation gating (isolating DNN regressions to affected products, single-product reconciliation disagreements to the affected product, and blocking stale receipts).
- **F2 (Constraint-aware ranking & Pareto analysis):** Excludes infeasible/indeterminate/blocked candidates prior to scoring AND from the Pareto frontier (`compute_pareto`), reports per-criterion breakdowns (`criterion_breakdowns`), handles ties deterministically (`tie_detected`), and distinguishes profile-scoped Pareto membership from global Pareto membership and weighted winners.
- **F3 (Deterministic sensitivity sweeps, CLI & Explorer):** Added bounded one-at-a-time sweeps (`run_sensitivity_sweep` for `mode_share`, `mode_field`, and `product_field`) reporting `sampled` first-infeasible/first-feasible points, winner transitions, and affected requirement IDs; order-invariant `replay_digest`; `format_markdown`; CLI `seh variant-trade`; and interactive sortable comparison table, Pareto SVG + accessible table, and sensitivity sweep view in Explorer (`trade-report.json` + `trade-report.md`).
- Verification: `tests/test_phase_f_trades_and_variants.py` covers `F1a`–`F3b` (12 candidates, exact Neural `14.55 h -> 18.18 h` and Flex `864 KiB -> 160 KiB` controls, Neural `50%` DNN share `16 h` boundary + both sides, ties, zero-feasible profiles, row-order invariance, scoped federated exclusions, CLI `variant-trade`, Node.js JS syntax, and live headless browser DOM). Independent external validation, native Capella validation, and engineering approval remain tracked separately.
