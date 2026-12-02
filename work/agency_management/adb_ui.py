"""Tiny adb + uiautomator helper for driving Android apps (TikTok) from the PC. No LLM."""
import random
import re
import subprocess
import time
import xml.etree.ElementTree as ET
from pathlib import Path

import sys  # noqa: E402
from platform_paths import tool as _tool  # noqa: E402
ADB = _tool('adb', Path(__file__).resolve().parents[1] / 'android_platform_tools' / 'adb.exe')   # mac: brew install android-platform-tools


def sh(*args, timeout=60):
    p = subprocess.run([ADB, *args], capture_output=True, timeout=timeout)
    return p.stdout.decode('utf-8', 'replace')


def device():
    lines = [l for l in sh('devices').splitlines()[1:] if l.strip().endswith('device')]
    return lines[0].split()[0] if lines else None


def nodes():
    """All UI nodes on screen: dicts with text, desc, id, cls, clickable, bounds (x1,y1,x2,y2), center."""
    for _ in range(3):
        out = sh('exec-out', 'uiautomator', 'dump', '/dev/tty')
        i = out.find('<?xml')
        if i >= 0:
            xml = out[i:out.rfind('>') + 1]
            try:
                root = ET.fromstring(xml)
                break
            except ET.ParseError:
                pass
        time.sleep(1)
    else:
        return []
    res = []
    for n in root.iter('node'):
        b = list(map(int, re.findall(r'\d+', n.get('bounds', '[0,0][0,0]'))))
        res.append({'text': n.get('text', ''), 'desc': n.get('content-desc', ''), 'id': n.get('resource-id', ''),
                    'cls': n.get('class', ''), 'clickable': n.get('clickable') == 'true', 'checked': n.get('checked') == 'true',
                    'bounds': b, 'center': ((b[0] + b[2]) // 2, (b[1] + b[3]) // 2)})
    return res


def find(pattern, ns=None, field=('text', 'desc')):
    rx = re.compile(pattern, re.I)
    for n in ns if ns is not None else nodes():
        if any(rx.search(n[f] or '') for f in field):
            if n['bounds'][2] > n['bounds'][0] and n['bounds'][3] > n['bounds'][1]:
                return n
    return None


def pause(a=.6, b=1.6):
    """Human pace between actions."""
    time.sleep(random.uniform(a, b))


def tap(x, y=None):
    """Tap like a finger: a random point inside the element (not its exact centre), then a short human pause."""
    if isinstance(x, dict):
        b = x['bounds']
        w, h = b[2] - b[0], b[3] - b[1]
        x = int(random.gauss((b[0] + b[2]) / 2, w / 8)); y = int(random.gauss((b[1] + b[3]) / 2, h / 8))
        x = min(max(x, b[0] + w // 5), b[2] - w // 5); y = min(max(y, b[1] + h // 5), b[3] - h // 5)
    else:
        x += random.randint(-4, 4); y += random.randint(-4, 4)
    sh('shell', 'input', 'tap', str(x), str(y))
    pause(.5, 1.3)


def ascii_de(text):
    """'input text' only sends ASCII: German umlauts as ae/oe/ue/ss (standard German fallback spelling)."""
    for a, b in (('ä', 'ae'), ('ö', 'oe'), ('ü', 'ue'), ('Ä', 'Ae'), ('Ö', 'Oe'), ('Ü', 'Ue'), ('ß', 'ss'), ('–', '-'), ('—', '-')):
        text = text.replace(a, b)
    # 'input text' runs in the phone's shell: a line break or other control character would end the command there
    text = re.sub(r'[\x00-\x1f\x7f]+', ' ', text)
    return text.encode('ascii', 'ignore').decode()


def type_text(text):
    """Type with the phone's own input, in short bursts of 2-4 words with human pauses."""
    words, i = ascii_de(text).split(' '), 0
    while i < len(words):
        k = random.randint(2, 4)
        chunk = ' '.join(words[i:i + k]) + (' ' if i + k < len(words) else '')
        esc = re.sub(r'([\\&|()<>;\'"`$#*?!~\[\]{}^])', r'\\\1', chunk).replace(' ', '%s')
        sh('shell', 'input', 'text', esc)
        i += k
        time.sleep(random.uniform(.3, 1.0))


ADB_IME = 'com.android.adbkeyboard/.AdbIME'


def type_unicode(text):
    """Type any text incl. ä/ö/ü via the open-source ADBKeyboard (installed 2026-11-18), in short human-paced
    bursts; the normal keyboard is restored afterwards. Falls back to ASCII typing if ADBKeyboard is missing."""
    import base64
    if 'adbkeyboard' not in sh('shell', 'pm', 'list', 'packages', 'adbkeyboard'):
        return type_text(text)
    old = sh('shell', 'settings', 'get', 'secure', 'default_input_method').strip()
    sh('shell', 'ime', 'enable', ADB_IME)
    sh('shell', 'ime', 'set', ADB_IME)
    time.sleep(1)
    try:
        words, i = text.split(' '), 0
        while i < len(words):
            k = random.randint(2, 4)
            chunk = ' '.join(words[i:i + k]) + (' ' if i + k < len(words) else '')
            sh('shell', 'am', 'broadcast', '-a', 'ADB_INPUT_B64', '--es', 'msg',
               base64.b64encode(chunk.encode('utf-8')).decode())
            i += k
            time.sleep(random.uniform(.4, 1.1))
    finally:
        if old and old != ADB_IME and old != 'null':
            sh('shell', 'ime', 'set', old)


def wait_for(pattern, timeout=20, field=('text', 'desc')):
    end = time.time() + timeout
    while time.time() < end:
        n = find(pattern, field=field)
        if n:
            return n
        time.sleep(1)
    return None


def tap_text(pattern, timeout=20):
    n = wait_for(pattern, timeout)
    if not n:
        raise RuntimeError(f'not on screen: {pattern}')
    tap(n)
    return n


def screenshot(local):
    sh('shell', 'screencap', '-p', '/data/local/tmp/_shot.png')   # not /sdcard: it would show up in the gallery
    sh('pull', '/data/local/tmp/_shot.png', str(local))
    return local


def key(code):
    sh('shell', 'input', 'keyevent', str(code))
