from copy import deepcopy

import pytest
from PIL import ImageFont

from studio.scene91 import assets, episode, hybrid_director


@pytest.fixture
def excerpt():
    digest = "a" * 64
    original = {
        "id": "clip",
        "kind": "video",
        "source": {"url": "https://example.org/a.webm", "sha256": digest},
        "trim": {"start_s": 12, "frames": 60},
        "rights": {
            "basis": "cc-by-3.0-excerpt",
            "status": "cleared",
            "credit": "Studio",
            "evidence": "release",
            "license_url": "https://creativecommons.org/licenses/by/3.0/",
            "scope": "isolated-editorial-review",
            "source_audio": "excluded",
            "source_sha256": digest,
            "rights_holder": "Studio",
            "restrictions": "Private review",
            "permitted_edits": "Crop",
            "credit_treatment": "Onscreen",
            "permitted_source_seconds": [12, 14],
        },
    }
    return original


def test_exact_file_and_trim_rights(excerpt):
    original = excerpt
    assert assets.rights_problem(original) is None
    for field, value in [
        ("source_sha256", "b" * 64),
        ("source_audio", "included"),
        ("scope", "publish"),
        ("status", "unknown"),
    ]:
        record = deepcopy(original)
        record["rights"][field] = value
        assert assets.rights_problem(record)
    original["trim"]["frames"] = 61
    assert "trim" in assets.rights_problem(original)


