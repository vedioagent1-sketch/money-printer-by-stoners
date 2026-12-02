// One shared store. Pages subscribe to the keys they show and unsubscribe when they leave.

const state = new Map();
const listeners = new Map();

export function read(key) {
  return state.get(key);
}

export function write(key, value) {
  state.set(key, value);
  for (const fn of listeners.get(key) || []) {
    try { fn(value); } catch (err) { console.error(err); }
  }
}

/** @returns {() => void} unsubscribe */
export function subscribe(key, fn) {
  if (!listeners.has(key)) listeners.set(key, new Set());
  listeners.get(key).add(fn);
  if (state.has(key)) fn(state.get(key));
  return () => listeners.get(key)?.delete(fn);
}
