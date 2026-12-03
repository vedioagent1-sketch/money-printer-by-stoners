"""Schedule finished German Shorts in the TikTok Studio app on the phone (adb). No LLM.

python tiktok_schedule.py            # schedule every ready German video into the next free peak slots
python tiktok_schedule.py --one      # only the next one

TikTok's normal app cannot schedule; the TikTok Studio app (com.ss.android.tt.creator) can ("Beitrag planen",
up to 10 days ahead). TikTok then publishes from its servers at the set time: the phone and laptop may be off.
Slots: German peak times 12:00 / 18:00 / 21:00, in PHONE time (the phone runs on German time).

Flow (verified 2026-11-18): Hochladen -> Videos -> our clip (newest tile with its duration) -> Weiter -> Weiter ->
caption typed into the EMPTY box ending with a space (else the keyboard autocorrects the last hashtag) ->
Weitere Optionen: KI-generierter Inhalt ON, Auf Gerät speichern OFF -> Beitrag planen: day/hour/minute wheels,
read back "18. Nov., 18:00" and correct -> Veröffentlichen -> shows as "Geplant" under Verwalten.
"""
import datetime as dt
import json
import re
import sys
import time
from pathlib import Path

import adb_ui as a          # noqa: E402
import tiktok_de            # noqa: E402
import tiktok_post as tp    # noqa: E402  (mmss)

STUDIO = 'com.ss.android.tt.creator'
from studio.platforms import DEFAULTS

SLOT_TIMES = DEFAULTS['tiktok']['times']
PER_DAY = DEFAULTS['tiktok']['per_day']
LEAD = dt.timedelta(minutes=45)    # TikTok needs the slot at least ~30 min ahead
DIR = '/sdcard/DCIM/ComicDE'
STEP, CY = 78, 972                 # wheel row height and the selected row (720x1600 screen)
WHEEL_X = {'day': 175, 'hour': 410, 'minute': 595}
MONTHS = {'Jan': 1, 'Feb': 2, 'März': 3, 'Mär': 3, 'Apr': 4, 'Mai': 5, 'Juni': 6, 'Jun': 6, 'Juli': 7, 'Jul': 7,
          'Aug': 8, 'Sept': 9, 'Sep': 9, 'Okt': 10, 'Nov': 11, 'Dez': 12}


def phone_now():
    return dt.datetime.strptime(a.sh('shell', 'date', '+%Y-%m-%dT%H:%M').strip(), '%Y-%m-%dT%H:%M')


def taken():
    return {p['slot'] for p in tiktok_de.posted() if p.get('slot')}


def next_slot(now, used, *, times=None, per_day=None):
    """Next free posting time within TikTok Studio's 10-day scheduling window (at most daily_count a day)."""
    slot_times = SLOT_TIMES if times is None else times
    daily_count = PER_DAY if per_day is None else per_day
    from studio import slots
    booked = []
    for u in used:
        try:
            booked.append(dt.datetime.strptime(u, '%Y-%m-%d %H:%M'))
        except ValueError:
            pass
    s = slots.next_slot(slot_times, daily_count, booked, now, lead=LEAD, allow_now=False)
    return s if s and s < now + dt.timedelta(days=10) else None


def push(video, name):
    """Copy the clip to the phone and index it. Clips older than 2 days are removed (TikTok has them by then)."""
    remote = f'{DIR}/{name}.mp4'
    a.sh('shell', 'mkdir', '-p', DIR)
    a.sh('shell', 'find', DIR, '-name', '*.mp4', '-mtime', '+2', '-delete')
    a.sh('push', str(video), remote, timeout=600)
    a.sh('shell', 'content', 'call', '--uri', 'content://media', '--method', 'scan_volume', '--arg', 'external_primary', timeout=300)
    for _ in range(30):
        q = a.sh('shell', 'content', 'query', '--uri', 'content://media/external/video/media', '--projection', '_display_name:is_pending')
        if f'_display_name={name}.mp4, is_pending=0' in q:
            return remote
        time.sleep(2)
    raise RuntimeError('phone did not index the video')


