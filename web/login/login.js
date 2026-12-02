const form = document.querySelector('#login-form');
const password = document.querySelector('#password');
const message = document.querySelector('#form-message');
const submit = form.querySelector('[type="submit"]');
const label = submit.querySelector('.button-label');
const toggle = document.querySelector('.password-toggle');
toggle.addEventListener('click', () => {
  const visible = password.type === 'password';
  password.type = visible ? 'text' : 'password';
  toggle.setAttribute('aria-pressed', String(visible));
  toggle.setAttribute('aria-label', visible ? '隐藏密码' : '显示密码');
  toggle.title = visible ? '隐藏密码' : '显示密码';
});
document.querySelector('#help-button').addEventListener('click', (event) => {
  const button = event.currentTarget;
  const help = document.querySelector('#access-help');
  help.hidden = !help.hidden;
  button.setAttribute('aria-expanded', String(!help.hidden));
});
password.addEventListener('input', () => {
  password.removeAttribute('aria-invalid');
  message.textContent = '';
});
form.addEventListener('submit', async (event) => {
  event.preventDefault();
  if (submit.disabled || !form.reportValidity()) return;
  submit.disabled = true;
  submit.classList.add('is-loading');
  label.textContent = '正在验证访问权限';
  message.textContent = '';
  password.removeAttribute('aria-invalid');
  let navigating = false;
  try {
    const response = await fetch('/login/session', {
      method: 'POST', credentials: 'same-origin',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({username: form.elements.username.value.trim(), password: password.value}),
      signal: AbortSignal.timeout(15000),
    });
    const result = await response.json().catch(() => ({}));
    if (!response.ok) {
      message.textContent = result.detail || '登录暂时不可用，请稍后重试。';
      if (response.status === 401) {
        password.setAttribute('aria-invalid', 'true');
        password.focus();
      }
      return;
    }
    password.value = '';
    label.textContent = '已登录，正在进入工作台';
    navigating = true;
    window.location.assign('/');
  } catch (error) {
    message.textContent = error.name === 'TimeoutError'
      ? '连接超时，请检查网络后重试。'
      : '暂时无法连接工作台，请检查网络后重试。';
  } finally {
    if (!navigating) {
      submit.disabled = false;
      submit.classList.remove('is-loading');
      label.textContent = '登录维护工作区';
    }
  }
});

const guestEnter = document.querySelector('#guest-enter');
const guestMessage = document.querySelector('#guest-message');
guestEnter.addEventListener('click', async () => {
  if (guestEnter.disabled) return;
  guestEnter.disabled = true; guestMessage.textContent = '';
  const text = guestEnter.querySelector('span');
  const before = text.textContent; text.textContent = '正在进入工作区';
  let navigating = false;
  try {
    const response = await fetch('/login/guest', {method:'POST', credentials:'same-origin', headers:{'Content-Type':'application/json'},body:'{}',signal:AbortSignal.timeout(15000)});
    const result = await response.json().catch(() => ({}));
    if (!response.ok) throw new Error(result.detail || '工作区暂不可用。');
    navigating = true; window.location.assign('/');
  } catch (error) {
    guestMessage.textContent = error.name==='TimeoutError' ? '连接超时，请刷新后核对登录状态。' : error.message;
  } finally {
    if (!navigating) { guestEnter.disabled=false; text.textContent=before; }
  }
});
window.addEventListener?.('DOMContentLoaded', async () => {
  try {
    const response = await fetch('/login/state',{credentials:'same-origin',cache:'no-store',signal:AbortSignal.timeout(10000)});
    if (!response.ok) return;
    const session = await response.json();
    if (!session.available) {guestEnter.disabled=true;guestMessage.textContent='本次访问已结束。';return;}
    if (session.role==='guest'||session.restorable) guestEnter.querySelector('span').textContent='进入工作区';
    if (session.role==='maintenance') {
      const resume=document.querySelector('#resume-workspace');resume.hidden=false;resume.textContent='返回维护工作区';
    }
  } catch { /* The entry remains usable; submission reports actual errors. */ }
});
