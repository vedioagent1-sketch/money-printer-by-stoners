"""Phase 9.2 cinematic-v1: validation, rendering primitives, asset rights, compiler and soundtrack. Everything here is
small and in-memory (tiny canvases rendered at preview size for a handful of frames); real renders go through the
contained restricted path only."""
import copy
import json
from pathlib import Path

import numpy as np
import pytest
from PIL import Image

from studio.scene91 import assets, cinematic, episode, profiles
from studio.scene91.schema import CapabilityFailure, SceneFailure

FONT = next((p for p in (Path(__file__).resolve().parents[3] / 'comic_pipeline' / 'fonts' / 'Anton-Regular.ttf',
                         Path('/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf')) if p.is_file()), None)


@pytest.fixture
def store(tmp_path):
    """An asset store with a cleared still, a cleared font and an uncleared still."""
    s = tmp_path / 'assets'
    src = tmp_path / 'src.png'
    Image.new('RGB', (64, 48), (200, 80, 40)).save(src)
    ok = {'status': 'cleared', 'basis': 'original', 'credit': 'test', 'evidence': 'made in the test'}
    assets.ingest_image(s, 'still', src, ok, {'file': 'src.png'})
    if FONT:
        assets.register_font(s, 'font', FONT, {**ok, 'basis': 'font-licence'}, {'file': str(FONT)})
    return s


def scene(refs, **extra):
    base = {'schemaVersion': 2, 'sceneId': 'c1', 'profile': 'cinematic-v1', 'seed': 3, 'fps': [30, 1], 'canvas': [540, 960],
            'frames': [0, 6], 'intent': 'test', 'fallback': 'hold-job', 'rights': {'assets': refs},
            'layers': [{'id': 'bg', 'type': 'solid', 'z': 0, 'size': [1, 1], 'color': '#102030'}]}
    base.update(extra)
    return base


def ready(s):
    """Layers without an interval span the scene, as the compiler sets them."""
    for layer in s['layers']:
        layer.setdefault('frames', list(s['frames']))
    return s


def refs(store, *ids):
    return [{'id': i, 'sha256': json.loads((store / i / 'asset.json').read_text())['sha256']} for i in ids]


# ------------------------------------------------------------------------------------------------ validation
@pytest.mark.parametrize(('change', 'kind', 'feature'), [
    (lambda s: s['layers'][0].update(type='3d-mesh'), CapabilityFailure, '3d-mesh'),
    (lambda s: s['layers'][0].update(script='os.system'), CapabilityFailure, 'script'),
    (lambda s: s.update(frames=[0, 181]), SceneFailure, 'frames'),
    (lambda s: s.update(canvas=[1080, 1920]), CapabilityFailure, 'canvas'),
    (lambda s: s.update(window=[0, 9]), SceneFailure, 'window'),
    (lambda s: s.update(sound=[{'kind': 'library-track', 'frame': 0}]), CapabilityFailure, 'sound'),
    (lambda s: s['layers'][0].update(position=[[2, [0, 0]]]), SceneFailure, 'position'),
])
def test_invalid_scenes_fail_with_scene_layer_and_feature(change, kind, feature):
    s = ready(scene([]))
    change(s)
    with pytest.raises(kind) as e:
        cinematic.validate(s)
    assert e.value.feature == feature and e.value.scene == 'c1'


def test_media_must_reference_a_rights_listed_asset_with_the_same_digest(store):
    s = ready(scene(refs(store, 'still'), layers=[{'id': 'm', 'type': 'media', 'z': 0, 'asset': 'still', 'size': [1, 1]}]))
    recs = cinematic.load_assets(store, s['rights']['assets'])
    cinematic.validate(s, recs)
    bad = copy.deepcopy(s)
    bad['layers'][0]['asset'] = 'other'
    with pytest.raises(SceneFailure, match='rights-listed'):
        cinematic.validate(bad, recs)
    changed = copy.deepcopy(s)
    changed['rights']['assets'][0]['sha256'] = '0' * 64
    with pytest.raises(SceneFailure, match='missing or changed'):
        cinematic.validate(changed, recs)


