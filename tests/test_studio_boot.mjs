import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs/promises';
import vm from 'node:vm';
import path from 'node:path';
import os from 'node:os';
import {parseHTML} from 'linkedom';
import {build} from 'vite';
import viteConfig from '../vite.config.js';

const payload = new URL('../', import.meta.url);
const source = await fs.readFile(process.env.BOOT_TEST_SOURCE || new URL('public/studio-boot.js', payload), 'utf8');
const sourceCss = await fs.readFile(process.env.BOOT_TEST_CSS || new URL('public/studio-boot.css', payload), 'utf8');
const sourceHtml = await fs.readFile(new URL('index.html', payload), 'utf8');
const main = await fs.readFile(process.env.BOOT_TEST_MAIN || new URL('src/main.js', payload), 'utf8');
const initializedStatements = main.match(/(?:document\.documentElement\.removeAttribute\('data-studio-loading'\);\s*)?window\.dispatchEvent\(new Event\('studio:(?:initialized|ready)'\)\);/)?.[0];
assert.ok(initializedStatements, 'execute the actual main.js boot statements, not a synthetic ready helper');
const loading = '<div id="workspace-loading" role="status"><p id="workspace-loading-message">正在加载工作台…</p><button id="workspace-loading-retry" hidden>重新加载</button></div>';

function listeners() {
  const records = [];
  return {
    records,
    addEventListener(type, fn, options) { records.push({type, fn, capture: options === true || !!options?.capture, once: !!options?.once}); },
    removeEventListener(type, fn, options) {
      const capture = options === true || !!options?.capture;
      const i = records.findIndex(row => row.type === type && row.fn === fn && row.capture === capture);
      if (i >= 0) records.splice(i, 1);
    },
    emit(type, target, {captureOnly = false, detail = {}} = {}) {
      for (const row of [...records]) {
        if (row.type !== type || (captureOnly && !row.capture)) continue;
        if (row.once) records.splice(records.indexOf(row), 1);
        row.fn({type, target, bubbles: !captureOnly, ...detail});
      }
    },
  };
}

function fixture({early = false, html} = {}) {
  const {document, Event} = parseHTML(html || `<!doctype html><html data-studio-loading><head><script type="module" src="/assets/index-production.js"></script><link rel="stylesheet" href="/ui/radix.css"><link rel="stylesheet" href="/assets/index-production.css"></head><body>${early ? '' : loading}</body></html>`);
  for (const style of document.querySelectorAll('link[rel="stylesheet"]')) {
    Object.defineProperty(style, 'sheet', {get() { throw new Error('Readiness must use load/error events, not a clone DOM sheet property.'); }});
  }
  const docEvents = listeners(), winEvents = listeners();
  // LinkeDOM does not implement capture for non-bubbling resource errors.
  // This event fixture delivers ancestor capture only when capture:true is registered;
  // all target matching, nodes, attributes and UI assertions use its actual DOM.
  document.addEventListener = docEvents.addEventListener.bind(docEvents);
  document.removeEventListener = docEvents.removeEventListener.bind(docEvents);
  let clock = 0, serial = 0, reloads = 0, readyCount = 0;
  const timers = new Map();
  const window = {
    addEventListener: winEvents.addEventListener.bind(winEvents),
    removeEventListener: winEvents.removeEventListener.bind(winEvents),
    dispatchEvent(event) { if (event.type === 'studio:ready') readyCount++; winEvents.emit(event.type, window); },
    matchMedia(media) { return {matches: media !== 'print'}; },
    setTimeout(fn, delay) { const id = ++serial; timers.set(id, {at: clock + delay, fn}); return id; },
    clearTimeout(id) { timers.delete(id); },
    location: {reload() { reloads++; }},
  };
  const scope = vm.createContext({document, window, Event, fetch() { throw new Error('Boot must not request resources or business APIs.'); }});
  vm.runInContext(source, scope, {filename: 'studio-boot.js'});
  const q = selector => document.querySelector(selector);
  return {
    document, q, timers, docEvents, winEvents,
    get reloads() { return reloads; },
    get readyCount() { return readyCount; },
    get masked() { return document.documentElement.hasAttribute('data-studio-loading'); },
    get message() { return q('#workspace-loading-message')?.textContent; },
    get retry() { return q('#workspace-loading-retry'); },
    error(node) { docEvents.emit('error', node, {captureOnly: true}); },
    executionError(error = new Error('private-fixture-value')) {
      winEvents.emit('error', window, {detail: {error, message: error.message}});
    },
    rejection(reason = new Error('private-fixture-value')) {
      winEvents.emit('unhandledrejection', window, {detail: {reason}});
    },
    // VM evaluates real JS; report its uncaught exception using the browser's
    // window ErrorEvent contract. No browser or backend is started by this fixture.
    execute(code, globals = {}) {
      Object.assign(scope, globals);
      try { vm.runInContext(code, scope); return null; }
      catch (error) {
        winEvents.emit('error', window, {detail: {error, message: error.message}});
        return error;
      }
    },
    initialize() { vm.runInContext(initializedStatements, scope, {filename: 'actual-main-boot-statements.js'}); },
    load(node) { docEvents.emit('load', node, {captureOnly: true}); },
    loadStyles() { for (const node of document.head.querySelectorAll('link[rel="stylesheet"]')) docEvents.emit('load', node, {captureOnly: true}); },
    mount() { document.body.innerHTML = loading; docEvents.emit('readystatechange', document); },
    clickRetry() { docEvents.emit('click', q('#workspace-loading-retry')); },
    advance(ms) {
      clock += ms;
      for (const [id, row] of [...timers]) if (row.at <= clock) { timers.delete(id); row.fn(); }
    },
  };
}

