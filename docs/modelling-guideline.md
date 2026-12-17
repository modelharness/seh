# Agent-Driven SEH Modelling Guideline (Arcadia / Capella 7.1.0)

> **Audience:** Dual-purpose operational handbook for **Systems Engineers** and **AI Engineering Agents** working in the Systems Engineering Harness (`seh`).
>
> **Scope:** Grounded in currently implemented SEH capabilities (Python 3.13, `py-capellambse` 0.8.1, Capella 7.1.0, additive OA/SA/LA/PA editing, `add_exchange_item`, adjacent function/component/exchange realizations, bounded leaf refactoring `rename_function`/`split_leaf`, PA deployment & physical links, native `OAIB`/`OAB`/`SDFB`/`SAB`/`LDFB`/`LAB`/`PDFB`/`PAB` diagram authoring with Sugiyama auto-layout, multi-fragment Capella sync `connect-model`/`capture-model`/`update-model`, 16-rule `seh lint`, graph-bound `seh codesign`, `seh compare-alternatives`, Phase F `seh variant-trade` Pareto & sweeps, OMG ReqIF 1.2 & ICD export, offline Architecture Explorer & criterion verification, hash-chained `runs/audit-chain.jsonl` with optional OpenSSH `SSHSIG` signing, `seh-mcp` server, SSS/SSDD report bundles, Sirius-session headless Capella validation, and an experimental SysML v2 / KerML backend & federation engine — see [sysmlv2-support-matrix.md](sysmlv2-support-matrix.md)). Remaining manual Capella handoffs and planned extensions are separated in [Appendix A](#appendix-a-planned--future-extensions).

---

## 1. Purpose and Non-Negotiable Invariants

SEH combines three complementary strengths: human engineering judgment, LLM-assisted elicitation and structured authoring, and deterministic software verification/mutation. To keep models auditable and trustworthy, every participant MUST follow these invariants:

1. **Immutable Reference Fixture:** Never write to `model/Generic System/` (or any configured reference fixture such as optional `examples/ife/model/IFE_samplemodel/`). All automated mutations target a **new, isolated workcopy** under `work/`.
2. **Single-Writer Capella Discipline:** Save and **close** the project in Capella desktop before running any external SEH write, headless Capella CLI run, or Git checkout. On-disk SHA-256 hashes cannot see unsaved in-memory editor changes.
3. **No Raw XML Patching:** All automated semantic edits MUST flow through supported `seh` CLI commands (`py-capellambse` APIs). Never edit `.capella`, `.aird`, or `.afm` XML directly.
4. **Explicit UUID Traceability:** Every traceability link, proposal target, and reporting anchor MUST cite explicit model UUIDs. Never infer relationships from list order, matching names, or priority labels.
5. **Epistemic Separation:** Distinguish verbatim stakeholder **sources**, unresolved **assumptions**, **needs**, proposed **requirements**, **decisions**, and verified **facts**. Never invent numeric thresholds, performance limits, or human approvals.
6. **Layer-Gated Experimentation:** Read-only inspection, validation, impact analysis, and draft reporting may run freely. Model-changing proposals are authored and reviewed **one Arcadia layer (or bounded increment) at a time**; the agent pauses for engineer confirmation of assumptions and architectural decisions before advancing to the next layer.
7. **Deterministic Checks != Engineering Correctness:** Passing JSON schema validation, Python reload checks, or additive preservation checks does **not** constitute native Capella validation, behavioral verification, or baseline acceptance.
8. **Human Attestation Integrity:** Never invoke `seh review-run` without an explicit human review instruction, and never impersonate a reviewer. Unsigned review events are append-only CLI attestations; use `--sign-key` / `seh verify-audit-chain` for optional cryptographic OpenSSH `SSHSIG` signatures (see [enterprise-governance.md](enterprise-governance.md)).

---

## 2. The Three-Actor Operating Model

Every action in the SEH workflow belongs cleanly to one of three actor lanes:

| Actor Lane | What This Actor Owns | Hard Boundaries (What This Actor Does NOT Do) |
| :--- | :--- | :--- |
| **User (Systems Engineer / Reviewer)** | Stakeholder intent, domain decisions, confirming/rejecting assumptions & requirements, selecting architecture alternatives, authorizing experimental sessions, authoring Capella diagrams and unsupported model edits (deletions, reassignments, EPBS, FunctionalChains, physical links), visually reviewing diagrams/PDFs, issuing explicit `review-run` instructions, and approving Git publication / baseline promotion. | Does not manually hand-compute SHA-256 digests, manually verify 5,000+ XML element preservations, or hand-assemble JSON audit receipts. |
| **Agent (LLM Assistant)** | **1. Text & Elicitation:** Clarifying questions, capturing verbatim user statements, surfacing assumptions, explaining semantic diffs & Capella validation findings.<br>**2. Structured Authoring & CLI Execution:** Drafting schema-valid evidence JSON (`needs/*.json`), multi-operation proposals (`proposals/*.json`), trade-study inputs (`decisions/*.json`), reporting profiles (`config/reporting.json`), and invoking supported `seh` / `capellac.exe` commands.<br>**3. Bounded Candidate Decisions:** Proposing candidate decomposition alternatives, placement UUIDs, and candidate SA anchors for engineer review. | **Never** approves requirements/assumptions/decisions (`status: accepted`), **never** fabricates numeric thresholds or test results, **never** invokes `review-run` without explicit human instruction, **never** patches native Capella XML, **never** silently edits stale proposal digests, and **never** promotes a `work/` output to a versioned baseline. |
| **Deterministic SW (`seh` CLI, `seh.ci`, `scripts/`, `capellac.exe`, CI/Git)** | **SEH Python Core:** SHA-256 baseline/input hashing, JSON Schema (Draft 2020-12) & cross-record checks, undirected semantic graph impact queries, atomic temp-staged model edits with deterministic UUIDv5 IDs, idempotent retries, post-reload & additive-preservation checks, frozen audit runs (`runs/`), exact-`Decimal` trade math & sensitivity sweeps, deterministic SSS/SSDD rendering (Jinja2, Graphviz, `python-docx`, LibreOffice, Poppler) + bundle verification.<br>**Capella 7.1.0 CLI (`capellac.exe`):** Official EMF/Sirius native model validation rules.<br>**Git / GitHub Actions:** Revision history, byte-exact `.gitattributes` preservation, offline CI checks (`model-checks.yml`), and on-demand reporting (`reports.yml`). | Does not interpret free-text stakeholder intent, choose architecture alternatives, perform visual layout QA (`visual_review` stays `not_run`), or authenticate human reviewer identities. |

### End-to-End Lifecycle Flowchart

```mermaid
flowchart TD
    Start["Start: Stakeholder Need or Change Request"] --> Mode{"Greenfield or Brownfield?"}

    Mode -->|"Greenfield"| P0G["Phase 0A: Initialize Capella 7.1.0 Seed + Manifest + model.toml"]
    Mode -->|"Brownfield"| P0B["Phase 0B: seh inspect + seh impact + Baseline Capella Validation"]

    P0G --> P1["Phase 1: Capture Sources, Assumptions, Needs, Requirements & Candidate Links"]
    P0B --> P1

    P1 --> G1{"Gate 1: Engineer confirms scope & drafts?"}
    G1 -->|"Revise"| P1
    G1 -->|"Proceed"| P2["Phase 2: Operational Analysis (OA)"]

    P2 --> G2{"Layer Gate: Engineer reviews OA?"}
    G2 -->|"Revise"| P2
    G2 -->|"Advance"| P3["Phase 3: System Analysis (SA) + SA->OA Realizations"]

    P3 --> G3{"Layer Gate: Engineer reviews SA?"}
    G3 -->|"Revise"| P3
    G3 -->|"Advance"| P4["Phase 4: Logical Architecture (LA) + LA->SA Realizations"]

    P4 --> G4{"Layer Gate: Engineer reviews LA?"}
    G4 -->|"Revise"| P4
    G4 -->|"Advance"| P5["Phase 5: Physical Architecture (PA) + PA->LA Realizations + Manual EPBS"]

    P5 --> P6["Phase 6: Atomic run-workflow + Isolated Headless Capella 7.1.0 Validation"]
    P6 --> CapellaDesktop["Manual Capella Desktop: Diagrams, Non-Additive Fixes & Visual Inspection"]
    CapellaDesktop --> Maint{"Manual edits made in Capella?"}
    Maint -->|"Yes"| Loop["Incremental Maintenance Loop: Save/Close -> audit-workcopy -> rebase-proposal"]
    Loop --> P6
    Maint -->|"No"| P7["Phase 7: Trade Studies + Draft SSS/SSDD Bundles + Bundle Verification"]

    P7 --> P8["Phase 8: Human Review (seh review-run) + CI Checks + Baseline Promotion"]
    P8 --> Outcome{"Review Outcome"}
    Outcome -->|"changes_requested"| P1
    Outcome -->|"approved_experiment"| Exp["Retain Experimental Workcopy / Continue Iteration"]
    Outcome -->|"accepted_baseline"| Base["Promote Accepted Model + Evidence to Versioned Baseline & Tag"]
```

### Master Responsibility Matrix (RACI-Style Summary)

Legend: **U** = User, **A(T)** = Agent (Text/Explanation), **A(C)** = Agent (JSON/Code/CLI), **A(D)** = Agent (Candidate Decision Only), **SW** = Deterministic SW (`seh` / `capellac.exe` / CI).

| Lifecycle Phase | Primary Artifacts | User | Agent | Deterministic SW |
| :--- | :--- | :--- | :--- | :--- |
| **0. Setup / Grounding** | `config/model.toml`, `config/working-model.json`, manifest, Explorer bundle, baseline validation | Select seed/baseline or connect Capella workspace, confirm Capella closed, verify license | `A(C)` run `init-project`/`connect-model`/`inspect`/`impact`/`explore`; `A(T)` summarize inventory, `codex-brief.md` & gaps | `seh init-project`, `seh connect-model`, `seh model-status`, `seh inspect`, `seh impact`, `seh explore`, `seh native-compare --open-session` |
| **1. Needs & Evidence** | `needs/*.json` | State need (or use Explorer **New need**), answer clarifications, accept/reject drafts | `A(T)` elicit & capture verbatim; `A(C)` run `capture-need` / author JSON; `A(D)` propose assumptions/candidates | `seh capture-need`, `seh validate-records` (schema, unique IDs, UUID resolution, acceptance rules) |
| **2–5. Arcadia Layers (OA/SA/LA/PA)** | `proposals/*.json`, `runs/*-plan/`, `work/<dest>/` | Review layer placement, confirm decisions, review refactor/deployment/diagram plans, author unsupported items in Capella | `A(D)` propose layer decomposition/mappings/refactors; `A(C)` run `plan-layer`, `plan-refactor`, `plan-decision`, `plan-deployment`, `plan-diagrams`, `run-workflow`; `A(T)` explain deltas | `seh plan-layer`, `seh plan-refactor`, `seh plan-decision`, `seh plan-deployment`, `seh plan-diagrams`, `seh validate-records --proposal`, `seh run-workflow`, `seh apply-change` |
| **6. Native Validation & Diagrams** | `reports/native-validation/`, `reports/diagrams/`, `runs/<id>/` | Visually inspect native Capella diagrams & validation findings in Capella desktop | `A(C)` run `native-compare --open-session`, `run-workflow --capella --open-session [--update-current]`; `A(T)` diagnose new rules & gallery links | `seh native-compare`, `seh compare-findings`, `tools/session-validation`, `tools/native-diagrams`, `seh show-run`, `seh restore-change`, `seh update-model` |
| **7. Explorer, Verification, Trades & Reports** | `verification/*.json`, `decisions/*.json`, `config/reporting.json`, `reports/*` | Supply observed test results, approve criteria/weights/measurements, visually review Explorer & DOCX/PDF pages | `A(C)` run `record-test`, `explore`, `trade-study`, `generate-spec`, `generate-reports`, `verify_report_bundle.py`; `A(T)` draft source-bound narratives & highlight gaps | `seh record-test`, `seh explore` (Capabilities/Scenarios/States/Verification/Variants/Budgets/Trades/Deployment), `seh trade-study`, `seh generate-spec`, `seh generate-reports`, `verify_report_bundle.py` |
| **8. Review, CI & Baseline** | `runs/<id>/reviews/*.json`, `dist/*.zip`, `config/publication.json` | Issue explicit `review-run` outcome, authorize Git commit/push & baseline promotion | `A(C)` invoke `review-run` (only on explicit instruction) & `seh.ci`; `A(T)` prepare PR/release summary | `seh review-run`, `seh.ci check|package`, GitHub Actions (`model-checks.yml`, `reports.yml`) |
| **Maintenance Loop** | `work/saved-*/`, `work/<edited>/`, rebased `proposals/*.json` | Author & save manual edits in Capella, close Capella, review rename/deletion impact | `A(C)` run `capture-model` / `audit-workcopy` / `rebase-proposal`; `A(T)` report renamed/dangling UUIDs | `seh capture-model`, `seh model-status`, `seh audit-workcopy`, `seh rebase-proposal`, `seh diff`, `seh update-model` |

---

## 3. Phase-by-Phase Arcadia Workflow

### Phase 0: Project Initialization & Context Grounding

Choose **Branch 0A (Greenfield)** when starting a new system model, or **Branch 0B (Brownfield)** when evolving an existing Capella project (such as IFE).

| User Actions | Agent Actions (Text / Code / Candidate Decisions) | Deterministic SW Functions |
| :--- | :--- | :--- |
| **Greenfield:** Run `seh init-project` (or approve a verified seed such as `tests/fixtures/platform-seed/` or `tests/fixtures/reporting-seed/`), save & close Capella, confirm licensing.<br>**Brownfield / Connected Workspace:** Confirm target repository & reference fixture (or connect an existing Capella workspace via `seh connect-model`), ensure Capella is closed, confirm redistribution provenance (`config/publication.json`). | **Code/CLI:** Run `seh inspect --json`, `seh explore --output reports/<view>` (read `codex-brief.md`), `seh impact <UUID> --depth 2`, and `seh native-compare --open-session` where Capella is available.<br>**Text:** Report exact layer UUIDs (`SystemEngineering`, OA/SA/LA/PA roots), element/diagram/viewpoint counts, `capellambse` capability warnings, and pre-existing native validation baseline.<br>**Candidate Decisions:** Identify candidate existing model elements by verified UUID (never guessed by name). | `seh init-project`, `seh connect-model`, `seh model-status` (Eclipse `.metadata/.lock` & revision binding).<br>`seh inspect --json` (verifies SHA-256 manifest, loads isolated temp copy).<br>`seh explore` (generates offline `index.html`, `architecture.json`, `codex-brief.md`, Capabilities/Scenarios/State Machines viewpoints).<br>`seh impact <UUID> --depth 1..3`, `seh prepare-workcopy`, `seh verify-noop`, `seh native-compare`. |

**Gate 0 Exit Criteria:** Reference SHA-256 manifest passes; layer root UUIDs are recorded; baseline native Capella validation counts are known so pre-existing findings are never blamed on SEH.

---

### Phase 1: Stakeholder Needs, Evidence & Decision Framing

Before touching any Arcadia layer, capture stakeholder intent in a versioned evidence sidecar (`needs/<scenario>.json`) conforming to `src/seh/schemas/records.schema.json`.

#### Modelling Rules for Phase 1
- **Verbatim Sources:** Record the user's actual request with `kind: "user_statement"` (or `document` / `model_context`) and a verifiable `locator`. Never promote `model_context` into a stakeholder requirement.
- **Separate Drafts from Facts:** All newly authored records MUST start with `status: "draft"`. Setting `status: "accepted"` requires `reviewer`, `reviewed_at`, and `rationale` — and **accepted records cannot depend on draft or rejected evidence** (enforced deterministically).
- **Explicit Assumptions:** Whenever scope, states, error handling, or numeric thresholds are unconfirmed, record an `ASM-*` entry with a concrete `resolution_question`. Leave unknown metrics unknown.
- **Requirement Classification (for SSS/SSDD):** Distinguish product `system` requirements (grouped into `functional`, `data`, `interface`, `nonfunctional`, or `constraint`) from `modeling_obligation`s (which belong in Appendix A of the SSS).
- **Explicit Candidate Links:** Link requirements to existing target UUIDs via `links` (`relation: "candidate_target"`). SEH refuses any proposal whose existing target UUID lacks an explicit link from one of the proposal's `requirement_ids`.

| User Actions | Agent Actions (Text / Code / Candidate Decisions) | Deterministic SW Functions |
| :--- | :--- | :--- |
| State the stakeholder need or change request in plain language (or draft it via the Explorer's **New need** form).<br>Answer clarifying questions on scope, states, constraints, and decision alternatives.<br>Confirm which records remain drafts vs. explicitly instructing acceptance (`status: accepted`). | **Text:** Ask only decision-critical clarifying questions; draft verbatim `sources`, `assumptions`, `needs`, proposed `requirements` (with verification `acceptance_criteria`), and `decisions` (with >=2 alternatives).<br>**Candidate Decisions:** Propose candidate placement UUIDs and decision alternatives without asserting final approval.<br>**Code/CLI:** Run `seh capture-need` (or author `needs/<file>.json`) and validate via `seh validate-records` + `seh explore`. | `seh capture-need` (records verbatim statement, locator, optional draft requirement & criteria).<br>`seh validate-records --records <path>` (Draft 2020-12 JSON Schema check, globally unique IDs, typed cross-references, acceptance dependency check, live model UUID existence check, `evidence_digest` computation). |

**Gate 1 Exit Criteria:** `seh validate-records` passes with zero errors; every proposed requirement cites explicit `source_ids`, `need_ids`, and (where unresolved) `assumption_ids`; user confirms the draft evidence is ready to drive Operational Analysis (or the selected brownfield layer).

---

### Phase 2: Operational Analysis (OA)

**Arcadia Question:** *What must the system's users and external stakeholders accomplish, independent of any technical solution?*

#### Prescriptive OA Rules & SEH Boundaries
- **Supported SEH Operations:**
  - `add_function` under an existing `OperationalActivity` (creates child `OperationalActivity`).
  - `add_component` under an `EntityPkg` or `Entity` (creates `Entity`; set `is_actor: true` for external operational actors).
  - `allocate_function` allocating a **leaf** `OperationalActivity` to an `Entity` (uses `entity.activities`).
  - `add_exchange` between two distinct **leaf** `OperationalActivity` descendants of the owning parent activity. **OA note:** Operational Activity Interactions connect directly between activities (`direct_endpoints: true`) — no function ports are created in OA.
- **Granularity & Naming:** Use active verb-noun phrases for activities (e.g., *Review Passenger Status*) and domain-role nouns for entities/actors (e.g., *Passenger*, *Cabin Crew*). Never create duplicate sibling names (case-insensitive check enforced by SEH).
- **Manual Capella Handoffs:** Operational Capabilities, Operational Processes, Operational Roles (as distinct metamodel elements), and `[OCB]` diagrams. (`[OAIB]` and `[OAB]` diagrams can be generated and additively extended via `seh plan-diagrams`; see [native-diagrams.md](native-diagrams.md).)

| User Actions | Agent Actions (Text / Code / Candidate Decisions) | Deterministic SW Functions |
| :--- | :--- | :--- |
| Confirm operational entities/actors, key operational activities, and operational interactions.<br>Review OA proposal before layer advancement.<br>Optionally author `[OAB]`/`[OAIB]` diagrams and Operational Capabilities in Capella desktop. | **Candidate Decisions:** Propose OA activities, entities/actors, leaf allocations, and activity interactions mapped to `NEED-*`/`REQ-*`.<br>**Code/CLI:** Author OA proposal JSON (using `@OP-ID` references for chained operations), run `seh validate-records --proposal`, and (when authorized) execute `seh run-workflow ... --destination <oa-wc> --allow-draft`.<br>**Text:** Summarize created OA UUIDs, interactions, and open operational assumptions. | `seh validate-records --records <r> --proposal <p>` (layer consistency, leaf/parent checks, digest binding).<br>`seh run-workflow` / `seh apply-change` (atomic staging, UUIDv5 creation, reload & preservation verification). |

**Layer Gate (OA -> SA):** Engineer confirms OA entities, activities, and interactions accurately reflect stakeholder needs (or confirms brownfield changes start directly at SA/LA) before authoring SA.

---

### Phase 3: System Analysis (SA)

**Arcadia Question:** *What must the system do as a black box to satisfy operational needs, and how does it interact with external actors?*

#### Prescriptive SA Rules & SEH Boundaries
- **Supported SEH Operations:**
  - `add_function` under a `SystemFunction` (creates child `SystemFunction`), or guided single-layer planning via `seh plan-layer --layer SA`.
  - `add_component` under `SystemComponentPkg` or `SystemComponent` (use `is_actor: true` for external system actors; the system itself is the non-actor root `SystemComponent`).
  - `allocate_function` allocating a **leaf** `SystemFunction` to the System or an external actor `SystemComponent`.
  - `add_exchange` between two distinct **leaf** `SystemFunction` descendants of the owning `SystemFunction`. SEH automatically creates explicit `FunctionOutputPort` (`"<name> output"`) and `FunctionInputPort` (`"<name> input"`), and supports optional `realizes_exchange_id` to trace to an OA activity interaction when endpoints realize the corresponding OA activities.
  - `add_realization` creating native `FunctionRealization` with exact direction: **`realizing_id` = SA `SystemFunction` -> `realized_id` = OA `OperationalActivity`**. (Reverse direction and skipped layers are rejected.)
  - Bounded refactoring via `seh plan-refactor` (`rename_function`, `split_leaf`) and native `[SDFB]` diagram creation/extension via `seh plan-diagrams`.
- **SSS/SSDD Traceability Rule:** Every `system` requirement in a reporting profile MUST specify an explicit `sa_anchor_id` pointing to an SA `SystemFunction` that also has an explicit `links` entry in `needs/*.json`.
- **Manual Capella Handoffs:** Missions, Capabilities, System Component Exchanges, FunctionalChains, Modes & States, complex DataTypes, and `[MCB]` diagrams. (`add_exchange_item` authors `ExchangeItem`s and links them to exchanges; `[SDFB]` and `[SAB]` diagrams are supported via `seh plan-diagrams`.)

| User Actions | Agent Actions (Text / Code / Candidate Decisions) | Deterministic SW Functions |
| :--- | :--- | :--- |
| Confirm the system boundary (what is inside the System vs. external Actors), system functions, external exchanges, and SA->OA realizations.<br>Confirm candidate `sa_anchor_id` links for each system requirement.<br>Author `[SAB]`/`[SDFB]` diagrams, Capabilities, or FunctionalChains in Capella desktop as needed. | **Candidate Decisions:** Propose system-boundary functions, external actors, system-to-actor exchanges, and SA->OA function realizations.<br>**Code/CLI:** Author SA proposal JSON against the current workcopy (`--workcopy <oa-wc>`), validate, execute `seh run-workflow`, and update `needs/*.json` with explicit candidate SA anchor links.<br>**Text:** Explain system boundary, actor interfaces, and any OA activities not yet realized in SA. | `seh validate-records --workcopy <oa-wc> --proposal <p>` (enforces same-layer allocations/exchanges, valid SA->OA realization direction, same `SystemEngineering`).<br>`seh run-workflow ... --workcopy <oa-wc> --destination <sa-wc> --allow-draft`. |

**Layer Gate (SA -> LA):** Engineer confirms system boundary, external exchanges, and SA->OA realization coverage before decomposing into internal Logical Components.

---

### Phase 4: Logical Architecture (LA)

**Arcadia Question:** *How will the system work internally (technology-independent logical subsystems, functions, and data flows) to fulfill SA?*

#### Prescriptive LA Rules & Brownfield Decomposition Guardrails
- **Supported SEH Operations:**
  - `add_function` under a `LogicalFunction`.
  - `add_component` under `LogicalComponentPkg` or an existing `LogicalComponent` (supports nested logical subsystems and `is_actor: true` logical actors).
  - `allocate_function` allocating a **leaf** `LogicalFunction` to a `LogicalComponent`.
  - `add_exchange` between distinct **leaf** `LogicalFunction` descendants (creates output/input `FunctionPort`s).
  - `add_realization` creating native `FunctionRealization`: **`realizing_id` = LA `LogicalFunction` -> `realized_id` = SA `SystemFunction`**.
- **CRITICAL BROWNFIELD PITFALL — Splitting an Already-Allocated Leaf Function:**
  As proven by native Capella 7.1.0 validation on `work/ife-m5-feedback` (`PROP-M4-001`, see [native-validation.md](native-validation.md)), adding a child function under an existing `LogicalFunction` that is **already allocated to a component** and **owns functional exchanges** converts that parent into a non-leaf function, immediately triggering native Capella errors:
  - `Error DWF_DC_09`: Component allocates a non-leaf function.
  - `Error DWF_DC_15`: Leaf Function Allocation Consistency error.
  - `Error DCOM_20`: Existing functional exchanges on the parent are no longer delegated to leaf functions.
  - `Warning DCOM_03` / `TJ_PA_04`: New leaf child is unallocated and unrealized in PA.

  **Mandatory Agent & Engineer Rule:** Before proposing `add_function` under an existing function in a brownfield model, ALWAYS inspect `seh impact <target_uuid> --depth 2` to check whether the target already has a `ComponentFunctionalAllocation` or `FunctionalExchange` ports.
  - **Preferred SEH-additive option (zero new `DWF_DC_09`/`DCOM_20` errors):** Place the new function as a **sibling** under an existing non-leaf parent function (e.g., the logical function package/root or a non-leaf grouping function), allocate the new leaf to its owning `LogicalComponent`, and add any new exchanges explicitly.
  - **If decomposing an allocated leaf is genuinely desired**, use [refactor and verify](../workflows/refactor-and-verify.md) for an eligible two-child split with explicit port assignment and allocation migration. Review child realizations and native findings. For unsupported dependencies, delegate the change to an engineer in Capella.
- **Manual Capella Handoffs:** Unsupported splits and port reassignments, Logical Component Exchanges & Component Ports, FunctionalChains, and deletions. (`[LDFB]` and `[LAB]` diagrams can be generated and extended via `seh plan-diagrams`; polish layout manually in Capella as needed.)

| User Actions | Agent Actions (Text / Code / Candidate Decisions) | Deterministic SW Functions |
| :--- | :--- | :--- |
| Choose between architectural decomposition alternatives (e.g., `DEC-*`: sibling function vs. `split_leaf` refactoring vs. manual delegation, or assigning to an existing vs. new Logical Component).<br>Review `plan-refactor` port partitions and `plan-diagrams` `[LDFB]` specs. Perform unsupported refactors and `[LAB]` diagram authoring in Capella desktop. | **Code/CLI:** Run `seh impact <UUID> --depth 2` to detect existing allocations/exchanges; use `seh plan-layer --layer LA` or author multi-operation LA proposals (including optional `realizes_exchange_id`); use `seh plan-refactor` for eligible `rename_function` / `split_leaf`; run `seh run-workflow`.<br>**Candidate Decisions:** Present alternatives with explicit pros/cons and Capella well-formedness consequences.<br>**Text:** Flag any leaf-splitting risk (`DWF_DC_09`/`DCOM_20`) before applying. | `seh impact`, `seh plan-layer`, `seh plan-refactor` (enforces complete port partitioning, single owner, supported dependencies, reload & exact snapshot preservation).<br>`seh validate-records --proposal`, `seh run-workflow` / `seh apply-change`.<br>`scripts/find_unallocated_functions.py --workcopy <name>` (lists unallocated leaf `LogicalFunction`s). |

**Layer Gate (LA -> PA):** Engineer confirms logical component responsibilities, leaf function allocations, internal logical exchanges, and LA->SA realizations before moving to Physical Architecture.

---

### Phase 5: Physical Architecture (PA) and EPBS Boundary

**Arcadia Question:** *How will the system be built and deployed (behavioral software/hardware components, physical hosting nodes, and physical realizations of LA)?*

#### Prescriptive PA Rules & SEH Boundaries
- **Supported SEH Operations:**
  - `add_function` under a `PhysicalFunction` (SEH automatically handles the `py-capellambse` 0.8.1 PA child-function containment quirk via `fa.AbstractFunction.functions` without raw XML patching).
  - `add_component` under `PhysicalComponentPkg` or `PhysicalComponent` — **`nature` is REQUIRED** and MUST be either `"BEHAVIOR"` (processing/software/behavioral component) or `"NODE"` (hosting/hardware/deployment node). Setting `nature` on OA/SA/LA components is rejected.
  - `allocate_function` allocating a **leaf** `PhysicalFunction` to a **`BEHAVIOR`** `PhysicalComponent`. Allocating functions to a `NODE` component is rejected by SEH.
  - `add_exchange` between distinct **leaf** `PhysicalFunction` descendants (creates output/input `FunctionPort`s).
  - `add_realization` supporting **both**:
    - **`FunctionRealization`:** `realizing_id` = PA `PhysicalFunction` -> `realized_id` = LA `LogicalFunction`.
    - **`ComponentRealization`:** `realizing_id` = PA `PhysicalComponent` -> `realized_id` = LA `LogicalComponent` (**must preserve `is_actor` role** — system component realizes system component; actor realizes actor).
- **Manual Capella Handoffs:**
  - **PA Deployment & Physical Links** — Use the [deployment workflow](physical-deployment.md) for a new single-host placement from a frozen configuration. For hardware decomposition, `move_deployment` preserves an existing behavior deployment UUID when changing its NODE host within the assembly. `add_physical_link` adds a Physical Link with two Physical Ports between sibling NODE components. `[PDFB]` and `[PAB]` diagrams can be generated via `seh plan-diagrams`; Physical Paths, deployment to multiple hosts for one behavior, and final manual diagram polish remain in Capella.
  - **EPBS (End Product Breakdown Structure):** Configuration Items (`ConfigurationItem`), EPBS-to-PA realization links, and `[EAB]` diagrams. (SEH inspects the EPBS root in `seh inspect`, but does not author EPBS elements.)

| User Actions | Agent Actions (Text / Code / Candidate Decisions) | Deterministic SW Functions |
| :--- | :--- | :--- |
| Approve physical `BEHAVIOR` vs. `NODE` split, PA->LA function/component realizations, and hardware/deployment architecture.<br>Review `plan-decision`, `plan-deployment`, `add_physical_link`, `move_deployment`, and `[PDFB]` diagram proposals. Author Physical Paths, multi-host deployments, `[PAB]` layout, and EPBS Configuration Items in Capella desktop. | **Candidate Decisions:** Propose PA `BEHAVIOR`/`NODE` components, PA functions, leaf allocations, PA exchanges (`realizes_exchange_id`), PA->LA realizations, host selection (`plan-decision`), and hardware deployment/links.<br>**Code/CLI:** Run `seh plan-layer --layer PA`, `plan-decision`, `plan-deployment`, or author PA proposals (explicit `nature` on every PA `add_component`), then run `seh run-workflow`.<br>**Text:** Explicitly record that hosting and capacity assumptions require separate verification; Physical Paths, `[PAB]` layout, and EPBS remain manual. | `seh plan-decision`, `seh plan-deployment`, `seh validate-records --proposal` (enforces PA `nature`, blocks `NODE` allocations, checks PA->LA types, `add_physical_link` & `move_deployment` invariants).<br>`seh run-workflow` / `seh apply-change` (enforces `is_actor` parity, same `SystemEngineering`, duplicate rejection, representing-part reload check, and additive/expected-relocation preservation). |

**Layer Gate (PA -> Validation & Reporting):** Engineer confirms PA `BEHAVIOR`/`NODE` structure and PA->LA realization completeness, and closes any manual Capella deployment/EPBS edits before running validation and reporting.

---

### Phase 6: Atomic Execution, Reload Verification & Native Capella Validation

Whenever any layer proposal (or bounded increment) is applied, verify it at **three distinct levels**: (1) SEH Python reload & preservation, (2) headless Capella 7.1.0 native validation, and (3) Capella desktop graphical inspection.

| User Actions | Agent Actions (Text / Code / Candidate Decisions) | Deterministic SW Functions |
| :--- | :--- | :--- |
| Authorize experimental `work/` creation (and optional `--update-current` sync into the connected closed Capella workspace).<br>Open the resulting project in Capella 7.1.0, review [native diagram proposals](native-diagrams.md) (`OAIB`/`SDFB`/`LDFB`/`PDFB`) or insert elements manually, visually inspect relationships, and review the native validation delta. | **Code/CLI:** Execute `seh run-workflow <run_id> ... --destination <dest> --allow-draft [--capella <exe> --open-session] [--update-current]` (passing `--provider`/`--model` only when actually known), or run standalone `seh native-compare --workcopy <dest> --capella <exe> --open-session --output reports/native-validation/<id>`.<br>Generate/extend native diagrams via `seh plan-diagrams` + `seh run-workflow`.<br>**Text:** Report created UUIDs, file/semantic diff, reload status, and every **new** native Capella error/warning vs. checkpoint (never hiding pre-existing vs. introduced findings). If an apply fails or is rejected, offer `seh restore-change`. | `seh run-workflow` (freezes inputs + hashes under `runs/<run_id>/`, runs validation/impact/apply, optionally triggers `native_compare` and `live.update`, writes `run.json` & `explanation.md`).<br>`seh apply-change` / `diagrams.apply` (temp-staged atomic write, UUIDv5, idempotent exact retry, reload & preservation checks, pre-change `checkpoint/`).<br>`seh native-compare` & `tools/session-validation` (isolated Sirius-session before/after comparison, disabled-rule detection).<br>`seh restore-change <src> <new_dest>` (non-overwriting recovery). |

**Gate 6 Exit Criteria:** `run.json` passed; `existing_elements_preserved: true`; native Capella 7.1.0 validation exited 0 with every new Error/Warning accounted for (zero unexplained new errors); any needed diagram updates saved in Capella desktop and Capella closed.

---

### Phase 7: Trade Studies, Draft Specifications & SSS/SSDD Report Bundles

Once a saved workcopy reaches a reviewable milestone, generate reproducible decision-support and engineering specification bundles without mutating the model.

#### Three Complementary Verification, Exploration & Reporting Paths
1. **Offline Architecture Explorer & Criterion Verification (`seh explore` / `seh record-test`):**
   - `seh explore` builds an offline, self-contained HTML workbench (`index.html`, `architecture.json`, `codex-brief.md`, `verification-plan.json`) showing 4-layer trace chains, Capabilities, Scenarios, State Machines, Native Validation deltas (`--native-report`), Product Family Variants (`--variants`), Engineering Budgets (`--budgets`), Trade-offs (`--trade-offs`), Deployment capacity (`--deployment`), and Criterion Verification matrices (`--results`).
   - `seh record-test` binds an observed test artifact (`passed`, `failed`, `blocked`, `inconclusive`) and optional native scenario UUID to an exact requirement criterion ID, `model_digest`, and `evidence_digest`.
2. **Lightweight Spec & Trade Study (`seh trade-study` / `seh generate-spec`):**
   - Uses `decisions/<study>.json` (`trade-study.schema.json`) with exact `Decimal` weighted sums (weights must sum to 1 within `1e-12`) and 5-point sensitivity sweeps (`0, 0.25, 0.5, 0.75, 1.0`).
   - Missing scores remain `"status": "incomplete"` (never imputed). `approved_for_decision` is `true` **only** when every criterion is approved, every source is accepted and non-assumption, and every evidence record is accepted.
3. **Full Source-Bound SSS & SSDD Report Bundle (`seh generate-reports`):**
   - Uses a strict project reporting profile (`config/reporting.json`, validated by `report-profile.schema.json`) separate from `needs/*.json`.
   - Produces matching draft **SSS** and **SSDD** in `md`, `json`, `docx`, and `pdf` (plus QA page PNGs, `report-data.json`, `traceability.csv`, `candidate-links.csv`, Graphviz `.dot`/`.svg`/`.png` views, frozen `inputs/`, `checks.json`, and `manifest.json`).
   - Template `sss-ssdd-3` organizes system requirements into numbered `3.1 Functional`, `3.2 Data`, `3.3 Interface`, `3.4 Nonfunctional`, and `3.5 Design and implementation constraints` subsections (preserving unclassified legacy profiles in `3.6` and modeling obligations in Appendix A).
   - **Capella-style Graphviz notation (`sss-ssdd-2`+):** Architecture Blank views show blue nested component/entity boxes, solid blue native component exchanges, and dashed green projected functional exchanges (never inventing component ports/links). Function-flow views show green/blue/orange blocks with port squares. Allocation arrows are intentionally omitted in favor of explicit allocation tables with native UUIDs. Absence of native `FunctionalChain` objects is stated explicitly.
   - **Verification evidence binding:** Optional `verification_evidence` JSONs (`model_check`, `native_validation`, `scenario_result`, `criterion_result`) must match the exact `model_digest`; only scenario/criterion test results count as supplied behavioral outcomes (a model load/save check never becomes a passed behavior test).

| User Actions | Agent Actions (Text / Code / Candidate Decisions) | Deterministic SW Functions |
| :--- | :--- | :--- |
| Supply actual observed test results and artifacts for acceptance criteria.<br>Approve trade-study criteria, weights, and measured scores (or acknowledge illustrative assumptions).<br>Author or review project narratives (`scope`, `boundary`, `interfaces`, `nonfunctional`, `design`) and requirement `report_type` classifications.<br>Perform **visual review** of Explorer views, rendered DOCX/PDF pages, and QA PNGs (Word edits must be transferred back into versioned profile/evidence before regenerating). | **Code/CLI:** Run `seh record-test`, `seh explore` (with `--results`, `--native-report`, `--variants`, `--budgets`, `--trade-offs`, `--deployment`, `--strict`, `--require-verified`), `seh trade-study`, `seh generate-spec`, `seh generate-reports --profile ... --output reports/sss-ssdd/<new_dir>`, and `python scripts/verify_report_bundle.py`.<br>**Text:** Draft source-bound narrative text (every narrative must cite `source_ids` and/or `model_ids`), summarize sensitivity inflection points, and highlight all generated `GAP-*` entries and untested criteria. | `seh record-test` & `seh explore` (digest-bound verification plans, criterion aggregation, variant/budget/trade/deployment evaluation, offline HTML & `codex-brief.md`).<br>`seh trade-study` / `seh generate-spec` (exact `Decimal` rankings, sensitivity, deterministic MD/JSON).<br>`seh generate-reports` (freezes model + profile + evidence + local documents once, verifies zero broken native refs, extracts typed OA/SA/LA/PA + native trace chains, renders Graphviz/Jinja2/DOCX/LibreOffice PDF/Poppler PNGs, checks every system req appears in PDF text, publishes atomically or writes `reports/report-failures/*.json`).<br>`scripts/verify_report_bundle.py` (verifies manifest hashes & shared text parity across JSON/DOCX/PDF). |

**Gate 7 Exit Criteria:** Report bundle published atomically; `verify_report_bundle.py` passed; source model & evidence hashes unchanged; engineer visually inspects generated pages and confirms gaps/assumptions are accurately represented.

---

### Phase 8: Human Review Attestation, CI Checks & Baseline Acceptance

| User Actions | Agent Actions (Text / Code / Candidate Decisions) | Deterministic SW Functions |
| :--- | :--- | :--- |
| Review the frozen run packet (`runs/<id>/explanation.md`), native Capella validation delta, diagrams, and draft SSS/SSDD.<br>Issue an **explicit review instruction** specifying reviewer identity, outcome (`approved_experiment`, `changes_requested`, `rejected`, or `accepted_baseline`), and rationale.<br>For baseline promotion & GitHub publication: provide Git commit identity, confirm repository/visibility & EPL-2.0 / fixture redistribution rights (`config/publication.json`), review PR/semantic diff, and approve tagging/release. | **Code/CLI:** Execute `seh review-run <run_id> --reviewer ... --outcome ... --rationale ...` **strictly upon explicit human instruction** (supply the bound `comparison.json` via `--native-report <path>` to verify native findings).<br>Run `seh show-run <run_id>`, `python -m seh.ci check --output reports/ci [--base-ref <commit>]`, `pytest`, and `python -m seh.ci package --output dist/<name>.zip`.<br>**Text:** Prepare objective PR / baseline-release summary citing exact digests, test counts, native validation findings, and review event IDs. | `seh review-run` (writes append-only `runs/<id>/reviews/<uuid>.json`; blocks approval of failed runs; enforces that `accepted_baseline` has applied unchanged output, all evidence `status: accepted`, and a current native comparison with zero errors and no detected disabled constraints).<br>`seh show-run` (verifies frozen `input_files` and `record_digest` integrity).<br>`seh.ci check` & `package` (deterministic offline checks, Git commit semantic diff, SHA-verified ZIP).<br>GitHub Actions `.github/workflows/model-checks.yml` & `reports.yml`. |

**Gate 8 Exit Criteria:** Human review event recorded; CI checks & full `pytest` pass; for `accepted_baseline`, all evidence records are `accepted`, native Capella validation is resolved/attested, and the reviewed model + updated manifest + evidence + run records are committed together.

---

## 4. Incremental Maintenance Loop (Manual Capella Edits -> Audit -> Rebase)

Whenever an engineer performs manual semantic or graphical edits in Capella desktop — either on an isolated workcopy (`work/<wc>/project`) or on a connected workspace (`config/working-model.json`; see [working-model.md](working-model.md)) — follow this loop before applying any follow-up SEH change:

```mermaid
flowchart LR
    M1["Engineer edits project in Capella desktop"] --> M2["Save and CLOSE Capella"]
    M2 --> M3["seh capture-model (if connected) or seh audit-workcopy WORKCOPY --records RECORDS --proposal OLD_PROPOSAL"]
    M3 --> Check{"Deleted targets or dangling links?"}
    Check -->|"Yes"| FixEv["Update evidence links and confirm impact with Engineer"]
    FixEv --> M3
    Check -->|"No (renames/edits clean)"| Reb["seh rebase-proposal WORKCOPY --records RECORDS --proposal OLD_PROPOSAL --id NEW_ID"]
    Reb --> App["seh run-workflow RUN_ID --workcopy WORKCOPY --proposal NEW_PROPOSAL --destination NEW_WC --allow-draft"]
    App --> Ver["Verify manual edits, renamed UUIDs and diagram metadata preserved (optional seh update-model)"]
```

| User Actions | Agent Actions (Text / Code / Candidate Decisions) | Deterministic SW Functions |
| :--- | :--- | :--- |
| Author manual semantic/diagram edits in Capella desktop (e.g., diagram layout, deleting obsolete elements, unsupported refactors, creating FunctionalChains).<br>**Save and close Capella.**<br>Review reported renames (whether the requirement link still applies) and decide how to resolve any deleted trace targets. | **Code/CLI:** For a connected workspace run `seh model-status` and `seh capture-model` to freeze the saved snapshot; run `seh audit-workcopy <wc> --records <r> [--proposal <p>]`; if evidence is unchanged and targets still exist with valid types, run `seh rebase-proposal <wc> --records <r> --proposal <p> --id <NEW_ID>` and save to a new proposal file (preserving the old stale proposal for history); apply via `seh run-workflow ... --workcopy <wc> --destination <new_wc> --allow-draft [--update-current]`.<br>**Text:** Highlight every renamed UUID (`before` -> `after`), removed UUID, dangling diagram reference, and stale-proposal rejection. Never silently overwrite digests in an existing proposal file. | `seh capture-model` & `seh update-model` (checks Eclipse `.metadata/.lock`, captures `work/saved-*` snapshot preserving linked evidence/history, atomically syncs validated multi-fragment `.capella`/`.capellafragment`/`.aird`/`.airdfragment`/`.afm` resources with rollback).<br>`seh audit-workcopy` (diffs current files & structural snapshot against recorded `state.json`/`snapshot.json`, lists renamed/removed semantic IDs, checks diagram fragment references, validates evidence & proposal).<br>`seh rebase-proposal` (requires a new proposal ID, validates structure & evidence, updates **only** `base_digest` to current workcopy state).<br>`seh apply-change` (verifies manual edits & unrelated UUIDs remain intact after reload). |

---

## 5. Prescriptive Arcadia & Capella Well-Formedness Reference Card

### Supported Model & Diagram Operations by Layer (`changes.py`, `refactor.py`, `hardware.py`, `diagrams.py`)

| Operation (`action` / command) | OA | SA | LA | PA | Key Deterministic Guards |
| :--- | :--- | :--- | :--- | :--- | :--- |
| `add_function` | Child `OperationalActivity` | Child `SystemFunction` | Child `LogicalFunction` | Child `PhysicalFunction` | Non-blank name; unique sibling name (case-insensitive); parent must be supported function/activity. |
| `add_component` | `Entity` (`is_actor` opt.) | `SystemComponent` (`is_actor` opt.) | `LogicalComponent` (`is_actor` opt.) | `PhysicalComponent` (**`nature`: `BEHAVIOR` or `NODE` required**, `is_actor` opt.) | Parent is same-layer component or component package; `nature` forbidden outside PA; reload verifies 1 representing part (SA/LA/PA). |
| `allocate_function` | `Entity` -> leaf `OperationalActivity` | `SystemComponent` -> leaf `SystemFunction` | `LogicalComponent` -> leaf `LogicalFunction` | **`BEHAVIOR`** `PhysicalComponent` -> leaf `PhysicalFunction` | Same layer & architecture; leaf function only; unallocated function only (no reassignment); `NODE` rejected. |
| `add_exchange` | Direct interaction between leaf activities (no ports) | Exchange + auto-created ports (opt. `realizes_exchange_id` -> OA) | Exchange + auto-created ports (opt. `realizes_exchange_id` -> SA) | Exchange + auto-created ports (opt. `realizes_exchange_id` -> LA) | Same layer; `source != target`; leaf descendants of `parent_id`; unique sibling name; `realizes_exchange_id` checks aligned endpoint realizations and creates port realizations. |
| `add_realization` | *(Realized target only)* | `SystemFunction` -> OA `OperationalActivity` | `LogicalFunction` -> SA `SystemFunction` | `PhysicalFunction` -> LA `LogicalFunction`; `PhysicalComponent` -> LA `LogicalComponent` | Exact adjacent layer & direction (later realizes earlier); same `SystemEngineering`; PA->LA component must match `is_actor`; no duplicate native link. |
| `rename_function` (`plan-refactor`) | Rename `OperationalActivity` | Rename `SystemFunction` | Rename `LogicalFunction` | Rename `PhysicalFunction` | Preserves UUID; checks `expected_name` precondition and sibling uniqueness; one refactor per proposal. |
| `split_leaf` (`plan-refactor`) | *(Unsupported; direct endpoints)* | Split allocated leaf into 2 children | Split allocated leaf into 2 children | Split allocated `BEHAVIOR` leaf into 2 children | Exact single existing owner; every existing port UUID explicitly assigned to child 1 or child 2; blocks unsupported incoming dependencies; migrates allocation & ports without losing UUIDs. |
| `add_physical_link` & `move_deployment` (`hardware.py` / `plan-deployment`) | *(N/A)* | *(N/A)* | *(N/A)* | `PhysicalLink` + 2 `PhysicalPort`s between sibling `NODE`s; `PartDeploymentLink` creation/relocation for `BEHAVIOR` on `NODE` | Distinct non-actor `NODE` parts with single representing part; preserves deployment UUID on relocation; unique link name. |
| `add_exchange_item` (`changes.py`) | `ExchangeItem` + exchange assignment | `ExchangeItem` + exchange assignment | `ExchangeItem` + exchange assignment | `ExchangeItem` + exchange assignment | Unique name in target `DataPkg`; optional `exchange_ids` must resolve to valid exchanges; feeds `seh generate-icd`. |
| `plan-diagrams` (`diagram_set`) | `[OAIB]`, `[OAB]` | `[SDFB]`, `[SAB]` | `[LDFB]`, `[LAB]` | `[PDFB]`, `[PAB]` | Explicit element/exchange UUIDs; Sugiyama layered auto-layout (`layout.py`); creates or `--extend`s editable Sirius diagrams via `tools/native-diagrams`; verifies geometry, visibility & unchanged pre-existing diagrams. |

### Key Capella 7.1.0 Validation Rules to Watch

| Capella Rule ID | Severity | Meaning | How to Avoid / Remediate in SEH |
| :--- | :---: | :--- | :--- |
| `DWF_DC_09` | Error | Component allocates a non-leaf function. | Use `seh plan-refactor --action split_leaf` for an eligible SA/LA/PA leaf split, or add the new function as a sibling instead of decomposing an allocated leaf directly. |
| `DWF_DC_15` | Error | Leaf Function Allocation Consistency error. | Ensure only leaf functions carry `ComponentFunctionalAllocation`s (`split_leaf` retargets the parent's allocation automatically). |
| `DCOM_20` | Error | Functional exchange endpoint is not delegated to a leaf function. | Use `seh plan-refactor --action split_leaf` with explicit `--first-port` / `--second-port` partition, place as a sibling, or delegate manually in Capella. |
| `DCOM_03` | Warning | Leaf function is not allocated by any Component. | Include `allocate_function` in the same proposal (or `plan-layer --owner`) and check with `scripts/find_unallocated_functions.py`. |
| `TJ_PA_04` | Warning | Logical Function is not realized by any Physical Function. | Expected during LA-only increments; resolve in Phase 5 with PA `add_function` + `add_realization` (PA->LA). |
| `TJ_G_04` | Warning | Exchange has no corresponding exchange in the previous Arcadia layer. | Resolve by modeling the upstream exchange and linking via `add_exchange` `realizes_exchange_id`. |

---

## 6. End-to-End Worked Walkthroughs

### Walkthrough A: Historical Brownfield Increment (IFE Playback Status & Error Feedback)

This historical walkthrough records the executed M4/M5 IFE experiment (the optional IFE sample is now fetched on demand under `examples/ife/` via `scripts/fetch_ife_example.py`; for the tracked starter project use `needs/generic-system.json` and `proposals/generic-system-proposal.json`; see [native-validation.md](native-validation.md)):

1. **Phase 0B (Deterministic Inspection & Impact):**
   ```powershell
   .\.venv\Scripts\seh.exe inspect --json > reports/ife-inspection.json
   .\.venv\Scripts\seh.exe impact faf3223f-3f47-4ad6-9c58-353b34e1a30f --depth 2 --json > reports/m3-playback-impact.json
   ```
   - *Agent observes:* `faf3223f-3f47-4ad6-9c58-353b34e1a30f` (`Process VOD Movie Controls`, `LogicalFunction`) is currently an allocated leaf under `Seat TV Core Interactions Manager` with 4 exchanges.
2. **Phase 1 (Evidence Authoring & Validation):**
   - *User* selects *"Passenger playback status and error feedback"* and picks Alternative 1 in `DEC-001`.
   - *Agent* records `SRC-001` (user statement), `SRC-002` (model context), `ASM-001`/`ASM-002` (draft assumptions), `NEED-001`, `REQ-001`, `DEC-001`, and `LINK-001` (`REQ-001 -> faf3223f-...`) in `needs/ife-playback-feedback.json`, then validates:
   ```powershell
   .\.venv\Scripts\seh.exe validate-records --records needs/ife-playback-feedback.json
   ```
3. **Phase 4 / 6 (Draft Proposal & Audited Experimental Application):**
   ```powershell
   .\.venv\Scripts\seh.exe validate-records --records needs/ife-playback-feedback.json --proposal proposals/ife-playback-feedback-m4.json
   .\.venv\Scripts\seh.exe run-workflow m5-playback-feedback `
     --request "Implement passenger playback status and error feedback as an experimental child function, preserving existing model content" `
     --records needs/ife-playback-feedback.json `
     --proposal proposals/ife-playback-feedback-m4.json `
     --destination ife-m5-feedback --allow-draft
   ```
   - *Deterministic SW* creates `Provide Passenger Playback Feedback` (`46f9fcdc-8f52-57af-81d5-81cae6342a0d`), verifies all 5,592 existing elements & non-semantic resources unchanged, freezes `runs/m5-playback-feedback/`, and leaves `human_review: pending`.
4. **Phase 6 (Isolated Native Capella 7.1.0 Headless Validation):**
   - *Agent* copies `model/IFE_samplemodel/In-Flight Entertainment System` and `work/ife-m5-feedback/project` to separate `%TEMP%` directories and runs `<capella-install>\capellac.exe -nosplash -consolelog -application org.polarsys.capella.core.commandline.core -appid org.polarsys.capella.core.validation.commandline ...`.
   - *Deterministic Capella CLI* reports baseline = 913 findings vs. `ife-m5-feedback` = 921 findings (**+6 Errors**: `DWF_DC_09`, `DWF_DC_15`, 4× `DCOM_20`; **+2 Warnings**: `DCOM_03`, `TJ_PA_04`).
5. **Phase 8 (Explicit Human Review Attestation):**
   - *User* reviews the 6 new errors and explicitly instructs recording `changes_requested`:
   ```powershell
   .\.venv\Scripts\seh.exe review-run m5-playback-feedback `
     --reviewer "User (instructed in Antigravity session)" `
     --outcome changes_requested `
     --rationale "Native Capella 7.1.0 headless validation (docs/native-validation.md) introduced 6 new errors (DWF_DC_09, DWF_DC_15, 4x DCOM_20) and 2 new warnings (DCOM_03, TJ_PA_04)..."
   .\.venv\Scripts\seh.exe show-run m5-playback-feedback
   ```
   - *Result:* Append-only review event recorded (`runs/m5-playback-feedback/reviews/7a850733-aa6c-4c01-a486-fda17f0364b3.json`); baseline remains cleanly protected until decomposition/allocations/delegation are revised.

---

### Walkthrough B: Greenfield OA -> SA -> LA -> PA Chain & SSS/SSDD Bundle

This walkthrough matches the manifest-checked synthetic pipeline in `scripts/prepare_reporting_demo.py` and `docs/reporting.md`:

1. **Phase 0A–5 (Seed -> Multi-Operation Chained Proposal):**
   In a single validated multi-operation proposal (or layer-by-layer sequence of proposals chained via `--workcopy`), operations reference newly created elements via `@OP-ID`:
   ```json
   {
     "operations": [
       {"id": "OP-OA",   "action": "add_function",      "parent_id": "<OA_ROOT_ACTIVITY>", "name": "Retain observation OA", "description": "Candidate operational activity."},
       {"id": "OP-SA",   "action": "add_function",      "parent_id": "<SA_ROOT_FUNCTION>", "name": "Retain observation SA", "description": "Candidate system function."},
       {"id": "OP-LA",   "action": "add_function",      "parent_id": "<LA_ROOT_FUNCTION>", "name": "Retain observation LA", "description": "Candidate logical function."},
       {"id": "OP-PA",   "action": "add_function",      "parent_id": "<PA_ROOT_FUNCTION>", "name": "Retain observation PA", "description": "Candidate physical function."},
       {"id": "OP-CLA",  "action": "add_component",     "parent_id": "<LA_ROOT_COMP>",     "name": "Candidate recorder LA", "description": "Logical processing component."},
       {"id": "OP-CPA",  "action": "add_component",     "parent_id": "<PA_ROOT_COMP>",     "name": "Candidate recorder PA", "description": "Physical behavior component.", "nature": "BEHAVIOR"},
       {"id": "OP-ALA",  "action": "allocate_function", "component_id": "@OP-CLA", "function_id": "@OP-LA"},
       {"id": "OP-APA",  "action": "allocate_function", "component_id": "@OP-CPA", "function_id": "@OP-PA"},
       {"id": "OP-RSAOA","action": "add_realization",   "realizing_id": "@OP-SA",  "realized_id": "@OP-OA"},
       {"id": "OP-RLASA","action": "add_realization",   "realizing_id": "@OP-LA",  "realized_id": "@OP-SA"},
       {"id": "OP-RPALA","action": "add_realization",   "realizing_id": "@OP-PA",  "realized_id": "@OP-LA"},
       {"id": "OP-RCOMP","action": "add_realization",   "realizing_id": "@OP-CPA", "realized_id": "@OP-CLA"}
     ]
   }
   ```
   *(In real engineering work, apply OA, SA, LA, and PA as separate layer-gated proposals via `--workcopy` so the engineer reviews each layer before advancing.)*
2. **Phase 7 (Generate & Verify SSS/SSDD Draft Bundle):**
   ```powershell
   .\.venv\Scripts\python.exe scripts/prepare_reporting_demo.py work/reporting-demo-new --tools .tools/report-tools.json
   .\.venv\Scripts\seh.exe generate-reports `
     --project-root work/reporting-demo-new `
     --profile config/reporting.json `
     --output reports/sss-ssdd/demo `
     --formats md,json,docx,pdf --json
   .\.venv\Scripts\python.exe scripts/verify_report_bundle.py `
     work/reporting-demo-new/reports/sss-ssdd/demo `
     --output work/reporting-demo-new/reports/sss-ssdd/demo-checks.json
   ```
   - *Outputs:* Frozen `SSS.{md,json,docx,pdf}`, `SSDD.{md,json,docx,pdf}`, Capella-style Graphviz views (`figures/`), `traceability.csv`, `candidate-links.csv`, QA page PNGs (`qa/`), `checks.json`, and SHA-256 `manifest.json`.

---

## Appendix A: Planned / Future Extensions

The following capabilities are **intentionally outside the current implemented SEH scope** and require manual Capella desktop work (or separate future milestones) today:

| Extension Area | Current State | Planned Target Capability |
| :--- | :--- | :--- |
| **Non-Additive Model Refactoring** | Audited function rename and bounded SA, LA or PA leaf split with port delegation and allocation migration. | Controlled reassignment, more complex dependencies and tombstone-checked deletion. |
| **Additional Arcadia Metamodel Elements** | `add_exchange_item`, `add_physical_link`, `deploy_component`, and `move_deployment` are implemented; `viewpoints.py` extracts Capabilities, Scenarios, and State Machines read-only. | Authoring Capabilities, Operational Processes, FunctionalChains, ComponentExchanges & ComponentPorts, complex DataTypes, Modes & States, multi-host deployment, Physical Paths, OA/SA/LA component realizations, and EPBS `ConfigurationItem` authoring. |
| **Native Requirements & PVMT Integration** | Stored in versioned JSON sidecars (`needs/*.json`) with deterministic OMG ReqIF 1.2 import/export (`seh export-reqif` / `seh import-reqif`). | Bidirectional native Capella Requirements Viewpoint / PVMT sync and live ALM connectors (DOORS Next, Jama, Polarion) while preserving strict source provenance and approval gates. |
| **Native Capella Validation & Independent SysML v2 Validation** | Local (`native-compare --open-session`) and Dockerized Linux/Xvfb Capella 7.1.0 validation (`docker/capella-runner/`, `.github/workflows/native-capella-validation.yml`) plus experimental SysML v2/KerML static checks (`SYS-001..SYS-011`). | Independent external OMG SysML v2 / KerML semantic validator integration, versioned OMG standard library loading, live SysON server validation, and automated affected-object UUID extraction where supported. |
| **Diagram Authoring & Visual QA** | [Native diagram workflow](native-diagrams.md) creates and extends `OAIB`/`OAB`/`SDFB`/`SAB`/`LDFB`/`LAB`/`PDFB`/`PAB` with Sugiyama auto-layout (`layout.py`) in Capella 7.1.0; Graphviz report figures remain separate. | Orthogonal/ELK edge routing, richer diagram kinds (`OCB`/`MCB`/`EAB`), and structured visual-review attestations. |
| **Multi-User Governance & Multi-Model Routing** | Multi-fragment Capella sync (`live.py`), `seh-mcp` (19 tools, 5 prompts, 4 resources), schema-driven v2 parametric budgets & Phase F Pareto/sweep trade studies (`seh variant-trade`), hash-chained `runs/audit-chain.jsonl` + OpenSSH `SSHSIG`, and experimental SysML v2 / KerML & Arcadia federation. | Concurrent multi-user review workspaces (SSO/RBAC), collaborative merge tooling, and multi-provider/Pi agent routing. |
