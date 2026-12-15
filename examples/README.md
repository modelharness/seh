# Optional SEH Examples

SEH ships by default **only** with the minimal, domain-agnostic **`Generic System`** starter project under `model/Generic System/` (3 elements per view across OA/SA/LA/PA + 8 native Capella 7.1.0 diagrams, 0 native errors).

No third-party or domain-specific example models (such as Eclipse's IFE sample or the Hearing Aid demo) are tracked on `main`, keeping the repository lightweight and cleanly licensed.

- **[In-Flight Entertainment (IFE)](ife/README.md)** — Optional on-demand fetch via `python scripts/fetch_ife_example.py --from-capella /path/to/capella` (extracts and SHA-256-verifies Eclipse Capella 7.1.0's official EPL-2.0 IFE sample locally into Git-ignored `examples/ife/`).
- Put any local experimental runs under `work/examples/` so your normal `work/` directory stays clean.
