import {get} from '../core/api.js';
import {h, mount} from '../core/dom.js';
import {subscribe} from '../core/store.js';
import {shortTitle} from '../core/format.js';
import {chip} from '../components/status.js';

// TikTok: the phone, the copies waiting for a decision, and what is scheduled or live.
export function tiktokPage(outlet) {
  const status = h('section', {class: 'panel'});
  const copies = h('section', {class: 'panel'});
  const posts = h('section', {class: 'panel'});
  mount(outlet, h('h1', null, 'TikTok'), status, copies, posts);
  let alive = true;
  async function loadCopies() {
    try {
      const [q, p] = await Promise.all([get('/api/v2/releases'), get('/api/platforms')]);
      if (!alive) return;
      const t = p.platforms.tiktok;
      mount(status, h('h2', null, 'Settings'),
        h('p', null, t.make ? `Copies are made (${t.copy === 'language' ? 'translated' : t.copy === 'visuals' ? 'new pictures' : 'same video'})` : 'No copies are made',
          ' · ', t.post ? `posted ${t.per_day} a day at ${t.times.join(', ')} (phone time)` : 'not posted',
          ' · ', t.approve === 'each' ? 'each copy waits for your approval' : 'automatic after all checks'),
        p.tiktok_paused ? h('p', {class: 'warn'}, 'Paused by the TikTok_ON file.') : null,
        h('a', {href: '#/platforms'}, 'Change TikTok settings'));
      const rows = q.data.jobs.filter(j => j.platform === 'tiktok');
      mount(copies, h('h2', null, `Copies (${rows.length})`), rows.length ? h('ul', {class: 'list'}, rows.map(j => h('li', null,
        h('a', {href: `#/video/${encodeURIComponent(j.id)}`}, shortTitle(j.title) || j.id), ' ', chip(j.status === 'posted' ? 'done' : j.status === 'needs_approval' ? 'waiting' : j.status === 'held' ? 'hold' : 'running', j.status.replace('_', ' ')),
        j.posted_text ? h('div', {class: 'muted small'}, j.posted_text) : null)))
        : h('p', {class: 'muted'}, 'No TikTok copies yet.'), h('p', {class: 'small'}, 'Approve or reject copies in the ', h('a', {href: '#/releases'}, 'Release center'), '.'));
    } catch (err) { mount(copies, h('p', {role: 'alert'}, err.message)); }
  }
  loadCopies();
  const off = subscribe('state', s => {
    loadCopies();
    if (!s) return;
    mount(posts, h('h2', null, `Scheduled and live${s.tt_handle ? ' · ' + s.tt_handle : ''}`),
      h('p', {class: 'small'}, 'Phone: ', s.health && s.health.phone ? chip('passed', 'connected') : chip('failed', 'not connected')),
      (s.tiktok || []).length ? h('ul', {class: 'list'}, s.tiktok.map(t => h('li', null, h('time', null, t.when), ' ', t.title, ' ',
        chip(t.live ? 'done' : 'waiting', t.live ? 'live' : 'scheduled')))) : h('p', {class: 'muted'}, 'Nothing scheduled.'));
  });
  return () => { alive = false; off(); };
}
