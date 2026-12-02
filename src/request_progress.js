// A single presentation-level activity bar for user-visible waits. It never
// changes request ordering, retries, or background state polling.
import './request_progress.css';

const BACKGROUND_GETS = [
  /^\/api\/presence$/,
  /^\/api\/stream$/,
  /^\/api\/frame\.jpg$/,
  /^\/api\/runs\/[^/]+\/rounds$/,
  /^\/api\/runs\/[^/]+\/artifact\/observations\/manifest\.jsonl$/,
  /^\/api\/lab\/records\/jobs\/[^/]+$/,
  /^\/api\/lab\/records\/jobs\/[^/]+\/attempts\//,
  /^\/api\/lab\/runs\/[^/]+\/usage$/,
  /^\/api\/lab\/runs\/[^/]+\/interactions$/,
];
const STATIC_PREFIXES = ['/assets/', '/models/', '/ui/', '/brand/'];
const nativeFetch = globalThis.fetch?.bind(globalThis);
let active = 0;
let showTimer = null;
let hideTimer = null;
let visible = false;
let bar = null;

function mount() {
  if (bar || typeof document === 'undefined') return;
  bar = document.createElement('div');
  bar.id = 'request-progress';
  bar.className = 'request-progress';
  bar.setAttribute('role', 'progressbar');
  bar.setAttribute('aria-label', '正在加载');
  bar.setAttribute('aria-valuetext', '正在加载');
  bar.dataset.active = 'false';
  bar.innerHTML = '<span></span>';
  document.body.append(bar);
}

function show() {
  mount();
  if (!bar) return;
  visible = true;
  bar.dataset.active = 'true';
}

function scheduleShow() {
  if (visible || showTimer !== null) return;
  showTimer = setTimeout(() => {
    showTimer = null;
    if (active > 0) show();
  }, 280);
}

function finish() {
  active = Math.max(0, active - 1);
  if (active !== 0) return;
  if (showTimer !== null) {
    clearTimeout(showTimer);
    showTimer = null;
  }
  if (hideTimer !== null) clearTimeout(hideTimer);
  hideTimer = setTimeout(() => {
    hideTimer = null;
    if (active !== 0 || !bar) return;
    visible = false;
    bar.dataset.active = 'false';
  }, 180);
}

function tracked(input, init) {
  if (!nativeFetch || typeof location === 'undefined') return false;
  const method = String(init?.method || input?.method || 'GET').toUpperCase();
  if (!['GET', 'HEAD', 'POST', 'PUT', 'PATCH', 'DELETE'].includes(method)) return false;
  let target;
  try {
    target = new URL(typeof input === 'string' ? input : input.url, location.origin);
  } catch {
    return false;
  }
  if (target.origin !== location.origin) return false;
  if (target.pathname === '/api/presence') return false;
  if (STATIC_PREFIXES.some(prefix => target.pathname.startsWith(prefix))) return false;
  if (method === 'GET' || method === 'HEAD') {
    if (target.pathname === '/api/state' && document.body?.dataset.ready === 'true') return false;
    if (BACKGROUND_GETS.some(pattern => pattern.test(target.pathname))) return false;
  }
  return true;
}

if (nativeFetch) {
  globalThis.fetch = function trackedFetch(input, init = {}) {
    if (!tracked(input, init)) return nativeFetch(input, init);
    active += 1;
    scheduleShow();
    try {
      return Promise.resolve(nativeFetch(input, init)).finally(finish);
    } catch (error) {
      finish();
      throw error;
    }
  };
}

export function registerStaticCache() {
  // Static hashed assets rely on immutable HTTP caching; clean up legacy service
  // workers and caches instead of registering a new worker on fresh browsers.
  if (typeof navigator !== 'undefined' && 'serviceWorker' in navigator && navigator.serviceWorker?.getRegistrations) {
    navigator.serviceWorker.getRegistrations().then(registrations => {
      for (const reg of registrations) {
        const script = reg.active?.scriptURL || reg.installing?.scriptURL || reg.waiting?.scriptURL || '';
        if (script.endsWith('/sw.js')) reg.unregister().catch(() => {});
      }
    }).catch(() => {});
  }
  if (typeof globalThis.caches?.keys === 'function') {
    globalThis.caches.keys().then(keys => Promise.all(
      keys.filter(key => key === 'tieract-static-v1' || /^tieract-static-safe-v2-/.test(key))
        .map(key => globalThis.caches.delete(key))
    )).catch(() => {});
  }
}
