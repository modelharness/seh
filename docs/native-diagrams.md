# Generate and update editable Capella diagrams

SEH supports creating and additively extending eight editable native Capella 7.1.0 diagram types via `seh plan-diagrams` and `tools/native-diagrams`: dataflow diagrams (`OAIB`, `SDFB`, `LDFB`, `PDFB`) and architecture blanks (`OAB`, `SAB`, `LAB`, `PAB`), with deterministic Sugiyama layered auto-layout (`src/seh/layout.py`).

See the [shipped `Generic System` diagram previews](README.md#diagram-previews-generic-system). The playback walkthrough below describes a historical IFE experiment whose generated artifacts were local to that project.

These are local outputs. Use a fresh Capella 7.1.0 workspace because the project retains the name **In-Flight Entertainment System**. Choose **File → Import → General → Existing Projects into Workspace → Select archive file**, select the ZIP and finish. Open the AIRD. Look for **VOD -** under the four architecture layers. The saved diagrams are editable with standard Capella. The extension is only needed to run SEH automation.

| Layer | Native diagram | What to check |
|---|---|---|
| OA | Passenger recovery · OAIB | How a passenger gets options and returns a choice |
| SA | Passenger feedback · SDFB | Which requests and status cross the system boundary |
| LA | Commands and recovery · LDFB | How the input is acknowledged and routed |
| LA | State and fault assessment · LDFB | What information determines playback state |
| PA | Commands and recovery · PDFB | Which functions handle recovery and catalogue return |
| PA | State and fault assessment · PDFB | How actual frame progress and buffer health influence the displayed status |

The offline HTML gallery embeds the native exports and lists exchange names, endpoints and UUIDs as text. Follow the cross-layer links to see exchange realizations within the selected views. Use the explorer for the wider model and requirement paths.

## Build a private runner

Use Windows PowerShell from the repository root after [environment setup](environment.md). The script copies the Capella 7.1.0 runtime with its bundled JDK to a new directory under `work/`. It compiles both extensions there. There is no installation into the desktop application.

```powershell
$capella = & .\tools\native-diagrams\prepare.ps1 -Installation C:\path\to\capella -Name diagram-runner
$seh = '.\.venv\Scripts\seh.exe'
```

If the runner already exists, set `$capella = 'work/diagram-runner/capella/capellac.exe'`. Use a new directory to rebuild after source changes.

## Plan and apply

Start with a saved, closed workcopy. The historical playback spec requires the completed playback architecture in `work/vod-final`. The supplied reference lacks its new UUIDs. Use unique run and output names. In this example the first command only prepares the proposal.

```powershell
$request = 'Create six native playback views for review'
& $seh plan-diagrams playback-plan --workcopy vod-final --request $request --spec proposals/vod-diagrams.json
Get-Content runs/playback-plan/inputs/proposal.json
```

Review requirement IDs, diagram titles, kind (`dataflow` or `architecture`), root, and element/exchange UUIDs. The optional `nodes` map assigns function or component UUIDs to integer `[x, y]` coordinates. The planner resolves endpoints from the model and computes Sugiyama layered auto-layout (`src/seh/layout.py`) for omitted positions. Use explicit coordinates for dense custom flows. The proposal freezes the source revision and evidence.

```powershell
& $seh run-workflow playback-create --request $request --workcopy vod-final --records runs/playback-plan/inputs/evidence.json --proposal runs/playback-plan/inputs/proposal.json --destination playback-created --allow-draft --capella $capella --open-session
& $seh show-run playback-create
```

The runner uses a temporary Eclipse workspace and an isolated full-project copy. Capella and Sirius create diagrams, ports and exchanges and save the AIRD. A second process reopens the result, checks diagram identity, graphical and semantic visibility, exchange endpoints and PNG export. SEH checks existing representations and non-AIRD file hashes. Inspect `reports/diagrams/playback-create/index.html`, the application receipt and the separate before/after validation report under `reports/native-validation/playback-create/`. A failed validation can leave an experimental output for diagnosis. Keep the prior copy until review is complete.

## Extend a saved diagram

Add explicit exchange UUIDs to a copy of the spec, retain the corresponding keys and titles, and plan from the latest workcopy. An unchanged spec exercises the no-op path. For the example below, replace the spec path with your edited copy to add content.

```powershell
$request = 'Update the existing playback views'
& $seh plan-diagrams playback-update-plan --extend --workcopy playback-created --request $request --spec proposals/vod-diagrams.json
& $seh run-workflow playback-update --request $request --workcopy playback-created --records runs/playback-update-plan/inputs/evidence.json --proposal runs/playback-update-plan/inputs/proposal.json --destination playback-updated --allow-draft --capella $capella --open-session
& $seh show-run playback-update
```

- `--extend` retrieves descriptor IDs by key from a prior diagram receipt and checks it against the recorded run. For a separate semantic workcopy, put the exact AIRD descriptor UID in the view's `descriptor_id` field and omit `--extend`. A title alone never authorizes updating a diagram.
- Updates preserve visible geometry. Omission does not remove elements. Requested exchanges and their hidden ports may be revealed. Keep intentionally hidden relationships out of the spec. Review automatic placements against saved manual positions. Edit layout, unsupported diagram types, removals and renames in Capella desktop.
- After a layout edit, save and close the project. Run `seh audit-workcopy playback-created --records work/playback-created/linked-evidence.json`, inspect the change and create a fresh plan against the saved AIRD. An old plan is stale. Reconcile semantic changes separately. Only local representations in a single AIRD are supported.
- To recover the pre-update project into a new workcopy, use `seh restore-change playback-updated playback-restored`. Keep the original runs and receipts. No review or baseline promotion occurs automatically.

## Local evidence

Creation added six diagrams. Update added **Display Video on Seat TV** and **VOD presentation progress** to the PA state view. Replay kept all eight project files byte-identical. All 118 pre-existing diagrams and one table retained their content. Native comparison found zero errors and 827 warnings both before and after the update. The verification plan still requires passenger-facing tests.
