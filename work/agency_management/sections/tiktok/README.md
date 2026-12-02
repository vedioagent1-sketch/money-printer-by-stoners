# Tiktok

Prepare a platform copy and track its scheduling.

- Inputs: video.mp4.
- Outputs: tiktok.json.
- Steps: use the existing entry points in `run.py`, then inspect the artifacts with the contract and gate.
- Failures: Scheduling waits until the phone and publishing permission are available.
- May call: `sections.base`, `sections.common`, `sections.engine`, `sections.writing` (editorial rubric and lock, Phase 8.6), `sections.voice` (lexicon names). The entry-point wrapper may call `studio.stages`.
