"""Phase 8.10 style treatments and sound: the hybrid presents each shot in the style that suits it, frames keep the
video size, nothing changes for videos without a saved choice."""
import numpy as np
import pytest
from PIL import Image, ImageDraw

from sections.setup import presets
from studio.pro import sound_v2, style_v2

W, H, FPS = 270, 480, 10
BEATS = [{'id': 'b01', 'purpose': 'hook'}, {'id': 'b02', 'purpose': 'complication'}, {'id': 'b03', 'purpose': 'mechanism'}]
SHOTS = [{'shot_id': 'b01-s01', 'beat_id': 'b01', 'purpose': 'establish', 'kind': 'still', 'start_frame': 0, 'end_frame': 20,
          'credit': 'NASA'},
         {'shot_id': 'b02-s01', 'beat_id': 'b02', 'purpose': 'evidence', 'kind': 'still', 'start_frame': 20, 'end_frame': 40,
          'credit': 'NASA', 'asset_sha256': 'x'},
         {'shot_id': 'b03-s01', 'beat_id': 'b03', 'purpose': 'explain', 'kind': 'clip', 'start_frame': 40, 'end_frame': 60}]


def look(weights=None):
    c = presets.resolve({'voice': 'kokoro_michael', 'styles': weights or {'cinematic': .5, 'investigative': .5}})
    return style_v2.Look(c, BEATS, W, H)


def test_hybrid_picks_per_shot_and_records_the_choice():
    lk = look()
    assert [lk.style_of(s) for s in SHOTS] == ['cinematic', 'investigative', 'investigative']
    assert set(lk.choice) == {'b01-s01', 'b02-s01', 'b03-s01'}
    assert all(look({'cinematic': 1.0}).style_of(s) == 'cinematic' for s in SHOTS)


def test_every_treatment_keeps_the_frame_size():
    lk = look()
    art = Image.new('RGB', (400, 300), (120, 90, 60))
    for shot in SHOTS[:2]:
        frames = list(lk.still_frames(shot, art, 5, FPS, impact=True))
        assert len(frames) == 5 and all(f.size == (W, H) for f in frames)
        assert lk.finish(frames[0], shot, 0).size == (W, H)
    for t in ('cinematic', 'investigative', 'explainer'):
        lk2 = look({t: 1.0})
        assert lk2.clip_frame(SHOTS[2], Image.new('RGB', (720, 486), (50, 60, 70)), 1.0).size == (W, H)
    assert lk.exhibit(SHOTS[1]) == 'EXHIBIT A' and lk.exhibit(SHOTS[1]) == 'EXHIBIT A'


def test_titles_and_captions_draw_without_error():
    lk = look()
    over = Image.new('RGBA', (W, H), (0, 0, 0, 0))
    d = ImageDraw.Draw(over)
    for t in (0.0, .2, 1.0):
        lk.title(d, 'APRIL 1970: AN OXYGEN TANK EXPLODED', t, SHOTS[0])
        lk.title(d, 'CASE: APOLLO 13', t, SHOTS[1])
    lk.caption(d, ['THE AIR ITSELF'], 24, .76, 1.0, [{'text': 'air', 'start': .9, 'end': 1.2}])
    assert over.getbbox() is not None


def test_impact_only_on_a_story_turn_in_cinematic_shots():
    lk = look({'cinematic': 1.0})
    assert not style_v2.is_impact(lk, SHOTS[0]) and style_v2.is_impact(lk, SHOTS[1])
    assert not style_v2.is_impact(look({'investigative': 1.0}), SHOTS[1])


def test_sound_track_has_bed_and_effects_on_the_timeline():
    lk = look()
    x = sound_v2.track(lk, SHOTS, FPS, 6.0)
    assert x.dtype == np.float32 and len(x) == 6 * sound_v2.SR and np.abs(x).max() > .05
    names = [n for n, _ in sound_v2.events(lk, SHOTS, FPS)]
    assert 'heartbeat' in names and any(n.startswith('whoosh') for n in names)
    assert all(callable(sound_v2.EFFECTS[n]) for n in names)


@pytest.mark.parametrize('weight', [.25, .5, .75])
def test_hybrid_duration_budget_with_uneven_shots(weight):
    lk = look({'cinematic': weight, 'investigative': 1 - weight})
    lengths = [108, 85, 78, 77, 60, 52, 45, 42, 30, 23]
    start = 0
    shots = []
    for i, length in enumerate(lengths):
        shots.append({'shot_id': str(i), 'beat_id': 'b01', 'purpose': 'establish',
                      'start_frame': start, 'end_frame': start + length})
        start += length
    lk.plan_styles(shots)
    actual = sum(length for shot, length in zip(shots, lengths) if lk.style_of(shot) == 'cinematic')
    assert abs(actual - weight * sum(lengths)) <= min(lengths)
    assert set(lk.choice.values()) == {'cinematic', 'investigative'}

def test_investigative_caption_wrap_uses_drawn_typography():
    from sections.edit import captions_v2
    from studio.pro.render_v2 import caption_font

    lk = look({'investigative': 1})
    overlay = Image.new('RGBA', (W, H))
    draw = ImageDraw.Draw(overlay)
    f = caption_font(H, .041, lk.caption_typeface)
    text = 'AND THE CREW BUILT IT'
    max_width = W * .80
    lines = captions_v2.layout(text, lambda line: lk.caption_width(draw, line, f.size), max_width)
    assert lines and len(lines) == 2 and ' '.join(lines) == text
    lk.caption(draw, lines, f.size, .78, 0, [])
    left, _, right, _ = overlay.getbbox()
    assert left > 0 and right < W
