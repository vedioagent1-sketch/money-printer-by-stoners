// Factory Floor: what the factory did for this video - its own fixes, review rounds, the every-picture check,
// picture allowance, repair rounds, service health and pronunciation names. Text only through textContent.
const el = id => document.getElementById(id);
const keyOk = /^[A-Za-z][A-Za-z0-9_-]{0,31}$/;
const txt = (v, n = 600) => String(v ?? '').slice(0, n).trim();
const make = (tag, cls, text) => { const n = document.createElement(tag); if (cls) n.className = cls; if (text != null) n.textContent = text; return n; };
const when = at => { const d = new Date(String(at || '').slice(0, 19)); return isNaN(d) ? txt(at, 16).replace('T', ' ') :
  d.toLocaleString([], {day: 'numeric', month: 'short', hour: '2-digit', minute: '2-digit'}); };
const empty = (list, text) => { const li = make('li', 'empty', text); list.replaceChildren(li); };
let last = '';
const seenPc = new Set(), seenFix = new Set();

function thumb(ref, key) {
  if (!keyOk.test(String(key || '')) || typeof ref !== 'string' || !ref) return null;
  const img = document.createElement('img');
  img.src = '/api/v2/production-floor/image?' + new URLSearchParams({job: ref, key});
  img.alt = 'Picture ' + key; img.loading = 'lazy'; img.decoding = 'async';
  return img;
}

function health(h) {
  const box = el('health');
  const rows = [['browser', 'ChatGPT pictures (browser)'], ['claude', 'Claude'], ['codex', 'Codex']];
  box.replaceChildren(...rows.map(([k, label]) => {
    const v = (h || {})[k] || {};
    const card = make('div', 'light ' + (v.ok === true ? 'on' : v.ok === false ? 'off' : 'idle'));
    card.append(make('i', 'dot'), make('b', null, label), make('span', null, txt(v.note, 160) || 'no data'));
    return card;
  }));
}

function meters(a) {
  a = a || {};
  const limit = Number.isInteger(a.limit) ? a.limit + (a.extra || 0) : null;
  el('allowText').textContent = limit ? `${a.used} / ${limit}` + (a.extra ? ` (incl. ${a.extra} extra for this video)` : '') :
    (Number.isInteger(a.used) ? String(a.used) : '–');
  el('allowBar').max = limit || 1; el('allowBar').value = Math.min(a.used || 0, limit || 1);
  el('allowBar').classList.toggle('full', !!limit && a.used >= limit);
  el('roundsText').textContent = Number.isInteger(a.repair_rounds) ? `${a.repair_rounds} of ${a.repair_max} used` : '–';
  el('roundsBar').max = a.repair_max || 2; el('roundsBar').value = a.repair_rounds || 0;
}

function scores(list) {
  const box = el('scores');
  const rows = (Array.isArray(list) ? list : []).filter(x => typeof x?.score === 'number');
  if (!rows.length) { box.replaceChildren(make('span', 'empty', 'No review score yet.')); return; }
  box.replaceChildren(make('i', 'passline'), ...rows.map(x => {
    const col = make('div', 'bar ' + (x.decision === 'PASS' ? 'pass' : x.score >= 75 ? 'near' : 'low'));
    const h = Math.max(4, Math.min(100, (x.score - 50) * 2)) + '%';   // 50-100 scale: differences show
    col.style.setProperty('--h', '0%'); requestAnimationFrame(() => requestAnimationFrame(() => col.style.setProperty('--h', h)));
    col.title = `${when(x.at)}: ${x.decision} ${x.score}/100`;
    col.append(make('b', null, String(Math.round(x.score))), make('span', null, when(x.at).replace(/^.*?, ?/, '')));
    return col;
  }));
}

