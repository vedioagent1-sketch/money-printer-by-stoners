"""Codex drawing (5 Dec 2026): every picture goes through Codex's image tool (no browser page to fail); the browser
draws only while Codex is at its usage limit. A cut-off Codex run is collected, never redrawn."""
import json
import os
import stat
import sys
from pathlib import Path

import pytest
from PIL import Image

from sections.platform.paths import add_comic_lib
from sections.ui import floor_insights
from studio import stages_comic as C
from studio.state import read_json, write_json
from tests.test_comic_self_repair import art_ctx
from tests.test_stages_comic import cfg  # noqa: F401  (fixture)

add_comic_lib()
import chatgpt_image as cg  # noqa: E402
import codex_image as cx  # noqa: E402

REAL_DRAW = cx.draw                  # the autouse stub replaces it in every test
THREAD = '01a2440a-58ea-77e1-ba41-5a9d7d236459'
FAKE = r'''#!{python}
import json, os, sys
from pathlib import Path
args = sys.argv[1:]
Path(os.environ['FAKE_OUT']).write_text(json.dumps({{'args': args, 'stdin': sys.stdin.read()}}))
mode = os.environ['FAKE_MODE']
print(json.dumps({{'type': 'thread.started', 'thread_id': '{thread}'}}), flush=True)
if mode == 'picture':
    from PIL import Image
    d = Path(os.environ['CODEX_HOME']) / 'generated_images' / '{thread}'
    d.mkdir(parents=True, exist_ok=True)
    Image.new('RGB', (1536, 1024), (9, 90, 9)).save(d / 'exec-1.png')
    text = 'done'
else:
    text = {{'limit': "You've hit your usage limit. Try again in 2h 5m.", 'refused': "I can't help create that image.",
             'blocked': 'The image generation tool blocked the request. No image was produced.',
             'silent': 'Here is a description instead.'}}[mode]
print(json.dumps({{'type': 'item.completed', 'item': {{'type': 'agent_message', 'text': text}}}}), flush=True)
'''


@pytest.fixture
def fake_codex(tmp_path, monkeypatch):
    bin_dir, home = tmp_path / 'bin', tmp_path / 'codex-home'
    bin_dir.mkdir()
    exe = bin_dir / 'codex'
    exe.write_text(FAKE.format(python=sys.executable, thread=THREAD))
    exe.chmod(exe.stat().st_mode | stat.S_IEXEC)
    monkeypatch.setenv('PATH', f'{bin_dir}{os.pathsep}{os.environ["PATH"]}')
    monkeypatch.setenv('CODEX_HOME', str(home))
    monkeypatch.setenv('FAKE_OUT', str(tmp_path / 'call.json'))
    monkeypatch.setattr(cx, 'draw', REAL_DRAW)

    def run(mode):
        monkeypatch.setenv('FAKE_MODE', mode)
        ep = tmp_path / 'ep'
        ref = tmp_path / 'ref.png'
        Image.new('RGB', (8, 8)).save(ref)
        rec = cx.draw(ep, 'A7', 'Draw the castle.', [ref])
        return ep, rec, json.loads((tmp_path / 'call.json').read_text())
    return run


def test_codex_draws_the_picture_with_its_references_and_no_extra_work(fake_codex):
    ep, rec, call = fake_codex('picture')
    assert rec['images'] and rec['host'] == 'codex-image' and rec['thread'] == THREAD and rec['sent']
    assert Image.open(ep / 'art/inbox/A7.png').size == (1536, 1024)
    assert call['args'][call['args'].index('-i') + 1].endswith('ref.png')
    assert call['stdin'].startswith(cx.TASK) and call['stdin'].endswith('Draw the castle.')
    assert 'do not run commands or read files' in cx.TASK
    assert read_json(ep / 'art/raw' / f"{rec['stem']}.json")['images'] == rec['images']


@pytest.mark.parametrize('mode, field', [('limit', 'limit'), ('refused', 'refused'), ('blocked', 'refused'),
                                         ('silent', 'failed')])
def test_codex_without_a_picture_says_why(fake_codex, mode, field):
    ep, rec, _ = fake_codex(mode)
    assert not rec['images'] and rec[field] and not (ep / 'art/inbox/A7.png').exists()
    assert C._charged(rec) is (field == 'refused')          # a limit or a silent run used no picture


