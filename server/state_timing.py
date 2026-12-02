"""Credential-free timings for read-only state requests."""
import asyncio
import json
import logging
import re
import time
from uuid import uuid4

_ID = re.compile(r"^[0-9a-f]{32}$")
_HEADER = b"x-tieract-request-id"

class StateRequestTimingMiddleware:
    """Never reads bodies, queries, cookies, identities or model settings."""
    def __init__(self, app, stage="backend", clock=time.perf_counter, emit=None):
        if stage not in ("backend", "gateway"):
            raise ValueError("Unknown timing stage")
        self.app, self.stage, self.clock = app, stage, clock
        self.emit = emit or self._log

    @staticmethod
    def _log(record):
        logging.getLogger("uvicorn.error").info(
            "tieract_state_request %s", json.dumps(record, separators=(",", ":")))

    async def __call__(self, scope, receive, send):
        if (scope.get("type") != "http" or scope.get("method") != "GET"
                or scope.get("path") != "/api/state"):
            return await self.app(scope, receive, send)
        headers = list(scope.get("headers", []))
        values = [v for k, v in headers if k.lower() == _HEADER]
        candidate = values[0].decode("ascii", "replace") if len(values) == 1 else ""
        request_id = candidate if _ID.fullmatch(candidate) else uuid4().hex
        scope = dict(scope, headers=[(k, v) for k, v in headers if k.lower() != _HEADER]
                     + [(_HEADER, request_id.encode("ascii"))])
        started = self.clock()
        status, headers_ms, outcome = None, None, "incomplete"
        timing_header = ("x-tieract-" + self.stage + "-ms").encode("ascii")
        def elapsed():
            return round(max(0., min(86400000., (self.clock() - started) * 1000)), 3)
        async def observed_send(message):
            nonlocal status, headers_ms, outcome
            if message["type"] == "http.response.start":
                status, headers_ms = message["status"], elapsed()
                kept = [(k, v) for k, v in message.get("headers", [])
                        if k.lower() not in (_HEADER, timing_header)]
                message = dict(message, headers=kept + [
                    (_HEADER, request_id.encode("ascii")),
                    (timing_header, str(headers_ms).encode("ascii"))])
            await send(message)
            if message["type"] == "http.response.body" and not message.get("more_body", False):
                outcome = "complete"
        try:
            await self.app(scope, receive, observed_send)
        except asyncio.CancelledError:
            outcome = "cancelled"
            raise
        except BaseException:
            outcome = "error"
            raise
        finally:
            try:
                self.emit({"event": "state_request", "request_id": request_id,
                           "stage": self.stage, "status": status,
                           "headers_ms": headers_ms, "total_ms": elapsed(),
                           "outcome": outcome})
            except Exception:
                pass


def backend_timing_headers(headers, expected_id):
    """Copy only correlated numeric timing, never arbitrary upstream headers."""
    if not isinstance(expected_id,str) or not _ID.fullmatch(expected_id): return {}
    if headers.get('x-tieract-request-id') != expected_id: return {}
    value=headers.get('x-tieract-backend-ms')
    if not isinstance(value,str) or not re.fullmatch(r'[0-9]{1,8}(?:\.[0-9]{1,3})?',value): return {}
    if float(value)>86400000: return {}
    return {'X-TierAct-Backend-Ms':value}
