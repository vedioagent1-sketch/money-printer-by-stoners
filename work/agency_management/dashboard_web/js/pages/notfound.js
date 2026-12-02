import {h, mount} from '../core/dom.js';

export function notFound(outlet) {
  mount(outlet, h('h1', null, 'Not found'), h('p', null, 'This page does not exist. ', h('a', {href: '#/overview'}, 'Back to the overview'), '.'));
}
