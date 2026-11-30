"""Native Telegram inline menus; no identifiers or personal names displayed."""
from telegram import InlineKeyboardButton as Button, InlineKeyboardMarkup as Markup, MessageEntity
from .auth import ADMIN
from .rbac_demo import ACTORS, OPERATIONS
from .system_info import local_now
from .telemetry import indicator, overall, NORMAL, ATTENTION, UNAVAILABLE
import time
import math
from .duration import clock_text
from pipeline.collector import CATEGORIES, LABELS, DURATIONS, TOGETHER
from pipeline.report import result_label


MAIN_MENU = ('⌂ Main Menu', 'start')
RUNNING_PIPELINE = ('↩ Running Pipeline', 'return_pipeline')


def keyboard(rows):
    """Common layout: operations first, return shortcut, then Main Menu last."""
    operations, returns, home = [], [], []
    for row in rows:
        current = []
        for label, action in row:
            if action == 'return_pipeline':
                returns = [RUNNING_PIPELINE]
            elif action in ('start', 'live:start'):
                # Preserve the callback that opens a separate message from a live panel.
                home = [(MAIN_MENU[0], action)]
            else:
                current.append((label, action))
        if current:
            operations.append(current)
    return Markup([[Button(label, callback_data=action) for label, action in row]
                   for row in operations + ([returns] if returns else []) + ([home] if home else [])])


def main_menu(role, state):
    admin = role == ADMIN
    rows = [[('📊 System Health' if admin else '📊 Health Summary','sysinfo')]]
    if admin:
        rows.extend([[('▶ Run Pipeline','configure')],
                     [('🔄 Pipeline Status','status')], [('📁 Saved Reports','history:0')],
                     [('🛡 Access Control Overview','access_overview')]])
    rows.append([('ℹ Help & Commands','help')])
    pipeline = f'\nPipeline: {state}' if admin else ''
    greeting = 'OpsAdmin' if admin else 'OpsView'
    return (f'Access: Authorized\nRole: {role}{pipeline}\n\n'
            f'Linked header: Welcome, {greeting}!\n\nSelect an operation to continue.', keyboard(rows))

def back(refresh=None):
    rows = [[('🔄 Refresh',refresh)]] if refresh else []
    rows.append([('⌂ Main Menu','start')])
    return keyboard(rows)


def bar(value):
    n = max(0,min(10,round(value/10)))
    return '■'*n+'□'*(10-n)


def health(info,state):
    def gib(x): return f'{x/1024**3:.2f}'
    return (f'📊 SYSTEM HEALTH\n\nOS: {info["os"]}\nArchitecture: {info["architecture"]}\nPython: {info["python"]}\n\n'
            f'Memory: {info["memory_pct"]:.1f}%\n{bar(info["memory_pct"])}\n{gib(info["memory_used"])} / {gib(info["memory_total"])} GiB\n\n'
            f'Disk: {info["disk_pct"]:.1f}%\n{bar(info["disk_pct"])}\n{gib(info["disk_used"])} / {gib(info["disk_total"])} GiB\n\n'
            f'Memory health: {indicator(info["memory_pct"])}\nDisk health: {indicator(info["disk_pct"])}\nOverall resource health: {overall(info["memory_pct"],info["disk_pct"])}\n\nPipeline: {state}\nHost local time: {info["time"]}\nDisk: project host volume')


def health_entities(text):
    """Native Telegram spoiler entities for the values in an Admin health panel.

    Offsets are calculated on the complete outgoing message, including any live
    pipeline header, and converted to Telegram's UTF-16 units. Labels and status
    lines remain visible. Each resource's percentage, bar and capacity form one
    spoiler. Plain text is retained for the client to reveal on click.
    """
    heading = '📊 SYSTEM HEALTH\n\n'
    start = text.find(heading)
    if start == -1:
        return []  # e.g. telemetry unavailable, with no sensitive values
    pos = start + len(heading)
    entities = []
    for label, multiline in (('OS: ', False), ('Architecture: ', False),
                             ('Python: ', False), ('Memory: ', True), ('Disk: ', True)):
        # Only search forward through the fixed health layout, not the live header.
        index = text.index(label, pos) + len(label)
        end = text.index('\n\n' if multiline else '\n', index)
        if end > index:
            entities.append(MessageEntity(MessageEntity.SPOILER, index, end-index))
        pos = end
    return MessageEntity.adjust_message_entities_to_utf_16(text, entities)


