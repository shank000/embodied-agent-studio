import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs/promises';
import vm from 'node:vm';
import {parseHTML} from 'linkedom';
import {productText} from '../web/login/product-copy.js';

const root = new URL('../', import.meta.url);
const readText = rel => fs.readFile(new URL(rel, root), 'utf8');

test('index.html has zero inline <style> tags and links public/studio-boot.css right after studio-boot.js', async () => {
  const html = await readText('index.html');
  const css = await readText('public/studio-boot.css');
  assert.doesNotMatch(html, /<style\b/i, 'index.html must be free of inline <style> for strict CSP');

  const {document} = parseHTML(html);
  const headResources = [...document.head.querySelectorAll('script[src], link[rel~="stylesheet"]')];
  assert.equal(headResources[0]?.getAttribute('src'), '/studio-boot.js');
  assert.equal(headResources[1]?.getAttribute('href'), '/studio-boot.css');
  assert.equal(document.querySelectorAll('link[rel="stylesheet"][href="/studio-boot.css"]').length, 1);

  assert.match(css, /html\[data-studio-loading\]\s*\{/);
  assert.match(css, /html\[data-studio-loading\]\s+#workspace-loading\s*\{/);
  assert.doesNotMatch(css, /var\(--[\w-]+\)/, 'all boot mask CSS variables require inline fallback values');
});

test('studio.js, workspace_session.js, and portal.js support lab, skills, and model-api pages', async () => {
  const [studio, session, portal] = await Promise.all([
    readText('src/studio.js'),
    readText('src/workspace_session.js'),
    readText('web/portal/portal.js'),
  ]);

  assert.match(studio, /'model-api'\s*:\s*'模型 API'/, 'studio.js titles must include model-api');
  assert.match(studio, /names\['model-api'\]\s*=\s*\['模型 API'/);

  for (const page of ['lab', 'skills', 'model-api']) {
    assert.ok(session.includes(`'${page}'`), `workspace_session.js hash restore must include ${page}`);
    assert.ok(
      portal.includes(`${page}:`) || portal.includes(`'${page}':`),
      `portal.js pageNames must include ${page}`,
    );
  }
  assert.match(portal, /rsi\s*:\s*'智能体工作流'/);
  assert.match(portal, /'model-api'\s*:\s*'模型 API'/);
});

test('web/login/product-copy.js recordLabel produces deterministic ID-tail labels regardless of call order', () => {
  const methodA = 'method-1111222233334444a1b2c3';
  const methodB = 'method-9999888877776666d4e5f6';
  const runX = '20261130T120000-001122445566';

  const firstB = productText(`使用 ${methodB}`);
  const firstA = productText(`使用 ${methodA}`);
  const secondA = productText(`使用 ${methodA}`);
  const secondB = productText(`使用 ${methodB}`);
  const runLabel = productText(`查看 ${runX}`);

  assert.equal(firstA, '使用 方法版本 #a1b2c3');
  assert.equal(secondA, firstA);
  assert.equal(firstB, '使用 方法版本 #d4e5f6');
  assert.equal(secondB, firstB);
  assert.equal(runLabel, '查看 实验记录 #445566');
});

test('web/portal/maintenance.html exposes #lab-errors-section wired to portal.js', async () => {
  const [html, portal] = await Promise.all([
    readText('web/portal/maintenance.html'),
    readText('web/portal/portal.js'),
  ]);
  const {document} = parseHTML(html);
  const section = document.querySelector('#lab-errors-section');
  assert.ok(section, 'maintenance.html must include #lab-errors-section');
  assert.ok(section.hasAttribute('hidden'), '#lab-errors-section should stay hidden when no lab_errors payload is present');
  assert.ok(document.querySelector('#lab-errors-meta'));
  assert.ok(document.querySelector('#lab-errors-summary'));
  assert.ok(document.querySelector('#lab-errors-recent'));
  assert.match(portal, /#lab-errors-section/);
  assert.match(portal, /data\.lab_errors/);
});

test('public/sw.js default disabled mode purges legacy TierAct caches and self-unregisters', async () => {
  const source = await readText('public/sw.js');
  assert.match(source, /const BUILD_ID = "disabled";/);

  const legacyV2 = 'tieract-static-safe-v2-' + 'b'.repeat(64);
  const stores = new Map([
    ['tieract-static-v1', new Map()],
    [legacyV2, new Map()],
    ['tieract-static-safe-v2-disabled', new Map()],
    ['unrelated-app-cache', new Map()],
  ]);
  const deleted = [];
  let unregistered = 0;
  let claimed = 0;
  const handlers = {};
  const caches = {
    keys: async () => [...stores.keys()],
    delete: async key => { deleted.push(key); return stores.delete(key); },
  };
  const self = {
    location: {origin: 'https://tieract.invalid'},
    addEventListener: (name, fn) => { handlers[name] = fn; },
    skipWaiting: async () => {},
    clients: {claim: async () => { claimed++; }},
    registration: {unregister: async () => { unregistered++; return true; }},
  };

  vm.runInNewContext(source, {self, caches, URL, Response, Request, Headers, Date, Uint8Array});
  let waitPromise;
  handlers.activate({waitUntil: p => { waitPromise = p; }});
  await waitPromise;

  assert.equal(claimed, 1);
  assert.equal(unregistered, 1, 'disabled SW must self-unregister on activate');
  assert.deepEqual(
    deleted.sort(),
    ['tieract-static-safe-v2-disabled', legacyV2, 'tieract-static-v1'].sort(),
  );
  assert.equal(stores.has('unrelated-app-cache'), true, 'unrelated caches must not be touched');
});

test('tools/frontend.Caddyfile configures immutable static caching and no-cache/no-store entry rules', async () => {
  const caddy = await readText('tools/frontend.Caddyfile');
  assert.match(caddy, /@static_immutable\s+path\s+\/assets\/\*\s+\/models\/\*\s+\/brand\/\*\s+\/ui\/\*/);
  assert.match(caddy, /header\s+@static_immutable\s+Cache-Control\s+"public,\s*max-age=31536000,\s*immutable"/);
  assert.match(caddy, /@document\s+path\s+\/\s+\/index\.html/);
  assert.match(caddy, /header\s+@document\s+Cache-Control\s+"no-cache"/);
  assert.match(caddy, /@sw\s+path\s+\/sw\.js/);
  assert.match(caddy, /header\s+@sw\s+Cache-Control\s+"no-store"/);
});

test('secondary views are lazy-loaded via dynamic import() instead of static main.js imports', async () => {
  const [main, productSurface, research, evalResults, harnesspai, connState, liveEvidence] = await Promise.all([
    readText('src/main.js'),
    readText('src/product_surface.js'),
    readText('src/research.js'),
    readText('src/evaluation_results.js'),
    readText('src/harnesspai.js'),
    readText('src/connection_state.js'),
    readText('src/lab_live_evidence.js'),
  ]);

  for (const lazyMod of ['./lab_bundle.js', './rsi.js', './benchmarks.js', './behavior.js', './harnesspai.js', './robot_harness_ui.js']) {
    assert.ok(main.includes(`import('${lazyMod}')`), `src/main.js must dynamically import ${lazyMod}`);
    assert.doesNotMatch(
      main,
      new RegExp(`^\\s*import\\b[^\\n]*['"]${lazyMod.replace('.', '\\.')}['"]`, 'm'),
      `src/main.js must not statically import ${lazyMod}`,
    );
  }
  assert.ok(productSurface.includes("import('./model_api.js')"), 'src/product_surface.js must lazy-import model_api.js');
  assert.ok(research.includes("import('./harnesspai.js')"), 'src/research.js must lazy-import harnesspai.js');
  assert.ok(evalResults.includes("import('./evaluation_compare_bundle.js')"), 'src/evaluation_results.js must lazy-import evaluation_compare_bundle.js');

  // Additional CSP & contract hardening checks from #24
  assert.doesNotMatch(harnesspai, /style\s*=\s*["']white-space:pre-wrap["']/);
  assert.match(connState, /If-None-Match/);
  assert.match(connState, /304/);
  assert.match(liveEvidence, /live_evidence/);
});

test('UI refinement layer unifies 2px focus rings, simulator prose color, drawer backdrop, and skeleton loaders', async () => {
  const [productSurface, refinement, studioJs, mainJs] = await Promise.all([
    readText('src/product_surface.js'),
    readText('src/ui_refinement.css'),
    readText('src/studio.js'),
    readText('src/main.js'),
  ]);
  assert.match(productSurface, /import\s+['"]\.\/ui_refinement\.css['"]/);
  assert.match(refinement, /:focus-visible\s*\{[^}]*outline:\s*2px\s+solid/);
  assert.match(refinement, /\.simulator-current[\s\S]*color:\s*var\(--slate-11\)/);
  assert.match(refinement, /#studio-drawer-backdrop\s*\{/);
  assert.match(refinement, /\.ta-skeleton-shell\s*\{/);
  assert.match(studioJs, /studio-drawer-backdrop/);
  assert.match(studioJs, /studio-library-close/);
  assert.match(mainJs, /ta-skeleton-shell/);
  assert.match(productSurface, /ta-skeleton-shell/);
});

test('Studio CSS enforces >=12px readable Chinese typography and removes personal GitHub links', async () => {
  const shadowDomFiles = new Set(['subtask_routing.css']);
  const srcFiles = (await fs.readdir(new URL('src/', root))).filter(name => name.endsWith('.css') && !shadowDomFiles.has(name));
  const tinyRe = /font-size\s*:\s*(?:10|11)(?:\.\d+)?px\b/;
  for (const name of srcFiles) {
    const css = await readText(`src/${name}`);
    assert.doesNotMatch(css, tinyRe, `src/${name} must not use unreadable <12px font sizes`);
  }
  for (const file of ['index.html', 'src/benchmarks.js', 'src/manual.js']) {
    const content = await readText(file);
    assert.doesNotMatch(content, /github\.com\/shank000\//i, `${file} must not link to personal GitHub repo`);
  }
});

test('Portal pages share unified 7-item navigation, fix disabled cursor, and support skill deep-linking', async () => {
  const [portalCss, accountHtml, maintenanceHtml, skillsHtml, studioSkillsJs, portalSkillsJs] = await Promise.all([
    readText('web/portal/portal.css'),
    readText('web/portal/account.html'),
    readText('web/portal/maintenance.html'),
    readText('web/portal/skills.html'),
    readText('src/skills.js'),
    readText('web/portal/skills.js'),
  ]);
  assert.match(portalCss, /button:disabled\{[^}]*cursor:not-allowed/);
  assert.match(portalCss, /button\[aria-busy=true\]:disabled\{[^}]*cursor:wait/);
  assert.match(portalCss, /:focus-visible\{[^}]*outline:2px solid/);

  const navLinks = html => {
    const {document} = parseHTML(html);
    return [...document.querySelectorAll('.portal-header nav a')].map(a => a.getAttribute('href'));
  };
  const expectedNav = ['/', '/#lab', '/skills', '/account', '/#manual', '/maintenance'];
  assert.deepEqual(navLinks(accountHtml), expectedNav);
  assert.deepEqual(navLinks(maintenanceHtml), expectedNav);
  assert.deepEqual(navLinks(skillsHtml), expectedNav);

  assert.match(studioSkillsJs, /response\.status===404/);
  assert.match(studioSkillsJs, /tieract\.open-skill/);
  assert.match(portalSkillsJs, /tieract\.open-skill/);
  assert.match(portalSkillsJs, /openDetail\(targetSkill\)/);
});

test('Inner research views and workspace recovery UI enforce unified surface polish and disabled cursors', async () => {
  const [refinement, recoveryCss] = await Promise.all([
    readText('src/ui_refinement.css'),
    readText('web/login/workspace-recovery.css'),
  ]);
  assert.match(refinement, /#lab-view\s+\.lab-summary-grid\s*>\s*div/);
  assert.match(refinement, /#lab-view\s+\.lab-usage-kpis\s*>\s*div/);
  assert.match(refinement, /#robot-harness-workflow\s+\.rh-assembly/);
  assert.match(refinement, /#robot-harness-workflow\s+:is\(\.rh-button,\s*\.rh-icon-button\):disabled\s*\{[^}]*cursor:\s*not-allowed/);
  assert.match(refinement, /\.result-table-wrap/);
  assert.match(refinement, /\.page-stepper/);
  assert.match(recoveryCss, /\.recovery-flow\s+button:disabled\s*\{[^}]*cursor:\s*not-allowed/);
  assert.match(recoveryCss, /\.recovery-flow\s+button\[aria-busy="true"\]:disabled\s*\{[^}]*cursor:\s*wait/);
});