# ------------------------------------------------------------------------------------------------ assets
def test_rights_are_checked_at_ingest_and_again_at_use(store, tmp_path):
    src = tmp_path / 'x.png'
    Image.new('RGB', (8, 8)).save(src)
    with pytest.raises(PermissionError, match='not cleared'):
        assets.ingest_image(store, 'pending', src, {'status': 'pending', 'basis': 'original', 'credit': 'c', 'evidence': 'e'}, {})
    with pytest.raises(PermissionError, match='not an allowed basis'):
        assets.ingest_image(store, 'scraped', src, {'status': 'cleared', 'basis': 'found-online', 'credit': 'c', 'evidence': 'e'}, {})
    assert not (store / 'pending').exists() and not (store / 'scraped').exists()
    r = refs(store, 'still')
    assert assets.verify(store, r)['still']['kind'] == 'image'
    rec = json.loads((store / 'still' / 'asset.json').read_text())
    (store / 'still' / rec['file']).write_bytes(b'tampered')
    with pytest.raises(PermissionError, match='do not match'):
        assets.verify(store, r)
    rec['rights']['status'] = 'revoked'
    (store / 'still' / 'asset.json').write_text(json.dumps(rec))
    with pytest.raises(PermissionError, match='revoked'):
        assets.verify(store, r)


# ------------------------------------------------------------------------------------------------ rendering
def render_frame(store, s, f=0):
    r = cinematic.Cinematic(ready(s), assets.verify(store, s['rights']['assets']))
    try:
        return np.asarray(r.frame(f, (540, 960)), np.int16)
    finally:
        r.close()


def test_contain_fit_and_black_key_leave_the_background_visible(store, tmp_path):
    src = tmp_path / 'planet.png'
    im = Image.new('RGB', (100, 100), (0, 0, 0))
    im.paste((220, 120, 60), (30, 30, 70, 70))
    im.save(src)
    assets.ingest_image(store, 'planet', src, {'status': 'cleared', 'basis': 'original', 'credit': 't', 'evidence': 'e'}, {})
    s = scene(refs(store, 'planet'))
    s['layers'].append({'id': 'p', 'type': 'media', 'z': 1, 'asset': 'planet', 'size': [1, 1], 'fit': 'contain', 'keyBlack': [.05, .15]})
    px = render_frame(store, s)
    near = lambda p, rgb: np.allclose(p, rgb, atol=1)                   # noqa: E731  (linear-light round trip)
    assert near(px[480, 270], (220, 120, 60))                          # the planet, centred (contain: 540x540 box)
    assert near(px[240, 270], (16, 32, 48))                            # its black surround keyed: background shows
    assert near(px[100, 270], (16, 32, 48))                            # contain: no stretch beyond the image


@pytest.mark.skipif(FONT is None, reason='needs a TrueType font')
def test_typewriter_reveal_shows_characters_progressively(store):
    s = scene(refs(store, 'font'), frames=[0, 10])
    s['layers'].append({'id': 't', 'type': 'text', 'z': 1, 'font': 'font', 'size': .05, 'color': '#FFFFFF', 'text': 'MARS MARS MARS',
                        'position': [[0, [.1, .4]]], 'reveal': [[0, 0.0], [9, 1.0]], 'easing': {'reveal': 'linear'}})
    lit = [int((render_frame(store, s, f) > 200).sum()) for f in (0, 4, 9)]
    assert lit[0] == 0 < lit[1] < lit[2]


def test_window_renders_only_its_segment_and_static_layers_are_cached(store):
    s = scene(refs(store, 'still'), frames=[0, 30], window=[10, 16])
    s['layers'].append({'id': 'm', 'type': 'media', 'z': 1, 'asset': 'still', 'size': [.5, .5], 'shadow': {'radius': 8, 'opacity': .6}})
    r = cinematic.Cinematic(ready(s), assets.verify(store, s['rights']['assets']))
    try:
        a = r.frame(10, (540, 960))
        b = r.frame(11, (540, 960))
        assert a.tobytes() == b.tobytes()                              # a static scene: identical frames
        assert any(k[0] == 'content' for k in r.rng_cache if isinstance(k, tuple)) and any(
            k[0] == 'shadow' for k in r.rng_cache if isinstance(k, tuple))
    finally:
        r.close()


# ------------------------------------------------------------------------------------------------ compiler
def timing_words():
    timing = {'total_frames': 60, 'lines': [{'id': 'L1', 'text': 'So he wrote: the Russians may go to Mars!', 'start_frame': 0, 'end_frame': 58}]}
    ws = ['So', 'he', 'wrote,', 'the', 'Russians', 'may', 'go', 'to', 'Mars.']
    words = [{'word': w, 'start': i * 6 / 30, 'end': (i * 6 + 5) / 30, 'p': .9} for i, w in enumerate(ws)]
    return timing, words