def config_menu(selected,duration,demo,maximum=3600):
    rows = [[(f'{"✅" if c in selected else "⬜"} {LABELS[c]}',f'toggle:{c}')] for c in CATEGORIES]
    rows.append([(f'🤝 Tasks Working Together ({min(90,maximum)}s)','select:together')])
    rows.append([('Select All','select:all'),('Clear All','select:none')])
    rows.extend([[(f'{"✓ " if duration==d else ""}{d} s',f'duration:{d}') for d in DURATIONS[i:i+2] if d<=maximum] for i in range(0,len(DURATIONS),2)])
    rows.append([('✏️ Custom Duration','duration:custom')])
    rows.append([(f'{"✅" if demo else "⬜"} Include harmless test files','demo')])
    rows.extend([[('▶ Run Selected Pipeline','run')],[('⌂ Main Menu','start')]])
    return (f'⚙ CONFIGURE DATA COLLECTION\n\nSelected: {len(selected)}/7\nObservation: {duration} seconds\nSampling interval: 5 seconds\n'
            f'Demo fixtures: {"ON (test run)" if demo else "OFF"}\n\nStatic information and logs are collected once.\nFor task-level concurrency, choose Tasks Working Together, then Run Selected Pipeline. It selects CPU, memory, disk and repeated process snapshots for {min(90,maximum)} seconds. You can change the duration after choosing this preset. Process names are private.',keyboard(rows))


def viewer_health(summary):
    explanations = {NORMAL:'Monitored resources are within acceptable limits.',
                    ATTENTION:'Please notify your administrator.',
                    UNAVAILABLE:'Health information is temporarily unavailable.'}
    icons = {NORMAL:'🟢',ATTENTION:'🟠',UNAVAILABLE:'⚪'}
    return f'📊 RESOURCE HEALTH SUMMARY\n\n{icons[summary]} {summary}\n{explanations[summary]}\n\nRestricted monitoring · Periodic summary'


def concurrency_statistics(stats):
    if not stats:
        return 'Task activity was not recorded for this earlier report.'
    return f'Did task groups work together? {"Yes" if stats["overlap_detected"] else "Not in this run"}'


def concurrency_summary(receipt):
    stats = receipt.get('concurrency')
    lines = ['🤝 TASKS WORKING TOGETHER', 'Collection results: '+result_label(receipt)]
    if not stats:
        return '\n\n'.join(lines+[concurrency_statistics(stats)])
    for group in stats['groups']:
        lines.append(f'{group["name"]}: {group["state"]}')
    lines += [concurrency_statistics(stats),
              'One pipeline can collect several kinds of data at the same time. The lock prevents a second pipeline, not the tasks inside the first. Concurrent tasks can wait for samples independently.']
    return '\n\n'.join(lines)


def task_view(pipeline):
    if not pipeline.lock.locked():
        return 'No pipeline is running. Open Saved Reports to see completed task activity.'
    return '📊 TASK ACTIVITY\n\n'+collection_progress(pipeline)+'\n\nThis view shows real task activity; it does not start another pipeline.'


def progress_controls(stop_token=None):
    # Always open other operations separately from the original progress message.
    return keyboard([[('📊 Task Activity','live:tasks')],
                     [('📊 System Health','live:sysinfo'),('🔄 Pipeline Status','live:status')],
                     [('📁 Saved Reports','live:history')]] + stop_rows(stop_token) + [[('⌂ Main Menu','live:start')]])


def status_controls():
    return keyboard([[('📊 Task Activity','task:activity')],
                     [('🔄 Refresh Status','status')],[MAIN_MENU]])


def task_controls():
    return keyboard([[('🔄 Refresh Task Activity','task:activity')],[('‹ Pipeline Status','status')],[MAIN_MENU]])


def stop_rows(token):
    return [[('■ Stop Pipeline',f'pipeline_stop:{token}')]] if token else []


def with_pipeline_return(markup,stop_token=None):
    """Only called for verified administrators; navigation never starts a run."""
    rows = [[(b.text,b.callback_data) for b in row if not b.callback_data.startswith('pipeline_stop:')] for row in markup.inline_keyboard] if markup else []
    return keyboard(rows + stop_rows(stop_token) + [[RUNNING_PIPELINE]])


