"""Platform requirements of the pinned official THOR Unity builds."""
import platform


def native_platform_error(*, system=None, machine=None):
    system = platform.system() if system is None else system
    machine = platform.machine() if machine is None else machine
    if system == 'Linux' and machine.lower() in ('aarch64', 'arm64'):
        return (f'当前 Linux {machine} 架构不能原生运行官方 AI2-THOR 5.0 / 2.1 的 x86_64 Unity 程序。'
                '安装 Python 包不能解决此限制；视觉环境需要 x86_64 Linux 工作节点'
                '（或 x86_64 Windows 的 WSL）。ALFWorld 文字环境仍可使用。')
    return None


def require_native_platform():
    error = native_platform_error()
    if error:
        raise RuntimeError(error)
