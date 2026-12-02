"""Onboarding: plan validation, honest labels, explainable ranking, versioned storage, and a real device scan."""
import json

import pytest

from onboarding import catalog, channel, device, service
from onboarding.catalog import Evidence, assess
from onboarding.models import Answers, Check, ChannelProfile, DeviceProfile, Label, Series, from_dict, to_dict
from onboarding.recommend import recommend
from onboarding.store import Store

ALL_LOCAL = ['ffmpeg', 'pkg:PIL', 'font', 'pkg:chatterbox', 'pkg:faster_whisper', 'whisper_model', 'pkg:torch',
             'pkg:transformers', 'pkg:cv2', 'tool:manim', 'cli:codex']


def laptop(cuda=False, threads=8, have=ALL_LOCAL):
    """The reference machine: i5-10210U class, no NVIDIA GPU."""
    return DeviceProfile(os='Windows 10', cpu='Intel i5-10210U', cores=4, threads=threads, ram_gb=23.8,
                         gpus=['Intel UHD Graphics'] + (['NVIDIA RTX 4070'] if cuda else []), cuda=cuda,
                         disk_free_gb=45.5, disk_path='D:/', checks=[Check(c, c, True) for c in have])


def plan(sources, series_format='short', niche='space history'):
    return ChannelProfile(niche=niche, promise='p', series=[Series('S', 'p', series_format)], visual_sources=sources)


def draft(**over):
    raw = {'name': 'Mission Files', 'audience': 'curious beginners', 'promise': 'One decision, one object per episode.',
           'tone': 'calm, precise', 'visual_sources': ['archive', 'diagram'],
           'series': [{'name': 'One Object', 'promise': 'an object explains a decision', 'format': 'short',
                       'example': 'Why couldn’t Apollo 13 use its spare air filters?'}],
           'rules': ['Label reconstructions'], 'assumptions': ['No owner footage']}
    raw.update(over)
    return raw


@pytest.fixture
def no_evidence(tmp_path):
    return Evidence.load(tmp_path / 'evidence.json')


# ------------------------------------------------------------------------------------------------ channel plan
def test_niche_sentence_is_cleaned():
    assert channel.clean_niche('My niche is space history.') == 'space history'
    with pytest.raises(channel.PlanError):
        channel.clean_niche('x')


def test_plan_drops_unknown_sources_and_fields_and_caps_text():
    p = channel.build_profile('space history', draft(visual_sources=['archive', 'telepathy', 'ARCHIVE', 'diagram'],
                                                     name='N' * 500, admin=True))
    assert p.visual_sources == ['archive', 'diagram']
    assert len(p.name) == 40 and not hasattr(p, 'admin')
    titled = channel.build_profile('space history', draft(name='Mission Files: Space History, Decoded Properly'))
    assert titled.name == 'Mission Files: Space History, Decoded'     # cut at a word, no dangling separator


@pytest.mark.parametrize('broken', [{'promise': ''}, {'series': []}, {'visual_sources': ['telepathy']}])
def test_plan_without_essentials_is_rejected(broken):
    with pytest.raises(channel.PlanError):
        channel.build_profile('space history', draft(**broken))


def test_propose_uses_injected_model_once():
    prompts = []
    p = channel.propose('My niche is space history', ask=lambda prompt: prompts.append(prompt) or draft())
    assert len(prompts) == 1 and '"space history"' in prompts[0]
    assert p.series[0].example.startswith('Why couldn')


# ------------------------------------------------------------------------------------------------------ labels
def test_missing_tool_means_missing(no_evidence):
    a = assess(catalog.BY_ID['archive_short'], laptop(have=['ffmpeg']), Answers(), no_evidence)
    assert a.label == Label.MISSING and 'pkg:chatterbox' in ' '.join(a.missing)


def test_installed_but_never_made_is_worth_testing_not_works_here(no_evidence):
    assert assess(catalog.BY_ID['archive_short'], laptop(), Answers(), no_evidence).label == Label.WORTH_TESTING