def test_anchors_resolve_words_lines_and_scene_edges():
    timing, words = timing_words()
    A = episode.Anchors(timing, words)
    assert A.frame('L1:Russians') == 24 and A.frame('L1:Mars.end') == 53 and A.frame('L1:Mars+2') == 50
    assert A.frame('e', [0, 60]) == 59 and A.frame('e', [0, 60], interval=True) == 60
    with pytest.raises(ValueError, match='not in the aligned narration'):
        A.frame('L1:Jupiter')


def test_typed_text_follows_the_spoken_words_and_clicks_once_per_character():
    timing, words = timing_words()
    A = episode.Anchors(timing, words)
    sounds = []
    layer = {'type': 'text', 'text': 'the Russians may go to Mars!', 'syncTo': 'L1'}
    out = episode._typed(layer, A, [0, 60], sounds)
    keys = out['reveal']
    assert keys[0] == [0, 0.0] and keys[-1][1] == 1.0
    assert all(a[0] < b[0] and a[1] <= b[1] for a, b in zip(keys, keys[1:]))
    assert sum(e['count'] for e in sounds) == sum(1 for c in layer['text'] if c != ' ')
    seg = episode._typed({'type': 'text', 'text': 'the Russians may go to Mars!', 'syncTo': 'L1', 'syncFrom': 2}, A, [36, 60], [])
    assert seg['reveal'][0] == [36, round(len('the Russians') / len(layer['text']), 4)]


def test_word_style_reveals_whole_words_on_their_spoken_frames_without_key_clicks():
    timing, words = timing_words()
    A = episode.Anchors(timing, words)
    sounds = []
    text = 'the Russians may go to Mars!'
    out = episode._typed({'type': 'text', 'text': text, 'syncTo': 'L1', 'syncStyle': 'words', 'syncFrom': 1}, A, [0, 60], sounds)
    assert not sounds and 'syncStyle' not in out
    after = [v for f, v in out['reveal'] if f == A.frame('L1:Russians') + 1]
    assert after == [round(len('the Russians') / len(text), 4)]          # "Russians" lands whole, one frame after onset


def test_captions_group_at_most_three_words_and_break_on_punctuation():
    timing, words = timing_words()
    A = episode.Anchors(timing, words)
    out = episode._captions({'type': 'captions', 'lines': ['L1']}, A, [0, 60])
    assert [len(g) for g in out['groups']] == [3, 3, 3] and out['groups'][0][-1][0] == 'WROTE,'
    assert all(g[-1][2] <= nxt[0][1] for g, nxt in zip(out['groups'], out['groups'][1:]))


# ------------------------------------------------------------------------------------------------ profile, sound
def test_restricted_cool_is_strictly_tighter_than_the_approved_profile():
    a, b = profiles.RESTRICTED, profiles.RESTRICTED_COOL
    assert b.budget.cpu_quota_percent < a.budget.cpu_quota_percent
    assert (b.budget.memory_max, b.budget.swap_max, b.budget.tasks_max, b.policy, b.cooldown_below, b.cooldown_hold,
            b.escalation_stop_c, b.exclusive) == (a.budget.memory_max, a.budget.swap_max, a.budget.tasks_max, a.policy,
                                                  a.cooldown_below, a.cooldown_hold, a.escalation_stop_c, a.exclusive)


def test_sound_events_land_on_their_frames():
    pytest.importorskip('scipy')
    from studio.scene91 import soundtrack
    fx = soundtrack.effects([{'frames': [0, 60], 'sound': [{'kind': 'beep', 'frame': 30, 'gain': 0}]}], soundtrack.SR * 2)
    onset = int(np.argmax(np.abs(fx) > 1e-3))
    assert abs(onset - soundtrack.SR) < soundtrack.SR // 200                   # within 5 ms of frame 30 (1.0 s)
    assert soundtrack.hz('A4') == 440.0 and round(soundtrack.hz('D2'), 2) == 73.42


# ------------------------------------------------------------------------------------------------ typography (round 3)
def ink_box(px, thr=200):
    ys, xs = np.nonzero((px > thr).all(axis=2))
    return xs.min(), ys.min(), xs.max(), ys.max()


