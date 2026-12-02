# Engine

Run, retry and record work according to the declared pipeline.

- Inputs: job.json.
- Outputs: state.json.
- Steps: use the existing entry points in `run.py`, then inspect the artifacts with the contract and gate.
- Failures: A failed stage records its reason and controls whether the pipeline goes on.
- May call: `sections.base`, `sections.common`, `sections.platform`. The entry-point wrapper may call `studio.runner`.
