// Only generated, public immutable build code may enter this optional cache.
// Empty by default: run tools/build-safe-sw.mjs against the FINAL dist directory.
// Cookie-bearing requests and private/no-store responses always use the network.
const BUILD_ID = "disabled";
const BUILD_ASSETS = {};
const CACHE = 'tieract-static-safe-v2-' + BUILD_ID;
const OWN_CACHE = /^tieract-static-safe-v2-(?:disabled|[0-9a-f]{64})$/;
const HASHED_BUNDLE = /^\/assets\/[A-Za-z0-9_-]+-[A-Za-z0-9_-]{8,}\.(js|css)$/;
const BLOCKED_CACHE = /(?:^|,)\s*(?:private|no-store|no-cache)(?:\s|=|,|$)/i;

function assetFor(request) {
  if (request.method !== 'GET' || request.credentials !== 'omit') return null;
  if (['no-store', 'no-cache', 'reload'].includes(request.cache)) return null;
  const url = new URL(request.url);
  if (url.origin !== self.location.origin || request.url !== url.origin + url.pathname) return null;
  if (!HASHED_BUNDLE.test(url.pathname) || !Object.hasOwn(BUILD_ASSETS, url.pathname)) return null;
  for (const name of ['Authorization', 'Proxy-Authorization', 'Cookie', 'Range'])
    if (request.headers.has(name)) return null;
  if (BLOCKED_CACHE.test(request.headers.get('Cache-Control') || '')) return null;
  return BUILD_ASSETS[url.pathname];
}

function publicResponse(request, response, asset) {
  if (response.status !== 200 || response.type !== 'basic' || response.redirected) return false;
  if (response.url !== request.url) return false;
  const h = response.headers;
  for (const name of ['Set-Cookie', 'Set-Cookie2', 'Content-Range', 'Content-Disposition'])
    if (h.has(name)) return false;
  if ((h.get('Vary') || '').split(',').some(v => v.trim() && v.trim().toLowerCase() !== 'accept-encoding')) return false;
  if (!(asset.mime || []).includes((h.get('Content-Type') || '').split(';')[0].trim().toLowerCase())) return false;
  const control = h.get('Cache-Control') || '';
  if (BLOCKED_CACHE.test(control) || !/(?:^|,)\s*public\s*(?:,|$)/i.test(control)
      || !/(?:^|,)\s*immutable\s*(?:,|$)/i.test(control)) return false;
  const ttl = /(?:^|,)\s*max-age\s*=\s*(\d+)\s*(?:,|$)/i.exec(control);
  const date = Date.parse(h.get('Date') || '');
  const age = Number(h.get('Age') || '0');
  return ttl && Number(ttl[1]) > 0 && Number.isFinite(date) && Number.isFinite(age) && age >= 0
    && Math.max(0, Date.now() - date) / 1000 + age < Math.min(Number(ttl[1]), 31536000);
}

async function matchesBuild(response, asset) {
  // A bounded byte digest also rejects a login/error body mislabeled as JavaScript.
  if (!/^[0-9a-f]{64}$/.test(asset.sha256) || !Number.isSafeInteger(asset.bytes)
      || asset.bytes < 0 || asset.bytes > 16 * 1024 * 1024 || !globalThis.crypto?.subtle) return false;
  const reader = response.clone().body?.getReader();
  if (!reader) return false;
  const chunks = []; let length = 0;
  try {
    for (;;) {
      const {done, value} = await reader.read();
      if (done) break;
      length += value.byteLength;
      if (length > asset.bytes) { reader.cancel().catch(() => {}); return false; }
      chunks.push(value);
    }
  } finally { reader.releaseLock(); }
  if (length !== asset.bytes) return false;
  const body = new Uint8Array(length); let offset = 0;
  for (const value of chunks) { body.set(value, offset); offset += value.byteLength; }
  const digest = [...new Uint8Array(await crypto.subtle.digest('SHA-256', body))]
    .map(value => value.toString(16).padStart(2, '0')).join('');
  return digest === asset.sha256;
}

self.addEventListener('install', event => event.waitUntil(self.skipWaiting()));
self.addEventListener('activate', event => {
  event.waitUntil((async () => {
    try {
      const keys = await caches.keys();
      const disabled = BUILD_ID === 'disabled';
      await Promise.all(keys.filter(key => key === 'tieract-static-v1'
          || (OWN_CACHE.test(key) && (disabled || key !== CACHE)))
        .map(key => caches.delete(key)));
    } catch { /* An unavailable cache must not prevent the safe worker activating. */ }
    await self.clients.claim();
    if (BUILD_ID === 'disabled' && self.registration?.unregister) {
      await self.registration.unregister().catch(() => {});
    }
  })());
});

self.addEventListener('fetch', event => {
  const request = event.request, asset = assetFor(request);
  if (!asset) return;
  event.respondWith((async () => {
    let cache;
    try {
      cache = await caches.open(CACHE);
      const stored = await cache.match(request);
      if (stored && publicResponse(request, stored, asset) && await matchesBuild(stored, asset)) return stored;
      if (stored) await cache.delete(request);
    } catch { /* Storage failures must not prevent an ordinary network read. */ }
    const response = await fetch(request);
    try {
      if (cache && publicResponse(request, response, asset) && await matchesBuild(response, asset))
        await cache.put(request, response.clone());
    } catch { /* Never turn a successful read into a cache error. */ }
    return response;
  })());
});
