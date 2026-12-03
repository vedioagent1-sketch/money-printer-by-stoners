"""Owner, 22 Nov: every platform switched on/off for making and for posting, and each copy is either the same video,
the same words with different pictures, or another language."""
import datetime as dt
import json

import pytest

from studio import platforms, stages, stages_pro
from studio.resources import Wait
from studio.state import create, write_json
from tests.conftest import add_job, fake_pipes, state

COPY = [{'id': 'adopt', 'step': 'tests.fakes:step', 'retries': 0, 'timeout_min': 1}]


def pipes():
    return fake_pipes(tiktok_same=COPY, tiktok_visuals=COPY)


def copies(r):
    return sorted(v.dir.name for v in r.discover() if v.load().get('kind') == 'tiktok')


# ---------------- settings ----------------
def test_no_settings_file_means_the_behaviour_before_this_feature(studio):
    cfg, _ = studio()
    p = platforms.load(cfg)
    assert {k: p['youtube'][k] for k in ('make', 'post')} == {'make': True, 'post': True}
    assert {k: p['tiktok'][k] for k in ('make', 'post', 'copy', 'lang')} == {'make': True, 'post': True, 'copy': 'language', 'lang': 'de'}
    assert platforms.summary(cfg) == ('YouTube make+post, posts 5 Shorts + 1 long/day; '
                                      'TikTok make+post (language de), posts 3/day')


@pytest.mark.parametrize('bad, why', [
    ({'tiktok': {'copy': 'remix'}}, 'copy must be one of'),
    ({'tiktok': {'copy': 'language', 'lang': 'fr'}}, 'not available yet'),
    ({'tiktok': {'post': 'yes'}}, 'on or off'),
    ({'instagram': {}}, 'unknown platform'),
    ({'youtube': {'copy': 'same'}}, 'unknown setting'),
])
def test_invalid_settings_are_refused_with_a_plain_reason(studio, bad, why):
    cfg, _ = studio()
    with pytest.raises(ValueError, match=why):
        platforms.save(cfg, bad)
    assert not platforms.path(cfg).exists()


def test_post_switches_follow_the_platform_settings(studio):
    cfg, _ = studio(switches={'tiktok': True})
    platforms.save(cfg, {'youtube': {'post': False}, 'tiktok': {'post': False}})
    assert not cfg.on('publish') and not cfg.on('tiktok_post') and cfg.on('tiktok')
    platforms.save(cfg, {})
    assert cfg.on('publish') and cfg.on('tiktok_post')


def test_the_old_switch_still_wins_when_it_is_off(studio):
    cfg, _ = studio(switches={'tiktok': False})
    platforms.save(cfg, {'tiktok': {'make': True}})
    assert not cfg.on('tiktok')


# ---------------- which copies are made ----------------
def test_tiktok_production_off_makes_no_copies(studio):
    cfg, r = studio(pipes=pipes(), switches={'tiktok': True})
    add_job(cfg, 'S20991231_1')
    assert copies(r) == ['S20991231_1_DE']
    platforms.save(cfg, {'tiktok': {'make': False}})
    add_job(cfg, 'S20991231_2')
    assert copies(r) == []                          # no new copy, and the started one pauses (nothing is deleted) ...
    assert (cfg.tiktok_root / 'S20991231_1_DE' / 'state.json').exists()
    platforms.save(cfg, {})
    assert copies(r) == ['S20991231_1_DE', 'S20991231_2_DE']     # ... until production is switched on again


def test_each_copy_mode_gets_its_own_pipeline(studio):
    cfg, r = studio(pipes=pipes(), switches={'tiktok': True})
    platforms.save(cfg, {'tiktok': {'copy': 'same'}})
    add_job(cfg, 'S20991231_1')
    r.discover()
    platforms.save(cfg, {'tiktok': {'copy': 'visuals'}})
    add_job(cfg, 'S20991231_2')
    add_job(cfg, 'L20991231', fmt='long')                # long videos never get platform copies
    assert copies(r) == ['S20991231_1_TT', 'S20991231_2_TV']
    st = state(cfg.tiktok_root / 'S20991231_1_TT')
    assert st['copy'] == 'same' and [s['id'] for s in st['pipeline']] == ['adopt']


def test_changing_the_mode_never_makes_a_second_copy_of_a_short(studio):
    cfg, r = studio(pipes=pipes(), switches={'tiktok': True})
    add_job(cfg, 'S20991231_1')
    add_job(cfg, 'S20991231_10')
    r.discover()
    platforms.save(cfg, {'tiktok': {'copy': 'same'}})
    assert copies(r) == ['S20991231_10_DE', 'S20991231_1_DE']   # (and _1 does not take _10's copy for its own)


def test_youtube_off_still_makes_shorts_for_tiktok_but_never_posts_them(studio):
    cfg, r = studio(pipes=pipes(), switches={'tiktok': True})
    platforms.save(cfg, {'youtube': {'make': False}})
    add_job(cfg, 'S20991231_1')
    add_job(cfg, 'L20991231', fmt='long')
    assert sorted(v.dir.name for v in r.discover()) == ['S20991231_1', 'S20991231_1_DE']   # no long video
    assert not cfg.on('publish')
    platforms.save(cfg, {'youtube': {'make': False}, 'tiktok': {'make': False}})
    assert r.discover() == []                                                             # nothing needs it now


