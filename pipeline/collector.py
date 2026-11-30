"""Collect only predefined metrics from the local host using psutil."""
from datetime import datetime, timezone
import platform
import time
import re
import psutil
from pathlib import Path

CATEGORIES = ('system', 'cpu', 'memory', 'disk', 'network', 'processes', 'logs')
LABELS = dict(zip(CATEGORIES, ('System Information', 'CPU', 'Memory', 'Disk', 'Network', 'Processes', 'Application Logs')))
DEFAULT = CATEGORIES[:4]
TOGETHER = ('cpu', 'memory', 'disk', 'processes')
DURATIONS = (15, 30, 60, 90)
INTERVAL = 5
# Metric -> (unit, value type), used by collector and vault.
SCHEMA = {
 'system': {'os': ('', 'text'), 'architecture': ('', 'text'), 'python_version': ('', 'text'), 'uptime': ('s', 'number')},
 'cpu': {'utilization': ('%', 'percent'), 'physical_cores': ('count', 'number'), 'logical_cores': ('count', 'number')},
 'memory': {'total': ('GiB','number'), 'used': ('GiB','number'), 'available': ('GiB','number'), 'utilization': ('%','percent')},
 'disk': {'total': ('GiB','number'), 'used': ('GiB','number'), 'available': ('GiB','number'), 'utilization': ('%','percent')},
 'network': {'bytes_sent': ('bytes','number'), 'bytes_received': ('bytes','number'), 'packets_sent': ('count','number'), 'packets_received': ('count','number')},
 'processes': {'running_count': ('count','number'), 'cpu_time': ('s','number'), 'memory': ('%','percent')},
 'logs': {'warning_count': ('count','number'), 'event': ('','text')},
}

def now():
    return datetime.now(timezone.utc).isoformat(timespec='seconds')


def row(category, metric, value, timestamp, detail=''):
    return {'timestamp_utc': timestamp, 'category': category, 'metric': metric,
            'value': value, 'unit': SCHEMA[category][metric][0], 'detail': detail}


def safe_name(name):
    # Only executable basename, no paths, command lines or account names.
    name = str(name).replace('\\', '/').rsplit('/', 1)[-1]
    return re.sub(r'[^\w .()\-]', '_', name)[:80] or 'unknown'


def collect(category, root, events, sampler=None):
    t = now()
    def r(metric, value, detail=''):
        return row(category, metric, value, t, detail)
    def gib(n): return round(n / 1024**3, 3)
    if category == 'system':
        return [r('os', f'{platform.system()} {platform.release()}'), r('architecture', platform.machine() or 'Unknown'),
                r('python_version', platform.python_version()), r('uptime', round(max(0, time.time()-psutil.boot_time()), 2))]
    if category == 'cpu':
        result = [r('utilization', psutil.cpu_percent(interval=0.15))]
        for metric, logical in [('physical_cores', False), ('logical_cores', True)]:
            n = psutil.cpu_count(logical=logical)
            if n is not None: result.append(r(metric, n))
        return result
    if category == 'memory':
        m = sampler.read('memory') if sampler else psutil.virtual_memory()
        return [r('total', gib(m.total)), r('used', gib(m.total-m.available)), r('available', gib(m.available)), r('utilization', m.percent)]
    if category == 'disk':
        d = sampler.read('disk') if sampler else psutil.disk_usage(str(root))
        return [r('total', gib(d.total)), r('used', gib(d.used)), r('available', gib(d.free)), r('utilization', d.percent)]
    if category == 'network':
        n = psutil.net_io_counters()
        if n is None: raise RuntimeError('Network counters unavailable')
        return [r('bytes_sent', n.bytes_sent), r('bytes_received', n.bytes_recv), r('packets_sent', n.packets_sent), r('packets_received', n.packets_recv)]
    if category == 'processes':
        # Count all visible processes; at most 10 by memory usage for detail.
        count = len(psutil.pids())
        candidates = []
        for p in psutil.process_iter(['name', 'cpu_times', 'memory_percent'], ad_value=None):
            try:
                x = p.info
                if x['memory_percent'] is not None and x['cpu_times'] is not None:
                    candidates.append((x['memory_percent'], safe_name(x['name'] or 'unknown'), x['cpu_times'].user + x['cpu_times'].system))
            except (psutil.NoSuchProcess, psutil.AccessDenied):
                continue
        result = [r('running_count', count)]
        for mem, name, cpu in sorted(candidates, reverse=True)[:10]:
            result.extend([r('cpu_time', round(cpu, 3), name), r('memory', round(mem, 3), name)])
        return result
    if category == 'logs':
        entries = events.warnings()
        return [r('warning_count', len(entries))] + [row('logs','event',x['event'],x['timestamp_utc'], x['level']) for x in entries]
    raise ValueError('Unsupported category')
