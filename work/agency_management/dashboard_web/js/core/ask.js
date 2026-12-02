// In-page questions instead of window.confirm / window.prompt. Some browsers (BrowserOS, automation profiles) answer
// native pop-ups by themselves without showing them - the owner then "approved" automatic posting and a 60-picture
// remake without ever seeing the question (3 Dec 2026). A <dialog> is part of the page, so a person must answer it.
import {h} from './dom.js';

function open(text, input, okLabel, danger) {
  return new Promise(resolve => {
    const field = input ? h('textarea', {rows: '3', class: 'ask-input', 'aria-label': text}) : null;
    const lines = String(text).split('\n').map(l => h('p', null, l));
    const ok = h('button', {type: 'button', class: danger ? 'danger' : 'primary'}, okLabel || 'Yes');
    const no = h('button', {type: 'button'}, 'Cancel');
    const box = h('dialog', {class: 'ask'}, h('div', {class: 'ask-body'}, ...lines, field), h('div', {class: 'actions'}, ok, no));
    const done = value => { box.close(); box.remove(); resolve(value); };
    ok.addEventListener('click', () => done(input ? field.value : true));
    no.addEventListener('click', () => done(input ? null : false));
    box.addEventListener('cancel', e => { e.preventDefault(); done(input ? null : false); });   // Esc = Cancel
    document.body.append(box);
    box.showModal();
    (field || no).focus();                       // the safe choice has the focus: Enter never approves by accident
  });
}

/** @returns {Promise<boolean>} true only when the person pressed the OK button */
export const askConfirm = (text, okLabel, danger = false) => open(text, false, okLabel, danger);

/** @returns {Promise<string|null>} the typed text, '' when left empty, null when cancelled */
export const askText = (text, okLabel) => open(text, true, okLabel || 'OK', false);
