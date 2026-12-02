// The single refresh scheduler: one request at a time per tab, adaptive pace, backoff on errors.
//   visible + work running: activity every 3 s, state every 15 s
//   visible + idle:         both every 15 s
//   hidden tab:             every 60 s
import {get} from './api.js';
import {write, read} from './store.js';

const FAST = 3000, IDLE = 15000, HIDDEN = 60000, MAX_BACKOFF = 120000;
let timer = null;
let busy = false;
let failures = 0;
let lastState = 0;

function delay() {
  if (document.hidden) return HIDDEN;
  const active = read('active');
  const running = active && Array.isArray(active.jobs) && active.jobs.some(j => j.stage && !/done|waiting/i.test(j.stage));
  return running ? FAST : IDLE;
}

async function tick() {
  if (busy) return;
  busy = true;
  try {
    write('active', await get('/api/active'));
    if (Date.now() - lastState >= IDLE - 500 || !read('state')) {
      write('state', await get('/api/state'));
      lastState = Date.now();
    }
    failures = 0;
    write('connection', {ok: true, at: new Date()});
  } catch (err) {
    failures += 1;
    write('connection', {ok: false, at: new Date(), error: err.message});
  } finally {
    busy = false;
    schedule();
  }
}

function schedule() {
  clearTimeout(timer);
  const wait = failures ? Math.min(MAX_BACKOFF, IDLE * 2 ** (failures - 1)) : delay();
  timer = setTimeout(tick, wait);
}

/** Refresh now (after an action, or when the tab becomes visible again). */
export function refreshNow() {
  lastState = 0;
  clearTimeout(timer);
  tick();
}

export function start() {
  document.addEventListener('visibilitychange', () => { if (!document.hidden) refreshNow(); });
  tick();
}
