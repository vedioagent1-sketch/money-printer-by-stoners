import {get} from '../core/api.js';
import {h, mount} from '../core/dom.js';
import {shortTitle} from '../core/format.js';
import {chip} from '../components/status.js';

const SECTIONS = ['', 'writing', 'facts', 'planning', 'pictures', 'voice', 'edit', 'review', 'publish', 'tiktok', 'engine', 'setup', 'ui', 'platform'];
const SEVERITY_CHIP = {error: 'failed', hold: 'hold', wait: 'waiting', warning: 'warning'};

// Quality control: every recorded gate problem across videos, in the gate's own words, filterable.
export function quality(outlet) {
  const filters = {section: '', severity: '', platform: ''};
  const counts = h('p', {class: 'small'});
  const list = h('div');
  const select = (key, options, label) => h('label', {class: 'small'}, `${label} `,
    h('select', {onchange: e => { filters[key] = e.target.value; load(); }},
      options.map(([v, t]) => h('option', {value: v}, t))));
  mount(outlet, h('h1', null, 'Quality control'),
    h('p', {class: 'muted'}, 'Results the engine recorded at each stage. A warning is not a failure; a hold is not retried blindly; a wait is not a crash.'),
    h('div', {class: 'filters'},
      select('section', SECTIONS.map(s => [s, s || 'all sections']), 'Section'),
      select('severity', [['', 'all'], ['error', 'error'], ['hold', 'hold'], ['wait', 'wait'], ['warning', 'warning']], 'Severity'),
      select('platform', [['', 'all'], ['youtube', 'YouTube'], ['tiktok', 'TikTok']], 'Platform')),
    counts, list);
  let alive = true;
  async function load() {
    try {
      const q = (await get(`/api/v2/quality?${new URLSearchParams(filters)}`)).data;
      if (!alive) return;
      counts.textContent = `${q.total} problems · ${q.counts.error} errors, ${q.counts.hold} holds, ${q.counts.wait} waits, ${q.counts.warning} warnings`;
      mount(list, q.problems.length ? h('div', {class: 'table-wrap'}, h('table', null,
        h('thead', null, h('tr', null, ['Video', 'Section', 'Problem', 'How to fix'].map(t => h('th', {scope: 'col'}, t)))),
        h('tbody', null, q.problems.map(p => h('tr', null,
          h('th', {scope: 'row'}, h('a', {href: `#/video/${encodeURIComponent(p.id)}`}, shortTitle(p.title) || p.id),
            h('div', {class: 'muted small'}, `${p.id} · ${p.platform}`)),
          h('td', null, `${p.section} · ${p.stage}`),
          h('td', null, chip(SEVERITY_CHIP[p.severity] || 'pending', p.severity), ' ', p.what),
          h('td', {class: 'small'}, p.fix_hint))))))
        : h('p', {class: 'muted'}, 'No recorded problems for this filter.'));
    } catch (err) {
      mount(list, h('p', {role: 'alert'}, err.message));
    }
  }
  load();
  return () => { alive = false; };
}

// Repair center: videos with errors, holds or waits; the repairs themselves are on each video's page.
export function repairsPage(outlet) {
  const list = h('div');
  mount(outlet, h('h1', null, 'Repair center'),
    h('p', {class: 'muted'}, 'Videos the engine stopped on. Open one to see its evidence and the repairs that are possible now – each says what it runs again and whether it cancels an approval.'),
    list);
  let alive = true;
  get('/api/v2/quality').then(r => {
    if (!alive) return;
    const byVideo = new Map();
    for (const p of r.data.problems.filter(p => p.severity !== 'warning')) {
      if (!byVideo.has(p.id)) byVideo.set(p.id, {p, items: []});
      byVideo.get(p.id).items.push(p);
    }
    mount(list, byVideo.size ? h('ul', {class: 'list'}, [...byVideo.values()].map(({p, items}) => h('li', null,
      h('a', {href: `#/video/${encodeURIComponent(p.id)}`}, shortTitle(p.title) || p.id), ' ',
      items.map(i => chip(SEVERITY_CHIP[i.severity] || 'pending', `${i.section}: ${i.what}`)))))
      : h('p', {class: 'muted'}, 'Nothing needs repair.'));
  }).catch(err => mount(list, h('p', {role: 'alert'}, err.message)));
  return () => { alive = false; };
}
