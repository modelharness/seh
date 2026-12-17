# Bounded architecture edits

Extended 2026-10-23 using the existing py-capellambse 0.8.1 installation. Operations infer their layer from the referenced parent IDs:

| Operation | OA | SA | LA | PA |
|---|---|---|---|---|
| `add_function` | Child operational activity | Child system function | Child logical function | Child physical function |
| `add_component` | Entity/actor | System component/actor | Logical component/actor | Physical component/actor (`BEHAVIOR`/`NODE`) |
| `allocate_function` | Entity to leaf activity | Component to leaf function | Component to leaf function | `BEHAVIOR` component to leaf function |
| `add_exchange` | Direct activity interaction | Function ports and exchange | Function ports and exchange | Function ports and exchange |
| `add_exchange_item` | ExchangeItem & link | ExchangeItem & link | ExchangeItem & link | ExchangeItem & link |
| `add_realization` | *(Realized target)* | SA -> OA function | LA -> SA function | PA -> LA function & component |
| `deploy_component` / `move_deployment` | — | — | — | Deploy/relocate `BEHAVIOR` on `NODE` |
| `add_physical_link` | — | — | — | PhysicalLink + 2 PhysicalPorts between `NODE`s |
| `rename_function` / `split_leaf` | Rename only | Rename or 2-child leaf split | Rename or 2-child leaf split | Rename or 2-child `BEHAVIOR` leaf split |

Component parents may be components/entities or their layer's component/entity package. `is_actor` is an optional boolean. PA component creation requires explicit `nature`: `BEHAVIOR` or `NODE`. NODE components cannot receive function allocations. PA children use `owned_components`; OA allocations use entity `activities`. The installed library's PA child-function accessor has an incorrect component declaration, so SEH uses the library's base function containment descriptor with an explicit PhysicalFunction type. No native XML patching or global library monkeypatch is used.

Allocations must remain within one architecture and cannot reassign allocated functions. Exchanges must connect leaf descendants of their owning function/activity in one layer; self exchanges are rejected. OA endpoints are activities directly, while SA/LA/PA use ports. Existing logical proposals remain supported.

See [physical deployment](physical-deployment.md) for placement and [native diagrams](native-diagrams.md) for the separate Sirius workflow.

## Generic System example

From the repository root with the environment activated, validate the proposal for `REQ-001` and apply it to a fresh candidate.

```sh
seh validate-records --records needs/generic-system.json --proposal proposals/generic-system-proposal.json
seh run-workflow logical-trial --request "Evaluate Logical Function 4" --records needs/generic-system.json --proposal proposals/generic-system-proposal.json --destination logical-trial --allow-draft
seh show-run logical-trial
```

`--allow-draft` explicitly selects an experimental output, not an accepted baseline. Source files are copied and never written. `--workcopy NAME` selects the current saved state of an existing workcopy, including manual edits, instead of the reference. The proposal must match that exact state and its evidence.

A successful output contains `project/`, a complete pre-change `checkpoint/`, model snapshots/state, frozen `proposal.json` and `evidence.json`, `application.json` (outcomes, IDs, proposed trace links, file/model differences and checks), and a proposal application history.

Inspect `work/logical-trial/project/Generic System.aird` in a separate Capella workspace. Review Logical Function 4 under Logical Architecture and check its allocation, exchanges and native findings.

## Recovery and retries

```sh
seh restore-change logical-trial logical-restored
```

Recovery creates a new project from the verified pre-change checkpoint. It never overwrites an existing directory. An exact apply retry to an unchanged destination returns `already_applied`; conflicting content or edited destinations are rejected. Reapplying a proposal ID in a source's application history is rejected. New proposals against the changed source must use new IDs and current hashes.

## Multi-operation proposals
Operations run in listed order. Refer to a newly created object with `@OP-ID`. Existing targets must appear in `affected_ids` and have explicit requirement-to-model links in evidence. Forward references and unknown fields/actions fail validation. `proposal.schema.json` defines each operation's fields.

The entire proposal runs in a temporary staging bundle. Any operation, save, reload, or preservation failure prevents publication. Only complete outputs are renamed into the destination. All existing model records must retain their attributes, references, text, parent and relative sibling order. Positional offsets due solely to inserting children are allowed and reported. AIRD, AFM, images and other non-semantic resources must remain byte-identical.