test('production module without workspace-entry ID reports its non-bubbling resource error', () => {
  const f = fixture();
  assert.equal(f.q('#workspace-entry'), null);
  f.error(f.q('script[type="module"]'));
  assert.match(f.message, /脚本资源加载失败/);
  assert.equal(f.retry.hidden, false);
  assert.equal(f.reloads, 0);
});

test('uncaught initialization exception becomes failure, not indefinite slow loading', () => {
  const f = fixture();
  f.loadStyles();
  const error = f.execute("document.querySelector('#missing-startup-node').addEventListener('click', () => {});");
  assert.equal(error?.name, 'TypeError');
  const immediateMessage = f.message;
  f.advance(25000);
  assert.match(f.message, /初始化失败/);
  assert.match(immediateMessage, /初始化失败/, 'report the exception immediately, not only after the deadline');
  assert.doesNotMatch(f.message, /资源加载失败|TypeError|missing-startup/);
  assert.equal(f.masked, true);
  assert.equal(f.retry.hidden, false);
  f.advance(25000);
  assert.match(f.message, /初始化失败/);
  assert.doesNotMatch(f.message, /仍在等待/);
  f.initialize();
  assert.equal(f.readyCount, 0, 'later initialized cannot erase a recorded startup exception');
  assert.equal(f.reloads, 0);
  f.clickRetry();
  assert.equal(f.reloads, 1, 'only explicit reload retries');
});

test('startup promise rejection survives body parsing without exposing its reason', () => {
  const f = fixture({early: true});
  f.rejection(new Error('private-fixture-value /api/config?key=do-not-display'));
  f.mount();
  assert.match(f.message, /初始化失败/);
  assert.doesNotMatch(f.message, /private-fixture|\/api|key=/);
  f.loadStyles(); f.initialize();
  assert.equal(f.readyCount, 0);
  assert.equal(f.masked, true);
});

function runMainTail(f, failAt) {
  const sequence = [];
  const mark = name => () => {
    sequence.push({name, ready: f.readyCount});
    if (failAt === name) throw new TypeError('private-fixture-value');
  };
  const start = main.indexOf('\ninstallRobotWorkflow(');
  assert.ok(start > 0, 'exercise the actual final startup sequence, without extracting only its ready statement');
  const error = f.execute(main.slice(start), {
    installRobotWorkflow: mark('robotWorkflow'),
    initWorkspaceSession: mark('workspaceSession'),
    initLayout: mark('layout'),
    initCameraGestures: mark('cameraGestures'),
    $() {}, toast() {},
    initSimulators: mark('simulators'),
    initLoadingProgress: mark('loadingProgress'),
    statePoller: {start: mark('poller'), stop() {}},
    frame: {addEventListener: mark('frameListener')},
    simulationRequest() {}, cancelSimulationWait() {},
  });
  return {error, sequence};
}

