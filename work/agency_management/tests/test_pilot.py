"""Pitches are checked before scripts; pilots refuse missing ingredients, keep licences, never post, and earn evidence."""
import json

import pytest

from onboarding import archive, pilot, pitch, script, service
from onboarding.models import Answers, Label
from onboarding.store import Store
from tests.test_onboarding import draft, laptop

PITCHES = {'pitches': [
    {'title': 'Why couldn’t Apollo 13 use its spare air filters?', 'viewer_question': 'why apollo 13 square filters',
     'claim': 'The command module canisters were square; the lunar module took round ones.', 'why': 'A real question with a photo.',
     'seconds': 45, 'sources': [{'url': 'https://www.nasa.gov/apollo-13', 'title': 'Apollo 13'}],
     'shots': [{'what': 'the square canister', 'role': 'evidence', 'query': 'Apollo 13 lithium hydroxide canister'},
               {'what': 'mismatch diagram', 'role': 'diagram', 'query': 'square vs round'},
               {'what': 'the mailbox adapter', 'role': 'evidence', 'query': 'AS13-62-8929'}]},
    {'title': 'No sources', 'sources': [], 'shots': [{'what': 'x', 'role': 'evidence', 'query': 'x'}]},
    {'title': 'Dead link pitch', 'viewer_question': 'q', 'claim': 'c', 'why': 'w', 'seconds': 40,
     'sources': [{'url': 'https://dead.example', 'title': 'gone'}],
     'shots': [{'what': 'y', 'role': 'evidence', 'query': 'nothing here'}]}]}


def asset(q='q'):
    return archive.Asset('nasa', q, f'https://img/{q}.jpg', 'https://page', 'NASA media (not copyrighted in the US)', 'NASA')


def fake_find(query, prefer_nasa=False, limit=4):
    return [] if query == 'nothing here' else [asset(query.replace(' ', '_'))][:limit]


def opens(url):
    return 'dead' not in url


def script_reply(words=100):
    return {'title': 'Apollo 13’s square problem #Shorts', 'hook_text': 'Wrong shape',
            'script': 'The square canister would not fit. ' + 'word ' * (words - 7) + 'Which fix wins?',
            'description': 'The filter problem.', 'tags': ['apollo 13', 'nasa', 'space history', 'filters', 'engineering']}


@pytest.fixture
def ready_store(tmp_path):
    store = Store(tmp_path)
    store.save_device(laptop())
    key, _ = service.plan_channel(store, 'space history', ask=lambda _: draft())
    service.recommend_for(store, key)
    return store, key


# ------------------------------------------------------------------------------------------------- pitches
def test_malformed_pitches_are_dropped():
    got = pitch.parse(PITCHES, 'archive_short')
    assert [p.title for p in got] == ['Why couldn’t Apollo 13 use its spare air filters?', 'Dead link pitch']
    with pytest.raises(pitch.PitchError):
        pitch.parse({'pitches': [{'title': 'x'}]}, 'archive_short')


def test_checks_run_before_any_script_and_rank_by_evidence():
    ps = [pitch.verify(p, 'space history', opens, fake_find) for p in pitch.parse(PITCHES, 'archive_short')]
    good, dead = ps
    assert good.verdict == 'ready' and good.sources_ok == 1 and all(s.found for s in good.shots)
    assert good.shots[1].found == 1 and good.shots[1].best is None            # a diagram is drawn, never searched
    assert dead.verdict == 'reject' and any('No source link opens' in r for r in dead.reasons)
    assert [p.verdict for p in pitch.rank([dead, good])] == ['ready', 'reject']


def test_owner_footage_pitch_needs_owner_recordings():
    p = pitch.parse(PITCHES, 'owner_demo')[0]
    none = pitch.verify(p, 'woodworking', opens, fake_find, owner_clips=0)
    assert none.verdict == 'reject' and any('none supplied' in r for r in none.reasons)
    some = pitch.verify(pitch.parse(PITCHES, 'owner_demo')[0], 'woodworking', opens, lambda *a, **k: pytest.fail('archive searched'), owner_clips=4)
    assert some.verdict == 'ready'


# -------------------------------------------------------------------------------------------------- script
@pytest.mark.parametrize('bad', ['Photo of the scorched cabin with the open hatch.', 'It burned. Next, the title page of the report.',
                                 'Close-up on the wiring.', 'Cut to the launch pad.'])
def test_stage_directions_are_never_read_aloud(bad):
    p = pitch.verify(pitch.parse(PITCHES, 'archive_short')[0], 'space', opens, fake_find)
    reply = script_reply(100)
    reply['script'] = bad + ' ' + reply['script']
    with pytest.raises(script.ScriptError, match='stage direction'):
        script.check(reply, p)


