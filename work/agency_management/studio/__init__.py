"""The studio: the factory rebuilt as a declared pipeline (ideas from napstar-420's video-studio, in our Python).

Every video folder holds its own state.json. pipeline.json declares the stages. One run_stage() runs, checks,
retries (passing the last error back in) and records every stage. "Waiting for a resource" (phone, browser, CPU,
usage limit) is never a failure. The old modules (make_video, youtube_upload, tiktok_de, tiktok_schedule,
daily_writer, factory) are imported and reused through legacy.py; nothing is copied.

    python -m studio status
    python -m studio run [--once] [--config studio/shadow.json]
    python -m studio retry <video>
    python -m studio order "<topic>" [N] [--no-post]
    python -m studio clean [--yes]
    python -m studio migrate [--write]
"""
