# SEH Documentation Hub

Complete documentation for the **Systems Engineering Harness (SEH)** — an agent-assisted, deterministic systems engineering workbench with **Arcadia / Eclipse Capella 7.1.0** as its primary backend and an **experimental OMG SysML v2 / KerML backend** with cross-model federation.

---

## Getting Started

| Document | Description |
| :--- | :--- |
| [Environment & CLI Setup](environment.md) | Python 3.13 + `py-capellambse` 0.8.1 setup, CLI commands, and local verification. |
| [Architecture Explorer](architecture-explorer.md) | Single-file offline HTML workbench: traceability graph, semantic diff viewer, quality scorecard, HW/SW co-design, federation view, parametric budgets/Pareto trade studies, and review-packet builder. |
| [Model Editing Workflow](model-workflow.md) | Single-writer Capella rules, workcopy isolation, checkpoints, and safe commit rhythm. |
| [Agent-Driven Modelling Guideline](modelling-guideline.md) | End-to-end Arcadia lifecycle (OA → SA → LA → PA), User / Agent / Deterministic SW boundaries, and Capella well-formedness rules. |

---

## Arcadia Modelling, Changes & Diagrams

| Document | Description |
| :--- | :--- |
| [Model Lifecycle & Safeguards](model-lifecycle.md) | Workcopy preparation, no-op verification, structural diffs, checkpoints, and restore-to-new-directory recovery. |
| [Applying Bounded Changes](apply-changes.md) | Deterministic `apply-change` and `restore-change` across OA/SA/LA/PA functions, components, exchanges, exchange items, and allocations. |
| [Native Capella Diagrams](native-diagrams.md) | Sugiyama layered auto-layout (`plan-diagrams`) and headless Capella 7.1.0 generation of native editable `OAIB`/`OAB`/`SDFB`/`SAB`/`LDFB`/`LAB`/`PDFB`/`PAB` diagrams. |
| [Incremental Maintenance](incremental-maintenance.md) | `audit-workcopy` and `rebase-proposal` for preserving manual Capella edits alongside automated proposals. |
| [Working Model Reference](working-model.md) | Live multi-fragment capture (`capture-model` / `update-model`) and working model conventions. |
| [Architecture Decisions & Budgets](architecture-decisions.md) | Schema-driven v2 parametric budgets, trade options, and design decision records. |
| [Physical Deployment](physical-deployment.md) | Physical `BEHAVIOR` to `NODE` deployment modelling, graph-bound HW/SW co-design (`seh codesign`), hardware margins, and deployment verification. |
| [SysML v2, KerML & Federation Support Matrix](sysmlv2-support-matrix.md) | Experimental OMG SysML v2 / KerML backend (`seh backends`, `seh lsp`, `seh syson-*`), clean-room SI/ISQ & `calc`/`constraint` evaluation, and Arcadia + SysML v2 federation (`seh codesign --mapping`, `seh federated-impact`). |

---

## AI Agents, MCP & Engineering Evidence

| Document | Description |
| :--- | :--- |
| [SEH MCP Server](mcp-server.md) | Zero-dependency stdio Model Context Protocol server (`seh-mcp`) exposing 19 read-only inspection, quality lint, co-design, ReqIF, ICD, parametric, and draft-planning tools, 5 copilot prompts, and 4 resources. |
| [Codex Engineering Workflows](codex-workflows.md) | Repeatable workflow playbooks (`workflows/`), `run-workflow`, `show-run`, and explicit human `review-run` attestations. |
| [Evidence & Proposals](evidence-and-proposals.md) | Stakeholder sources, needs, requirements, impact analysis, and explicit ID-backed traceability. |
| [Specifications & Trade Studies](specifications-and-trade-studies.md) | `generate-spec`, OMG ReqIF 1.2 interchange, automated ICDs (`generate-icd`), and Phase F constraint-aware trade studies with Pareto analysis & deterministic sensitivity sweeps (`seh variant-trade`). |
| [SSS / SSDD Report Bundles](reporting.md) | Generating matching draft Markdown, JSON, DOCX, and PDF specification bundles with provenance checks. |

---

## Validation, Enterprise Governance & CI

| Document | Description |
| :--- | :--- |
| [Enterprise Governance & Headless Capella CI](enterprise-governance.md) | Hash-chained audit log (`runs/audit-chain.jsonl`), OpenSSH `SSHSIG` cryptographic signing, reproducible OSGi plugin builds (`tools/build_plugins.py`), and manual Linux Capella 7.1.0 comparisons with Xvfb. |
| [Engineering Checks](engineering-checks.md) | Automated Arcadia quality linting (`seh lint`), HW/SW co-design (`seh codesign`), structural/behavioral verification, multi-alternative comparison (`seh compare-alternatives`), reversible refactoring, and native Capella comparison. |
| [Native Capella Validation](native-validation.md) | Sirius-session validation runner, error/warning deltas, and baseline acceptance rules. |
| [Versioning & CI](versioning-and-ci.md) | Cross-platform GitHub Actions checks (`model-checks.yml`), live Explorer Pages demo (`pages.yml`), and release packaging (`release.yml`). |
| [Implementation Plan](implementation-plan.md) | Milestone history (M1–M8, Pillars 1–4, SysML v2 / KerML Phases A–B, Federation, and Phase F) with recorded verification evidence. |
| [IFE Playback Architecture Case Study](ife-playback-architecture.md) | Historical case study notes for the optional In-Flight Entertainment example (fetchable via `scripts/fetch_ife_example.py`). |

---

## Diagram Previews (`Generic System`)

Vector SVG renders exported directly from the shipped `model/Generic System/` Capella 7.1.0 project (0 native errors):

- [OAB — Operational Architecture Blank](assets/generic-system-oab.svg)
- [SAB — System Architecture Blank](assets/generic-system-sab.svg)
- [LDFB — Logical Data Flow Blank](assets/generic-system-ldfb.svg)
- [LAB — Logical Architecture Blank](assets/generic-system-lab.svg)
- [PAB — Physical Architecture Blank](assets/generic-system-pab.svg)
