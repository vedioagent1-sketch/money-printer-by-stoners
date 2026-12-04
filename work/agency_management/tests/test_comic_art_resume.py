import hashlib
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from PIL import Image

from studio import stages_comic as comic
from studio.state import read_json, write_json

comic._lib()
import chatgpt_image as image  # noqa: E402
from studio.resources import Wait  # noqa: E402

URL = 'https://chatgpt.com/c/01234567-890a-bcde-f012-3456789abcde'
PROMPT = 'Make one illustration.'


def prepare(tmp_path, url=URL):
    path = tmp_path / 'art/raw/20261203-132000-Q2.json'
    write_json(path, {'key': 'Q2', 'sent': True, 'images': [], 'error': 'no image after 10 minutes',
                      'chat': url, 'prompt_sha256': hashlib.sha256(PROMPT.encode()).hexdigest()})
    (tmp_path / 'art/inbox').mkdir()
    return path


def picture(path: Path):
    Image.new('RGB', (64, 40), (21, 42, 90)).save(path)


def browser(monkeypatch, *, url=URL, generated=True):
    n = Mock()
    n.run.return_value = 7
    n.call.side_effect = lambda name, _: {'pages': [{'page': 7, 'url': url}]} if name == 'tabs' else {}
    monkeypatch.setattr(image, 'Neo', lambda: n)
    monkeypatch.setattr(image, 'snap', lambda *_: 'region "Conversation"\n- heading "ChatGPT said:"\n'
                        + ('button "Generated image 1" [ref=e7]' if generated else 'button "Stop"'))
    return n


def test_late_picture_recovers_original_without_new_submission(tmp_path, monkeypatch):
    path = prepare(tmp_path)
    completed = browser(monkeypatch)
    monkeypatch.setattr(image, 'fetch', lambda _n, _p, dst: picture(dst))
    existing = tmp_path / 'art/inbox/Q1.png'
    picture(existing)
    original = existing.read_bytes()
    result = image.recover_pending(tmp_path, 'Q2', PROMPT)
    assert result['sent'] and result['returncode'] == 0 and result['recovered']
    assert read_json(path) == result
    assert result['images'][0]['sha256'] == hashlib.sha256((existing.parent / 'Q2.png').read_bytes()).hexdigest()
    assert existing.read_bytes() == original
    assert completed.run.call_count == 1
    assert 'browser.open' in completed.run.call_args.args[0]


@pytest.mark.parametrize('url', ['https://chatgpt.com/c/local-chatgpt%3A123456abcde',
                                 'https://elsewhere.test/c/01234567-890a-bcde-f012-3456789abcde'])
def test_never_reopen_unverified_url_or_duplicate_sent_picture(tmp_path, monkeypatch, url):
    prepare(tmp_path, url)
    monkeypatch.setattr(image, 'Neo', Mock(side_effect=AssertionError('should not open browser')))
    rec = image.recover_pending(tmp_path, 'Q2', PROMPT)
    assert rec['sent'] and not rec['images'] and not rec['waiting']
    assert 'no duplicate' in rec['error']


def test_redirect_or_pending_image_has_bounded_checks(tmp_path, monkeypatch):
    path = prepare(tmp_path)
    browser(monkeypatch, url='https://chatgpt.com/', generated=False)
    monkeypatch.setattr(image, 'fetch', Mock(side_effect=AssertionError('cannot fetch from wrong chat')))
    for n in range(1,4):
        rec = image.recover_pending(tmp_path, 'Q2', PROMPT)
        assert rec['waiting'] == (n < 3) and read_json(path)['recovery_checks'] == n
    assert not (tmp_path / 'art/inbox/Q2.png').exists()


def test_never_recovers_using_a_different_prompt(tmp_path, monkeypatch):
    prepare(tmp_path)
    monkeypatch.setattr(image, 'Neo', Mock(side_effect=AssertionError('should not open browser')))
    assert image.recover_pending(tmp_path, 'Q2', 'Different shot') is None


