import {h, mount} from '../core/dom.js';
import {subscribe} from '../core/store.js';
import {shortTitle} from '../core/format.js';
import {chip} from '../components/status.js';

// Content planner: what goes out in the next 48 hours (YouTube schedule in Studio, TikTok on the phone).
export function plannerPage(outlet) {
  const coming = h('section', {class: 'panel'});
  mount(outlet, h('h1', null, 'Content planner'), coming,
    h('p', {class: 'small'}, 'Videos per day are in the ', h('a', {href: '#/library'}, 'Video library'), '; how many are made and posted is in ',
      h('a', {href: '#/platforms'}, 'Platform settings'), '.'));
  return subscribe('state', state => {
    if (!state) return;
    const u = state.upcoming || [];
    mount(coming, h('h2', null, 'Coming up · next 48 hours'), u.length ? h('ul', {class: 'list'}, u.map(x => h('li', null,
      h('time', null, String(x.at).slice(5)), ` · ${x.where}${x.kind === 'long' ? ' · long' : ''} · `,
      x.url ? h('a', {href: x.url, rel: 'noopener', target: '_blank'}, x.title) : x.title, x.done ? ' ' : null, x.done ? chip('done', 'public') : null)))
      : h('p', {class: 'muted'}, 'Nothing scheduled in the next 48 hours.'));
  });
}

// Video library: yesterday / today / tomorrow with first frames, contact sheets and a search.
export function libraryPage(outlet) {
  const tabs = h('div', {class: 'tabs', role: 'tablist'});
  const search = h('input', {type: 'search', placeholder: 'Find by title or video ID', 'aria-label': 'Find a video'});
  const grid = h('div');
  mount(outlet, h('h1', null, 'Video library'), h('label', {class: 'field'}, h('span', null, 'Search'), search), tabs, grid);
  let day = 0, last = null;
  function draw(state) {
    if (!state) return;
    last = state;
    mount(tabs, state.days.map((x, i) => h('button', {type: 'button', role: 'tab', 'aria-selected': String(i === day),
      class: i === day ? 'primary' : '', onclick: () => { day = i; draw(last); }}, `${x.label} · ${x.day.slice(5)}`)));
    const q = search.value.trim().toLowerCase();
    const d = state.days[day] || state.days[0];
    const videos = (d ? d.videos : []).filter(v => !q || v.id.toLowerCase().includes(q) || String(v.title).toLowerCase().includes(q));
    mount(grid, videos.length ? h('div', {class: 'video-grid'}, videos.map(v => h('article', {class: 'card'},
      v.has_video ? h('img', {src: `/frame/${v.day}/${v.id}`, alt: `First frame of ${shortTitle(v.title)}`, loading: 'lazy', class: 'thumb',
        onerror: e => e.currentTarget.replaceWith(h('div', {class: 'thumb missing', role: 'img', 'aria-label': 'No preview available'}))})
                  : h('div', {class: 'thumb muted small'}, 'not rendered yet'),
      h('div', {class: 'small'}, chip(/fail/i.test(v.state) ? 'failed' : /LIVE|SCHEDULED/.test(v.state) ? 'done' : 'running', v.state), ` ${v.kind === 'long' ? 'Long 16:9' : 'Short'}`),
      h('h3', {class: 'card-title'}, h('a', {href: `#/video/${encodeURIComponent(v.id)}`}, shortTitle(v.title))),
      h('div', {class: 'muted small'}, v.detail),
      v.url ? h('a', {href: v.url, rel: 'noopener', target: '_blank', class: 'small'}, 'Open on YouTube') : null, ' ',
      v.has_video ? h('a', {href: `/sheet/${v.day}/${v.id}`, target: '_blank', rel: 'noopener', class: 'small'}, 'Contact sheet') : null)))
      : h('p', {class: 'muted'}, q ? 'No video matches.' : 'Nothing planned for this day yet.'));
  }
  search.addEventListener('input', () => draw(last));
  return subscribe('state', draw);
}

