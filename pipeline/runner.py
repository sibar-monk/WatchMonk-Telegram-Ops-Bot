"""Single-service mutex, async sampling and background file operations."""
import asyncio
from datetime import datetime, timezone
from pathlib import Path
import shutil
import time
from uuid import uuid4
from .collector import CATEGORIES, DEFAULT, DURATIONS, INTERVAL, collect
from .vault import incoming_files, sort_one, write_manifest
from .report import atomic_json, write_report, metadata
from .concurrency import CollectionTiming
from bot.duration import valid_duration, MAX_DURATION

STAGES = ('Stage 1/3 Scraping', 'Stage 2/3 Vault Sorting', 'Stage 3/3 Complete')
SORT_DISPLAY_SECONDS = 1.5  # asynchronous reading time per actual file result
FINAL_DISPLAY_SECONDS = 1.5  # reading time for actual report milestones
EXPECTED_FIXTURES = {'demo_empty.json': 'Empty file',
                     'demo_malformed.json': 'Malformed JSON',
                     'demo_unsupported.txt': 'Unsupported file format'}


async def worker(fn, *args):
    """Keep waiting for a worker to stop before releasing the pipeline lock on cancellation."""
    task = asyncio.create_task(asyncio.to_thread(fn, *args))
    try:
        return await asyncio.shield(task)
    except asyncio.CancelledError:
        while not task.done():
            try: await asyncio.shield(task)
            except asyncio.CancelledError: continue
            except Exception: break
        if task.done() and not task.cancelled(): task.exception()
        raise


