"""Atomic report writing, byte-level SHA-256, private per-admin history."""
import csv
import hashlib
from html import escape
import json
import re
from pathlib import Path
from .collector import CATEGORIES, LABELS

RUN_PATTERN = re.compile(r'\d{8}_\d{6}_[a-f0-9]{8}')
COLUMNS = ('timestamp_utc','category','metric','value','unit','detail')


def atomic_json(path, data):
    temp = path.with_suffix(path.suffix + '.tmp')
    temp.write_text(json.dumps(data, indent=2, ensure_ascii=True), encoding='utf-8')
    temp.replace(path)


def checksum(path):
    h = hashlib.sha256()
    with path.open('rb') as f:
        for block in iter(lambda: f.read(65536), b''): h.update(block)
    return h.hexdigest()


def csv_safe(value):
    # Prevent spreadsheet formula injection in text fields.
    if isinstance(value, str) and value.lstrip().startswith(('=', '+', '-', '@')):
        return "'" + value
    if isinstance(value, str): return value.replace('\r',' ').replace('\n',' ').replace('\t',' ')
    return value


def write_report(run_dir, rows):
    path = run_dir/'reports'/f'ops_report_{run_dir.name}.csv'
    temp = path.with_suffix('.tmp')
    ordered = sorted(rows, key=lambda r: (CATEGORIES.index(r['category']), r['timestamp_utc'], r['metric'], r['detail']))
    with temp.open('w', newline='', encoding='utf-8-sig') as f:
        writer = csv.DictWriter(f, fieldnames=COLUMNS)
        writer.writeheader()
        for r in ordered: writer.writerow({k: csv_safe(r[k]) for k in COLUMNS})
    temp.replace(path)
    return path, checksum(path), len(ordered)


def public_filename(run_id):
    # Random UUID suffix only: no timestamp or Telegram/account identifier.
    if not RUN_PATTERN.fullmatch(run_id): raise ValueError('Invalid report reference')
    return f'ops_report_{run_id.rsplit("_", 1)[-1]}.csv'


def metadata(run_dir):
    return json.loads((run_dir/'receipt.json').read_text(encoding='utf-8'))


def get_report(workspace, run_id, owner):
    if not isinstance(run_id, str) or not RUN_PATTERN.fullmatch(run_id): return None
    d = workspace/'runs'/run_id
    if d.is_symlink(): return None
    try:
        m = metadata(d)
        path = d/'reports'/f'ops_report_{run_id}.csv'
        if m['owner_id'] != owner or m['result'] not in ('Successful','Completed with warnings','Stopped early (partial report)') or m.get('delivery') == 'Pending' or not path.is_file() or path.is_symlink(): return None
        return path, m
    except (OSError, ValueError, TypeError, KeyError): return None


def history(workspace, owner, page=0, size=5):
    runs = workspace/'runs'
    if not runs.exists(): return [], False
    found = []
    for d in sorted(runs.iterdir(), reverse=True):
        r = get_report(workspace, d.name, owner)
        if r: found.append(r[1])
        if len(found) > (page+1)*size: break
    return found[page*size:(page+1)*size], len(found) > (page+1)*size


def result_label(m):
    """User-facing outcome; keep legacy receipt codes and retrieval compatible."""
    result = m['result']
    if m.get('delivery') == 'Integrity failed':
        return 'Report Integrity Check Failed'
    if result == 'Successful':
        return 'Completed Successfully'
    if result == 'Stopped (no usable data)':
        return 'Stopped early — No usable data'
    if result == 'Failed':
        return 'Execution Failed'
    if result == 'Completed with warnings':
        total = m.get('quarantine_count', 0)
        expected = m.get('expected_quarantine_count', 0)
        if m.get('missing_categories') or m.get('collection_warnings'):
            return 'Completed with Collection Warnings'
        if total and 0 <= expected < total:
            return 'Completed — Invalid Files Quarantined'
        if total and expected == total and m.get('demo'):
            return 'Completed Successfully — Quarantine Verified'
    return result


def caption(m):
    categories = ', '.join(LABELS.get(x, x) for x in m['approved_categories']) or 'None'
    missing = ', '.join(LABELS.get(x, x) for x in m['missing_categories']) or 'None'
    return (f"{'🧪 DEMONSTRATION RUN · Test fixtures included' if m['demo'] else '📄 WatchMonk · Collection Results'}\n"
            f"Result: {result_label(m)}\nRequested by: Ops Admin\n"
            f"Collected: {categories}\nUnavailable: {missing}\n"
            f"Collection warnings: {', '.join(LABELS.get(x,x) for x in m.get('collection_warnings',[])) or 'None'}\n"
            f"Total records: {m['record_count']}\nApproved files: {m['approved_count']}\n"
            f"Quarantined files: {m['quarantine_count']}\n" +
            (f"Expected test-file rejections: {m['expected_quarantine_count']}\n" if m.get('expected_quarantine_count') else '') +
            f"Observation duration: {m['duration']} s\n" +
            (f"Actual observation: {m['observation_elapsed']:.1f} s\n" if 'observation_elapsed' in m else '') +
            f"Execution duration: {m['elapsed']:.2f} s\nSHA-256 checksum:\n{m['sha256']}")


def formatted_caption(m, reveal=False):
    """Retain the complete digest in the Telegram caption even when concealed."""
    body, digest = caption(m).rsplit('\n', 1)
    value = escape(digest)
    if not reveal:
        value = '<tg-spoiler>' + value + '</tg-spoiler>'
    return escape(body) + '\n' + value
