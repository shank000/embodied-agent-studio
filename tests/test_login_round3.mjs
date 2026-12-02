import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import {createHash} from 'node:crypto';
import {parseHTML} from 'linkedom';
import postcss from 'postcss';

const {document} = parseHTML(fs.readFileSync('web/login/index.html', 'utf8'));
const css = postcss.parse(fs.readFileSync('web/login/login.css', 'utf8'));
const tokens = postcss.parse(fs.readFileSync('src/radix.css', 'utf8'));
const contract = JSON.parse(fs.readFileSync(new URL('./fixtures/login_native_contract.json', import.meta.url)));
const hash = value => createHash('sha256').update(value).digest('hex');
const ruleValue = (root, selector, property) => root.nodes.find(node =>
  node.type === 'rule' && node.selector === selector
)?.nodes.find(node => node.prop === property)?.value;
const media = query => css.nodes.find(node => node.type === 'atrule' && node.params === query);

test('login frames the brand illustration and retains historical scene assets', () => {
  const hero = document.querySelector('.scene img');
  assert.equal(hero.getAttribute('src'), '/login/assets/tieract-arm-original.png');
  assert.equal(Number(hero.getAttribute('width')) / Number(hero.getAttribute('height')), 3 / 2);
  assert.equal(ruleValue(css, '.demo-frame img', 'object-fit'), 'contain');
  assert.equal(document.querySelectorAll('.scene img').length, 1);
  assert.match(hero.alt, /品牌机械臂.*蓝色方块/);
  for (const name of ['tieract-login-arm.webp', 'scene-desktop.jpg', 'scene-dual-arm.jpg', 'scene-kitchen.jpg']) {
    assert.equal(hash(fs.readFileSync('web/login/' + name)), contract.file_sha256[name], name);
  }
});

test('guest meaning is visible and linked, and the maintenance form still uses the auth contract', () => {
  const note = document.querySelector('#guest-access-note');
  const guest = document.querySelector('#guest-enter');
  const form = document.querySelector('#login-form');
  assert.equal(guest.querySelector('span').textContent, '进入我的工作区');
  assert.equal(guest.getAttribute('aria-label'), guest.querySelector('span').textContent);
  assert.equal(guest.getAttribute('aria-describedby'), note.id);
  assert.equal(note.textContent, '游客访问，自动恢复本浏览器的工作区。');
  assert.equal(note.closest('[hidden]'), null);
  assert.equal(hash(fs.readFileSync('web/login/login.js')), contract.file_sha256['login.js']);
  assert.equal(form.getAttribute('method'), 'post');
  assert.equal(form.getAttribute('action'), '/login/session');
  for (const [name, type, autocomplete] of [
    ['username', 'text', 'username'],
    ['password', 'password', 'current-password'],
  ]) {
    const input = form.querySelector('input[name="' + name + '"]');
    assert.equal(input.getAttribute('type'), type);
    assert.equal(input.getAttribute('autocomplete'), autocomplete);
    assert.ok(input.hasAttribute('required'));
    assert.ok(form.querySelector('label[for="' + input.id + '"]'));
  }
  assert.ok(form.querySelector('button[type=submit]'));
  assert.equal(hash(document.querySelector('#resume-workspace').outerHTML), contract.dom_sha256['#resume-workspace']);
  assert.equal(form.closest('details').hasAttribute('open'), false);
});

