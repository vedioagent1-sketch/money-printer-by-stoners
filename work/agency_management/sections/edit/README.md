# Edit

Assemble verified shots, voice, music and captions into the export.

- Inputs: visuals.json, narration.wav.
- Outputs: storyboard.json, video.mp4, subtitles.srt.
- Steps: use the existing entry points in `run.py`, then inspect the artifacts with the contract and gate.
- Failures: An invalid export must be corrected or rendered again.
- May call: `sections.base`, `sections.common`, `sections.engine`. The entry-point wrapper may call `studio.stages_pro`.
