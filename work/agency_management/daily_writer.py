"""Write a day's 6 jobs (5 Shorts + 1 long) and record the long narration. Runs at 20:00 for TOMORROW.

Writers (official CLIs, signed in with the owner's plans, no API keys):
  1. Codex  (codex exec)        - primary
  2. Claude (claude -p)         - fallback when Codex fails or is out of usage
Reserve: outputs/Reserve holds spare days (target 3). If both writers fail, a reserve day is used.
Voice for the long video: ElevenLabs website via BrowserOS neo while credits >= 15,000, else free Chatterbox.

python daily_writer.py                 # tomorrow
python daily_writer.py 2026-11-19      # a given date
python daily_writer.py --reserve       # just top the reserve up
"""
import datetime as dt
import json
import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
DAILY = ROOT / 'outputs' / 'Daily'
RESERVE = ROOT / 'outputs' / 'Reserve'
DOWNLOADS = Path.home() / 'Downloads'
LOG = HERE / 'Factory_Log.jsonl'
MIN_CREDITS = 15000
RESERVE_DAYS = 3
from config import CHANNEL_NAME, VOICE_NAME  # noqa: E402  (personal names live in config.local.json)
VOICE = VOICE_NAME


from sections.platform.runtime import Paths, paths_for


def _paths():
    return paths_for(Paths(DAILY, EXTRA, RESERVE, DAILY.parent / 'TikTok', LOG))


def log(**kw):
    kw['at'] = dt.datetime.now().isoformat(timespec='seconds')
    with _paths().log.open('a', encoding='utf-8') as f:
        f.write(json.dumps(kw) + '\n')
    print(kw, flush=True)


ACTIVITY = DAILY.parent / '_studio' / 'writer_activity.json'


def activity(step, **kw):
    """What the writer is doing right now, for the dashboard's Writer card (owner, 22 Nov: "why is it not visible on the
    dashboard what the writer is doing?"). One small file, rewritten at every step; it never stops the writer."""
    try:
        try:
            cur = json.loads(_paths().activity.read_text(encoding='utf-8-sig')) if _paths().activity.exists() else {}
        except (OSError, ValueError):
            cur = {}                                   # a damaged file never blocks the next report
        if kw.get('new'):
            cur = {'started': dt.datetime.now().isoformat(timespec='seconds'), 'pid': os.getpid(), 'steps': []}
        kw.pop('new', None)
        now = dt.datetime.now().isoformat(timespec='seconds')
        cur.update(kw, step=step, at=now)
        cur['steps'] = (cur.get('steps') or [])[-11:] + [{'at': now, 'step': step}]
        _paths().activity.parent.mkdir(parents=True, exist_ok=True)
        tmp = _paths().activity.with_suffix('.tmp')
        tmp.write_text(json.dumps(cur, indent=1, ensure_ascii=False), encoding='utf-8')
        tmp.replace(_paths().activity)
    except Exception:
        pass


def used_topics():
    seen = []
    for j in list(_paths().daily.glob('*/jobs/*.json')) + list(_paths().reserve.glob('*/*.json')):
        try:
            x = json.loads(j.read_text(encoding='utf-8-sig'))
            seen.append(x.get('title', ''))
        except Exception:
            pass
    import channel_history                       # an existing channel's videos from before this installation
    seen = channel_history.titles(_paths().daily.parent) + seen
    return [s for s in seen if s][-120:]


def performance():
    """Live winners/losers from YouTube Studio (perf_snapshot.py, refreshed before each writer run)."""
    try:
        import perf_snapshot
        activity('Reading the channel\'s latest views from YouTube Studio')
        perf_snapshot.main()
    except Exception as e:
        log(event='writer_error', step='perf_snapshot', error=str(e)[:200])
    f = HERE / 'Channel_Performance.md'
    return '\n\n' + f.read_text(encoding='utf-8') if f.exists() else ''


def prompt_for(tag):
    """The day's brief: the channel plan chosen in Setup, or the original Channel_Brief.md (channel_rules.py)."""
    import channel_rules
    plan = channel_rules.day_plan(tag)
    insights = HERE / 'Channel_Insights.local.md'   # this channel's own winners/losers (local only, never published)
    brief = (plan.brief.replace('{CHANNEL_NAME}', CHANNEL_NAME)
             .replace('{CHANNEL_INSIGHTS}', insights.read_text(encoding='utf-8').strip() if insights.exists() else ''))
    if plan.compare_id is None:                     # a generated brief carries no output section of its own
        brief += channel_rules.output_spec(plan)
    return (brief + performance()
            + '\n\nTITLES ALREADY USED (never repeat these topics):\n- ' + '\n- '.join(used_topics() or ['none'])
            + f'\n\nUse exactly these ids: {", ".join(plan.ids)}.'
            + '\nReply with ONLY the JSON array (no markdown fence, no commentary).')


