"""Measure collection-group lifetimes on the event loop, not CPU parallelism."""
from datetime import datetime, timezone
import time


class CollectionTiming:
    """One run's timing ledger. All mutations occur on the owning event loop.

    Monotonic timestamps measure durations; UTC timestamps label the events.
    An active group includes its async waits and worker/file operations.
    """
    def __init__(self, clock=time.monotonic, utc=None):
        self.clock = clock
        self.utc = utc or (lambda: datetime.now(timezone.utc).isoformat(timespec='milliseconds'))
        self.origin = clock()
        self.groups = {}

    def begin(self, name):
        if name in self.groups:
            raise RuntimeError('Collection group already started')
        self.groups[name] = {'started_utc': self.utc(), 'start_s': self.clock()-self.origin,
                             'finished_utc': None, 'end_s': None, 'state': 'Active'}

    def finish(self, name, state):
        group = self.groups[name]
        if group['end_s'] is None:
            group.update(end_s=self.clock()-self.origin, finished_utc=self.utc(), state=state)

    def snapshot(self):
        now = self.clock()-self.origin
        events = []
        groups = []
        active = 0
        for name, group in self.groups.items():
            end = group['end_s']
            if end is None:
                active += 1
                end = now
            start = group['start_s']
            # Ignore zero-length intervals for overlap duration.
            if end > start:
                events.extend(((start, 1), (end, -1)))
            groups.append(dict(group, name=name, duration_s=max(0, end-start)))
        # Sweep unique endpoints; a shared boundary is not overlapping work.
        count = peak = 0
        overlap = 0.0
        previous = 0.0
        for point, delta in sorted(events, key=lambda e: (e[0], e[1])):
            if count >= 2:
                overlap += point-previous
            count += delta
            peak = max(peak, count)
            previous = point
        return {'schema': 1, 'active_groups': active, 'peak_groups': max(peak, active, int(bool(groups))),
                'overlap_detected': overlap > 0, 'overlap_s': overlap, 'groups': groups}