def collection_progress(pipeline):
    groups = {'Performance': ('cpu','memory','disk','network'),
              'Investigation': ('processes','logs'), 'Static information': ('system',)}
    lines = []
    for name, categories in groups.items():
        chosen = [c for c in categories if c in pipeline.task_states]
        if not chosen: continue
        lines.append(f'{name} Tasks — {pipeline.groups.get(name, "Pending")}')
        lines.extend(f'  {LABELS[c]}: {pipeline.task_states[c]}' for c in chosen)
    if not lines: lines.append('Preparing selected tasks…')
    return '\n'.join(lines + ['',concurrency_statistics(pipeline.timing.snapshot())])


def countdown(pipeline):
    if pipeline.duration is None: return "Preparing observation…"
    elapsed = pipeline.observation_time()
    remaining = max(0, math.ceil(pipeline.duration-elapsed))
    if pipeline.stop_event.is_set(): return f"Stop requested · Elapsed: {clock_text(elapsed)} · Finalizing collected data"
    if not pipeline.collecting: return f"Observation ended · Actual: {clock_text(elapsed)}"
    if pipeline.observation_started is None: return f"Selected observation: {clock_text(pipeline.duration)} · Preparing"
    return f"Observation: {clock_text(pipeline.duration)} · Elapsed: {clock_text(elapsed)} · Remaining: {clock_text(remaining)}"


def overhead(pipeline):
    active = [LABELS[c] for c,state in pipeline.task_states.items() if state in ('Collecting','Waiting for next sample','Sampled')]
    return (f'▶ RUNNING PIPELINE · LIVE\n{pipeline.stage} · {pipeline.detail}\n'
            + countdown(pipeline)+'\nActive tasks: '+(', '.join(active) or 'None at this stage'))


def with_overhead(text, header):
    return f'{header}\n\n━━━━━━━━━━━━━━━━\n\n{text}'


def progress_text(pipeline, demo, stage, detail):
    return (f'WatchMonk · {"DEMO RUN" if demo else "PIPELINE"}\n\n'
            f'{stage}\nCurrent operation: {detail}\n\n'
            f'{countdown(pipeline)}\n\n{collection_progress(pipeline)}\n\n'
            'Explore any option below. Current progress stays above your selected operation.')


def pipeline_status(pipeline):
    running = pipeline.lock.locked()
    text = (f'🔄 PIPELINE STATUS\n\nService: ONLINE\nPipeline: {pipeline.state}\n'
            f'Active pipelines: {int(running)}\nMutex: {"LOCKED" if running else "UNLOCKED"}')
    if running:
        text += f'\nElapsed: {max(0,time.monotonic()-pipeline.started):.1f} s'
        if pipeline.duration is not None: text += f'\nObservation duration: {pipeline.duration} s'
        text += f'\n\n{pipeline.stage}\n{pipeline.detail}\n{collection_progress(pipeline)}'
    else: text += '\nReady for a new execution.\nSee Saved Reports for saved task activity records.'
    return text


def duration_prompt(target,maximum):
    return (f'⏱ CUSTOM {target.upper()} DURATION\n\nType a duration in this chat (e.g. 90 sec, 5 min, 1 hour). A number alone means seconds.\nAllowed: 5–{maximum} seconds.\nUse /cancel to cancel this input.', keyboard([[('‹ Back','configure')],[MAIN_MENU]]))


def help_text(role):
    text = 'ℹ HELP & COMMANDS\n\n/start — Main menu\n/help — This guide'
    if role == ADMIN:
        text += ('\n/sysinfo — Detailed host health (tap concealed values to reveal)\n/status — Pipeline state and stage'
                 '\n/run_pipeline — Start default report (30 seconds or configured lower maximum)\n/history — Your previous reports\n/pipeline — Return to running pipeline\n\n'
                 'Use Run Pipeline, then Tasks Working Together to select a real concurrent collection preset. During collection, tap Task Activity. '
                 'Use Running Pipeline on any administrator screen to open a current live view without replacing the original progress message. A second run is rejected while the first is active. Choose a preset or Custom Duration for the pipeline. Type a duration only when prompted; /cancel cancels input. Stop Pipeline safely finalizes collected data. System Health refreshes while the pipeline runs. '
                 'Reports arrive automatically; Saved Reports preserves measured task activity records. Access Control Overview includes a permission matrix and an isolated RBAC demonstration.')
    else:
        text += '\n/sysinfo — Restricted health summary\n\nSummary updates every 5 minutes; requests are limited to once per minute.'
    return text+'\n\nOnly private chats are supported. No personal identifiers are displayed.'


