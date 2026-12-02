"""Episode illustration through the owner's signed-in ChatGPT web chat (BrowserOS neo) - the ONLY picture route
(owner, 3 Dec 2026: ChatGPT chat has no limit; never Codex for pictures, its work profile has a limit). One image per request, a fresh chat each time, no automatic regeneration; gated by AUTHORIZATION.json and
receipted in art/raw/ and outputs/Comic/calls.jsonl (host chatgpt-web-chat).
  chatgpt_image.py <episode dir> <key>      (prompts come from <episode>/art/generate.py STYLE/CAST/SCENES)"""
import hashlib
import json
import re
import shutil
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'agency_management'))
from neo_transport import Neo  # noqa: E402
import gate  # noqa: E402

REF = re.compile(r'\[ref=(e\d+)\]')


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
                click(n, page, ref(s, r'button "Generated image 1"'))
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


def recover(ep, key):
    """Download an image that was already generated (its chat is in the receipt) - no new generation."""
    ep = Path(ep).resolve()
    rec_path = sorted((ep / 'art/raw').glob(f'*-{key}.json'))[-1]
    rec = json.loads(rec_path.read_text())
    n = Neo()
    page = n.run(f"const p=await browser.open({json.dumps(rec['chat'])});await p.waitForTime(5000);return p.id;")
    dst = ep / 'art/inbox' / f'{key}.png'
    try:
        fetch(n, page, dst)
    finally:
        try:
            n.call('tabs', {'action': 'close', 'page': page})
        except Exception:                       # noqa: BLE001
            pass
    rec['images'] = [{'file': f'inbox/{key}.png', 'sha256': hashlib.sha256(dst.read_bytes()).hexdigest()}]
    rec['returncode'], rec['recovered'] = 0, time.strftime('%H%M%S')
    rec_path.write_text(json.dumps(rec, indent=1))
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


def draw(ep, key, text, refs, ledger=None):
    """One picture in a fresh ChatGPT chat (BrowserOS): attach `refs`, send `text`, save <ep>/art/inbox/<key>.png.
    Every request is receipted in <ep>/art/raw/<stem>.json (and `ledger`). Returns the receipt:
    images ([] = none), error, sent (False = nothing was sent, nothing used), refused, limit, chat."""
    ep = Path(ep)
    (ep / 'art' / 'raw').mkdir(parents=True, exist_ok=True)
    (ep / 'art' / 'inbox').mkdir(parents=True, exist_ok=True)
    stem = time.strftime('%Y%m%d-%H%M%S') + '-' + key
    (ep / 'art/raw' / f'{stem}.prompt.txt').write_text(text)
    t0, saved, err, chat, sent, refused, limit = time.time(), [], '', '', False, False, False
    n = Neo()
    page = n.run("const p=await browser.open('https://chatgpt.com/');await p.waitForTime(3000);return p.id;")
    try:
        click(n, page, ref(snap(n, page), r'button "Add files and more"'))
        time.sleep(1)
        n.call('upload', {'page': page, 'ref': ref(snap(n, page), r'button "Add photos & files'),
                          'files': [str(r) for r in refs]})
        for _ in range(30):
            if snap(n, page).count('button "Remove ') >= len(refs):
                break
            time.sleep(1)
        n.run(f"const p=browser.page({page});await p.press('Escape');await p.waitForTime(500);"
              "await p.snapshot({mode:'interactive'});"
              f"await p.fill('{ref(snap(n, page), r'textbox \"Ask ChatGPT\"')}',{json.dumps(text)});return 1;")
        time.sleep(1)
        click(n, page, ref(snap(n, page), r'button "Send"'))
        sent = True
        for _ in range(15):                     # the address becomes /c/<id> once the chat exists
            time.sleep(1)
            chat = next((t['url'] for t in n.call('tabs', {'action': 'list'})['pages'] if t['page'] == page), '')
            if '/c/' in chat:
                break
        for _ in range(60):                     # up to 10 min
            time.sleep(10)
            s = conversation(snap(n, page))
            if re.search(r'violate our content polic|can.t help with|unable to generate', s):
                refused = True
                raise RuntimeError('ChatGPT refused the prompt (content policy) - no image')
            if 'button "Stop"' not in s and LIMIT.search(s) and 'Generated image' not in s:
                limit = True
                raise RuntimeError('ChatGPT picture limit reached - no image')
            if 'button "Stop"' not in s and ('Generated image' in s or 'Image 1 is better' in s):
                break
        else:
            raise RuntimeError('no image after 10 minutes')
        chat = next((t['url'] for t in n.call('tabs', {'action': 'list'})['pages'] if t['page'] == page), '') or chat
        dst = ep / 'art/inbox' / f'{key}.png'
        fetch(n, page, dst)
        saved.append({'file': f'inbox/{key}.png', 'sha256': hashlib.sha256(dst.read_bytes()).hexdigest()})
    except Exception as exc:                    # noqa: BLE001 - recorded; the request still counts
        err = str(exc)[:800]
    finally:
        deleted = ''
        if '/c/' in chat and (saved or refused or limit):   # picture saved, or none coming: chat not needed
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
           'prompt_sha256': hashlib.sha256(text.encode()).hexdigest(), 'error': err, 'sent': sent and not limit,
           'refused': refused, 'limit': limit, 'chat': chat, 'chat_deleted': deleted}
    (ep / 'art/raw' / f'{stem}.json').write_text(json.dumps(rec, indent=1))
    if ledger:
        with Path(ledger).open('a') as f:
            f.write(json.dumps(rec) + '\n')
    return rec


if __name__ == '__main__':
    (recover if '--recover' in sys.argv else main)(sys.argv[1], sys.argv[2])
