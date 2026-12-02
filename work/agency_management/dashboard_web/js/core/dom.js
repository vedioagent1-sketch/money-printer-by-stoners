// Safe DOM building: every piece of data becomes text or a validated property, never markup.
// h('a', {href: '#/video/S1', class: 'link'}, 'text', childNode) -> HTMLElement

const URL_ATTRS = new Set(['href', 'src', 'poster']);

/** @param {string} value @returns {string} a same-origin path, a #route or an https URL; otherwise '#' */
export function safeUrl(value) {
  const s = String(value ?? '');
  if (s.startsWith('#')) return s;
  try {
    if (s.startsWith('/') && !s.startsWith('//')) {
      const resolved = new URL(s, location.origin);
      return resolved.origin === location.origin ? s : '#';
    }
    const u = new URL(s);
    if (u.protocol === 'https:') return u.href;
  } catch { /* not a URL */ }
  return '#';
}

/**
 * @param {string} tag
 * @param {Record<string, any>|null} [attrs]
 * @param {...(Node|string|number|null|undefined|false|Array<any>)} children
 * @returns {HTMLElement}
 */
export function h(tag, attrs, ...children) {
  const el = document.createElement(tag);
  for (const [key, value] of Object.entries(attrs || {})) {
    if (value === undefined || value === null || value === false) continue;
    if (key.startsWith('on') && typeof value === 'function') {
      el.addEventListener(key.slice(2).toLowerCase(), value);
    } else if (key === 'class') {
      el.className = String(value);
    } else if (key === 'dataset') {
      for (const [k, v] of Object.entries(value)) el.dataset[k] = String(v);
    } else if (URL_ATTRS.has(key)) {
      el.setAttribute(key, safeUrl(value));
    } else if (value === true) {
      el.setAttribute(key, '');
    } else {
      el.setAttribute(key, String(value));
    }
  }
  append(el, children);
  return el;
}

function append(el, children) {
  for (const child of children.flat(Infinity)) {
    if (child === null || child === undefined || child === false) continue;
    el.append(child instanceof Node ? child : document.createTextNode(String(child)));
  }
}

/** Replace all children of a node. */
export function mount(target, ...children) {
  target.replaceChildren();
  append(target, children);
  return target;
}

/** Announce a significant change to screen readers (one shared live region). */
export function announce(text) {
  const region = document.getElementById('announcer');
  if (region) region.textContent = String(text);
}
