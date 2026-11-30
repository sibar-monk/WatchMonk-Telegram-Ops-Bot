"""Validate JSON data files, then move them into vault or quarantine."""
import json
import math
import shutil
from datetime import datetime, timezone
from pathlib import Path
from .collector import SCHEMA

FOLDERS = {'system':'system','cpu':'performance','memory':'performance','disk':'performance',
           'network':'network','processes':'processes','logs':'logs'}
FIELDS = {'timestamp_utc','category','metric','value','unit','detail'}
MAX_FILE = 5 * 1024 * 1024


def validate_file(path):
    if path.is_symlink() or not path.is_file():
        raise ValueError('Not a regular file')
    if path.suffix != '.json': raise ValueError('Unsupported file format')
    if path.stat().st_size == 0: raise ValueError('Empty file')
    if path.stat().st_size > MAX_FILE: raise ValueError('File size exceeds limit')
    try:
        data = json.loads(path.read_text(encoding='utf-8'))
    except (ValueError, UnicodeError):
        raise ValueError('Malformed JSON') from None
    if not isinstance(data, dict) or set(data) != {'category','records'}:
        raise ValueError('Invalid file structure')
    category = data['category']
    if not isinstance(category, str) or category not in SCHEMA: raise ValueError('Invalid category')
    rows = data['records']
    if not isinstance(rows, list) or not rows: raise ValueError('Missing records')
    for record in rows:
        if not isinstance(record, dict) or set(record) != FIELDS: raise ValueError('Missing or unexpected record fields')
        if record['category'] != category: raise ValueError('Category mismatch')
        metric = record['metric']
        if not isinstance(metric, str) or metric not in SCHEMA[category]: raise ValueError('Invalid metric')
        try:
            stamp = datetime.fromisoformat(record['timestamp_utc'])
            if stamp.utcoffset() != timezone.utc.utcoffset(None): raise ValueError()
        except (ValueError, TypeError): raise ValueError('Invalid UTC timestamp') from None
        unit, kind = SCHEMA[category][metric]
        if record['unit'] != unit: raise ValueError('Invalid measurement unit')
        if not isinstance(record['detail'], str) or len(record['detail']) > 100: raise ValueError('Invalid detail')
        value = record['value']
        if kind == 'text':
            if not isinstance(value, str) or not value.strip() or len(value) > 200: raise ValueError('Invalid text value')
        elif type(value) not in (int, float) or not 0 <= value <= 10**30 or not math.isfinite(value):
            raise ValueError('Invalid numeric value')
        elif kind == 'percent' and value > 100: raise ValueError('Percentage outside 0–100')
    metrics = {r['metric'] for r in rows}
    required = set(SCHEMA[category]) - ({'physical_cores','logical_cores'} if category == 'cpu' else {'cpu_time','memory'} if category == 'processes' else {'event'} if category == 'logs' else set())
    if not required <= metrics: raise ValueError('Required metric missing')
    return category, rows


def incoming_files(run_dir):
    """Snapshot eligible incoming files, retaining symlinks for safe rejection."""
    return [p for p in sorted((run_dir/'incoming').iterdir())
            if not p.is_dir() or p.is_symlink()]


def sort_one(run_dir, path):
    """Validate and move one file; return its real classification and records."""
    try:
        category, records = validate_file(path)
    except ValueError as exc:
        dest = run_dir/'quarantine'/path.name
        # Do not follow or copy a symlink's target.
        if path.is_symlink():
            path.unlink()
            dest.write_text('Unsafe symbolic link removed; target not accessed.', encoding='utf-8')
        else:
            shutil.move(str(path), str(dest))
        return None, {'file':path.name,'reason':str(exc)}, []
    dest = run_dir/'vault'/FOLDERS[category]/path.name
    dest.parent.mkdir(parents=True, exist_ok=True)
    shutil.move(str(path), str(dest))
    return category, None, records


def write_manifest(run_dir, quarantined):
    (run_dir/'quarantine'/'manifest.json').write_text(json.dumps(quarantined, indent=2), encoding='utf-8')


def sort_files(run_dir):
    """Synchronous sorting helper for callers that do not require live progress."""
    approved, quarantined, rows = [], [], []
    for path in incoming_files(run_dir):
        category, rejection, records = sort_one(run_dir, path)
        if rejection is not None: quarantined.append(rejection)
        else: approved.append(category); rows.extend(records)
    write_manifest(run_dir, quarantined)
    return approved, quarantined, rows
