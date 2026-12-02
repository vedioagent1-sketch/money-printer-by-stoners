import {h, mount} from '../core/dom.js';
import {subscribe} from '../core/store.js';
import {shortTitle} from '../core/format.js';
import {chip} from '../components/status.js';

// Every video in production with its stages in the engine's own order and the reason a stage waits.
export function pipeline(outlet) {
  const body = h('div');
  mount(outlet, h('h1', null, 'Production pipeline'), body);
  return subscribe('state', state => {
    const rows = (state && state.pipeline) || [];
    if (!rows.length) return mount(body, h('p', {class: 'muted'}, 'No videos in the pipeline.'));
    mount(body, h('div', {class: 'table-wrap'}, h('table', null,
      h('caption', {class: 'sr-only'}, 'Videos and their stages'),
      h('thead', null, h('tr', null, ['Video', 'Kind', 'Status', 'Stages'].map(t => h('th', {scope: 'col'}, t)))),
      h('tbody', null, rows.map(r => h('tr', null,
        h('th', {scope: 'row'}, h('a', {href: `#/video/${encodeURIComponent(r.id)}`}, shortTitle(r.title) || r.id),
          h('div', {class: 'muted small'}, `${r.id} · ${r.day || ''}`)),
        h('td', null, r.kind || ''),
        h('td', null, chip(r.status || 'pending')),
        h('td', null, h('ol', {class: 'steps'}, (r.steps || []).map(s => h('li', null, chip(s.status, s.name),
          s.why ? h('div', {class: 'muted small'}, s.why) : null))))))))));
  });
}
