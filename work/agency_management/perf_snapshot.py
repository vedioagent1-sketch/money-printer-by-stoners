"""Nightly feedback loop: read our Shorts' views from YouTube Studio and write Channel_Performance.md,
which daily_writer.py appends to the writer prompt (winners to imitate, losers to avoid). No LLM.

python perf_snapshot.py
Only Shorts older than 48 h are judged (younger ones are still in their first test).
Winners = top quarter by views, losers = bottom quarter.
"""
import datetime as dt
import json
import re
import statistics
import sys
from pathlib import Path

HERE = Path(__file__).parent
from neo_transport import Neo  # noqa: E402

from config import CHANNEL, require  # noqa: E402  (personal value lives in config.local.json)
OUT = HERE / 'Channel_Performance.md'
RAW = HERE / 'perf_snapshot.json'


def read_rows(neo, n=60):
    r = neo.run(f"""const p=await browser.open('https://studio.youtube.com/channel/{CHANNEL}/videos/short');
      await p.waitForSelector('ytcp-video-row',{{timeout:20000}});
      const e=await p.evaluateInPage(()=>[...document.querySelectorAll('ytcp-video-row')].slice(0,{n}).map(r=>{{
        const a=r.querySelector('a#video-title');
        const c=s=>{{const x=r.querySelector(s);return x?x.innerText.replace(/\\s+/g,' ').trim():''}};
        return {{id:a?(a.href.match(/video\\/([^/]+)/)||[])[1]:null,title:a?a.innerText.trim():'',
                date:c('.tablecell-date'),views:c('.tablecell-views'),comments:c('.tablecell-comments')}};}}));
      await p.close();return e.value;""")
    return r if isinstance(r, list) else (r.get('value') or [])


def num(s):
    s = (s or '').replace(',', '').strip()
    m = re.match(r'([\d.]+)\s*([KM]?)', s)
    if not m:
        return 0
    return int(float(m.group(1)) * {'': 1, 'K': 1000, 'M': 1000000}[m.group(2)])


def day_of(s):
    m = re.search(r'([A-Z][a-z]{2}) (\d{1,2}), (\d{4})', s or '')
    return dt.datetime.strptime(' '.join(m.groups()), '%b %d %Y').date() if m else None


def main():
    require()   # analytics only make sense for a connected channel (raises config.NotConnected, callers may carry on)
    neo = Neo()
    rows = [r for r in read_rows(neo) if r.get('id') and 'Published' in (r.get('date') or '')]
    today = dt.date.today()
    for r in rows:
        r['v'] = num(r['views']); r['c'] = num(r['comments']); r['d'] = day_of(r['date'])
    judged = [r for r in rows if r['d'] and (today - r['d']).days >= 2]
    RAW.write_text(json.dumps({'at': dt.datetime.now().isoformat(timespec='minutes'),
                               'rows': [{k: (str(v) if k == 'd' else v) for k, v in r.items()} for r in rows]},
                              indent=1, ensure_ascii=False), encoding='utf-8')
    if len(judged) < 6:
        print('not enough judged Shorts yet'); return
    med = statistics.median(r['v'] for r in judged)
    ranked = sorted(judged, key=lambda r: -r['v'])
    q = max(3, len(ranked) // 4)          # top and bottom quarter
    win, lose = ranked[:q][:10], ranked[-q:][::-1][:10]
    top_c = sorted([r for r in judged if r['c'] > 0], key=lambda r: -r['c'])[:5]
    t = lambda r: r['title'].replace('#Shorts', '').strip()
    lines = [f'LIVE CHANNEL DATA (auto, {today}; {len(judged)} Shorts older than 48 h, median {med:.0f} views).',
             'Imitate the PATTERN of the winners (type of character, kind of twist, title shape), never the topic.',
             'WINNERS:'] + [f'- {r["v"]} views: {t(r)}' for r in win] + \
            ['LOSERS (avoid this kind of topic/title):'] + [f'- {r["v"]} views: {t(r)}' for r in lose]
    if top_c:
        lines += ['GOT COMMENTS (do more of this):'] + [f'- {r["c"]} comments: {t(r)}' for r in top_c]
    OUT.write_text('\n'.join(lines) + '\n', encoding='utf-8')
    print('\n'.join(lines))


if __name__ == '__main__':
    main()
