import json

from sections.setup.checks import held_test_reason
from sections.ui.quality import section_rows


def test_production_summary_uses_saved_stage_results(tmp_path):
    saved = {'section': 'pictures', 'status': 'failed', 'ok': False,
             'problems': [{'severity': 'hold', 'what': 'Opening was unrelated', 'fix_hint': 'Replace the opening shot.'}]}
    (tmp_path / 'state.json').write_text(json.dumps({'section_checks': {'pictures': {'opening': saved}}}))
    assert section_rows(tmp_path) == [saved]


def test_quickstart_shows_picture_count_or_opening_reason(tmp_path):
    (tmp_path / 'review.json').write_text(json.dumps([{'defects': [{'severity':'high'}] * 2}]))
    assert held_test_reason(tmp_path) == 'Review: 2 serious picture mismatches remain.'
    (tmp_path / 'opening.json').write_text('{"ok": false}')
    assert held_test_reason(tmp_path).startswith('Pictures:')


def test_section_route_returns_named_report_and_rejects_unknown_id(tmp_path, monkeypatch):
    from types import SimpleNamespace
    from sections.ui import routes_media
    from sections.ui.routes_state import ReadRoutes                # the route itself (dashboard.H adds the Host check)

    (tmp_path / 'opening.json').write_text('{"ok":false,"note":"different object"}')
    monkeypatch.setattr(routes_media, 'section_video_folder', lambda name: tmp_path if name == 'S20261123' else None)
    req = SimpleNamespace(path='/api/sections/S20261123', send_json=lambda status, result: (status, result))
    code, data = ReadRoutes.do_GET(req)
    assert code == 200 and data['sections'][0]['section'] == 'pictures'
    assert data['sections'][0]['status'] == 'failed'
    req.path = '/api/sections/unknown'
    assert ReadRoutes.do_GET(req)[0] == 404


def test_diagnosed_sections_follow_the_videos_platform(tmp_path):
    youtube, tiktok = tmp_path / 'S20991231_1', tmp_path / 'S20991231_1_DE'
    for folder, kind in ((youtube, 'youtube_pro'), (tiktok, 'tiktok_pro')):
        folder.mkdir()
        (folder / 'state.json').write_text(json.dumps({'kind': kind}))
        (folder / 'upload.json').write_text(json.dumps({'title': 'A title', 'description': 'No hashtags here'}))
        (folder / 'video.mp4').write_bytes(b'x')
    yt = {row['section'] for row in section_rows(youtube, diagnose=True)}
    tt = {row['section'] for row in section_rows(tiktok, diagnose=True)}
    assert 'tiktok' not in yt and 'publish' in yt          # a YouTube upload.json is not a TikTok caption
    assert 'publish' not in tt and 'tiktok' in tt
