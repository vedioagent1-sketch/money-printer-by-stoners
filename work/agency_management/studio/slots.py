"""Posting times (owner, 22 Nov): how many videos go out per day on each platform, and when - chosen by the owner,
independent of how many are MADE per day.

A finished video takes the next free posting time of its platform and format: never more than the day's count, never
a time already booked. When more are made than posted, the extras simply take the next days' free times (a queue,
oldest first - the runner uploads one at a time in job order). Nothing is ever skipped or deleted.

What is booked is read from what really happened:
  YouTube - release.json of every video (the intent is written before the upload, so a running upload counts too)
  TikTok  - posted.json (every scheduled post with its slot)
"""
import datetime as dt
import json
import re
from pathlib import Path

FMT = '%Y-%m-%d %H:%M'
HORIZON_DAYS = 30


def parse_time(s):
    h, m = (int(x) for x in str(s).split(':'))
    if not (0 <= h < 24 and 0 <= m < 60):
        raise ValueError(f'not a time: {s}')
    return dt.time(h, m)


def spread(count, first='09:00', last='21:00'):
    """`count` posting times spread evenly over the day, on the quarter hour."""
    if count <= 0:
        return []
    a, b = (parse_time(x) for x in (first, last))
    lo, hi = a.hour * 60 + a.minute, b.hour * 60 + b.minute
    if count == 1:
        return [f'{(lo + hi) // 2 // 60:02d}:{(lo + hi) // 2 % 60 // 15 * 15:02d}']
    out = []
    for k in range(count):
        t = lo + round((hi - lo) * k / (count - 1) / 15) * 15
        out.append(f'{t // 60:02d}:{t % 60:02d}')
    return out


def times_for(count, times):
    """The owner's times when they match the count, else an even spread (the count always wins)."""
    clean = sorted(dict.fromkeys(str(t) for t in (times or [])))
    return clean if len(clean) == count else spread(count)


def next_slot(times, per_day, booked, now, lead=dt.timedelta(minutes=20), allow_now=True):
    """The next free posting time.
    times    - 'HH:MM' list of the day's posting times
    per_day  - at most this many posts a calendar day
    booked   - datetimes already taken (this platform + format)
    Returns a datetime, `now` when a posting time earlier today was missed and today still has room (publish at
    once, as before), or None when there is no room within HORIZON_DAYS (or the platform posts 0 a day)."""
    if per_day <= 0 or not times:
        return None
    ts = sorted(parse_time(t) for t in times)[:per_day]
    taken = {b.strftime(FMT) for b in booked}
    for d in range(HORIZON_DAYS):
        day = now.date() + dt.timedelta(days=d)
        if sum(1 for b in booked if b.date() == day) >= per_day:
            continue
        for t in ts:
            s = dt.datetime.combine(day, t)
            if s.strftime(FMT) in taken:
                continue
            if s >= now + lead:
                return s
            if d == 0 and allow_now:
                return now          # a missed time today: out now (counts for today)
    return None


# ---------------- what is booked ----------------
def _release_time(rec):
    slot = rec.get('slot')
    if slot and slot != 'now':
        try:
            return dt.datetime.strptime(slot, FMT)
        except ValueError:
            return None
    first = next((h.get('at') for h in rec.get('history', []) if h.get('to') == 'intended'), None)
    try:
        return dt.datetime.fromisoformat(first) if first else None
    except ValueError:
        return None


def youtube_booked(root, fmt, exclude=None):
    """Posting times of every daily YouTube video of this format (S = Short, L = long), from release.json."""
    out, seen = [], set()
    prefix = 'L' if fmt == 'long' else 'S'
    for d in Path(root).glob('Daily/*/*'):
        if d.name[:1] != prefix or not is_daily(d.name) or (exclude and d.resolve() == Path(exclude).resolve()):
            continue
        seen.add(d.name)
        t = None
        try:
            rec = json.loads((d / 'release.json').read_text(encoding='utf-8'))
            if rec.get('state') in ('intended', 'submitted', 'scheduled', 'public', 'unknown'):
                t = _release_time(rec)
        except (OSError, ValueError):
            pass
        if t is None:            # uploaded before release records existed (old factory): published.json
            try:
                pub = json.loads((d / 'published.json').read_text(encoding='utf-8'))
                t = (dt.datetime.strptime(pub['publish_at'], FMT) if pub.get('publish_at')
                     else dt.datetime.fromtimestamp((d / 'published.json').stat().st_mtime))
            except (OSError, ValueError, KeyError, TypeError):
                pass
        if t:
            out.append(t)
    try:      # videos the channel had already scheduled before this installation (channel_history.py)
        import channel_history
        out += [t for vid, t in channel_history.youtube_times(fmt, Path(root)) if vid not in seen]   # never twice
    except ImportError:
        pass
    return out


def tiktok_booked(tiktok_root):
    try:
        posted = json.loads((Path(tiktok_root) / 'posted.json').read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return []
    out = []
    for p in posted or []:
        try:
            out.append(dt.datetime.strptime(p['slot'], FMT))
        except (KeyError, TypeError, ValueError):
            pass
    return out


def queue(booked, now, per_day):
    """What is waiting: {'waiting': posts after today, 'days': how many days of posts that is, 'last': last date}."""
    later = sorted(b for b in booked if b.date() > now.date())
    return {'waiting': len(later), 'days': round(len(later) / per_day, 1) if per_day else 0,
            'last': later[-1].strftime('%Y-%m-%d') if later else None}


def is_daily(name):
    return bool(re.fullmatch(r'[SL]\d{8}(_\d+)?', name))
