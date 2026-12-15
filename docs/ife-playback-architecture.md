# Passenger VOD feedback and recovery

This historical experiment added six editable diagrams to the [optional IFE sample](../examples/ife/README.md). The run records and generated reports referenced below were local to the original project. See the [diagram guide](native-diagrams.md) for the automation workflow.

## Review the two directions

In **Interfaces**, search for *Movie progress and recovery options*. Expand **Exchange realizations** and follow the links downward to the seat terminal. Use *Passenger playback recovery choice* for the return direction. The links come from native exchange UUIDs. Each direction has three adjacent-layer realizations.

| Layer | Passenger feedback | Return path |
|---|---|---|
| OA | The aircraft service explains playback and interruptions to the passenger. | The passenger assesses progress and chooses whether to wait, retry or leave. |
| SA | The IFE provides accessible status and feasible recovery actions. | The existing passenger command function sends a retry or return selection to the movie controls. |
| LA | Core interactions correlate actual media progress, command disposition and availability. The passenger interface presents the result. | Input capture acknowledges locally, routes the recovery request and can return to the catalogue. |
| PA | The PVDU core on the processor tracks session state. PVDU Screen SW exposes visual and nonvisual feedback. | Remote Control SW routes the selection. Separate frame and buffer observations avoid treating an accepted request as successful playback. |

The original controls, display functions, functional chains and allocations remain in place. The OA activity Watch Movie also has a shared-screen branch. The passenger-selected VOD scope does not imply changes to imposed content. The new sibling functions avoid decomposing the already allocated controls. The earlier placement alternatives remain in the draft history. Review DEC-VOD-LA and DEC-VOD-PA in the linked evidence for the experimental choices.

## Saved checks

The table uses full Sirius sessions and Capella 7.1.0 native validation. Every comparison ran against a complete checkpoint using fresh project and workspace copies. No disabled constraint was detected in these five comparisons. The initial OA run remains recorded as incomplete. Its headless validation disabled I_47 and reported 112 hyperlink errors on both sides. Opening the session resolved those findings on the unchanged reference and unchanged OA workcopy. The OA recheck reused the exact application receipt.

| Stage and application | Added semantic elements | Errors before → after | Warnings before → after | Native findings |
|---|---:|---:|---:|---|
| OA | 6 | 0 → 0 | 800 → 804 | `native-validation/vod-oa-recheck/summary.md` |
| SA | 22 | 0 → 0 | 804 → 820 | `native-validation/vod-sa/summary.md` |
| LA | 48 | 0 → 0 | 820 → 837 | `native-validation/vod-la/summary.md` |
| PA | 63 | 0 → 0 | 837 → 829 | `native-validation/vod-pa/summary.md` |
| Direct buffer realization | 1 | 0 → 0 | 829 → 827 | `native-validation/vod-final/summary.md` |

The last change links the buffer leaf to logical seat playback in addition to its containing group's existing link. This resolves two TC_DF_14 occurrences. The final net comparison counts 799 unchanged warnings, 28 added and one cleared compared with the original. It compares saved HTML. Use the five revision-bound comparisons above for audit.

- **TC_DF_10, 20 added.** The ten new PA exchanges have 20 ports. The native rule requests downstream port realization even at PA. Review treatment of terminal ports with the modelling lead. No lower functional layer or artificial links were added.
- **TJ_G_04, eight added.** Three existing play, pause and stop selections and five feedback or recovery exchanges need review against earlier-layer interactions. The five cover command disposition, internal state, local acknowledgement, recovery dispatch and catalogue return. Review whether other operational interactions are needed or these flows are internal design detail. No findings were suppressed.

## Evidence and remaining checks

All three draft requirements have complete candidate function paths. All new OA, SA and LA exchanges have an explicit downstream realization. These paths do not prove timing, usability or behavior. The verification plan has twelve unexecuted criteria. The historical test procedure defines the 100 ms, 1 s and 10 s observations. Confirm terminal profiles, priority interruption behavior, failure classification and the nonvisual output mechanism with a representative passenger setup.

- Change-to-requirement trace and exchange and port identifiers
- Draft SSS and draft SSDD with the feedback function trace. The report copy resolves SRC-OPTIONS to a frozen local excerpt. Its evidence digest therefore differs from the explorer. Use the diagram workcopy explorer plan to record tests. Native comparisons are separate from the specification generator.
- Integrity checks and automated tests

No baseline promotion or review event was performed. For recovery use `seh restore-change vod-final NEW_NAME` to restore the PA checkpoint to a new workcopy. Each earlier application has its own checkpoint. The supplied reference remains unchanged.
