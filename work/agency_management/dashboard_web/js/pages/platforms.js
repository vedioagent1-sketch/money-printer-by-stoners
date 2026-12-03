import {get, post} from '../core/api.js';
import {h, mount, announce} from '../core/dom.js';
import {askConfirm} from '../core/ask.js';

const MODE = {same: ['Same video and language', 'The exact main Short; only the caption is the platform\'s own.'],
  visuals: ['Different pictures', 'Same words and voice, new pictures (none of the main Short\'s are reused), its own check and AI review.'],
  language: ['Translate the Short', 'Script and voice translated; the main Short\'s checked pictures are reused.']};

// Platform settings: what is made and posted per platform, how copies differ, how many a day and when,
// and whether each video waits for your approval. Same API and rules as before (/api/platforms).
export function platformsPage(outlet) {
  const body = h('div', {class: 'stack'});
  const msg = h('p', {role: 'status', class: 'small'});
  mount(outlet, h('h1', null, 'Platform settings'), msg, body);
  let data = null, alive = true;

  const radios = (name, options, value, disabled, onchange) => h('div', {class: 'radios', role: 'radiogroup'},
    options.map(([v, t]) => h('label', {class: 'radio'}, h('input', {type: 'radio', name, value: String(v), checked: String(v) === String(value),
      disabled, onchange: () => onchange(v)}), ' ', t)));
  const number = (label, value, max, disabled, onchange, min = 0) => h('label', {class: 'field'}, h('span', null, `${label} (${min}–${max})`),
    h('input', {type: 'number', min, max, value, disabled, onchange: e => onchange(Math.max(min, Math.min(max, +e.target.value || min)))}));
  const times = (label, list, disabled, onchange) => h('label', {class: 'field'}, h('span', null, label),
    h('input', {type: 'text', value: list.join(', '), disabled, placeholder: 'e.g. 12:00, 18:00',
      onchange: e => onchange(e.target.value.split(/[,\s]+/).filter(Boolean).map(x => (x.length === 4 ? '0' + x : x)))}));

  async function save(next, extra = {}) {
    const body = {...next, ...extra};
    const turningAuto = Object.entries(next).some(([n, p]) => p && p.approve === 'auto' && data.platforms[n] && data.platforms[n].approve !== 'auto');
    if (turningAuto) {
      if (!(await askConfirm('Turn on AUTOMATIC posting? Videos that pass every check are posted without asking you. Reject, revoke and the emergency stop still work.', 'Turn on automatic posting', true))) return draw(data);
      body.confirm_auto = true;
    }
    try { data = await post('/api/platforms', body); msg.textContent = `Saved: ${data.summary}`; }
    catch (err) { msg.textContent = err.message; }
    announce(msg.textContent);
    draw(data);
  }
  const copy = () => JSON.parse(JSON.stringify(data.platforms));

  function draw(d) {
    if (!alive || !d) return;
    data = d;
    const pr = d.production, noPlan = !pr.plan;
    mount(body,
      d.stopped ? h('p', {role: 'alert', class: 'banner'}, 'Publishing is stopped – nothing is posted until you resume it.') : null,
      d.tiktok_paused ? h('p', {class: 'warn'}, 'TikTok is paused by the TikTok_ON pause file.') : null,
      h('section', {class: 'panel'}, h('h2', null, 'Made per day'), h('p', {class: 'muted small'}, noPlan ? 'Set up your channel first (Setup): until then 5 Shorts + 1 long a day.' : pr.name),
        h('div', {class: 'form-row'},
          number('Shorts made per day', pr.shorts_per_day, pr.max_shorts, noPlan, v => save({}, {production: {shorts_per_day: v}})),
          number('Long videos per week', pr.long_per_week, pr.max_long_per_week, noPlan, v => save({}, {production: {long_per_week: v}})))),
      Object.entries(d.platforms).map(([n, p]) => {
        const off = !p.make, poff = off || !p.post, cap = d.caps[n] || {}, set = (k, v) => { const next = copy(); next[n][k] = v; save(next); };
        return h('section', {class: 'panel'}, h('h2', null, d.labels[n] || n, h('span', {class: 'muted small'}, n === d.main ? ' · main video' : ' · copy of each Short')),
          h('fieldset', null, h('legend', null, 'Make videos for it'), radios(`make-${n}`, [[true, 'On'], [false, 'Off']], p.make, false, v => set('make', v))),
          h('fieldset', null, h('legend', null, 'Post them'), radios(`post-${n}`, [[true, 'Post'], [false, 'Keep, do not post']], p.post, off, v => set('post', v))),
          h('fieldset', null, h('legend', null, 'Before posting'), radios(`approve-${n}`, [['each', 'Wait for my approval'], ['auto', 'Automatic after all checks']], p.approve, poff, v => set('approve', v))),
          'copy' in p ? h('fieldset', null, h('legend', null, 'How the copy differs'), radios(`copy-${n}`, d.modes.map(m => [m, MODE[m][0]]), p.copy, off, v => set('copy', v)),
            h('p', {class: 'muted small'}, MODE[p.copy][1]),
            p.copy === 'language' ? h('p', {class: 'small'}, `Translation: ${Object.values(d.langs).join(', ')}`) : null) : null,
          'shorts_per_day' in p ? h('div', {class: 'form-row'},
            number('Shorts posted per day', p.shorts_per_day, cap.shorts_per_day, poff, v => set('shorts_per_day', v)),
            times('Short posting times', p.short_times, poff, v => { const next = copy(); next[n].short_times = v; next[n].shorts_per_day = Math.min(v.length, cap.shorts_per_day); save(next); }),
            number('Long videos posted per day', p.long_per_day, cap.long_per_day, poff, v => set('long_per_day', v)),
            times('Long posting times', p.long_times, poff, v => { const next = copy(); next[n].long_times = v; next[n].long_per_day = Math.min(v.length, cap.long_per_day); save(next); }))
          : h('div', {class: 'form-row'},
            number('Posted per day', p.per_day, cap.per_day, poff, v => set('per_day', v)),
            times('Posting times (phone time)', p.times, poff, v => { const next = copy(); next[n].times = v; next[n].per_day = Math.min(v.length, cap.per_day); save(next); })),
          'comic_images' in p ? h('div', {class: 'form-row'},
            number('Pictures per comic video (ChatGPT)', p.comic_images, 200, off, v => set('comic_images', v)),
            number('Codex action clips per comic video (0 = off)', p.comic_clips, 20, off, v => set('comic_clips', v)),
            number('Simultaneous ChatGPT pictures', p.comic_picture_concurrency, 5, off,
              v => set('comic_picture_concurrency', v), 1)) : null,
          h('p', {class: 'muted small'}, queueLine(n === 'youtube' ? d.queue[n].shorts : d.queue[n])));
      }));
  }
  const queueLine = q => (q && q.waiting ? `Queue: ${q.waiting} waiting (${q.days} day(s), until ${q.last})` : 'Queue: nothing waiting');
  get('/api/platforms').then(draw).catch(err => mount(body, h('p', {role: 'alert'}, err.message)));
  return () => { alive = false; };
}
