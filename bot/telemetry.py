"""Shared short-lived resource readings and independently published Viewer summaries."""
import asyncio
import math
import time
from threading import Lock
import psutil

NORMAL = 'NORMAL'
ATTENTION = 'ATTENTION REQUIRED'
UNAVAILABLE = 'UNAVAILABLE'
RATE_LIMIT = '429 Too Many Requests: Please try again later.'


def indicator(value):
    if not isinstance(value, (int,float)) or isinstance(value,bool) or not math.isfinite(value) or not 0 <= value <= 100:
        return UNAVAILABLE
    return 'CRITICAL' if value >= 90 else 'WARNING' if value >= 75 else NORMAL


def overall(memory, disk):
    states = (indicator(memory), indicator(disk))
    # Never imply NORMAL when a measurement is unavailable.
    for state in ('CRITICAL', 'WARNING', UNAVAILABLE):
        if state in states: return state
    return NORMAL


class ResourceSampler:
    """Reuse readings within one second across the pipeline and System Health.
    Synchronous, called only from worker threads; no event-loop blocking lock.
    """
    def __init__(self, root, ttl=1.0, clock=time.monotonic):
        self.root, self.ttl, self.clock = root, ttl, clock
        self._lock = Lock()
        self._cache = {}

    def read(self, category, fresh=False):
        if category not in ('memory','disk'): raise ValueError('Unknown resource')
        with self._lock:
            now = self.clock()
            previous = self._cache.get(category)
            if not fresh and previous and now-previous[0] < self.ttl:
                return previous[1]
            value = psutil.virtual_memory() if category=='memory' else psutil.disk_usage(str(self.root))
            self._cache[category] = (self.clock(), value)
            return value


class ViewerSummary:
    """Only the coarse published string is retained; requests never sample the host."""
    def __init__(self, sampler, period=300, cooldown=60, clock=time.monotonic):
        self.sampler, self.period, self.cooldown, self.clock = sampler, period, cooldown, clock
        self.value = UNAVAILABLE
        self.published_at = None
        self.last_request = {}

    def sample(self):
        try:
            memory = self.sampler.read('memory', fresh=True).percent
            disk = self.sampler.read('disk', fresh=True).percent
            state = overall(memory,disk)
            return ATTENTION if state in ('WARNING','CRITICAL') else state
        except Exception:
            return UNAVAILABLE

    async def refresh(self):
        self.value = await asyncio.to_thread(self.sample)
        self.published_at = self.clock()

    async def run(self):
        # Fixed cadence from service start, not triggered by users or pipeline events.
        deadline = self.clock()
        while True:
            await asyncio.sleep(max(0,deadline-self.clock()))
            await self.refresh()
            deadline += self.period
            while deadline <= self.clock(): deadline += self.period

    def request(self, uid):
        now = self.clock()
        if uid in self.last_request and now-self.last_request[uid] < self.cooldown:
            return None
        self.last_request[uid] = now
        if self.published_at is None or now-self.published_at >= self.period+15:
            return UNAVAILABLE
        return self.value
