# Native Capella 7.1.0 validation and sample provenance

For current automation and acceptance checks, see [engineering checks](engineering-checks.md). The historical observations below were recorded on 2026-12-11.

## Sample model provenance and license
- **Reference fixture:** `model/IFE_samplemodel/In-Flight Entertainment System/` (8 files).
- **Verified source match:** All 8 files match `<capella-install>\samples\IFE_samplemodel.zip` from the installed **Eclipse Capella 7.1.0.202606231255** distribution byte-for-byte via SHA-256 (`config/sample-model-manifest.json`).
- **License:** Eclipse Capella 7.1.0 features (`license.html`) and the upstream `eclipse-capella/capella` repository govern Eclipse Foundation Content under the **Eclipse Public License 2.0 (EPL-2.0)** (root `notice.html` in the distribution also includes the Eclipse Foundation Software User Agreement). Before public redistribution on GitHub, preserve the EPL-2.0 license notice and source-model availability terms, and confirm internal organizational policy for third-party EPL-2.0 fixtures.

## Headless Capella 7.1.0 validation runs
Validation was executed using `<capella-install>\capellac.exe` with `-application org.polarsys.capella.core.commandline.core -appid org.polarsys.capella.core.validation.commandline` against **isolated temporary copies** in `%TEMP%` (never mutating `model/IFE_samplemodel/` or `work/`). Generated HTML reports are stored under ignored `reports/native-validation/`.

| Target | Exit Code | Total Findings | Errors | Warnings | Info | Delta vs. Baseline |
| :--- | :---: | :---: | :---: | :---: | :---: | :--- |
| Baseline reference (`model/IFE_samplemodel/`) | 0 | 913 | 112 | 800 | 1 | Baseline |
| M5 experiment (`work/ife-m5-feedback/project`) | 0 | 921 | 118 | 802 | 1 | **+6 Errors, +2 Warnings** (0 removed) |
| M6 exercise (`work/ife-m6-result/project`) | 0 | 923 | 118 | 804 | 1 | **+6 Errors, +4 Warnings** (+13 new / −3 renamed `TJ_G_04`) |

> Note: In all three runs, Capella logged that constraint `org.polarsys.capella.core.platform.sirius.sirius.validation.I_47` was disabled due to an upstream `java.util.NoSuchElementException` in `ImagePathConstraint.checkRelativePathInString` on rich-text image paths. This occurred identically on the unmodified baseline.

## New findings introduced by `PROP-M4-001` (`ife-m5-feedback`)
Adding child LogicalFunction `Provide Passenger Playback Feedback` under `Process VOD Movie Controls` converted a previously allocated leaf function with 4 functional exchanges into a non-leaf parent function. Native Capella validation detected:

1. **Errors (+6):**
   - `DWF_DC_09` (`Capella/Design/Well-Formedness/Components`): `Seat TV Core Interactions Manager` allocates the now non-leaf function `Process VOD Movie Controls`.
   - `DWF_DC_15` (`Capella/Design/Well-Formedness/Components`): Leaf Function Allocation Consistency error for `Process VOD Movie Controls`.
   - `DCOM_20` ×4 (`Capella/Design/Completeness`): `VOD Movie Control Command` (source) and `VOD Movie Play Selection`, `VOD Movie Stop Selection`, `VOD Movie Resume Selection` (targets) are no longer delegated to a leaf Logical Function.
2. **Warnings (+2):**
   - `DCOM_03` (`Capella/Design/Completeness`): New leaf `Provide Passenger Playback Feedback` is not allocated by any Component.
   - `TJ_PA_04` (`Capella/Transition/Justification/Physical Architecture`): `Provide Passenger Playback Feedback` is not realized by any Physical Function.

`ife-m6-result` adds `Report Passenger Playback Errors` under the same parent, producing 2 additional warnings (`DCOM_03`, `TJ_PA_04`) plus 3 `TJ_G_04` messages updated for the renamed parent `(M6 exercise)`.

## Governance conclusion
- Both `ife-m5-feedback` and `ife-m6-result` open cleanly in Capella 7.1.0 headless validation, proving structural load compatibility.
- However, the 6 new `DWF_DC_09`/`DWF_DC_15`/`DCOM_20` errors confirm that decomposing an already-allocated leaf function without delegating its exchanges and reallocating leaf children violates Capella well-formedness rules.
- **Review recorded:** `runs/m5-playback-feedback/reviews/7a850733-aa6c-4c01-a486-fda17f0364b3.json` records `outcome: changes_requested` (instructed by the user on 2026-12-11) citing the 6 new errors and 2 new warnings. `--native-report` was intentionally omitted because the version used at that time marked attached reports as `reviewer_attests_passed`. Baseline acceptance remains pending until decomposition/allocation/delegation is revised and re-validated.
