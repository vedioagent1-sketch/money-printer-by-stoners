import {get} from '../core/api.js';
import {h, mount} from '../core/dom.js';
import {chip} from '../components/status.js';

const mmss = s => `${Math.floor(s / 60)}:${String(s % 60).padStart(2, '0')}`;

// Production catalog: what the factory can make, checked against this computer's verified capabilities.
export function catalogPage(outlet) {
  const profiles = h('section', {class: 'panel'});
  const lists = h('div', {class: 'catalog'});
  mount(outlet, h('h1', null, 'Production catalog'),
    h('p', {class: 'muted'}, 'Formats and styles the factory offers, and which productions this computer has proven it can make. Scan or benchmark under ',
      h('a', {href: '#/capabilities'}, 'Capabilities & hardware'), '.'), profiles, lists);
  let alive = true;
  get('/api/v2/catalog').then(r => {
    if (!alive) return;
    const c = r.data, o = c.options;
    mount(profiles, h('h2', null, 'Productions on this computer'),
      h('p', {class: 'muted small'}, c.scanned_at ? `Evidence from ${new Date(c.scanned_at * 1000).toLocaleString()}${c.stale ? ' – out of date' : ''}.` : 'No scan yet – run one under Capabilities & hardware.'),
      h('ul', {class: 'list'}, c.profiles.map(p => h('li', null, h('b', null, p.name), ` (${p.format}) `,
        chip(p.status === 'available' ? 'passed' : 'failed', p.status === 'available' ? 'available' : 'locked'),
        p.missing.length ? h('div', {class: 'muted small'}, 'Needs: ', p.missing.map(g => g.map(m => m.capability).join(' or ')).join(', '),
          h('div', null, 'To unlock: ', p.missing[0][0].unlock)) : null))));
    const card = (title, items) => h('section', {class: 'card'}, h('h2', null, title, h('span', {class: 'muted small'}, ` (${items.length})`)),
      h('ul', {class: 'list small'}, items.map(i => h('li', null, i))));
    mount(lists,
      card('Production styles', Object.values(o.productions).map(v => `${v[0]} · ${v[1]} – ${v[2]}`)),
      card('Narration languages', Object.entries(o.languages).map(([k, v]) => `${v}${k === 'en' ? ' (automatic specials)' : ' (custom production)'}`)),
      card('Story formats', Object.values(o.styles).filter(v => !String(v).startsWith('Auto'))),
      card('Visual looks', o.looks.map(l => l.replace('_', ' '))),
      card('Lengths', [`Short ${mmss(o.seconds.short[0])} – ${mmss(o.seconds.short[1])} (default ${mmss(o.seconds.short[2])})`,
                       `Long ${mmss(o.seconds.long[0])} – ${mmss(o.seconds.long[1])} (default ${mmss(o.seconds.long[2])})`]),
      card('Formats', ['Short · vertical 9:16 · pro editing', 'Long video · 16:9 · pro editing', 'TikTok copy · vertical (same video, new pictures or translated)', 'Special order · Short or long, any length in range']),
      card('Not possible right now', ['AI video clips: no free automatable access', 'Cartoon / character animation', 'Real 3D (Blender): not installed, slow without GPU', 'Actual movie clips: stills only (copyright)', 'Gameplay / screen recordings']));
  }).catch(err => mount(profiles, h('p', {role: 'alert'}, err.message)));
  return () => { alive = false; };
}
