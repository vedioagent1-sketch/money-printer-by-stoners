"""An existing channel moves to a fresh installation with only what YouTube/TikTok already have (owner, 22 Nov)."""
import datetime as dt
import json

import channel_history as ch
from studio import slots


def old_install(tmp_path):
    src = tmp_path / 'old'
    day = src / 'Daily' / '2026-11-21'
    (day / 'jobs').mkdir(parents=True)
    for vid, fmt, at in (('S20261121_1', 'short', '2026-11-21 09:00'), ('L20261121', 'long', '2099-12-31 19:00')):
        (day / vid).mkdir()
        (day / vid / 'published.json').write_text(json.dumps({'video_id': 'x' + vid, 'title': f'{vid} title', 'publish_at': at}))
        (day / 'jobs' / f'{vid}.json').write_text(json.dumps({'id': vid, 'format': fmt, 'title': f'{vid} title',
                                                               'script': 'Thor lost his hammer in 2011. Then more.'}))
    (day / 'S20261121_2').mkdir()                                       # made but never uploaded: not on YouTube
    (day / 'jobs' / 'S20261121_2.json').write_text(json.dumps({'id': 'S20261121_2', 'title': 'never posted'}))
    (src / 'TikTok').mkdir()
    (src / 'TikTok' / 'posted.json').write_text(json.dumps([{'id': 'S20261121_1_DE', 'slot': '2026-11-23 12:00'}]))
    (src / 'Fix_Journal.jsonl').write_text('old errors')
    return src


def test_import_brings_only_what_the_platforms_have_and_never_duplicates(tmp_path):
    src, new = old_install(tmp_path), tmp_path / 'new'
    r = ch.import_from(src, new)
    assert r == {'youtube_added': 2, 'youtube_total': 2, 'tiktok_added': 1}
    assert ch.import_from(src, new) == {'youtube_added': 0, 'youtube_total': 2, 'tiktok_added': 0}   # re-run is safe
    assert sorted(p.name for p in new.iterdir()) == ['TikTok', 'channel_history.json']              # no jobs, logs, journal
    e = {x['id']: x for x in ch.load(new)}
    assert e['S20261121_1']['first_line'] == 'Thor lost his hammer in 2011.' and 'never posted' not in ch.titles(new)


def test_writer_and_posting_planner_see_the_old_videos(tmp_path):
    new = tmp_path / 'new'
    ch.import_from(old_install(tmp_path), new)
    assert ch.openings(days=14, data=new, today=dt.date(2026, 11, 22)) == ['Thor lost his hammer in 2011.'] * 2
    assert dt.datetime(2099, 12, 31, 19) in slots.youtube_booked(new, 'long')                       # still scheduled
    assert dt.datetime(2026, 11, 23, 12) in slots.tiktok_booked(new / 'TikTok')