function defects(reviews, ref) {
  const ol = el('defects');
  const latest = (Array.isArray(reviews) ? reviews : []).at(-1);
  const items = (latest?.defects || []).filter(d => d && d.kind !== 'motion');
  if (!items.length) { empty(ol, latest ? 'The latest review found nothing to fix.' : 'No review yet.'); return; }
  const order = {critical: 0, high: 1, medium: 2, low: 3};
  items.sort((a, b) => (order[a.severity] ?? 4) - (order[b.severity] ?? 4));
  ol.replaceChildren(...items.map(d => {
    const li = make('li', 'sev-' + txt(d.severity, 12));
    const pic = make('div', 'pic'); const img = thumb(ref, d.key); if (img) pic.append(img, make('small', null, d.key));
    const body = make('div');
    body.append(make('b', null, (d.severity === 'high' || d.severity === 'critical' ? 'Serious' : d.severity === 'medium' ? 'Medium' : 'Small') +
      (d.redrawn ? ' · redrawn since' : '')), make('p', null, txt(d.note, 320)));
    li.append(pic, body);
    return li;
  }));
}

function pictureCheck(pc, ref) {
  const grid = el('pcgrid');
  const items = Object.entries(pc?.items || {}).filter(([k]) => keyOk.test(k));
  const redrawn = new Set(pc?.redrawn || []);
  const flagged = items.filter(([, v]) => !v.ok);
  const unfixed = new Set(pc?.unfixed || []);
  const briefs = pc?.briefs?.checked ? ` · instructions: ${pc.briefs.rewritten} of ${pc.briefs.checked} rewritten before drawing` : '';
  el('pcSummary').textContent = pc && pc.checked ? `${pc.checked} pictures checked · ${flagged.length} flagged · ${redrawn.size} redrawn` +
    (unfixed.size ? ` · ${unfixed.size} still wrong after 2 redraws` : '') + briefs +
    (pc.at ? ' · ' + when(pc.at) : '') : 'Not run for this video yet - it runs right after the pictures are drawn.';
  if (!items.length) { grid.replaceChildren(); return; }
  items.sort(([a, x], [b, y]) => (x.ok - y.ok) || a.localeCompare(b, undefined, {numeric: true}));
  grid.replaceChildren(...items.slice(0, 160).map(([k, v]) => {
    const kind = v.ok ? 'ok' : (['text', 'mismatch', 'unclear'].includes(v.problem) ? v.problem : 'unclear');
    const card = make('figure', 'pc ' + kind + (redrawn.has(k) ? ' redrawn' : '') + (unfixed.has(k) ? ' unfixed' : '') +
      (seenPc.has(k + kind) ? '' : ' new'));
    seenPc.add(k + kind);
    const img = thumb(ref, k); if (img) card.append(img);
    const word = {text: 'writing', mismatch: 'wrong scene', unclear: 'unclear'}[kind];
    card.append(make('figcaption', null, k + (v.ok ? '' : ' · ' + word +
      (unfixed.has(k) ? ' · still wrong' : redrawn.has(k) ? ' → redraw' : ''))));
    if (!v.ok && v.fix) card.title = v.fix;
    return card;
  }));
}

function fixes(list) {
  const ol = el('fixes');
  const rows = (Array.isArray(list) ? list : []).filter(x => x && typeof x.at === 'string');
  if (!rows.length) { empty(ol, 'The factory has not needed to fix its own code yet.'); return; }
  const RES = {fixed: 'Fixed and applied', rejected: 'Not applied', tests_failed: 'Fix broke tests - not applied',
    no_fix: 'Not a code problem', unavailable: 'No fixer available'};
  ol.replaceChildren(...rows.map(x => {
    const li = make('li', (x.result === 'fixed' ? 'good' : 'bad') + (seenFix.has(x.at) ? '' : ' new'));
    seenFix.add(x.at);
    const head = make('div', 'fx-head');
    head.append(make('time', null, when(x.at)), make('b', null, RES[x.result] || txt(x.result, 30)),
      make('span', 'who', (x.agent === 'codex' ? 'Codex' : x.agent === 'claude' ? 'Claude' : txt(x.agent, 20)) +
        (x.claude_limit ? ' (Claude out of limit)' : '')), make('span', 'where', `${txt(x.video, 40)} · ${txt(x.stage, 30)}`));
    li.append(head, make('p', 'fx-why', txt(x.why, 320)));
    if (x.problem) li.append(make('p', 'fx-problem', 'Problem: ' + txt(x.problem, 220)));
    if (Number.isInteger(x.tests_before)) li.append(make('p', 'fx-tests',
      `Tests: ${x.tests_before} passing before` + (Number.isInteger(x.tests_after) ? `, ${x.tests_after} after` : '') +
      (x.files ? ` · ${x.files} file(s) changed` : '')));
    return li;
  }));
}