// Analytics: today's numbers, Short performance and the TikTok queue (from the existing snapshot - nothing invented).
export function analyticsPage(outlet) {
  const body = h('div', {class: 'stack'});
  mount(outlet, h('h1', null, 'Analytics'), body);
  return subscribe('state', s => {
    if (!s) return;
    const k = s.kpi || {};
    const top = Math.max(1, ...(s.perf || []).map(r => r.v));
    mount(body,
      h('section', {class: 'cards'},
        h('div', {class: 'card'}, h('div', {class: 'card-label'}, 'YouTube today'), h('div', {class: 'card-value'}, `${k.yt_done}/${k.yt_total}`), h('div', {class: 'muted small'}, `${k.yt_live} live`)),
        h('div', {class: 'card'}, h('div', {class: 'card-label'}, 'TikTok queued'), h('div', {class: 'card-value'}, String(k.tt_queued)), h('div', {class: 'muted small'}, `${k.tt_live} live`)),
        h('div', {class: 'card'}, h('div', {class: 'card-label'}, 'Median Short views'), h('div', {class: 'card-value'}, String(k.median)), h('div', {class: 'muted small'}, `best ${k.best} · ${k.best_title}`)),
        h('div', {class: 'card'}, h('div', {class: 'card-label'}, 'Comments'), h('div', {class: 'card-value'}, String(k.comments)), h('div', {class: 'muted small'}, `last ${(s.perf || []).length} Shorts`))),
      h('section', {class: 'panel'}, h('h2', null, 'Short performance'), h('p', {class: 'muted small'}, s.perf_at ? `snapshot ${String(s.perf_at).replace('T', ' ')}` : 'no snapshot yet'),
        (s.perf || []).length ? h('table', null, h('thead', null, h('tr', null, ['Short', 'Views', 'Comments'].map(t => h('th', {scope: 'col'}, t)))),
          h('tbody', null, s.perf.map(r => h('tr', null, h('td', null, r.t, h('meter', {min: 0, max: top, value: r.v, class: 'meter', 'aria-hidden': 'true'})),
            h('td', null, r.v.toLocaleString()), h('td', null, String(r.c))))))
          : h('p', {class: 'muted'}, 'No performance data yet.')),
      h('section', {class: 'panel'}, h('h2', null, `TikTok${s.tt_handle ? ' · ' + s.tt_handle : ''}`),
        (s.tiktok || []).length ? h('ul', {class: 'list'}, s.tiktok.map(t => h('li', null, h('time', null, t.when), ' ', t.title, ' ',
          chip(t.live ? 'done' : 'waiting', t.live ? 'live' : 'scheduled')))) : h('p', {class: 'muted'}, 'No TikTok posts yet.')));
  });
}

// Activity log: the factory's events and its error / fix journal.
export function activityPage(outlet) {
  const fixes = h('section', {class: 'panel'});
  const log = h('section', {class: 'panel'});
  mount(outlet, h('h1', null, 'Activity log'), h('p', {class: 'small'}, 'Owner decisions are in the ', h('a', {href: '#/audit'}, 'Audit log'), '.'), fixes, log);
  return subscribe('state', s => {
    if (!s) return;
    const F = s.fixes || [];
    mount(fixes, h('h2', null, `Errors and fixes (${F.filter(f => f.status !== 'FIXED').length} open)`),
      F.length ? h('ul', {class: 'list'}, F.map(f => h('li', null, chip(f.status === 'FIXED' ? 'done' : f.status === 'DETECTED' ? 'failed' : 'running', f.status.toLowerCase()), ' ',
        h('b', null, f.problem), f.video ? ` · ${f.video}` : '', h('div', {class: 'small'}, `Cause: ${f.cause || '—'} · Fix: ${f.fix || '—'}`))))
        : h('p', {class: 'muted'}, 'No errors right now.'));
    mount(log, h('h2', null, 'Factory events, newest first'), (s.log || []).length ? h('div', {class: 'table-wrap'}, h('table', null,
      h('tbody', null, s.log.map(e => h('tr', null, h('td', {class: 'small'}, e.at),
        h('td', null, chip(/fail/.test(e.event) ? 'failed' : /_done$/.test(e.event) ? 'done' : 'pending', e.event.replace(/_/g, ' '))),
        h('td', {class: 'small'}, e.id), h('td', {class: 'small'}, e.msg)))))) : h('p', {class: 'muted'}, 'No events yet.'));
  });
}
