# Changelog

All notable changes to SEH are documented in this file.

## Unreleased

- Added an **experimental OMG SysML v2 / KerML backend** (`seh backends`, `seh lsp` LSP 3.17 server, `seh syson-projects/pull/diff/push` capability-gated Eclipse SysON bridge, multi-file & `.kpar` archive resolution, clean-room SI/ISQ dimensional algebra, `:>`/`:>>` specialization/redefinition inheritance, safe zero-`eval` `calc` & `assert constraint` evaluation, and expression-safe `rename_element` / `set_attribute` edits).
- Added **Arcadia + SysML v2 federation** (`seh codesign --mapping`, `seh federated-impact`, `seh explore --mapping`, `FED-001..FED-008` subtype-aware boundary-contract quarantine, `FB-001..FB-011` cross-boundary budget reconciliation, bidirectional witness-path impact, and the Explorer **Federation** tab).
- Added **Phase F constraint-aware variant trade studies** (`seh variant-trade`, hard feasibility & scoped federated/external-validation gating before scoring, exact Pareto frontier computation, interactive Pareto SVG plot with numeric axis ticks & label collision avoidance, deterministic sensitivity sweeps, order-invariant `replay_digest`, and `trade-report.md`).
- Added a one-command Generic System walkthrough (`scripts/demo.py`) with a recorded proposal, architecture diff, quality scorecard, HW/SW co-design margins, trade study, ICD and ReqIF export.
- Added automated 16-rule Arcadia quality linting (`seh lint`, SARIF 2.1.0 / Markdown / JSON output, Explorer **Quality** tab, and `seh_lint_architecture` MCP tool).
- Added graph-bound HW/SW co-design analysis (`seh codesign`, PA node/link/latency chain rollups, advisory redeployment suggestions, Explorer **Co-design** tab, and `seh_codesign_analyze` MCP tool).
- Added 5 guided MCP Arcadia Copilot Prompts (`prompts/list`, `prompts/get`) and ephemeral multi-alternative proposal comparison (`seh compare-alternatives` & `seh_compare_alternatives` — 19 MCP tools total).
- Repaired clean wheel installation and added distribution notices. Model ZIPs now use stable timestamps and ordering.
- Gated software releases on both CI platforms and moved native runner execution to maintainer dispatch on the default branch.
- Checked the entire IFE sample before installation and preserved existing edits on retries.

## [0.2.0] - 2026-12-14

### Added
- **Generic Starter Project (`model/Generic System/`):** Minimal domain-agnostic Capella 7.1.0 starter project with 3 elements per view across OA/SA/LA/PA, 8 pre-generated native editable diagrams (`OAIB`, `OAB`, `SDFB`, `SAB`, `LDFB`, `LAB`, `PDFB`, `PAB`), 100% 4-layer traceability, and 0 native Capella validation errors.
- **Enterprise Governance & Provenance (Pillar 4):** Tamper-evident hash-chained `runs/audit-chain.jsonl`, zero-dependency OpenSSH `SSHSIG` signing/verification for `review-run` and `promote-baseline`, cross-platform deterministic OSGi plugin builder (`tools/build_plugins.py`), Dockerized headless Linux Capella 7.1.0 + Xvfb runner (`docker/capella-runner/`), and PR delta-comment workflow.
- **Explorer Visual Workbench (Pillar 3):** Interactive pan/zoom 7-column SVG architecture & traceability graph (`Graph` tab) with path highlighting and SVG export, side-by-side semantic snapshot diff viewer (`Diff` tab + `--compare-workcopy`/`--compare-reference` + offline local JSON comparator), in-browser review packet & `seh review-run` CLI exporter, and full `schema_version: 2` parametric UI support.
- **Zero-Dependency MCP Server (`seh-mcp`):** 16 typed read-only/draft tools (including bounded `seh_context_slice`, `seh_extract_icd`, `seh_export_reqif`, `seh_import_reqif`, and `seh_verify_audit_chain`) and 4 resources over JSON-RPC 2.0 stdio.
- **OMG ReqIF 1.2 & Automated ICDs (Pillar 2):** Deterministic ReqIF 1.2 import/export (`export-reqif`, `import-reqif`), bounded `add_exchange_item` model operation, automated ICD extraction (`generate-icd` emitting `ICD.json`, `ICD.md`, `interfaces.csv`), Sugiyama layered auto-layout, native `OAB`/`SAB`/`LAB`/`PAB` Architecture Blanks, and multi-fragment atomic workspace sync (`live.py`).
- **Schema-Driven Parametric Engine (Pillar 1):** Domain-agnostic `schema_version: 2` budget & trade-off evaluation (`budgets.py`, `trades.py`) alongside backward-compatible v1 support, plus `ruff` and strict `mypy` gates.

### Changed
- Separated optional domain examples under `examples/` (on-demand `scripts/fetch_ife_example.py` for Eclipse's EPL-2.0 IFE sample, keeping `main` lightweight).
- Prepared repository for open-source publication (`Apache-2.0` `LICENSE`, `THIRD_PARTY_NOTICES.md`, `CONTRIBUTING.md`, `SECURITY.md`, GitHub templates).
