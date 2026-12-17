# Systems Engineering Harness (SEH)

Trace stakeholder needs through **Operational Analysis, System Analysis, Logical Architecture and Physical Architecture** in Eclipse Capella — and optionally federate **SysML v2 / KerML** subsystems. Review a proposed model change, inspect its impact on requirements, and compare design options in an offline browser.

[Live Explorer Demo](https://modelharness.github.io/seh/) · [Quickstart](#quickstart) · [Documentation](docs/README.md) · [Contributing](CONTRIBUTING.md) · [Security](SECURITY.md) · [Apache-2.0](LICENSE)

![Generic System physical architecture showing behavior components, hardware nodes and physical links](docs/assets/generic-system-pab.svg)

An engineer or AI agent supplies a structured proposal. SEH checks explicit requirement and model IDs, applies supported operations to an isolated copy, reloads it and records the results. The engineer reviews the change and decides whether to update the working project. SEH includes a primary **Arcadia / Capella 7.1.0 model backend** (powered by `py-capellambse`; Eclipse Capella itself is a separate download and is only required for desktop diagram editing, native Sirius validation, or editable `.aird` diagram generation) and an **experimental OMG SysML v2 / KerML backend** (including `seh lsp`, Eclipse SysON REST bridge, clean-room SI/ISQ & `calc`/`constraint` evaluation, and **Arcadia + SysML v2 federation**), sharing the same evidence, linting, co-design, Pareto/sweep trade-study, MCP, and Explorer engine. Independent OMG SysML v2 semantic validation and standard-library execution remain on the roadmap.

## Quickstart

Use **Python 3.13** from the repository root. The demo runs locally with the included Generic System model. Capella, an AI account and API keys are optional.

**Windows PowerShell**

```powershell
py -3.13 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.lock.txt
.\.venv\Scripts\python.exe -m pip install --no-build-isolation --no-deps -e .
.\.venv\Scripts\python.exe scripts/demo.py
```

**Linux or macOS**

```bash
python3.13 -m venv .venv
.venv/bin/python -m pip install -r requirements.lock.txt
.venv/bin/python -m pip install --no-build-isolation --no-deps -e .
.venv/bin/python scripts/demo.py
```

Open the printed `index.html` path in a browser. The first run writes to `work/demo/`. Later runs create fresh directories.

1. In **Graph**, follow `REQ-001` across the four Arcadia layers. All three starter requirements have complete paths.
2. In **Diff**, find the proposed addition of **Logical Function 4**. Compare its parent with the UUID in the [draft proposal](proposals/generic-system-proposal.json).
3. In **Quality** and **Co-design**, inspect the 16-rule Arcadia Health Scorecard (`seh lint --records needs/generic-system.json`) and graph-bound PA node/link/latency margins (`seh codesign --study decisions/generic-system-resources.json`).
4. In **Budgets** and **Trade study**, compare candidate designs across weight profiles, inspect the interactive **Pareto frontier** and deterministic sensitivity sweeps (`seh variant-trade`), and filter by `Max` / `Min` limits.
5. In **Review**, inspect open questions and export a review packet. The recorded application is in `runs/demo/explanation.md` inside the demo directory.

The demo also exports `reports/icd/ICD.md`, `reports/icd/interfaces.csv` and `reports/requirements.reqif`. The starter has eight editable diagrams. Its recorded Capella 7.1.0 validation found zero errors and 34 warnings. A separate native comparison of the demo candidate found zero errors and 36 warnings. Logical Function 4 still needs a component allocation and a physical realization. The demo itself runs local structural checks. Behavioral verification and engineering approval require separate evidence. [Starter validation record](config/publication.json)

## Review and preview a proposal

Run `.\.venv\Scripts\seh.exe serve` on Windows or `.venv/bin/seh serve` on Linux and macOS. In **Graph**, select **Logical Component 1** and choose **Draft Proposal**. Select a requirement, the parent function and its preceding-layer anchor. Enter a function name and rationale, then choose **Check proposal**.

**Run Local Preview** applies the checked draft to an isolated Capella copy. Inspect the changed relationships and newly introduced gaps in the [Review & Proposal Workbench](docs/architecture-explorer.md). Capella owns graphical editing. The source project stays unchanged.

## Work with your own project

Activate the virtual environment to use the `seh` and `seh-mcp` commands directly. Run `seh --help` for the command list.

| Goal | Start here |
| --- | --- |
| Capture a need and inspect its impact | [Architecture Explorer](docs/architecture-explorer.md) and [needs-to-architecture workflow](workflows/needs-to-architecture.md) |
| Plan with a local AI client | [MCP installation and tools](docs/mcp-server.md) |
| Apply a proposal and inspect the checkpoint | [Bounded changes](docs/apply-changes.md) and [model lifecycle](docs/model-lifecycle.md) |
| Keep one working project across iterations | [Connect, capture and update](docs/working-model.md) |
| Run automated Arcadia quality rules (`seh lint`) | [Engineering checks](docs/engineering-checks.md) (`--format text\|json\|markdown\|sarif`) |
| Evaluate PA node, link & latency margins (`seh codesign`) | [Physical deployment](docs/physical-deployment.md) (`--study decisions/generic-system-resources.json`) |
| Compare native validation results or generate editable diagrams | [Engineering checks](docs/engineering-checks.md) and [diagram automation](docs/native-diagrams.md) |
| Generate specifications, ICDs, ReqIF or Phase F trade studies | [Specifications and trade studies](docs/specifications-and-trade-studies.md) (`seh variant-trade`, `seh generate-icd`, `seh export-reqif`) and [report bundles](docs/reporting.md) |
| Review the audit chain and optional OpenSSH signatures | [Governance](docs/enterprise-governance.md) |
| Experimental OMG SysML v2 / KerML backend, LSP (`seh lsp`), SysON bridge & Arcadia+SysML v2 federation (`seh federated-impact`) | [SysML v2 support & compliance matrix](docs/sysmlv2-support-matrix.md) |

Save and close a connected Capella project before any external update. SEH keeps full checkpoints and compares saved revisions to protect manual edits. Project evidence and exported reports can contain engineering data. Review them before sharing.

## Repository guide

- [Generic System](model/Generic%20System/) includes the reference Capella project. The [evidence](needs/generic-system.json), [budget model](decisions/generic-system-budget-v2.json), [trade study](decisions/generic-system-trade-v2.json) and [HW/SW resource study](decisions/generic-system-resources.json) are versioned alongside it.
- [Optional IFE example](examples/ife/README.md) describes how to import the Eclipse sample from a local installation.
- [Python package](src/seh/), [tests](tests/), [native plugins](tools/) and [engineering workflows](workflows/) contain the implementation and its checks.
- [Contribution guide](CONTRIBUTING.md), [changelog](CHANGELOG.md) and [third-party notices](THIRD_PARTY_NOTICES.md) cover development and distribution.

## Commercial support and enterprise

SEH core is open source under Apache-2.0. For organizations evaluating self-hosted team review workspaces (SSO/RBAC), live ALM/PLM connectors (DOORS Next, Jama, Polarion), DO-178C / ISO 26262 / ARP4754A rule & compliance packs, or fixed-scope pilots, start a conversation in [GitHub Discussions](https://github.com/modelharness/seh/discussions).
