# Writing

Draft and validate the day’s scripts against the channel plan.

- Inputs: channel.json.
- Outputs: job.json.
- Steps: use the existing entry points in `run.py`, then inspect the artifacts with the contract and gate.
- Failures: A missing script is repaired before starting video work.
- May call: `sections.facts` (revalidate the fact evidence before exceptional sign-off), `sections.base`, `sections.common`, `sections.engine`, `sections.publish`, `sections.setup` (documentary_v2 profile snapshot). The entry-point wrapper may call `studio.stages`.
