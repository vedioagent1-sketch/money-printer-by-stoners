import {get, post} from '../core/api.js';
import {h, mount, announce} from '../core/dom.js';
import {askConfirm, askText} from '../core/ask.js';
import {subscribe} from '../core/store.js';
import {chip} from '../components/status.js';

const STATE = {running: ['running', 'running'], stopped: ['pending', 'stopped'], crashed: ['failed', 'stopped unexpectedly']};

// Engine & settings: the engine's real state, start / pause / resume, and the effective configuration (secrets removed).
export function enginePage(outlet) {
  const box = h('section', {class: 'panel'});
  const render = h('section', {class: 'panel'});
  const conf = h('section', {class: 'panel'});
  const msg = h('p', {role: 'status', class: 'small'});
  mount(outlet, h('h1', null, 'Engine & settings'),
    h('p', {class: 'muted'}, 'Pause lets running work finish and starts nothing new. It is separate from the emergency publishing stop. Closing this page never stops the engine.'),
    box, msg, render, conf);
  let alive = true;

  // Rendering profile (scene91 episodes): HMA is the normal profile only while its qualified prerequisite holds.
  async function loadRender() {
    try {
      const r = (await get('/api/v2/render-profile')).data;
      if (!alive) return;
      const pre = r.prerequisites;
      const failing = pre ? pre.checks.filter(c => !c.ok) : [];
      mount(render, h('h2', null, 'Scene91 rendering profile ', chip(r.ready ? 'running' : 'failed', r.ready ? 'ready' : 'blocked')),
        h('p', {class: 'small'}, r.choices[r.profile]),
        h('p', {class: 'small muted'}, 'This protection applies to Scene91 jobs. Comic and documentary renders use other paths; this setting does not qualify or limit them.'),
        !r.ready ? h('div', {role: 'alert'},
          h('p', null, 'Scene91 HMA jobs are refused until every prerequisite below is met.'),
          h('ul', {class: 'list small'}, failing.map(c => h('li', null, `${c.problem}${c.fix ? ' – fix: ' : ''}`, c.fix ? h('code', null, c.fix) : null)))) : null,
        pre ? h('details', null, h('summary', null, 'HMA operating prerequisite (checked live)'),
          h('ul', {class: 'list small'}, pre.checks.map(c => h('li', null, chip(c.ok ? 'running' : 'failed', c.ok ? 'ok' : 'no'), ` ${c.name}: `,
            JSON.stringify(c.value))))) : null,
        h('details', null, h('summary', null, 'Owner instructions for HMA production sessions'),
          h('p', {class: 'small'}, r.instructions.note),
          h('p', {class: 'small'}, 'Before a session: ', h('code', null, r.instructions.before_session)),
          h('p', {class: 'small'}, 'After the session: ', h('code', null, r.instructions.after_session)),
          h('p', {class: 'small'}, 'Check: ', h('code', null, r.instructions.check))),
        h('p', {class: 'small muted'}, `Thermal policy: ${r.policy}. Scratch in /dev/shm: ${r.scratch.folders} folder(s), ${r.scratch.bytes} bytes.`),
        r.last_runs.length ? h('details', null, h('summary', null, 'Last rendering runs'),
          h('ul', {class: 'list small'}, r.last_runs.map(x => h('li', null,
            `${String(x.at).replace('T', ' ')} · ${x.profile} · ${x.mode || ''} · ${x.refused ? 'refused: ' + (x.problems || []).join('; ') : x.complete ? 'complete' : 'stopped: ' + x.stopped}`)))) : null,
        h('div', {class: 'actions'}, Object.keys(r.choices).map(p => h('button', {type: 'button', class: p === r.profile ? 'primary' : '',
          disabled: p === r.profile, onclick: e => choose(e.currentTarget, p)}, p === 'hma' ? 'Use HMA' : p === 'safe' ? 'Use SAFE' : 'Use RESTRICTED-COOL'))));
    } catch (err) { mount(render, h('p', {role: 'alert'}, err.message)); }
  }

  async function choose(button, profile) {
    const reason = await askText(`Switch the rendering profile to ${profile}. Why? (optional)`);
    if (reason === null) return;
    button.disabled = true;
    try { await post('/api/v2/render-profile', {profile, reason}); msg.textContent = `Rendering profile: ${profile}.`; }
    catch (err) { msg.textContent = err.message; }
    announce(msg.textContent);
    loadRender();
  }

  async function load() {
    try {
      const s = (await get('/api/v2/engine')).data;
      if (!alive) return;
      const [kind, text] = STATE[s.state] || ['pending', s.state];
      mount(box, h('h2', null, 'Engine ', chip(kind, text), s.paused ? chip('waiting', 'paused') : null),
        s.note ? h('p', {role: 'alert'}, s.note) : null,
        h('dl', {class: 'facts'},
          h('dt', null, 'Process'), h('dd', null, s.pid ? `pid ${s.pid}` : '–'),
          h('dt', null, 'Last tick'), h('dd', null, s.last_tick ? s.last_tick.replace('T', ' ') : 'never'),
          h('dt', null, 'Configuration'), h('dd', null, `${s.config}${s.shadow ? ' (shadow / custom)' : ''}`),
          h('dt', null, 'Paused'), h('dd', null, s.paused ? `since ${String(s.paused.at).replace('T', ' ')}${s.paused.reason ? ' – ' + s.paused.reason : ''}` : 'no')),
        s.running_stages.length ? h('div', null, h('h3', null, 'Working now'),
          h('ul', {class: 'list small'}, s.running_stages.map(r => h('li', null, `${r.video} · ${r.stage} since ${String(r.since).replace('T', ' ')}`)))) : null,
        h('div', {class: 'actions'},
          s.state !== 'running' ? h('button', {type: 'button', class: 'primary', onclick: e => act(e.currentTarget, 'start',
            'Start the factory engine? It makes the planned videos; posting still follows each platform\'s setting and the release checks.')}, 'Start engine') : null,
          s.paused ? h('button', {type: 'button', onclick: e => act(e.currentTarget, 'resume')}, 'Resume')
                   : h('button', {type: 'button', onclick: e => act(e.currentTarget, 'pause')}, 'Pause (finish running work)')));
    } catch (err) { mount(box, h('p', {role: 'alert'}, err.message)); }
  }

  async function act(button, action, question) {
    if (question && !(await askConfirm(question))) return;
    let reason = '';
    if (action === 'pause') { reason = await askText('Pause the engine. Why? (optional)', 'Pause'); if (reason === null) return; }
    button.disabled = true;
    try { await post('/api/v2/engine/control', {action, reason}); msg.textContent = `Engine: ${action} done.`; }
    catch (err) { msg.textContent = err.message; }
    announce(msg.textContent);
    load();
  }

  async function loadConfig() {
    try {
      const c = (await get('/api/v2/config')).data;
      if (!alive) return;
      mount(conf, h('h2', null, 'Effective configuration'),
        h('p', {class: 'muted small'}, 'What the engine and this dashboard use now. Keys, tokens and passwords are never shown.'),
        h('details', {open: true}, h('summary', null, 'Studio'), h('pre', {class: 'text'}, JSON.stringify(c.studio, null, 1))),
        h('details', null, h('summary', null, 'Platforms'), h('pre', {class: 'text'}, JSON.stringify(c.platforms, null, 1))),
        h('details', null, h('summary', null, 'Local settings'), h('pre', {class: 'text'}, JSON.stringify(c.settings, null, 1))),
        h('details', null, h('summary', null, 'Accounts'), h('pre', {class: 'text'}, JSON.stringify(c.accounts, null, 1))),
        h('p', {class: 'small'}, 'Change platforms in ', h('a', {href: '#/platforms'}, 'Platform settings'), '; channel and AI writers in ',
          h('a', {href: '#/setup'}, 'Setup'), '.'));
    } catch (err) { mount(conf, h('p', {role: 'alert'}, err.message)); }
  }

  loadConfig();
  loadRender();
  const off = subscribe('state', () => load());
  return () => { alive = false; off(); };
}