def test_a_cut_off_codex_run_is_collected_not_redrawn(tmp_path, monkeypatch):
    monkeypatch.setenv('CODEX_HOME', str(tmp_path / 'home'))
    ep = tmp_path / 'ep'
    (ep / 'art/inbox').mkdir(parents=True)
    (ep / 'art/raw').mkdir()
    text = 'Draw the castle.'
    base = {'host': 'codex-image', 'key': 'A7', 'sent': True, 'images': [],
            'prompt_sha256': __import__('hashlib').sha256(text.encode()).hexdigest()}
    write_json(ep / 'art/raw/20261205-070000-A7.json', {**base, 'thread': THREAD})
    pics = tmp_path / 'home/generated_images' / THREAD
    pics.mkdir(parents=True)
    Image.new('RGB', (4, 4)).save(pics / 'exec-1.png')
    assert cg.recover_pending(ep, 'A7', text) is None           # the browser never touches a Codex request
    assert cx.recover_pending(ep, 'A7', text)['images'] and (ep / 'art/inbox/A7.png').is_file()
    write_json(ep / 'art/raw/20261205-080000-A8.json', {**base, 'key': 'A8', 'thread': 'ffff0000'})
    assert cx.recover_pending(ep, 'A8', text) is None           # nothing saved: closed as failed, may be sent anew
    assert read_json(ep / 'art/raw/20261205-080000-A8.json')['failed']


def codex(monkeypatch, results):
    """Codex answers in turn with each of `results` ('picture', 'limit', 'silent'), then draws."""
    seen = []

    def draw(ep, key, text, refs, **kw):
        seen.append(key)
        mode = results.pop(0) if results else 'picture'
        if mode == 'picture':
            Image.new('RGB', (80, 60), (len(seen) * 30 % 256, 1, 1)).save(ep / 'art/inbox' / f'{key}.png')
        return {'images': [{'file': f'inbox/{key}.png'}] if mode == 'picture' else [], 'refused': False,
                'limit': mode == 'limit', 'failed': mode == 'silent', 'chat': '', 'host': 'codex-image',
                'error': {'picture': '', 'limit': "You've hit your usage limit. Try again in 2h 5m.",
                          'silent': 'Codex gave no picture'}[mode]}
    monkeypatch.setattr(cx, 'draw', draw)
    return seen


def scenes_for(keys):
    return {k: {'prompt': f'Scene {k}.', 'characters': []} for k in keys}


def test_art_draws_through_codex(cfg, tmp_path, monkeypatch):  # noqa: F811
    ctx, folder, browser = art_ctx(cfg, tmp_path, monkeypatch, scenes_for(['A1', 'A2']), ['A1', 'A2'])
    seen = codex(monkeypatch, [])
    assert C.art(ctx).startswith('2/2 pictures')
    assert sorted(seen) == ['A1', 'A2', 'sheet'] and browser == []


def test_codex_at_its_limit_hands_drawing_to_the_browser_until_the_reset(cfg, tmp_path, monkeypatch):  # noqa: F811
    ctx, folder, browser = art_ctx(cfg, tmp_path, monkeypatch, scenes_for(['A1', 'A2', 'A3']), ['A1', 'A2', 'A3'])
    monkeypatch.setattr(C, '_budget', lambda ctx: {'images': 4, 'clips': 0, 'picture_concurrency': 1})
    seen = codex(monkeypatch, ['picture', 'limit'])             # the sheet through Codex, then its limit on A1
    assert C.art(ctx).startswith('3/3 pictures')                # 4 pictures: a limit is never charged
    assert seen == ['sheet', 'A1'] and [k for k, *_ in browser] == ['A1', 'A2', 'A3']
    limit = read_json(Path(cfg.studio_dir) / C.CODEX_LIMIT)
    assert '2h' not in limit['until'] and limit['until'] > __import__('datetime').datetime.now().isoformat()


def test_a_picture_codex_failed_is_drawn_again_by_codex_not_the_browser(cfg, tmp_path, monkeypatch):  # noqa: F811
    ctx, folder, browser = art_ctx(cfg, tmp_path, monkeypatch, scenes_for(['A1']), ['A1'])
    seen = codex(monkeypatch, ['picture', 'silent'])
    with pytest.raises(C.Wait, match='Failed to draw 1 picture'):
        C.art(ctx)
    assert browser == [] and not (Path(cfg.studio_dir) / C.CODEX_LIMIT).exists()
    assert C.art(ctx).startswith('1/1 pictures') and seen == ['sheet', 'A1', 'A1']


def test_dashboard_says_who_drew_each_picture(tmp_path):
    folder = tmp_path / 'Daily/2026-12-05/L20261205_1'
    (folder / 'art/raw').mkdir(parents=True)
    (tmp_path / '_studio').mkdir()
    write_json(folder / 'art/raw/20261205-070000-A1.json', {'key': 'A1', 'host': 'codex-image', 'images': [{}]})
    write_json(folder / 'art/raw/20261205-070100-A2.json', {'key': 'A2', 'host': 'codex-image', 'sent': True,
                                                            'limit': True})
    write_json(folder / 'art/raw/20261205-070200-A3.json', {'key': 'A3', 'images': [{}]})
    texts = [e['text'] for e in floor_insights.activity(folder, tmp_path / '_studio')['events']]
    assert 'Codex drew picture A1' in texts and 'ChatGPT drew picture A3' in texts
    assert any(t.startswith('Codex at its usage limit on A2') for t in texts)
