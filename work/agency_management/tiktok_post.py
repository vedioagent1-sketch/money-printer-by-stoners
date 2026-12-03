"""Post one finished German Short to TikTok (account in config.local.json) through the phone over adb. No LLM.

python tiktok_post.py outputs/TikTok/<id>_DE/upload.json

Drives the real TikTok app like a person (random tap points, human pauses, typing in bursts):
gallery -> pick our video (matched by its duration) -> Weiter -> Weiter -> caption -> AI label ON -> Veröffentlichen.
The phone runs in German (TikTok UI German, German proxy IP). The video file is removed from the phone after posting.
"""
import json
import random
import subprocess
import sys
import time
from pathlib import Path

import adb_ui as a  # noqa: E402

PKG = 'com.zhiliaoapp.musically'
from platform_paths import bundled_ffmpeg, tool as _tool  # noqa: E402
FF = _tool('ffprobe', bundled_ffmpeg('ffprobe'))


def mmss(path):
    d = float(subprocess.run([str(FF), '-v', 'error', '-show_entries', 'format=duration', '-of', 'csv=p=0', str(path)],
                             capture_output=True, text=True).stdout.strip())
    s = int(round(d))   # TikTok shows the duration rounded: 39.94 s -> 00:40
    return f'{s // 60:02d}:{s % 60:02d}', d


def push(video, name):
    remote = f'/sdcard/DCIM/ComicDE/{name}.mp4'
    a.sh('shell', 'rm', '-rf', '/sdcard/DCIM/ComicDE')   # the previous post's file (kept until now: TikTok reads it while uploading)
    a.sh('shell', 'mkdir', '-p', '/sdcard/DCIM/ComicDE')
    a.sh('push', str(video), remote, timeout=600)
    a.sh('shell', 'content', 'call', '--uri', 'content://media', '--method', 'scan_volume', '--arg', 'external_primary', timeout=300)
    for _ in range(30):
        q = a.sh('shell', 'content', 'query', '--uri', 'content://media/external/video/media', '--projection', '_display_name:is_pending')
        if f'_display_name={name}.mp4, is_pending=0' in q:
            return remote
        time.sleep(2)
    raise RuntimeError('phone did not index the video')


POPUP = r'^(Schließen|Nicht jetzt|Jetzt nicht|Später|Abbrechen|Überspringen|Verstanden|OK)$'


def close_popups(rounds=3):
    """TikTok promo sheets ("Dein Avatar, dein Style", surveys...) cover the buttons: close them."""
    for _ in range(rounds):
        p = a.find(POPUP)
        if not p:
            return
        a.tap(p); a.pause(1, 2)


def open_tiktok():
    a.key('KEYCODE_WAKEUP'); a.pause()
    focus = [l for l in a.sh('shell', 'dumpsys', 'window').splitlines() if 'mCurrentFocus' in l]
    if any('NotificationShade' in l or 'Keyguard' in l or 'StatusBar' in l for l in focus):
        a.sh('shell', 'input', 'swipe', '360', '1300', '360', '400', '300'); a.pause(1, 2)   # swipe-only lock screen
    a.key('KEYCODE_HOME'); a.pause(1, 2)
    a.sh('shell', 'monkey', '-p', PKG, '1')
    for _ in range(3):
        if a.wait_for(r'^Erstellen$', 15):
            break
        close_popups()
    else:
        raise RuntimeError('TikTok home not reached (Erstellen button missing; phone locked or popup?)')
    a.pause(2, 5)   # a moment on the feed, like a person opening the app
    close_popups()


def pick_video(dur_text):
    a.tap_text(r'^Erstellen$')
    a.pause(2, 3)
    a.tap_text(r'^Videos$', 15)
    a.pause(1.5, 2.5)
    ns = a.nodes()
    durs = [n for n in ns if n['text'] == dur_text]
    if not durs:
        raise RuntimeError(f'video with duration {dur_text} not in the gallery')
    d = min(durs, key=lambda n: (n['bounds'][1], n['bounds'][0]))   # newest = first tile
    circles = [n for n in ns if n['cls'].endswith('Button') and n['clickable'] and abs(n['bounds'][2] - d['bounds'][2]) < 40
               and n['bounds'][1] < d['bounds'][1] and d['bounds'][1] - n['bounds'][1] < 260]
    if not circles:
        raise RuntimeError('select circle not found')
    a.tap(max(circles, key=lambda n: n['bounds'][1]))
    nxt = a.wait_for(r'^Weiter \(1\)$', 10)
    if not nxt:
        raise RuntimeError('video not selected')
    a.tap(nxt)