def test_bad_download_never_becomes_saved_art(tmp_path, monkeypatch):
    prepare(tmp_path)
    browser(monkeypatch)
    monkeypatch.setattr(image, 'fetch', lambda _n, _p, dst: dst.write_text('bad image'))
    rec = image.recover_pending(tmp_path, 'Q2', PROMPT)
    assert rec['waiting'] and not rec['images']
    assert not (tmp_path / 'art/inbox/Q2.png').exists()


def test_art_resumes_at_pending_shot_even_with_full_budget(tmp_path, monkeypatch):
    (tmp_path / 'art/inbox').mkdir(parents=True)
    (tmp_path / 'art/raw').mkdir()
    for key in ('sheet','Q1'):
        picture(tmp_path / 'art/inbox' / f'{key}.png')
        write_json(tmp_path / 'art/raw' / f'20261203-{key}.json', {'sent': True})
    write_json(tmp_path / 'art_plan.json', {'cast':[{'name':'VICTOR','look':'wears a blue coat'}],
        'scenes':{'Q1':{'prompt':'one'}, 'Q2':{'prompt':'two'}}})
    write_json(tmp_path / 'script.json', {'chapters':[{'id':'opening','art':['Q1','Q2']}]})
    ctx=SimpleNamespace(dir=tmp_path, stage={'id':'art'}, cfg=SimpleNamespace(studio_dir=tmp_path))
    monkeypatch.setattr(comic,'_budget',lambda _:{'images':2,'clips':3})
    monkeypatch.setattr(comic,'_tidy_chats',lambda _:None)
    draw=Mock(side_effect=AssertionError('duplicate request'))
    monkeypatch.setattr(image,'draw',draw)
    answers = iter([False,True])
    def recover(ep,key,text):
        assert key=='Q2'
        done=next(answers)
        if done:
            picture(ep/'art/inbox/Q2.png')
        return {'images':[{'file':'inbox/Q2.png'}] if done else [], 'error':'', 'chat':URL,
                'refused':False, 'limit':False, 'waiting':not done}
    monkeypatch.setattr(image,'recover_pending',recover)
    q1=(tmp_path/'art/inbox/Q1.png').read_bytes()
    with pytest.raises(Wait,match='Q2'):
        comic.art(ctx)
    assert comic.art(ctx)=='2/2 pictures'
    assert (tmp_path/'art/inbox/Q1.png').read_bytes()==q1
    draw.assert_not_called()


def test_picture_states_ignore_prompt_and_distinguish_empty_reply_from_active():
    blank = ('region "Conversation"\n'
             '- heading "You said:"\n- paragraph "Generating image"\n'
             '- heading "ChatGPT said:"\n- heading "Latest response"\n'
             '- form\n- textbox "Ask ChatGPT"\n- button "Start Voice"')
    assert image.picture_state(blank) == 'blank'
    assert image.picture_state(blank.replace('Start Voice', 'Stop generating')) == 'active'
    assert image.picture_state(blank.replace('- form', '- button "Generated image 1"\n- form')) == 'ready'
    assert image.picture_state(blank.replace('- form', '- paragraph "You reached your image generation limit"\n- form')) == 'limit'
    assert image.picture_state(blank.split('- heading "ChatGPT said:"')[0]) == 'unconfirmed'


def test_blank_reply_requires_two_uninterrupted_minutes():
    timer = image.BlankReplyTimer()
    assert not timer.stalled('blank', 0)
    assert not timer.stalled('blank', 119)
    assert not timer.stalled('active', 120)
    assert not timer.stalled('blank', 121)
    assert not timer.stalled('blank', 240)
    assert timer.stalled('blank', 241)
    assert not timer.stalled('ready', 242)


