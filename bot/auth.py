"""Central RBAC policy, applied to all commands and callback buttons."""
from datetime import datetime, timezone
import json
from pathlib import Path
from threading import Lock

DENIED = '403 Forbidden: Access Denied'
ADMIN = 'Administrator'
VIEWER = 'Viewer'
GUEST = 'Unauthorized'
READ = frozenset({'start', 'sysinfo', 'help', 'invalid'})
ADMIN_ONLY = frozenset({'status', 'pipeline_stop', 'configure', 'run', 'history', 'retrieve', 'checksum', 'concurrency', 'task_view', 'access_overview', 'permissions', 'rbac_demo'})

class AuditLog:
    def __init__(self, path: Path):
        self.path = path
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = Lock()

    def record(self, user_id, username, operation, reason):
        entry = {'timestamp_utc': datetime.now(timezone.utc).isoformat(timespec='seconds'),
                 'user_id': user_id, 'username': username,
                 'attempted_command': operation, 'reason': reason, 'result': 'ACCESS DENIED'}
        with self._lock, self.path.open('a', encoding='utf-8') as f:
            f.write(json.dumps(entry, ensure_ascii=True) + '\n')

class RBAC:
    def __init__(self, admins, viewers, audit):
        self.admins, self.viewers, self.audit = admins, viewers, audit

    def role(self, user_id):
        if user_id in self.admins:
            return ADMIN
        if user_id in self.viewers:
            return VIEWER
        return GUEST

    def authorize(self, user_id, username, operation, permission, private=True):
        role = self.role(user_id)
        allowed = private and (permission in READ and role in (ADMIN, VIEWER)
                               or permission in ADMIN_ONLY and role == ADMIN)
        if not allowed:
            reason = ('non-private chat' if not private else 'not whitelisted' if role == GUEST
                      else 'permission denied')
            self.audit.record(user_id, username, operation, reason)
        return allowed