def editor_next():
    if not a.wait_for(r'^Untertitel$|^Text$', 40):
        raise RuntimeError('editor did not open')
    a.pause(2, 4)
    w = a.find(r'^Weiter$')
    a.tap(w['center'][0], min(w['center'][1], 1430))


def caption(text):
    box = a.wait_for(r'^Beschreibung hinzuf', 40)
    if not box:
        raise RuntimeError('post screen did not open')
    a.tap(box); a.pause(1, 2)
    a.type_text(text)
    a.pause(1, 2)
    a.tap(360, 640)   # tap the dimmed area: closes the keyboard / hashtag list


def ai_label():
    a.tap_text(r'^Weitere Optionen$'); a.pause(1.5, 2.5)
    row = a.wait_for(r'^KI-generierter Inhalt', 10)
    if not row:
        raise RuntimeError('AI label switch not found')
    sw = [n for n in a.nodes() if n['cls'].endswith('Switch') and n['desc'].startswith('KI-generierter')]
    if sw and not sw[0]['checked']:
        t = a.find(r'^KI-generierter Inhalt$')
        a.tap(t)
        ok = a.wait_for(r'^Einschalten$', 8)
        if ok:
            a.tap(ok)
        a.pause(1, 2)
    sw = [n for n in a.nodes() if n['cls'].endswith('Switch') and n['desc'].startswith('KI-generierter')]
    if not (sw and sw[0]['checked']):
        raise RuntimeError('AI label could not be switched on')
    close = [n for n in a.nodes() if n['cls'].endswith('ImageView') and n['clickable'] and n['bounds'][0] > 600 and 450 < n['bounds'][1] < 650]
    if close:
        a.tap(close[0])
    else:
        a.key('KEYCODE_BACK')
    a.pause(1, 2)


def publish(before_tap):
    b = a.wait_for(r'^Veröffentlichen$', 10)
    if not b:
        raise RuntimeError('Veröffentlichen button missing')
    a.pause(1, 3)
    before_tap()
    a.tap(b)
    # TikTok returns to the feed and uploads in the background; give it time on a mobile connection
    end = time.time() + 300
    while time.time() < end:
        time.sleep(10)
        if a.find(r'^Veröffentlichen$') is None and a.find(r'^Erstellen$'):
            break
    time.sleep(60)


def post(upload_json):
    from studio import preflight
    preflight.guard(Path(upload_json).parent, 'tiktok')    # no release check, stopped, rejected or changed: refuse
    spec = json.loads(Path(upload_json).read_text(encoding='utf-8'))
    preflight.guard_prepared(upload_json, 'tiktok', spec)
    if not spec.get('ready'):
        raise SystemExit('not ready')
    if not a.device():
        raise RuntimeError('phone not connected (adb)')
    name = Path(upload_json).parent.name
    dur_text, _ = mmss(spec['file'])
    remote = push(spec['file'], name)
    try:
        open_tiktok()
        pick_video(dur_text)
        editor_next()
        caption(preflight.posted_text('tiktok', spec))
        ai_label()
        publish(lambda: preflight.guard_prepared(upload_json, 'tiktok', spec, final=True))
    except Exception:
        a.screenshot(Path(upload_json).parent / 'tiktok_error.png')
        raise
    out = {'posted': True, 'at': time.strftime('%Y-%m-%d %H:%M'), 'title': spec['title']}
    (Path(upload_json).parent / 'tiktok.json').write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding='utf-8')
    a.key('KEYCODE_HOME')
    print(json.dumps(out, ensure_ascii=False))
    return out


if __name__ == '__main__':
    time.sleep(random.uniform(0, 240))   # never on the exact minute
    post(sys.argv[1])
