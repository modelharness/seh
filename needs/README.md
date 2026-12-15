# Stakeholder evidence

The starter [evidence records](generic-system.json) include three sources, needs and requirements. Trace each requirement through explicit model UUIDs and inspect the [draft change](../proposals/generic-system-proposal.json) for `REQ-001`.

From the repository root with the environment activated, run

```sh
seh validate-records --records needs/generic-system.json --proposal proposals/generic-system-proposal.json
```

Use a new file for your own statements and capture the original wording and source. See the [evidence guide](../docs/evidence-and-proposals.md) and [workflow](../workflows/needs-to-architecture.md).
