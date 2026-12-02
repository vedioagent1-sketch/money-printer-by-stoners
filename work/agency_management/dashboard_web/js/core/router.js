// Hash routes (#/overview, #/video/S20261125_1): deep links, back/forward, one page mounted at a time.
// Old anchors (#start, #pipeline ...) from launchers and bookmarks open the matching screen.

const routes = [];
let cleanup = null;
let lastRoute = '';
export const SETUP_PAGES = [/^\/start$/, /^\/live$/, /^\/repairs$/, /^\/releases$/, /^\/video\/[^/]+$/];
const OLD_ANCHORS = {command: '/overview', start: '/start', setup: '/setup', platforms: '/platforms', library: '/library',
  screening: '/library', writer: '/writer', live: '/live', pipeline: '/pipeline', coming: '/planner', special: '/orders',
  catalog: '/catalog', fixes: '/repairs', videos: '/library', tiktok: '/tiktok', analytics: '/analytics', log: '/log'};

/** @param {RegExp} pattern @param {(outlet: HTMLElement, ...params: string[]) => (void|(() => void))} render */
export function route(pattern, render, title) {
  routes.push({pattern, render, title});
}

export function go(path) {
  if (location.hash !== '#' + path) location.hash = path;
}

function resolve(outlet, onChange) {
  const raw = location.hash.slice(1);
  if (raw && !raw.startsWith('/') && !(raw in OLD_ANCHORS)) {
    // an in-page anchor such as the "Skip to content" link (#main): move the focus there, keep the current screen
    // (it used to open "Not found" and replace the page the keyboard user was on)
    const target = document.getElementById(raw);
    if (target) {
      target.focus({preventScroll: false});
      history.replaceState(null, '', lastRoute ? '#' + lastRoute : location.pathname + location.search);
      return;
    }
  }
  if (raw in OLD_ANCHORS) {                             // a link from before the redesign
    location.replace('#' + OLD_ANCHORS[raw]);
    return;
  }
  // setup mode: the setup steps, plus the pages they link to (watching the first video being made, repairing it,
  // releasing it); everything else waits until the channel is live
  if (window.__setupMode && !SETUP_PAGES.some(p => p.test(raw))) {
    location.replace('#/start');
    return;
  }
  const path = raw || '/start';
  const match = routes.map(r => [r, r.pattern.exec(path)]).find(([, m]) => m);
  if (typeof cleanup === 'function') cleanup();
  cleanup = null;
  const [r, m] = match || [routes.find(x => x.title === 'Not found'), []];
  document.title = `${r.title} · Money Printer`;
  cleanup = r.render(outlet, ...(m || []).slice(1).map(decodeURIComponent)) || null;
  lastRoute = path;
  onChange(path);
  outlet.focus({preventScroll: true});
}

export function startRouter(outlet, onChange) {
  window.addEventListener('hashchange', () => resolve(outlet, onChange));
  resolve(outlet, onChange);
}
