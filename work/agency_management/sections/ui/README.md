# Ui

Serve the local dashboard and route requests to the factory.

- Inputs: Local request or stored preferences.
- Outputs: Dashboard responses.
- Steps: use the existing entry points in `run.py`, then inspect the artifacts with the contract and gate.
- Failures: A rejected request returns its HTTP status and reason.
- May call: `sections.writing` (read and authorize a held script review), `sections.base`, `sections.common`, `sections.setup` (preset catalogue and previews, Phase 8.10), `sections.edit` (only `run.refresh_media_probe`, for the owner's re-probe repair), `sections.platform` (the capability scanner, run when the owner asks), `sections.review` (documentary_v2 creative evidence, read-only), `sections.voice` (open pronunciation items for the listening review). The entry-point wrapper may call `dashboard`.

The HTTP entry point stays in dashboard.py. State, orders, onboarding, media and process inspection live in the named UI modules.

Dashboard V1 modules: `context.py` (the engine's effective configuration and data roots), `router.py` (route table),
`security.py` (owner session, Origin/CSRF), `http.py` (JSON envelope), `commands.py` (replay of repeated commands),
`releases.py` (release center), `quality_center.py` (evidence, gate history, repairs), `audit.py` (owner action
journal), `capabilities_center.py` (stored scans, benchmark operation, hardware, catalog), `engine_center.py` (engine
state, start / pause / resume, redacted configuration, history). Decisions and repairs only call engine operations (`studio.preflight`, `studio.release`, `studio.runner`).