@pytest.mark.skipif(FONT is None, reason='needs a TrueType font')
@pytest.mark.parametrize('size', [.062, .0613, .05, .042, .047])
def test_text_layout_is_identical_at_preview_and_delivery(store, size):
    """Round 3 defect D4: font px was rounded per resolution (.062 x 960 -> 60 px, x 1920 -> 119 px), so a title that
    wrapped at preview fit on one line at delivery and ran off the frame. Now the same spec gives the same lines and
    the same box (delivery = 2 x preview) at both sizes."""
    s = scene(refs(store, 'font'), frames=[0, 2])
    s['layers'].append({'id': 't', 'type': 'text', 'z': 1, 'font': 'font', 'size': size, 'color': '#FFFFFF',
                        'text': 'FIRST HUMAN IN ORBIT', 'maxWidth': .8, 'position': [[0, [.075, .2]]]})
    r = cinematic.Cinematic(ready(s), assets.verify(store, s['rights']['assets']))
    try:
        small = ink_box(np.asarray(r.frame(0, (540, 960)), np.int16))
        big = ink_box(np.asarray(r.frame(0, (1080, 1920)), np.int16))
    finally:
        r.close()
    assert all(abs(b / 2 - a) <= 2 for a, b in zip(small, big)), (small, big)


def layout_scene(store, layers, camera=None):
    s = scene(refs(store, 'font'), frames=[0, 30], layers=[{'id': 'bg', 'type': 'solid', 'z': 0, 'size': [1, 1], 'color': '#000000'}] + layers)
    if camera:
        s['camera'] = camera
    return ready(s)


@pytest.mark.skipif(FONT is None, reason='needs a TrueType font')
def test_title_pushed_past_the_edge_by_the_camera_is_rejected(store):
    """D4 as specified in round 3: x .075 + maxWidth .9 under a 1.05 camera push."""
    title = {'id': 'first', 'type': 'text', 'z': 1, 'font': 'font', 'size': .062, 'color': '#FFFFFF',
             'text': 'FIRST HUMAN IN ORBIT', 'maxWidth': .9, 'position': [[0, [.075, .19]]], 'depth': 1}
    recs = assets.verify(store, refs(store, 'font'))
    s = layout_scene(store, [title], camera={'zoom': [[0, 1.0], [29, 1.05]]})
    probs = cinematic.layout_problems(s, recs)
    assert any(lid == 'first' and feat in ('clipped', 'safe-area') for lid, feat, _ in probs), probs
    with pytest.raises(SceneFailure) as e:
        cinematic.validate(s, recs)
    assert e.value.layer == 'first'
    title.update(maxWidth=.7, size=.05)                                  # wraps inside the safe area: accepted
    assert cinematic.layout_problems(layout_scene(store, [title], camera={'zoom': [[0, 1.0], [29, 1.05]]}), recs) == []


@pytest.mark.skipif(FONT is None, reason='needs a TrueType font')
def test_second_phrase_landing_on_the_first_is_rejected(store):
    """D5 as in round 3: the first phrase wraps to one more line than planned and the second phrase, placed below the
    planned last line, lands on it."""
    q1 = {'id': 'quote1', 'type': 'text', 'z': 1, 'font': 'font', 'size': .042, 'color': '#FFFFFF',
          'text': '...by the time this mag goes on sale,', 'maxWidth': .5, 'position': [[0, [.1, .2]]]}
    q2 = {'id': 'quote2', 'type': 'text', 'z': 1, 'font': 'font', 'size': .042, 'color': '#FFFFFF',
          'text': 'the Russians may have already MADE a flight to Mars!', 'maxWidth': .7, 'position': [[0, [.1, .29]]]}
    recs = assets.verify(store, refs(store, 'font'))
    probs = cinematic.layout_problems(layout_scene(store, [q1, q2]), recs)
    assert ('quote1', 'overlap') in [(lid, feat) for lid, feat, _ in probs], probs
    lines = len(cinematic.text_layout(recs['font']['path'], q1['text'], .042, .5)['lines'])
    q2['position'] = [[0, [.1, .2 + .042 * 1.2 * lines + .02]]]            # placed from the measured layout: accepted
    assert cinematic.layout_problems(layout_scene(store, [q1, q2]), recs) == []


