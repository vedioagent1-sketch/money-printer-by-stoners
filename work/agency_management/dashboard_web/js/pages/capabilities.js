import {get, post} from '../core/api.js';
import {h, mount, announce} from '../core/dom.js';
import {askConfirm} from '../core/ask.js';
import {subscribe} from '../core/store.js';
import {chip} from '../components/status.js';

// Capabilities and hardware: what this computer and the configured free services can really do, how fresh that
// evidence is, and exactly what unlocks more. Presence is not proof: only "verified" counts.
const STATE = {verified: ['passed', 'verified'], installed: ['warning', 'installed, not verified'], locked: ['failed', 'unavailable'],
  degraded: ['failed', 'failed its test'], unknown: ['pending', 'unknown'], stale: ['warning', 'evidence too old']};
const GIB = 1024 ** 3;
const age = s => (s ? `${Math.max(0, Math.round((Date.now() / 1000 - s) / 60))} min ago` : 'never');

export function capabilitiesPage(outlet) {
  const hw = h('section', {class: 'panel'});
  const scanBox = h('section', {class: 'panel'});
  const cat = h('section', {class: 'panel'});
  const msg = h('p', {role: 'status', class: 'small'});
  mount(outlet, h('h1', null, 'Capabilities & hardware'),
    h('p', {class: 'muted'}, 'Nothing is installed, downloaded or paid for from here. A benchmark only runs when you start it, and waits while a video renders.'),
    hw, msg, scanBox, cat);
  let alive = true;

  async function loadHardware() {
    try {
      const d = (await get('/api/v2/hardware')).data;
      if (!alive) return;
      mount(hw, h('h2', null, 'This computer now'),
        h('dl', {class: 'facts'},
          h('dt', null, 'CPU load (1/5/15 min)'), h('dd', null, `${d.load.join(' / ')} on ${d.cpus} threads`),
          h('dt', null, 'Memory free'), h('dd', null, d.memory_total_bytes ? `${(d.memory_available_bytes / GIB).toFixed(1)} of ${(d.memory_total_bytes / GIB).toFixed(1)} GiB` : 'unknown'),
          h('dt', null, 'Disk free'), h('dd', null, d.disk.total_bytes ? `${Math.round(d.disk.free_bytes / GIB)} of ${Math.round(d.disk.total_bytes / GIB)} GiB` : 'unknown'),
          h('dt', null, 'Hottest sensor'), h('dd', null, d.max_temp_c != null ? `${d.max_temp_c} °C` : 'unknown'),
          h('dt', null, 'Power'), h('dd', null, d.battery.percent != null ? `${d.battery.status}, ${d.battery.percent} %` : d.battery.status),
          h('dt', null, 'Engine'), h('dd', null, d.engine_busy ? 'rendering now (benchmark waits)' : 'not rendering')));
    } catch (err) { mount(hw, h('p', {role: 'alert'}, err.message)); }
  }

  async function loadEvidence() {
    try {
      const [caps, catalog] = await Promise.all([get('/api/v2/capabilities'), get('/api/v2/catalog')]);
      if (!alive) return;
      const c = caps.data;
      mount(scanBox, h('h2', null, 'Evidence'),
        h('p', {class: 'small'}, `Last scan: ${age(c.scanned_at)}${c.stale ? ' – out of date, scan again' : ''}.`),
        h('div', {class: 'actions'},
          h('button', {type: 'button', onclick: e => scan(e.currentTarget)}, 'Scan now'),
          h('button', {type: 'button', disabled: c.busy, onclick: e => benchmark(e.currentTarget)},
            c.busy ? 'Benchmark waits (rendering)' : 'Run encode benchmark')),
        c.evidence.length ? h('div', {class: 'table-wrap'}, h('table', null,
          h('thead', null, h('tr', null, ['Capability', 'State', 'Evidence', 'Checked'].map(t => h('th', {scope: 'col'}, t)))),
          h('tbody', null, c.evidence.map(e => {
            const [kind, text] = STATE[e.effective] || ['pending', e.effective];
            return h('tr', null, h('th', {scope: 'row'}, e.capability), h('td', null, chip(kind, text)),
              h('td', {class: 'small'}, e.reason), h('td', {class: 'small'}, age(e.checked_at)));
          })))) : h('p', {class: 'muted'}, 'No scan yet.'));
      const k = catalog.data;
      mount(cat, h('h2', null, 'What can be made'),
        h('p', {class: 'muted small'}, 'From the stored evidence. "Available" means the pieces were verified; every video still passes its own checks, and posting is decided per video.'),
        h('ul', {class: 'list'}, k.profiles.map(p => h('li', null,
          h('strong', null, p.name), ` (${p.format}) `, chip(p.status === 'available' ? 'passed' : 'failed', p.status),
          p.missing.length ? h('ul', {class: 'list small'}, p.missing.map(group => h('li', null,
            group.length > 1 ? 'one of: ' : '', group.map((m, i) => [i ? ' or ' : '', h('code', null, m.capability), ` (${m.status}: ${m.reason})`]),
            group[0].unlock ? h('div', {class: 'muted'}, `To unlock: ${group[0].unlock}`) : null))) : null))));
    } catch (err) { mount(scanBox, h('p', {role: 'alert'}, err.message)); }
  }

  async function scan(button) {
    button.disabled = true;
    try { await post('/api/v2/capabilities/scan', {}); msg.textContent = 'Scan finished.'; }
    catch (err) { msg.textContent = err.message; }
    announce(msg.textContent);
    loadEvidence();
  }

  async function benchmark(button) {
    if (!(await askConfirm('Run the encode benchmark? It encodes a few seconds of test video with each encoder (about a minute of CPU).'))) return;
    button.disabled = true;
    try {
      const op = (await post('/api/v2/capabilities/benchmark', {})).data;
      msg.textContent = 'Benchmark running…';
      for (let i = 0; i < 120 && alive; i++) {                    // this one operation only, while you wait
        await new Promise(r => setTimeout(r, 2000));
        const state = (await get(`/api/v2/operations/${op.id}`)).data;
        if (state.status !== 'running') { msg.textContent = state.status === 'succeeded' ? 'Benchmark finished.' : `Benchmark failed: ${state.error}`; break; }
      }
    } catch (err) { msg.textContent = err.message; }
    announce(msg.textContent);
    loadEvidence();
  }

  loadEvidence();
  const off = subscribe('state', () => loadHardware());          // live readings with the shared scheduler
  return () => { alive = false; off(); };
}
