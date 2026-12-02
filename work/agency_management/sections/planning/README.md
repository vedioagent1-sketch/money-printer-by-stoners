# Planning

Translate the checked narration into a shot plan.

- Inputs: pro_job.json.
- Outputs: plan.json.
- Steps: use the existing entry points in `run.py`, then inspect the artifacts with the contract and gate.
- Failures: A shot plan needs one beat per spoken sentence.
- May call: `sections.base`, `sections.common`, `sections.engine`. The entry-point wrapper may call `studio.stages_pro`.
