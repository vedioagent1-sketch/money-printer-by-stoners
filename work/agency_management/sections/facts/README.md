# Facts

Check claims and apply corrections to the narration.

- Inputs: job.json.
- Outputs: factcheck.json, pro_job.json.
- Steps: use the existing entry points in `run.py`, then inspect the artifacts with the contract and gate.
- Failures: Unsupported claims are corrected in the checked job.
- May call: `sections.base`, `sections.common`, `sections.engine`. The entry-point wrapper may call `studio.stages_pro`.
