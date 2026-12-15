# Versioning, checks and releases

Run these commands from the repository root in the [development environment](../CONTRIBUTING.md). Choose a fresh ZIP filename for each package.

```sh
python -m seh.ci check --output reports/ci
python scripts/demo.py
python -m pytest -q --junitxml=reports/ci/tests.xml
python -m seh.ci package --output dist/generic-system.zip
```

The checks load the model, compare every resource against the manifest and validate the evidence and proposal named in `config/ci.toml`. Add `--base-ref HEAD` to compare the working model tree with its committed version. Inspect the resulting `reports/ci/checks.json` and `semantic-diff.json`. Review model changes and manifest changes together.

The ZIP includes an Eclipse project under `model/`, its hash manifest, opening instructions, evidence, proposal, license and notices. Use `--workcopy NAME` to package a verified candidate with its change records. The packager includes files within the project. Check external library dependencies and redistribution permissions before sharing.

## GitHub workflows

| Workflow | Trigger and result |
| --- | --- |
| [Model checks](../.github/workflows/model-checks.yml) | Pull requests and pushes to main, experimental tags, manual dispatch and the release workflow. Windows and Linux verify installation, lint, types, the demo, model integrity, outputs, tests and a model ZIP. |
| [Pages](../.github/workflows/pages.yml) | Changes to demo inputs on main or manual dispatch. Set the Pages source to GitHub Actions. Only the self-contained starter Explorer HTML is deployed. |
| [Release](../.github/workflows/release.yml) | Manual dispatch builds a downloadable rehearsal. Pushing a version tag matching the package version, such as `v0.2.0`, runs the same checks and publishes the artifacts after both platforms pass. |
| [Native comparison](../.github/workflows/native-capella-validation.yml) | Maintainer dispatch from the default branch on the dedicated Linux Capella runner. See [runner setup](enterprise-governance.md). |
| [Draft reports](../.github/workflows/reports.yml) | Manual Windows job with the optional rendering toolchain. |

The release job installs the wheel and uses it to generate the example Explorer, candidate ICD, ReqIF file and starter ZIP. Verify the downloaded files with `sha256sum --check SHA256SUMS.txt` in their directory. A software release carries the experimental starter. Engineering acceptance requires its own reviewed evidence.

## Preparing a first public repository

Review the complete Git history before pushing. The original development history contains the IFE model and local examples that were later removed. To publish only the reviewed source snapshot, extract it into an empty directory and initialize a new Git repository there. Keep the development repository private. Review [publication metadata](../config/publication.json), model provenance, notices and author details. Configure private vulnerability reporting and the Pages source in the destination repository.
