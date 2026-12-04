import {get} from '../core/api.js';
import {renderInsights} from './floor-insights.js';

const el = id => document.getElementById(id);
const token = /^[A-Za-z0-9_-]{1,120}$/;
const jobParam = new URLSearchParams(location.search).get('job');
const reduce = matchMedia('(prefers-reduced-motion: reduce)');
const artStages = /^(art|image|images|picture|pictures|generate_art|illustrate)$/i;
const renderStages = /^(render|render_long|render_short|render_chapters)$/i;
const activeStates = /^(active|running|working|rendering|in_progress)$/i;
const finishStates = /^(done|complete|completed|passed|pass|success|ready)$/i;
const blockedStates = /^(failed|blocked|held|hold|needs_attention|error)$/i;
const human = x => String(x || '').replace(/[_-]+/g, ' ');
const readable = x => String(x ?? '').slice(0, 600).trim();
const put = (id, value) => {const n = el(id); if (n.textContent !== value) n.textContent = value;};
const posInt = value => Number.isInteger(value) && value >= 0;
const shortStatus = x => activeStates.test(x) ? 'In progress' : finishStates.test(x) ? 'Complete' :
  blockedStates.test(x) ? 'Blocked' : /^[\w-]+$/.test(String(x || '')) ? human(x) : 'Waiting';

let timer, fetching = false, disposed = false, failures = 0, hadSnapshot = false;
let priorJob = null, knownArt = new Map(), snapshot = [], selected = null, savedNote = '', savedState = '', paused = false, stale = false;
const flights = new Set();
const shown = {picture: null, renderart: null};

function thumbnail(item) {
  if (!item || !token.test(String(item.key || '')) || typeof item.url !== 'string' || !item.url.startsWith('/') || item.url.startsWith('//')) return null;
  try {
    const u = new URL(item.url, location.origin);
    if (u.origin !== location.origin || u.username || u.password || u.hash) return null;
    const rev = readable(item.rev).slice(0, 100);
    if (rev && !u.searchParams.has('rev')) u.searchParams.set('rev', rev);
    return {key: String(item.key), url: u.pathname + u.search, rev};
  } catch { return null; }
}

function image(item, alt, lazy = false) {
  const img = document.createElement('img');
  img.src = item.url;
  img.alt = alt;
  img.decoding = 'async';
  if (lazy) img.loading = 'lazy';
  return img;
}

function show(id, item, empty) {
  const identity = item ? item.key + '\u001f' + item.rev + '\u001f' + item.url : 'empty:' + empty;
  if (shown[id] === identity) return;
  shown[id] = identity;
  const n = el(id);
  n.replaceChildren(item ? image(item, 'Saved artwork ' + item.key) : document.createTextNode(empty));
}

function setEvent(message) {
  put('last', message);
}

function flashFolder() {
  const folder = el('folder');
  folder.classList.remove('folderarrive');
  void folder.offsetWidth;
  folder.classList.add('folderarrive');
}

function clearFlights() {
  for (const f of flights) f.cancel();
  flights.clear();
}

function fly(item, prior) {
  if (paused || reduce.matches || document.hidden || stale) return;
  const art = image(item, '');
  const next = () => {
    if (priorJob !== prior || paused || reduce.matches || document.hidden || stale) return;
    const a = el('picture').getBoundingClientRect(), b = el('folder').getBoundingClientRect();
    if (a.bottom < 0 || b.top > innerHeight || b.bottom < 0 || a.top > innerHeight) return;
    const f = document.createElement('div');
    f.className = 'flying';
    f.setAttribute('aria-hidden', 'true');
    f.append(art);
    document.body.append(f);
    const x = a.left + a.width / 2 - 88, y = a.top + a.height / 2 - 55;
    const dx = b.left + b.width / 2 - 88, dy = b.top + Math.min(b.height * .50, 91) - 55;
    const pos = (x0, y0, rest) => 'translate(' + x0 + 'px,' + y0 + 'px) ' + rest;
    const anim = f.animate([
      {transform: pos(x, y, 'scale(1.02) rotate(-6deg)'), opacity: 0},
      {transform: pos(x * .70 + dx * .30, Math.min(y, dy) - 32, 'scale(1.10) rotate(8deg)'), opacity: 1, offset: .36},
      {transform: pos(dx, dy, 'scale(.24) rotate(-9deg)'), opacity: .9},
    ], {duration: 580, easing: 'cubic-bezier(.2,.65,.25,1)'});
    flights.add(anim);
    anim.onfinish = () => { flights.delete(anim); f.remove(); flashFolder(); };
    anim.oncancel = () => { flights.delete(anim); f.remove(); };
  };
  if (art.complete && art.naturalWidth) next();
  else art.addEventListener('load', next, {once: true});
}

