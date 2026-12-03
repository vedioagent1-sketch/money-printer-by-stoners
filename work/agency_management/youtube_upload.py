"""Upload one finished video to YouTube Studio through BrowserOS neo. No LLM.

python youtube_upload.py UPLOAD.json ["YYYY-MM-DD HH:MM"]   (written by helpers/make_video.py)
With a time: uploads now and SCHEDULES it public at that time (local time), so the laptop may sleep at the slot.
Publishes PUBLIC with the AI disclosure on, then verifies via oEmbed. Writes published.json next to it.
"""
import datetime as dt
import json
import sys
import time
import urllib.request
from pathlib import Path

from neo_transport import Neo  # noqa: E402

from config import CHANNEL, CFG, require  # noqa: E402  (personal values live in config.local.json)
require()   # never act on a placeholder channel
STUDIO_TZ = CFG.get('studio_timezone', '')   # e.g. 'GMT+0100': Studio's schedule box must show it ('' = don't check)


def js(s):
    return json.dumps(s)


def already_on_studio(neo, title, fmt):
    """A try that 'failed' (e.g. a neo run hit its 30 s cap after the click) may still have scheduled/published the video.
    2026-11-18: that produced 3 scheduled copies of one long video. So look first: same title, Scheduled or Public -> its id."""
    tab = 'short' if fmt == 'short' else 'upload'
    r = neo.run(f"""const p=await browser.open('https://studio.youtube.com/channel/{CHANNEL}/videos/{tab}');
      await p.waitForSelector('ytcp-video-row',{{timeout:20000}});
      const e=await p.evaluateInPage(()=>[...document.querySelectorAll('ytcp-video-row')].slice(0,20).map(r=>{{
        const a=r.querySelector('a[href*="/video/"]');const t=r.innerText;
        return {{id:a?a.getAttribute('href').split('/')[2]:null,lines:t.split('\\n').map(x=>x.trim()).slice(0,4),
                st:/Scheduled/.test(t)?'scheduled':/Draft/.test(t)?'draft':/Public/.test(t)?'public':'other'}};}}));
      await p.close();return e.value;""")
    rows = r if isinstance(r, list) else (r.get('value') or [])
    for row in rows:
        if row.get('id') and title in (row.get('lines') or []) and row.get('st') in ('scheduled', 'public'):
            return row
    return None


GUARD_EXIT = 3      # the release guard refused: nothing was sent (sections/publish/run.py relies on this code)


def upload(spec_path, publish_at=''):
    from studio import preflight
    preflight.guard(Path(spec_path).parent, 'youtube')     # no release check, stopped, rejected or changed: refuse
    return publish_spec(spec_path, publish_at, factory_guard=lambda spec, final=False: preflight.guard_prepared(
        spec_path, 'youtube', spec, account=CHANNEL, final=final))


def _require_clear_copyright(text):
    # A completed negative check is not the same as a pending check or a generic warning dialog.
    lines = [' '.join(line.strip().lower().split()) for line in text.splitlines()]
    if any(('copyright' in line and any(flag in line for flag in ('claim', 'issues found:', 'restriction', 'pending')))
           or 'still checking' in line for line in lines):
        raise RuntimeError('YouTube copyright checks are unresolved or flagged; review the draft in Studio')
    if not ('copyright check complete' in text.lower() and 'no issues found' in text.lower()):
        raise RuntimeError('YouTube copyright checks are not confirmed clear; review the draft in Studio')