function names(list) {
  const box = el('names');
  const rows = (Array.isArray(list) ? list : []).filter(x => x && x.name);
  el('nmCount').textContent = rows.length ? rows.length + ' names' : '';
  if (!rows.length) { box.replaceChildren(make('span', 'empty', 'No listed names in this script.')); return; }
  box.replaceChildren(...rows.map(x => {
    const n = make('span', 'nm');
    n.append(make('b', null, txt(x.name, 60)), make('span', null, '→ ' + txt(x.say, 60)), make('small', null, x.source === 'script' ? 'script' : 'your list'));
    return n;
  }));
}

const STAGE = {research: 'Research', script: 'Script', art: 'Artwork', animate: 'Animation', voice: 'Narration',
  render: 'Render', review: 'Quality review', shorts: 'Shorts', package: 'Package', upload: 'Publishing'};
const ICON = {picture: '🖼', check: '🔍', ai: '🤖', render: '🎬', review: '⭐', fix: '🛠', problem: '⚠', wait: '⏸', step: '•'};
const seenFeed = new Set(), seenLive = new Set();
let firstFeed = true;

function activity(a) {
  a = a || {};
  const stage = STAGE[a.stage] || '';
  const w = a.waiting && typeof a.waiting === 'object' ? a.waiting : null;
  const wStage = w ? (STAGE[w.stage] || 'A step') : '';
  el('acStage').textContent = stage ? stage + ' - working now'
    : w ? `${wStage} - paused: ${txt(w.reason || 'waiting', 180)}` + (w.until ? ` · continues ${when(w.until)}` : '')
    : 'Nothing running';
  el('acStage').parentElement.classList.toggle('on', !!stage);
  el('acStage').parentElement.classList.toggle('wait', !stage && !!w);
  const live = el('acLive');
  const lines = (Array.isArray(a.live) ? a.live : []).filter(x => x && x.text);
  live.replaceChildren(...lines.map((x, i) => {
    const id = i + '\u001f' + x.text;
    const li = make('li', 'k-' + (ICON[x.kind] ? x.kind : 'step') + (seenLive.has(x.text) ? '' : ' new'));
    li.append(make('i', null, ICON[x.kind] || '•'), make('span', null, txt(x.text, 220)));
    return li;
  }));
  lines.forEach(x => seenLive.add(x.text));
  const feed = el('acFeed');
  const rows = (Array.isArray(a.events) ? a.events : []).filter(x => x && x.at && x.text);
  if (!rows.length) { empty(feed, 'No activity yet.'); return; }
  feed.replaceChildren(...rows.map(x => {
    const id = x.at + '\u001f' + x.text;
    const li = make('li', 'k-' + (ICON[x.kind] ? x.kind : 'step') + (!firstFeed && !seenFeed.has(id) ? ' new' : ''));
    li.append(make('time', null, when(x.at)), make('i', null, ICON[x.kind] || '•'), make('span', null, txt(x.text, 260)));
    seenFeed.add(id);
    return li;
  }));
  firstFeed = false;
}

export function renderInsights(job) {
  const ins = job?.insights || {};
  const key = JSON.stringify([job?.ref, ins]);
  if (key === last) return;
  last = key;
  const ref = typeof job?.ref === 'string' ? job.ref : '';
  health(ins.health); meters(ins.allowance); scores(ins.scores); defects(ins.reviews, ref);
  pictureCheck(ins.picture_check, ref); fixes(ins.fixes); names(ins.names); activity(ins.activity);
  el('stAt').textContent = 'updated ' + new Date().toLocaleTimeString([], {hour: '2-digit', minute: '2-digit'});
}
