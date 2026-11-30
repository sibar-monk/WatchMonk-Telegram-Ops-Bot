"""Read only host telemetry; no hostnames, addresses or personal files."""
import platform
import sys
import psutil
from datetime import datetime, timezone


def utc_now():
    return datetime.now(timezone.utc).isoformat(timespec='seconds')


def local_now():
    return datetime.now().astimezone().strftime('%d-%b-%Y, %I:%M:%S %p %Z')


def quick_info(root, sampler=None):
    ram = sampler.read('memory') if sampler else psutil.virtual_memory()
    disk = sampler.read('disk') if sampler else psutil.disk_usage(str(root))
    return {'os': f'{platform.system()} {platform.release()}',
            'architecture': platform.machine() or 'Unknown',
            'python': platform.python_version(), 'memory_pct': ram.percent,
            'memory_used': ram.total - ram.available, 'memory_total': ram.total,
            'disk_pct': disk.percent, 'disk_used': disk.used, 'disk_total': disk.total,
            'time': local_now()}