test('failure in the real final initSimulators call cannot announce ready first', () => {
  const f = fixture(); f.loadStyles();
  const {error} = runMainTail(f, 'simulators');
  assert.equal(error?.name, 'TypeError');
  assert.equal(f.readyCount, 0);
  assert.equal(f.masked, true);
  assert.match(f.message, /初始化失败/);
});

test('ready follows the whole synchronous main setup, without waiting for simulator requests', () => {
  const f = fixture(); f.loadStyles();
  const {error, sequence} = runMainTail(f);
  assert.equal(error, null);
  assert.ok(sequence.some(row => row.name === 'poller'));
  assert.ok(sequence.every(row => row.ready === 0), 'no setup runs after the ready notification');
  assert.equal(f.readyCount, 1);
  assert.equal(f.masked, false);
});

test('background errors after script initialization do not mislabel pending CSS or revive a ready mask', () => {
  const f = fixture(); f.initialize();
  f.executionError(); f.rejection(); f.advance(25000);
  assert.match(f.message, /样式加载较慢/);
  assert.doesNotMatch(f.message, /初始化失败/);
  f.loadStyles();
  f.executionError(); f.rejection();
  assert.equal(f.message, '');
  assert.equal(f.masked, false);
  assert.equal(f.winEvents.records.length, 0);
});

test('actual script or stylesheet resource errors retain their separate classification', () => {
  for (const selector of ['script[type="module"]', 'link']) {
    const f = fixture();
    f.error(f.q(selector)); f.executionError(); f.rejection();
    assert.match(f.message, /资源加载失败/);
    assert.doesNotMatch(f.message, /private-fixture/);
    assert.equal(f.readyCount, 0);
  }
});

test('real stylesheet error is reported without exposing its URL or query', () => {
  const f = fixture();
  f.q('link').href = '/ui/radix.css?private-fixture-value=do-not-display';
  f.error(f.q('link'));
  assert.match(f.message, /样式资源加载失败/);
  assert.doesNotMatch(f.message, /private-fixture|radix\.css|http/);
  assert.equal(f.retry.hidden, false);
});

test('25 seconds alone means still waiting; later ready clears UI and all boot listeners', () => {
  const f = fixture();
  f.advance(24999); assert.equal(f.retry.hidden, true);
  f.advance(1);
  assert.match(f.message, /加载较慢.*仍在等待/);
  assert.doesNotMatch(f.message, /失败|错误/);
  assert.equal(f.retry.hidden, false);
  assert.equal(f.document.documentElement.hasAttribute('data-studio-loading'), true);
  assert.equal(f.reloads, 0);
  f.initialize();
  assert.equal(f.masked, true, 'JS initialization alone cannot reveal an unstyled page');
  assert.equal(f.readyCount, 0);
  f.loadStyles();
  assert.equal(f.retry.hidden, true);
  assert.equal(f.message, '');
  assert.equal(f.document.documentElement.hasAttribute('data-studio-loading'), false);
  assert.equal(f.timers.size, 0);
  assert.equal(f.docEvents.records.length, 0);
  assert.equal(f.winEvents.records.length, 0);
  f.error(f.q('link')); f.advance(60000);
  assert.equal(f.message, '');
  assert.equal(f.reloads, 0);
  assert.equal(f.readyCount, 1);
});

test('normal ready before the deadline cannot later become a failure', () => {
  const f = fixture();
  f.loadStyles(); f.initialize(); f.advance(25000);
  assert.equal(f.message, '');
  assert.equal(f.retry.hidden, true);
  assert.equal(f.reloads, 0);
  assert.equal(f.readyCount, 1);
});

test('CSS error before the real main initialization keeps error, mask and manual reload', () => {
  const f = fixture();
  const styles = f.document.head.querySelectorAll('link');
  f.load(styles[0]); f.error(styles[1]);
  const reason = f.message;
  f.initialize();
  assert.equal(f.masked, true);
  assert.equal(f.message, reason);
  assert.match(reason, /样式资源加载失败/);
  assert.equal(f.retry.hidden, false);
  assert.equal(f.readyCount, 0);
  f.advance(60000);
  assert.equal(f.message, reason);
  assert.equal(f.reloads, 0);
  f.clickRetry(); assert.equal(f.reloads, 1);
});

