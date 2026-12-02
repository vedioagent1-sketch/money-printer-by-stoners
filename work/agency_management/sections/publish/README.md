# Publish

Prepare metadata and track releases after the owner permits publishing.

- Inputs: video.mp4, qc.json.
- Outputs: upload.json, published.json, release.json.
- Steps: use the existing entry points in `run.py`, then inspect the artifacts with the contract and gate.
- Failures: An unresolved release or missing approval blocks posting.
- May call: `sections.base`, `sections.common`, `sections.engine`, `sections.writing` (only `editorial_v2.diagnostic_problem`: a diagnostic render is never packaged). The entry-point wrapper may call `studio.stages`.