class Pipeline:
    def __init__(self, root, events, interval=INTERVAL, collector=collect, max_duration=MAX_DURATION):
        self.root = root
        self.workspace = root/'workspace'
        self.events = events
        self.interval = interval  # production always 5; tests may inject a shorter interval
        self.collector = collector
        self.max_duration = max_duration
        self.stop_event = asyncio.Event()
        self.run_token = None
        self.observation_started = None
        self.observation_elapsed = None
        self.collecting = False
        self.lock = asyncio.Lock()
        self.stage = ''
        self.detail = ''
        self.started = None
        self.duration = None
        self.groups = {}
        self.task_states = {}
        self.timing = CollectionTiming()
        self.workspace.mkdir(parents=True, exist_ok=True)
        (self.workspace/'runs').mkdir(exist_ok=True)

    @property
    def state(self): return 'RUNNING' if self.lock.locked() else 'IDLE'

    async def reserve(self):
        # No yielding between check and acquiring an unlocked asyncio.Lock.
        if self.lock.locked(): return False
        await self.lock.acquire()
        self.stop_event.clear()
        self.run_token = uuid4().hex[:12]
        self.observation_started = self.observation_elapsed = None
        self.collecting = True
        self.stage, self.detail = STAGES[0], 'Preparing collection…'
        self.started = time.monotonic()
        self.duration = None
        self.groups = {}
        self.task_states = {}
        self.timing = CollectionTiming()
        return True

    def release(self):
        self.stage = self.detail = ''
        self.started = self.duration = None
        self.groups = {}
        self.task_states = {}
        self.timing = CollectionTiming()
        self.collecting = False
        self.run_token = None
        self.lock.release()

    def request_stop(self, token):
        if not self.lock.locked() or not self.collecting or self.stop_event.is_set() or token != self.run_token: return False
        self.stop_event.set()
        return True

    async def wait_until(self, deadline):
        if self.stop_event.is_set(): return False
        delay = max(0, deadline - time.monotonic())
        if delay:
            try: await asyncio.wait_for(self.stop_event.wait(), delay)
            except asyncio.TimeoutError: pass
        return not self.stop_event.is_set()

    def observation_time(self):
        if self.observation_elapsed is not None: return self.observation_elapsed
        if self.observation_started is None: return 0
        return max(0, time.monotonic()-self.observation_started)

    def recover(self):
        """After a restart, mark unfinished executions as interrupted; preserve all files."""
        for d in (self.workspace/'runs').iterdir():
            if not d.is_dir() or d.is_symlink(): continue
            try:
                m = metadata(d)
                if m.get('result') == 'Running':
                    m['result'] = 'Interrupted'
                    atomic_json(d/'receipt.json', m)
                    self.events.write('WARNING','pipeline_interrupted')
                elif m.get('delivery') == 'Pending':
                    m['delivery'] = 'Unknown'
                    atomic_json(d/'receipt.json', m)
            except (OSError, ValueError, TypeError): continue

    async def execute(self, owner, categories, duration, demo, progress):
        """Caller owns mutex until execute and delivery both finish."""
        if not self.lock.locked(): raise RuntimeError('Pipeline not reserved')
        if not categories or any(c not in CATEGORIES for c in categories) or not valid_duration(duration,self.max_duration):
            raise ValueError('Invalid pipeline selection')
        categories = tuple(c for c in CATEGORIES if c in categories)
        run_id = datetime.now(timezone.utc).strftime('%Y%m%d_%H%M%S')+'_'+uuid4().hex[:8]
        d = self.workspace/'runs'/run_id
        d.mkdir()
        for name in ('incoming','vault','quarantine','reports'): (d/name).mkdir()
        start = time.monotonic()
        m = {'run_id':run_id,'owner_id':owner,'result':'Running','delivery':'Not ready', 'duration':duration,
             'demo':demo,'requested_categories':list(categories)}
        atomic_json(d/'receipt.json', m)
        self.duration = duration
        records = {c: [] for c in categories}
        self.task_states = {c:'Pending' for c in categories}
        failed = set()
        async def update(stage, detail):
            self.stage, self.detail = stage, detail
            await progress(stage, detail)
        async def sample(category):
            self.task_states[category] = 'Collecting'
            try:
                data = await worker(self.collector, category, self.root, self.events)
                if not data: raise ValueError('No data')
                records[category].extend(data)
                # Persist partial data each sample, including before an interruption.
                await worker(atomic_json, d/'incoming'/f'{category}.json', {'category':category,'records':records[category]})
            except Exception:
                failed.add(category)
                self.events.write('WARNING','collection_failed')
            self.task_states[category] = 'Warning' if category in failed else 'Sampled'
        try:
            await update(STAGES[0], 'Collecting selected infrastructure information…')
            # Static metadata only once. Two independent groups when selected:
            # regular lightweight samples, and a bounded detailed investigation.
            if 'system' in categories and not self.stop_event.is_set():
                name = 'Static information'
                self.groups[name] = 'Active'
                self.timing.begin(name)
                try:
                    await sample('system')
                    self.task_states['system'] = 'Warning' if 'system' in failed else 'Collected'
                    self.groups[name] = 'Complete with warnings' if 'system' in failed else 'Complete'
                except BaseException:
                    self.groups[name] = 'Interrupted'
                    raise
                finally:
                    self.timing.finish(name, self.groups[name])
            dynamic = tuple(c for c in categories if c in ('cpu','memory','disk','network'))
            investigation = tuple(c for c in categories if c in ('processes','logs'))
            repeating = bool(dynamic or 'processes' in investigation)
            if repeating: self.observation_started = time.monotonic()
            clock = self.observation_started
            async def group(name, selected, periodic):
                self.groups[name] = 'Active'
                self.timing.begin(name)
                try:
                    if periodic:
                        ticks = duration//INTERVAL
                        for index in range(ticks+1):
                            for c in selected: self.task_states[c] = 'Waiting for next sample' 
                            if not await self.wait_until(clock+index*self.interval): break
                            for c in selected: await sample(c)
                            await update(STAGES[0], f'Observation samples: {index+1}/{ticks+1}')
                    else:
                        # Logs are a one-time snapshot. Repeated process snapshots
                        # show how running workloads change during observation.
                        if 'logs' in selected and not self.stop_event.is_set(): await sample('logs')
                        if 'processes' in selected:
                            for index in range(duration//INTERVAL+1):
                                self.task_states['processes'] = 'Waiting for next sample'
                                if not await self.wait_until(clock+index*self.interval): break
                                await sample('processes')
                                if not dynamic:
                                    await update(STAGES[0], f'Observation samples: {index+1}/{duration//INTERVAL+1}')
                    if self.stop_event.is_set():
                        for c in selected: self.task_states[c] = 'Stopped (partial data)' if records[c] else 'Stopped (no data)'
                        self.groups[name] = 'Stopped'
                    else:
                        for c in selected: self.task_states[c] = 'Warning' if c in failed else 'Collected'
                        self.groups[name] = 'Complete with warnings' if any(c in failed for c in selected) else 'Complete'
                except BaseException:
                    self.groups[name] = 'Interrupted'
                    raise
                finally:
                    self.timing.finish(name, self.groups[name])
            tasks = []
            if dynamic: tasks.append(asyncio.create_task(group('Performance',dynamic,True)))
            if investigation: tasks.append(asyncio.create_task(group('Investigation',investigation,False)))
            try:
                if tasks: await asyncio.gather(*tasks)
                if repeating and not self.stop_event.is_set():
                    # Non-multiples of five retain the exact selected observation window.
                    await self.wait_until(clock+duration*self.interval/INTERVAL)
            finally:
                # Do not proceed to sorting or release mutex with a worker still writing.
                for task in tasks:
                    if not task.done(): task.cancel()
                if tasks: await asyncio.gather(*tasks,return_exceptions=True)
            self.collecting = False
            self.observation_elapsed = self.observation_time()
            stopped = self.stop_event.is_set()
            m['stopped_early'] = stopped
            m['observation_elapsed'] = self.observation_elapsed
            m['concurrency'] = self.timing.snapshot()
            atomic_json(d/'receipt.json', m)
            await update(STAGES[0], 'Stop requested. Finalizing collected data…' if stopped else 'Selected collection groups finished.')
            copied_demo = set()
            if demo:
                for src in sorted((self.root/'demo_files').iterdir()):
                    if src.is_file() and not src.is_symlink():
                        name = f'demo_{src.name}'
                        await worker(shutil.copyfile, src, d/'incoming'/name)
                        copied_demo.add(name)
            files = await worker(incoming_files, d)
            approved, quarantined, rows = [], [], []
            total = len(files)
            # Accelerated test sampling also accelerates display pauses.
            display_pause = SORT_DISPLAY_SECONDS * min(1, self.interval / INTERVAL)
            def counts(done):
                return (f'Files sorted: {done}/{total} · Awaiting: {total-done}\n'
                        f'Vault: {len(approved)} · Quarantine: {len(quarantined)}')
            def display_name(path):
                return ''.join(c for c in path.name if c.isprintable())[:100]
            await update(STAGES[1], counts(0) +
                         (f'\nValidating: {display_name(files[0])}' if files else '\nNo incoming files'))
            for index, file in enumerate(files, 1):
                category, rejection, records = await worker(sort_one, d, file)
                if rejection is not None:
                    quarantined.append(rejection)
                    outcome = 'Quarantine'
                else:
                    approved.append(category)
                    rows.extend(records)
                    outcome = 'Vault'
                next_file = (f'\nNext: {display_name(files[index])}' if index < total else '')
                await update(STAGES[1], counts(index) +
                             f'\n{display_name(file)} → {outcome}' + next_file)
                # Yield to other bot operations while this real result stays readable.
                await asyncio.sleep(display_pause)
            await worker(write_manifest, d, quarantined)
            expected_count = sum(r['file'] in copied_demo and EXPECTED_FIXTURES.get(r['file']) == r['reason']
                                 for r in quarantined)
            missing = [c for c in categories if c not in approved]
            m.update(approved_categories=list(dict.fromkeys(approved)), missing_categories=missing,
                     approved_count=len(approved), quarantine_count=len(quarantined),
                     expected_quarantine_count=expected_count,
                     collection_warnings=sorted(failed), record_count=0)
            if not rows:
                m.update(result='Stopped (no usable data)' if stopped else 'Failed', elapsed=time.monotonic()-start)
                atomic_json(d/'receipt.json', m)
                self.events.write('ERROR','pipeline_failed')
                return None, m
            # Stage 3 title is required; detail describes finalization still in progress.
            await update(STAGES[2], counts(total) + '\nGenerating CSV and calculating SHA-256…')
            path, digest, count = await worker(write_report,d,rows)
            await update(STAGES[2], counts(total) + f'\nCSV generated: {count} records · SHA-256 calculated')
            await asyncio.sleep(FINAL_DISPLAY_SECONDS * min(1, self.interval / INTERVAL))
            m.update(result='Stopped early (partial report)' if stopped else 'Completed with warnings' if missing or failed or quarantined else 'Successful',
                     delivery='Pending', record_count=count, sha256=digest, elapsed=time.monotonic()-start)
            atomic_json(d/'receipt.json', m)
            await update(STAGES[2], counts(total) + f'\nCSV ready: {count} records · Checking saved file integrity…')
            return path, m
        except asyncio.CancelledError:
            if m['result']=='Running':
                m['result']='Interrupted'
                m['concurrency'] = self.timing.snapshot()
                atomic_json(d/'receipt.json', m)
            raise
        except Exception:
            m.update(result='Failed', elapsed=time.monotonic()-start, concurrency=self.timing.snapshot())
            atomic_json(d/'receipt.json', m)
            self.events.write('ERROR','pipeline_failed')
            raise
