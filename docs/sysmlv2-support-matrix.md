# SEH SysML v2 Support & Compliance Matrix

> **Status:** Experimental backend (`backend = "sysmlv2"`). SEH does **not** claim full OMG SysML 2.0 / KerML conformance or independent native OMG validation. Language parsing, semantic resolution, Eclipse SysON REST interoperability, and native validation are tracked independently below.

---

## 1. Textual Syntax & CST Parsing (`src/seh/backends/sysmlv2/parser.py`)

| Construct | Status | Notes |
| :--- | :---: | :--- |
| `package`, `private/public import` (`Pkg::*`, `Pkg::Name`) | **Supported** | Multi-file resolution across all `.sysml` and `.kerml` files in the verified project directory or `.kpar` archive |
| `part def` / `part`, `#hardware`, `#actor`, `: Type`, `:> Base`, `:>> Redef`, `[mult]` | **Supported** | Exact `span` and identifier `name_span` tracked; supports KerML `specializes`/`subsets`/`redefines`/`typed by` synonyms; CRLF and LF preserved |
| KerML declarations (`classifier`, `struct`, `datatype`, `class`, `behavior`, `function`, `feature`, `step`, `.kerml`) | **Supported** | Clean-room KerML textual declarations resolved alongside `.sysml` files |
| `port def` / `port` (`in`/`out`/`inout`, conjugate `~Type`) | **Supported** | Automatic `item_type` & direction inference from `PortDefinition` |
| `item def` / `item`, `attribute` with numeric `[unit]` brackets | **Supported** | Extracts numeric values & units (e.g. `90 [MMAC/s]`, `1.8 [ms]`) |
| `action def` / `action`, `perform action` / `perform` | **Supported** | Maps inline `perform action` and explicit `allocate` to allocations |
| `flow [name] [of Item] from a to b`, `connection` / `interface connect a to b` | **Supported** | Supports dotted port chains (`a.out` -> `b.in`) |
| `allocation def` / `allocate a to b` | **Supported** | Maps `action -> part` to allocation, `part -> #hardware` to deployment |
| `requirement def` / `requirement <'ID'>`, `doc /* ... */`, `satisfy`, `verify` | **Supported** | Short names `<'REQ-01'>` indexed and resolved |
| `state def` / `state`, `entry`/`do`/`exit`, `transition first ... accept ... if ... then ...` | **Supported** | Projected into SEH State Machine viewpoints |
| `use case def` / `use case`, `actor`, `subject`, `include use case` | **Supported** | Projected into SEH Capability viewpoints |
| `@seh::id { value = "..."; }` explicit identity annotation | **Supported** | Duplicate `@seh::id` and duplicate qualified names rejected (`SYS-008`) |
| Unrestricted `'quoted identifiers'`, `//` and `/* ... */` comments | **Supported** | Preserved across surgical CST writes |
| `calc def` / `calc`, `constraint def` / `constraint`, `assert [not] constraint`, `assume constraint`, `require constraint`, `return`, `in`/`out`/`inout` params | **Supported** | Safe, deterministic, unit-aware KerML numeric/boolean expression evaluation (`kerml_expr.py`); violations emit `SYS-010`, evaluation/unit errors emit `SYS-011` |
| `view`/`viewpoint`, `verification`, `metadata def` | **Partial** | Parsed into CST nodes; not executed |
| Higher-order KerML collections/lambdas (`select`, `collect`), `analysis`, `case`, `variant`/`variation` tables, `filter`, `render`, `expose` | **Unsupported** | Planned for future milestones; not evaluated |

---

## 2. Semantic Resolution & Standard Libraries (`src/seh/backends/sysmlv2/resolver.py`)

| Capability | Status | Notes |
| :--- | :---: | :--- |
| Multi-file & `.kpar` project resolution (same source set across `inspect`, `lint`, `writer`, `syson`, `lsp`) | **Supported** | Supports `.sysml`, `.kerml`, and verified `.kpar` project archives (ZipSlip & `.meta.json` SHA-256 verification); reports `files_verified` and `files_analyzed` separately |
| Lexical scoping, wildcard & direct imports, transitive dotted feature chains | **Supported** | Exact `RefOccurrence` token spans tracked for every resolved reference, including cross-file KerML expression & `calc` call references (`expr`, `expr_calc`) |
| KerML specialization (`:>`) & redefinition (`:>>`) inheritance + cycle detection | **Supported** | Transitive attribute, unit, hardware-node, and port inheritance; `:>>` overrides parent defaults; circular specialization hierarchies emit `SYS-009`; subtype-aware `FED-002` boundary checks |
| Duplicate qualified name & duplicate `@seh::id` collision detection | **Supported** | Emits `SYS-008` with both colliding source spans; never overwrites |
| OMG Standard Libraries (`ScalarValues`, `ISQ`, `SI`, `Quantities`) & SI/ISQ dimensional algebra (`kerml_units.py`) | **Supported (Clean-Room)** | Recognizes standard KerML/SysML v2 library namespaces & scalar/ISQ types without false `SYS-002`; exact integer-vector SI/ISQ dimensional algebra supports base, prefixed, and compound derived units (`mW*h -> mWh`, `W*s -> J`, `KiB/s -> kbps`, `mA*V -> mW`, `MHz -> Hz`); full OMG `.kerml` library execution is **not** loaded |
| Safe KerML parametric expression, `calc`, and `assert constraint` evaluation (`kerml_expr.py`) | **Supported (Clean-Room)** | Pure recursive-descent evaluator (no `eval()`/`exec()`), SI/ISQ dimensional arithmetic (`1.2 [ms] + 500 [us]`, `1.8 [V] * 10 [mA]`), non-real power normalization/rejection (`(-1)**0.5` -> deterministic `ExprEvalError`), `calc def` calls, inherited template expressions, `SYS-010` constraint violation & `SYS-011` eval error rules, wired directly into `federation_budgets.py` (`FB-011`) |
| Independent OMG SysML 2.0 / KerML native validator | **Not Run** | SEH's `SYS-001..SYS-011` linter is a deterministic static check, **not** an OMG conformance certification |

