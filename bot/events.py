"""Safe application event codes; never store Telegram identifiers or raw exceptions."""
from collections import deque
from datetime import datetime, timezone
import json
from pathlib import Path
from threading import Lock

class EventLog:
    def __init__(self, path: Path):
        self.path = path
        path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = Lock()

    def write(self, level, code):
        item = {'timestamp_utc': datetime.now(timezone.utc).isoformat(timespec='seconds'),
                'level': level, 'event': code}
        try:
            with self._lock, self.path.open('a', encoding='utf-8') as f:
                f.write(json.dumps(item) + '\n')
        except OSError:
            print('[WARNING] Could not write application event log.')

    def warnings(self):
        # Only WatchMonk's structured operational events, never the security audit log.
        allowed = {'collection_failed', 'quarantine_failed', 'report_delivery_failed',
                   'progress_update_failed', 'telegram_error', 'pipeline_failed',
                   'audit_write_failed', 'startup_failed', 'pipeline_interrupted',
                   'report_integrity_failed', 'telegram_timeout'}
        if not self.path.exists():
            return []
        with self._lock, self.path.open(encoding='utf-8') as f:
            recent = deque(f, maxlen=100)
        rows = []
        for line in recent:
            try:
                x = json.loads(line)
                if x.get('level') in ('WARNING', 'ERROR') and x.get('event') in allowed:
                    datetime.fromisoformat(x['timestamp_utc'])
                    rows.append(x)
            except (ValueError, TypeError, KeyError, AttributeError):
                continue
        return rows[-20:]
