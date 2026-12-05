"""Episode illustration through the owner's signed-in ChatGPT web chat (BrowserOS neo) - the ONLY picture route
(owner, 3 Dec 2026: ChatGPT chat has no limit; never Codex for pictures, its work profile has a limit). One image per request, a fresh chat each time, no automatic regeneration; gated by AUTHORIZATION.json and
receipted in art/raw/ and outputs/Comic/calls.jsonl (host chatgpt-web-chat).
  chatgpt_image.py <episode dir> <key>      (prompts come from <episode>/art/generate.py STYLE/CAST/SCENES)"""
from contextlib import suppress
import hashlib
import json
import re
import shutil
import sys
import tempfile
from threading import Lock
import time
from pathlib import Path
from urllib.parse import urlsplit

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'agency_management'))
from neo_transport import Neo  # noqa: E402
import gate  # noqa: E402

_BROWSER_INTERACTION = Lock()

REF = re.compile(r'\[ref=(e\d+)\]')
SIMILARITY_REFUSAL = re.compile(r'guardrails concerning similarity|similarity to third[- ]party content',
                               re.IGNORECASE)
REFUSAL_MESSAGE = 'ChatGPT declined the image; no duplicate was sent'
SIMILARITY_MESSAGE = 'ChatGPT declined the image for similarity to third-party content; no duplicate was sent'


def snap(n, page):
    return n.run(f"const p=browser.page({page});return (await p.snapshot({{mode:'interactive'}})).text;")


def conversation(text):
    """Only the open conversation (the sidebar lists other chats whose names and links must not be matched)."""
    i = text.find('region "Conversation"')
    return text[i:] if i >= 0 else ''


def ref(text, pattern):
    line = next((x for x in text.split('\n') if re.search(pattern, x)), None)
    if not line:
        raise RuntimeError(f'not on page: {pattern}')
    return REF.search(line).group(1)


def click(n, page, r):
    n.run(f"const p=browser.page({page});await p.snapshot({{mode:'interactive'}});await p.click('{r}');return 1;")


def _composer(n, page, pattern, action, value=None):
    """Resolve the control and act on the same BrowserOS snapshot."""
    argument = '' if value is None else ', ' + json.dumps(value)
    return n.run(
        f"const p=browser.page({page});"
        "const {text}=await p.snapshot({mode:'interactive'});"
        f"const line=text.split('\\n').find(x=>x.includes({json.dumps(pattern)})"
        " && !x.includes('[disabled]'));"
        "const match=line?.match(/\\[ref=(e[0-9]+)\\]/);"
        "if(!match)return false;"
        f"await p.{action}(match[1]{argument});return true;"
    )


SETUP_SECONDS = 25
COMPOSER = 'textbox "Ask ChatGPT"'


def _draft(snapshot):
    """Text already in the composer ('' when empty), or None while the composer is not on the page."""
    line = next((x for x in snapshot.split('\n') if COMPOSER in x), None)
    if line is None:
        return None
    m = re.search(r'\]: "(.*)"\s*$', line)
    return m.group(1).replace('\\n', '').strip() if m else ''


def _erase(n, page, snapshot):
    """Select and delete the composer's text (attachments stay)."""
    r = ref(snapshot, re.escape(COMPOSER))
    n.run(f"const p=browser.page({page});await p.click('{r}');"
          "await p.press('Control+a');await p.press('Delete');return 1;")


def _fill_prompt(n, page, text, tries=3):
    """Fill the prompt. ChatGPT can restore an old draft late, after the composer was cleared; the grown composer
    then covers the textbox and BrowserOS refuses the fill before typing anything. Erase the text and retry."""
    for attempt in range(tries):
        try:
            if _composer(n, page, COMPOSER, 'fill', text):
                return
            problem = 'the composer is unavailable'
        except RuntimeError as exc:
            if not re.search(r'is covered by|is detached|no visible click area', str(exc)):
                raise
            problem = 'the composer was covered by an old unsent prompt'
        if attempt + 1 < tries:
            time.sleep(1.5)
            with suppress(RuntimeError):
                s = snap(n, page)
                if _draft(s):
                    _erase(n, page, s)
    raise RuntimeError(f'ChatGPT was not ready: {problem}; no picture request was sent')