def test_generated_plan_uses_only_locked_trim():
    try:
        font_path = ImageFont.truetype("DejaVuSans.ttf", 12).path
    except OSError:
        pytest.skip("DejaVu Sans unavailable")

    fixture_font = ImageFont.truetype(font_path, 32)
    assert hybrid_director._missing_glyph(fixture_font, "BRIDGE 3") is None
    assert (
        hybrid_director._missing_glyph(fixture_font, "BRIDGE \U0010fffe")
        == "\U0010fffe"
    )

    def scene(index, layers):
        return {
            "id": str(index),
            "intent": "Native scene to verify the generated plan",
            "span": [index * 10, index * 10 + 10],
            "layers": layers,
        }

    background = {
        "id": "bg",
        "type": "solid",
        "z": 0,
        "size": [1, 1],
        "color": "#11151C",
    }
    film = {"id": "movie", "type": "media", "asset": "clip", "z": 1, "size": [1, 0.7]}
    animated = {
        "id": "diagram",
        "type": "ellipse",
        "z": 1,
        "size": [0.2, 0.2],
        "color": "#FFFFFF",
        "position": [[10, [0.3, 0.5]], [19, [0.5, 0.5]]],
    }
    candidate = {
        "scenes": [
            scene(0, [background, film]),
            scene(1, [background, animated]),
            scene(2, [background, {**film, "asset": "clip-later"}]),
        ],
        "decisions": {str(i): "Visual rationale" for i in range(3)},
        "music": [{"from": 0, "to": 30, "chord": ["D3"], "bass": "Bb1"}],
        "mix": {},
    }

    def ask(prompt, **_):
        assert "Private review" in prompt
        if "PREVIOUS ANSWER" in prompt:
            assert "trim runs past the ingested footage" in prompt
            return candidate
        bad = deepcopy(candidate)
        bad["scenes"][0]["layers"][-1]["sourceStart"] = 1
        return bad

    plan = {
        "assets": [{"id": "clip"}, {"id": "clip-later"}, {"id": "font"}],
        "lines": [],
    }
    records = {
        "clip": {
            "kind": "video",
            "frames": 10,
            "sha256": "a" * 64,
            "rights": {
                "restrictions": "Private review",
                "credit": "Blender Foundation\nCC BY 3.0",
            },
        }
    }
    records["clip-later"] = {**records["clip"], "sha256": "b" * 64}
    records["font"] = {
        "kind": "font",
        "path": font_path,
        "sha256": "c" * 64,
        "rights": {},
    }
    timing = {"lines": [], "total_frames": 30}
    result = hybrid_director.direct(plan, timing, [], records, {}, {}, ask=ask)
    assert result["music"][0]["bass"] == "A#1"
    assert result["scenes"][1] == candidate["scenes"][1]
    compiled = episode.compile_scenes(result, timing, [], records)
    for index in (0, 2):
        layers = compiled[index]["layers"]
        assert layers[-1]["text"] == "Blender Foundation\nCC BY 3.0"
        assert layers[-1]["frames"] == compiled[index]["frames"]
        assert layers[-1]["depth"] == 0 and layers[-1]["z"] > layers[-2]["z"]

    new_scene = deepcopy(candidate["scenes"][1])
    new_scene["layers"][-1]["color"] = "#318DCF"

    def ask_revision(prompt, **_):
        assert "Change the colour of the diagram" in prompt
        if "PREVIOUS ANSWER" in prompt:
            assert "preserve the frame boundaries" in prompt
            return {"scenes": [new_scene], "decisions": {"1": "Increase contrast"}}
        return {
            "scenes": [{**new_scene, "span": [9, 20]}],
            "decisions": {"1": "Increase contrast"},
        }

    revised = hybrid_director.direct(
        plan,
        timing,
        [],
        records,
        {},
        {},
        ask=ask_revision,
        revision=(result, {"1": "Change the colour of the diagram"}, [("0", "2")]),
    )
    assert revised["scenes"][0] == result["scenes"][0]
    assert revised["scenes"][1] == new_scene
    assert revised["scenes"][2] == result["scenes"][2]
    assert revised["music"] == result["music"]

    records["clip"]["frames"] = 11
    overlay = {
        **film,
        "id": "continuation",
        "z": 2,
        "frames": [20, 21],
        "position": [["s", [0.5, 0.5]]],
    }
    updated = deepcopy(candidate["scenes"][2])
    updated["layers"].append(overlay)
    accepted = deepcopy(updated)
    accepted["layers"][-1]["sourceStart"] = 10

    def ask_continuation(prompt, **_):
        if "PREVIOUS ANSWER" in prompt:
            assert "rewinds or repeats clip after 0" in prompt
            return {
                "scenes": [accepted],
                "decisions": {"2": "Use the next licensed frame"},
            }
        return {"scenes": [updated], "decisions": {"2": "Replay earlier frame"}}

    continuation = hybrid_director.direct(
        plan,
        timing,
        [],
        records,
        {},
        {},
        ask=ask_continuation,
        revision=(result, {"2": "Continue the same exact footage"}, [("0", "2")]),
    )
    layer = next(
        l for l in continuation["scenes"][2]["layers"] if l["id"] == "continuation"
    )
    assert layer["sourceStart"] == 10 and layer["position"][0][0] == 20

    timed = {
        "lines": [
            {"id": "L1", "text": "Same bridge.", "start_frame": 0, "end_frame": 10}
        ],
        "total_frames": 30,
    }
    words = [
        {"word": "Same", "start": 0, "end": 0.1},
        {"word": "bridge.", "start": 0.12, "end": 0.25},
    ]
    captioned = episode.compile_scenes(
        {**result, "narration_caption_font": "font"}, timed, words, records
    )
    captions = [
        layer
        for scene in captioned
        for layer in scene["layers"]
        if layer["type"] == "captions"
    ]
    assert len(captions) == 1
    assert [w[0] for w in captions[0]["groups"][0]] == ["SAME", "BRIDGE."]

    adjust = {
        **result,
        "narration_caption_font": "font",
        "narration_caption_cues": {"0": [[["SAME", 0, 4], ["BRIDGE.", 4, 10]]]},
    }
    revised_captions = episode.compile_scenes(adjust, timed, words, records)
    layer = next(l for l in revised_captions[0]["layers"] if l["type"] == "captions")
    assert layer["groups"] == adjust["narration_caption_cues"]["0"]
    adjust["narration_caption_cues"]["0"] = []
    assert not any(
        l["type"] == "captions"
        for l in episode.compile_scenes(adjust, timed, words, records)[0]["layers"]
    )

    marker = {
        "id": "marker",
        "type": "ellipse",
        "z": 1,
        "size": [0.1, 0.1],
        "color": "#FFFFFF",
    }
    plate = {
        **film,
        "z": 2,
        "mask": {"rect": [[10, [0.2, 0.2, 0.5, 0.5]], [19, [0.1, 0.2, 0.5, 0.5]]]},
    }
    matte = {**candidate["scenes"][1], "layers": [background, marker, plate]}
    masked = hybrid_director.direct(
        plan,
        timing,
        [],
        records,
        {},
        {},
        ask=lambda *_a, **_k: {
            "scenes": [matte],
            "decisions": {"1": "Reveal the foreground plate"},
        },
        revision=(result, {"1": "Demonstrate a foreground matte"}, []),
    )
    assert masked["scenes"][1]["layers"][2]["mask"] == plate["mask"]