test('both required CSS load events are necessary when script initialization arrives first', () => {
  const f = fixture();
  f.initialize();
  assert.equal(f.masked, true);
  const styles = f.document.head.querySelectorAll('link');
  f.load(styles[0]);
  assert.equal(f.masked, true);
  assert.equal(f.readyCount, 0);
  f.advance(25000);
  assert.match(f.message, /样式加载较慢.*仍在等待/);
  assert.doesNotMatch(f.message, /失败/);
  f.load(styles[1]);
  assert.equal(f.masked, false);
  assert.equal(f.readyCount, 1);
  assert.equal(f.retry.hidden, true);
});

test('stylesheet error after initialization remains observable and prevents final ready', () => {
  const f = fixture();
  f.initialize(); f.error(f.q('link'));
  assert.equal(f.masked, true);
  assert.match(f.message, /样式资源加载失败/);
  assert.equal(f.readyCount, 0);
  assert.equal(f.retry.hidden, false);
});

test('early cached CSS events do not release the mask until script initialization', () => {
  const f = fixture({early: true});
  f.loadStyles();
  assert.equal(f.masked, true);
  assert.equal(f.readyCount, 0);
  f.mount(); f.initialize();
  assert.equal(f.masked, false);
  assert.equal(f.readyCount, 1);
  f.loadStyles(); f.initialize();
  assert.equal(f.readyCount, 1, 'completion is emitted only once');
});

test('disabled, alternate and print-only styles are not required for the screen', () => {
  const f = fixture();
  for (const attribute of ['disabled', 'alternate', 'print']) {
    const node = f.document.createElement('link');
    node.rel = attribute === 'alternate' ? 'alternate stylesheet' : 'stylesheet';
    node.href = '/optional.css';
    if (attribute === 'disabled') node.setAttribute('disabled', '');
    if (attribute === 'print') { node.media = 'print'; node.setAttribute('media', 'print'); }
    f.document.head.append(node); f.error(node);
  }
  for (const node of [...f.document.head.querySelectorAll('link')].slice(0, 2)) f.load(node);
  f.initialize();
  assert.equal(f.masked, false);
  assert.equal(f.readyCount, 1);
});

test('actual resource failure remains failure at the slow-loading deadline', () => {
  const f = fixture();
  f.error(f.q('link')); const message = f.message;
  f.advance(25000);
  assert.equal(f.message, message);
  assert.equal(f.reloads, 0);
});

test('an actual error after a slow deadline replaces the waiting message', () => {
  const f = fixture();
  f.advance(25000); f.error(f.q('script[type="module"]'));
  assert.match(f.message, /脚本资源加载失败/);
});

test('early head error survives until body parsing; retry works without DOMContentLoaded', () => {
  const f = fixture({early: true});
  f.error(f.q('link'));
  f.mount();
  assert.match(f.message, /样式资源加载失败/);
  f.advance(25000);
  assert.equal(f.reloads, 0);
  f.clickRetry();
  assert.equal(f.reloads, 1, 'only a manual retry invokes reload');
});

test('image/resource-independent errors do not falsely classify the workspace boot', () => {
  const f = fixture();
  const image = f.document.createElement('img'); image.src = '/docs/config.png';
  f.document.body.append(image);
  f.error(image); f.error(f.document); f.error({});
  assert.equal(f.retry.hidden, true);
  f.advance(25000);
  assert.match(f.message, /仍在等待/);
  assert.doesNotMatch(f.message, /失败/);
});

test('source bootstrap is before every stylesheet/module and retains original ready contract', () => {
  const {document} = parseHTML(sourceHtml);
  const resources = [...document.querySelectorAll('script[src],link[rel~="stylesheet"]')];
  assert.equal(resources[0].getAttribute('src'), '/studio-boot.js');
  assert.equal(resources[0].hasAttribute('defer'), false);
  assert.equal(resources[0].hasAttribute('async'), false);
  assert.equal(document.querySelectorAll('script[src="/studio-boot.js"]').length, 1);
  assert.ok(document.querySelector('#workspace-loading-retry'));
  assert.ok(document.querySelector('script[type="module"][src="/src/main.js"]'));
  assert.match(initializedStatements, /studio:initialized/);
  assert.doesNotMatch(main, /removeAttribute\('data-studio-loading'\)|new Event\('studio:ready'\)/,
    'main.js cannot bypass the stylesheet gate');
});

