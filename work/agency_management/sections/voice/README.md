# Voice

Produce the narration or use a supplied recording.

- Inputs: pro_job.json.
- Outputs: narration.wav.
- Steps: use the existing entry points in `run.py`, then inspect the artifacts with the contract and gate.
- Failures: An explicitly requested recording can put the video into waiting.
- May call: `sections.base`, `sections.common`, `sections.engine`, `sections.platform`. The entry-point wrapper may call `studio.stages`.