function refreshThumbs(items) {
  const tray = el('tray');
  const old = new Map(Array.from(tray.querySelectorAll('button'), b => [b.dataset.key, b]));
  if (!items.length) {
    const span = document.createElement('span');
    span.className = 'folderempty';
    span.textContent = 'Waiting for the first saved picture';
    tray.replaceChildren(span);
    return;
  }
  const list = items.map(item => {
    let node = old.get(item.key);
    if (!node) {
      node = document.createElement('button');
      node.type = 'button';
      node.className = 'thumb';
      node.dataset.key = item.key;
      node.setAttribute('aria-label', 'Inspect saved artwork ' + item.key);
      node.addEventListener('click', () => {
        selected = item.key;
        syncSelection();
        setEvent('Inspecting saved artwork ' + item.key + '.');
      });
    }
    if (node.dataset.url !== item.url) {
      const tag = document.createElement('small');
      tag.textContent = item.key;
      node.replaceChildren(image(item, '', true), tag);
      node.dataset.url = item.url;
    }
    return node;
  });
  const same = tray.children.length === list.length && list.every((n, i) => tray.children[i] === n);
  if (!same) {
    const focused = tray.contains(document.activeElement) ? document.activeElement.dataset.key : null;
    tray.replaceChildren(...list);
    if (focused) list.find(n => n.dataset.key === focused)?.focus({preventScroll: true});
  }
  syncSelection();
}

function syncSelection() {
  const active = snapshot.find(x => x.key === selected);
  el('tray').querySelectorAll('button').forEach(b => b.setAttribute('aria-pressed', String(b.dataset.key === active?.key)));
  show('picture', active || snapshot.at(-1), 'No saved picture yet');
}

function renderDesk(render, rStage, review) {
  const running = render.active === true;
  const idle = !running;
  el('nodeRender').classList.toggle('hot', running);
  el('renderimage').classList.toggle('on', running);
  const quote = typeof render.artwork_key === 'string' ? render.artwork_key : typeof render.shot === 'string' ? render.shot : '';
  const over = quote ? snapshot.find(x => x.key === quote) : null;
  show('renderart', over, running ? 'No source artwork reported for this shot' :
    finishStates.test(rStage) || finishStates.test(review.status) ? 'Render finished' : 'Waiting for the renderer');
  const known = posInt(render.done) && posInt(render.total) && render.total > 0 && render.done <= render.total;
  const progress = el('progress');
  // Never derive progress from artwork counts or clock time. With no telemetry a running job is indeterminate.
  progress.hidden = idle && !known;
  if (known) { progress.max = render.total; progress.value = render.done; }
  else { progress.max = 1; progress.removeAttribute('value'); }
  const parts = [readable(human(render.phase))];
  if (render.chapter != null && render.chapter !== '') parts.push('Chapter ' + readable(render.chapter));
  if (render.shot != null && render.shot !== '') parts.push('Shot ' + readable(render.shot));
  if (render.layout) parts.push(readable(human(render.layout)));
  if (known) parts.push(render.done + ' / ' + render.total + ' reported');
  else if (running) parts.push('Detailed progress not reported');
  put('progressText', parts.filter(Boolean).join(' · ') || 'No render progress reported.');
  put('renderstate', running ? 'Rendering' : finishStates.test(rStage) ? 'Render finished' :
    blockedStates.test(rStage) ? 'Blocked' : 'Waiting');
}

