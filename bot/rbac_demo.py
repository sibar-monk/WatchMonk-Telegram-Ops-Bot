"""Isolated policy exercise: fictional identities, no live operation or audit writes."""
from .auth import RBAC, ADMIN, VIEWER, GUEST, DENIED

ACTORS = {'admin': (101, 'Ops Admin'), 'viewer': (202, 'Ops Viewer'),
          'guest': (303, 'Demo Guest')}
OPERATIONS = {'sysinfo': 'System Health', 'run': 'Run Pipeline',
              'pipeline_stop': 'Stop Pipeline', 'status': 'Pipeline Status', 'task_view': 'Task Activity', 'history': 'Saved Reports',
              'retrieve': 'Get CSV Report', 'checksum': 'Reveal Checksum', 'concurrency': 'Tasks Working Together'}

class DemoAudit:
    def __init__(self): self.entries = []
    def record(self, user_id, username, operation, reason):
        self.entries.append(reason)


def exercise(actor, permission):
    if actor not in ACTORS or permission not in OPERATIONS:
        raise ValueError('Invalid demonstration selection')
    uid, name = ACTORS[actor]
    audit = DemoAudit()
    policy = RBAC({101}, {202}, audit)
    allowed = policy.authorize(uid, name, 'demo:'+permission, permission)
    return {'name': name, 'role': policy.role(uid), 'operation': OPERATIONS[permission],
            'allowed': allowed, 'message': 'Access Granted' if allowed else DENIED,
            'audit': audit.entries[0] if audit.entries else None}
