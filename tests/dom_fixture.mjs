import {parseHTML} from 'linkedom';
import {randomUUID} from 'node:crypto';

// Node 18 does not expose Web Crypto globally; application modules use it in browsers.
if (typeof globalThis.crypto?.randomUUID !== 'function') {
  Object.defineProperty(globalThis, 'crypto', {configurable:true, value:{randomUUID}});
}
export function dom(html='<main></main>'){
  const result=parseHTML(`<!doctype html><html><body>${html}</body></html>`);
  // LinkeDOM intentionally omits the standard select.value setter/default.
  Object.defineProperty(result.window.HTMLSelectElement.prototype,'value',{configurable:true,
    get(){return [...this.options].find(option=>option.selected||option.hasAttribute('selected'))?.value||this.options[0]?.value||'';},
    set(value){for(const option of this.options){if(option.value===String(value))option.setAttribute('selected','');else option.removeAttribute('selected');}}});
  return result;
}
