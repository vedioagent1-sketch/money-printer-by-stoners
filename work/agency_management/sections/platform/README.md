# Platform

Resolve local settings, models and executables.

- Inputs: Local request or stored preferences.
- Outputs: settings.json.
- Steps: use the existing entry points in `run.py`, then inspect the artifacts with the contract and gate.
- Failures: Missing prerequisites appear in the computer checks.
- May call: `sections.base`, `sections.common`. The entry-point wrapper may call `studio.config`.