def open_upload():
    a.key('KEYCODE_WAKEUP'); a.pause()
    focus = [l for l in a.sh('shell', 'dumpsys', 'window').splitlines() if 'mCurrentFocus' in l]
    if any('NotificationShade' in l or 'Keyguard' in l or 'StatusBar' in l for l in focus):
        a.sh('shell', 'input', 'swipe', '360', '1300', '360', '400', '300'); a.pause(1, 2)
    a.sh('shell', 'am', 'force-stop', STUDIO); a.pause(1, 2)
    a.sh('shell', 'monkey', '-p', STUDIO, '1')
    if not a.wait_for(r'^Erstellen$', 30):
        raise RuntimeError('TikTok Studio did not start')
    a.pause(2, 3)
    # the "Erstellen" tab: a still page with "+ Hochladen" (the Startseite autoplays videos that swallow taps)
    for _ in range(3):
        a.tap(360, 1462); a.pause(2, 3)                   # bottom tab "Erstellen" (fixed spot; dumps flake on autoplay)
        a.tap(360, 469); time.sleep(4)                    # "+ Hochladen" (has no text in the UI dump)
        allow = a.find(r'^ZULASSEN$|^Zulassen$')          # media permission (first run only)
        if allow:
            a.tap(allow); time.sleep(2)
        if a.wait_for(r'^Videos$', 8):
            return
    raise RuntimeError('TikTok Studio upload picker did not open')


def pick(dur_text):
    a.tap_text(r'^Videos$'); a.pause(1.5, 2.5)
    durs = [n for n in a.nodes() if n['text'] == dur_text]
    if not durs:
        raise RuntimeError(f'clip {dur_text} not in the Studio gallery')
    d = min(durs, key=lambda n: (n['bounds'][1], n['bounds'][0]))     # newest = first tile
    a.tap(d['bounds'][2] - 37, d['bounds'][1] - 162)                  # select circle, top-right of the tile
    a.pause(1, 2)
    a.tap(360, 1443)                                                  # Weiter
    time.sleep(8)
    a.tap(530, 1452)                                                  # editor: Weiter
    if not a.wait_for(r'^Beschreibung hinzuf', 40):
        raise RuntimeError('post screen did not open')


def field():
    return [n for n in a.nodes() if n['cls'].endswith('EditText')][0]


def caption(text):
    uni = 'adbkeyboard' in a.sh('shell', 'pm', 'list', 'packages', 'adbkeyboard')
    want = (text if uni else a.ascii_de(text)).strip()
    for _ in range(3):
        f = field()
        a.tap(f); a.pause(1, 1.5)
        cur = f['text'] if not f['text'].startswith('Beschreibung hinzuf') else ''
        if cur:
            a.key('KEYCODE_MOVE_END')
            a.sh('shell', 'input', 'keyevent', *(['67'] * (len(cur) + 20)))
            a.pause(1, 1.5)
        (a.type_unicode if uni else a.type_text)(text + ' ')   # trailing space commits the last hashtag
        a.pause(2, 3)
        got = field()['text'].strip()
        if got == want:
            a.key('KEYCODE_BACK'); a.pause(1.5, 2)
            return
    raise RuntimeError(f'caption came out wrong: {got!r}')


def options():
    a.tap_text(r'^Weitere Optionen$'); a.pause(2.5, 3)
    def sw(prefix):
        s = [n for n in a.nodes() if n['cls'].endswith('Switch') and n['desc'].startswith(prefix)]
        return s[0] if s else None
    ai = sw('KI-generierter')
    if not ai:
        raise RuntimeError('AI label switch not found')
    if not ai['checked']:
        a.tap(ai); a.pause(2, 3)
        ok = a.find(r'^Einschalten$')
        if ok:
            a.tap(ok); a.pause(1.5, 2)
    save = sw('Auf Gerät speichern')
    if save and save['checked']:
        a.tap(save); a.pause(1.5, 2)
    if not sw('KI-generierter')['checked']:
        raise RuntimeError('AI label could not be switched on')
    close = a.find(r'^Schließen$')
    a.tap(close) if close else a.tap(664, 551)
    a.pause(1.5, 2)


def move(wheel, steps):
    x = WHEEL_X[wheel]
    while steps:
        k = max(-3, min(3, steps))
        a.sh('shell', 'input', 'swipe', str(x), str(CY), str(x), str(CY - k * STEP), '1200')   # slow drag: no fling
        time.sleep(1.2)
        steps -= k