def publish_spec(spec_path, publish_at='', *, factory_guard=None):
    """The Studio steps only. Callers must have passed their release gate first: upload() runs the factory release
    check; work/comic/lib/publish_youtube.py requires the owner's recorded release of the exact file."""
    spec = json.loads(Path(spec_path).read_text(encoding='utf-8-sig'))
    if not spec.get('ready'):
        raise SystemExit('Not ready: QC did not pass')
    if factory_guard:
        factory_guard(spec)
    neo = Neo()
    try:
        found = already_on_studio(neo, spec['title'][:100], spec.get('format'))
    except Exception as e:   # the check must never block an upload
        found = None
        print('studio check skipped:', e, file=sys.stderr)
    if found:
        out = {'video_id': found['id'], 'url': f"https://youtu.be/{found['id']}", 'public': found['st'] == 'public',
               'scheduled': found['st'] == 'scheduled', 'publish_at': publish_at, 'title': spec['title'],
               'at': time.strftime('%Y-%m-%d %H:%M'), 'note': 'already on Studio - not uploaded again'}
        Path(spec_path).with_name('published.json').write_text(json.dumps(out, indent=1), encoding='utf-8')
        print(json.dumps(out))
        return out
    # 1. open upload dialog and pick the file
    r = neo.run(f"""const p=await browser.open('https://studio.youtube.com/channel/{CHANNEL}/videos/upload?d=ud');
      let l;for(let i=0;i<4&&!l;i++){{await p.waitForText('Select files',{{timeout:8000}});const s=await p.snapshot({{mode:'interactive'}});
        l=s.text.split('\\n').find(x=>/button "Select files"/.test(x));if(!l)await p.waitForTime(1500);}}
      if(!l)throw Error('Select files button not found');const c=await p.click(l.match(/\\[ref=(e\\d+)\\]/)[1]);return {{id:p.id,c}};""")
    page = r['id']
    if factory_guard:
        factory_guard(spec)
    neo.call('upload', {'page': page, 'file': spec['file']})
    # 2. title + description
    # wait for the form in its own runs (each neo run is capped at 30 s; under heavy CPU load the wait + typing went over it)
    for _ in range(4):
        w = neo.run(f"""const p=browser.page({page});const r=await p.waitForText('Details',{{timeout:20000}});return r.matched;""")
        if w is True or (isinstance(w, dict) and w.get('value')):
            break
    neo.run(f"""const p=browser.page({page});await p.waitForTime(1500);
      const s=await p.snapshot({{mode:'interactive'}});const L=s.text.split('\\n');
      const ref=rx=>{{const l=L.find(x=>rx.test(x));return l&&l.match(/\\[ref=(e\\d+)\\]/)[1];}};
      // description first: typing "#" in the title pops a hashtag list that covers the description box
      // Escape only while the suggestion list is visible: with nothing open, Escape closes the whole upload dialog
      const dismiss=async()=>{{const v=await p.evaluateInPage(()=>[...document.querySelectorAll('ytcp-hashtag-suggestion')].some(e=>e.offsetParent!==null&&e.getBoundingClientRect().height>0));
        if(v&&v.value!==false&&v!==false)await p.press('Escape');}};
      await p.fill(ref(/textbox "Tell viewers/),{js(spec.get('description') or '')});await p.waitForTime(600);await dismiss();
      await p.fill(ref(/textbox "Add a title/),{js(spec['title'][:100])});await p.waitForTime(800);await dismiss();return 'ok';""")
    # 3. thumbnail (long-form only; Shorts use a frame)
    if spec.get('thumbnail') and spec.get('format') != 'short':
        c = neo.run(f"""const p=browser.page({page});const s=await p.snapshot({{mode:'interactive'}});
          const l=s.text.split('\\n').find(x=>/button "Upload (file|thumbnail)"/.test(x));if(!l)throw Error('thumbnail button missing');return await p.click(l.match(/\\[ref=(e\\d+)\\]/)[1]);""")
        if c.get('fileChooserOpen'):
            neo.call('upload', {'page': page, 'file': spec['thumbnail']})
    # 4. kids = no, AI disclosure = yes, tags
    tags = ','.join(spec.get('tags') or [])
    neo.run(f"""const p=browser.page({page});let s=await p.snapshot();
      const by=(n,role)=>s.refs.find(x=>x.name===n&&(!role||x.role===role));
      await p.click(by("No, it's not made for kids",'radio').ref);
      const adv=by('Show advanced settings','button');if(adv)await p.click(adv.ref);await p.waitForTime(1500);s=await p.snapshot();
      const ai=s.refs.find(x=>x.name==='Yes, AI was used');if(!ai)throw Error('AI disclosure control not found');await p.click(ai.ref);
      const promo=s.refs.find(x=>x.name==='No, my video doesn’t include paid promotion');if(promo)await p.click(promo.ref);
      const tag=s.refs.find(x=>x.role==='textbox'&&/tag/i.test(x.name||''));if(tag&&{js(tags)})await p.fill(tag.ref,{js(tags + ',')});return 'ok';""")
    # 5. Next x3 -> Public (or Schedule for publish_at), capture link
    res = neo.run(f"""const p=browser.page({page});const ref=async f=>{{const s=await p.snapshot();const r=s.refs.find(f);return r&&r.ref;}};
      for(let i=0;i<3;i++){{const n=await ref(x=>x.role==='button'&&x.name==='Next');if(!n)break;await p.click(n);await p.waitForTime(1500);}}
      if(!{js(bool(publish_at))}){{const pub=await ref(x=>x.role==='radio'&&x.name==='Public');await p.click(pub);await p.waitForTime(800);}}
      const link=((await p.read()).match(/https:\\/\\/(?:youtu\\.be|youtube\\.com\\/shorts)\\/[A-Za-z0-9_-]{{11}}/)||[])[0];
      return {{link}};""")
    if publish_at:
        # Studio "Schedule": expand it, set date ("Nov 18, 2026") and time ("6:00 PM", in the channel's Studio time zone)
        when = dt.datetime.strptime(publish_at, '%Y-%m-%d %H:%M')
        date_txt = f"{when:%b} {when.day}, {when.year}"
        time_txt = f"{(when.hour % 12) or 12}:{when.minute:02d} {'AM' if when.hour < 12 else 'PM'}"
        DATE_RX = "/^[A-Z][a-z]{2} \\d{1,2}, \\d{4}$/"
        # each neo run is capped at 30 s: one small step per run
        neo.run(f"""const p=browser.page({page});let s=await p.snapshot();
          if(!s.refs.some(x=>x.role==='button'&&{DATE_RX}.test(x.name))){{
            await p.click(s.refs.filter(x=>x.role==='button'&&x.name==='Click to expand').at(-1).ref);await p.waitForText('Schedule as public',{{timeout:8000}});}}
          return 'ok';""")
        # 22 Nov: two full snapshots + click + fill in ONE run passed neo's 30 s cap on a slow Studio page (3 failed
        # tries, each leaving a draft). Now two runs, each with one light (interactive-only) snapshot.
        same = neo.run(f"""const p=browser.page({page});const s=await p.snapshot({{mode:'interactive'}});
          const date=s.refs.find(x=>x.role==='button'&&{DATE_RX}.test(x.name));
          if(!date)throw Error('schedule date control missing');if(date.name==={js(date_txt)})return 'same';
          await p.click(date.ref);return 'opened';""")
        if same != 'same':
            neo.run(f"""const p=browser.page({page});await p.waitForTime(800);const s=await p.snapshot({{mode:'interactive'}});
              const box=s.refs.filter(x=>x.role==='textbox'&&x.name==='').at(-1);if(!box)throw Error('schedule date box missing');
              await p.fill(box.ref,{js(date_txt)});await p.press('Enter');return 'set';""")
        neo.run(f"""const p=browser.page({page});const s=await p.snapshot();
          const tb=s.text.split('\\n').find(x=>/textbox \\[ref=e\\d+\\]: "\\d{{1,2}}:\\d\\d\\s?[AP]M"/.test(x));if(!tb)throw Error('schedule time box missing');
          const r=tb.match(/\\[ref=(e\\d+)\\]/)[1];
          for(let i=0;i<3;i++){{try{{await p.fill(r,{js(time_txt)});return 'ok';}}catch(e){{await p.waitForTime(2000);}}}}   // date picker still closing
          throw Error('schedule time box covered');""")
        neo.run(f"""const p=browser.page({page});await p.waitForTime(800);const s=await p.snapshot();
          const o=s.refs.find(x=>x.role==='option'&&x.name.replace(/\\s/g,' ')==={js(time_txt)});if(o)await p.click(o.ref);else await p.press('Enter');return 'ok';""")
        chk = neo.run(f"""const p=browser.page({page});await p.waitForTime(800);const t=(await p.snapshot()).text.replace(/\\s/g,' ');
          return {{date:t.includes('button "'+{js(date_txt)}+'"'),time:t.includes(': "'+{js(time_txt)}+'"'),tz:!{js(STUDIO_TZ)}||t.includes({js(STUDIO_TZ)})}};""")
        if not all(chk.get(k) for k in ('date', 'time', 'tz')):
            raise RuntimeError(f'schedule fields not set: {chk}')
    # Wait for the file to finish UPLOADING before publishing/closing the tab. Closing the tab mid-upload left the
    # 2026-11-17 long video as "Upload interrupted" although its page was public. Up to 90 min for big files.
    last, stuck = -1, 0
    for _ in range(540):
        st = neo.run(f"""const p=browser.page({page});const e=await p.evaluateInPage(()=>{{const t=document.body.innerText;
            const m=t.match(/(\\d+)% uploaded/);return {{pct:m?+m[1]:null,uploading:/Uploading/.test(t)&&!/Upload complete/.test(t),
            done:/Upload complete|Processing|Checking|Checks complete|Video uploaded/.test(t)}};}});return e.value;""")
        if st.get('done') and not st.get('uploading'):
            break
        pct = st.get('pct') or 0
        stuck = stuck + 1 if pct == last else 0
        last = pct
        if stuck > 60:   # ~10 min without progress
            raise RuntimeError(f'upload stuck at {pct}%')
        time.sleep(10)
    else:
        raise RuntimeError('upload did not finish before the deadline; left as a draft')
    # Read rights status before making the irreversible submission. Never click an override prompt.
    check = neo.run(f"""const p=browser.page({page});const s=await p.snapshot();
      const b=s.refs.find(x=>x.role==='button'&&x.name==={js('Schedule' if publish_at else 'Publish')});
      return {{text:s.text,ref:b&&b.ref}};""")
    _require_clear_copyright(check['text'])
    if not check.get('ref'):
        raise RuntimeError('YouTube final publish/schedule button was not found; left as a draft')
    if factory_guard:
        factory_guard(spec, final=True)
    res.update(neo.run(f"""const p=browser.page({page});await p.click({js(check['ref'])});
      return {{clicked:{js('Schedule' if publish_at else 'Publish')}}};"""))
    res.update(neo.run(f"""const p=browser.page({page});const ok=await p.waitForText({js('Video scheduled' if publish_at else 'Video published')},{{timeout:20000}});
      return {{published:ok.matched}};"""))
    if publish_at and not res.get('published'):
        # the popup is easy to miss (19 Nov: video WAS scheduled, script reported a failure) - ask the content list instead
        found = None
        for _ in range(3):
            time.sleep(15)
            try:
                found = already_on_studio(neo, spec['title'][:100], spec.get('format'))
            except Exception as e:
                print('studio re-check failed:', e, file=sys.stderr)
            if found:
                break
        if not (found and found.get('st') == 'scheduled'):
            raise RuntimeError('Studio did not confirm "Video scheduled"')
        res['link'] = 'https://youtu.be/' + found['id']
        print('confirmation popup missed; content list shows it scheduled:', found['id'], file=sys.stderr)
    vid = (res.get('link') or '')[-11:]
    if publish_at:
        out = {'video_id': vid, 'url': f'https://youtu.be/{vid}', 'public': False, 'scheduled': True, 'publish_at': publish_at,
               'title': spec['title'], 'at': time.strftime('%Y-%m-%d %H:%M')}
        Path(spec_path).with_name('published.json').write_text(json.dumps(out, indent=1), encoding='utf-8')
        try:
            neo.run(f'await browser.page({page}).close();return 1;')
        except Exception:
            pass
        print(json.dumps(out))
        return out
    # 6. verify publicly (processing can take a few minutes)
    public = False
    for _ in range(30):
        try:
            urllib.request.urlopen(f'https://www.youtube.com/oembed?url=https://www.youtube.com/watch?v={vid}&format=json', timeout=15)
            public = True; break
        except Exception:
            time.sleep(20)
    out = {'video_id': vid, 'url': f'https://youtu.be/{vid}', 'public': public, 'title': spec['title'], 'at': time.strftime('%Y-%m-%d %H:%M')}
    Path(spec_path).with_name('published.json').write_text(json.dumps(out, indent=1), encoding='utf-8')
    try:
        neo.run(f'await browser.page({page}).close();return 1;')
    except Exception:
        pass
    if spec.get('subtitles') and vid:        # long videos: the subtitle file (.srt) goes up separately
        problem = upload_subtitles(neo, vid, spec['subtitles'])
        out['subtitles'] = {'file': spec['subtitles'], 'uploaded': not problem, 'problem': problem}
        Path(spec_path).with_name('published.json').write_text(json.dumps(out, indent=1), encoding='utf-8')
    print(json.dumps(out))
    return out