def _clear_composer(n, page, attach, seconds=None):
    """Wait for a usable, empty composer before any attachment or prompt.
    A new ChatGPT chat restores the last prompt (often the picture another tab just sent) as an unsent draft;
    the long draft grows the composer until its own toolbar covers the textbox, so the next fill is refused.
    Only the composer's own text and attachments are cleared; nothing is sent."""
    deadline = time.monotonic() + (SETUP_SECONDS if seconds is None else seconds)
    problem = 'the composer did not load'
    while True:
        s = snap(n, page)
        draft = _draft(s)
        form = s[s.find('- form'):] if '- form' in s else ''
        leftovers = REF.findall('\n'.join(x for x in form.split('\n') if 'button "Remove ' in x))
        attach_ready = not attach or any('button "Add files and more"' in x and '[disabled]' not in x
                                         for x in s.split('\n'))
        if draft == '' and not leftovers and attach_ready:
            return
        if draft:
            problem = 'an old unsent prompt stayed in the composer'
            _erase(n, page, s)
        elif leftovers:
            problem = 'old attachments stayed in the composer'
            click(n, page, leftovers[0])
        elif draft is not None:
            problem = 'the attachment button did not become ready'
        if time.monotonic() >= deadline:
            raise RuntimeError(f'ChatGPT was not ready: {problem}; no picture request was sent')
        time.sleep(1)


def fetch(n, page, dst, tries=3):
    """Open the generated image's viewer and download it; retried, since a download can time out."""
    err = None
    for _ in range(tries):
        try:
            s = snap(n, page)
            if 'Image 1 is better' in s:            # A/B comparison: keep image 1 (no regeneration)
                click(n, page, ref(s, r'Image 1 is better'))
                time.sleep(3)
                s = snap(n, page)
            if 'button "Close viewer"' not in s:
                click(n, page, ref(s, r'(?i)button "Generated image(?: [0-9]+)?"'))
                time.sleep(2)
            s = snap(n, page)
            if re.search(r'button "Download" \[collapsed\]', s):   # a series: Download opens a menu
                click(n, page, ref(s, r'button "Download"'))
                time.sleep(1.5)
                d = n.call('download', {'page': page, 'ref': ref(snap(n, page), r'menuitem "Download image"')})
            else:
                d = n.call('download', {'page': page, 'ref': ref(s, r'button "Download"')})
            shutil.move(d['path'], dst)
            return
        except Exception as exc:                # noqa: BLE001
            err = exc
            n.run(f"const p=browser.page({page});await p.press('Escape');return 1;")
            time.sleep(3)
    raise err


def durable_chat(url):
    """A browser-local placeholder is not an address that survives reopening."""
    if not isinstance(url, str):
        return ''
    try:
        parsed = urlsplit(url)
    except ValueError:
        return ''
    if (parsed.scheme != 'https' or parsed.netloc != 'chatgpt.com' or parsed.query
            or parsed.fragment or not re.fullmatch(r'/c/[a-zA-Z0-9-]{12,80}', parsed.path)):
        return ''
    return url


def _tab_chat(n, page):
    return durable_chat(next((t['url'] for t in n.call('tabs', {'action': 'list'})['pages']
                              if t['page'] == page), ''))


def _receipt(path, rec):
    tmp = None
    try:
        with tempfile.NamedTemporaryFile(mode='w', dir=path.parent, prefix='.picture-', delete=False,
                                         encoding='utf-8') as out:
            tmp = Path(out.name)
            json.dump(rec, out, indent=1)
        tmp.replace(path)
    finally:
        if tmp is not None:
            tmp.unlink(missing_ok=True)