test('login controls use theme colors and decorative motion respects system settings', () => {
  const defined = new Set();
  tokens.walkDecls(/^--/, decl => defined.add(decl.prop));
  const missing = new Set();
  css.walkDecls(decl => {
    for (const [, name, fallback] of decl.value.matchAll(/var\((--[\w-]+)(\s*,)?/g)) {
      if (!defined.has(name) && !fallback) missing.add(name);
    }
  });
  assert.deepEqual([...missing], []);
  for (const [selector, property] of [
    ['.enter-button', 'background'],
    ['.enter-button', 'color'],
    ['.enter-button:disabled', 'color'],
    ['.input-wrap', 'border'],
    ['.form-message', 'color'],
    ['#guest-access-note', 'color'],
  ]) {
    assert.match(ruleValue(css, selector, property), /var\(--(?:indigo-|slate-|red-|white)/, selector);
  }
  const reducedMotion = media('(prefers-reduced-motion: reduce)');
  assert.ok(reducedMotion);
  assert.equal(ruleValue(reducedMotion, '*,*::before,*::after', 'animation'), 'none');
  assert.equal(ruleValue(reducedMotion, '*,*::before,*::after', 'transition'), 'none');
  assert.match(ruleValue(css, 'button:focus-visible,a:focus-visible,summary:focus-visible', 'outline'), /solid var\(--indigo-11\)/);
  const scripts = [...document.querySelectorAll('script')];
  assert.equal(scripts.filter(script => script.getAttribute('src') === '/login/assets/login.js').length, 1);
  assert.ok(scripts.every(script => script.getAttribute('src')?.startsWith('/login/assets/')));
});

for (const [width, height] of [[1264, 712], [1280, 720], [1440, 1000], [1072, 1244]]) {
  test(`login CSS budget ${width}×${height} keeps controls clear and allows document scrolling`, () => {
    const responsive = width <= 1080 ? media('(max-width:1080px)') : css;
    const shellValue = property => ruleValue(responsive, '.access-shell', property) ??
      ruleValue(css, '.access-shell', property);
    const cap = Number(shellValue('width').match(/min\((\d+)px,100%\)/)[1]);
    const inlinePadding = Number.parseFloat(shellValue('padding').split(' ')[1]);
    const columns = shellValue('grid-template-columns').match(/minmax\(0,([\d.]+)fr\) minmax\((\d+)px,([\d.]+)fr\)/);
    assert.ok(columns, 'illustration and form share flexible tracks with a minimum form width');
    const [, researchFraction, loginMinimum, loginFraction] = columns.map(Number);
    const gap = Number.parseFloat(ruleValue(responsive, '.access-shell', 'gap') ?? shellValue('column-gap'));
    const space = Math.min(width, cap) - inlinePadding * 2 - gap;
    const loginWidth = Math.max(loginMinimum, space * loginFraction / (researchFraction + loginFraction));
    const cardPadding = Number.parseFloat(ruleValue(responsive, '.login-content', 'padding') ??
      ruleValue(css, '.login-content', 'padding'));
    assert.ok(space - loginWidth >= 320, 'keeps the illustration separate from the panel');
    assert.ok(loginWidth - cardPadding * 2 >= 250, 'controls retain room for labels');

    // A larger open maintenance form and wrapped errors can use document scrolling.
    for (const selector of ['body', '.access-shell', '.login-footer', '.login-content']) {
      assert.equal(ruleValue(css, selector, 'height'), undefined);
      assert.equal(ruleValue(css, selector, 'max-height'), undefined);
      assert.doesNotMatch(ruleValue(css, selector, 'overflow') ?? '', /hidden|clip/);
    }
    assert.equal(shellValue('flex'), '1 0 auto');
    assert.ok(Number.parseFloat(ruleValue(css, '.enter-button', 'min-height')) >= 44);
    assert.ok(Number.parseFloat(ruleValue(css, '.maintainer-entry summary', 'min-height')) >= 40);
    assert.equal(ruleValue(css, '.form-message', 'overflow-wrap'), 'anywhere');
    assert.equal(ruleValue(css, '.form-message', 'white-space'), 'pre-wrap');
  });
}

test('narrow screens stack the illustration and entry within a single column', () => {
  const narrow = media('(max-width:760px)');
  assert.ok(narrow);
  assert.equal(ruleValue(narrow, '.access-shell', 'grid-template-columns'), 'minmax(0,1fr)');
  assert.equal(ruleValue(narrow, '.login-content', 'max-width'), 'none');
  assert.equal(ruleValue(narrow, '.platform-features', 'grid-template-columns'), '1fr');
  assert.equal(document.querySelectorAll('#guest-enter').length, 1);
  assert.equal(document.querySelectorAll('#login-form').length, 1);
  assert.equal(document.querySelector('.login-space').parentElement, document.querySelector('.access-shell'));
  assert.ok(document.querySelector('.maintainer-entry').closest('.login-content'));
});
