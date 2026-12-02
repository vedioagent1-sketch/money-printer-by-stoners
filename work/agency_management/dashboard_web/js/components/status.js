// Section and stage statuses with their original meaning: a warning is not a failure, a hold is not a retry,
// a wait is not a crash. Text and a shape, never colour alone.
import {h} from '../core/dom.js';

const LABEL = {passed: 'passed', warning: 'warning', failed: 'failed', not_applicable: 'not applicable',
  done: 'done', running: 'running', pending: 'pending', waiting: 'waiting', skipped: 'skipped', hold: 'held',
  error: 'error', wait: 'waiting'};
const MARK = {passed: '✓', done: '✓', warning: '!', failed: '✕', error: '✕', hold: '⏸', waiting: '…', wait: '…',
  running: '▶', pending: '○', skipped: '–', not_applicable: '–'};

export function chip(status, text) {
  const s = String(status || 'pending');
  return h('span', {class: `chip chip-${s.replace(/[^a-z_]/g, '')}`},
    h('span', {'aria-hidden': 'true'}, MARK[s] || '•'), ' ', text ?? (LABEL[s] || s));
}

/** One chip per section result from /api/sections or pipeline rows. */
export function sectionChips(sections) {
  return h('ul', {class: 'chips', 'aria-label': 'Section checks'},
    (sections || []).map(s => h('li', null, chip(s.status, `${s.section}: ${LABEL[s.status] || s.status}`))));
}