def _ready(snapshot):
    return bool(re.search(r'button "(?:Generated image(?: [0-9]+)?|Image 1 is better)"', conversation(snapshot), re.IGNORECASE))


def picture_state(snapshot):
    """Classify just the assistant response, never the user prompt or sidebar."""
    conv = conversation(snapshot)
    # Scope image-only replies to the latest prompt. Some views omit the
    # assistant heading, even though the generated-image button is present.
    _, user_heading, latest = conv.rpartition('heading "You said:"')
    turn = latest if user_heading else conv
    _, assistant_heading, reply = turn.rpartition('heading "ChatGPT said:"')
    if not (assistant_heading or user_heading):
        return 'unconfirmed'
    response, _, composer = (reply if assistant_heading else turn).partition('- form')
    if SIMILARITY_REFUSAL.search(response):
        return 'similarity_refused'
    if _ready('region "Conversation"' + response):
        return 'ready'
    if re.search(r'violate our content polic|can.t help with|unable to generate', response, re.IGNORECASE):
        return 'refused'
    if LIMIT.search(response):
        return 'limit'
    if GEN_FAILED.search(response):              # ChatGPT gave up on this picture (no reason given): no image is coming
        return 'failed'
    if re.search(r'button "Stop(?: streaming| generating| response)?"', response + composer, re.IGNORECASE):
        return 'active'
    # A ready composer plus a response header with no reply body is not active generation.
    if composer and 'textbox "Ask ChatGPT"' in composer:
        chrome = re.compile(r'^\s*- button "(?:Copy|Copy response|Read aloud|Share|More actions|Good response|Bad response)"')
        meaningful = [line for line in response.splitlines() if not chrome.match(line) and re.search(
            r'^\s*- (?:paragraph|text|img|status|alert|button)\b', line)]
        if not meaningful:
            return 'blank'
    return 'unconfirmed'


class BlankReplyTimer:
    def __init__(self, seconds=120):
        self.seconds = seconds
        self.since = None

    def stalled(self, state, now):
        if state != 'blank':
            self.since = None
            return False
        if self.since is None:
            self.since = now
        return now - self.since >= self.seconds


def _save_image(n, page, dst):
    from PIL import Image
    with tempfile.TemporaryDirectory(prefix='.picture-', dir=dst.parent) as scratch:
        candidate = Path(scratch) / 'download.png'
        fetch(n, page, candidate)
        with Image.open(candidate) as img:
            img.verify()
        candidate.replace(dst)


def _limit_over(rec):
    """The reset time ChatGPT gave for its limit has passed (no time given: three hours after the request)."""
    import datetime as dt
    try:
        until = dt.datetime.fromisoformat(str(rec.get('limit_until') or ''))
    except ValueError:
        stem = str(rec.get('stem') or '')[:15]
        try:
            until = dt.datetime.strptime(stem, '%Y%m%d-%H%M%S') + dt.timedelta(hours=3)
        except ValueError:
            return False
    return dt.datetime.now() >= until


