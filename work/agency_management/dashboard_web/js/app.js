// Bootstrap: theme, navigation, router, refresh scheduler, connection state and the emergency stop button.
import {get, post, logout} from './core/api.js';
import {h, mount, announce} from './core/dom.js';
import {askConfirm, askText} from './core/ask.js';
import {route, startRouter} from './core/router.js';
import {start, refreshNow} from './core/refresh.js';
import {subscribe} from './core/store.js';
import {apply, current} from './core/theme.js';
import {timeOf} from './core/format.js';
import {overview} from './pages/overview.js';
import {pipeline} from './pages/pipeline.js';
import {video} from './pages/video.js';
import {notFound} from './pages/notfound.js';
import {releases} from './pages/releases.js';
import {quality, repairsPage} from './pages/quality.js';
import {capabilitiesPage} from './pages/capabilities.js';
import {enginePage, auditPage} from './pages/engine.js';
import {livePage, writerPage} from './pages/work.js';
import {ordersPage} from './pages/orders.js';
import {plannerPage, libraryPage, analyticsPage, activityPage} from './pages/insights.js';
import {catalogPage} from './pages/catalog.js';
import {platformsPage} from './pages/platforms.js';
import {tiktokPage} from './pages/tiktok.js';
import {startPage} from './pages/start.js';
import {setupPage} from './pages/setup.js';
import {assistantPage} from './pages/assistant.js';

apply();

const NAV = [
  ['Command', [['#/start', 'My channel'], ['#/overview', 'Overview'], ['#/live', 'Live work'], ['#/pipeline', 'Production pipeline'], ['#/library', 'Video library'], ['#/assistant', 'Assistant']]],
  ['Create', [['#/setup', 'Setup'], ['#/writer', 'Writing studio'], ['#/orders', 'Special orders'], ['#/catalog', 'Production catalog'], ['#/planner', 'Content planner']]],
  ['Quality and release', [['#/quality', 'Quality control'], ['#/repairs', 'Repair center'], ['#/releases', 'Release center'], ['#/platforms', 'Platform settings'], ['#/tiktok', 'TikTok']]],
  ['Management', [['#/analytics', 'Analytics'], ['#/capabilities', 'Capabilities & hardware'], ['#/engine', 'Engine & settings'], ['#/log', 'Activity log'], ['#/audit', 'Audit log']]],
];

route(/^\/overview$/, overview, 'Overview');
route(/^\/live$/, livePage, 'Live work');
route(/^\/pipeline$/, pipeline, 'Production pipeline');
route(/^\/library$/, libraryPage, 'Video library');
route(/^\/video\/([A-Za-z0-9_-]+)$/, video, 'Video');
route(/^\/assistant$/, assistantPage, 'Assistant');
route(/^\/start$/, startPage, 'My channel');
route(/^\/setup$/, setupPage, 'Setup');
route(/^\/writer$/, writerPage, 'Writing studio');
route(/^\/orders$/, ordersPage, 'Special orders');
route(/^\/catalog$/, catalogPage, 'Production catalog');
route(/^\/planner$/, plannerPage, 'Content planner');
route(/^\/releases$/, releases, 'Release center');
route(/^\/quality$/, quality, 'Quality control');
route(/^\/repairs$/, repairsPage, 'Repair center');
route(/^\/platforms$/, platformsPage, 'Platform settings');
route(/^\/tiktok$/, tiktokPage, 'TikTok');
route(/^\/analytics$/, analyticsPage, 'Analytics');
route(/^\/capabilities$/, capabilitiesPage, 'Capabilities & hardware');
route(/^\/engine$/, enginePage, 'Engine & settings');
route(/^\/log$/, activityPage, 'Activity log');
route(/^\/audit$/, auditPage, 'Audit log');
route(/^.*$/, notFound, 'Not found');

// Setup mode (owner, 2 Dec 2026): until the channel is live, the dashboard shows ONLY the setup steps - no menu, no
// other pages. Going live reloads the page into the full dashboard.
let setupMode = false;
try {
  const q = await get('/api/onboarding/quick');
  setupMode = !(q && q.live && q.live.on);
} catch { setupMode = false; }                    // the check failed: never lock the owner out of the dashboard
document.body.classList.toggle('setup-mode', setupMode);
window.__setupMode = setupMode;

const nav = document.getElementById('nav');
if (!setupMode) {
  mount(nav, NAV.map(([group, links]) => h('div', {class: 'nav-group'}, h('h2', null, group),
    h('ul', null, links.map(([href, text]) => h('li', null, h('a', {href}, text)))))));
}

// setup mode has no menu: a page opened from the setup steps gets a way back
const back = h('a', {href: '#/start', class: 'setup-back', hidden: true}, '← Back to My channel');
if (setupMode) nav.parentNode.insertBefore(back, nav);
startRouter(document.getElementById('main'), path => {
  back.hidden = !setupMode || path === '/start';
  for (const a of nav.querySelectorAll('a')) {
    const here = a.getAttribute('href') === '#' + path || (path.startsWith('/video/') && a.getAttribute('href') === '#/pipeline');
    if (here) a.setAttribute('aria-current', 'page'); else a.removeAttribute('aria-current');
  }
});

// theme picker
const theme = document.getElementById('theme');
theme.value = current();
theme.addEventListener('change', () => apply(theme.value));
document.getElementById('logout').addEventListener('click', () => logout());

// connection and freshness
const conn = document.getElementById('conn');
subscribe('connection', c => {
  conn.textContent = c.ok ? `Updated ${timeOf(c.at)}` : `Not connected – retrying (${c.error})`;
  conn.className = c.ok ? 'muted small' : 'warn small';
  document.body.classList.toggle('stale', !c.ok);
});

// emergency stop: always visible, reflects the server's real state
const stopBtn = document.getElementById('stop');
let stopped = null;
async function loadStop() {
  try { stopped = (await get('/api/platforms')).stopped; } catch { stopped = null; }
  stopBtn.textContent = stopped ? '▶ Resume publishing' : '⛔ Stop all publishing';
  stopBtn.classList.toggle('danger', !stopped);
  document.getElementById('stopped').hidden = !stopped;
  document.getElementById('stopped-reason').textContent = stopped && stopped.reason ? `: ${stopped.reason}` : '';
}
stopBtn.addEventListener('click', async () => {
  const stop = !stopped;
  const reason = stop ? await askText('Stop ALL publishing now? Why (optional)', 'Stop all publishing') : '';
  if (stop && reason === null) return;
  stopBtn.disabled = true;
  try {
    const res = await post('/api/publishing', {stop, reason});
    announce(res.msg || (stop ? 'Publishing stopped' : 'Publishing resumed'));
  } catch (err) {
    announce(err.message);
    askConfirm(err.message, 'OK');
  } finally {
    stopBtn.disabled = false;
    loadStop();
    refreshNow();
  }
});
loadStop();
start();