# ---------------- writers ----------------
def binaries():
    from platform_paths import binaries as b
    return b()


def codex_write(prompt):
    from sections.writing.cli import run_cli
    out = HERE / '_codex_last.txt'
    out.unlink(missing_ok=True)
    p = run_cli([binaries()['codex'], 'exec', '--skip-git-repo-check', '--ephemeral', '-s', 'read-only',
                        '-c', 'model_reasoning_effort="high"', '-o', str(out), '-'],
                       input=prompt, capture_output=True, text=True, encoding='utf-8', timeout=40 * 60, cwd=str(HERE))
    if p.returncode or not out.exists():
        raise RuntimeError('codex failed: ' + (p.stderr or p.stdout)[-300:])
    return out.read_text(encoding='utf-8')


def claude_write(prompt):
    from sections.writing.cli import run_cli
    p = run_cli([binaries()['claude'], '-p', '--model', 'claude-sonnet-5-5', '--effort', 'medium',
                        '--allowedTools', 'WebSearch', 'WebFetch', '--output-format', 'text'],
                       input=prompt, capture_output=True, text=True, encoding='utf-8', timeout=40 * 60, cwd=str(HERE))
    if p.returncode or not p.stdout.strip():
        raise RuntimeError('claude failed: ' + (p.stderr or p.stdout)[-300:])
    return p.stdout


def writer_chain(default):
    """The writers to try, in order: the ones the owner chose in Setup ("Connect your AI"), or `default` on an
    installation that never used Setup. Pay-per-use keys and the local model go through onboarding.writers, which
    checks the monthly spending limit before every call."""
    try:
        from onboarding import service, writers
        from onboarding.store import Store
        store = Store()
        order = service.writing_order(store)
    except Exception:
        return default
    if order is None:
        return default
    by = {'claude_cli': ('claude', claude_write), 'codex_cli': ('codex', codex_write)}
    chain = []
    for w in order:
        if w in by:
            chain.append(by[w])
        else:
            chain.append((w, lambda prompt, w=w: writers.generate(w, prompt, service.writer_prefs(store),
                                                                  writers.load_secrets(), store.root / 'spend.jsonl')))
    return tuple(chain) or default

def copied_number(tag):
    """Episode number of the "Copied?" series: 1 + episodes written on earlier days (same day = same number)."""
    n = 0
    for f in _paths().daily.glob('*/jobs/S*_5.json'):
        if f.parent.parent.name.replace('-', '') >= tag:
            continue
        try:
            if json.loads(f.read_text(encoding='utf-8-sig')).get('compare'):
                n += 1
        except Exception:
            pass
    return n + 1


def parse_jobs(text, tag, ids=None, limits=None):
    """limits (special orders with a custom length): (lo, hi) spoken words for every job."""
    m = re.search(r'\[\s*\{.*\}\s*\]', text, re.S)
    if not m:
        raise ValueError('no JSON array in reply')
    jobs = json.loads(m.group(0))
    import channel_rules
    plan = channel_rules.day_plan(tag) if not ids else None
    want = set(ids) if ids else set(plan.ids)
    good, problems = [], []
    for j in jobs:
        jid = j.get('id')
        if jid not in want:
            problems.append(f'{jid}: unexpected id'); continue
        miss = [k for k in ('format', 'script', 'title', 'description', 'tags', 'broll') if not j.get(k)]
        if miss:
            problems.append(f'{jid}: missing {miss}'); continue
        n = len(re.sub(r'\*', '', j['script']).split())
        compare = j.get('compare') if isinstance(j.get('compare'), dict) else None
        if plan and jid == plan.compare_id:         # the original channel's daily "Copied?" episode only
            need = [k for k in ('a_query', 'a_label', 'b_query', 'b_label', 'bar') if not (compare or {}).get(k)]
            if need:
                problems.append(f'{jid}: the "Copied?" Short needs a "compare" field with {need}'); continue
        # 21 Nov: Shorts 20-30 s (50-75 words); the "Copied?" episode 10-15 s (25-45 words)
        lo, hi = limits or ((22, 50) if compare else (45, 85) if j['format'] == 'short' else (850, 1250))
        if plan and jid in plan.recipes and not limits and not compare:
            lo, hi = channel_rules.word_range(plan.recipes[jid][1], j['format'])
        if not lo <= n <= hi:
            problems.append(f'{jid}: {n} words (want {lo}-{hi})'); continue
        if compare and not re.match(r'(?i)copied\?', j['title']):
            j['title'] = f'Copied? #{copied_number(tag)}: ' + j['title'].strip()
        if j['format'] == 'short' and not j['title'].endswith('#Shorts'):
            j['title'] = j['title'].rstrip() + ' #Shorts'
        if len(j['title']) > 100:
            problems.append(f'{jid}: title too long'); continue
        if plan and jid in plan.recipes:
            from onboarding.recipes import RECIPES
            j['series'], j['recipe_id'] = plan.recipes[jid]
            recipe = RECIPES[j['recipe_id']]
            if j['recipe_id'] in ('owner_demo', 'screen_tutorial'):
                j['footage_dir'] = plan.footage_dir
            if recipe.look != 'automatic':
                j['look'] = recipe.look
        good.append(j)
    return good, problems


