import {creativePicker} from '../components/creative.js';
import {get, post} from '../core/api.js';
import {h, mount, announce} from '../core/dom.js';
import {askConfirm} from '../core/ask.js';
import {subscribe} from '../core/store.js';
import {chip} from '../components/status.js';

// Setup: channel plan, this computer, AI writers, your situation, what to make, pitches and pilot, roadmap, launch.
// Same onboarding API as before (/api/onboarding/...); nothing here posts anything.

const api = (path, body) => (body === undefined ? get('/api/onboarding' + path) : post('/api/onboarding' + path, body));
const store = {
  get: k => { try { return localStorage.getItem(k); } catch { return null; } },
  set: (k, v) => { try { v === null ? localStorage.removeItem(k) : localStorage.setItem(k, v); } catch { /* private window */ } },
};
const QUESTIONS = [
  {id: 'owner_footage', q: 'Can you record your own footage?', hint: 'Workshop, travel, screen recordings…', opts: [['Yes', true], ['No', false]]},
  {id: 'priority', q: 'What matters more to you?', hint: 'Fewer, richer videos – or posting every day', opts: [['Quality', 'quality'], ['Frequency', 'frequency']]},
  {id: 'online_tools', q: 'May the factory use free online tools with daily limits?', hint: 'e.g. AI images through your ChatGPT plan. Never paid.', opts: [['Yes', true], ['No', false]]},
  {id: 'existing_channel', q: 'Do you already have a YouTube channel?', hint: 'Decides the launch step, not the format', opts: [['Yes', true], ['No', false]]},
];
const LBL = {works_here: 'Works here', worth_testing: 'Worth testing', online_limits: 'Online with limits', missing: "Needs something you don't have"};
const LBL_CHIP = {works_here: 'passed', worth_testing: 'warning', online_limits: 'waiting', missing: 'failed'};
const GROUPS = [['subscription', 'A · Use your subscription (recommended)', 'best quality, no extra cost, no surprise bills'],
                ['api_key', 'B · Pay per use', 'alternative – billed by the provider, needs a spending limit'],
                ['local', 'C · Free on this computer', 'alternative – no account, works offline, weaker writing']];
const BENCH = {encode_h264_software: 'Encode 10 s vertical video (software)', encode_h264_quicksync: 'Encode 10 s vertical video (Intel Quick Sync)',
               encode_h264_nvenc: 'Encode 10 s vertical video (NVIDIA)'};
const WORKFLOW = [
  ['Write', 'Write the episode', 'Daily Writer and your AI writers.', 'Follow your series, audience, tone and promise; validate the script; compare hooks with recent videos; rewrite repeats; try the backup writer if needed.', 'Script, title, description and job.'],
  ['Verify', 'Verify the claims', 'AI fact-checker and web sources.', 'Separate verified facts, interpretations and unknowns; reword unsupported claims; “confirmed” only for verified facts.', 'Checked script and a claims report.'],
  ['Plan', 'Plan the pictures', 'AI shot planner.', 'What each sentence must show and what would mislead; opening text and music mood.', 'A shot plan tied to the script.'],
  ['Narrate', 'Make the narration', 'Chatterbox (local speech) and FFmpeg.', 'Trim leading silence so the voice starts promptly.', 'Narration audio.'],
  ['Match', 'Match the pictures and test the opening', 'Stills, trailer shots, stock, SigLIP2 ranking, AI check.', 'Reject unrelated footage and misleading faces; evidence card when a picture cannot be verified; the first frame shows the subject named first.', 'Checked pictures or cards and an opening report.'],
  ['Render', 'Assemble and check the video', 'Faster Whisper (caption timing) and FFmpeg.', 'Loudness, peaks and stale shots; video and upload metadata ready.', 'MP4, captions, storyboard and a technical report.'],
  ['Review', 'Review, fix or hold', 'AI visual review of a numbered contact sheet.', 'Mismatches, lookalike faces, watermarks, repeats, unreadable text; replace and re-render; hold when too many serious mismatches remain.', 'A review report; the video advances or is held.'],
  ['Prepare', 'Prepare the checked video', 'Packaging checks and your platform settings.', 'File, title and description valid; AI label on; posting only as your settings and approvals allow.', 'Video, captions, credits and metadata.'],
];

function section(id, title, ...body) {
  return h('section', {class: 'panel', id, 'aria-labelledby': `${id}-h`}, h('h2', {id: `${id}-h`}, title), ...body);
}
const status = () => h('p', {role: 'status', class: 'small'});

