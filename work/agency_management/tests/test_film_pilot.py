def test_film_pilot_refuses_postable_job(tmp_path):
    import json
    import pytest
    from onboarding.film_pilot import build

    job = tmp_path / "job.json"
    job.write_text(json.dumps({"pilot": True, "post": True}))
    with pytest.raises(ValueError, match="create-only"):
        build(job)
    assert not (tmp_path / "state.json").exists()


def test_setup_dispatches_film_pilot_to_local_review(tmp_path, monkeypatch):
    import json
    from types import SimpleNamespace
    from onboarding import pilot

    calls = []
    monkeypatch.setattr(pilot.subprocess, "run", lambda args, **kw: calls.append(args) or SimpleNamespace(returncode=0))
    job = tmp_path / "job.json"
    job.write_text(json.dumps({"pilot": True, "post": False, "pitch": {"format_id": "film_commentary"}}))
    assert pilot.render(job, tmp_path / "render.log") == 0
    assert calls[0][-3:] == ["-m", "onboarding.film_pilot", str(job)]

def test_health_probe_imports_actual_watermarker():
    from onboarding.device import runtime_check
    def probe(cmd, timeout):
        assert "import PerthImplicitWatermarker" in cmd[-1]
        return "ModuleNotFoundError: No module named pkg_resources"
    assert runtime_check(None, probe).ok is False

def test_render_retry_needs_all_checked_inputs(tmp_path):
    from onboarding.film_pilot import render_inputs_ready
    (tmp_path / "pilot.json").write_text('{"ok":false}')
    (tmp_path / "reports").mkdir()
    (tmp_path / "reports/render.make.log").write_text("[exit 1]")
    assert not render_inputs_ready(tmp_path)
    for name in ("pro_job.json", "factcheck.json", "plan.json", "narration.wav", "visuals.json", "matchcheck.json", "opening.json"):
        (tmp_path / name).write_bytes(b"completed")
    assert render_inputs_ready(tmp_path)
    (tmp_path / "video.mp4").write_bytes(b"existing export")
    assert not render_inputs_ready(tmp_path)
