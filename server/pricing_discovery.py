"""Bounded background discovery for the compatible endpoint already used by a model call."""
import asyncio
from collections import OrderedDict, deque
from contextvars import Context
from threading import RLock
from time import monotonic

from .model_capabilities import discover_endpoint_price
from .pricing_metadata import discovery_key, lookup


class ServicePriceDiscovery:
    def __init__(self, concurrency=4, failure_ttl=180, starts_per_minute=24):
        self.concurrency = concurrency
        self.failure_ttl = failure_ttl
        self.starts_per_minute = starts_per_minute
        self.starts = deque()
        self.pending = {}
        self.failures = OrderedDict()
        self.lock = RLock()

    def start(self, settings):
        key = discovery_key(settings)
        if not key or lookup(settings):
            return
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            return
        with self.lock:
            now = monotonic()
            while self.starts and self.starts[0] <= now - 60:
                self.starts.popleft()
            if (key in self.pending or len(self.pending) >= self.concurrency or
                    self.failures.get(key, 0) > now or len(self.starts) >= self.starts_per_minute):
                return
            self.starts.append(now)
            # Keep only this endpoint's credential. Pricing does not need the
            # parent inference context, frozen router recipe, or model payload.
            request = {'provider':settings.get('provider') or settings.get('kind'), 'model':settings.get('model'),
                       'base_url':settings.get('base_url') or settings.get('endpoint') or settings.get('url'),
                       'api_key':settings.get('api_key')}
            task = loop.create_task(self._fetch(key, request), context=Context())
            self.pending[key] = (task, [])

    def when_ready(self, settings, callback):
        key = discovery_key(settings)
        with self.lock:
            entry = self.pending.get(key)
            if entry is not None:
                if len(entry[1]) < 256:
                    entry[1].append(callback)
                return
        # A lookup on another event loop may have finished between the first
        # price read and insertion of the receipt callback.
        known = lookup(settings)
        if known:
            try:
                callback(known)
            except (OSError, ValueError, TypeError, ArithmeticError):
                pass

    async def _fetch(self, key, settings):
        result = None
        try:
            result = await discover_endpoint_price(settings)
        except Exception:
            # Pricing is optional; do not copy raw responses or headers into logs.
            pass
        finally:
            with self.lock:
                _, callbacks = self.pending.pop(key, (None, []))
                if not result:
                    self.failures[key] = monotonic() + self.failure_ttl
                    self.failures.move_to_end(key)
                    while len(self.failures) > 256:
                        self.failures.popitem(last=False)
                else:
                    self.failures.pop(key, None)
            if result:
                for callback in callbacks:
                    try:
                        callback(result)
                    except (OSError, ValueError, TypeError, ArithmeticError):
                        # A run can be removed before the metadata response arrives.
                        pass


service_discovery = ServicePriceDiscovery()
