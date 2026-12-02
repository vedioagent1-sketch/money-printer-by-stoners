import {get, post} from '../core/api.js';
import {h, mount, announce} from '../core/dom.js';
import {askConfirm} from '../core/ask.js';
import {read, subscribe, write} from '../core/store.js';
import {chip} from '../components/status.js';

const mmss = s => `${Math.floor(s / 60)}:${String(s % 60).padStart(2, '0')}`;

// Special orders: topic videos on demand (automatic English specials) or saved custom production requests.
export function ordersPage(outlet) {
  const form = h('form', {class: 'panel', autocomplete: 'off'});
  const summary = h('div', {class: 'panel'});
  const msg = h('p', {role: 'status', class: 'small'}, 'Posted specials go public only after every check, and after your approval if the platform waits for it.');
  const list = h('section', {class: 'panel'});
  const custom = h('section', {class: 'panel'});
  mount(outlet, h('h1', null, 'Special orders'), h('div', {class: 'order-grid'}, form, summary), msg, list, custom);
  let cap = null, alive = true;
  const f = {fmt: 'short', mode: 'post'};
  const el = {};

  function field(label, control) { return h('label', {class: 'field'}, h('span', null, label), control); }
  function build() {
    el.topic = h('textarea', {maxlength: 200, rows: 3, placeholder: 'e.g. “Why the Eagles didn’t fly to Mordor”'});
    el.prod = h('select', null, Object.entries(cap.productions).map(([k, v]) => h('option', {value: k}, `${v[0]} · ${v[1]}`)));
    el.lang = h('select', null, Object.entries(cap.languages).map(([k, v]) => h('option', {value: k}, `${v}${k === 'en' ? ' · automatic' : ' · custom'}`)));
    el.fmt = h('select', null, h('option', {value: 'short'}, 'Short (vertical)'), h('option', {value: 'long'}, 'Long video (16:9)'));
    el.len = h('input', {type: 'range'});
    el.lenv = h('output', null);
    el.style = h('select', null, Object.entries(cap.styles).map(([k, v]) => h('option', {value: k}, v)));
    el.look = h('select', null, h('option', {value: 'auto'}, 'Auto (rotates)'), cap.looks.map(l => h('option', {value: l}, l.replace('_', ' '))));
    el.n = h('select');
    el.mode = h('select', null, h('option', {value: 'post'}, 'Create and post to the channel'), h('option', {value: 'download'}, 'Create only (download)'));
    mount(form, h('h2', null, 'New order'), field('Topic', el.topic), field('Production style', el.prod), field('Narration language', el.lang),
      field('Format', el.fmt), field('Length', h('span', null, el.len, ' ', el.lenv)), field('Story format', el.style), field('Look', el.look),
      field('How many', el.n), field('Then', el.mode));
    el.fmt.addEventListener('change', () => setFmt(el.fmt.value));
    for (const k of ['len', 'n', 'style', 'look', 'prod', 'lang', 'mode']) el[k].addEventListener('input', render);
    form.addEventListener('submit', submit);
    const draft = read('orderDraft');                      // from the Assistant's "draft a short about …"
    setFmt(draft && draft.fmt === 'long' ? 'long' : 'short');
    if (draft) { el.fmt.value = draft.fmt; el.topic.value = draft.topic; el.mode.value = draft.mode; write('orderDraft', null); render(); el.topic.focus(); }
  }
  function setFmt(fmt) {
    f.fmt = fmt;
    const [lo, hi, def] = cap.seconds[fmt];
    Object.assign(el.len, {min: lo, max: hi, step: fmt === 'short' ? 5 : 30, value: def});
    mount(el.n, (fmt === 'long' ? [1, 2] : [1, 2, 3, 4, 5]).map(x => h('option', {value: x}, x)));
    render();
  }
  function render() {
    const s = +el.len.value, n = +el.n.value, custom = !['source', 'comic_story'].includes(el.prod.value) || el.lang.value !== 'en';
    el.lenv.textContent = mmss(s);
    const p = cap.productions[el.prod.value];
    const rows = custom
      ? [['Custom request', `${p[0]} · ${cap.languages[el.lang.value]}`], ['What happens', 'Saved for manual production – nothing renders or uploads.']]
      : [['Type', f.fmt === 'short' ? 'Short · 9:16' : 'Long · 16:9'], ['Length', `${mmss(s)} · ~${Math.round(s * cap.wpm[f.fmt] / 60)} words`],
         ['Videos', n], ['Then', el.mode.value === 'post' ? `posts to YouTube (max ${cap.max_posted_per_day} specials a day)` : 'download only']];
    mount(summary, h('h2', null, 'Summary'), h('dl', {class: 'facts'}, rows.map(([k, v]) => [h('dt', null, k), h('dd', null, String(v))])),
      custom ? h('p', {class: 'muted small'}, p[2]) : h('p', {class: 'muted small'}, (cap.style_help || {})[el.style.value] || ''),
      h('button', {type: 'submit', form: 'order-form', class: 'primary'},     // submits the form once (no extra click handler)
        custom ? 'Save custom request' : el.mode.value === 'post' ? 'Make and post' : 'Make for download'));
  }
  async function submit(ev) {
    ev.preventDefault();
    const topic = el.topic.value.trim();
    if (topic.length < 3) { msg.textContent = 'Write a topic first.'; return; }
    const custom = !['source', 'comic_story'].includes(el.prod.value) || el.lang.value !== 'en';
    if (!custom && el.mode.value === 'post' && !(await askConfirm(`Make ${el.n.value} ${f.fmt === 'long' ? 'long video(s)' : 'Short(s)'} about “${topic}” and post to your YouTube channel (after every check)?`))) return;
    msg.textContent = 'Sending the order to the factory…';
    try {
      const r = await post('/api/extra', {request_id: crypto.randomUUID(), topic, n: +el.n.value, mode: el.mode.value, format: f.fmt,
        seconds: +el.len.value, production: el.prod.value, language: el.lang.value, style: el.style.value, look: el.look.value});
      msg.textContent = r.msg;
      el.topic.value = '';
      loadCaps(false);
    } catch (err) { msg.textContent = err.message; }
    announce(msg.textContent);
  }
  function drawOrders(state) {
    const x = (state && state.extras) || [];
    mount(list, h('h2', null, 'Your orders'), x.length ? h('div', {class: 'table-wrap'}, h('table', null,
      h('thead', null, h('tr', null, ['Video', 'Goes public', 'Status', ''].map(t => h('th', {scope: 'col'}, t)))),
      h('tbody', null, x.map(o => h('tr', null,
        h('th', {scope: 'row'}, o.url ? h('a', {href: o.url, rel: 'noopener', target: '_blank'}, o.title) : o.title,
          h('div', {class: 'muted small'}, `${o.day} · ${o.id}`)),
        h('td', null, o.post ? o.publish_at || 'after checks' : 'create only'),
        h('td', null, chip(String(o.status).startsWith('failed') ? 'failed' : /live|scheduled/.test(o.status) ? 'done' : 'running', o.status)),
        h('td', null, o.download ? h('a', {href: o.download}, 'Download') : null, ' ',
          o.can_post ? h('button', {type: 'button', onclick: async e => {
            const b = e.currentTarget;
            if (!(await askConfirm('Post this video to the channel? It still goes through every check and the posting rules.', 'Post it'))) return;
            b.disabled = true;
            try { msg.textContent = (await post('/api/extra_post', {day: o.day, id: o.id})).msg; } catch (err) { msg.textContent = err.message; }
          }}, 'Post now') : null))))))
      : h('p', {class: 'muted'}, 'No special orders yet.'));
  }
  async function loadCaps(first = true) {
    try { cap = await get('/api/caps'); } catch (err) { mount(form, h('p', {role: 'alert'}, err.message)); return; }
    if (!alive) return;
    if (first) build();
    const req = cap.requests || [];
    mount(custom, h('h2', null, 'Saved custom requests'), req.length ? h('ul', {class: 'list small'}, req.map(r => h('li', null,
      h('b', null, r.topic), ` · ${cap.productions[r.production]?.[0] || r.production} · ${cap.languages[r.language] || r.language} · ${r.n} × ${mmss(r.seconds)} · ${r.delivery}`)))
      : h('p', {class: 'muted'}, 'None.'));
  }
  form.id = 'order-form';
  loadCaps();
  const off = subscribe('state', drawOrders);
  return () => { alive = false; off(); };
}