def test_works_here_needs_a_sample_that_still_exists(tmp_path):
    ev = Evidence.load(tmp_path / 'evidence.json')
    sample = tmp_path / 'pilot.mp4'
    sample.write_bytes(b'video')
    ev.add('archive_short', sample, 31)
    a = assess(catalog.BY_ID['archive_short'], laptop(), Answers(), Evidence.load(tmp_path / 'evidence.json'))
    assert a.label == Label.WORKS_HERE and a.evidence['video'] == str(sample)
    sample.unlink()
    assert assess(catalog.BY_ID['archive_short'], laptop(), Answers(), ev).label == Label.WORTH_TESTING


def test_ai_video_needs_cuda(no_evidence):
    assert assess(catalog.BY_ID['ai_video'], laptop(), Answers(), no_evidence).label == Label.MISSING
    assert assess(catalog.BY_ID['ai_video'], laptop(cuda=True), Answers(), no_evidence).label == Label.WORTH_TESTING


def test_online_format_respects_owner_refusal(no_evidence):
    fmt = catalog.BY_ID['ai_image_story']
    assert assess(fmt, laptop(), Answers(), no_evidence).label == Label.ONLINE_WITH_LIMITS
    refused = assess(fmt, laptop(), Answers(online_tools=False), no_evidence)
    assert refused.label == Label.MISSING and any('permission' in m for m in refused.missing)


def test_minutes_scale_with_cpu_threads(no_evidence):
    fast = assess(catalog.BY_ID['archive_short'], laptop(threads=16), Answers(), no_evidence)
    assert fast.minutes[1] < catalog.BY_ID['archive_short'].minutes[1]


# ----------------------------------------------------------------------- recommendation: the handoff's 3 cases
def test_space_history_without_footage_starts_archive_led(no_evidence):
    rec = recommend(plan(['archive', 'diagram']), laptop(), Answers(), no_evidence)
    assert rec.start_with == 'archive_short'
    labels = {o.id: o.label for o in rec.options}
    assert labels['ai_video'] == Label.MISSING and labels['owner_demo'] == Label.MISSING
    assert any('NVIDIA' in c for c in rec.cannot_promise)
    top = rec.options[0]
    assert top.reasons and top.minutes_per_video and top.per_day_capacity


def test_woodworking_with_owner_footage_builds_on_it(no_evidence):
    rec = recommend(plan(['owner_footage', 'diagram'], niche='woodworking'), laptop(), Answers(owner_footage=True), no_evidence)
    assert rec.start_with == 'owner_demo'


def test_unanswered_decisive_question_is_surfaced(no_evidence):
    rec = recommend(plan(['owner_footage', 'diagram'], niche='woodworking'), laptop(), Answers(), no_evidence)
    assert rec.start_with != 'owner_demo'                       # not assumed...
    assert 'Can you record your own footage' in rec.why and 'Demonstration built on your footage' in rec.why  # ...asked


def test_software_tutorials_without_recordings_never_claim_screen_demos(no_evidence):
    rec = recommend(plan(['screen', 'diagram'], niche='software tutorials'), laptop(), Answers(owner_footage=False), no_evidence)
    screen = next(o for o in rec.options if o.id == 'screen_tutorial')
    assert screen.label == Label.MISSING and rec.start_with != 'screen_tutorial'
    assert rec.start_with == 'motion_graphics'                      # a diagram-led alternative, not archive photos
    assert 'screen recordings of the software' in rec.why and 'will not pretend' in rec.why
    assert any('cannot film' in c for c in rec.cannot_promise)


def test_proof_on_this_machine_never_beats_fit_with_the_channel(tmp_path):
    ev = Evidence.load(tmp_path / 'evidence.json')
    sample = tmp_path / 'explainer.mp4'
    sample.write_bytes(b'video')
    ev.add('pro_explainer_short', sample, 24)                       # proven here by another channel's pilot
    rec = recommend(plan(['screen', 'diagram'], niche='software tutorials'), laptop(), Answers(owner_footage=False), ev)
    assert rec.start_with == 'motion_graphics'                      # diagrams fit a tutorial channel better


def test_frequency_priority_prefers_fast_formats(no_evidence):
    p = plan(['archive', 'stock'])
    quality = recommend(p, laptop(), Answers(priority='quality'), no_evidence)
    freq = recommend(p, laptop(), Answers(priority='frequency'), no_evidence)
    rank = lambda rec, fid: [o.id for o in rec.options].index(fid)
    assert rank(freq, 'archive_short') < rank(freq, 'pro_explainer_short')
    assert rank(quality, 'pro_explainer_short') <= rank(freq, 'pro_explainer_short')


