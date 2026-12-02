import {post} from '../core/api.js';
import {h} from '../core/dom.js';
import {askConfirm} from '../core/ask.js';

export function editorialPanel(detail, reload) {
  const review = detail.editorial_exception;
  if (!review || !review.script_hash) return null;
  const reason = h('textarea', {'aria-label': 'Reason for exceptional sign-off'});
  const status = h('p', {role: 'status'});
  const authorize = async () => {
    if (!reason.value.trim() || !(await askConfirm('Authorize this exact script despite the editorial findings?'))) return;
    try {
      await post('/api/v2/editorial/authorize', {job: detail.ref, authorized: true,
        review_hash: review.review_hash, script_hash: review.script_hash, reason: reason.value});
      reload();
    } catch (err) { status.textContent = err.message; }
  };
  return h('section', {class: 'panel'}, h('h2', null, 'Exceptional editorial sign-off'),
    h('p', null, 'Original AI score: ' + (review.score ?? 'unavailable') + '/100'),
    h('code', null, review.script_hash),
    ...review.findings.map(d => h('p', null, [d.severity, d.kind, d.quote, d.what, d.impact, d.fix_hint].join(' · '))),
    ...review.requests.map(r => h('p', null, typeof r === 'string' ? r : JSON.stringify(r))),
    ...review.blocked.map(r => h('p', null, r)),
    review.blocked.length ? null : h('div', null, reason, h('button', {type: 'button', onclick: authorize}, 'Authorize exception')), status);
}
