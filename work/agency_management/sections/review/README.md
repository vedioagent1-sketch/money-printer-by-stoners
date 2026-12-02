# Review

Perform technical quality checks and review the exported pictures.

- Inputs: video.mp4, storyboard.json.
- Outputs: qc.json, review.json.
- Steps: use the existing entry points in `run.py`, then inspect the artifacts with the contract and gate.
- Failures: Serious visual problems can put the video on hold.
- May call: `sections.base`, `sections.common`, `sections.edit`, `sections.engine`, `sections.pictures`, `sections.platform`, `sections.voice` (listening record and open pronunciation items, Phase 8.7). The entry-point wrapper may call `studio.stages_pro`.