const WHO = {factory_check: 'Factory caught', factory_fix: 'Factory fixed itself', claude: 'Claude fixed', owner: 'You', operator: 'Retry'};
let timelineKey = '';
function renderTimeline(list) {
  const rows = (Array.isArray(list) ? list : []).filter(x => x && WHO[x.who] && typeof x.text === 'string' && typeof x.at === 'string');
  const key = JSON.stringify(rows);
  if (key === timelineKey) return;
  timelineKey = key;
  const ol = el('timeline');
  if (!rows.length) {
    const li = document.createElement('li'); li.className = 'tl-empty'; li.textContent = 'Nothing has happened to this video yet.';
    ol.replaceChildren(li); return;
  }
  ol.replaceChildren(...rows.map(x => {
    const li = document.createElement('li'); li.className = 't-' + x.who;
    const when = document.createElement('time'); when.dateTime = x.at.slice(0, 19);
    const d = new Date(x.at.slice(0, 19));
    when.textContent = isNaN(d) ? x.at.slice(0, 16).replace('T', ' ') :
      d.toLocaleString([], {day: 'numeric', month: 'short', hour: '2-digit', minute: '2-digit'});
    const tag = document.createElement('b'); tag.textContent = WHO[x.who];
    const text = document.createElement('span'); text.textContent = readable(x.text);
    li.append(when, tag, text);
    return li;
  }));
}

function process(job) {
  const id = job && String(job.id);
  const sameJob = hadSnapshot && id === priorJob;
  if (!sameJob) { clearFlights(); knownArt = new Map(); selected = null; savedNote = ''; savedState = ''; }
  const before = new Map(knownArt);
  snapshot = [...new Map((Array.isArray(job?.artwork) ? job.artwork : []).map(thumbnail).filter(Boolean).map(a => [a.key, a])).values()];
  const delta = sameJob && id ? snapshot.filter(a => before.get(a.key) !== a.rev + '\u001f' + a.url) : [];
  const stage = readable(job?.stage), state = readable(job?.stage_status || job?.status);
  const stageActive = activeStates.test(state);
  const name = {research: 'Research', script: 'Script and shot plan', art: 'Artwork', animate: 'Animation',
    voice: 'Narration', render: 'Render', review: 'Quality review', shorts: 'Shorts', package: 'Package',
    upload: 'Publishing'}[stage] || human(stage);
  el('currentStep').hidden = !stage;
  el('currentStep').classList.toggle('active', stageActive);
  put('currentStepName', name);
  put('currentStepState', shortStatus(state));
  put('currentStepNote', readable(job?.stage_note));
  const artActive = artStages.test(stage) && stageActive;
  const isRenderStage = renderStages.test(stage);
  const rStage = isRenderStage ? state : '';
  const render = job?.render || {}, review = job?.review || {};
  priorJob = id;
  hadSnapshot = true;
  for (const item of snapshot) knownArt.set(item.key, item.rev + '\u001f' + item.url);
  if (selected && !snapshot.some(a => a.key === selected)) selected = null;
  put('job', readable(job?.title || id) || (jobParam && token.test(jobParam) ? 'No matching job' : 'Factory idle'));
  const report = el('report');
  report.hidden = !token.test(id || '');
  if (!report.hidden) report.href = '/#/video/' + encodeURIComponent(id);
  else report.removeAttribute('href');
  put('genstate', artActive ? 'Generating' : snapshot.length ? 'Artwork saved' : 'Waiting');
  put('gentext', artActive ? 'Pictures arrive here when the generator saves them.' :
    snapshot.length ? 'Showing the latest saved picture unless you select another.' : 'Newly saved pictures appear here.');
  const total = posInt(job?.artwork_total) && job.artwork_total >= snapshot.length ? job.artwork_total : snapshot.length;
  put('saved', total === 1 ? '1 picture saved' : total + ' pictures saved');
  put('folderHint', total > snapshot.length ? 'Showing the latest ' + snapshot.length + ' saved pictures. Select one to inspect it.' :
    'Select a thumbnail to inspect it.');
  el('nodeArt').classList.toggle('hot', artActive);
  refreshThumbs(snapshot);
  renderDesk(render, rStage, review);
  renderTimeline(job?.timeline);
  renderInsights(job);
  const summary = !job ? 'No production is currently available.' :
    (readable(job.stage_note) || readable(review.message) || (render.active === true ? 'Render desk: ' + (human(render.phase) || 'processing') + '.' :
      stage ? human(stage) + ' · ' + shortStatus(state) : shortStatus(job.status)));
  if (summary !== savedState) { savedState = summary; savedNote = summary; setEvent(summary); }
  if (delta.length) {
    const changed = delta.filter(a => before.has(a.key)).length;
    savedNote = delta.length === 1 ? 'Artwork ' + delta[0].key + (changed ? ' replaced.' : ' saved to the scene folder.') :
      delta.length + ' artwork updates saved to the scene folder.';
    setEvent(savedNote);
    fly(delta.at(-1), id);
  }
}

