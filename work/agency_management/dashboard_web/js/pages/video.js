import {editorialPanel} from '../components/editorial.js';
import {get} from '../core/api.js';
import {h, mount} from '../core/dom.js';
import {shortTitle} from '../core/format.js';
import {chip, sectionChips} from '../components/status.js';
import {creativePanel, evidencePanel, repairPanel} from '../components/evidence.js';
import {voicePanel} from '../components/voice.js';

// Video studio: the current export, its section checks, release status, script and step reports.
export function video(outlet, id) {
  const ctrl = new AbortController();
  mount(outlet, h('p', {class: 'muted'}, 'Loading…'));
  Promise.all([get(`/api/video/${encodeURIComponent(id)}`, {signal: ctrl.signal}),
               get(`/api/sections/${encodeURIComponent(id)}`, {signal: ctrl.signal}).catch(() => ({sections: []}))])
    .then(async ([d, gates]) => {
      const detail = d.ref ? (await get(`/api/v2/jobs/detail?job=${encodeURIComponent(d.ref)}`, {signal: ctrl.signal})).data : null;
      const shots = d.has_video ? await get(`/screening/${encodeURIComponent(id)}`, {signal: ctrl.signal}).catch(() => null) : null;
      render(outlet, id, d, gates, detail, () => video(outlet, id), shots);
    })
    .catch(err => { if (!ctrl.signal.aborted) mount(outlet, h('h1', null, id), h('p', {role: 'alert'}, err.message)); });
  return () => ctrl.abort();
}

function render(outlet, id, d, gates, detail, reload, shots) {
  const a = d.approval || {};
  mount(outlet,
    h('nav', {'aria-label': 'Breadcrumb', class: 'muted small'}, h('a', {href: '#/pipeline'}, 'Pipeline'), ' › ', id),
    h('h1', null, shortTitle(d.title) || id),
    h('p', {class: 'muted'}, `${id} · ${d.kind || ''} · `, chip(d.status || 'pending')),
    h('section', {class: 'panel'}, h('h2', null, 'Section checks'), sectionChips(gates.sections)),
    detail ? evidencePanel(detail) : null,
    detail && detail.creative ? creativePanel(detail.creative) : null,
    detail && detail.creative ? voicePanel(detail.ref) : null,
    detail ? editorialPanel(detail, reload) : null,
    detail ? repairPanel(detail, reload) : null,
    h('section', {class: 'panel'}, h('h2', null, `Release on ${a.label || 'the platform'}`),
      h('p', null, a.published ? 'Already posted – it is never sent again.'
        : a.decision === 'rejected' ? 'You rejected it: it is not posted until you revoke the rejection.'
        : a.decision === 'approved' && !a.approval_outdated ? 'You approved this exact video.'
        : a.approval_outdated ? `Your approval no longer counts: ${a.approval_outdated}.`
        : a.waiting ? 'Passed every check – waiting for your approval.' : 'Not approved or rejected yet.'),
      (a.reasons || []).length ? h('ul', {class: 'list'}, a.reasons.map(r => h('li', null, r))) : null,
      h('p', {class: 'small'}, 'Approve, reject and revoke in the ', h('a', {href: '#/releases'}, 'Release center'), '.')),
    d.has_video ? h('section', {class: 'panel'}, h('h2', null, 'Preview'),
      h('video', {controls: true, preload: 'none', src: `/preview/${encodeURIComponent(id)}`, class: 'preview'})) : null,
    shots && shots.shots ? screening(id, d, shots) : null,
    d.script ? h('section', {class: 'panel'}, h('h2', null, 'Script'), h('pre', {class: 'text'}, d.script)) : null,
    h('section', {class: 'panel'}, h('h2', null, 'Step reports'),
      Object.keys(d.reports || {}).length
        ? Object.entries(d.reports).map(([name, text]) => h('details', null, h('summary', null, name), h('pre', {class: 'text'}, text)))
        : h('p', {class: 'muted'}, 'No step reports yet.')));
}

// Screening: every shot with what it had to show and the review's notes; flagged shots first on request.
function screening(id, d, data) {
  let flaggedOnly = false;
  const list = h('ol', {class: 'shots'});
  const player = document.querySelector('video.preview');
  const draw = () => mount(list, data.shots.map((s, i) => ({s, i})).filter(({s}) => !flaggedOnly || s.notes.length).map(({s, i}) => h('li', null,
    h('button', {type: 'button', class: 'ghost', onclick: () => { const v = document.querySelector('video.preview'); if (v) { v.currentTime = s.start || 0; v.play().catch(() => {}); } }},
      `${(s.start || 0).toFixed(1)} s`), ' ', h('b', null, `Shot ${i + 1}`), s.mode ? ` · ${s.mode}` : '', ' – ', s.cue,
    s.notes.length ? h('div', {class: 'warn small'}, s.notes.join(' · ')) : null)));
  draw();
  return h('section', {class: 'panel'}, h('h2', null, 'Screening'),
    data.opening ? h('p', {class: 'warn'}, `Opening: ${data.opening}`) : null,
    h('label', {class: 'radio small'}, h('input', {type: 'checkbox', onchange: e => { flaggedOnly = e.target.checked; draw(); }}), ' Only shots with review notes'),
    list, d.day ? h('a', {href: `/sheet/${d.day}/${id}`, target: '_blank', rel: 'noopener', class: 'small'}, 'Contact sheet (frames across the video)') : null,
  );
}