def test_natural_mentions_are_fine():
    p = pitch.verify(pitch.parse(PITCHES, 'archive_short')[0], 'space', opens, fake_find)
    reply = script_reply(100)
    reply['script'] = 'This is the cabin where the fire started. The photographs came later. ' + reply['script']
    assert script.check(reply, p)['script'].startswith('This is the cabin')


def test_script_length_is_enforced_and_retried():
    p = pitch.verify(pitch.parse(PITCHES, 'archive_short')[0], 'space', opens, fake_find)
    replies = iter([script_reply(20), script_reply(100)])
    profile = service.channel_mod.build_profile('space history', draft())
    out = script.write(profile, p, ask=lambda prompt: next(replies))
    assert 90 <= len(out['script'].split()) <= 130 and '#' not in out['title']
    assert 'Source: Apollo 13 - https://www.nasa.gov/apollo-13' in out['description'] and 'AI narration.' in out['description']
    assert 'NASA (NASA media' in out['description']                           # picture credit and licence kept


# --------------------------------------------------------------------------------------------------- pilot
def fake_renderer(job_path, log_path):
    job = json.loads(job_path.read_text(encoding='utf-8'))
    assert job['post'] is False and job['pilot'] is True                       # a pilot is never posted
    assert all(json.loads(open(p.rsplit('.', 1)[0] + '.json', encoding='utf-8').read())['licence'] for p in job['images'])
    folder = job_path.parent
    (folder / 'video.mp4').write_bytes(b'mp4' * 50_000)
    (folder / 'qc.json').write_text(json.dumps({'pass': True, 'fail_reasons': []}))
    return 0


def test_pilot_end_to_end_earns_works_here(ready_store):
    store, key = ready_store
    service.make_pitches(store, key, ask=lambda _: PITCHES, opens=opens, find=fake_find)
    result = service.build_pilot(store, key, 0, ask=lambda _: script_reply(100), renderer=fake_renderer,
                                 find=fake_find, fetch=lambda url: b'\xff\xd8' + b'0' * 20_000)
    assert result['ok'] and result['qc_pass'] and result['pictures'] >= 2
    rec = service.recommend_for(store, key)
    assert {o.id: o.label for o in rec.options}[result['format_id']] == Label.WORKS_HERE   # the sample now proves it
    assert store.pilots(key)[0]['id'] == result['id']


def test_a_pilot_that_fails_qc_does_not_prove_the_format(ready_store):
    store, key = ready_store
    service.make_pitches(store, key, ask=lambda _: PITCHES, opens=opens, find=fake_find)

    def flagged(job_path, log_path):
        fake_renderer(job_path, log_path)
        (job_path.parent / 'qc.json').write_text(json.dumps({'pass': False, 'fail_reasons': ['Black bars waste 27%']}))
        return 0
    result = service.build_pilot(store, key, 0, ask=lambda _: script_reply(100), renderer=flagged,
                                 find=fake_find, fetch=lambda url: b'\xff\xd8' + b'0' * 20_000)
    assert result['ok'] and result['qc_pass'] is False and result['qc_fails'] == ['Black bars waste 27%']
    labels = {o.id: o.label for o in service.recommend_for(store, key).options}
    assert labels[result['format_id']] == Label.WORTH_TESTING                  # shown honestly, not "Works here"


def test_rejected_pitch_cannot_be_piloted(ready_store):
    store, key = ready_store
    service.make_pitches(store, key, ask=lambda _: PITCHES, opens=opens, find=fake_find)
    with pytest.raises(RuntimeError, match='failed its checks'):
        service.build_pilot(store, key, 1, ask=lambda _: script_reply(), renderer=fake_renderer, find=fake_find)


def test_missing_ingredient_stops_before_any_work(tmp_path):
    with pytest.raises(pilot.MissingIngredient, match='will not invent a demonstration'):
        pilot.ingredients('screen_tutorial', Answers(owner_footage=False))
    footage = tmp_path / 'shop'
    footage.mkdir()
    (footage / 'cut.mp4').write_bytes(b'v' * 60_000)
    pilot.ingredients('owner_demo', Answers(footage_dir=str(footage)))          # supplied: no error
    assert pilot.owner_clips(Answers(footage_dir=str(footage))) == [str(footage / 'cut.mp4')]


def test_footage_folder_must_exist(tmp_path):
    with pytest.raises(service.channel_mod.PlanError, match='not found'):
        service.set_answers(Store(tmp_path), 'k', {'footage_dir': str(tmp_path / 'nope')})