def history_menu(items,page,more):
    rows = []
    lines = ['📁 SAVED REPORTS','Your completed reports (UTC)']
    for i,m in enumerate(items,1):
        from datetime import datetime
        date = datetime.strptime(m['run_id'][:15],'%Y%m%d_%H%M%S').strftime('%d-%b-%Y %H:%M:%S')
        label = 'Demo · ' if m['demo'] else ''
        lines.append(f'{i}. {date} · {label}{m["record_count"]} records · {m["delivery"]}' + (' · Stopped early (partial)' if m.get('stopped_early') else ''))
        rows.append([(f'📥 Get CSV Report {i} · {date}',f'get:{m["run_id"]}')])
        rows.append([(f'📊 Tasks Working Together {i}',f'concurrency:{m["run_id"]}')])
    if not items: lines.append('No completed reports on this page.')
    nav=[]
    if page: nav.append(('‹ Previous',f'history:{page-1}'))
    if more: nav.append(('Next ›',f'history:{page+1}'))
    if nav: rows.append(nav)
    rows.append([('⌂ Main Menu','start')])
    return '\n\n'.join(lines),keyboard(rows)


def report_controls(run_id, reveal=False):
    return keyboard([[('📥 Get CSV Report',f'get:{run_id}')],
                     [('🙈 Hide SHA-256 Checksum' if reveal else '👁 Reveal SHA-256 Checksum',
                       f'{"hide" if reveal else "reveal"}:{run_id}')],
                     [('📊 Tasks Working Together',f'concurrency:{run_id}')],
                     [('📁 Saved Reports','history:0')], [('⌂ Main Menu','start')]])


def access_overview():
    return ('🛡 ACCESS CONTROL OVERVIEW\n\n'
            'Level 1 — Administrator (Ops Admin)\nFull access: monitoring, data collection and own reports.\n\n'
            'Level 2 — Viewer (Ops Viewer)\nLimited access: cached overall resource health summary and help only.\n\n'
            'Level 3 — Unauthorized\nNo access: requests are denied and privately audited.\n\n'
            'Actual identities are never displayed.',
            keyboard([[('View Permission Matrix','permissions')], [('Run RBAC Demonstration','rbac_demo')], [('⌂ Main Menu','start')]]))


def permission_matrix():
    return ('📋 PERMISSION MATRIX\n\n'
            'Operation | Admin / Viewer / Guest\n'
            'Main menu · ✓ / ✓ / ✗\n'
            'Health summary · ✓ / ✓ / ✗\nDetailed telemetry · ✓ / ✗ / ✗\n'
            'Pipeline status · ✓ / ✗ / ✗\n'
            'Help · ✓ / ✓ / ✗\n'
            'Configure, run and stop · ✓ / ✗ / ✗\nTask Activity · ✓ / ✗ / ✗\n'
            'Own reports, checksum and task activity · ✓ / ✗ / ✗\n'
            'Access overview and demo · ✓ / ✗ / ✗\n\n'
            '✓ Allowed    ✗ Denied\nEvery command and callback is checked independently.',
            keyboard([[('Run RBAC Demonstration','rbac_demo')], [('‹ Access Control Overview','access_overview')], [('⌂ Main Menu','start')]]))


def demo_menu(actor='admin', result=None):
    text = ('🧪 RBAC DEMONSTRATION\nFictional users · Isolated policy test\n\n'
            f'Selected: {ACTORS[actor][1]}\nChoose a user and an operation. No real roles or permissions change; '
            'no real system operation is performed.\n')
    if result:
        text += (f'\nTest operation: {result["operation"]}\nRole: {result["role"]}\n'
                 f'Result: {result["message"]}\n'
                 + (f'Simulated audit: {result["audit"]} (not written to live log)' if result['audit'] else 'Simulated audit: no denial'))
    if actor == 'viewer' and result and result['operation'] == OPERATIONS['sysinfo'] and result['allowed']:
        text += ('\n\nVIEWER HEALTH PREVIEW · Demo only (NORMAL example)\n\n' + viewer_health(NORMAL)
                 + '\n\nActual Viewer has only the Main Menu button. The buttons below belong to the Admin demonstration.')
    rows = [[(f'{"✓ " if key == actor else ""}{name}', f'rbac_demo:{key}')] for key, (_,name) in ACTORS.items()]
    rows += [[(label, f'rbac_test:{actor}:{key}')] for key,label in OPERATIONS.items()]
    rows += [[('‹ Access Control Overview','access_overview')], [('⌂ Main Menu','start')]]
    return text, keyboard(rows)