def test_similarity_refusal_is_terminal_for_the_same_prompt(tmp_path, monkeypatch):
    path = prepare(tmp_path)
    n = browser(monkeypatch)
    warning = ("We're so sorry, but the image we created may violate our guardrails concerning "
               "similarity to third-party content.")
    monkeypatch.setattr(image,'snap',lambda *_: 'region "Conversation"\n'
                        '- heading "ChatGPT said:"\n- paragraph "' + warning + '"\n- form\n')
    first=image.recover_pending(tmp_path,'Q2',PROMPT)
    assert first['refused'] and not first['waiting'] and 'similarity to third-party' in first['error']
    assert read_json(path)==first
    assert image.recover_pending(tmp_path,'Q2',PROMPT)==first
    assert n.run.call_count==1
    assert image.recover_pending(tmp_path,'Q2','A genuinely new composition') is None


def test_completed_response_toolbar_is_not_a_picture_or_text_reply():
    snapshot=('region "Conversation"\n- heading "ChatGPT said:"\n'
              '- button "Copy" [ref=e105]\n- button "Read aloud" [ref=e106]\n'
              '- button "Share" [ref=e107]\n- button "More actions" [collapsed]\n'
              '- heading "Latest response"\n- form\n- textbox "Ask ChatGPT"')
    assert image.picture_state(snapshot)=='blank'
    assert image.picture_state(snapshot.replace('- form','- img "Preview"\n- form'))=='unconfirmed'


def test_image_only_reply_without_assistant_heading_is_ready():
    first = ('region "Conversation"\n- heading "You said:"\n'
             '- button "User attachment"\n- button "Generated image 1"\n')
    assert image.picture_state(first + '- form\n- textbox "Ask ChatGPT"') == 'ready'
    assert image.picture_state(first + '- heading "You said:"\n- form\n- textbox "Ask ChatGPT"') != 'ready'


@pytest.mark.parametrize('rate_limited', [False, True])
def test_bulk_pictures_use_four_tabs_without_exceeding_budget_or_starting_a_second_limited_wave(
        tmp_path, monkeypatch, rate_limited):
    from threading import Barrier, Lock
    from studio.limits import LimitError

    keys = [f'P{i}' for i in range(8)]
    raw = tmp_path / 'art/raw'
    inbox = tmp_path / 'art/inbox'
    inbox.mkdir(parents=True)
    picture(inbox / 'sheet.png')
    write_json(raw / 'sheet.json', {'sent': True})
    write_json(tmp_path / 'script.json', {'chapters': [{'id': 'first', 'art': keys}]})
    write_json(tmp_path / 'art_plan.json', {
        'cast': [{'name': 'Artist', 'look': 'Round glasses'}],
        'scenes': {key: {'characters': [], 'prompt': key} for key in keys},
    })
    monkeypatch.setattr(comic, '_budget', lambda _: {'images': 6, 'clips': 0, 'picture_concurrency': 4})
    monkeypatch.setattr(comic, '_tidy_chats', lambda _: None)
    monkeypatch.setattr(image, 'recover_pending', lambda *args: None)
    wave = Barrier(4)
    lock = Lock()
    calls = []

    def draw(folder, key, *args, **kwargs):
        assert folder == tmp_path
        with lock:
            calls.append(key)
            position = len(calls)
        if position <= 4:
            wave.wait(timeout=5)
        limited = rate_limited and position == 1
        write_json(raw / f'{key}.json', {'sent': True})
        if not limited:
            picture(inbox / f'{key}.png')
        return {'images': [] if limited else [{'file': f'inbox/{key}.png'}],
                'error': 'account limit' if limited else '', 'chat': '', 'limit': limited}

    monkeypatch.setattr(image, 'draw', draw)
    ctx = SimpleNamespace(dir=tmp_path, cfg=SimpleNamespace(studio_dir=tmp_path), stage={'id': 'art'})
    if rate_limited:
        with pytest.raises(LimitError):
            comic.art(ctx)
    else:
        comic.art(ctx)
    assert set(calls[:4]) == set(keys[:4])
    assert len(calls) == (4 if rate_limited else 5)
    assert len(list(raw.glob('*.json'))) == len(calls) + 1


