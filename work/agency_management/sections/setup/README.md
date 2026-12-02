# Setup

Save the owner’s channel plan and test video choices.

- Inputs: Local request or stored preferences.
- Outputs: channel.json, answers.json, test_video.json.
- Steps: use the existing entry points in `run.py`, then inspect the artifacts with the contract and gate.
- Failures: The owner reviews a passing test before enabling publishing.
- May call: `sections.base`, `sections.common`. The entry-point wrapper may call `onboarding.quickstart`, `sections.pictures` (profile snapshot: topic and source policy, Phase 8)