def recover_pending(ep, key, text):
    """Recover the latest matching sent request, never post another one here."""
    ep = Path(ep)
    if not re.fullmatch(r'[A-Za-z0-9_-]{1,32}', key):
        raise ValueError('invalid picture key')
    prompt_hash = hashlib.sha256(text.encode()).hexdigest()
    for path in sorted((ep / 'art/raw').glob(f'*-{key}.json'), reverse=True):
        try:
            rec = json.loads(path.read_text())
        except (ValueError, OSError):
            continue
        if (not isinstance(rec, dict) or rec.get('prompt_sha256') != prompt_hash
                or rec.get('images') or not rec.get('sent') or rec.get('host') == 'codex-image'):
            continue                             # a Codex request is collected by codex_image.recover_pending
        if rec.get('failed') or (rec.get('limit') and _limit_over(rec)):
            continue                             # no picture is coming from that request: a new one may be sent
        if rec.get('refused') or rec.get('limit'):
            return rec
        counts = rec.get('recovery_checks', 0)
        checks = (counts if type(counts) is int and 0 <= counts <= 999 else 0) + 1
        rec['recovery_checks'] = checks
        url = durable_chat(rec.get('chat'))
        if not url:
            rec.update(error='The earlier picture has no reopenable ChatGPT conversation; no duplicate was sent',
                       waiting=False)
            _receipt(path, rec)
            return rec
        _receipt(path, rec)
        n = Neo()
        page = n.run(f"const p=await browser.open({json.dumps(url)});await p.waitForTime(3000);return p.id;")
        dst = ep / 'art/inbox' / f'{key}.png'
        try:
            state, shot = 'unconfirmed', ''
            for _ in range(6):                   # a reopened chat shows a placeholder for a few seconds
                if _tab_chat(n, page) != url:
                    break
                shot = snap(n, page)
                state = picture_state(shot)
                if state != 'unconfirmed':
                    break
                time.sleep(3)
            if state == 'limit':                 # no picture was made: ChatGPT's own limit (it says when it resets)
                rec.update(error='ChatGPT picture limit reached - no image', limit=True,
                           limit_until=limit_until(shot), waiting=False)
            elif state == 'failed':
                rec.update(error=FAILED_MESSAGE, failed=True, waiting=False)
            elif state == 'ready':
                _save_image(n, page, dst)
                rec.update(images=[{'file': f'inbox/{key}.png', 'sha256': hashlib.sha256(dst.read_bytes()).hexdigest()}],
                           returncode=0, error='', recovered=time.strftime('%H%M%S'), waiting=False)
            elif state in ('refused', 'similarity_refused'):
                rec.update(error=SIMILARITY_MESSAGE if state == 'similarity_refused' else REFUSAL_MESSAGE,
                           refused=True, waiting=False)
            else:
                message = ('ChatGPT still shows a blank reply; no duplicate was sent' if state == 'blank'
                           else 'The original picture is not available; no duplicate was sent')
                rec.update(error=message, waiting=checks < 3)
        except (OSError, RuntimeError, ValueError):
            rec.update(error='Could not download the original picture; no duplicate was sent', waiting=checks < 3)
        finally:
            with suppress(Exception):
                n.call('tabs', {'action': 'close', 'page': page})
        _receipt(path, rec)
        return rec
    return None


def recover(ep, key):
    """Download an existing generation without sending a new prompt."""
    ep = Path(ep).resolve()
    if not re.fullmatch(r'[A-Za-z0-9_-]{1,32}', key):
        raise ValueError('invalid picture key')
    paths = sorted((ep / 'art/raw').glob(f'*-{key}.prompt.txt'))
    if not paths:
        raise RuntimeError('no original picture request to recover')
    rec = recover_pending(ep, key, paths[-1].read_text())
    if not rec or not rec.get('images'):
        raise RuntimeError((rec or {}).get('error') or 'no recoverable picture')
    print(key, 'recovered')


def main(ep, key):
    """Episode-script mode: the prompt comes from <ep>/art/generate.py (STYLE, CAST, SCENES)."""
    ep = Path(ep).resolve()
    sys.path.insert(0, str(ep / 'art'))
    import generate as G
    gate.check(ep, 'images')
    body, with_sheet = G.SCENES[key]
    shape = getattr(G, 'ASPECT', 'vertical 2:3 (1024x1536)')       # long-form episodes: 'landscape 3:2 (1536x1024)'
    text = (f'Create an image. Generate exactly ONE image, {shape}. Do not ask questions.\n\n'
            + G.STYLE + '\n\n' + ('' if key == 'sheet' else
                                   ('CAST: match the attached CHARACTER REFERENCE exactly (faces, hair, build, clothes). '
                                    'Draw only the characters this scene names.' if isinstance(with_sheet, str)
                                    else G.CAST) + '\n\n') + body)
    refs = [ep / 'art/refs/style-closeup.png', ep / 'art/refs/style-street.png']
    if isinstance(with_sheet, str):        # a crop of the sheet with only this scene's characters
        refs.append(ep / 'art/refs' / with_sheet)
    elif with_sheet:
        refs.append(ep / 'art/inbox/sheet.png')
    rec = draw(ep, key, text, refs, ledger=ep.parent / 'calls.jsonl')
    print(key, 'ok' if rec['images'] else 'NO IMAGE', rec['seconds'], rec['error'])


