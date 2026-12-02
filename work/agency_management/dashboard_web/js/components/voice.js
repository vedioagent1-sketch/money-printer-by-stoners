// Owner listening review (Phase 8.9): hear the narration and every flagged word in its own segment, then accept,
// reject or ask for a new take. Verdicts are bound to the exact take (audio fingerprint); a new take needs a new
// verdict. What speech recognition "heard" is a hint, never proof of a wrong word.
import {get, post, ApiError} from '../core/api.js';
import {h, mount, announce} from '../core/dom.js';
import {askConfirm, askText} from '../core/ask.js';
import {chip} from './status.js';

const VERDICT = {ok: ['passed', 'accepted'], wrong: ['failed', 'rejected']};

export function voicePanel(ref) {
  const box = h('section', {class: 'panel', 'aria-label': 'Narration listening'}, h('p', {class: 'muted'}, 'Loading narration…'));
  let last = '';                                     // the last confirmation survives the reload after a decision
  load();
  return box;

  async function load() {
    try {
      const v = (await get(`/api/v2/voice?job=${encodeURIComponent(ref)}`)).data;
      mount(box, ...(v.available ? render(v) : [h('h2', null, 'Narration'), h('p', {class: 'muted'}, v.why)]));
    } catch (err) {
      mount(box, h('h2', null, 'Narration'), h('p', {role: 'alert'}, err.message));
    }
  }

  function render(v) {
    const msg = h('p', {role: 'status', class: 'small'}, last);
    const audio = h('audio', {controls: true, preload: 'metadata', src: v.audio_url, class: 'narration'});
    let stopAt = null;
    audio.addEventListener('timeupdate', () => { if (stopAt !== null && audio.currentTime >= stopAt) { audio.pause(); stopAt = null; } });
    const play = (start, end) => { stopAt = end; audio.currentTime = Math.max(0, start - 0.05); audio.play(); };
    const send = async (button, path, body, done) => {
      button.disabled = true;
      try {
        const res = await post(path, {job: ref, ...body});
        last = done(res.data);
        msg.textContent = last;
        announce(last);
        await load();
      } catch (err) {
        msg.textContent = err instanceof ApiError ? err.message : String(err);
        button.disabled = false;
      }
    };
    const verdictBox = d => {
      if (!d) return null;
      const kind = {PASS: 'passed', REPAIR: 'warning', HUMAN_REVIEW: 'waiting'}[d.decision] || 'waiting';
      const label = d.decision === 'PASS' ? (d.basis === 'owner' ? 'PASS - you listened' : 'PASS - automated evidence, not listened')
        : d.decision === 'HUMAN_REVIEW' ? 'needs your ear' : d.decision === 'REPAIR' ? 'automatic repair pending' : d.decision;
      const items = [...(d.human || []), ...(d.below_threshold || [])];
      return h('div', {class: 'voice-verdict'}, h('strong', null, 'Voice check: '), chip(kind, label),
        h('p', {class: 'small muted'}, d.why),
        items.length ? h('ul', {class: 'small'}, ...items.map(t => h('li', null, t))) : null);
    };
    const verdictChip = f => f.verdict ? chip(...VERDICT[f.verdict]) : f.stale_verdict ? chip('warning', 'verdict was for an older take') : chip('waiting', 'not listened');
    const whole = v.whole.verdict ? chip(...VERDICT[v.whole.verdict]) : v.whole.stale ? chip('warning', 'verdict was for an older narration') : chip('waiting', 'not listened');
    return [
      h('h2', null, 'Narration listening ', v.open_items ? chip('waiting', `${v.open_items} open`) : chip('passed', 'nothing open')),
      h('p', {class: 'muted small'}, v.note),
      verdictBox(v.verdict),
      audio,
      h('div', {class: 'whole'}, h('strong', null, 'Whole narration (delivery, pacing, pronunciation): '), whole, ' ',
        h('button', {type: 'button', onclick: e => send(e.currentTarget, '/api/v2/voice/decision',
          {segment: 'all', term: 'delivery', verdict: 'ok', audio_sha256: v.narration_sha256}, () => 'Whole narration accepted.')}, 'Accept narration'), ' ',
        h('button', {type: 'button', onclick: async e => { const b = e.currentTarget; const note = await askText('What is wrong with the narration?'); if (note) send(b, '/api/v2/voice/decision',
          {segment: 'all', term: 'delivery', verdict: 'wrong', note, audio_sha256: v.narration_sha256}, () => 'Narration rejected - the video stays held.'); }}, 'Reject narration')),
      h('ol', {class: 'segments'}, v.segments.map(s => h('li', null,
        h('button', {type: 'button', 'aria-label': `Play segment ${s.id}`, onclick: () => play(s.start, s.end)}, '▶ Play'), ' ',
        h('span', {class: 'small muted'}, `${s.id} · ${Number(s.start).toFixed(1)}–${Number(s.end).toFixed(1)} s · take ${s.take}`), ' ',
        h('span', null, s.text),
        s.spoken !== s.text ? h('div', {class: 'muted small'}, `Read by the voice as: ${s.spoken}`) : null,
        s.flags.length ? h('ul', {class: 'list small'}, s.flags.map(f => h('li', null,
          chip(f.severity === 'critical' ? 'failed' : 'waiting', f.severity), ' ', h('strong', null, f.label || f.term), ' ', verdictChip(f),
          f.asr_heard ? h('span', {class: 'muted'}, ` · speech recognition wrote “${f.asr_heard}” (a hint, not proof)`) : null, ' ',
          h('button', {type: 'button', onclick: e => send(e.currentTarget, '/api/v2/voice/decision',
            {segment: s.id, term: f.term, verdict: 'ok', audio_sha256: s.audio_sha256}, d => `${f.label || f.term}: accepted${d.continued.length ? ' - the video continues' : ''}.`)}, 'Accept'), ' ',
          h('button', {type: 'button', onclick: e => send(e.currentTarget, '/api/v2/voice/decision',
            {segment: s.id, term: f.term, verdict: 'wrong', audio_sha256: s.audio_sha256}, () => `${f.label || f.term}: rejected - regenerate the segment or fix the pronunciation entry.`)}, 'Reject')))) : null,
        h('div', null, h('button', {type: 'button', disabled: !s.takes_left || s.regenerate_requested,
          onclick: async e => { const b = e.currentTarget; if (await askConfirm(`New take of ${s.id}? The voice, timing, render and review run again for this video.`))
            send(b, '/api/v2/voice/regenerate', {segment: s.id, audio_sha256: s.audio_sha256}, () => `New take of ${s.id} requested.`); }},
          s.regenerate_requested ? 'New take requested' : `Regenerate (${s.takes_left} left)`))))),
      msg];
  }
}
