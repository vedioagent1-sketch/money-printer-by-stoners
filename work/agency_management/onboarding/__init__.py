"""Niche-based onboarding: from "My niche is space history" to a reasoned production plan for *this* machine.

Modules, from the outside in:

* ``service``   - the use-cases (scan, plan, answer, recommend); the dashboard API and CLI call only these
* ``channel``   - one AI call drafts a channel plan; every field is validated before it is stored
* ``device``    - detects hardware, encoders, voices and tools (detection only: nothing is installed or benchmarked)
* ``catalog``   - the production formats and the four honest labels, backed by an evidence registry of real samples
* ``recommend`` - deterministic, explainable ranking (no invented view predictions)
* ``store``     - atomic, versioned JSON records
* ``models``    - the typed records shared by all of the above
"""