def delete_chat(n, page):
    """Delete the conversation open in `page` (the chat's own header menu: Chat actions -> Delete -> confirm).
    Only ever called on a chat the factory opened itself."""
    for _ in range(2):                          # close the picture viewer / any menu that covers the header
        n.run(f"const p=browser.page({page});await p.press('Escape');await p.waitForTime(600);return 1;")
    s = snap(n, page)
    main = s[s.find('\n- main'):] if '\n- main' in s else s
    click(n, page, ref(main, r'button "Chat actions"'))
    time.sleep(1.2)
    click(n, page, ref(snap(n, page), r'menuitem "Delete"'))
    time.sleep(1.2)
    s = snap(n, page)
    if 'checkbox "Also delete files uploaded or created' in s:   # our copies are saved locally; clear ChatGPT's
        r = ref(s, r'checkbox "Also delete files uploaded or created')
        n.run(f"const p=browser.page({page});await p.snapshot({{mode:'interactive'}});await p.check('{r}');return 1;")
        time.sleep(0.5)
    click(n, page, ref(snap(n, page), r'button "Delete chat"'))
    for _ in range(10):
        time.sleep(1)
        url = next((t['url'] for t in n.call('tabs', {'action': 'list'})['pages'] if t['page'] == page), '')
        if '/c/' not in url:
            return True
    raise RuntimeError('chat still open after Delete')


def delete_chats(urls):
    """Delete factory chats by address (from receipts). Returns {url: 'deleted' | 'gone' | error}."""
    urls = [u for u in urls if re.fullmatch(r'https://chatgpt\.com/c/[0-9a-f-]{36}', u or '')]
    if not urls:
        return {}
    out, n = {}, Neo()
    for url in urls:
        page = None
        try:
            try:
                page = n.run(f"const p=await browser.open({json.dumps(url)});await p.waitForTime(4000);return p.id;")
            except RuntimeError:                # a stale browser session (e.g. group_out_of_scope): start a new one
                n = Neo()
                page = n.run(f"const p=await browser.open({json.dumps(url)});await p.waitForTime(4000);return p.id;")
            for _ in range(8):                  # the conversation can take a few seconds to appear
                s = snap(n, page)
                if 'region "Conversation"' in s:
                    break
                time.sleep(1.5)
            if 'region "Conversation"' not in s:
                out[url] = 'gone'                # already deleted, or not found
            else:
                delete_chat(n, page)
                out[url] = 'deleted'
        except Exception as exc:                # noqa: BLE001
            out[url] = str(exc)[:200]
        finally:
            if page is not None:
                try:
                    n.call('tabs', {'action': 'close', 'page': page})
                except Exception:               # noqa: BLE001
                    pass
    return out


def tidy(ep):
    """Delete every ChatGPT chat this episode's pictures were drawn in (addresses from art/raw receipts), and mark
    the receipts. The picture files, prompts and hashes stay as the provenance record."""
    raw = Path(ep) / 'art' / 'raw'
    recs = {}
    for f in sorted(raw.glob('*.json')):
        try:
            r = json.loads(f.read_text())
        except ValueError:
            continue
        if r.get('chat') and not r.get('chat_deleted'):
            recs.setdefault(r['chat'], []).append((f, r))
    done = delete_chats(list(recs))
    for url, res in done.items():
        if res in ('deleted', 'gone'):
            for f, r in recs[url]:
                r['chat_deleted'] = time.strftime('%Y-%m-%dT%H:%M:%S')
                f.write_text(json.dumps(r, indent=1))
    return done


