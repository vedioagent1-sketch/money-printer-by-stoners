import {get, post} from '../core/api.js';
import {h, mount, announce} from '../core/dom.js';
import {subscribe} from '../core/store.js';
import {chip} from '../components/status.js';

// Live work: what is being made right now (from the engine's state, refreshed by the one scheduler).
export function livePage(outlet) {
  const jobs = h('div');
  const procs = h('section', {class: 'panel'});
  const typical = h('p', {class: 'muted small'});
  const floor = h('a', {class: 'primary', href: '/static/factory-floor.html'}, 'Open animated Factory Floor →');
  mount(outlet, h('h1', null, 'Live work'), h('div', {class: 'actions'}, floor), typical, jobs, procs);
  return subscribe('active', a => {
    if (!a) return;
    typical.textContent = a.typical ? `Usual making time: Short ${a.typical.S ?? '?'} min · Long ${a.typical.L ?? '?'} min` : '';
    mount(jobs, a.jobs.length ? h('div', {class: 'cards'}, a.jobs.map(j => h('div', {class: 'card'},
      h('div', {class: 'card-label'}, `${j.kind} · `, h('a', {href: `#/video/${encodeURIComponent(j.id)}`}, j.id)),
      h('div', {class: 'card-value'}, j.pct != null ? `${j.pct} %` : '…'),
      h('progress', {max: 100, value: j.pct || 0, 'aria-label': `${j.id} progress`}),
      h('div', null, j.stage),
      h('div', {class: 'muted small'}, j.left == null ? `${j.elapsed} min on this step` : `${j.elapsed} min spent · about ${j.left} min left`),
      j.steps ? h('ol', {class: 'steps'}, j.steps.map(s => h('li', null, chip(s.status, s.name)))) : null,
      j.detail ? h('pre', {class: 'text small'}, j.detail) : null)))
      : h('p', {class: 'muted'}, 'Nothing is being made right now – the factory waits for the next job.'));
    mount(procs, h('h2', null, `Running programs (${a.procs.length})`),
      a.procs.length ? h('div', {class: 'table-wrap'}, h('table', null,
        h('thead', null, h('tr', null, ['Program', 'Job', 'Running for', 'CPU now'].map(t => h('th', {scope: 'col'}, t)))),
        h('tbody', null, a.procs.map(p => h('tr', null, h('td', null, p.what), h('td', {class: 'small'}, String(p.job || '').split(/[\\/]/).pop()),
          h('td', null, p.mins == null ? '?' : p.mins >= 120 ? `${(p.mins / 60).toFixed(1)} h` : `${p.mins} min`),
          h('td', null, p.pct == null ? h('span', {class: 'muted', title: 'needs two readings a few seconds apart'}, 'measuring…') : `${p.pct} %`))))))
        : h('p', {class: 'muted'}, 'No factory programs running.'));
  });
}

// Writing studio: what the script writer is doing, and "write today's videos now".
export function writerPage(outlet) {
  const box = h('section', {class: 'panel'});
  const msg = h('p', {role: 'status', class: 'small'});
  mount(outlet, h('h1', null, 'Writing studio'), box, msg);
  let alive = true;
  const hm = iso => (iso ? String(iso).slice(11, 16) : '');
  function draw(d) {
    if (!alive) return;
    const a = d.activity || {}, t = d.today || {have: 0, want: 0}, working = d.alive && !a.done;
    const head = working ? a.step : a.done ? `Finished at ${hm(a.at)}` : a.stopped ? `Stopped at ${hm(a.at)} during: ${a.step}` : 'Not writing right now';
    const canWrite = d.writer_on && !working && t.have < t.want;
    mount(box, h('h2', null, chip(working ? 'running' : a.stopped || (a.problem && !a.done) ? 'failed' : 'pending', head)),
      h('p', {class: 'small'}, a.started ? `Started ${hm(a.started)} for ${a.day}${a.writer ? ` · writer: ${a.writer}` : ''} · ` : '',
        `Today: ${t.have} of ${t.want} scripts written · nightly run at ${d.write_hour}:00 for tomorrow`, d.writer_on ? '' : ' · the writer is switched off'),
      a.problem ? h('p', {class: 'warn small'}, `Last problem: ${a.problem}`) : null,
      h('button', {type: 'button', class: 'primary', disabled: !canWrite, onclick: async e => {
        e.currentTarget.disabled = true;
        try { const r = await post('/api/writer', {}); msg.textContent = r.msg || 'Asked the factory to write.'; draw(r); }
        catch (err) { msg.textContent = err.message; }
        announce(msg.textContent);
      }}, "Write today's videos now"),
      (a.steps || []).length ? h('ol', {class: 'list small', reversed: true}, a.steps.slice().reverse().map(s => h('li', null, h('b', null, hm(s.at)), ' ', s.step))) : null);
  }
  const load = () => get('/api/writer').then(draw).catch(err => mount(box, h('p', {role: 'alert'}, err.message)));
  load();
  const off = subscribe('state', load);
  return () => { alive = false; off(); };
}