def upload_subtitles(neo, video_id, srt):
    """Studio > video > Subtitles > "Upload manual" (with timing) > the .srt > Done/Publish. '' = uploaded, else why.
    Best effort: a failure never undoes the post; the owner can upload the .srt in Studio by hand."""
    import re
    ref = r'\[ref=(e\d+)\]'
    try:
        page = neo.run(f"const p=await browser.open('https://studio.youtube.com/video/{video_id}/translations');"
                       "await p.waitForText('Upload manual',{timeout:25000});return p.id;")
    except Exception as e:
        return f'subtitles page did not open: {str(e)[:150]}'
    try:
        def snap():
            return neo.run(f"const p=browser.page({page});return (await p.snapshot({{mode:'interactive'}})).text;")

        def click(pattern):
            line = next((x for x in snap().split('\n') if re.search(pattern, x)), None)
            if not line:
                raise RuntimeError(f'not found: {pattern}')
            r = re.search(ref, line).group(1)
            res = neo.run(f"const p=browser.page({page});await p.snapshot({{mode:'interactive'}});return await p.click('{r}');")
            time.sleep(2)
            return r, res
        r, res = click(r'button "Upload manual"')
        if re.search(r'radio "With timing"', snap()):
            click(r'radio "With timing"')
        if re.search(r'button "Continue"', snap()):
            r, res = click(r'button "Continue"')
        if not (isinstance(res, dict) and res.get('fileChooserOpen')):
            line = next((x for x in snap().split('\n') if re.search(r'button "(Select file|Upload file|Browse)', x)), None)
            if line:
                r = re.search(ref, line).group(1)
        neo.call('upload', {'page': page, 'ref': r, 'files': [str(srt)]})
        time.sleep(4)
        for label in (r'button "Done"', r'button "Publish"'):
            if re.search(label, snap()):
                click(label)
        time.sleep(3)
        final = snap()
        return '' if re.search(r'Published|English', final) and not re.search(r'error|failed', final, re.I) \
            else 'Studio did not confirm the subtitles'
    except Exception as e:
        return str(e)[:300]
    finally:
        try:
            neo.run(f'await browser.page({page}).close();return 1;')
        except Exception:
            pass


if __name__ == '__main__':
    from studio.preflight import Refused
    try:
        upload(sys.argv[1], sys.argv[2] if len(sys.argv) > 2 else '')
    except Refused as exc:
        print(exc, file=sys.stderr)
        sys.exit(GUARD_EXIT)