def shown_time(now):
    """Read the chosen time back from the post screen: '18. Nov., 18:00'."""
    for n in a.nodes():
        m = re.match(r'^(\d{1,2})\. ([A-Za-zä]+)\.?, (\d{1,2}):(\d{2})$', n['text'])
        if m:
            mon = MONTHS.get(m.group(2))
            year = now.year + (1 if mon < now.month else 0)
            return dt.datetime(year, mon, int(m.group(1)), int(m.group(3)), int(m.group(4)))
    return None


def schedule_time(target, now):
    default = now + dt.timedelta(minutes=30)     # the picker opens at "now + 30 min"
    cur = None
    for _ in range(4):
        a.tap_text(r'^Beitrag planen$'); a.pause(2, 3)
        if not a.wait_for(r'Auswahl für Stunde', 8):
            raise RuntimeError('schedule picker did not open')
        base = cur or default
        move('day', (target.date() - base.date()).days)
        move('hour', target.hour - base.hour)
        move('minute', target.minute - base.minute)
        # Fertig: tap the button by its text (21 Nov: TikTok added "Abbrechen" next to it, and the old fixed spot
        # (360, 1436) landed in the gap between the two buttons); old single-button layout as the fallback
        done = a.find(r'^Fertig$')
        a.tap(done) if done else a.tap(360, 1436)
        a.pause(2, 3)
        cur = shown_time(now)
        if cur == target:
            return
        if cur is None:
            raise RuntimeError('could not read the scheduled time back')
    raise RuntimeError(f'schedule shows {cur}, wanted {target}')


def publish(before_tap):
    b = a.find(r'^Veröffentlichen$')
    if not b:
        raise RuntimeError('Veröffentlichen button missing')
    a.pause(1, 2)
    before_tap()
    a.tap(b)
    time.sleep(10)


class NotSent(RuntimeError):
    """Posting stopped before the final 'Veröffentlichen' tap: nothing reached TikTok, a retry is safe."""


def post_text(spec):
    """Caption + hashtags. New jobs carry it in 'description' (no 'caption' field): never fall back to the bare title."""
    text = (spec.get('caption') or spec.get('description') or '').replace('| KI-Stimme', '').strip()
    if '#' not in text:
        raise RuntimeError('caption has no hashtags: refusing to post a bare title')
    return text


def schedule_one(vid, up, *, times=None, per_day=None):
    from studio import preflight
    try:
        preflight.guard(Path(up).parent, 'tiktok')         # no release check, stopped, rejected or changed: refuse
    except preflight.Refused as exc:
        raise NotSent(f'not sent: {exc}') from exc
    spec = json.loads(Path(up).read_text(encoding='utf-8'))
    try:
        preflight.guard_prepared(up, 'tiktok', spec)
    except preflight.Refused as exc:
        raise NotSent(f'not sent: {exc}') from exc
    if not a.device():
        raise RuntimeError('phone not connected (adb)')
    now = phone_now()
    slot = next_slot(now, taken(), times=times, per_day=per_day)
    if not slot:
        raise RuntimeError('no free slot in the next 10 days')
    dur_text, _ = tp.mmss(spec['file'])
    try:
        push(spec['file'], vid)
        open_upload()
        pick(dur_text)
        caption(post_text(spec))
        options()
        schedule_time(slot, phone_now())
    except Exception as e:
        a.screenshot(Path(up).parent / 'tiktok_error.png')
        raise NotSent(f'not sent: {e}') from e           # before the final tap: nothing went to TikTok
    try:
        publish(lambda: preflight.guard_prepared(up, 'tiktok', spec, final=True))
    except preflight.Refused as exc:
        raise NotSent(f'not sent: {exc}') from exc
    except Exception:
        a.screenshot(Path(up).parent / 'tiktok_error.png')
        raise
    out = {'scheduled': True, 'slot': slot.strftime('%Y-%m-%d %H:%M'), 'via': 'TikTok Studio', 'title': spec['title']}
    tiktok_de.record(vid, out)
    (Path(up).parent / 'tiktok.json').write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding='utf-8')
    time.sleep(120)   # let the upload finish before the next one (TikTok uploads in the background)
    a.key('KEYCODE_HOME')
    print(json.dumps({'id': vid, **out}, ensure_ascii=False))
    return out


if __name__ == '__main__':
    todo = tiktok_de.ready_videos()
    for vid, up in todo[:1] if '--one' in sys.argv else todo:
        schedule_one(vid, up)