export function setupPage(outlet) {
  const st = {key: store.get('suKey') || '', data: null, meta: null, ai: null, platforms: null};
  let alive = true, walkthrough = null, selected = null, pilotProcess = false;
  const tests = {};
  const nav = h('nav', {class: 'tabs', 'aria-label': 'Setup sections'});
  const s = {niche: h('div'), device: h('div'), ai: h('div'), plan: h('div'), questions: h('div'), formats: h('div'),
             pilot: h('div'), roadmap: h('div'), launch: h('div'), creative: h('div')};
  const msg = {niche: status(), device: status(), ai: status(), plan: status(), answers: status(), pilot: status(), launch: status()};
  const parts = [['su-niche', 'Your channels', s.niche], ['su-device', 'This computer', s.device], ['su-ai', 'AI writers', s.ai],
    ['su-plan', 'Channel plan', s.plan], ['su-creative', 'Voice & look', s.creative], ['su-questions', 'Your situation', s.questions], ['su-formats', 'What to make', s.formats],
    ['su-pilot', 'Pitches and pilot', s.pilot], ['su-roadmap', 'Roadmap', s.roadmap], ['su-launch', 'Launch', s.launch]];
  mount(nav, parts.map(([id, title]) => h('a', {href: `#/setup`, onclick: e => { e.preventDefault(); document.getElementById(id)?.scrollIntoView({block: 'start'}); }}, title)));
  mount(outlet, h('h1', null, 'Setup'),
    h('p', {class: 'muted'}, 'Change your factory: this computer, AI writers, channel plan, what to make, and launch. For a first channel and test video, use ',
      h('a', {href: '#/start'}, 'Get started'), '. Platforms and languages are in ', h('a', {href: '#/platforms'}, 'Platform settings'), '.'),
    nav, parts.map(([id, title, el]) => section(id, title, el)));
  creativePicker(s.creative, {compact: true}).catch(err => mount(s.creative, h('p', {class: 'warn'}, err.message)));

  async function job(start, out, label) {
    const {job: id} = await start;
    const t0 = Date.now();
    for (;;) {                                            // this one job only, while the owner waits on it
      await new Promise(r => setTimeout(r, 1200));
      if (!alive) return null;
      const j = await api('/job/' + id);
      if (j.status === 'done') { out.textContent = ''; return j.result; }
      if (j.status === 'failed') throw new Error(j.error || 'failed');
      out.textContent = `${label} · ${Math.round((Date.now() - t0) / 1000)} s`;
    }
  }
  const say = (out, text) => { out.textContent = text; announce(text); };

  /* ---------- your channels */
  function drawNiche() {
    const input = h('input', {type: 'text', maxlength: 120, autocomplete: 'off', placeholder: 'My niche is space history', 'aria-label': 'Your niche'});
    const go = async text => {
      const niche = text.trim();
      if (niche.length < 2) return say(msg.niche, 'Write a few words about your niche first.');
      try {
        const r = await job(api('/plan', {niche}), msg.niche, 'Designing your channel – one AI call, about 20 seconds');
        await refreshMeta(); await openChannel(r.key);
        say(msg.niche, 'Done. Check the plan below – every field can be edited.');
        document.getElementById('su-plan')?.scrollIntoView({block: 'start'});
      } catch (err) { say(msg.niche, `Could not design the channel: ${err.message}`); }
    };
    const saved = (st.meta && st.meta.channels) || [];
    mount(s.niche, h('p', null, 'What is your channel about? One sentence is enough. The factory drafts a channel around it and checks what this computer can produce.'),
      h('form', {class: 'actions', onsubmit: e => { e.preventDefault(); go(input.value); }}, input, h('button', {type: 'submit', class: 'primary'}, 'Design my channel')),
      h('p', {class: 'small'}, 'Try: ', ['space history', 'woodworking for beginners', 'software tutorials', 'true crime of the 1920s'].map(x =>
        h('button', {type: 'button', class: 'ghost', onclick: () => { input.value = `My niche is ${x}`; go(input.value); }}, x))),
      saved.length ? h('p', null, 'Your channels: ', saved.map(c => h('button', {type: 'button', 'aria-pressed': String(c.key === st.key),
        class: c.key === st.key ? 'primary' : '', onclick: () => openChannel(c.key).catch(err => say(msg.niche, err.message))}, c.name || c.niche))) : null,
      msg.niche);
  }

  /* ---------- this computer */
  function drawDevice() {
    const d = st.meta && st.meta.device;
    const ck = id => ((d && d.checks) || []).find(c => c.id === id) || {};
    const gap = h('input', {type: 'text', placeholder: 'Describe the gap, e.g. offline German caption timing', 'aria-label': 'Describe the gap'});
    const tools = h('div');
    const done = (st.meta && st.meta.benchmarks) || {};
    const tiles = d ? [
      ['Processor', `${String(d.cpu).replace(/\(R\)|\(TM\)|CPU|@.*$/g, '').trim()} · ${d.cores ?? '?'} cores / ${d.threads ?? '?'} threads`, true],
      ['Memory', d.ram_gb ? `${d.ram_gb} GB` : 'unknown', (d.ram_gb || 0) >= 8], ['Graphics', (d.gpus || []).join(', ') || 'none reported', true],
      ['AI video GPU', d.cuda ? 'NVIDIA – yes' : 'No NVIDIA GPU', d.cuda], ['Free disk', `${d.disk_free_gb} GB`, d.disk_free_gb >= 20],
      ['Fast encoding', (d.checks || []).filter(c => c.id.startsWith('enc:h264_') && c.ok).map(c => c.name.replace('H.264 on ', '')).join(', ') || 'software only', true],
      ['Free voices', ['pkg:chatterbox', 'pkg:kokoro'].filter(id => ck(id).ok).map(id => ck(id).name.split(' (')[0]).join(', ') || 'none installed', ['pkg:chatterbox', 'pkg:kokoro'].some(id => ck(id).ok)],
      ['Writers', ['cli:claude', 'cli:codex'].filter(id => ck(id).ok).map(id => ck(id).name.split(' (')[0]).join(' + ') || 'none found', ck('cli:claude').ok || ck('cli:codex').ok],
      ['Scanned', String(d.scanned_at || '').replace('T', ' ').slice(0, 16), true]] : [];
    mount(s.device,
      h('div', {class: 'actions'}, h('button', {type: 'button', onclick: e => rescan(e.currentTarget)}, d ? 'Re-scan' : 'Scan this computer'),
        h('a', {href: '#/capabilities'}, 'Capabilities & hardware')),
      d ? h('dl', {class: 'facts'}, tiles.map(([k, v, ok]) => [h('dt', null, k), h('dd', null, ok ? '' : '⚠ ', v)])) : h('p', {class: 'muted'}, 'Not scanned yet.'),
      d ? h('details', null, h('summary', null, 'Every check'), h('ul', {class: 'list small'}, (d.checks || []).map(c =>
        h('li', null, c.ok ? '✅ ' : c.ok === false ? '⬜ ' : 'ℹ️ ', c.name, ' – ', c.detail)))) : null,
      h('details', null, h('summary', null, 'Benchmarks – what a real task costs here'),
        h('p', {class: 'muted small'}, 'Each runs one task at low priority, never while a video renders, and records time, peak memory and disk.'),
        h('ul', {class: 'list small'}, Object.entries(BENCH).map(([id, name]) => {
          const r = (done[id] || []).slice(-1)[0];
          return h('li', null, h('b', null, name), ' – ', r ? `${r.ok ? 'ok' : 'failed'} · ${r.seconds} s · peak ${r.peak_ram_mb ?? '?'} MB RAM · ${r.temp_disk_mb ?? '?'} MB temp${r.error ? ' · ' + r.error : ''}` : 'not run yet', ' ',
            h('button', {type: 'button', onclick: async e => {
              e.currentTarget.disabled = true;
              try { await job(api('/benchmark', {task: id}), msg.device, 'Benchmarking'); await refreshMeta(); drawDevice(); }
              catch (err) { say(msg.device, err.message); }
            }}, 'Run'));
        }))),
      h('details', null, h('summary', null, 'Find a free tool for a gap'),
        h('form', {class: 'actions', onsubmit: async e => {
          e.preventDefault();
          try {
            const r = await api('/tools', {gap: gap.value});
            mount(tools, r.candidates.length ? h('ul', {class: 'list small'}, r.candidates.map(c => h('li', null, chip(c.label === 'works_here' ? 'passed' : 'warning', c.label_title), ' ',
              h('b', null, c.name), ` – ${c.does}`, h('div', {class: 'muted'}, `${c.licence} · ${c.runs === 'hosted' ? 'online service' : 'runs on this computer'} · download ${c.download} · ${c.unattended ? 'runs unattended' : 'manual use only'} · `,
                h('a', {href: c.upstream, target: '_blank', rel: 'noopener'}, 'official page'), `. ${c.why}${c.note ? ' – ' + c.note : ''}. Nothing is installed.`))))
              : h('p', {class: 'muted'}, 'No candidate for that gap yet – describe the problem more concretely.'));
          } catch (err) { mount(tools, h('p', {role: 'alert'}, err.message)); }
        }}, gap, h('button', {type: 'submit'}, 'Find tools')), tools),
      msg.device);
  }
  async function rescan(button) {
    if (button) button.disabled = true;
    try { await job(api('/scan', {}), msg.device, 'Scanning this computer'); await refreshMeta(); }
    catch (err) { say(msg.device, `Scan failed: ${err.message}`); }
    drawDevice();
  }

  /* ---------- AI writers */
  function drawAI() {
    if (!st.ai) return mount(s.ai, h('p', {class: 'muted'}, 'Checking what is installed…'), msg.ai);
    const {options, prefs} = st.ai;
    const limit = h('input', {type: 'number', min: 0, max: 500, step: 1, value: prefs.api_monthly_limit_usd || 0, 'aria-label': 'Monthly spending limit in dollars'});
    const fields = {};
    mount(s.ai, h('p', null, 'The factory needs at least one AI to write scripts, check facts and review pictures. Switch on the ones you want, in the order they are tried. Keys stay on this computer.'),
      GROUPS.map(([kind, title, note]) => h('div', null, h('h3', null, title, h('span', {class: 'muted small'}, ` – ${note}`)),
        h('div', {class: 'cards'}, options.filter(o => o.kind === kind).map(o => {
          const on = prefs.enabled.includes(o.id), t = tests[o.id];
          const line = t && t.running ? 'Testing…' : t ? `${t.ok ? 'Works' : 'Failed'} – ${t.detail}${t.seconds != null ? ` (${t.seconds} s)` : ''}` : o.detail;
          const key = h('input', {type: 'password', autocomplete: 'off', placeholder: o.key ? `${o.key} saved – paste to replace` : 'Paste your API key', 'aria-label': `${o.name} key`});
          fields[o.id] = {model: h('input', {type: 'text', value: (prefs.models || {})[o.id] || '', placeholder: o.kind === 'local' ? 'Model (blank = first installed)' : 'Model name, as the provider writes it', 'aria-label': `Model for ${o.name}`}),
            pin: h('input', {type: 'number', min: 0, step: 0.01, value: ((prefs.prices || {})[o.id] || [])[0] ?? '', placeholder: '$ per 1M input tokens', 'aria-label': 'Input price'}),
            pout: h('input', {type: 'number', min: 0, step: 0.01, value: ((prefs.prices || {})[o.id] || [])[1] ?? '', placeholder: '$ per 1M output tokens', 'aria-label': 'Output price'})};
          return h('article', {class: `card${on ? ' selected' : ''}`},
            h('label', {class: 'radio'}, h('input', {type: 'checkbox', role: 'switch', checked: on, onchange: () => {
              const i = prefs.enabled.indexOf(o.id); i >= 0 ? prefs.enabled.splice(i, 1) : prefs.enabled.push(o.id); drawAI(); say(msg.ai, 'Not saved yet – press “Save my choice”.');
            }}), ' ', h('b', null, o.name), on ? ` (#${prefs.enabled.indexOf(o.id) + 1})` : '', o.recommended ? ' · recommended' : ''),
            h('p', {class: 'small muted'}, o.what),
            h('dl', {class: 'facts small'}, h('dt', null, 'Cost'), h('dd', {class: o.kind === 'api_key' ? 'warn' : ''}, o.cost), h('dt', null, 'Quality'), h('dd', null, o.quality), h('dt', null, 'Limits'), h('dd', null, o.limits)),
            o.kind === 'api_key' ? [h('div', {class: 'actions'}, key, h('button', {type: 'button', onclick: async () => {
              try { const r = await api('/writers/key', {id: o.id, key: key.value}); st.ai.options = r.options; delete tests[o.id]; drawAI(); say(msg.ai, key.value ? 'Key saved on this computer. Press “Test connection”.' : 'Key removed.'); }
              catch (err) { say(msg.ai, err.message); }
            }}, 'Save key')), fields[o.id].model, h('div', {class: 'actions'}, fields[o.id].pin, fields[o.id].pout),
              h('p', {class: 'small muted'}, 'Prices from ', h('a', {href: o.id === 'anthropic_api' ? 'https://www.anthropic.com/pricing' : 'https://openai.com/api/pricing/', target: '_blank', rel: 'noopener'}, "the provider's pricing page"), ' – every call is costed from the provider\'s own token counts.')] : null,
            o.kind === 'local' ? fields[o.id].model : null,
            h('p', {class: 'small'}, o.setup, ' ', h('a', {href: o.link, target: '_blank', rel: 'noopener'}, 'How to set it up')),
            h('p', {class: 'small'}, chip(t && t.running ? 'running' : t ? (t.ok ? 'passed' : 'failed') : o.ready ? 'passed' : 'pending', line), ' ',
              h('button', {type: 'button', disabled: t && t.running, onclick: () => testAI(o.id)}, 'Test connection')));
        })))),
      h('div', {class: 'actions'}, h('label', {class: 'small'}, 'Monthly spending limit for pay-per-use keys $ ', limit),
        h('span', {class: 'muted small'}, `spent this month: $${(prefs.spent_this_month_usd || 0).toFixed(2)}`),
        h('button', {type: 'button', class: 'primary', onclick: async () => {
          const models = {}, prices = {};
          for (const [id, f] of Object.entries(fields)) {
            if (f.model.value.trim()) models[id] = f.model.value.trim();
            if (f.pin.value !== '' || f.pout.value !== '') prices[id] = [+f.pin.value || 0, +f.pout.value || 0];
          }
          try {
            const r = await api('/writers/prefs', {enabled: [...prefs.enabled], models, prices, api_monthly_limit_usd: +limit.value || 0});
            st.ai.prefs = r.prefs; drawAI(); drawRoadmap();
            say(msg.ai, `Saved. The factory will try: ${r.prefs.enabled.map(id => (options.find(o => o.id === id) || {}).name || id).join(' → ')}.`);
          } catch (err) { say(msg.ai, err.message); }
        }}, 'Save my choice'),
        h('button', {type: 'button', onclick: () => { Object.keys(tests).forEach(k => delete tests[k]); loadAI(); }}, 'Check again')),
      msg.ai);
  }
  async function loadAI() {
    try { st.ai = await api('/writers'); } catch (err) { say(msg.ai, err.message); }
    drawAI();
  }
  async function testAI(id) {
    tests[id] = {running: true}; drawAI();
    try { tests[id] = await job(api('/writers/test', {id}), msg.ai, `Testing ${id}`); }
    catch (err) { tests[id] = {ok: false, detail: err.message}; }
    drawAI();
  }

  /* ---------- channel plan */
  function drawPlan() {
    const c = st.data && st.data.channel;
    if (!c) return mount(s.plan, h('p', {class: 'muted'}, 'Design or choose a channel above first.'));
    const f = {name: h('input', {type: 'text', maxlength: 40, value: c.name}), tone: h('input', {type: 'text', maxlength: 100, value: c.tone}),
               audience: h('textarea', {maxlength: 240, rows: 2}), promise: h('textarea', {maxlength: 240, rows: 2})};
    f.audience.value = c.audience; f.promise.value = c.promise;
    const all = (st.meta && st.meta.visual_sources) || {};
    const chosen = [...c.visual_sources.filter(id => id in all)];
    const sources = h('div', {class: 'actions'});
    const drawSources = () => mount(sources, [...chosen, ...Object.keys(all).filter(id => !chosen.includes(id))].map(id =>
      h('button', {type: 'button', 'aria-pressed': String(chosen.includes(id)), class: chosen.includes(id) ? 'primary' : '', title: all[id],
        onclick: () => { const i = chosen.indexOf(id); i >= 0 ? chosen.splice(i, 1) : chosen.push(id); drawSources(); }},
        chosen.includes(id) ? `${chosen.indexOf(id) + 1}. ` : '+ ', id.replace('_', ' '))));
    drawSources();
    const active = st.meta && st.meta.active === st.key;
    mount(s.plan, h('h3', null, `${c.name || 'Your channel'} · ${c.niche}`),
      h('div', {class: 'form-row'}, h('label', {class: 'field'}, h('span', null, 'Channel name'), f.name), h('label', {class: 'field'}, h('span', null, 'Tone'), f.tone)),
      h('label', {class: 'field'}, h('span', null, 'Who watches'), f.audience), h('label', {class: 'field'}, h('span', null, 'The promise of every episode'), f.promise),
      h('h3', null, 'Recurring series'), h('ul', {class: 'list'}, c.series.map(x => h('li', null, h('b', null, x.name), ` · ${x.format} – ${x.promise}`, x.example ? h('div', {class: 'muted small'}, `e.g. “${x.example}”`) : null))),
      h('h3', null, 'What the videos are built from (click to switch on or off, in order)'), sources,
      (c.assumptions || []).length ? h('div', {class: 'warn small'}, h('b', null, 'Please check these guesses: '), c.assumptions.join(' · ')) : null,
      h('div', {class: 'actions'}, h('button', {type: 'button', onclick: async () => {
        say(msg.plan, 'Saving and re-ranking…');
        try {
          const r = await api('/channel/' + st.key, {name: f.name.value, tone: f.tone.value, audience: f.audience.value, promise: f.promise.value, visual_sources: [...chosen]});
          Object.assign(st.data, {channel: r.channel, recommendation: r.recommendation}); drawAll(); say(msg.plan, 'Saved. The recommendation is updated.');
        } catch (err) { say(msg.plan, err.message); }
      }}, 'Save changes'),
        h('button', {type: 'button', class: 'primary', disabled: active, onclick: async () => {
          try { await api('/activate', {key: st.key}); st.meta.active = st.key; drawAll(); say(msg.plan, 'From tonight the nightly writer follows this plan: its series, rules, Shorts per day and long videos per week.'); }
          catch (err) { say(msg.plan, err.message); }
        }}, active ? '✓ The factory follows this plan' : 'Use this plan for my factory')),
      msg.plan);
  }

  /* ---------- your situation */
  function drawQuestions() {
    if (!st.data) return mount(s.questions, h('p', {class: 'muted'}, 'Choose a channel first.'));
    const a = st.data.answers || {};
    const choice = {};
    const hours = h('input', {type: 'range', min: 0, max: 16, step: 1, value: a.hours_per_day ?? 0, 'aria-label': 'Production hours per day'});
    const hoursOut = h('output', null, a.hours_per_day ? `${a.hours_per_day} h` : 'Auto');
    const footage = h('input', {type: 'text', value: a.footage_dir || '', placeholder: 'Path to your recordings', 'aria-label': 'Footage folder'});
    hours.addEventListener('input', () => { hoursOut.textContent = +hours.value ? `${hours.value} h` : 'Auto'; say(msg.answers, 'Unsaved changes. Click Save answers.'); });
    const names = ['Own footage', 'Priority', 'Free online tools', 'Existing YouTube channel'];
    mount(s.questions, h('p', null, 'Pick one answer per row, then Save answers. This only updates the recommendation.'),
      QUESTIONS.map(q => h('fieldset', null, h('legend', null, q.q), h('div', {class: 'muted small'}, q.hint),
        h('div', {class: 'radios'}, [['Recommend', null], ...q.opts].map(([label, v]) => h('label', {class: 'radio'},
          h('input', {type: 'radio', name: `q-${q.id}`, checked: (a[q.id] ?? null) === v, onchange: () => { choice[q.id] = v; say(msg.answers, 'Unsaved changes. Click Save answers.'); }}), ' ', label))))),
      h('label', {class: 'field'}, h('span', null, 'How many hours a day may the computer spend producing? (0 = recommend, 8 h)'), h('span', null, hours, ' ', hoursOut)),
      h('label', {class: 'field'}, h('span', null, 'Your footage folder (optional – only if the factory works with your recordings)'), footage),
      h('button', {type: 'button', class: 'primary', onclick: async e => {
        e.currentTarget.disabled = true;
        const body = {footage_dir: footage.value.trim(), hours_per_day: +hours.value || null};
        for (const q of QUESTIONS) body[q.id] = q.id in choice ? choice[q.id] : (a[q.id] ?? null);
        say(msg.answers, 'Saving answers…');
        try { Object.assign(st.data, await api('/answers/' + st.key, body)); drawAll(); say(msg.answers, 'Answers saved. The recommendation is updated.'); }
        catch (err) { say(msg.answers, `Answers could not be saved. ${err.message}`); }
      }}, 'Save answers'), msg.answers,
      h('h3', null, 'Saved answers'), h('dl', {class: 'facts'}, [
        ...QUESTIONS.map((q, i) => [names[i], (q.opts.find(([, v]) => v === a[q.id]) || ['Recommend'])[0]]),
        ['Daily production hours', a.hours_per_day == null ? 'Auto' : `${a.hours_per_day} h`], ['Footage folder', a.footage_dir || 'None']]
        .map(([k, v]) => [h('dt', null, k), h('dd', null, v)])));
  }

  /* ---------- what to make */
  function drawFormats() {
    const rec = st.data && st.data.recommendation;
    if (!rec) return mount(s.formats, h('p', {class: 'muted'}, 'Save your answers to see the recommendation.'));
    const top = rec.options.find(o => o.id === rec.start_with);
    const series = st.data.channel.series || [];
    mount(s.formats, h('p', null, 'START WITH: ', h('b', null, (top && top.name) || rec.start_with)), h('p', {class: 'muted'}, rec.why),
      series.length ? h('div', {class: 'form-row'}, series.map((x, i) => {
        const effective = (st.data.series_recipes || [])[i] || rec.start_with;
        const sel = h('select', {'aria-label': `${x.name} recipe`, onchange: async () => {
          try { Object.assign(st.data, await api('/channel/' + st.key, {series: series.map((item, n) => (n === i ? {...item, recipe_id: sel.value} : item))})); drawAll(); }
          catch (err) { say(msg.plan, err.message); }
        }}, h('option', {value: ''}, `Recommended · ${(rec.options.find(o => o.id === effective) || {}).name || effective}`), rec.options.map(o => h('option', {value: o.id}, o.name)));
        sel.value = x.recipe_id || '';
        return h('label', {class: 'field'}, h('span', null, `${x.name} recipe`), sel);
      })) : null,
      h('ol', {class: 'list'}, rec.options.map(o => h('li', null, h('b', null, o.name), ' ', chip(LBL_CHIP[o.label] || 'pending', LBL[o.label] || o.label),
        o.minutes_per_video ? ` · ${o.minutes_per_video[0]}–${o.minutes_per_video[1]} min per video` : '',
        o.per_day_capacity != null && o.label !== 'missing' ? ` · ≈ ${o.per_day_capacity} a day` : '',
        h('ul', {class: 'small'}, o.reasons.map(r => h('li', null, r)), o.limits.map(l => h('li', {class: 'warn'}, l)))))),
      h('div', {class: 'small'}, h('b', null, 'What this plan cannot promise: '), rec.cannot_promise.join(' · ')));
  }

  /* ---------- pitches and pilot */
  const watchKey = id => `suPilotWatched:${st.key}:${id}`;
  const jobKey = () => `suPilotJob:${st.key}`;
  function drawPilot() {
    if (!(st.data && st.data.recommendation)) return mount(s.pilot, h('p', {class: 'muted'}, 'Choose a channel and save your answers first.'));
    const series = h('select', {'aria-label': 'Pilot series'}, (st.data.channel.series || []).map(x => h('option', {value: x.name}, x.name)));
    const ps = st.data.pitches || [], pilots = st.data.pilots || [];
    const busy = !!store.get(jobKey()) || pilotProcess;
    mount(s.pilot, h('p', null, 'Test an idea on this computer. Video work starts only when you press Start local pilot. Nothing is posted.'),
      h('div', {class: 'actions'}, h('label', {class: 'small'}, 'Series ', series), h('button', {type: 'button', class: 'primary', onclick: async e => {
        e.currentTarget.disabled = true;
        try { await job(api('/pitches/' + st.key, {series: series.value}), msg.pilot, 'Pitching and checking sources and pictures – a few minutes'); await openChannel(st.key); say(msg.pilot, 'Ideas checked. Select one to review before you start a pilot.'); }
        catch (err) { say(msg.pilot, `Pitching failed: ${err.message}`); }
      }}, 'Find three ideas')),
      h('p', {class: 'small'}, pilotProcess ? chip('running', 'a local pilot is running') : 'No local pilot is running.'),
      ps.map((p, i) => h('article', {class: 'card'}, h('h3', null, p.title, ' ', chip(p.verdict === 'reject' ? 'failed' : p.verdict === 'go' ? 'passed' : 'warning', p.verdict)),
        h('p', {class: 'muted small'}, `“${p.viewer_question}” · ${p.seconds} s`),
        h('ul', {class: 'chips'}, p.shots.map((x, k) => h('li', null, chip(x.found || x.role === 'diagram' ? 'passed' : 'failed', `${k === 0 ? 'Opening: ' : ''}${x.what} · ${x.role === 'diagram' ? 'drawn' : x.found ? `${x.found} found` : 'not found'}`)))),
        h('ul', {class: 'list small'}, p.reasons.map(r => h('li', null, r))),
        h('p', {class: 'small'}, p.sources.map((src, k) => [k ? ' · ' : '', h('a', {href: src.url, target: '_blank', rel: 'noopener'}, src.title || src.url)])),
        p.verdict !== 'reject' ? h('button', {type: 'button', 'aria-pressed': String(selected === i), class: selected === i ? 'primary' : '', onclick: () => { selected = i; drawPilot(); }}, 'Select this idea') : null)),
      selected !== null && ps[selected] ? h('div', {class: 'panel'}, h('p', null, `Selected: ${ps[selected].title}. This makes a preview on this computer. It can take 20–60 minutes and does not post anything.`),
        h('div', {class: 'actions'}, h('button', {type: 'button', class: 'primary', disabled: busy, onclick: async e => {
          e.currentTarget.disabled = true;
          try { const r = await api('/pilot/' + st.key, {index: selected}); store.set(jobKey(), r.job); say(msg.pilot, r.already_running ? 'A pilot is already running.' : 'Pilot started. You can leave this page and come back.'); }
          catch (err) { say(msg.pilot, `Pilot could not start. ${err.message}`); }
          drawPilot();
        }}, 'Start local pilot'), h('button', {type: 'button', onclick: () => { selected = null; drawPilot(); }}, 'Clear selection'))) : null,
      msg.pilot,
      h('h3', null, 'Review pilot videos'), h('p', {class: 'muted small'}, 'Check that the opening shows the exact subject, the pictures match the narration and the captions are easy to read.'),
      pilots.length ? pilots.map(p => {
        const src = `/pilot-video/${encodeURIComponent(st.key)}/${encodeURIComponent(p.id)}`;
        const watched = store.get(watchKey(p.id)) === '1';
        return h('article', {class: 'card'}, h('h4', null, p.title || 'Pilot'),
          h('p', {class: p.ok ? '' : 'warn'}, p.ok ? 'Passed the factory checks.' : p.video ? 'Held after the factory checks.' : 'No playable video was saved.',
            (p.qc_fails || []).length ? ` ${p.qc_fails.join(', ')}` : p.video && !p.ok && p.qc_pass ? ' Export passed technical QC; the overall review did not pass.' : ''),
          p.video ? [h('video', {src, controls: true, preload: 'none', playsinline: true, class: 'preview', 'aria-label': p.title || 'Pilot video'}),
            h('p', {class: 'small'}, h('a', {href: src, target: '_blank', rel: 'noopener'}, 'Open video'), ' · ', h('a', {href: src, download: `${p.id}.mp4`}, 'Download MP4'), ' · ',
              h('button', {type: 'button', onclick: () => { store.set(watchKey(p.id), watched ? null : '1'); drawPilot(); drawLaunch(); }}, watched ? '✓ Watched · Undo' : 'Mark as watched'))] : null);
      }) : h('p', {class: 'muted'}, 'No pilot videos or attempts recorded for this plan yet.'));
  }
  async function pilotStatus(active) {
    if (!alive || !st.key || !st.data) return;
    const prefix = `/onboarding/channels/${st.key}/pilots/`;
    const running = ((active && active.procs) || []).some(p => String(p.job || '').replaceAll('\\', '/').includes(prefix));
    const id = store.get(jobKey());
    let changed = running !== pilotProcess;
    pilotProcess = running;
    if (id) {
      try {
        const task = await api('/job/' + id);
        if (task.status !== 'running') {
          store.set(jobKey(), null);
          st.data = await api('/channel/' + st.key);
          selected = null;
          say(msg.pilot, task.status === 'failed' ? `Pilot stopped. ${task.error || ''}` : task.result && task.result.ok && task.result.qc_pass ? 'Pilot passed its checks. Watch it below.' : 'Pilot finished with issues. See the result below.');
          changed = true;
        }
      } catch (err) { if (/unknown job/.test(err.message)) { store.set(jobKey(), null); changed = true; } }
    }
    if (changed) { drawPilot(); drawLaunch(); }
  }

  /* ---------- roadmap */
  function drawRoadmap() {
    const c = st.data && st.data.channel, rec = st.data && st.data.recommendation;
    if (!c || !rec) return mount(s.roadmap, h('p', {class: 'muted'}, 'Your saved setup appears here once the channel and answers are saved.'));
    const a = st.data.answers || {}, p = st.platforms;
    const prod = p && p.production.plan === st.key ? p.production : c;
    const names = new Intl.DisplayNames(['en'], {type: 'language', fallback: 'code'});
    const rows = [['Channel', [c.name, c.niche].filter(Boolean).join(' · ')], ['Audience', c.audience], ['Tone', c.tone], ['Episode promise', c.promise],
      ['Recommended starting format', (rec.options.find(o => o.id === rec.start_with) || {}).name || rec.start_with],
      ['Recurring series', c.series.map(x => x.name).join(', ')], ['Picture sources in order', c.visual_sources.map(x => x.replaceAll('_', ' ')).join(' → ')],
      ['Main video language', (c.languages || []).map(x => names.of(x)).join(', ')],
      ['Production targets', `${prod.shorts_per_day} Shorts per day · ${prod.long_per_week} long videos per week`],
      ['Production hours', a.hours_per_day == null ? 'Automatic' : `${a.hours_per_day} hours per day`],
      ['AI writers in order', st.ai ? st.ai.prefs.enabled.map(id => (st.ai.options.find(o => o.id === id) || {}).name || id).join(' → ') || 'None selected' : 'Loading…']];
    if (p) for (const [id, x] of Object.entries(p.platforms)) {
      rows.push([p.labels[id] || id, [!x.make ? 'off' : !x.post ? 'made, kept locally' : 'posting selected',
        x.approve === 'each' ? 'waits for your approval' : 'automatic after all checks',
        x.copy ? ({language: `translated to ${p.langs[x.lang] || x.lang}`, same: 'same video', visuals: 'new pictures'}[x.copy]) : null,
        x.shorts_per_day != null ? `${x.shorts_per_day} Shorts/day, ${x.long_per_day} long/day` : `${x.per_day} posts/day`].filter(Boolean).join(' · ')]);
    }
    rows.push(['Publishing', st.meta && st.meta.launch && st.meta.launch.publishing ? 'On for the active plan' : 'Locked']);
    let i = 0;
    const stage = h('div', {'aria-live': 'polite'});
    const show = k => { i = k; const [, title, tools, checks, out] = WORKFLOW[k];
      mount(stage, h('h4', null, `${k + 1}/${WORKFLOW.length} · ${title}`), h('p', null, h('b', null, 'Tools: '), tools), h('p', null, h('b', null, 'Checks: '), checks), h('p', null, h('b', null, 'Output: '), out)); };
    const playBtn = h('button', {type: 'button', class: 'primary', onclick: () => {
      if (walkthrough) { clearInterval(walkthrough); walkthrough = null; playBtn.textContent = 'Play walkthrough'; return; }
      if (i === WORKFLOW.length - 1) show(0);
      playBtn.textContent = 'Pause walkthrough';
      walkthrough = setInterval(() => { if (i >= WORKFLOW.length - 1) { clearInterval(walkthrough); walkthrough = null; playBtn.textContent = 'Play walkthrough'; } else show(i + 1); }, 8000);
    }}, 'Play walkthrough');
    show(0);
    mount(s.roadmap, h('p', {class: 'muted'}, st.meta && st.meta.active === st.key ? 'The factory follows this saved plan.' : 'You are reviewing a saved plan. Choose it under Channel plan.'),
      h('dl', {class: 'facts'}, rows.map(([k, v]) => [h('dt', null, k), h('dd', null, v || 'Not set')])),
      h('h3', null, 'How the factory makes a video'),
      h('div', {class: 'tabs'}, WORKFLOW.map(([name], k) => h('button', {type: 'button', onclick: () => { if (walkthrough) { clearInterval(walkthrough); walkthrough = null; playBtn.textContent = 'Play walkthrough'; } show(k); }}, name))),
      stage, h('div', {class: 'actions'}, playBtn),
      h('h3', null, 'Style examples'), h('p', {class: 'muted small'}, 'Downloaded reference clips; they play here without starting a pilot.'),
      h('div', {class: 'cards'},
        h('figure', {class: 'card'}, h('video', {controls: true, preload: 'none', playsinline: true, src: '/setup-reference/filming-webb.webm', class: 'preview', 'aria-label': 'What Does It Take to Film Webb?'}),
          h('figcaption', {class: 'small'}, 'Behind-the-scenes footage with on-screen text (NASA Goddard). ', h('a', {href: 'https://svs.gsfc.nasa.gov/13481/', target: '_blank', rel: 'noopener'}, 'Original and credits'))),
        h('figure', {class: 'card'}, h('video', {controls: true, preload: 'none', playsinline: true, src: '/setup-reference/visualizing-el-nino.webm', class: 'preview', 'aria-label': 'Visualizing El Niño'}),
          h('figcaption', {class: 'small'}, 'Narration that follows the visuals (NASA SVS). ', h('a', {href: 'https://svs.gsfc.nasa.gov/287/', target: '_blank', rel: 'noopener'}, 'Original and credits')))));
  }

  /* ---------- launch */
  function drawLaunch() {
    const l = st.meta && st.meta.launch;
    if (!l || !(st.data && st.data.recommendation)) return mount(s.launch, h('p', {class: 'muted'}, 'Launch opens once the plan and answers are saved.'));
    const rows = [['Your YouTube channel is connected', l.checks.channel_connected, l.channel], ['A plan is chosen for the factory', l.checks.plan_chosen, l.plan || 'press “Use this plan for my factory”'],
      ['A pilot passed the factory checks', l.checks.pilot_watched, l.checks.pilot_watched ? 'Watch it under Pitches and pilot.' : 'A held pilot still needs corrections.'],
      ['You pressed Launch', l.checks.launched, l.launched_at || 'not yet']];
    if (st.key === l.plan) {
      const watched = (st.data.pilots || []).find(p => p.video && store.get(watchKey(p.id)) === '1');
      rows.splice(2, 0, ['You marked a pilot as watched', !!watched, watched ? watched.title : 'Use Mark as watched below a pilot video.']);
    }
    mount(s.launch, h('p', null, 'Nothing is posted until you say so. Watch a pilot that passed the checks before you launch.'),
      h('ul', {class: 'list'}, rows.map(([t, ok, d]) => h('li', null, ok ? '✅ ' : '⬜ ', t, h('div', {class: 'muted small'}, d || '')))),
      h('p', null, chip(l.publishing ? 'passed' : 'pending', l.publishing ? 'Publishing is ON for this plan' : 'Publishing is off – pilots only')),
      h('p', {class: 'muted small'}, 'Even when launched, each video waits for your approval in the Release center unless you chose automatic posting, and the emergency stop always works.'),
      h('div', {class: 'actions'},
        h('button', {type: 'button', class: 'primary', onclick: async () => { if (await askConfirm('Start publishing to your channel on the schedule? Each video still passes every check and, unless you chose automatic posting, waits for your approval.', 'Start publishing')) setLaunch(true); }}, 'Launch publishing'),
        h('button', {type: 'button', onclick: () => setLaunch(false)}, 'Stop publishing')), msg.launch);
  }
  async function setLaunch(approve) {
    try { st.meta.launch = await api('/launch', {approve}); drawLaunch(); drawRoadmap(); say(msg.launch, approve ? 'Launched. The factory posts on its schedule, after every check.' : 'Publishing stopped. Videos are still made, but nothing is posted.'); }
    catch (err) { say(msg.launch, err.message); }
  }

  /* ---------- loading */
  function drawAll() { drawNiche(); drawDevice(); drawAI(); drawPlan(); drawQuestions(); drawFormats(); drawPilot(); drawRoadmap(); drawLaunch(); }
  async function refreshMeta() { st.meta = await api(''); }
  async function openChannel(key) {
    st.key = key; store.set('suKey', key);
    st.data = await api('/channel/' + key);
    selected = null;
    drawAll();
  }
  (async () => {
    try {
      await Promise.all([refreshMeta(), loadAI(), get('/api/platforms').then(p => { st.platforms = p; }).catch(() => null)]);
      if (!alive) return;
      const keys = (st.meta.channels || []).map(c => c.key);
      const want = st.meta.active || st.key;
      if (keys.length) await openChannel(keys.includes(want) ? want : keys[0]); else drawAll();
      if (!st.meta.device) rescan();
    } catch (err) { drawAll(); say(msg.niche, `Setup could not load: ${err.message}`); }
  })();
  const off = subscribe('active', a => pilotStatus(a));
  return () => { alive = false; off(); if (walkthrough) clearInterval(walkthrough); };
}