test('Vite production output keeps the early bootstrap and ID-free module/CSS error contract', async t => {
  const dir = process.env.STUDIO_BOOT_TEST_OUTPUT || await fs.mkdtemp(path.join(os.tmpdir(), 'tieract-boot-test-'));
  if (!process.env.STUDIO_BOOT_TEST_OUTPUT) t.after(() => fs.rm(dir, {recursive: true, force: true}));
  await fs.mkdir(path.join(dir, 'src'), {recursive: true});
  await fs.mkdir(path.join(dir, 'public/ui'), {recursive: true});
  await fs.writeFile(path.join(dir, 'index.html'), sourceHtml);
  await fs.writeFile(path.join(dir, 'src/main.js'), "import './style.css';" + initializedStatements + '\n');
  await fs.writeFile(path.join(dir, 'src/style.css'), 'body{margin:0}\n');
  await fs.writeFile(path.join(dir, 'src/product_surface.js'), 'export {};\n');
  await fs.writeFile(path.join(dir, 'public/ui/radix.css'), ':root{--slate-2:#f8f9fa}\n');
  await fs.writeFile(path.join(dir, 'public/studio-boot.js'), source);
  await fs.writeFile(path.join(dir, 'public/studio-boot.css'), sourceCss);
  await build({...viteConfig, root: dir, configFile: false, logLevel: 'silent', build: {outDir: 'dist'}});
  const html = await fs.readFile(path.join(dir, 'dist/index.html'), 'utf8');
  const f = fixture({html});
  const resources = [...f.document.querySelectorAll('script[src],link[rel~="stylesheet"]')];
  const bootPath = resources[0].getAttribute('src');
  assert.match(bootPath, /^\/assets\/studio-boot-[\w-]+\.js$/, 'production bootstrap is versioned with the build');
  const emittedBoot = await fs.readFile(path.join(dir, 'dist', bootPath.slice(1)), 'utf8');
  assert.equal(emittedBoot, source, 'the HTML must reference the exact tested bootstrap');
  assert.equal(resources[0].hasAttribute('type'), false, 'the early error listener cannot become a deferred module');
  const bootCssNode = f.q('link[rel="stylesheet"][href^="/assets/studio-boot-"]');
  assert.ok(bootCssNode, 'production bootstrap stylesheet is versioned with the build');
  const bootCssPath = bootCssNode.getAttribute('href');
  assert.match(bootCssPath, /^\/assets\/studio-boot-[\w-]+\.css$/);
  const emittedBootCss = await fs.readFile(path.join(dir, 'dist', bootCssPath.slice(1)), 'utf8');
  assert.equal(emittedBootCss, sourceCss, 'the HTML must reference the exact tested bootstrap stylesheet');

  const module = f.q('script[type="module"]');
  assert.equal(module.id, '', 'this is the real Vite ID removal that caused the original bug');
  f.error(module);
  assert.match(f.message, /脚本资源加载失败/);
  const g = fixture({html});
  g.error(g.q('link[rel="stylesheet"][href^="/assets/"]'));
  assert.match(g.message, /样式资源加载失败/);
  g.initialize();
  assert.equal(g.masked, true);
  assert.equal(g.readyCount, 0);
  const h = fixture({html});
  assert.equal(h.document.head.querySelectorAll('link[rel="stylesheet"]').length, 3);
  h.loadStyles(); h.initialize();
  assert.equal(h.masked, false);
  assert.equal(h.readyCount, 1);
});

test('boot mask stays opaque and legible before external theme CSS arrives',()=>{
 assert.doesNotMatch(sourceHtml,/<style\b/i,'index.html must not contain inline <style> tags');
 const css=sourceCss;
 assert.match(css,/background:var\(--slate-2,#f8f9fa\)/);
 assert.match(css,/color:var\(--slate-12,#1c2024\)/);
 assert.match(css,/font-size:var\(--font-title,28px\)/);
 assert.match(css,/html\[data-studio-loading\] body > :not\(#workspace-loading\)\s*\{ visibility:hidden!important;/);
 assert.doesNotMatch(css,/var\(--[\w-]+\)/,'critical mask tokens all have local fallbacks');
 assert.match(css,/html\[data-studio-loading\] #workspace-loading/,'mask visibility remains conditional on readiness');
});
