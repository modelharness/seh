# Keep one Capella project

Connect SEH to an existing workspace once. Save and close Capella before connecting, capturing or installing. The workspace project must have the configured name and match the selected SEH workcopy except for saved AIRD edits. Keep the workspace outside the SEH repository.

```powershell
seh connect-model --project-root work/my-project --workcopy candidate --project "C:\path\to\capella-workspace\My System"
seh model-status --project-root work/my-project
seh inspect --project-root work/my-project
```

The local file `config/working-model.json` stores the workspace path and the full project revision. Keep it local. The reference seed remains available for reproducibility. Inspection, exploration and planning default to the connected revision. Use `--workcopy current` where a workcopy is required. Explicit snapshot names still select historical versions.

1. Edit in the same Capella project. After a manual save, close Capella and use `seh capture-model --project-root work/my-project` to preserve the saved files, trace records and application history. Replan from this revision. Removed or retyped semantic IDs and project file changes outside the AIRD and semantic model require reconciliation.
2. Follow the normal proposal and review workflow. For a requested update, use `run-workflow` with the proposal, evidence, `--capella`, `--open-session` and `--update-current`. The run ID defaults to the internal destination name. Alternatively install a previously validated run with `seh update-model RUN_ID --project-root work/my-project`.
3. Reopen the same workspace. The project name and location stay fixed. An update does not record engineering acceptance.

SEH retains the previous complete snapshot under `work/`. It checks the workspace lock, source revision, application receipt, evidence IDs and native comparison before atomically syncing changed model resources (supporting multi-fragment `.capella`, `.capellafragment`, `.aird`, `.airdfragment`, and `.afm` files with automatic rollback if final verification fails). After an interruption, use `model-status` to compare the saved project with the last snapshot before proceeding. Avoid editing the same project through another workspace.