def test_four_images_serialize_browser_setup_but_wait_in_parallel(tmp_path, monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier

    waiting = Barrier(4)
    preparing = set()
    next_page = iter(range(1, 5))

    class Browser:
        def run(self, code):
            if 'browser.open' in code:
                assert not preparing
                self.page = next(next_page)
                preparing.add(self.page)
                return self.page
            return True

        def call(self, name, _args):
            if name == 'upload':
                assert preparing == {self.page}

    def composer(_browser, page, label, _action, _value=None):
        assert preparing == {page}
        if label == 'button "Send"':
            preparing.remove(page)
        return True

    def snapshot(_browser, page):
        if page in preparing:
            return ('button "Add files and more" [ref=e5]\ntextbox "Ask ChatGPT" [ref=e6]: "\\n"\n'
                    'button "Add photos & files" [ref=e7]\nbutton "Remove reference"')
        waiting.wait(timeout=5)
        return 'region "Conversation"\nheading "ChatGPT said:"\nbutton "Generated image 1"'

    monkeypatch.setattr(image, 'Neo', Browser)
    monkeypatch.setattr(image, '_composer', composer)
    monkeypatch.setattr(image, 'snap', snapshot)
    monkeypatch.setattr(image, '_tab_chat', lambda *_: URL)
    monkeypatch.setattr(image, '_save_image', lambda _browser, _page, dest: picture(dest))
    monkeypatch.setattr(image, 'time', SimpleNamespace(
        time=image.time.time, strftime=image.time.strftime, monotonic=image.time.monotonic, sleep=lambda _: None))
    with ThreadPoolExecutor(max_workers=4) as pool:
        receipts = list(pool.map(
            lambda i: image.draw(tmp_path, f'A{i}', PROMPT, [tmp_path/'ref.png'], keep_chat=True),
            range(1, 5),
        ))
    assert all(rec['sent'] and len(rec['images']) == 1 for rec in receipts)


EMPTY = '- form\n  - button "Add files and more" [ref=e5]\n  - textbox "Ask ChatGPT" [ref=e6]: "\\n"'
DRAFT = '- form\n  - button "Add files and more" [ref=e5]\n  - textbox "Ask ChatGPT" [ref=e6]: "Create an image. old A1 prompt"'


def scripted(monkeypatch, pages):
    """A browser whose composer shows each snapshot in turn (the last one repeats)."""
    shown = list(pages)
    monkeypatch.setattr(image, 'snap', lambda *_: shown.pop(0) if len(shown) > 1 else shown[0])
    monkeypatch.setattr(image, 'time', SimpleNamespace(
        time=image.time.time, strftime=image.time.strftime, monotonic=image.time.monotonic, sleep=lambda _: None))
    return Mock()


def test_restored_draft_is_cleared_before_attaching(monkeypatch):
    n = scripted(monkeypatch, [DRAFT, EMPTY])
    image._clear_composer(n, 7, attach=True)
    code = n.run.call_args.args[0]
    assert "click('e6')" in code and 'Control+a' in code and 'Delete' in code and 'Send' not in code


def test_leftover_attachment_is_removed_and_late_attach_button_is_awaited(monkeypatch):
    leftover = EMPTY + '\n  - button "Remove old.png" [ref=e9]'
    late = '- form\n  - button "Add files and more" [disabled] [ref=e5]\n  - textbox "Ask ChatGPT" [ref=e6]: "\\n"'
    clicks = []
    monkeypatch.setattr(image, 'click', lambda _n, _page, r: clicks.append(r))
    n = scripted(monkeypatch, ['', late, leftover, EMPTY])
    image._clear_composer(n, 7, attach=True)
    assert clicks == ['e9'] and not n.run.called


def test_composer_that_never_clears_is_a_presubmit_failure(monkeypatch):
    n = scripted(monkeypatch, [DRAFT])
    with pytest.raises(RuntimeError, match='old unsent prompt.*no picture request was sent'):
        image._clear_composer(n, 7, attach=False, seconds=0)


def test_draft_that_cannot_be_cleared_never_sends_or_charges(tmp_path, monkeypatch):
    n = scripted(monkeypatch, [DRAFT])
    n.run.return_value = 7
    monkeypatch.setattr(image, 'Neo', lambda: n)
    monkeypatch.setattr(image, 'SETUP_SECONDS', 0)
    sent = []
    monkeypatch.setattr(image, '_composer', lambda *a, **k: sent.append(a[2]) or True)
    rec = image.draw(tmp_path, 'A8', PROMPT, [])
    assert rec['sent'] is False and not rec['images'] and 'no picture request was sent' in rec['error']
    assert sent == []
    closed = [c for c in n.call.call_args_list if c.args[0] == 'tabs' and c.args[1].get('action') == 'close']
    assert closed



COVERED = RuntimeError('Could not fill e99: Element e99 (textbox "Ask ChatGPT") is covered by <div.flex>; no click was sent.')


def test_covered_prompt_box_is_erased_and_filled_again_before_any_send(monkeypatch):
    n = scripted(monkeypatch, [DRAFT])
    calls = []

    def composer(_n, _page, label, action, value=None):
        calls.append((label, action))
        if len(calls) == 1:
            raise COVERED
        return True

    monkeypatch.setattr(image, '_composer', composer)
    image._fill_prompt(n, 7, PROMPT)
    assert calls == [(image.COMPOSER, 'fill'), (image.COMPOSER, 'fill')]
    assert 'Control+a' in n.run.call_args.args[0]


def test_prompt_box_that_stays_covered_is_a_presubmit_failure(monkeypatch):
    n = scripted(monkeypatch, [EMPTY])
    monkeypatch.setattr(image, '_composer', Mock(side_effect=COVERED))
    with pytest.raises(RuntimeError, match='covered by an old unsent prompt; no picture request was sent'):
        image._fill_prompt(n, 7, PROMPT)


def test_other_browser_errors_are_not_retried(monkeypatch):
    n = scripted(monkeypatch, [EMPTY])
    composer = Mock(side_effect=RuntimeError('Interrupted: the person took over this page'))
    monkeypatch.setattr(image, '_composer', composer)
    with pytest.raises(RuntimeError, match='took over'):
        image._fill_prompt(n, 7, PROMPT)
    assert composer.call_count == 1


def test_a_set_aside_picture_with_no_budget_left_keeps_its_earlier_version(tmp_path, monkeypatch):
    (tmp_path / 'art/inbox').mkdir(parents=True)
    (tmp_path / 'art/raw').mkdir()
    (tmp_path / 'art/replaced').mkdir()
    for key in ('sheet', 'Q1'):
        picture(tmp_path / 'art/inbox' / f'{key}.png')
        write_json(tmp_path / 'art/raw' / f'20261203-{key}.json', {'sent': True})
    picture(tmp_path / 'art/replaced/Q2-videoreview2-20261204-162127-Q2.png')
    write_json(tmp_path / 'art_plan.json', {'cast': [{'name': 'VICTOR', 'look': 'wears a blue coat'}],
                                            'scenes': {'Q1': {'prompt': 'one'}, 'Q2': {'prompt': 'two'}}})
    write_json(tmp_path / 'script.json', {'chapters': [{'id': 'opening', 'art': ['Q1', 'Q2']}]})
    ctx = SimpleNamespace(dir=tmp_path, stage={'id': 'art'}, cfg=SimpleNamespace(studio_dir=tmp_path))
    monkeypatch.setattr(comic, '_budget', lambda _: {'images': 2, 'clips': 3})
    monkeypatch.setattr(comic, '_tidy_chats', lambda _: None)
    monkeypatch.setattr(image, 'recover_pending', lambda *a: None)
    monkeypatch.setattr(image, 'draw', Mock(side_effect=AssertionError('over budget')))
    assert comic.art(ctx) == '2/2 pictures'                     # never a gap the neighbours have to cover
    assert (tmp_path / 'art/inbox/Q2.png').read_bytes() == (
        tmp_path / 'art/replaced/Q2-videoreview2-20261204-162127-Q2.png').read_bytes()


def test_every_picture_is_checked_and_a_flawed_one_redrawn_and_checked_again(tmp_path, monkeypatch):
    (tmp_path / 'art/inbox').mkdir(parents=True)
    (tmp_path / 'art/raw').mkdir()
    for key in ('sheet', 'Q1', 'Q2'):
        picture(tmp_path / 'art/inbox' / f'{key}.png')
        write_json(tmp_path / 'art/raw' / f'20261203-{key}.json', {'sent': True})
    write_json(tmp_path / 'art_plan.json', {'cast': [{'name': 'VICTOR', 'look': 'wears a blue coat'}],
                                            'scenes': {'Q1': {'prompt': 'one'}, 'Q2': {'prompt': 'a book'}}})
    write_json(tmp_path / 'script.json', {'chapters': [{'id': 'c1', 'title': 'Books', 'art': ['Q1', 'Q2'],
                                                        'text': 'Doom rises. He writes a book.',
                                                        'cues': {'Q1': 'Doom rises', 'Q2': 'writes a book'}}]})
    ctx = SimpleNamespace(dir=tmp_path, stage={'id': 'art'},
                          cfg=SimpleNamespace(studio_dir=tmp_path, on=lambda name: name == 'picture_check'))
    monkeypatch.setattr(comic, '_budget', lambda _: {'images': 10, 'clips': 3})
    monkeypatch.setattr(comic, '_tidy_chats', lambda _: None)
    monkeypatch.setattr(comic, '_sheet_strips', lambda *a: {})
    monkeypatch.setattr(image, 'recover_pending', lambda *a: None)
    asked = []

    briefs = []

    def ask(prompt, check, **kw):
        keys = [k for k in ('Q1', 'Q2') if f'- {k}:' in prompt]
        if 'brief: "' in prompt:                   # the brief check before drawing: Q2's brief is rewritten
            briefs.append(keys)
            answer = {k: {'ok': False, 'prompt': 'Victor writing at a desk, the page blank.', 'why': 'book as subject'}
                      for k in keys}
            assert check(answer) == []
            return answer
        asked.append(keys)
        assert 'narration: "He writes a book."' in prompt or 'Q2' not in keys
        answer = {k: {'ok': k != 'Q2', 'problem': 'text', 'fix': 'Draw the book with a blank cover.'} for k in keys}
        assert check(answer) == []
        return answer
    monkeypatch.setattr(comic, '_ask', ask)
    sent = []

    def draw(ep, key, text, refs, **kw):
        sent.append((key, text))
        Image.new('RGB', (64, 40), (200, 10 * len(sent), 10)).save(Path(ep) / 'art/inbox' / f'{key}.png')
        return {'images': [{'file': f'inbox/{key}.png'}], 'error': '', 'chat': URL, 'refused': False,
                'limit': False, 'waiting': False}
    monkeypatch.setattr(image, 'draw', draw)
    assert comic.art(ctx) == '2/2 pictures'
    # the redraw is checked again; a flaw that repeats is redrawn once more, never a third time
    assert [k for k, _ in sent] == ['Q2', 'Q2'] and 'blank cover' in sent[0][1]
    assert briefs == [['Q2']] and 'Victor writing at a desk' in sent[0][1]   # drawn from the checked brief, kept
    assert 'Victor writing at a desk' in sent[1][1]
    assert list((tmp_path / 'art/replaced').glob('Q2-picturecheck-*'))           # the old one kept, not deleted
    assert asked == [['Q1', 'Q2'], ['Q2'], ['Q2']]
    asked.clear()
    assert comic.art(ctx) == '2/2 pictures' and asked == [] and len(sent) == 2   # unchanged pictures: no new check


def test_flagged_pictures_without_budget_hold_the_video_before_the_render(tmp_path, monkeypatch):
    (tmp_path / 'art/inbox').mkdir(parents=True)
    (tmp_path / 'art/raw').mkdir()
    for key in ('sheet', 'Q1', 'Q2'):
        picture(tmp_path / 'art/inbox' / f'{key}.png')
        write_json(tmp_path / 'art/raw' / f'20261203-{key}.json', {'sent': True})
    write_json(tmp_path / 'art_plan.json', {'cast': [{'name': 'VICTOR', 'look': 'wears a blue coat'}],
                                            'scenes': {'Q1': {'prompt': 'one'}, 'Q2': {'prompt': 'a book'}}})
    write_json(tmp_path / 'script.json', {'chapters': [{'id': 'c1', 'title': 'Books', 'art': ['Q1', 'Q2'],
                                                        'text': 'Doom rises. He writes a book.',
                                                        'cues': {'Q1': 'Doom rises', 'Q2': 'writes a book'}}]})
    ctx = SimpleNamespace(dir=tmp_path, stage={'id': 'art'},
                          cfg=SimpleNamespace(studio_dir=tmp_path, on=lambda name: name == 'picture_check'))
    monkeypatch.setattr(comic, '_budget', lambda _: {'images': 3, 'clips': 3})     # all three already used
    monkeypatch.setattr(comic, '_tidy_chats', lambda _: None)
    monkeypatch.setattr(comic, '_sheet_strips', lambda *a: {})
    monkeypatch.setattr(image, 'recover_pending', lambda *a: None)
    monkeypatch.setattr(comic, '_ask', lambda prompt, check, **kw: {
        k: {'ok': k != 'Q2', 'problem': 'text', 'fix': 'Draw the book with a blank cover.', 'prompt': 'new brief'}
        for k in ('Q1', 'Q2') if f'- {k}:' in prompt})
    monkeypatch.setattr(image, 'draw', Mock(side_effect=AssertionError('no budget left')))
    with pytest.raises(comic.Hold, match='picture allowance is used up'):
        comic.art(ctx)
    assert (tmp_path / 'art/inbox/Q2.png').is_file()                              # the old version is back
    assert 'Q2' in (read_json(tmp_path / 'art' / comic.PICTURE_CHECK) or {})['pending']   # redrawn first next time


def test_a_flagged_picture_is_still_redrawn_after_the_art_step_stopped(tmp_path, monkeypatch):
    (tmp_path / 'art/inbox').mkdir(parents=True)
    picture(tmp_path / 'art/inbox/Q2.png')
    write_json(tmp_path / 'art' / comic.PICTURE_CHECK, {'checked': {'Q2': comic._sha(tmp_path / 'art/inbox/Q2.png')},
                                                       'redrawn': ['Q2'], 'pending': {'Q2': 'text: blank cover'}})
    ctx = SimpleNamespace(dir=tmp_path, stage={'id': 'art'})
    monkeypatch.setattr(comic, '_ask', Mock(side_effect=AssertionError('already checked')))
    assert comic._check_pictures(ctx, {'chapters': []}, {'scenes': {}}, ['Q2']) == {'Q2': 'text: blank cover'}


def test_unchecked_briefs_and_pictures_are_never_used_the_art_step_pauses(tmp_path, monkeypatch):
    (tmp_path / 'art/inbox').mkdir(parents=True)
    picture(tmp_path / 'art/inbox/Q2.png')
    ctx = SimpleNamespace(dir=tmp_path, stage={'id': 'art'})
    sc = {'chapters': [{'id': 'c1', 'title': 'Books', 'art': ['Q2'], 'text': 'He writes.', 'cues': {'Q2': 'writes'}}]}
    monkeypatch.setattr(comic, '_ask', Mock(side_effect=RuntimeError('AI call failed')))
    with pytest.raises(Wait, match='brief check is unavailable'):
        comic._sharpen_briefs(ctx, sc, {'scenes': {'Q2': {'prompt': 'a book'}}}, ['Q2'])
    with pytest.raises(Wait, match='picture check is unavailable'):
        comic._check_pictures(ctx, sc, {'scenes': {'Q2': {'prompt': 'a book'}}}, ['Q2'])


def test_a_picture_chatgpt_never_received_is_tried_again():
    assert comic.BROWSER_DOWN.search('ChatGPT was not ready: the composer did not load; no picture request was sent')
