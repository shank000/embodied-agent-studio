"""Cheap, non-secret Codex login configuration preflight.

Do not claim authentication from files. The actual CLI request validates login.
No subprocess or network request is allowed in these shared synchronous paths.
"""
import os
from pathlib import Path
import stat


def codex_login_status():
    workspace = os.environ.get('TIERACT_WORKSPACE') == '1'
    scope = 'workspace' if workspace else 'backend'
    subject = '当前工作区' if workspace else '当前后端'
    instruction = ('请配置模型 API，或由维护人员在此工作区完成独立 Codex 登录后重试。'
                   if workspace else '请在运行后端的同一系统用户下执行 codex login，或配置模型 API。')
    def result(state, authenticated, message):
        return dict(state=state, authenticated=authenticated, scope=scope, message=message)
    home = Path(os.environ.get('CODEX_HOME') or Path.home() / '.codex')
    try:
        if not home.is_dir():
            return result('missing_home', False, subject + '尚未初始化 Codex 登录。' + instruction)
        # TierAct guest containers have their own HOME and no host keyring/session bus.
        # Local desktop backends may use an OS keyring, so absence of auth.json alone
        # is not evidence of missing credentials outside the isolated workspace.
        try:
            info = (home / 'auth.json').stat()
        except FileNotFoundError:
            info = None
        configured = bool(info and stat.S_ISREG(info.st_mode) and info.st_size > 0)
    except OSError:
        return result('home_unavailable', False, subject + '的 Codex 登录配置不可访问。' + instruction)
    if workspace and not configured:
        return result('credentials_missing', False, subject + '尚未配置 Codex 登录。' + instruction)
    return result('configured_unverified' if configured else 'login_unverified', None,
                  '已检测到 Codex 登录配置；有效性由实际调用验证。' if configured else
                  'Codex 已安装；本机登录状态由实际调用验证。')


def require_codex_login_configuration():
    status = codex_login_status()
    if status['authenticated'] is False:
        raise ValueError(status['message'])
    return status
