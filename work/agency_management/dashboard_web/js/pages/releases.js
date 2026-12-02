import {get, post, ApiError} from '../core/api.js';
import {h, mount, announce} from '../core/dom.js';
import {askConfirm, askText} from '../core/ask.js';
import {shortTitle} from '../core/format.js';
import {chip} from '../components/status.js';
import {subscribe} from '../core/store.js';

// Release center: every video's release state, the owner's decisions and the posting mode per platform.
// Each decision sends the revision the owner saw; the server refuses it (409) if anything changed since.

const FILTERS = [['', 'All'], ['needs_approval', 'Needs approval'], ['held', 'Held'], ['unknown', 'Unknown outcome'],
  ['rejected', 'Rejected'], ['approved', 'Approved'], ['posted', 'Posted'], ['in_production', 'In production']];
const STATUS_CHIP = {needs_approval: ['waiting', 'needs approval'], held: ['hold', 'held'], unknown: ['failed', 'unknown outcome'],
  rejected: ['failed', 'rejected'], approved: ['passed', 'approved'], posted: ['done', 'posted'], in_production: ['running', 'in production']};

export function releases(outlet) {
  let filter = new URLSearchParams(location.hash.split('?')[1] || '').get('status') || '';
  const tabs = h('div', {class: 'tabs', role: 'tablist', 'aria-label': 'Filter'});
  const table = h('div');
  const modes = h('section', {class: 'panel'});
  const msg = h('p', {role: 'status', class: 'small'});
  let alive = true;
  mount(outlet, h('h1', null, 'Release center'),
    h('p', {class: 'muted'}, 'Nothing is posted while publishing is stopped, and no approval releases a video that fails a check.'),
    modes, msg, tabs, table);

  async function load() {
    try {
      const data = (await get(`/api/v2/releases${filter ? `?status=${filter}` : ''}`)).data;
      if (!alive) return;
      mount(tabs, FILTERS.map(([key, label]) => h('button', {type: 'button', role: 'tab', 'aria-selected': String(key === filter),
        class: key === filter ? 'primary' : '', onclick: () => { filter = key; load(); }},
        label, key ? ` (${data.counts[key] ?? 0})` : '')));
      mount(table, data.jobs.length ? jobsTable(data.jobs) : h('p', {class: 'muted'}, 'No videos in this view.'));
    } catch (err) {
      mount(table, h('p', {role: 'alert'}, err.message));
    }
  }

  function jobsTable(jobs) {
    return h('div', {class: 'table-wrap'}, h('table', null,
      h('caption', {class: 'sr-only'}, 'Release queue'),
      h('thead', null, h('tr', null, ['Video', 'Platform and account', 'State', 'Why', 'Actions'].map(t => h('th', {scope: 'col'}, t)))),
      h('tbody', null, jobs.map(row))));
  }

  function row(j) {
    const [kind, label] = STATUS_CHIP[j.status] || ['pending', j.status];
    return h('tr', null,
      h('th', {scope: 'row'}, h('a', {href: `#/video/${encodeURIComponent(j.id)}`}, shortTitle(j.title) || j.id),
        h('div', {class: 'muted small'}, `${j.id} · video ${j.video_sha256 || 'not rendered'}`)),
      h('td', null, j.label, h('div', {class: 'muted small'}, j.account || 'no account configured')),
      h('td', null, chip(kind, label), j.decided_at ? h('div', {class: 'muted small'}, `${j.decision} ${j.decided_at.replace('T', ' ')}`) : null),
      h('td', {class: 'small'}, j.approval_outdated.length ? `Approval no longer counts: ${j.approval_outdated.join(', ')} changed. ` : '',
        j.decision_reason ? `Your reason: ${j.decision_reason}. ` : '', j.reason || j.release.summary),
      h('td', null, h('div', {class: 'actions'}, actions(j))));
  }

  function actions(j) {
    const out = [];
    const act = (text, fn, cls = '') => out.push(h('button', {type: 'button', class: cls, onclick: e => fn(e.currentTarget)}, text));
    if (j.status === 'posted') {
      if (j.release.state && !j.release.replace_allowed) act('Approve a replacement…', async b => send(b, 'replace', j, {reason: await ask('Why does the current export replace the posted one? Remove the old upload first.')}));
      return out;
    }
    if (j.status === 'unknown') {
      act('Found it on the platform…', async b => send(b, 'reconcile', j, {found: await ask('Video id or link you found on the platform:')}));
      act('It was not uploaded', async b => (await askConfirm('Confirm that this video is NOT on the platform? A new upload can then be tried.')) && send(b, 'reconcile', j, {none: true}));
      return out;
    }
    if (j.decision !== 'approved' || j.approval_outdated.length) {
      if (j.has_video) act(`Approve for ${j.label}`, async b => (await askConfirm(`Approve posting this exact video, title and text on ${j.label} (${j.account || 'no account'})? Look at it first.`)) && send(b, 'decision', j, {action: 'approve'}), 'primary');
    }
    if (j.decision !== 'rejected') act('Reject…', async b => { const reason = await ask('Reject this video. Why? (optional)', true); if (reason !== null) send(b, 'decision', j, {action: 'reject', reason}); });
    if (j.decision) act(j.decision === 'rejected' ? 'Revoke rejection' : 'Revoke approval', b => send(b, 'decision', j, {action: 'revoke'}));
    return out;
  }

  async function ask(question, optional = false) {
    const answer = await askText(question);
    if (answer === null) return null;
    if (!optional && !answer.trim()) return null;
    return answer.trim();
  }

  async function send(button, kind, job, extra) {
    if (Object.values(extra).some(v => v === null)) return;
    button.disabled = true;
    try {
      await post(`/api/v2/releases/${kind}`, {job: job.ref, expected_revision: job.revision, ...extra});
      msg.textContent = 'Saved.';
      announce('Release decision saved');
    } catch (err) {
      msg.textContent = err instanceof ApiError && err.status === 409 ? `${err.message} – the list was refreshed.` : err.message;
      announce(msg.textContent);
    } finally {
      load();
    }
  }

  async function loadModes() {
    let data;
    try { data = await get('/api/platforms'); } catch (err) { mount(modes, h('p', {role: 'alert'}, err.message)); return; }
    if (!alive) return;
    mount(modes, h('h2', null, 'Before posting'),
      h('p', {class: 'muted small'}, 'Per platform: wait for your approval of each video (default), or post automatically once every check passes. Other platform settings: ',
        h('a', {href: '#/platforms'}, 'Platform settings'), '.'),
      h('div', {class: 'modes'}, Object.entries(data.platforms).map(([name, p]) => h('fieldset', null,
        h('legend', null, data.labels[name] || name),
        [['each', 'Wait for my approval'], ['auto', 'Automatic after all checks']].map(([value, text]) => h('label', {class: 'radio'},
          h('input', {type: 'radio', name: `mode-${name}`, value, checked: p.approve === value,
            onchange: () => setMode(data, name, value)}), ' ', text))))));
  }

  async function setMode(data, name, value) {
    const next = JSON.parse(JSON.stringify(data.platforms));
    next[name].approve = value;
    const body = {...next};
    if (value === 'auto') {
      if (!(await askConfirm(`Turn on AUTOMATIC posting for ${data.labels[name] || name}? Videos that pass every check will be posted without asking you. Reject, revoke and the emergency stop still work.`, 'Turn on automatic posting', true))) return loadModes();
      body.confirm_auto = true;
    }
    try {
      await post('/api/platforms', body);
      msg.textContent = `${data.labels[name] || name}: ${value === 'auto' ? 'automatic after all checks' : 'waits for your approval'}.`;
    } catch (err) {
      msg.textContent = err.message;
    }
    loadModes();
  }

  loadModes();
  const off = subscribe('state', () => load());          // refreshed by the one scheduler, not a timer of its own
  return () => { alive = false; off(); };
}
