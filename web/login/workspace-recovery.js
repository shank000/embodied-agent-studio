const codeFormat = /^[ABCDEFGHJKLMNPQRSTUVWXYZ23456789]{10}$/;
const endpoints = {
  start: '/login/workspace-recovery/start',
  finish: '/login/workspace-recovery/finish',
  approve: '/api/workspace/recovery/approve',
};

export function initWorkspaceRecovery(root, {
  request = globalThis.fetch,
  navigate = (path) => root.ownerDocument.defaultView.location.assign(path),
} = {}) {
  const pendingButtons = (...buttons) => {
    let pending = false;
    return async (action) => {
      if (pending) return;
      pending = true;
      for (const button of buttons) button.disabled = true;
      try {
        await action();
      } finally {
        for (const button of buttons) button.disabled = false;
        pending = false;
      }
    };
  };

  async function post(path, body, fallback) {
    const response = await request(path, {
      method: 'POST',
      mode: 'same-origin',
      credentials: 'same-origin',
      cache: 'no-store',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(body),
      signal: AbortSignal.timeout(15000),
    });
    const data = await response.json().catch((error) => {
      if (error.name === 'TimeoutError' || error.name === 'AbortError') throw error;
      return {};
    });
    if (!response.ok) {
      const error = new Error(typeof data.detail === 'string' ? data.detail : fallback);
      error.status = response.status;
      throw error;
    }
    return data;
  }

  function announce(status, message, error = false) {
    status.textContent = message;
    status.dataset.status = error ? 'error' : 'ok';
  }

  const start = root.querySelector('[data-recovery-start]');
  const finish = root.querySelector('[data-recovery-finish]');
  const recoveryCode = root.querySelector('[data-recovery-code]');
  const receiverStatus = root.querySelector('[data-recovery-receiver-status]');
  const receive = pendingButtons(start, finish);
  let codeExpiry;
  function clearCode() {
    clearTimeout(codeExpiry);
    recoveryCode.hidden = true;
    recoveryCode.textContent = '';
  }

  start.addEventListener('click', () => void receive(async () => {
    clearCode();
    announce(receiverStatus, '正在生成恢复码…');
    try {
      const result = await post(endpoints.start, {}, '暂时无法生成恢复码。');
      if (typeof result.code !== 'string' || !codeFormat.test(result.code)
          || !Number.isInteger(result.expires_in) || result.expires_in < 1 || result.expires_in > 300) {
        throw new Error('未收到有效的恢复码，请重新生成。');
      }
      recoveryCode.textContent = result.code;
      recoveryCode.hidden = false;
      const minutes = Math.ceil(result.expires_in / 60);
      announce(receiverStatus, `恢复码 ${minutes} 分钟内有效。请在原浏览器的个人中心输入此码并授权。`);
      codeExpiry = setTimeout(() => {
        clearCode();
        announce(receiverStatus, '恢复码已过期，请重新生成。');
      }, result.expires_in * 1000);
    } catch (error) {
      announce(receiverStatus, error.name === 'TimeoutError' ? '连接超时，请重新生成恢复码。' : error.message, true);
    }
  }));

  finish.addEventListener('click', () => void receive(async () => {
    announce(receiverStatus, '正在确认授权…');
    try {
      const result = await post(endpoints.finish, {}, '暂时无法确认授权。');
      if (result.status === 'pending') {
        announce(receiverStatus, '仍在等待原浏览器授权。授权后再点击「检查授权并进入」。');
        return;
      }
      if (result.status !== 'ready' || result.redirect !== '/') {
        throw new Error('未能确认恢复结果，请刷新页面查看当前工作区。');
      }
      clearCode();
      announce(receiverStatus, '已恢复工作区，正在进入…');
      navigate('/');
    } catch (error) {
      if (error.status === 410) clearCode();
      announce(receiverStatus, error.name === 'TimeoutError'
        ? '恢复结果待确认，请先刷新页面核对当前工作区。' : error.message, true);
    }
  }));

  const form = root.querySelector('[data-recovery-approve]');
  if (!form) return;
  const role = root.ownerDocument.querySelector('#account-role');
  const title = root.ownerDocument.querySelector('#workspace-title');
  const sourceName = form.querySelector('[data-recovery-source-name]');
  const input = form.querySelector('input');
  const approveButton = form.querySelector('button');
  const approvalStatus = form.querySelector('[data-recovery-approval-status]');
  const approve = pendingButtons(approveButton);
  const syncIdentity = () => {
    const isGuest = role.textContent.trim() === '游客';
    form.hidden = !isGuest;
    sourceName.textContent = isGuest ? title.textContent.trim() : '';
  };
  const identityObserver = new root.ownerDocument.defaultView.MutationObserver(syncIdentity);
  identityObserver.observe(role, { childList: true, subtree: true, characterData: true });
  identityObserver.observe(title, { childList: true, subtree: true, characterData: true });
  syncIdentity();

  form.addEventListener('submit', (event) => {
    event.preventDefault();
    if (form.hidden) return;
    const code = input.value.toUpperCase().replace(/[ -]/g, '');
    if (!codeFormat.test(code)) {
      announce(approvalStatus, '请输入新浏览器显示的 10 位恢复码。', true);
      input.focus();
      return;
    }
    void approve(async () => {
      announce(approvalStatus, '正在授权…');
      try {
        const result = await post(endpoints.approve, { code }, '暂时无法授权，请检查恢复码。');
        if (result.status !== 'approved') throw new Error('未能确认授权结果，请在新浏览器检查。');
        input.value = '';
        announce(approvalStatus, '授权成功。请回到新浏览器，点击「检查授权并进入」。');
      } catch (error) {
        announce(approvalStatus, error.name === 'TimeoutError'
          ? '授权结果待确认，请先在新浏览器检查。' : error.message, true);
      }
    });
  });
}

if (typeof document !== 'undefined') {
  for (const panel of document.querySelectorAll('[data-workspace-recovery]')) initWorkspaceRecovery(panel);
}
