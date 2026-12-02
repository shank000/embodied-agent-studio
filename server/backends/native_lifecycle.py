"""Let the RPC owner publish startup errors before Kit's process exit."""
from contextlib import contextmanager
from contextvars import ContextVar
import traceback

_startup_cleanup = ContextVar('native_startup_cleanup', default=None)


def defer_startup_cleanup(close):
    pending = _startup_cleanup.get()
    if pending is None:
        return False
    pending.append(close)
    return True


@contextmanager
def startup_error_boundary():
    pending = []
    token = _startup_cleanup.set(pending)
    try:
        yield
    finally:
        _startup_cleanup.reset(token)
        for close in reversed(pending):
            try: close()
            except Exception: traceback.print_exc()