function setConnection(text, mode) {
  put('connection', text);
  document.body.classList.toggle('disconnected', mode === 'stale');
}

function schedule(ms) {
  clearTimeout(timer);
  if (!disposed) timer = setTimeout(poll, ms);
}

async function poll() {
  if (fetching || disposed) return;
  fetching = true;
  clearTimeout(timer);
  try {
    const q = jobParam && token.test(jobParam) ? '?job=' + encodeURIComponent(jobParam) : '';
    const response = await get('/api/v2/production-floor' + q);
    if (disposed) return;
    if (response?.ok !== true || !response.data || !Object.hasOwn(response.data, 'job')) throw new Error('invalid snapshot');
    const recovered = stale;
    failures = 0;
    stale = false;
    process(response.data.job);
    if (recovered && savedNote && el('last').textContent === 'Connection lost; showing the last confirmed snapshot.') setEvent(savedNote);
    setConnection('Live data', 'ok');
    put('stamp', 'Updated ' + new Date().toLocaleTimeString([], {hour: '2-digit', minute: '2-digit', second: '2-digit'}));
    const j = response.data.job;
    schedule(document.hidden ? 15000 : j?.render?.active === true || activeStates.test(j?.stage_status || j?.status) ? 2500 : 5500);
  } catch {
    if (disposed) return;
    failures += 1;
    stale = true;
    clearFlights();
    setConnection('Reconnecting', 'stale');
    setEvent(hadSnapshot ? 'Connection lost; showing the last confirmed snapshot.' : 'No factory snapshot received yet. Retrying.');
    put('stamp', 'Data may be stale');
    schedule(Math.min(30000, 2000 * 2 ** Math.min(4, failures - 1)));
  } finally { fetching = false; }
}

function jump(id, button) {
  ['goArt', 'goRender'].forEach(b => el(b).setAttribute('aria-pressed', String(b === button)));
  const item = el(id);
  item.scrollIntoView({behavior: paused || reduce.matches ? 'auto' : 'smooth', block: 'nearest'});
  item.focus({preventScroll: true});
}

el('goArt').addEventListener('click', () => jump('nodeArt', 'goArt'));
el('goRender').addEventListener('click', () => jump('nodeRender', 'goRender'));
el('refresh').addEventListener('click', poll);
el('motion').addEventListener('click', () => {
  paused = !paused;
  document.body.classList.toggle('motion-paused', paused);
  el('motion').setAttribute('aria-pressed', String(paused));
  put('motion', paused ? 'Resume motion' : 'Pause motion');
  if (paused) clearFlights();
});
reduce.addEventListener('change', () => { if (reduce.matches) clearFlights(); });
document.addEventListener('visibilitychange', () => { if (!document.hidden) poll(); });
window.addEventListener('pagehide', () => { disposed = true; clearTimeout(timer); clearFlights(); });
window.addEventListener('pageshow', e => { if (e.persisted) { disposed = false; poll(); } });
poll();