@pytest.mark.skipif(FONT is None, reason='needs a TrueType font')
def test_moving_entrances_are_not_judged_but_captions_must_stay_in_the_safe_area(store):
    recs = assets.verify(store, refs(store, 'font'))
    entering = {'id': 'e', 'type': 'text', 'z': 1, 'font': 'font', 'size': .04, 'color': '#FFFFFF', 'text': 'ENTERS',
                'position': [[0, [.1, 1.2]], [29, [.1, .3]]]}
    assert cinematic.layout_problems(layout_scene(store, [entering]), recs) == []
    caps = {'id': 'captions', 'type': 'captions', 'z': 2, 'font': 'font', 'size': .046, 'color': '#FFFFFF', 'highlight': '#FFB547',
            'groups': [[['THE', 0, 10], ['STARS', 10, 30]]], 'position': [[0, [.5, .885]]], 'anchor': [.5, .5]}
    assert ('captions', 'safe-area') in [(l, f) for l, f, _ in cinematic.layout_problems(layout_scene(store, [caps]), recs)]


# ------------------------------------------------------------------------------------------------ assembly timing
def test_concatenated_clips_keep_every_frame_on_the_frame_grid(tmp_path):
    """Round 3: stream-copy concatenation without clip durations put later frames a few ticks off n/30, and a seek on
    the master then lost a frame (phone copy 746/747). Clip durations in the listing keep a clean grid."""
    import shutil
    import subprocess
    if not shutil.which('ffmpeg'):
        pytest.skip('needs ffmpeg')
    clips = []
    for i, n in enumerate((7, 11, 6)):
        c = tmp_path / f'c{i}.mp4'
        subprocess.run(['ffmpeg', '-nostdin', '-v', 'error', '-f', 'lavfi', '-i', 'testsrc=size=64x64:rate=30', '-frames:v', str(n),
                        '-c:v', 'libx264', '-preset', 'veryfast', '-pix_fmt', 'yuv420p', str(c)], check=True)
        clips.append(c)
    listing = tmp_path / 'l.txt'
    listing.write_text(''.join(f"file '{c}'\nduration {episode._frame_count(c) / episode.FPS:.6f}\n" for c in clips))
    out = tmp_path / 'out.mp4'
    subprocess.run(['ffmpeg', '-nostdin', '-v', 'error', '-f', 'concat', '-safe', '0', '-i', str(listing), '-c', 'copy', str(out)], check=True)
    assert episode._frame_count(out) == 24 and episode.frame_grid_error(out) == 0


def test_synchronized_media_layers_share_decoder_without_sharing_other_offsets(monkeypatch):
    import io
    record = {'id': 'plate', 'kind': 'video', 'sha256': 'a' * 64,
              'path': '/plate.mp4', 'width': 2, 'height': 2, 'frames': 16}
    refs = [{'id': 'plate', 'sha256': record['sha256']}]
    base = {'id': 'plate', 'type': 'media', 'z': 0, 'asset': 'plate', 'size': [1, 1]}
    masked = {**base, 'id': 'mask', 'z': 2, 'frames': [1, 6], 'sourceStart': 1,
              'mask': {'rect': [[1, [0, 0, .5, 1]]]}}
    offset = {**base, 'id': 'offset', 'z': 3, 'sourceStart': 5}
    opened = []

    class Process:
        def __init__(self):
            self.stdout = io.BytesIO(bytes([1]) * 12 + bytes([2]) * 12)

        def kill(self):
            pass

        def wait(self):
            pass

    def open_decoder(*_args, **_kwargs):
        process = Process()
        opened.append(process)
        return process

    monkeypatch.setattr(cinematic.subprocess, 'Popen', open_decoder)
    renderer = cinematic.Cinematic(ready(scene(refs, layers=[base, masked, offset])), {'plate': record})
    try:
        assert renderer.media['plate'] is renderer.media['mask']
        assert renderer.media['offset'] is not renderer.media['plate']
        first = renderer.media['plate'].frame(0)
        assert renderer.media['plate'].frame(0) is first
        assert renderer.media['mask'].frame(1).getpixel((0, 0)) == (2, 2, 2)
        assert renderer.media['plate'].frame(1).getpixel((0, 0)) == (2, 2, 2)
        assert len(opened) == 1
    finally:
        renderer.close()