// Audit log: the owner's actions and every release record event, newest first.
export function auditPage(outlet) {
  const list = h('div');
  const note = h('p', {class: 'muted small'});
  let action = '';
  const filter = h('label', {class: 'small'}, 'Show ', h('select', {onchange: e => { action = e.target.value; load(); }},
    [['', 'everything'], ['release.approve', 'approvals'], ['release.reject', 'rejections'], ['release.revoke', 'revocations'],
     ['publishing.stop', 'emergency stops'], ['platform.mode', 'posting mode changes'], ['repair.rerun', 're-runs'],
     ['repair.retry', 'retries'], ['engine.pause', 'engine pauses'], ['render.profile', 'rendering profile changes']].map(([v, t]) => h('option', {value: v}, t))));
  mount(outlet, h('h1', null, 'Audit log'), note, filter, list);
  let alive = true;
  async function load() {
    try {
      const d = (await get(`/api/v2/audit?limit=300${action ? `&action=${encodeURIComponent(action)}` : ''}`)).data;
      if (!alive) return;
      note.textContent = d.coverage;
      mount(list, d.events.length ? h('div', {class: 'table-wrap'}, h('table', null,
        h('thead', null, h('tr', null, ['When', 'Action', 'Video', 'Details', 'Source'].map(t => h('th', {scope: 'col'}, t)))),
        h('tbody', null, d.events.map(e => h('tr', null,
          h('td', {class: 'small'}, String(e.at || '').replace('T', ' ')), h('td', null, e.action),
          h('td', {class: 'small'}, e.job || e.platform || ''),
          h('td', {class: 'small'}, [e.reason, e.mode && `mode ${e.mode}`, e.after && `→ ${e.after}`, e.fingerprint && `video ${e.fingerprint}`]
            .filter(Boolean).join(' · ')),
          h('td', {class: 'small muted'}, e.source))))))
        : h('p', {class: 'muted'}, 'Nothing recorded yet.'));
    } catch (err) { mount(list, h('p', {role: 'alert'}, err.message)); }
  }
  load();
  return () => { alive = false; };
}