## Limits
This is bounded experimental modeling. Semantic equivalence, native validation, full Arcadia allocation rules, model licensing, and human engineering acceptance are separate checks. Candidate trace links do not claim requirement satisfaction. `apply-change` does not mutate AIRD files (editable diagram creation/extension runs through the separate [native diagrams](native-diagrams.md) `seh plan-diagrams` workflow). Save manual edits before using them as source context. Full conflict/concurrency control and accepted baseline adoption remain later work.

## Verification on 2026-10-23
All 40 tests pass. New integration tests cover real IFE function/component/exchange/allocation persistence, exact retry and conflicting retry handling, stale input, complete checkpoint restoration, late verification failure with no published partial output, duplicate rejection, and preservation of a deliberate model-description edit. The eight reference file hashes still match. CLI retry returns `already_applied`; pip check reports no broken requirements.

Generated playback function UUID: `46f9fcdc-8f52-57af-81d5-81cae6342a0d`. Result: `work/ife-m4-feedback/project/`. Evidence: `reports/m4-application.json` and `reports/m4-retry.json`. Native validation has not been run.


## OA/SA/PA extension verification (2026-10-23)

Nine integration change tests and all 51 unit tests passed in an isolated checkout. Layer cases cover typed activity/function creation, actors/components, allocations, exchanges, reload, idempotent retry, manual-documentation preservation, duplicate rejection and invalid references without partial publication. Unit cases reject cross-layer allocation/exchange and invalid or missing PA nature. A successful CLI `run-workflow` additionally applied 18 synthetic OA/SA/PA operations including nested components and a PA NODE.

Evidence: `reports/layer-extension-validation.json` and `work/layer-validation-checkout/runs/layers-cli/explanation.md`. The working-tree IFE AIRD currently differs from its original manifest; the initial integration run correctly failed that integrity gate. Verification used the Git-index model resources, whose hashes match the original manifest, in a separate checkout. No reference hashes were refreshed to conceal that mismatch.

Native validation, opening the new outputs in Capella and graphical review remain not run. These checks establish bounded Python persistence and preservation only. Use saved, closed source projects and the existing `run-workflow ... --workcopy NAME --destination NEW_NAME --allow-draft` flow for new layer proposals. Existing unmodified destinations remain idempotent; new proposals still require current base/evidence digests and explicit target links.


## Native PA-to-LA realizations (2026-10-26)

`add_realization` creates native FunctionRealization or ComponentRealization records, inferred from the endpoints. For functions, supported realizing/realized pairs are SA SystemFunction -> OA OperationalActivity, LA LogicalFunction -> SA SystemFunction, and PA PhysicalFunction -> LA LogicalFunction. For components, PA PhysicalComponent -> LA LogicalComponent remains supported; OA/SA/LA component realization creation is outside the current operation. Endpoints must belong to the same SystemEngineering; component actor roles must agree. Existing targets need explicit evidence links and inclusion in affected_ids, as with other operations. Newly created endpoints can use earlier `@OP-ID` references.

Example operation (replace placeholders with inspected UUIDs):

```json
{"id":"OP-REAL-001","action":"add_realization","realizing_id":"PA_FUNCTION_UUID","realized_id":"LA_FUNCTION_UUID"}
```

Creation uses the library's function_realizations/component_realizations containment APIs with explicit source, target and stable UUID. Reload checks verify the native relation's parent/source/target and the realized-functions/components accessor. Duplicate native pairs are rejected; exact proposal retries to an unchanged destination retain the existing idempotent application behavior. Wrong direction, mismatched endpoint kinds, invalid references and cross-SystemEngineering records are unsupported.

56 unit tests and the focused native-realization integration test passed. The integration test used the retained isolated checkout with original manifest-matching IFE resources, and covered save/reload, manual-edit preservation, idempotent retry, duplicate, invalid-reference and reverse-direction rejection without partial publication. Native Capella validation remains not run. Specification relation tables now include FunctionRealization and ComponentRealization records.


## OA/SA and SA/LA candidate function mappings (2026-10-26)

The same `add_realization` operation now accepts the adjacent SA-to-OA and LA-to-SA function endpoint pairs described above. Human-readable OA-to-SA and SA-to-LA mapping progression therefore corresponds to native references from the later realizing layer back to the earlier realized layer. Skipped layers, reverse directions and mismatched kinds are rejected. No engineering acceptance is inferred from creating a native record.

All 61 unit tests and three native-realization integration cases passed. The focused cases verify typed endpoint reload, direction, duplicate rejection/idempotent retry, saved-edit preservation and no publication of rejected proposals. Integration cases used isolated checkouts with manifest-matching fixture resources. Native Capella validation remains a separate step.