def test_phone_copy_uses_restricted_cool_profile_for_each_chunk(tmp_path, monkeypatch):
    import subprocess
    import tempfile
    from studio.scene91.profiles import RESTRICTED_COOL

    scratch = tmp_path / "scratch"
    scratch.mkdir()
    monkeypatch.setattr(tempfile, "mkdtemp", lambda **_: str(scratch))
    chunks = []

    def run_chunk(command, staging, *, profile):
        assert staging == scratch
        assert profile is RESTRICTED_COOL
        chunks.append(int(command[command.index("-frames:v") + 1]))

    def join(command, *, check):
        assert check
        assert command[-1] == str(tmp_path / "phone.mp4")
        assert command[command.index("-c") + 1] == "copy"
        assert (scratch / "parts.txt").read_text().splitlines()[1::2] == [
            "duration 0.100000",
            "duration 0.100000",
            "duration 0.033333",
        ]

    monkeypatch.setattr(assets, "_contained", run_chunk)
    monkeypatch.setattr(subprocess, "run", join)
    episode.phone_copy(tmp_path / "master.mp4", tmp_path / "phone.mp4", 7, chunk=3)
    assert chunks == [3, 3, 1]


def test_licensed_ingest_preserves_geometry_cadence_and_cool_profile(
    excerpt, tmp_path, monkeypatch
):
    from studio.scene91.profiles import RESTRICTED_COOL

    source = tmp_path / "source.webm"
    source.write_bytes(b"source fixture")
    digest = assets.sha256(source)
    rights = {**excerpt["rights"], "source_sha256": digest}
    source_info = {**excerpt["source"], "sha256": digest}

    def encode(command, staging, *, profile):
        assert profile is RESTRICTED_COOL
        assert command[command.index("-preset") + 1] == "ultrafast"
        assert command[command.index("-crf") + 1] == "14"
        assert command[command.index("-ss") + 1] == "12.000"
        assert command[command.index("-vf") + 1] == "fps=30"
        assert command[command.index("-frames:v") + 1] == "60"
        assert "-an" in command
        assert str(staging) in command[-1]
        from pathlib import Path

        Path(command[-1]).write_bytes(b"simulated encoder output")
        return {"elapsed_s": 1, "start_c": 50}

    monkeypatch.setattr(assets, "_contained", encode)
    monkeypatch.setattr(assets, "_probe", lambda _: (1920, 800, 60))
    result = assets.ingest_video(
        tmp_path / "assets", "clip", source, 12, 60, rights, source_info
    )
    assert result["frames"] == 60
    assert (result["width"], result["height"], result["fps"]) == (1920, 800, 30)
    assert assets.rights_problem(result) is None


def test_preview_delivery_requires_current_picture_review_that_can_reach_gate():
    digest = "c" * 64
    score = {
        "pass_mark": 85,
        "total_raw": 58,
        "judged_weight": 80,
        "serious_defects": [],
        "hard_failures": [],
        "below_minimum": [],
    }
    report = {"video_sha256": digest, "score": score}
    assert "78/100" in episode.preview_picture_problem(report, digest)
    assert "current preview" in episode.preview_picture_problem(report, "a" * 64)
    score["total_raw"] = 65
    assert episode.preview_picture_problem(report, digest) is None
    score["below_minimum"] = ["captions"]
    assert "mandatory" in episode.preview_picture_problem(report, digest)
    score["pass_mark"] = 70
    assert "85-point" in episode.preview_picture_problem(report, digest)