---

## 3. Bounded Editing, Auditability & Federation (`writer.py`, `workflow.py`, `ir.py`)

| Capability | Status | Notes |
| :--- | :---: | :--- |
| Audited `seh run-workflow` & `seh apply-change` | **Supported** | Same strict contract as Capella: explicit `base_digest`, `evidence_digest`, `requirement_ids`, `operation_requirements`, `affected_ids`, trace links, atomic `run.json`, recoverable `checkpoint/` |
| Explicit standalone edits (`standalone=True`) | **Supported** | Clearly labeled `"mode": "standalone_unlinked"` in receipts; still enforces explicit `base_digest`, valid schema, unique op IDs, and zero newly introduced errors |
| Token-exact reference-safe `rename_element` | **Supported** | Rewrites declaration `name_span` + resolved `RefOccurrence` spans (including cross-file KerML expression & `calc` references; comments, strings, and shadowed names untouched); persists stable `@seh::id` on name-derived symbols or refuses when `preserve_identity=False` |
| Narrow audited `set_attribute` | **Supported** | Verifies `expected_prior_value`, optional `expected_unit`, preserves comments/formatting/IDs, and validates post-write reload value and unit |
| Federated Arcadia (Capella system) + SysML v2 (subsystems) | **Supported** | Single canonical `load_federated_bundle` with `federation_digest` + `analysis_digest`, explicit `[[subsystems]]` mounts, port/exchange/evidence boundary contracts (`FED-001..FED-008` quarantine), read-only composition (no automatic sync) |
| Cross-boundary budgets & HW/SW co-design (`seh codesign --mapping`) | **Supported** | Replaces parent estimates without double-counting, converts compatible units (`us -> ms`, `MiB -> KiB`), rejects incompatible dimensions/missing values/conflicting owners/parallel timing/KerML constraint failures explicitly (`FB-001..FB-011`), reconciles against v2 parametric budgets |
| Constraint-aware federated trade studies (`seh variant-trade --resources --mapping`) | **Supported** | Scopes federated failures (`TRADE-FED-*`, `TRADE-KERML-CONSTRAINT`, `TRADE-RECON-DISAGREEMENT`, `TRADE-STALE-FED`) to affected products/modes before Pareto & weighted ranking |
| Bidirectional change impact (`seh federated-impact`) | **Supported** | Cycle-detected witness paths across Capella & SysML v2, violated vs. affected requirements, affected vs. unaffected product variants & retained modes, and explicit separation of predicted margins vs. recorded test evidence |
| Interactive Explorer (`seh explore [--resources --mapping] [--impact-element] [--budgets --trade-offs]`) | **Supported** | Layerless SysML v2 overview, structure, interfaces, SVG graph, quality scorecard, diff, honest coverage reporting (`layerless_sysmlv2`), accessible `Federation` table view (`federation-report.json`), and interactive Phase F Pareto/sweep `Trade study` tab |
| Interactive Workbench drafting (`seh serve` Capella layer form) | **Unsupported** | Explicitly disabled for SysML v2; submit proposals via `seh run-workflow` or `seh apply-change` |

---

## 4. Editor LSP (`seh lsp`) & Eclipse SysON Interoperability (`syson.py`)

| Capability | Status | Notes |
| :--- | :---: | :--- |
| `seh lsp` (JSON-RPC 2.0 stdio, LSP 3.17 UTF-16 coordinates) | **Supported** | Live `SYS-001..SYS-011` diagnostics, scoped hover, `name_span` `documentSymbol`, and cross-file `definition` (handles supplementary Unicode & `'quoted names'`) |
| OMG Systems Modeling API v2 Read (`GET /projects`, `/branches`, `/commits`, `/elements`, pagination) | **Supported** | Verified against in-memory mock transport; live server read/compare requires an external SysON instance |
| Loss-aware OMG JSON fallback rendering | **Supported** | Preserves ownership, typing, ports, connections, allocations; records `lost_kinds`/`lost_ids` and blocks pushing lossy baselines (`writable_baseline=False`) |
| Remote commit push (`seh syson-push`) | **Capability-Gated** | Disabled by default unless `--confirm-remote-write` is passed AND server advertises commit creation AND `--base-commit-id` matches head AND read-back succeeds. Note: **Eclipse SysON 2026.9 documents a single commit per project** where additional commit creation is unavailable |