def _sents(s):
    return [x for x in re.split(r'(?<=[.?!])\s+', re.sub(r'\*', '', s or '').strip()) if x]


def _norm(s):
    return re.sub(r'[^a-z0-9 ]', '', (s or '').lower()).split()


def _same(a, b):
    a, b = set(_norm(a)), set(_norm(b))
    return bool(a and b) and len(a & b) / len(a | b) >= .8


def recent_openings(days=14):
    """First 3 words of every script written in the last `days` days (for the cross-day sameness check)."""
    cut = dt.date.today() - dt.timedelta(days=days)
    out = set()
    for f in list(_paths().daily.glob('*/jobs/*.json')) + list((ROOT / 'outputs' / 'Extra').glob('*/jobs/*.json')):   # special Shorts count too
        try:
            if dt.date.fromisoformat(f.parent.parent.name[:10]) < cut:
                continue
            first = _sents(json.loads(f.read_text(encoding='utf-8-sig')).get('script'))[:1]
            if first:
                out.add(' '.join(_norm(first[0])[:3]))
        except Exception:
            pass
    import channel_history                       # openings already used on the channel before this installation
    out |= {' '.join(_norm(line)[:3]) for line in channel_history.openings(days, _paths().daily.parent)}
    return out


def sameness(jobs):
    """YouTube 'inauthentic content' guard (July 2025): a day's videos must not share one template.
    Returns a list of problems for the writer's repair round (empty = varied enough)."""
    shorts = [j for j in jobs if j.get('format') == 'short']
    probs = []
    kinds = {'hook_type': 7, 'ending_type': 5}       # formulas listed in channel_rules.CRAFT
    for field, k in kinds.items():
        vals = [str(j.get(field) or '').lower() for j in shorts]
        most = -(-len(vals) // k)                     # up to 8 Shorts a day (22 Nov): repeats only once all are used
        dup = sorted({v for v in vals if vals.count(v) > most})
        if '' in vals:
            probs.append(f'every Short needs "{field}"')
        elif dup:
            probs.append(f'{field} repeated across Shorts: {dup} - use each one at most {most}x')
    echo = [j['id'] for j in shorts if len(_sents(j['script'])) > 1 and _same(_sents(j['script'])[0], _sents(j['script'])[-1])]
    if echo:
        probs.append(f'{echo}: last line repeats the first line - end differently')
    starts, past = {}, recent_openings()
    for j in jobs:
        k = ' '.join(_norm((_sents(j['script']) or [''])[0])[:3])
        if k in starts:
            probs.append(f'{j["id"]} and {starts[k]} start with the same words "{k}"')
        elif k in past:
            probs.append(f'{j["id"]} starts with "{k}", like a script from the last 2 weeks')
        starts.setdefault(k, j['id'])
        # shouty caps runs ("A DEAD MAN", "ONE COIN TOSS") outside *STARS*; single acronyms/codenames (CIA, SHIELD) are fine
        if re.search(r'\b[A-Z]{2,}\s+[A-Z]{2,}\b|\b[A-Z]\s+[A-Z]{3,}\s+[A-Z]{2,}\b', re.sub(r'\*[^*]+\*', '', j['script'])):
            probs.append(f'{j["id"]}: ALL-CAPS phrase in the script (use *STARS* for emphasis)')
    tails = {}
    for j in jobs:   # shared stock endings in the description's first line ("One word.", "Yes or no.")
        line = (j.get('description') or '').split('\n')[0]
        tail = ' '.join(_norm(_sents(line)[-1] if _sents(line) else '')[-2:])
        if tail:
            tails.setdefault(tail, []).append(j['id'])
    for tail, ids in tails.items():
        if len(ids) > 1:
            probs.append(f'descriptions of {ids} share the same ending "{tail}" - word each one freshly')
    for p in ('one word', 'yes or no'):
        hit = [j['id'] for j in jobs if p in ' '.join(_norm(j.get('description', '') + ' ' + j.get('comment_question', '')))]
        if hit:
            probs.append(f'{hit}: stock phrase "{p}" - word the question freshly')
    return probs


def write_day(tag):
    """Returns the day's validated jobs (6 on the original channel; the plan's count otherwise) or raises.
    Codex first, then Claude; each gets one repair round."""
    import channel_rules
    want = channel_rules.day_plan(tag).count
    prompt = prompt_for(tag)
    chain = writer_chain((('codex', codex_write), ('claude', claude_write)))
    for k, (name, fn) in enumerate(chain):
        try:
            activity(f'{name.capitalize()} is writing {want} scripts' + (' (backup writer)' if k else ''), writer=name, want=want)
            text = fn(prompt)
            jobs, problems = parse_jobs(text, tag)
            activity(f'Checking {name.capitalize()}\'s scripts: {len(jobs)} of {want} usable', writer=name, usable=len(jobs))
            if len(jobs) == want:
                problems = sameness(jobs)
                if problems:   # same-template day: one rewrite round, keep the better of the two
                    activity(f'Variety check found {len(problems)} problem(s): {name.capitalize()} rewrites them', writer=name)
                    log(event='writer_variety', step=name, error='; '.join(problems)[:300])
                    fix = (prompt + '\n\nYour answer is too samey (YouTube demonetises channels whose videos follow one template). '
                           f'Fix these and resend ALL {want} jobs:\n- ' + '\n- '.join(problems) + '\n\nPrevious answer:\n' + text[:20000])
                    jobs2, _ = parse_jobs(fn(fix), tag)
                    if len(jobs2) == want and len(sameness(jobs2)) < len(problems):
                        jobs = jobs2
                    left = sameness(jobs)
                    log(event='intake', id=f'variety check: {len(problems)} -> {len(left)} problems')
            if len(jobs) < want:
                activity(f'{len(jobs)} of {want} scripts usable: {name.capitalize()} fixes the rest', writer=name,
                         problem='; '.join(problems)[:200])
                fix = (prompt + f'\n\nYour previous answer had these problems, fix them and resend ALL {want} jobs:\n- '
                       + '\n- '.join(problems) + '\n\nPrevious answer:\n' + text[:20000])
                jobs, problems = parse_jobs(fn(fix), tag)
            if len(jobs) == want:
                log(event='intake', id=f'{name} wrote {want} scripts ({tag})')
                return jobs
            activity(f'{name.capitalize()} could not deliver usable scripts', writer=name, problem='; '.join(problems)[:200])
            log(event='writer_error', step=name, error='; '.join(problems)[:300])
        except Exception as e:
            activity(f'{name.capitalize()} failed', writer=name, problem=str(e)[:200])
            log(event='writer_error', step=name, error=str(e)[:300])
    raise RuntimeError('both writers failed')


# ---------------- extra Shorts on a trending topic (factory.py extra "<topic>" N) ----------------
EXTRA = ROOT / 'outputs' / 'Extra'


# What a special order can ask for (dashboard + `python -m studio order`). Speaking speed of the free Chatterbox voice,
# measured on our own videos: Shorts ~150 words/min (pauses, slams), long videos ~185 words/min.
EXTRA_WPM = {'short': 150, 'long': 185}
EXTRA_SECONDS = {'short': (20, 175, 45), 'long': (180, 900, 390)}   # min, max, default (a Short must stay under 3 min)
EXTRA_STYLES = {
    'auto': 'pick the strongest angle for this topic',
    'hidden_detail': '"Hidden detail": a detail almost nobody noticed and what it means',
    'real_story': '"The real story behind it": the true event, person or programme it was based on',
    'theory': '"Theory or truth?": a famous theory, the evidence for and against, the viewer decides',
    'meaning': '"What this really means": symbolism / message decoded',
    'missed': '"You missed this": a connection between two works, or a foreshadowing payoff',
    'news': '"Breaking it down": the latest confirmed news on it, what it means and what comes next',
    'ranked': '"Ranked": a countdown list (e.g. top 5) with a clear reason for each place and a surprising number one',
    'timeline': '"The full story": a timeline from the beginning to today, with dates',
    'explained': '"Explained": the ending / plot / lore explained clearly for someone confused by it',
    'versus': '"Versus": two characters, films or versions compared, then a clear verdict',
}
LOOKS = ['case_file', 'noir', 'cold', 'archive', 'neon']


def extra_words(fmt, seconds):
    """Target and accepted spoken-word range for a special video of `seconds` seconds."""
    target = round(seconds * EXTRA_WPM[fmt] / 60)
    return target, (max(40, round(target * .85)), round(target * 1.12))


def reserve_ids(jobs_dir, letter, tag, first, n):
    """Claim n unused job ids atomically. Two orders placed at the same moment used to count the same files (the jobs
    only appear minutes later, after writing) and get the same ids; an exclusive create lets exactly one claim each."""
    held = jobs_dir / '.reserved'
    held.mkdir(parents=True, exist_ok=True)
    out, k = [], first
    while len(out) < n:
        jid = f'{letter}{tag}_{k}'
        k += 1
        if (jobs_dir / f'{jid}.json').exists():
            continue
        try:
            os.close(os.open(held / jid, os.O_CREAT | os.O_EXCL | os.O_WRONLY))
        except FileExistsError:
            continue
        out.append(jid)
    return out


def write_extra(topic, n=2, fmt='short', seconds=None, style='auto', look=None):
    """N special videos about one topic (Shorts or long videos, any length within EXTRA_SECONDS), written by the same
    writers + brief + variety check. Claude goes first here (it can search the web for today's news); Codex is the fallback.
    Jobs land in outputs/Extra/<today>/jobs; the engine makes them first and uploads them to YouTube only."""
    fmt = 'long' if fmt == 'long' else 'short'
    lo_s, hi_s, default = EXTRA_SECONDS[fmt]
    seconds = max(lo_s, min(hi_s, int(seconds or default)))
    style = style if style in EXTRA_STYLES else 'auto'
    look = look if look in LOOKS else None
    target, limits = extra_words(fmt, seconds)
    day = dt.date.today(); tag = day.strftime('%Y%m%d')
    jobs_dir = _paths().extra / str(day) / 'jobs'; jobs_dir.mkdir(parents=True, exist_ok=True)
    # S<date>_6, _7 ... never clash with the daily _1.._5; L<date>_2, _3 ... never with the daily L<date>
    ids = reserve_ids(jobs_dir, 'S' if fmt == 'short' else 'L', tag, 6 if fmt == 'short' else 2, n)
    mins = f'{seconds // 60} min {seconds % 60} s' if seconds >= 60 else f'{seconds} s'
    what = (f'Write ONLY {n} Short{"s" if n > 1 else ""} (format "short", no long video)' if fmt == 'short' else
            f'Write ONLY {n} long video{"s" if n > 1 else ""} (format "long", no Shorts), structured like the brief\'s LONG '
            f'video (hook in the first 2 sentences, a new reveal every 60-90 s, side-picking question at the end), with '
            f'12 broll queries, 3-4 cards and a thumb_text')
    prompt = (prompt_for(tag).rsplit('\n\nUse these ids:', 1)[0]
              + f'\n\nOVERRIDE FOR THIS RUN - ignore "TODAY = 1 long video + 5 Shorts", the fixed Short formats and the '
              f'fixed lengths above:\n{what} about this topic: {topic}\n'
              f'STYLE: {EXTRA_STYLES[style]}.\n'
              f'First search the web for the latest confirmed facts on it (today is {day:%d %B %Y})'
              + (' and build each video on a different, specific, verifiable angle' if n > 1 else '') +
              f'. Every fact must be confirmed by a real source; frame anything else as a rumour or theory. '
              f'Each video still needs its own hook_type and ending_type.\n'
              f'LENGTH IS A HARD LIMIT: the owner wants about {mins} per video = about {target} spoken words '
              f'(accepted: {limits[0]}-{limits[1]} words). Count the words before you reply; anything outside is rejected.\n'
              f'Use these ids: {", ".join(ids)}.\nReply with ONLY the JSON array (no markdown fence, no commentary).')
    for name, fn in writer_chain((('claude', claude_write), ('codex', codex_write))):
        try:
            text = fn(prompt)
            jobs, problems = parse_jobs(text, tag, ids, limits)
            jobs = [j for j in jobs if j.get('format') == fmt]
            if len(jobs) < n and problems:   # one repair round, like the nightly writer (20 Nov: 326-word script rejected)
                fix = (prompt + '\n\nYour previous answer had these problems, fix them and resend ALL jobs:\n- '
                       + '\n- '.join(problems) + '\n\nPrevious answer:\n' + text[:12000])
                text = fn(fix)
                jobs, problems = parse_jobs(text, tag, ids, limits)
                jobs = [j for j in jobs if j.get('format') == fmt]
            if len(jobs) == n:
                problems = sameness(jobs)
                if problems:
                    fix = (prompt + '\n\nFix these and resend ALL jobs:\n- ' + '\n- '.join(problems) + '\n\nPrevious answer:\n' + text[:12000])
                    jobs2, _ = parse_jobs(fn(fix), tag, ids, limits)
                    jobs2 = [j for j in jobs2 if j.get('format') == fmt]
                    if len(jobs2) == n and len(sameness(jobs2)) < len(problems):
                        jobs = jobs2
                for j in jobs:
                    j['out_dir'] = str(_paths().extra / str(day)); j['extra_topic'] = topic
                    j['extra'] = {'format': fmt, 'seconds': seconds, 'style': style, 'look': look or 'auto'}
                    if look:
                        j['look'] = look          # the editor uses job['look'] instead of the daily rotation
                    (jobs_dir / f"{j['id']}.json").write_text(json.dumps(j, indent=1), encoding='utf-8')
                log(event='intake', id=f'{name} wrote {n} special {fmt} video(s), ~{seconds}s, {style}: {topic[:60]}')
                return jobs
            log(event='writer_error', step=f'extra-{name}', error='; '.join(problems)[:300])
        except Exception as e:
            log(event='writer_error', step=f'extra-{name}', error=str(e)[:300])
    raise RuntimeError('both writers failed for the extra Shorts')


# ---------------- reserve ----------------
def reserve_days():
    return sorted(p for p in _paths().reserve.glob('R*') if len(list(p.glob('*.json'))) == 6) if _paths().reserve.exists() else []


def top_up_reserve(max_new=1):
    made = 0
    while len(reserve_days()) < RESERVE_DAYS and made < max_new:
        tag = 'R' + dt.datetime.now().strftime('%Y%m%d%H%M')
        jobs = write_day(tag)
        d = _paths().reserve / tag; d.mkdir(parents=True, exist_ok=True)
        for j in jobs:
            (d / f"{j['id']}.json").write_text(json.dumps(j, indent=1), encoding='utf-8')
        made += 1
        log(event='intake', id=f'reserve topped up ({len(reserve_days())}/{RESERVE_DAYS} days)')


def use_reserve(day):
    days = reserve_days()
    if not days:
        raise RuntimeError('reserve empty')
    src, ds = days[0], day.strftime('%Y%m%d')
    out = []
    for f in sorted(src.glob('*.json')):
        j = json.loads(f.read_text(encoding='utf-8'))
        j['id'] = re.sub(r'^([SL])R\d+', lambda m: m.group(1) + ds, j['id'])
        out.append(j)
    shutil.rmtree(src)
    log(event='intake', id=f'used reserve day {src.name} for {day}')
    return out


# ---------------- ElevenLabs (long narration) ----------------
def download_history_take(neo, page, text, out_mp3):
    """Download the matching script and configured voice from the current History UI."""
    def open_history(reload):
        # 21 Nov: a fresh take can take minutes to show up, and an already-open History list does not refresh by itself
        # (the Apollo 13 take was generated and paid for, but never seen) -> reload the page and reopen History.
        neo.run(f"""const p=browser.page({page});{'await p.reload();' if reload else ''}await p.press('Escape');await p.press('Escape');
          const active=await p.evaluateInPage(()=>!!document.querySelector('[data-testid=history-download-button]'));if(active.value)return true;
          await p.waitForText('History',{{timeout:15000}});const s=await p.snapshot();
          const h=s.refs.find(x=>x.role==='tab'&&x.name==='History');
          if(!h)throw Error('History tab missing');await p.click(h.ref);
          await p.waitForSelector('[data-testid="history-download-button"]',{{timeout:15000}});return true;""")
    open_history(False)
    script = json.dumps(' '.join(text.split()))
    voice = json.dumps(VOICE)
    for k in range(40):                     # about 5 minutes
        if k and k % 5 == 0:
            try:
                open_history(True)
            except Exception:
                pass
        found = neo.run(f"""const p=browser.page({page});const r=await p.evaluateInPage(()=>{{
          const norm=t=>t.replace(/\\s+/g,' ').trim();
          for(const b of document.querySelectorAll('[data-testid="history-download-button"]')){{
            const row=norm(b.closest('li')?.innerText||'');
            if(row.startsWith({script}+' ') && row.slice({script}.length).includes({voice})){{
              const rowEl=b.closest('li');rowEl.scrollIntoView({{block:'center'}});
              const box=rowEl.getBoundingClientRect();return [box.x+box.width/2,box.y+box.height/2];   // the ROW
            }}
          }}return false;}});return r.value;""")
        if found:
            break
        time.sleep(5)
    else:
        raise RuntimeError('download: matching history recording not found')
    # 21 Nov: the row's buttons have zero size until the mouse is over the row -> hover the row, then measure the button
    row = found
    neo.run(f"const p=browser.page({page});await p.hoverAt(...{json.dumps(row)});await p.waitForTime(400);return 1;")
    found = neo.run(f"""const p=browser.page({page});const r=await p.evaluateInPage(()=>{{
      const li=document.elementFromPoint(...{json.dumps(row)})?.closest('li');const b=li?.querySelector('[data-testid="history-download-button"]');
      if(!b)return false;const x=b.getBoundingClientRect();return x.width?[x.x+x.width/2,x.y+x.height/2]:false;}});return r.value;""")
    if not found:
        raise RuntimeError('download: button did not appear on hover')
    before = set(DOWNLOADS.glob('ElevenLabs_*.mp3'))
    neo.run(f"""const p=browser.page({page});await p.hoverAt(...{json.dumps(found)});
      await p.waitForTime(350);
      const hit=await p.evaluateInPage(()=>document.elementFromPoint(...{json.dumps(found)})?.closest('[data-testid="history-download-button"]')?.closest('li')?.innerText.replace(/\\s+/g,' ').trim());
      if(!hit.value?.startsWith({script}+' '))throw Error('matched download button is obscured');await p.clickAt(...{json.dumps(found)});
      await p.waitForText('MP3',{{timeout:6000}});let s=await p.snapshot();
      const fmt=s.refs.find(x=>x.role==='menuitem'&&x.name==='MP3');
      if(!fmt)throw Error('MP3 menu missing');await p.hover(fmt.ref);
      await p.waitForText('128kbps',{{timeout:6000}});s=await p.snapshot();
      const file=s.refs.find(x=>x.role==='menuitem'&&/MP3.*128kbps/i.test(x.name));
      if(!file)throw Error('MP3 download option missing');await p.click(file.ref);return true;""")
    for _ in range(30):
        time.sleep(2)
        files = set(DOWNLOADS.glob('ElevenLabs_*.mp3')) - before
        if len(files) > 1:
            raise RuntimeError('download: multiple new recordings, cannot identify the take')
        if files:
            file = files.pop()
            if file.stat().st_size and duration(file) > 0:
                shutil.copyfile(file, out_mp3)
                return out_mp3
    raise RuntimeError('download did not appear')


def record_long(script, out_mp3):
    from neo_transport import Neo
    neo = Neo()
    text = re.sub(r'\s*\n+\s*', ' ', re.sub(r'\*(.+?)\*', r'\1', script)).strip()   # ONE paragraph: v4 voices only the first block
    page = neo.run("const p=await browser.open('https://elevenlabs.io/app/speech-synthesis/text-to-speech');return p.id;")   # each neo run is capped at 30 s
    r = None
    for _ in range(6):
        # Since ~18 Nov the page shows "N credits remaining" only once the editor holds text, and a notifications panel
        # can cover it: close popups, put one character in the editor (it is cleared before the script goes in), then read.
        r = neo.run(f"""const p=browser.page({page});await p.waitForText({json.dumps(VOICE)},{{timeout:12000}});await p.press('Escape');
          await p.evaluateInPage(()=>{{const ed=document.querySelector('[contenteditable="true"]');if(!ed)return 0;ed.focus();return 1;}});
          await p.insertText('.');const ok=await p.waitForText('credits remaining',{{timeout:10000}});if(!ok.matched)return null;
          const e=await p.evaluateInPage(()=>{{const t=document.body.innerText;const m=t.match(/([\\d,]+) credits remaining/);return {{c:m?m[1]:'0',v:t.includes({json.dumps(VOICE)})}};}});
          return {{credits:+e.value.c.replace(/,/g,''),voice:e.value.v}};""")
        if r:
            break
    if not r:
        raise RuntimeError('ElevenLabs page did not load (signed out?)')
    credits = r['credits']
    try:
        if credits < MIN_CREDITS + len(text):
            raise RuntimeError(f'credits {credits} below floor')
        if not r['voice']:
            raise RuntimeError('voice not selected')
        # Every step is a separate short run (neo caps each run at 30 s) and reads the DOM directly (snapshots of the
        # long history list were too slow).
        # The editor keeps the previous draft across visits: select everything inside it and delete first.
        clear = """await p.evaluateInPage(()=>{const ed=document.querySelector('[contenteditable="true"]');ed.focus();const r=document.createRange();
          r.selectNodeContents(ed);const s=window.getSelection();s.removeAllRanges();s.addRange(r);return 1;});await p.press('Backspace');"""
        neo.run(f"const p=browser.page({page});{clear}await p.waitForTime(500);{clear}return 1;")
        for k in range(0, len(text), 1500):
            neo.run(f"const p=browser.page({page});await p.insertText({json.dumps(text[k:k + 1500])});return 1;")
        n = neo.run(f"""const p=browser.page({page});const e=await p.evaluateInPage(()=>{{const m=document.body.innerText.match(/([\\d,]+)\\s*\\/\\s*([\\d,]+)/);
          return m?[+m[1].replace(/,/g,''),+m[2].replace(/,/g,'')]:null;}});return e.value;""")
        if not n:
            raise RuntimeError('cannot verify editor character count')
        if n[0] > n[1] or abs(n[0] - len(text)) > 200:
            raise RuntimeError(f'editor holds {n[0]} chars (limit {n[1]}, script {len(text)})')
        neo.run(f"""const p=browser.page({page});const s=await p.snapshot({{mode:'interactive'}});
          const g=s.refs.find(x=>x.role==='button'&&/^(Generate|Regenerate) speech/.test(x.name||''));
          if(!g)throw Error('Generate button not found');await p.click(g.ref);return true;""")
        for _ in range(48):
            time.sleep(15)
            left = neo.run(f"""const p=browser.page({page});const r=await p.evaluateInPage(()=>{{
              const m=document.body.innerText.match(/([\\d,]+) credits remaining/);
              return m?Number(m[1].replace(/,/g,'')):null;}});return r.value;""")
            if left is not None and left < credits:
                return download_history_take(neo, page, text, out_mp3), left
        raise RuntimeError('generation status unknown; using local narration')
    finally:
        try:
            neo.run(f'await browser.page({page}).close();return 1;')
        except Exception:
            pass


def duration(path):
    from sections.common import duration as probe_duration, settings
    return probe_duration(path, settings()['ffprobe'], invalid=0.0)


# ---------------- main ----------------
def main(day, defer_long=False):
    folder = _paths().daily / str(day); jobs_dir = folder / 'jobs'; jobs_dir.mkdir(parents=True, exist_ok=True)
    tag = day.strftime('%Y%m%d')
    import channel_rules
    want = channel_rules.day_plan(tag, day).count
    if not want:                                     # a fresh install before Setup: no channel plan, nothing to write
        activity('Nothing to write: no channel plan yet - finish Setup on the dashboard', new=True, day=str(day),
                 want=0, done=True)
        return
    activity(f'Starting: {want} scripts for {day}', new=True, day=str(day), want=want, done=False)
    if len(list(jobs_dir.glob('*.json'))) < want:
        try:
            jobs = write_day(tag)
        except Exception as e:
            log(event='writer_error', step='day', error=str(e)[:200])
            activity('Both writers failed: using a ready-made reserve day', problem=str(e)[:200])
            jobs = use_reserve(day)
        for j in jobs:
            j['out_dir'] = str(folder)
            (jobs_dir / f"{j['id']}.json").write_text(json.dumps(j, indent=1), encoding='utf-8')
        activity(f'Saved {len(jobs)} scripts: the factory starts making them', saved=len(jobs))
    else:
        activity(f'{day} already has its scripts', saved=want)
    lj = next(jobs_dir.glob('L*.json'), None)
    if lj and defer_long:
        job = json.loads(lj.read_text(encoding='utf-8-sig'))
        if not job.get('voice') and not job.get('narration'):
            job['voice'] = 'chatterbox' if (HERE / 'ElevenLabs_PAUSED').exists() else 'elevenlabs'
            lj.write_text(json.dumps(job, indent=1), encoding='utf-8')
    if lj and not defer_long:
        job = json.loads(lj.read_text(encoding='utf-8-sig'))
        if (HERE / 'ElevenLabs_PAUSED').exists() and not job.get('narration'):   # delete the file to use ElevenLabs again
            job['voice'] = 'chatterbox'
            log(event='intake', id='ElevenLabs paused (ElevenLabs_PAUSED file) - long narration uses Chatterbox')
        if not job.get('narration') and job.get('voice') != 'chatterbox':
            out = str(folder / f'{lj.stem}_narration.mp3')
            try:
                mp3, left = record_long(job['script'], out)
                secs = duration(mp3)
                if not 300 <= secs <= 480:
                    raise RuntimeError(f'narration {secs:.0f}s outside 5-8 min')
                job['narration'] = mp3
                log(event='intake', id=f'ElevenLabs narration {secs / 60:.1f} min, {left} credits left')
            except Exception as e:
                job['voice'] = 'chatterbox'
                log(event='writer_error', step='elevenlabs', error=str(e)[:300])
            lj.write_text(json.dumps(job, indent=1), encoding='utf-8')
    try:
        activity('Writing one spare day for the reserve (used if both writers fail some night)')
        top_up_reserve(max_new=1)
    except Exception as e:
        log(event='writer_error', step='reserve', error=str(e)[:200])
    activity('Done', done=True)


if __name__ == '__main__':
    a = sys.argv[1:]
    if a == ['--reserve']:
        top_up_reserve(max_new=RESERVE_DAYS)
    elif a[:1] == ['--extra']:          # daily_writer.py --extra "<topic>" [N]
        write_extra(a[1], int(a[2]) if len(a) > 2 else 2)
    else:
        main(dt.date.fromisoformat(a[0]) if a else dt.date.today() + dt.timedelta(days=1))
