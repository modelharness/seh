# Optional Example: In-Flight Entertainment (IFE)

The Eclipse Capella 7.1.0 In-Flight Entertainment (IFE) sample model (`EPL-2.0`, ~22 MB) is **not** tracked on the main branch to keep this repository lightweight and free of third-party binary fixtures.

## Fetch Locally on Demand

Extract and SHA-256-verify it directly from your local Capella 7.1.0 installation:

```powershell
.\.venv\Scripts\python.exe scripts/fetch_ife_example.py --from-capella C:\path\to\capella
```

Or pass a local `IFE_samplemodel.zip` archive (`--zip`) or official Eclipse download URL (`--url https://...`).

Once installed under `examples/ife/`, run any SEH command against it with `--project-root examples/ife`:

```powershell
.\.venv\Scripts\seh.exe inspect --project-root examples/ife
.\.venv\Scripts\seh.exe generate-icd --project-root examples/ife --output reports/ife-icd
```