# ---------------- captions ----------------
def test_same_language_caption_has_clean_hashtags():
    text = platforms.caption({'title': 'Why Joker Never Wins #Shorts', 'tags': ['#FYP', 'Joker', 'Gotham Städte', 'batman']})
    assert text == 'Why Joker Never Wins #joker #gothamstaedte #batman'
    assert platforms.caption({'title': 'Mysterious Ending explained'}) == 'Mysterious Ending explained #mysterious #ending #explained'
    with pytest.raises(ValueError):
        platforms.caption({'title': '#Shorts'})


# ---------------- the copy stages ----------------
DAY = dt.date(2099, 12, 31)


def main_short(cfg, review='done', status='running'):
    en = add_job(cfg, 'S20991231_1', day=DAY, tags=['heist', 'film'])
    en.mkdir(parents=True, exist_ok=True)
    write_json(en / 'state.json', {'status': status, 'stages': {'review': {'status': review, 'error': 'HELD: 3 mismatches'}}})
    write_json(en / 'pro_job.json', {'id': 'S20991231_1', 'format': 'short', 'title': 'The Heist Twist #Shorts',
                                     'tags': ['heist', 'film'], 'script': 'One. Two.'})
    write_json(en / 'plan.json', {'beats': []})
    write_json(en / 'visuals.json', {'beats': [{'still': 'a.jpg', 'still2': None, 'clip': 'trailer_01_90.mp4'}]})
    write_json(en / 'banned.json', ['old.jpg'])
    (en / 'narration.wav').write_bytes(b'w' * 1000)
    (en / 'video.mp4').write_bytes(b'v' * 200_000)
    return en


def copy_ctx(cfg, name, mode):
    folder = cfg.tiktok_root / name
    v = create(folder, 'tiktok', COPY, src=str(cfg.daily / '2099-12-31' / 'jobs' / 'S20991231_1.json'), copy=mode)
    return stages.Ctx(cfg, v, {'id': 'adopt'})


@pytest.fixture
def cfg(studio):
    return studio()[0]


def test_a_copy_waits_for_the_main_short_review(cfg):
    main_short(cfg, review='running')
    with pytest.raises(Wait):
        stages_pro.adopt_same(copy_ctx(cfg, 'S20991231_1_TT', 'same'))


def test_a_held_main_short_is_never_copied(cfg):
    main_short(cfg, review='failed', status='failed')
    with pytest.raises(stages.Hold, match='held or failed'):
        stages_pro.adopt_same(copy_ctx(cfg, 'S20991231_1_TT', 'same'))


def test_same_copy_posts_the_identical_file_with_its_own_caption(cfg):
    en = main_short(cfg)
    ctx = copy_ctx(cfg, 'S20991231_1_TT', 'same')
    stages_pro.adopt_same(ctx)
    up = json.loads((ctx.dir / 'upload.json').read_text(encoding='utf-8'))
    assert (ctx.dir / 'video.mp4').read_bytes() == (en / 'video.mp4').read_bytes()
    assert up['file'] == str(ctx.dir / 'video.mp4') and up['caption'] == 'The Heist Twist #heist #film'


def test_visuals_copy_reuses_the_voice_and_bans_every_main_picture(cfg):
    en = main_short(cfg)
    ctx = copy_ctx(cfg, 'S20991231_1_TV', 'visuals')
    stages_pro.adopt_visuals(ctx)
    job = json.loads((ctx.dir / 'pro_job.json').read_text(encoding='utf-8'))
    assert job['id'] == 'S20991231_1_TV' and job['copy_of'] == 'S20991231_1'
    assert (ctx.dir / 'narration.wav').read_bytes() == (en / 'narration.wav').read_bytes()
    assert json.loads((ctx.dir / 'banned.json').read_text()) == ['a.jpg', 'old.jpg', 'trailer_01_90.mp4']
    ctx = stages.Ctx(cfg, ctx.video, {'id': 'visuals'})
    assert stages_pro.sources_id(ctx) == 'S20991231_1'      # searches the main Short's pictures, so bans match


def test_a_banned_trailer_shot_is_not_used_again(tmp_path, monkeypatch):
    from PIL import Image
    from studio.pro import trailers
    monkeypatch.setattr(trailers, 'fetch', lambda s, ff, log=print: tmp_path / 't.mp4')
    monkeypatch.setattr(trailers, 'shots', lambda p, ff: [(9, 12), (20, 23)])
    monkeypatch.setattr(trailers, 'frame', lambda p, t, ff: Image.new('RGB', (8, 8), (200, 200, 200)))
    monkeypatch.setattr(trailers.match, 'score', lambda ims, pos, neg: [{'pos': .3, 'neg': 0, 'ok': True}] * len(ims))
    monkeypatch.setattr(trailers, 'cut', lambda p, a, b, out, ff: out)
    beats = [{'clip': None}]
    trailers.assign({'format': 'short', 'subject': 'F'}, {'beats': [{'text': 'A'}]}, beats, tmp_path, 'ff',
                    banned=['/x/pro_s1/trailer/trailer_01_90.mp4'])
    assert beats[0]['clip'].endswith('_200.mp4')


def test_picture_concurrency_is_configurable_and_bounded():
    assert platforms.validate({})['youtube']['comic_picture_concurrency'] == 4
    assert platforms.validate({'youtube': {'comic_picture_concurrency': 5}})['youtube']['comic_picture_concurrency'] == 5
    for invalid in (0, 6, True, '4'):
        with pytest.raises(ValueError, match='simultaneous ChatGPT pictures'):
            platforms.validate({'youtube': {'comic_picture_concurrency': invalid}})