def test_too_few_hours_is_reported_as_a_limit(no_evidence):
    rec = recommend(plan(['archive']), laptop(), Answers(hours_per_day=1), no_evidence)
    doc = next(o for o in rec.options if o.id == 'documentary_long')
    assert any('longer than' in l for l in doc.limits)


# ------------------------------------------------------------------------------------------- store + service
def test_a_long_niche_cut_on_a_dash_can_still_be_found(tmp_path):
    from onboarding.store import slug
    niche = 'Marvel and DC hidden truths: easter eggs, real history behind the stories, fan theories'
    key = slug(niche)
    assert not key.endswith('-') and slug(key) == key and len(key) <= 60
    store = Store(tmp_path)
    k, _ = service.plan_channel(store, niche, ask=lambda _: draft())
    assert store.channel(k) is not None


def test_records_round_trip_and_keep_history(tmp_path):
    store = Store(tmp_path)
    key, p = service.plan_channel(store, 'My niche is space history', ask=lambda _: draft())
    assert key == 'space-history' and store.channel(key).promise == p.promise
    service.edit_channel(store, key, {'promise': 'Every episode inspects one artefact.', 'shorts_per_day': 99, 'schema': 7})
    edited = store.channel(key)
    assert edited.promise.startswith('Every') and edited.shorts_per_day == 8 and edited.schema == 1
    assert any(h.startswith('channel.') for h in store.history(key))


def test_edit_cannot_remove_essentials(tmp_path):
    store = Store(tmp_path)
    key, _ = service.plan_channel(store, 'space history', ask=lambda _: draft())
    with pytest.raises(channel.PlanError):
        service.edit_channel(store, key, {'visual_sources': ['telepathy']})


def test_answers_are_sanitised(tmp_path):
    store = Store(tmp_path)
    a = service.set_answers(store, 'k', {'owner_footage': 'no', 'priority': 'viral', 'hours_per_day': '100', 'evil': 1})
    assert a.owner_footage is False and a.priority is None and a.hours_per_day == 24.0


def test_recommendation_is_saved_and_traceable(tmp_path):
    store = Store(tmp_path)
    store.save_device(laptop())
    key, _ = service.plan_channel(store, 'space history', ask=lambda _: draft())
    rec = service.recommend_for(store, key)
    saved = json.loads((store.channel_dir(key) / 'recommendation.json').read_text(encoding='utf-8'))
    assert saved['start_with'] == rec.start_with and saved['options'][0]['label'] in {l.value for l in Label}
    assert from_dict(type(rec), to_dict(rec)).options[0].label == rec.options[0].label


# --------------------------------------------------------------------------------------------- real machine
def test_device_scan_runs_on_this_machine(tmp_path):
    """Smoke test against the real hardware: every probe must answer or degrade to a failed check, never crash."""
    d = device.scan(disk_path=tmp_path, settings={})
    assert d.threads and d.disk_free_gb is not None and d.cpu
    ids = {c.id for c in d.checks}
    assert {'ffmpeg', 'gpu:cuda', 'pkg:chatterbox', 'cli:claude', 'tool:manim'} <= ids


def test_listed_hardware_encoder_without_the_hardware_does_not_count():
    listing = ' V....D libx264 H.264\n V....D h264_nvenc NVIDIA\n V....D h264_qsv Intel\n'
    calls = []

    def run(cmd, timeout=20):
        calls.append(cmd)
        return listing if '-encoders' in cmd else ''          # test encodes succeed silently
    status = device.encoders('ffmpeg', ['Intel(R) UHD Graphics'], run)
    assert status['libx264'] == 'ok' and status['h264_qsv'] == 'ok'
    assert status['h264_nvenc'].startswith('listed by FFmpeg, but no Nvidia')
    assert sum('-c:v' in c for c in calls) == 1                # only the encoder with matching hardware is test-run


def test_scan_survives_every_probe_failing(tmp_path):
    d = device.scan(disk_path=tmp_path, settings={}, run=lambda *a, **k: '')
    assert d.gpus == [] and d.cuda is False
