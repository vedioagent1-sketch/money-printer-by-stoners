"""Usage limits of the writer CLIs (Codex, Claude): recognise them and read when they reset.

A limit is not a failure: the stage waits until the reset time and then resumes (no try is used up).
"""
import datetime as dt
import re

LIMIT_RX = re.compile(r"usage limit|hit your (?:usage |\d+[- ](?:hour|day) )?limit|limit reached|rate[- ]limit|quota exceeded|"
                      r"too many requests|out of (?:usage|credits)|\b429\b", re.I)
MONTHS = {m: i + 1 for i, m in enumerate(['jan', 'feb', 'mar', 'apr', 'may', 'jun', 'jul', 'aug', 'sep', 'oct', 'nov', 'dec'])}


class LimitError(RuntimeError):
    def __init__(self, host, message, retry_at=None):
        super().__init__(message)
        self.host, self.retry_at = host, retry_at


def is_limit(text):
    return bool(LIMIT_RX.search(text or ''))


def _hm(h, m, ampm):
    h, m = int(h), int(m or 0)
    if ampm:
        ampm = ampm.lower()
        if ampm.startswith('p') and h != 12:
            h += 12
        if ampm.startswith('a') and h == 12:
            h = 0
    return h, m


def parse_reset(text, now=None):
    """When does the limit reset? Local time (naive datetime), or None if the message does not say.

    Codex : "try again at Nov 20th, 2026 4:25 AM."   "try again in 2h 13m"   "try again in 45 minutes"
    Claude: "usage limit reached|1763600000"  "resets 4am"  "resets 3pm (Europe/London)"  "resets at 14:30"  "resets Nov 21, 9am"
    """
    now = now or dt.datetime.now()
    t = text or ''
    m = re.search(r'limit reached\|(\d{10})', t)
    if m:
        return dt.datetime.fromtimestamp(int(m.group(1)))
    m = re.search(r'(?:try again|resets?|available again)\s+in\s+(?:(\d+)\s*(?:h|hours?|hrs?))?\s*(?:(\d+)\s*(?:m|min|mins|minutes?))?', t, re.I)
    if m and (m.group(1) or m.group(2)):
        return now + dt.timedelta(hours=int(m.group(1) or 0), minutes=int(m.group(2) or 0) + 1)
    # "at Nov 20th, 2026 4:25 AM" / "resets Nov 21, 9am" / "resets Nov 21 at 9:00 AM"
    m = re.search(r'(?:try again|resets?)\s+(?:at\s+|on\s+)?([A-Z][a-z]{2})[a-z]*\.?\s+(\d{1,2})(?:st|nd|rd|th)?,?\s*(\d{4})?,?\s*(?:at\s+)?'
                  r'(\d{1,2})(?::(\d{2}))?\s*([AaPp]\.?[Mm]\.?)?', t)
    if m and m.group(1).lower() in MONTHS:
        h, mi = _hm(m.group(4), m.group(5), m.group(6))
        year = int(m.group(3) or now.year)
        when = dt.datetime(year, MONTHS[m.group(1).lower()], int(m.group(2)), h, mi)
        if not m.group(3) and when < now - dt.timedelta(days=30):
            when = when.replace(year=year + 1)
        return when
    # "resets 4am" / "resets at 14:30" / "try again at 4:25 PM" -> the next time the clock shows it
    m = re.search(r'(?:try again|resets?)\s+(?:at\s+)?(\d{1,2})(?::(\d{2}))?\s*([AaPp]\.?[Mm]\.?)?(?![\d/])', t)
    if m and (m.group(2) or m.group(3)):
        h, mi = _hm(m.group(1), m.group(2), m.group(3))
        when = now.replace(hour=h, minute=mi, second=0, microsecond=0)
        return when if when > now else when + dt.timedelta(days=1)
    return None


def raise_if_limit(host, text, now=None, fallback_minutes=60):
    """Raise LimitError when `text` (CLI output / error) is a usage-limit message."""
    if is_limit(text):
        at = parse_reset(text, now) or (now or dt.datetime.now()) + dt.timedelta(minutes=fallback_minutes)
        raise LimitError(host, f'{host} usage limit (resets {at:%Y-%m-%d %H:%M})', at)
