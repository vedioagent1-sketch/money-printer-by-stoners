# Pictures

Gather, match and check the opening and sentence-level pictures.

- Inputs: plan.json.
- Outputs: visuals.json, matchcheck.json, opening.json, banned.json.
- Steps: use the existing entry points in `run.py`, then inspect the artifacts with the contract and gate.
- Failures: A rejected picture can be replaced or represented by a declared card.
- May call: `sections.base`, `sections.common`, `sections.engine`, `sections.platform`. The entry-point wrapper may call `studio.stages_pro`.
