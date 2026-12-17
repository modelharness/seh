# Draft SSS and SSDD reports

`generate-reports` reads a saved SEH workcopy and produces one tailored system-level pair with component sections. It never edits the model or evidence, approves a requirement, or runs native Capella validation. `generate-spec` remains compatible and has no new export dependencies.

## Setup and command

Use the tested Python 3.13 environment:

```powershell
.venv/Scripts/python -m pip install -e ".[reporting]" -r requirements-reporting.lock.txt
powershell -ExecutionPolicy Bypass -File scripts/setup-reporting-tools.ps1
seh generate-reports `
  --project-root /path/to/your-project `
  --profile config/reporting.json `
  --output reports/sss-ssdd/review-004
```

Save the Capella project before generating reports so the saved files contain the intended revision. Unsaved editor contents are not accessible to the pipeline. Choose a new output directory on every run; previous bundles are never overwritten.

The Windows setup script checks pinned download hashes and extracts Graphviz, LibreOffice and Poppler into ignored `.tools/`. LibreOffice is not globally installed. Extraction of Graphviz requires 7-Zip. Tool versions, URLs and hashes are versioned in `config/report-toolchain.json`. `.tools/report-tools.json` contains resolved executable and Liberation Sans font paths. Configure these in the project profile. Other platforms may supply equivalent explicit executables and a Liberation Sans font file; renderer differences are recorded in the manifest.

`--formats md,json,docx,pdf` overrides the profile. `--workcopy NAME` and `--records needs/records.json` override input locations. No requested format is silently skipped. Canonical JSON audit data is retained even when JSON is not requested. PDF is generated from the same DOCX; a PDF-only request removes the intermediate DOCX after conversion.

## Versioned project profile

The strict schema is `src/seh/schemas/report-profile.schema.json`. See the research project's `config/reporting.json` or generate the self-contained demo below. Reporting metadata is separate from the existing evidence schema.

- `project`, `revision`, `documents`: project name, document revision and SSS/SSDD identifiers.
- `roots`: explicit SystemEngineering UUID (`system`) and `OA`, `SA`, `LA`, `PA` architecture UUIDs belonging to it.
- `workcopy`, `records`: saved SEH workcopy name and project-relative evidence file.
- `requirements`: classify every evidence requirement as `system` or `modeling_obligation`; supply category, optional `report_type` (`functional`, `data`, `interface`, `nonfunctional`, `constraint`), optional planned `verification_method`, and explicit `sa_anchor_id` for each system requirement. A missing `report_type` is displayed as awaiting classification, preserving compatibility with older profiles. The SA anchor must have an explicit evidence link. Nothing is inferred from list position or similar names.
- `narratives`: versioned authored text by key (`scope`, `boundary`, `interfaces`, `nonfunctional`, `design`), each with `source_ids` and/or `model_ids`. Unknown information stays visible as gaps.
- `gaps`: explicit unresolved engineering questions. `include_ids` optionally restricts displayed model inventories; all evidence UUIDs are still validated and retained.
- `formats`, `figures`, `renderers`: requested formats, generated-view switch and explicit `dot`, `soffice`, `pdftoppm`, `font_file` paths. Figures are Graphviz SVG/PNG report views, not editable Capella diagrams. Native diagram exports are included when rendering is available; missing or failed exports are reported explicitly.
- `verification_evidence`: optional `{path, kind, requirement_ids}` entries. Each referenced JSON must contain `kind`, `model_digest` (or `base_digest`) and `status` (`passed`, `failed`, `planned`, `not_run`); optional `review_status` defaults to `unreviewed`. Kinds are `model_check`, `native_validation`, `scenario_result`, and `criterion_result`. Only `scenario_result` and `criterion_result` entries appear as supplied behavioral outcomes. A persistence check is never a successful behavior test. Evidence is revision-bound; unbound/stale artifacts fail generation.

Requirement text and IDs are preserved. Native realizations, native allocations, candidate sidecar links, planned criteria and supplied verification outcomes remain separate categories. Creating or reporting a relationship does not grant engineering approval. Quantitative limits, interface contracts and hardware choices are not inferred. These are tailored review drafts, with no MIL-STD-498 compliance claim.

## Frozen bundle and integrity

The pipeline copies the complete saved project into an isolated temporary snapshot and verifies the copy against source hashes. It freezes the profile, evidence, local source documents and optional verification records. Typed extraction uses py-capellambse; descriptions are converted from HTML into plain text. Invalid UUIDs, ambiguous allocations, inconsistent evidence, broken native references, changing inputs or missing renderers stop publication.

Both documents use the same canonical dataset and structured blocks. Markdown uses the versioned Jinja template; DOCX uses A4, Liberation Sans 11-point body text, numbered headings, linked contents, page numbers, repeating table headers and landscape traceability appendices. PDF uses LibreOffice; Poppler creates page images. Graphviz splits large figures and retains full UUID references in tables and JSON.

Each successful new bundle includes SSS/SSDD formats, `report-data.json`, structured document JSON, `traceability.csv`, `candidate-links.csv`, figures, copied reporting inputs, `checks.json`, QA page images and `manifest.json`. The manifest records resolved locations, resource/input hashes, model/evidence/profile digests, template and renderer versions and artifact hashes. Model snapshots are temporary; retain the source project revision separately for reproduction. Canonical JSON and Markdown are deterministic; Office containers and PDF metadata can differ with renderer/runtime revisions. Manifests identify those differences.

`python scripts/verify_report_bundle.py PATH_TO_BUNDLE --output PATH_OUTSIDE_BUNDLE.json` additionally checks manifest hashes, revision digests and every shared paragraph/table cell against exported Word and PDF text. It does not perform visual review.

The output directory appears only after every requested format succeeds and source hashes still match. Failures produce `reports/report-failures/*.json` with `failed_not_published`; temporary partial bundles are removed. A successful render is not an approved baseline or a visual inspection. Automatic checks leave `visual_review: not_run`. Any later visual-review record should identify its reviewer type, inspected pages, artifact hashes and revision separately; it must not impersonate a human approval.

Exported Word files are review copies. Move desired edits into the versioned narrative/profile or evidence before regenerating; edits in Word are not automatically merged back.

## Demo and on-demand CI

```powershell
.venv/Scripts/python scripts/prepare_reporting_demo.py work/reporting-demo-new --tools .tools/report-tools.json
seh generate-reports --project-root work/reporting-demo-new --profile config/reporting.json --output reports/sss-ssdd/demo --formats md,json,docx,pdf
$env:SEH_REPORT_TOOLS = (Resolve-Path .tools/report-tools.json).Path
.venv/Scripts/python -m pytest tests/integration/test_reporting.py
```

The demo verifies `tests/fixtures/reporting-seed/manifest.json`, copies the unchanged native Capella seed, and adds a synthetic OA–SA–LA–PA chain and allocation owners through SEH's audited `run-workflow` implementation. It does not fabricate native XML or validation results. The fixture is unrelated to the research workcopy.

`.github/workflows/reports.yml` runs only by manual dispatch. With no project input it prepares this fixture. Otherwise supply a repository-relative project and a project-relative profile; the model workcopy and evidence must be versioned runner inputs. It runs the same CLI, real export tests, and uploads the draft bundle, checks and diagnostics. Visual review remains pending. The local research project's ignored `work/` is not assumed to exist on a hosted runner. Repository creation, remote configuration, execution on a hosted runner and publication are outside this implementation.


## Capella style report notation

Template `sss-ssdd-2` uses explicit allocation tables with native link UUIDs, and no allocation-arrow or cross-layer realization graphs. Layer realization mappings remain in the separate traceability tables.

Architecture Blank style views show blue component/entity boxes, actual containment nesting, and external actors outside the system boundary. Solid blue links, when present, are native component exchanges. Dashed green links are explicitly labeled projections of native functional exchanges through recorded function ownership. They do not invent component exchanges, component ports, physical links or hardware deployment. Internal functional exchanges remain in the function-flow views. Multiple projected exchanges between the same components share a labeled arrow to avoid overlapping labels; their distinct UUIDs remain in `figures.json`.

Function-flow views use activity/function blocks, named native exchange arrows and actual function port squares. Large flows continue across views with repeated function IDs, retaining each native exchange exactly once. No missing-input, control or sequence edge is synthesized. The research model currently has no native FunctionalChain objects; its graphs therefore show native functional exchange flows, with that limitation explicitly stated. They are not claimed to be native Functional Chain Description diagrams. See the [Capella functional-chain documentation](https://github.com/eclipse-capella/capella/blob/master/doc/plugins/org.polarsys.capella.ui.doc/html/05.%20Diagram%20Management/5.5.%20Creation%20of%20Functional%20Chains%20and%20Physical%20Paths.mediawiki) for the distinction between exchanges, chain involvements and sequence links.

All these views are generated report artifacts, not editable AIRD diagrams or copies of a native diagram layout.


## SSS requirement organization

Template `sss-ssdd-3` groups explicitly classified system requirements into numbered functional, data, interface, nonfunctional, and design/implementation constraint subsections. This is a tailored document organization reflecting Arcadia system need analysis, not a fixed taxonomy mandated by Arcadia. Empty groups identify gaps without creating requirements. Older profiles without a report type place records under a separate awaiting-classification subsection. The original requirement ID, statement, status, sources, criteria and candidate SA anchor remain intact; modeling obligations remain in their appendix. See the [Capella Arcadia overview](https://github.com/eclipse-capella/capella-website/blob/master/arcadia.html) for functional behavior, exchanges and nonfunctional constraints in system need analysis.
