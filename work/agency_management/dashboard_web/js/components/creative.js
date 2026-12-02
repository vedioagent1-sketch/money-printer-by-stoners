import {get, post} from '../core/api.js';
import {h, mount, announce} from '../core/dom.js';

// Voice & look (Phase 8.10): listen to every voice, watch every style, pick one voice and one or more styles,
// set the hybrid weighting, check the summary, save. Used by Get started (step 3) and Setup (change it later).
// Every channel keeps its own choice (/api/onboarding/quick/creative saves it for the active channel).

const pct = w => Math.round(Number(w || 0) * 100);

export async function creativePicker(container, {onSaved, compact = false} = {}) {
  const [cat, quick] = await Promise.all([get('/api/onboarding/presets'), get('/api/onboarding/quick')]);
  const saved = (quick.creative && quick.creative.current) || {};
  const usable = cat.voices.filter(v => v.available !== false);
  const state = {voice: saved.voice || (usable[0] || cat.voices[0]).id, styles: {...(saved.styles || {cinematic: 1})}};
  const msg = h('p', {role: 'status', class: 'small'});
  const summary = h('div', {class: 'panel', 'aria-live': 'polite'});

  const voiceRows = cat.voices.map(v => {
    const id = `voice-${v.id}`;
    // Phase 8.10b: a voice that cannot speak this channel's languages, or is not installed, cannot be chosen
    const probs = (v.problems || {});
    const errors = probs.errors || [], warnings = probs.warnings || [];
    const radio = h('input', {type: 'radio', name: 'voice', id, value: v.id, checked: state.voice === v.id,
      disabled: errors.length > 0, 'aria-describedby': errors.length || warnings.length ? `${id}-why` : null,
      onchange: () => { state.voice = v.id; drawSummary(); }});
    const m = v.measured || {};
    const why = errors.length || warnings.length ? h('div', {id: `${id}-why`, class: 'small ' + (errors.length ? 'danger-text' : 'muted')},
      [...errors, ...warnings].join(' · ')) : null;
    return h('div', {class: 'check-row'}, radio,
      h('div', null, h('label', {for: id}, h('b', null, `Voice ${v.number}: `), v.name),
        h('div', {class: 'muted small'}, `${m.words_per_second} words/s · ${m.realtime}× real time to make · ${(v.languages || []).join(', ').toUpperCase()}`),
        why,
        h('audio', {controls: true, preload: 'none', src: cat.media + v.preview, 'aria-label': `Listen to voice ${v.number}`})));
  });

  const styleRows = cat.styles.map(s => {
    const id = `style-${s.id}`;
    const on = (state.styles[s.id] || 0) > 0;
    const weight = h('input', {type: 'range', min: 0, max: 100, step: 5, value: on ? pct(state.styles[s.id]) : 50,
      'aria-label': `Weight of style ${s.name}`, disabled: !on,
      oninput: e => { state.styles[s.id] = Number(e.target.value) / 100; drawSummary(); }});
    const box = h('input', {type: 'checkbox', id, checked: on, onchange: e => {
      if (e.target.checked) state.styles[s.id] = Number(weight.value) / 100 || .5; else delete state.styles[s.id];
      weight.disabled = !e.target.checked; drawSummary();
    }});
    return h('div', {class: 'check-row'}, box,
      h('div', null, h('label', {for: id}, h('b', null, `Style ${s.number}: ${s.name}`)),
        h('div', {class: 'muted small'}, s.description),
        ((s.problems || {}).warnings || []).length ? h('div', {class: 'muted small'}, s.problems.warnings.join(' · ')) : null,
        h('video', {controls: true, preload: 'none', playsinline: true, class: 'preview', src: cat.media + s.preview,
          'aria-label': `Watch the ${s.name} style`}),
        h('div', {class: 'small'}, 'Weight in a hybrid: ', weight)));
  });

  function normalised() {
    const total = Object.values(state.styles).reduce((a, b) => a + Number(b || 0), 0);
    return Object.fromEntries(Object.entries(state.styles).filter(([, w]) => w > 0).map(([k, w]) => [k, total ? w / total : 0]));
  }
  function drawSummary() {
    const v = cat.voices.find(x => x.id === state.voice);
    const w = normalised();
    const names = Object.entries(w).sort((a, b) => b[1] - a[1])
      .map(([k, x]) => `${pct(x)}% ${(cat.styles.find(s => s.id === k) || {}).name}`);
    mount(summary, h('h3', null, 'Your configuration'),
      h('p', null, h('b', null, 'Voice: '), v ? `Voice ${v.number} · ${v.name}` : '—'),
      h('p', null, h('b', null, 'Look: '), names.length ? names.join(' + ') : 'choose at least one style'),
      names.length > 1 ? h('p', {class: 'muted small'}, 'In a hybrid, each shot uses the style that suits that moment of the story best ' +
        '(for example cinematic for the hook and turning points, investigative for evidence), weighted as set above.') : null,
      saved.version ? h('p', {class: 'muted small'}, `Saved version ${saved.version} (${String(saved.saved_at || '').replace('T', ' ')}). ` +
        'New videos use the saved choice; videos already being made keep the one they started with.') : null);
  }
  const save = h('button', {type: 'button', class: 'primary', onclick: async e => {
    const b = e.currentTarget;
    b.disabled = true;
    try {
      const res = await post('/api/onboarding/quick/creative', {voice: state.voice, styles: normalised()});
      msg.textContent = 'Saved. New videos for this channel use this voice and look.';
      announce(msg.textContent);
      if (onSaved) onSaved(res);
    } catch (err) { msg.textContent = err.message; announce(err.message); }
    finally { b.disabled = false; }
  }}, 'Save voice and look');

  drawSummary();
  mount(container,
    h('h3', null, '1. Listen to the voices'), ...voiceRows,
    h('h3', null, '2. Watch the styles (choose one or more)'), ...styleRows,
    h('h3', null, '3. Check and save'), summary,
    h('div', {class: 'actions'}, save), msg,
    compact ? null : h('p', {class: 'muted small'}, 'All voices and styles are free and run on this computer. You can change this later in Setup.'));
}
