import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import {createHash} from 'node:crypto';
import {parseHTML} from 'linkedom';
import postcss from 'postcss';

const {document} = parseHTML(fs.readFileSync('web/login/index.html', 'utf8'));
const css = postcss.parse(fs.readFileSync('web/login/login.css', 'utf8'));
const contract = JSON.parse(fs.readFileSync(new URL('./fixtures/login_round4_contract.json', import.meta.url)));
const hash = value => createHash('sha256').update(value).digest('hex');
const value = (selector, property) => css.nodes.find(node =>
  node.type === 'rule' && node.selector === selector
)?.nodes.find(node => node.prop === property)?.value;

test('guest restoration, maintenance controls and authentication script are available under the new branding', () => {
  for (const selector of ['#guest-message', '#resume-workspace', 'script']) {
    assert.equal(hash(document.querySelector(selector).outerHTML), contract.dom_sha256[selector], selector);
  }
  const guest = document.querySelector('#guest-enter');
  assert.equal(guest.getAttribute('type'), 'button');
  assert.equal(guest.getAttribute('aria-describedby'), 'guest-access-note');
  assert.equal(document.querySelector('.brand-row .brand').getAttribute('href'), '/login');
  assert.equal(document.querySelector('.brand-row .brand img').getAttribute('src'), '/login/assets/tieract.svg');
  assert.match(document.querySelector('.maintainer-entry > summary').textContent, /维护人员登录/);
  assert.equal(document.querySelector('.maintainer-entry #login-form').getAttribute('action'), '/login/session');
  assert.equal(document.querySelectorAll('.scene a,.scene button,.scenario-strip a,.scenario-strip button').length, 0);
});

test('the brand illustration preserves its original pixels and is presented as an illustration', () => {
  const image = document.querySelector('.scene img');
  assert.equal(document.querySelectorAll('.research-space img,.login-space img').length, 1);
  assert.equal(image.getAttribute('src'), '/login/assets/tieract-arm-original.png');
  const png = fs.readFileSync('web/login/tieract-arm-original.png');
  assert.equal(hash(png), '5fda0c2878045a079182ee68d879c9c96200c5a7de95ba964a1c4c6c4540a1d5');
  assert.equal(png.toString('ascii', 12, 16), 'IHDR');
  assert.equal(Number(image.getAttribute('width')), png.readUInt32BE(16));
  assert.equal(Number(image.getAttribute('height')), png.readUInt32BE(20));
  assert.equal(png[25], 6, 'the supplied illustration has an alpha channel');
  assert.match(image.alt, /品牌机械臂/);
  assert.doesNotMatch(image.alt, /评价通过|任务成功|任务已完成/);
  assert.deepEqual([...document.querySelectorAll('.scene figcaption span')].map(span => span.textContent),
    ['感知', '决策', '行动']);

  const previousDemo = contract.image;
  assert.equal(hash(fs.readFileSync(previousDemo.path)), previousDemo.sha256, 'the historical simulation frame is retained');
});

test('CSS contains the whole source image and keeps the entry action aligned with its panel', () => {
  const imageSelector = '.demo-frame img';
  assert.equal(value(imageSelector, 'object-fit'), 'contain');
  assert.equal(value(imageSelector, 'width'), '100%');
  assert.equal(value(imageSelector, 'height'), '100%');
  for (const property of ['inset', 'top', 'left', 'position', 'filter', 'transform']) {
    assert.equal(value(imageSelector, property), undefined, property);
  }
  assert.equal(value('.login-content', 'width'), '100%');
  assert.equal(value('.login-content>.enter-button', 'width'), '100%');
  assert.equal(value('.login-content>.enter-button', 'max-width'), '100%');
});

test('the hero phrases omit punctuation and the entry title wraps within its panel', () => {
  const title = document.querySelector('#login-title');
  assert.equal(title.textContent, '开始你的下一次探索');
  assert.equal(title.querySelector('br'), null);
  const hero = document.querySelector('#research-title');
  assert.equal(hero.firstChild.textContent.trim(), '从仿真出发');
  assert.equal(hero.querySelector('span').textContent, '让智能行动');
  assert.doesNotMatch(hero.textContent, /[，。！？]/);
  const width = Number.parseFloat(value('.login-content', 'max-width'));
  assert.ok(width >= 320 && width <= 480, 'entry and visitor note stay in a readable column');
  assert.equal(document.querySelector('#guest-access-note').textContent, '游客访问，自动恢复本浏览器的工作区。');
  assert.equal(document.querySelector('#guest-enter').getAttribute('aria-describedby'), 'guest-access-note');
});