LIMIT = re.compile(r"(hit|reached) (the|your)[^.]{0,40}limit|image generation limit|try again (later|in|after)", re.I)
GEN_FAILED = re.compile(r'Image generation failed', re.I)
FAILED_MESSAGE = 'ChatGPT: image generation failed - no image was made'
LIMIT_RESET = re.compile(r'resets?\s+in:?\s*(?:(\d+)\s*hours?)?\s*(?:and\s*)?(?:(\d+)\s*min)', re.I)


def limit_until(text, now=None):
    """When ChatGPT's picture limit resets, from its reply ("Limit resets in: 1 hour and 52 minutes"), as local ISO
    time; '' when the reply gives no time."""
    m = LIMIT_RESET.search(text or '') or re.search(r'resets?\s+in:?\s*(\d+)\s*hours?()', text or '', re.I)
    if not m:
        return ''
    import datetime as dt
    hours, minutes = int(m.group(1) or 0), int(m.group(2) or 0)
    at = (now or dt.datetime.now()) + dt.timedelta(hours=hours, minutes=minutes + 2)
    return at.isoformat(timespec='minutes')


def draw(ep, key, text, refs, ledger=None, progress=None, *, keep_chat=False):
    """One picture in a fresh ChatGPT chat (BrowserOS): attach `refs`, send `text`, save <ep>/art/inbox/<key>.png.
    Every request is receipted in <ep>/art/raw/<stem>.json (and `ledger`). Returns the receipt:
    images ([] = none), error, sent (False = nothing was sent, nothing used), refused, limit, chat."""
    ep = Path(ep)
    (ep / 'art' / 'raw').mkdir(parents=True, exist_ok=True)
    (ep / 'art' / 'inbox').mkdir(parents=True, exist_ok=True)
    stem = time.strftime('%Y%m%d-%H%M%S') + '-' + key
    raw_path = ep / 'art/raw' / f'{stem}.json'
    prompt_hash = hashlib.sha256(text.encode()).hexdigest()
    (ep / 'art/raw' / f'{stem}.prompt.txt').write_text(text)
    t0, saved, err, chat, sent, refused, limit = time.time(), [], '', '', False, False, False
    until, failed = '', False
    page = None
    try:
        # BrowserOS uses foreground controls for attachments and clicks.
        # Release the lock as soon as the prompt is submitted so images draw in parallel.
        with _BROWSER_INTERACTION:
            n = Neo()
            page = n.run("const p=await browser.open('https://chatgpt.com/');await p.waitForTime(3000);return p.id;")
            _clear_composer(n, page, attach=bool(refs))
            if refs:
                if not _composer(n, page, 'button "Add files and more"', 'click'):
                    raise RuntimeError('ChatGPT attachment menu is unavailable; no picture request was sent')
                time.sleep(1)
                n.call('upload', {'page': page, 'ref': ref(snap(n, page), r'button "Add photos & files'),
                                  'files': [str(r) for r in refs]})
                for _ in range(30):
                    if snap(n, page).count('button "Remove ') >= len(refs):
                        break
                    time.sleep(1)
                else:
                    raise RuntimeError('ChatGPT did not attach all reference files; no picture request was sent')
            n.run(f"const p=browser.page({page});await p.press('Escape');return true;")
            _fill_prompt(n, page, text)
            intent = {'stem': stem, 'key': key, 'sent': True, 'images': [], 'chat': '',
                      'prompt_sha256': prompt_hash, 'error': 'Sent or awaiting send confirmation'}
            for _ in range(30):
                # An ambiguous transport error must leave a send receipt: never resend it.
                _receipt(raw_path, intent)
                sent = True
                if _composer(n, page, 'button "Send"', 'click'):
                    break
                sent = False
                _receipt(raw_path, {**intent, 'sent': False, 'error': 'Waiting for the Send button'})
                time.sleep(1)
            else:
                raise RuntimeError('ChatGPT Send stayed disabled after attaching references; no picture request was sent')
        for _ in range(15):                     # the address becomes /c/<id> once the chat exists
            time.sleep(1)
            chat = _tab_chat(n, page)
            if chat:
                _receipt(raw_path, {**intent, 'chat': chat})
                break
        deadline = time.monotonic() + 600
        quiet = BlankReplyTimer()
        last_state = None
        while time.monotonic() < deadline:
            snapshot = snap(n, page)
            state = picture_state(snapshot)
            if not chat:
                chat = _tab_chat(n, page)
                if chat:
                    _receipt(raw_path, {**intent, 'chat': chat})
            if state == 'ready':
                break
            if state in ('refused', 'similarity_refused'):
                refused = True
                raise RuntimeError(SIMILARITY_MESSAGE if state == 'similarity_refused' else REFUSAL_MESSAGE)
            if state == 'limit':
                limit = True
                until = limit_until(snapshot)
                raise RuntimeError('ChatGPT picture limit reached - no image')
            if state == 'failed':
                failed = True
                raise RuntimeError(FAILED_MESSAGE)
            if progress and state != last_state:
                details = {'active': 'ChatGPT is drawing',
                           'blank': 'ChatGPT has not replied; checking without resending',
                           'unconfirmed': 'Waiting for ChatGPT to confirm the picture request'}
                progress(details[state])
            last_state = state
            if quiet.stalled(state, time.monotonic()):
                raise RuntimeError('ChatGPT left a blank reply for two minutes; no duplicate was sent')
            time.sleep(min(10., max(0., deadline - time.monotonic())))
        else:
            raise RuntimeError('ChatGPT did not return an image before the ten-minute deadline')
        chat = _tab_chat(n, page) or chat
        dst = ep / 'art/inbox' / f'{key}.png'
        with _BROWSER_INTERACTION:
            _save_image(n, page, dst)
        saved.append({'file': f'inbox/{key}.png', 'sha256': hashlib.sha256(dst.read_bytes()).hexdigest()})
    except Exception as exc:                    # noqa: BLE001 - recorded; the request still counts
        err = str(exc)[:800]
    finally:
        deleted = ''
        if page is not None and 'took over this page' not in err.lower():
            with _BROWSER_INTERACTION:
                if not keep_chat and '/c/' in chat and (saved or refused or limit or failed):   # picture saved, or none coming: chat not needed
                    try:
                        delete_chat(n, page)
                        deleted = time.strftime('%Y-%m-%dT%H:%M:%S')
                    except Exception:                   # noqa: BLE001 - left for tidy() before rendering
                        pass
                try:
                    n.call('tabs', {'action': 'close', 'page': page})
                except Exception:                       # noqa: BLE001
                    pass
    rec = {'stem': stem, 'host': 'chatgpt-web-chat', 'purpose': f'{ep.name} illustration {key}', 'key': key,
           'seconds': round(time.time() - t0, 1), 'returncode': 0 if saved else 1, 'images': saved,
           'prompt_sha256': prompt_hash, 'error': err, 'sent': sent,
           'refused': refused, 'limit': limit, 'limit_until': until, 'failed': failed, 'chat': chat,
           'chat_deleted': deleted, 'waiting': bool(sent and chat and not (saved or refused or limit or failed))}
    _receipt(raw_path, rec)
    if ledger:
        with Path(ledger).open('a') as f:
            f.write(json.dumps(rec) + '\n')
    return rec


if __name__ == '__main__':
    (recover if '--recover' in sys.argv else main)(sys.argv[1], sys.argv[2])
