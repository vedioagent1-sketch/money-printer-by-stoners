// Evidence and repairs of one video (Phase 4). Report states mean: matching = made for this exact export;
// stale = it judged another render; legacy = made before fingerprints; missing / unreadable.
import {post, ApiError} from '../core/api.js';
import {h, mount, announce} from '../core/dom.js';
import {askConfirm, askText} from '../core/ask.js';
import {chip} from './status.js';

const STATE = {matching: ['passed', 'matches this export'], stale: ['failed', 'belongs to another render'],
  legacy: ['warning', 'made before fingerprints'], missing: ['pending', 'missing'], unreadable: ['failed', 'unreadable'],
  present: ['passed', 'present']};

function stateChip(s) {
  const [kind, text] = STATE[s] || ['pending', s || 'unknown'];
  return chip(kind, text);
}

function dl(pairs) {
  return h('dl', {class: 'facts'}, pairs.filter(([, v]) => v !== undefined && v !== null && v !== '')
    .map(([k, v]) => [h('dt', null, k), h('dd', null, typeof v === 'object' && !(v instanceof Node) ? JSON.stringify(v) : v)]));
}

export function evidencePanel(detail) {
  const e = detail.evidence;
  const review = e.review || {};
  return h('section', {class: 'panel'}, h('h2', null, 'Quality evidence'),
    h('p', {class: 'muted small'}, `Current export: ${e.video_sha256 ? e.video_sha256.slice(0, 16) + '…' : 'not rendered'}`),
    h('div', {class: 'evidence'},
      h('div', null, h('h3', null, 'Media probe ', stateChip(e.probe.state)),
        dl([['Duration', e.probe.duration_s && `${e.probe.duration_s} s`], ['Size', e.probe.size_bytes && `${Math.round(e.probe.size_bytes / 1024)} KiB`],
            ['Picture', e.probe.width && `${e.probe.width}×${e.probe.height}`],
            ['Streams', (e.probe.streams || []).map(s => `${s.codec_type} ${s.codec_name}`).join(', ')]])),
      h('div', null, h('h3', null, 'Technical QC ', stateChip(e.qc.state)),
        dl([['Result', e.qc.pass === true ? 'passed' : e.qc.pass === false ? 'failed' : ''], ['Loudness', e.qc.integrated_lufs != null && `${e.qc.integrated_lufs} LUFS`],
            ['True peak', e.qc.true_peak != null && `${e.qc.true_peak} dBFS`], ['Longest still', e.qc.longest_stale_sec != null && `${e.qc.longest_stale_sec} s`],
            ['Failures', (e.qc.fail_reasons || []).join(', ')]])),
      h('div', null, h('h3', null, 'Visual review ', stateChip(review.state)),
        dl([['Rounds', review.rounds], ['Opening', review.opening_ok === true ? 'shows the first line' : review.opening_ok === false ? 'does NOT show the first line' : ''],
            ['Defects', review.defects && `${review.defects.high} high, ${review.defects.medium} medium, ${review.defects.low} low`]]),
        (review.notes || []).length ? h('ul', {class: 'list small'}, review.notes.map(n => h('li', null, n))) : null),
      h('div', null, h('h3', null, 'Fact check ', stateChip(e.facts.state)),
        e.facts.state === 'present'                       // no numbers for a report that does not exist
          ? dl([['Claims', e.facts.claims], ['Verified facts', e.facts.verified], ['Lines reworded', e.facts.changed]]) : null,
        (e.facts.unverified || []).length ? h('details', null, h('summary', null, `${e.facts.unverified.length} unverified`),
          h('ul', {class: 'list small'}, e.facts.unverified.map(c => h('li', null, c)))) : null)),
    e.gates.length ? h('details', null, h('summary', null, `Gate history (${e.gates.length} results)`),
      h('ul', {class: 'list small'}, e.gates.map(g => h('li', null, chip(g.status, `${g.section} · ${g.stage}: ${g.status}`),
        g.problems.map(p => h('div', null, `${p.severity}: ${p.what} – ${p.fix_hint}`)))))) : null);
}

export function repairPanel(detail, reload) {
  const msg = h('p', {role: 'status', class: 'small'});
  const ops = detail.repairs;
  return h('section', {class: 'panel'}, h('h2', null, 'Repairs'),
    h('p', {class: 'muted small'}, 'Repairs ask the engine to do the work again. Nothing here edits a report or passes a check.'),
    h('ul', {class: 'repairs'}, ops.map(op => h('li', null,
      h('button', {type: 'button', disabled: !op.available, class: op.operation === 'rerun' && op.invalidates_approval ? '' : '',
        onclick: e => run(e.currentTarget, op)}, op.label),
      !op.available && op.why_not ? h('div', {class: 'muted small'}, `Not possible now: ${op.why_not}`) : null,
      op.note ? h('div', {class: 'muted small'}, op.note) : null))),
    msg);

  async function run(button, op) {
    const lines = [op.label];
    if (op.runs && op.runs.length) lines.push(`Runs again: ${op.runs.join(', ')}`);
    if (op.affects && op.affects.length) lines.push(`Replaces: ${op.affects.join(', ')}`);
    if (op.invalidates_approval) lines.push('A new export is made: any approval of the current one stops counting.');
    if (op.heavy) lines.push('Heavy work (CPU / AI): it waits for the engine\'s free capacity.');
    let reason = '';
    if (op.operation === 'override') {
      reason = await askText(lines.concat('Why may this exact export be released despite the hold?').join('\n'));
      if (!reason) return;
    } else if (!(await askConfirm(lines.join('\n')))) {
      return;
    }
    button.disabled = true;
    try {
      const res = await post('/api/v2/repairs', {job: detail.ref, operation: op.operation, stage: op.stage,
                                                 expected_revision: detail.revision, reason});
      msg.textContent = `Done: ${res.data.done.join(', ')}`;
      announce(msg.textContent);
    } catch (err) {
      msg.textContent = err instanceof ApiError && err.status === 409 ? `${err.message} – refreshed.` : err.message;
      announce(msg.textContent);
    }
    reload();
  }
}

