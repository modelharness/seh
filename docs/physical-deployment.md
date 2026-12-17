# Deploy the selected hearing aid configuration

This historical case study uses a local project. To inspect deployments in the shipped model, open **Deployment** in the [Generic System demo](../README.md#quickstart).

The experiment starts from the [draft Flex hardware decision](architecture-decisions.md). The proposed host represents the complete device. The six behavior components keep their existing function allocations. Capella stores each placement as a native `PartDeploymentLink` owned by the hardware part. External actors stay outside this device.

## Inspect the placement

Switch between DNN, MVDR and Everyday. The numbers show the sequence of audio functions on the selected path. Configuration and control functions remain hosted even when their names have no sequence number. Both providers stay installed. Select a component or function for its native relationships. Expand **Part deployment** for the link UUID and both part endpoints.

| Hardware hosts | Responsibilities |
|---|---|
| Dual microphone ADC | Sample paired microphones |
| Audio scheduler | Check provider manifests, route audio blocks and select valid output or bypass |
| Spatial DSP | Apply MVDR beamforming |
| Inference runtime | Estimate a neural speech mask |
| Fitting DSP | Load validated coefficients and apply multiband compression |
| Receiver subsystem | Limit drive and produce the output signal |

Import the ZIP in a separate Capella 7.1.0 workspace under **File > Import > General > Existing Projects into Workspace**. Open **Hearing Aid Product Family.aird**. Inspect **Flex hardware (DEC-flex-plan)** in Physical Architecture. The earlier decision description still says “Deployment pending” because it was preserved verbatim. The six native links and deployment receipt record the subsequent placement. The seven existing diagrams did not change. Use the HTML explorer for the new hardware view.

## Capacity assumptions

SEH checks the saved configuration against all five limits and verifies that the actual deployment matches the traced component and function set. For graph-bound PA node load, physical link bandwidth, and end-to-end latency chain checks on multi-node architectures (and federated Capella + SysML v2 rollups), use `seh codesign --study <resources.json>` (and `--mapping <mapping.json>`). In this historical single-host experiment, estimates applied to the complete device; per-core scheduling, component-level lab measurements, and physical fit remain separate verification tasks.

The example uses 60% DNN and 40% Everyday. MVDR has zero share in this mix but still participates in peak checks. Peak RAM combines 608 KiB resident memory with 256 KiB temporary storage. An 80 mWh usable battery at 4.4 mW average yields 18.18 hours. These numbers come from synthetic assumptions. The native validation comparison recorded zero errors and 67 warnings both before and after deployment. Existing logical realization and configuration-item gaps remain open.

## Reproduce on an isolated copy

Use a completed SEH host decision application, its exact run ID and a saved, closed workcopy. These commands use the demo host. Choose unused names for new plans and outputs. The first step freezes a proposal without changing the model.

```powershell
$seh = '.\.venv\Scripts\seh.exe'
$project = 'work/hearing-family'
& $seh plan-deployment placement --project-root $project --workcopy flex-experiment --host-run flex-experiment
& $seh show-run placement --project-root $project
Get-Content "$project/runs/placement/inputs/deployment.json"
```

Review the proposed hosts, behavior IDs and capacity. For an authorized experiment use the [prepared runner](native-diagrams.md).

```powershell
& $seh run-workflow placement-trial --project-root $project --request "Evaluate Flex deployment" --workcopy flex-experiment --records runs/placement/inputs/evidence.json --proposal runs/placement/inputs/proposal.json --destination placement-trial --allow-draft --capella work/diagram-runner/capella/capellac.exe --open-session
& $seh show-run placement-trial --project-root $project
& $seh explore --project-root $project --workcopy placement-trial --deployment --native-report reports/native-validation/placement-trial/comparison.json --strict --output reports/placement-trial
```

The planner supports a single empty host with uniquely represented sibling behavior parts. It rejects missing or ambiguous ownership, duplicate placement, unknown or exceeded limits, and unrelated host receipts. Existing placements and concurrent deployments require separate engineering review. Use `seh restore-change placement-trial placement-recovery --project-root work/hearing-family` to recover the full checkpoint in a new workcopy.