# ------------------------------------------------------------------------------------------------- archive
def test_commons_keeps_only_reusable_licences():
    data = {'query': {'pages': {
        '1': {'index': 1, 'title': 'File:Free.jpg', 'imageinfo': [{'thumburl': 'https://u/free', 'descriptionurl': 'https://p',
              'extmetadata': {'LicenseShortName': {'value': 'CC BY-SA 4.0'}, 'Artist': {'value': '<a>Ann</a>'}}}]},
        '2': {'index': 2, 'title': 'File:Fair.jpg', 'imageinfo': [{'thumburl': 'https://u/fair',
              'extmetadata': {'LicenseShortName': {'value': 'Fair use'}}}]},
        '3': {'index': 3, 'title': 'File:PD.jpg', 'imageinfo': [{'thumburl': 'https://u/pd',
              'extmetadata': {'LicenseShortName': {'value': 'Public domain'}, 'Restrictions': {'value': 'trademarked'}}}]}}}}
    got = archive.search_commons('x', http=lambda url: data)
    assert [a.title for a in got] == ['Free.jpg'] and got[0].credit == 'Ann'


def test_one_archive_failing_never_hides_the_other():
    def http(url):
        if 'nasa' in url:
            raise OSError('down')
        return {'query': {'pages': {'1': {'index': 1, 'title': 'File:Apollo launch.jpg', 'imageinfo': [{'thumburl': 'https://u/a',
                'extmetadata': {'LicenseShortName': {'value': 'Public domain'}}}]}}}}
    assert len(archive.find('apollo', prefer_nasa=True, http=http)) == 1


def test_openverse_rejects_non_commercial_and_no_derivative_licences():
    data = {'results': [{'title': 'NC', 'license': 'by-nc-nd', 'url': 'https://u/1'},
                        {'title': 'SA', 'license': 'by-sa', 'license_version': '2.0', 'url': 'https://u/2', 'creator': 'Ann'},
                        {'title': 'PD', 'license': 'pdm', 'url': 'https://u/3'}]}
    got = archive.search_openverse('x', http=lambda url: data)
    assert [(a.title, a.licence) for a in got] == [('SA', 'CC BY-SA 2.0'), ('PD', 'Public domain')]


def test_specific_query_falls_back_to_key_words():
    asked = []

    def http(url):
        asked.append(url)
        hit = 'q=Sputnik+satellite+replica+museum&' in url and 'openverse' in url     # only the shortened query matches
        return {'results': [{'title': 'Sputnik satellite replica', 'license': 'cc0', 'url': 'https://u/s'}]} if hit else {}
    assert archive.relaxed('Sputnik 1 replica shown as the opening object')[1] == 'Sputnik 1 replica opening'
    got = archive.find('Sputnik satellite replica in a museum photograph from 1957', http=http)
    assert [a.title for a in got] == ['Sputnik satellite replica'] and len(asked) == 4      # 2 archives x (full query, then the shorter one)


def test_nasa_is_only_searched_for_space_topics():
    asked = []

    def http(url):
        asked.append(url)
        return {}
    archive.find('lookup value sheet', prefer_nasa=False, http=http)
    assert asked and not any('nasa' in u for u in asked)


def test_titles_keep_values_that_start_with_a_hash():
    p = pitch.verify(pitch.parse(PITCHES, 'archive_short')[0], 'space', opens, fake_find)
    reply = script_reply(100)
    reply['title'] = 'Why VLOOKUP Returns #N/A on an Exact Match #Shorts #excel'
    assert script.check(reply, p)['title'] == 'Why VLOOKUP Returns #N/A on an Exact Match'


def test_off_topic_pictures_are_dropped():
    data = {'results': [{'title': 'Pea Island Burn #1', 'license': 'by', 'url': 'https://u/burn'},
                        {'title': 'Apollo 1 crew portrait', 'license': 'pdm', 'url': 'https://u/crew'}]}
    got = archive.find('Apollo 1 crew', http=lambda url: data if 'openverse' in url else {})
    assert [a.title for a in got] == ['Apollo 1 crew portrait']


def test_download_keeps_licence_record_and_rejects_tiny_files(tmp_path):
    p = archive.download(asset('a'), tmp_path, 'shot01', fetch=lambda u: b'\x89PNG\r\n\x1a\n' + b'0' * 9000)
    assert p.suffix == '.png' and json.loads(p.with_suffix('.json').read_text(encoding='utf-8'))['licence'].startswith('NASA')
    with pytest.raises(ValueError):
        archive.download(asset('b'), tmp_path, 'shot02', fetch=lambda u: b'tiny')
