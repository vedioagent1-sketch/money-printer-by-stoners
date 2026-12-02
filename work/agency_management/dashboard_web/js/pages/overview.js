import {h, mount} from '../core/dom.js';
import {subscribe} from '../core/store.js';
import {shortTitle, plural} from '../core/format.js';
import {chip} from '../components/status.js';

// What is running, what is waiting for the owner, what is blocked, and is the engine alive?
export function overview(outlet) {
  const body = h('div', {class: 'stack'});
  mount(outlet, h('h1', null, 'Overview'), body);
  const off = subscribe('state', state => {
    if (!state) return;
    const rows = state.pipeline || [];
    const count = pred => rows.filter(pred).length;
    const waiting = rows.filter(r => (r.steps || []).some(s => /approval/i.test(s.why || '')));
    const blocked = rows.filter(r => (r.sections || []).some(s => s.status === 'failed'));
    mount(body,
      h('section', {class: 'cards', 'aria-label': 'Counts'},
        card('Engine', state.engine === 'STOPPED' ? 'stopped' : 'running',            // the real engine process, not recent activity
             state.engine === 'STOPPED' ? `last activity ${state.last_ago || 'unknown'}` : state.engine),
        card('In production', count(r => r.status === 'running'), plural(rows.length, 'video') + ' in the pipeline'),
        card('Awaiting your approval', waiting.length, 'release center'),
        card('Blocked by a check', blocked.length, 'quality control'),
        card('Problems', (state.problems || []).length, 'last failures')),
      health(state.health),
      h('section', {class: 'panel'}, h('h2', null, 'Needs your attention'),
        waiting.length || blocked.length
          ? h('ul', {class: 'list'}, [...waiting, ...blocked].map(r => h('li', null,
              h('a', {href: `#/video/${encodeURIComponent(r.id)}`}, shortTitle(r.title) || r.id), ' ',
              waiting.includes(r) ? chip('waiting', 'awaiting approval') : chip('failed', 'blocked by a check'))))
          : h('p', {class: 'muted'}, 'Nothing is waiting for you.')),
      h('section', {class: 'panel'}, h('h2', null, 'Recent problems'),
        (state.problems || []).length
          ? h('ul', {class: 'list'}, state.problems.map(p => h('li', null,
              h('time', null, p.at), ' ', h('a', {href: `#/video/${encodeURIComponent(p.id)}`}, p.id), ' – ', p.msg)))
          : h('p', {class: 'muted'}, 'No recent failures.')));
  });
  return off;
}

function card(label, value, hint) {
  return h('div', {class: 'card'}, h('div', {class: 'card-label'}, label), h('div', {class: 'card-value'}, String(value)),
    h('div', {class: 'muted small'}, hint));
}

function health(hl) {
  if (!hl || !hl.disks) return null;
  const calls = Object.values(hl.ai || {}).reduce((a, v) => a + v.calls, 0);
  const minDisk = Math.min(...hl.disks.map(d => d.free));
  const cells = [
    ['Phone (TikTok)', hl.phone ? 'connected' : 'not connected', !hl.phone, hl.tiktok_on ? 'TikTok posting on' : 'TikTok posting paused'],
    ["Tomorrow's scripts", `${hl.tomorrow_jobs}/6`, false, `writer ${hl.writer}`],
    ['AI calls today', String(calls), Object.values(hl.ai || {}).some(v => v.limit), Object.entries(hl.ai || {}).map(([k, v]) => `${k} ${v.calls}${v.limit ? ' (limit)' : ''}`).join(' · ') || 'none yet'],
    ['Memory', hl.ram ? `${hl.ram.used_pct}% used` : '?', hl.ram && hl.ram.used_pct > 90, hl.ram ? `${hl.ram.free} of ${hl.ram.total} GB free` : ''],
    ['Disk space', `${minDisk} GB free`, minDisk < 15, hl.disks.map(d => `${d.name} ${d.free} GB`).join(' · ')],
  ];
  return h('section', {class: 'cards', 'aria-label': 'Computer health'}, cells.map(([t, v, bad, sub]) =>
    h('div', {class: `card${bad ? ' bad' : ''}`}, h('div', {class: 'card-label'}, t), h('div', {class: 'card-value small-value'}, bad ? '⚠ ' : '', v), h('div', {class: 'muted small'}, sub))));
}
