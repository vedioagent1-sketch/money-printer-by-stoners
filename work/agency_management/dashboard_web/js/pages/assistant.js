import {h, mount} from '../core/dom.js';
import {get, post} from '../core/api.js';
import {read, subscribe, write} from '../core/store.js';
import {shortTitle} from '../core/format.js';

// Assistant: answers questions from the factory's own state. All local: no AI call, no microphone, no network.
// Spoken answers (optional) use the browser's built-in voice.
const SAVE = 'factory-assistant';
const PAGES = {overview: 'Overview', live: 'Live work', pipeline: 'Production pipeline', library: 'Video library', planner: 'Content planner',
  orders: 'Special orders', releases: 'Release center', quality: 'Quality control', repairs: 'Repair center', analytics: 'Analytics',
  tiktok: 'TikTok', platforms: 'Platform settings', setup: 'Setup', start: 'Get started', capabilities: 'Capabilities', engine: 'Engine', log: 'Activity log'};
const nowMinute = () => { const n = new Date(); return new Date(n.getTime() - n.getTimezoneOffset() * 60000).toISOString().slice(0, 16).replace('T', ' '); };

function answer(q, s) {
  const term = q.toLowerCase().replace(/[?!.]+$/, '').replace(/[’']/g, "'");
  const go = path => ['Open', () => { location.hash = '#/' + path; }];
  const draft = q.match(/^(?:draft|make|create)\s+(?:a\s+)?(short|long(?: video)?|video)\s+(?:about|on)\s+(.+)$/i);
  if (draft) {
    if (draft[2].length > 200) return ['Keep the topic under 200 characters so it fits the order form.'];
    const fmt = draft[1].toLowerCase().startsWith('long') ? 'long' : 'short';
    return [`Drafted a ${fmt === 'long' ? 'long video' : 'Short'} about “${draft[2]}”, set to “create only” – nothing posts until you decide.`,
      [['Review draft', () => { write('orderDraft', {topic: draft[2], fmt, mode: 'download'}); location.hash = '#/orders'; }]]];
  }
  if (/^(draft|make|create)\b/.test(term)) return ['Tell me the format and topic, like “Draft a short about Batman” or “Draft a long video about Apollo 13”.'];
  if (/^(hi|hello|hey|yo|salam|assalam)/.test(term)) return ['Hello! Ask me what is rendering, what posts next, how the views look, or say “help”.'];
  if (/thank|great|nice|good job/.test(term)) return ['Any time. I keep an eye on the line.'];
  if (/^(help|what can you do|commands|\?)/.test(term)) return ['I can:\n• give a factory briefing\n• say what is rendering, waiting or failed\n• tell you the next release\n• show today\'s posts and views\n• check the computer: phone, disk, memory, AI calls\n• find a video by title or ID\n• open a page (“open release center”)\n• draft a special video for you to review'];
  if (!s) return ['I am waiting for a fresh factory reading. Try again in a few seconds.'];
  const rows = s.pipeline || [], k = s.kpi || {}, hl = s.health || {};
  const list = (items, empty) => [items.length ? items.slice(0, 4).map(r => `• ${shortTitle(r.title) || r.id} – ${r.status}${r.at ? ' · ' + r.at : ''}`).join('\n') : empty,
    items.slice(0, 3).map(r => [`Open ${r.id}`, () => { location.hash = `#/video/${encodeURIComponent(r.id)}`; }])];
  const open = Object.entries(PAGES).find(([key, name]) => new RegExp(`^(open|go to|show|take me to)\\s+(the\\s+)?(${key}|${name.toLowerCase()})`).test(term));
  if (open) { location.hash = '#/' + open[0]; return [`Opening ${open[1]}.`]; }
  const play = term.match(/^(play|watch|screen)\s+(.+)/);
  if (play) {
    const r = rows.find(x => `${x.id} ${x.title}`.toLowerCase().includes(play[2]));
    return r ? [`Opening “${shortTitle(r.title) || r.id}”.`, [['Play it', () => { location.hash = `#/video/${encodeURIComponent(r.id)}`; }]]] : [`I could not find a video matching “${play[2]}”.`];
  }
  if (/next release|schedule|next post|coming up|when.*post/.test(term)) {
    const up = (s.upcoming || []).filter(x => !x.done && x.at >= nowMinute()).sort((a, b) => a.at.localeCompare(b.at));
    return [up.length ? 'Next up:\n' + up.slice(0, 3).map(x => `• ${x.at.slice(11)} ${x.at.slice(5, 10)} · ${x.where} · ${x.title}`).join('\n') : 'Nothing is scheduled in the next 48 hours.', [go('planner')]];
  }
  if (/approv|release center/.test(term)) return list(rows.filter(r => (r.steps || []).some(x => /approval/i.test(x.why || ''))), 'Nothing is waiting for your approval.');
  if (/wait|stuck|blocked|queue/.test(term)) return list(rows.filter(r => r.status === 'waiting'), 'Nothing is waiting. The line is clear.');
  if (/fail|error|attention|problem|broken/.test(term)) return list(rows.filter(r => r.status === 'failed'), 'No failures. Everything is healthy.');
  if (/render|running|working on|in production|progress/.test(term)) return list(rows.filter(r => r.status === 'running'), 'Nothing is rendering right now.');
  if (/view|perform|best|analytics|how.*doing|stats/.test(term)) {
    const top = (s.perf || []).slice().sort((a, b) => b.v - a.v)[0];
    return [`Median Short views: ${k.median ?? '?'}.${top ? ` Best recent Short: “${top.t}” with ${top.v.toLocaleString()} views.` : ''} Comments on the last ${(s.perf || []).length} Shorts: ${k.comments ?? 0}.`, [go('analytics')]];
  }
  if (/today|posted|live|tiktok|uploaded/.test(term)) return [`YouTube today: ${k.yt_done ?? '?'} of ${k.yt_total ?? '?'} ready – ${k.yt_live ?? 0} live.\nTikTok: ${k.tt_queued ?? 0} queued, ${k.tt_live ?? 0} live. Posting is ${s.tiktok_on ? 'on' : 'paused'}.`, [go('library')]];
  if (/health|phone|disk|memory|ram|pc|usage|ai calls|credits/.test(term)) {
    const ai = Object.entries(hl.ai || {}).map(([n, v]) => `${n} ${v.calls}${v.limit ? ' (limit hit)' : ''}`).join(', ') || 'none yet';
    return [`Engine: ${hl.engine ? 'running' : 'STOPPED'}.\nPhone: ${hl.phone ? 'connected' : 'not connected'}.\nMemory: ${hl.ram ? hl.ram.used_pct + '% used' : '?'}.\nDisk free: ${(hl.disks || []).map(d => `${d.name} ${d.free} GB`).join(', ') || '?'}.\nAI calls today: ${ai}.\nTomorrow's scripts: ${hl.tomorrow_jobs ?? '?'}/6.`, [go('capabilities')]];
  }
  if (/brief|status|overview|summary|going on|update/.test(term)) {
    const c = st => rows.filter(r => r.status === st).length;
    const up = (s.upcoming || []).filter(x => !x.done && x.at >= nowMinute()).sort((a, b) => a.at.localeCompare(b.at))[0];
    return [`Engine ${s.engine === 'STOPPED' ? 'stopped' : 'running'}. ${c('running')} running, ${c('waiting')} waiting, ${c('failed')} failed.${up ? `\nNext release: ${up.at.slice(11)} · ${up.where} · ${up.title}` : ''}`, [go('overview')]];
  }
  if (/time|clock|date/.test(term)) return [`It is ${new Date().toLocaleTimeString([], {hour: '2-digit', minute: '2-digit'})}, ${s.date || new Date().toDateString()}.`];
  const needle = term.replace(/^(find|search for|search|look up|where is|show me)\s+/, '');
  const hits = rows.filter(r => `${r.id} ${r.title}`.toLowerCase().includes(needle));
  if (hits.length) return list(hits, '');
  return [`I don't have an answer for “${q}” yet. Try a video title, “what is waiting?”, “next release” or “help”.`];
}

export function assistantPage(outlet) {
  let log = [];
  try { log = JSON.parse(sessionStorage.getItem(SAVE) || '[]'); } catch { log = []; }
  let voice = false;
  try { voice = localStorage.getItem('factory-assistant-voice') === '1'; } catch { /* not remembered */ }
  const chat = h('div', {class: 'chat', role: 'log', 'aria-live': 'polite'});
  const input = h('input', {type: 'text', placeholder: 'Ask about the factory, e.g. “what is waiting?”', 'aria-label': 'Your question', autocomplete: 'off'});
  const voiceBtn = h('button', {type: 'button', 'aria-pressed': String(voice), hidden: !('speechSynthesis' in window),
    onclick: () => { voice = !voice; try { localStorage.setItem('factory-assistant-voice', voice ? '1' : '0'); } catch { /* */ } voiceBtn.setAttribute('aria-pressed', String(voice)); voiceBtn.textContent = voice ? 'Voice on' : 'Voice off'; if (!voice) speechSynthesis.cancel(); }},
    voice ? 'Voice on' : 'Voice off');
  const save = () => { try { sessionStorage.setItem(SAVE, JSON.stringify(log.slice(-40))); } catch { /* */ } };
  const bubble = (who, text, actions = []) => h('div', {class: `bubble ${who}`}, h('span', {class: 'sr-only'}, who === 'me' ? 'You: ' : 'Assistant: '),
    h('p', null, text), actions.length ? h('div', {class: 'actions'}, actions.map(([label, fn]) => h('button', {type: 'button', onclick: fn}, label))) : null);
  const redraw = () => { mount(chat, log.map(m => bubble(m.who, m.text))); chat.scrollTop = chat.scrollHeight; };
  function ask(q, clearInput = true) {
    q = q.trim();
    if (!q) return;
    const [text, actions = []] = answer(q, read('state'));
    log.push({who: 'me', text: q}, {who: 'bot', text});
    save();
    redraw();
    if (actions.length) chat.lastChild.replaceWith(bubble('bot', text, actions));
    if (clearInput) input.value = '';
    if (voice && 'speechSynthesis' in window) { speechSynthesis.cancel(); speechSynthesis.speak(new SpeechSynthesisUtterance(text.replace(/[·•–]/g, ','))); }
  }
  const chips = ['Factory briefing', "What's rendering?", 'What is waiting for approval?', 'Next release', 'How are views?', 'Health check', 'Help'];
  mount(outlet, h('h1', null, 'Assistant'),
    h('p', {class: 'muted'}, 'Answers come from the factory\'s own state on this computer – no AI call, no microphone. Speech input is not offered because the browser would send your voice to an online service.'),
    chat, h('form', {class: 'actions', onsubmit: e => { e.preventDefault(); ask(input.value); }}, input, h('button', {type: 'submit', class: 'primary'}, 'Ask'), voiceBtn,
      h('button', {type: 'button', onclick: () => { log = []; save(); redraw(); }}, 'Clear')),
    h('div', {class: 'actions'}, chips.map(c => h('button', {type: 'button', class: 'ghost', onclick: () => ask(c)}, c))));
  redraw();
  const stopClaude = askClaude(outlet);
  const unsub = subscribe('state', () => { if (!log.length) ask('Factory briefing', false); });
  return () => { stopClaude(); if (typeof unsub === 'function') unsub(); };
}

// Ask Claude: Claude Code does real work in the factory (orders, style changes, repairs) - it uses the owner's Claude plan.
function askClaude(outlet) {
  const box = h('div', {class: 'chat', role: 'log', 'aria-live': 'polite'});
  const input = h('textarea', {rows: '2', placeholder: 'e.g. “Make a comic story video about Thor” or “Why is today’s video held?”',
    'aria-label': 'Message to Claude'});
  const status = h('p', {class: 'small muted'});
  let alive = true;
  const draw = c => {
    mount(box, c.messages.map(m => h('div', {class: `bubble ${m.who === 'me' ? 'me' : 'bot'}`}, h('p', null, m.text))),
      c.thinking ? h('div', {class: 'bubble bot'}, h('p', {class: 'muted'}, c.working.length ? c.working[c.working.length - 1] : 'Working…')) : null);
    box.scrollTop = box.scrollHeight;
  };
  const load = async () => { try { if (alive) draw((await get('/api/v2/assistant/claude')).data); } catch (err) { status.textContent = err.message; } };
  outlet.append(h('section', {class: 'panel'}, h('h2', null, 'Ask Claude'),
    h('p', {class: 'muted small'}, 'Claude can do things in the factory for you, like order a video or explain a hold. ' +
      'It uses your Claude plan. It never posts anything itself.'),
    box, h('form', {class: 'actions', onsubmit: async e => {
      e.preventDefault();
      if (!input.value.trim()) return;
      try { draw((await post('/api/v2/assistant/claude', {text: input.value})).data); input.value = ''; status.textContent = ''; }
      catch (err) { status.textContent = err.message; }
    }}, input, h('button', {type: 'submit', class: 'primary'}, 'Send'),
      h('button', {type: 'button', onclick: async () => { try { draw((await post('/api/v2/assistant/claude/clear', {})).data); } catch (err) { status.textContent = err.message; } }}, 'New conversation')),
    status));
  load();
  const t = setInterval(load, 4000);
  return () => { alive = false; clearInterval(t); };
}