// documentary_v2 (Phase 8.8): creative review, listening checks, German beat map and measured cost of one video.
// Read-only: decisions stay in the Release center; a score is never shown as a pass without its evidence state.
const CREATIVE = {PASS: 'passed', REVISE: 'warning', HOLD: 'hold', UNVERIFIABLE: 'waiting'};
const REVIEW_STATE = {current: ['passed', 'matches this export'], stale: ['failed', 'inputs or export changed since'],
  missing: ['pending', 'no creative review yet']};

export function creativePanel(c) {
  if (!c) return null;
  const r = c.review || {};
  const [kind, text] = REVIEW_STATE[r.state] || ['pending', r.state || 'unknown'];
  const ratings = r.ratings || {};
  const m = (c.timeline || {}).metrics || {};
  const p = c.performance || {};
  return h('section', {class: 'panel', 'aria-label': 'Creative evidence'},
    h('h2', null, 'Creative evidence ', chip(kind, text)),
    h('p', {class: 'muted small'}, `Profile ${c.profile.id} revision ${c.profile.revision} · ${c.profile.locale}`),
    r.decision ? h('p', null, chip(CREATIVE[r.decision] || 'pending', r.decision), ` ${r.total ?? '–'} / 100 (pass mark ${r.pass_mark})`,
      r.unverified.length ? ` · unverified: ${r.unverified.join(', ')}` : '') : null,
    r.listening ? h('p', {class: 'small'}, `Listening: ${r.listening}`) : null,
    r.reviewer ? h('p', {class: 'muted small'}, `Reviewer: ${r.reviewer}`) : null,
    Object.keys(ratings).length ? dl(Object.entries(ratings).map(([k, v]) => [k.replace(/_/g, ' '), v === null ? 'unverified' : `${v} / 5`])) : null,
    (r.hard_failures || []).length ? h('ul', {class: 'list'}, r.hard_failures.map(f => h('li', null, chip('failed', f)))) : null,
    (r.defects || []).length ? h('details', {open: true}, h('summary', null, `Defects (${r.defects.length})`),
      h('ol', {class: 'list small'}, r.defects.map(d => h('li', null,
        chip(d.severity === 'critical' || d.severity === 'high' ? 'failed' : d.severity === 'medium' ? 'warning' : 'pending', d.severity),
        ` ${Number(d.start).toFixed(1)}–${Number(d.end).toFixed(1)} s · ${d.shot_id || ''} · cause: ${d.root_cause} — ${d.what}`,
        d.fix_hint ? h('div', {class: 'muted'}, `Fix: ${d.fix_hint}`) : null)))) : null,
    h('h3', null, 'Pronunciation to confirm by listening'),
    (c.listening || []).length
      ? h('ul', {class: 'list small'}, c.listening.map(i => h('li', null, chip(i.severity === 'critical' ? 'failed' : 'waiting', i.severity),
          ` ${i.term} — segment ${i.segment} (${Number(i.from).toFixed(1)}–${Number(i.to).toFixed(1)} s)`,
          i.heard_by_asr ? ` · speech recognition heard “${i.heard_by_asr}”` : '')))
      : h('p', {class: 'muted small'}, 'Nothing waiting.'),
    h('p', {class: 'muted small'}, 'Listen and decide in the Narration listening panel below - only a person can confirm pronunciation.'),
    c.localization ? h('details', null, h('summary', null, `German beat map (${c.localization.map.length} beats)`),
      h('ul', {class: 'list small'}, c.localization.map.map(x => h('li', null, `${x.de} ← ${x.en.join(' + ')} · claims ${x.claims.join(', ') || '–'}`))),
      c.localization.new_facts.length ? h('p', null, chip('hold', 'new facts waiting for verification')) : null) : null,
    Object.keys(m).length ? dl([['First change', m.first_change_seconds != null && `${m.first_change_seconds} s`],
      ['Graphics', m.graphic_share != null && `${Math.round(m.graphic_share * 100)} % of the runtime`],
      ['Longest shot', m.longest_shot_seconds != null && `${m.longest_shot_seconds} s`],
      ['Largest enlargement', m.max_upscale && `${m.max_upscale}×`]]) : null,
    p.render ? dl([['Render', `${p.render.wall_seconds} s, ${p.render.peak_rss_mb} MB peak, ${p.render.frames_per_second} frames/s`],
      ['Voice', p.voice_wall_seconds != null && `${p.voice_wall_seconds} s (${p.voice_segments_from_cache ?? 0} segments from cache)`],
      ['AI calls', p.ai && `${p.ai.unattended_calls} unattended, ${p.ai.relay_calls} by manual relay`]]) : null);
}
