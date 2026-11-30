"""Event-driven controller; command/callback authorization before any operation."""
import asyncio
import time
from pathlib import Path
from .duration import parse_duration, valid_duration
from telegram import Update, BotCommand, Message
from telegram.error import BadRequest, NetworkError, TimedOut, RetryAfter, TelegramError
from telegram.ext import Application, CommandHandler, CallbackQueryHandler, MessageHandler, filters
from .auth import RBAC, AuditLog, DENIED, ADMIN
from .events import EventLog
from .system_info import quick_info
from .telemetry import ResourceSampler, ViewerSummary, RATE_LIMIT
from functools import partial
from . import ui
from .rbac_demo import ACTORS, OPERATIONS, exercise
from pipeline.collector import DEFAULT, CATEGORIES, DURATIONS, TOGETHER, collect, INTERVAL, LABELS
from pipeline.runner import Pipeline, worker, STAGES, FINAL_DISPLAY_SECONDS
from pipeline.report import formatted_caption, atomic_json, checksum, get_report, history, public_filename, result_label

CONFLICT = '409 Conflict: Pipeline already running'
COMMANDS = {'start':'start','sysinfo':'sysinfo','status':'status','help':'help',
            'run_pipeline':'run','history':'history','pipeline':'task_view','cancel':'configure'}


def callback_permission(data):
    # Exact allowlist; live progress navigation is administrator-only even for shared operations.
    if data == 'return_pipeline': return 'task_view'
    if data in ('live:tasks','task:activity'): return 'task_view'
    if data in ('live:sysinfo','live:status','live:history','live:start'): return 'task_view'
    if data in ('start','sysinfo','status','help'): return data
    if data in ('configure','demo') or data.startswith(('toggle:','select:','duration:')): return 'configure'
    if data == 'run': return 'run'
    if data.startswith('pipeline_stop:'): return 'pipeline_stop'
    if data.startswith('history:'): return 'history'
    if data.startswith('get:'): return 'retrieve'
    if data.startswith('concurrency:'): return 'concurrency'
    if data.startswith(('reveal:','hide:')): return 'checksum'
    if data in ('access_overview','permissions'): return data
    if data == 'rbac_demo' or data.startswith(('rbac_demo:','rbac_test:')): return 'rbac_demo'
    return 'unknown'  # default deny unknown buttons, including for admins


class Controller:
    def __init__(self, settings):
        self.settings = settings
        assets = Path(__file__).resolve().parents[1] / "assets"
        self.header_images = {
            ADMIN: assets / "watchmonk-header-admin.png",
            "Viewer": assets / "watchmonk-header-viewer.png",
            "Unauthorized": assets / "watchmonk-header-denied.png",
        }
        self.events = EventLog(settings.root/'logs'/'application.log')
        self.auth = RBAC(settings.admins, settings.viewers, AuditLog(settings.root/'logs'/'security_audit.log'))
        self.sampler = ResourceSampler(settings.root)
        self.viewer_summary = ViewerSummary(self.sampler)
        self.summary_task = None
        self.health_refresh_interval = 5
        self.pipeline = Pipeline(settings.root,self.events,collector=partial(collect,sampler=self.sampler),max_duration=settings.max_duration)
        self.pipeline.recover()
        self.progress_panel = None
        self.progress_lock = asyncio.Lock()
        self.active_views = {}  # latest text operation per authorized private chat, during this run

    def stop_token(self):
        return self.pipeline.run_token if self.pipeline.collecting and not self.pipeline.stop_event.is_set() else None

    def selection(self,context):
        return context.user_data.setdefault('selection',{'selected':set(DEFAULT),'duration':min(30,self.settings.max_duration),'demo':False})

    async def authorize(self,update,permission,operation):
        user,chat = update.effective_user,update.effective_chat
        try:
            allowed = self.auth.authorize(user.id if user else None,user.username if user else None,
                                          operation,permission, bool(chat and chat.type=='private' and user))
        except OSError:
            self.events.write('ERROR','audit_write_failed')
            allowed=False
        if not allowed:
            if update.callback_query:
                await self.safe(update.callback_query.answer, DENIED, show_alert=True)
            elif update.effective_message:
                if permission == 'start' and chat and chat.type == 'private':
                    await self.send_role_header(update, 'Unauthorized')
                await self.safe(update.effective_message.reply_text,DENIED)
        return allowed

    async def safe(self,method,*args,retry=False,**kwargs):
        """Bounded retry only for idempotent edits; avoid duplicate sends on ambiguous timeout."""
        for attempt in range(2 if retry else 1):
            try: return await method(*args,**kwargs)
            except BadRequest as e:
                if 'message is not modified' in str(e).lower(): return True
                self.events.write('WARNING','telegram_error'); return None
            except RetryAfter as e:
                self.events.write('WARNING','telegram_error')
                delay = e.retry_after.total_seconds() if hasattr(e.retry_after,'total_seconds') else float(e.retry_after)
                if retry and attempt==0 and delay<=5: await asyncio.sleep(max(0,delay)); continue
                return None
            except (TimedOut,NetworkError):
                self.events.write('WARNING','telegram_timeout')
                if retry and attempt==0: await asyncio.sleep(.5); continue
                return None
            except TelegramError:
                self.events.write('WARNING','telegram_error'); return None
        return None

    async def _retire_view(self, chat_id, except_id=None):
        view = self.active_views.pop(chat_id, None)
        if view and view['id'] != except_id and self.auth.role(view['uid']) == ADMIN:
            await self.safe(view['bot'].edit_message_text, chat_id=chat_id, message_id=view['id'],
                            text='Previous operation view (not live)\n\n'+view['body'], reply_markup=ui.back(), retry=True,
                            **self.health_format('Previous operation view (not live)\n\n'+view['body'], view.get('health')))

    async def _refresh_views(self, final=None, health_only=False):
        """Called under progress_lock; never publish live details to a Viewer."""
        for chat_id, view in list(self.active_views.items()):
            if self.auth.role(view['uid']) != ADMIN:
                self.active_views.pop(chat_id, None)
                continue
            if health_only and not view.get('health'): continue
            body = view['render']() if view['render'] and final is None else view['body']
            view['body'] = body
            if final is not None:
                body = 'Last operation view (during the run)\n\n' + body
            header = final if final is not None else ui.overhead(self.pipeline)
            markup = ui.back() if final is not None and view.get('full_progress') else view['markup'] if final is not None else ui.with_pipeline_return(view['markup'],self.stop_token())
            text = (body if final is None else final) if view.get('full_progress') else ui.with_overhead(body,header)
            result = await self.safe(view['bot'].edit_message_text, chat_id=chat_id, message_id=view['id'],
                                     text=text, reply_markup=markup,retry=True,
                                     **self.health_format(text, view.get('health')))
            if result is None or final is not None: self.active_views.pop(chat_id,None)

    async def respond(self,update,text,markup=None,edit=False,render=None,health=False,full_progress=False):
        admin = (self.auth.role(update.effective_user.id) == ADMIN and update.effective_chat.type == 'private')
        # The exact 409 response remains unchanged; it is a short error, not a screen.
        if admin and markup is not None:
            async with self.progress_lock:
                chat_id = update.effective_chat.id
                running = self.pipeline.lock.locked() and not (self.progress_panel and self.progress_panel['closed'])
                body = text
                base_markup = markup
                if running:
                    if not full_progress: text = ui.with_overhead(body,ui.overhead(self.pipeline))
                    markup = ui.with_pipeline_return(markup,self.stop_token())
                # Never let callbacks overwrite the original progress message, even stale callbacks.
                panel=self.progress_panel
                if panel and panel['chat_id']==chat_id and panel['message'] is not None and getattr(update.effective_message,'message_id',None)==panel['message'].message_id:
                    edit=False
                result = await self._send_response(update,text,markup,edit,health=health)
                if isinstance(result,Message):
                    await self._retire_view(chat_id,result.message_id)
                    if running:
                        self.active_views[chat_id] = dict(id=result.message_id,uid=update.effective_user.id,
                            bot=result.get_bot(),body=body,markup=base_markup,render=render,health=health,full_progress=full_progress)
                return result
        return await self._send_response(update,text,markup,edit,health=health)

    @staticmethod
    def health_format(text, health):
        return {'entities': ui.health_entities(text)} if health else {}

    async def _send_response(self,update,text,markup,edit,health=False):
        formatting = self.health_format(text, health)
        if edit and update.callback_query and not getattr(update.effective_message, 'document', None):
            result = await self.safe(update.callback_query.edit_message_text,text,reply_markup=markup,retry=True,**formatting)
            if result is not None: return result
        if update.effective_message:
            return await self.safe(update.effective_message.reply_text,text,reply_markup=markup,**formatting)
        return None

    async def send_role_header(self, update, role):
        """Optional public header artwork; used for /start screens and denial branding."""
        image_path = self.header_images.get(role)
        if image_path is None:
            return
        try:
            with image_path.open('rb') as photo:
                await self.safe(update.effective_message.reply_photo, photo=photo,
                                write_timeout=15, read_timeout=10)
        except OSError:
            # Missing/unreadable artwork must never prevent access to the menu.
            self.events.write('WARNING', 'welcome_header_unavailable')

    async def command(self,update,context):
        text = update.effective_message.text or ''
        # Log command name only, not arbitrary arguments or sensitive text.
        command = text.split(maxsplit=1)[0].split('@')[0].lower()
        permission = COMMANDS.get(command.lstrip('/'),'invalid')
        if not await self.authorize(update,permission,command[:80]): return
        pending = getattr(context,'user_data',{}).pop('duration_input',None)
        if command == '/cancel':
            cfg=self.selection(context); text,markup=ui.config_menu(cfg['selected'],cfg['duration'],cfg['demo'],self.settings.max_duration)
            return await self.respond(update,text,markup)
        if permission == 'start':
            await self.send_role_header(update, self.auth.role(update.effective_user.id))
            await self.read_operation(update,permission)
        elif permission == 'run':
            await self.start_run(update,context,DEFAULT,min(30,self.settings.max_duration),False)
        elif permission == 'task_view': await self.return_pipeline(update,context)
        elif permission == 'history': await self.show_history(update,0)
        elif permission == 'invalid': await self.respond(update,'Unknown command. Use /help for available operations.',ui.back())
        else: await self.read_operation(update,permission)

    async def other_message(self,update,context):
        pending=context.user_data.get('duration_input')
        if pending:
            if not await self.authorize(update,'configure','<duration input>'): return
            try: duration=parse_duration(update.effective_message.text or '',self.settings.max_duration)
            except ValueError as e: return await self.respond(update,str(e)+'\nTry again, or use /cancel.',ui.duration_prompt(pending,self.settings.max_duration)[1])
            context.user_data.pop('duration_input',None)
            cfg=self.selection(context); cfg['duration']=duration
            text,markup=ui.config_menu(cfg['selected'],duration,cfg['demo'],self.settings.max_duration)
            return await self.respond(update,text,markup)
        if not await self.authorize(update,'invalid','<non-command message>'): return
        await self.respond(update,'Use /start to open WatchMonk or /help for commands.',ui.back())

    async def read_operation(self,update,permission,edit=None):
        role = self.auth.role(update.effective_user.id)
        if permission=='start':
            text,markup = ui.main_menu(role,self.pipeline.state)
        elif permission=='sysinfo':
            if role != ADMIN:
                summary = self.viewer_summary.request(update.effective_user.id)
                text = RATE_LIMIT if summary is None else ui.viewer_health(summary)
                markup = ui.back()
            else:
                text=await self.health_text()
                if self.pipeline.lock.locked(): text += '\n\nLive readings refresh approximately every 5 seconds.'
                markup=ui.back('sysinfo')
        elif permission=='status':
            text=ui.pipeline_status(self.pipeline)
            markup=ui.status_controls() if self.pipeline.lock.locked() else ui.back('status')
        else:
            text,markup=ui.help_text(role),ui.back()
        await self.respond(update,text,markup,edit=bool(update.callback_query) if edit is None else edit,
                           render=(lambda: ui.pipeline_status(self.pipeline)) if permission=='status' else None,health=permission=='sysinfo' and role==ADMIN)

    async def callback(self,update,context):
        q=update.callback_query
        data=q.data if isinstance(q.data,str) else ''
        permission=callback_permission(data)
        if not await self.authorize(update,permission,'callback:'+data[:64]): return
        await self.safe(q.answer)
        getattr(context,'user_data',{}).pop('duration_input',None)
        if permission=='task_view':
            if data=='return_pipeline': return await self.return_pipeline(update,context)
            target=data.partition(':')[2]
            separate=data.startswith('live:')
            if target in ('tasks','activity'):
                return await self.respond(update,ui.task_view(self.pipeline),ui.task_controls(),edit=not separate,render=lambda: ui.task_view(self.pipeline))
            if target=='history': return await self.show_history(update,0,edit=False)
            return await self.read_operation(update,target,edit=False)
        if permission in ('start','sysinfo','status','help'):
            return await self.read_operation(update,permission)
        if permission=='pipeline_stop':
            stopped=self.pipeline.request_stop(data.partition(':')[2])
            return await self.respond(update,'Stop requested. Already collected data will be validated and saved.' if stopped else 'This collection is no longer stoppable.',ui.back(),edit=False)
        if permission=='history':
            raw=data.partition(':')[2]
            if raw.isdecimal() and len(raw)<=4: return await self.show_history(update,int(raw))
            return await self.respond(update,'Invalid history page.',ui.back())
        if permission=='retrieve': return await self.retrieve(update,context,data.partition(':')[2])
        if permission=='concurrency': return await self.show_concurrency(update,data.partition(':')[2])
        if permission=='checksum': return await self.toggle_checksum(update,data.partition(':')[2],data.startswith('reveal:'))
        if permission in ('access_overview','permissions'):
            text,markup=ui.access_overview() if permission=='access_overview' else ui.permission_matrix()
            return await self.respond(update,text,markup,edit=True)
        if permission=='rbac_demo':
            parts=data.split(':')
            if data=='rbac_demo': actor,result='admin',None
            elif len(parts)==2 and parts[0]=='rbac_demo' and parts[1] in ACTORS:
                actor,result=parts[1],None
            elif len(parts)==3 and parts[0]=='rbac_test' and parts[1] in ACTORS and parts[2] in OPERATIONS:
                actor=parts[1]; result=exercise(actor,parts[2])
            else: return await self.respond(update,'Invalid demonstration selection.',ui.back())
            text,markup=ui.demo_menu(actor,result)
            return await self.respond(update,text,markup,edit=True)
        cfg=self.selection(context)
        if permission=='run':
            return await self.start_run(update,context,tuple(cfg['selected']),cfg['duration'],cfg['demo'])
        if data=='configure': pass
        elif data=='demo': cfg['demo']=not cfg['demo']
        elif data.startswith('toggle:') and data[7:] in CATEGORIES:
            cfg['selected'].symmetric_difference_update({data[7:]})
        elif data=='select:together': cfg.update(selected=set(TOGETHER),duration=min(90,self.settings.max_duration),demo=False)
        elif data=='select:all': cfg['selected']=set(CATEGORIES)
        elif data=='select:none': cfg['selected']=set()
        elif data=='duration:custom':
            context.user_data['duration_input']='pipeline'
            text,markup=ui.duration_prompt('pipeline',self.settings.max_duration)
            return await self.respond(update,text,markup,edit=True)
        elif data.startswith('duration:') and data[9:] in {str(x) for x in DURATIONS if x<=self.settings.max_duration}: cfg['duration']=int(data[9:])
        else: return await self.respond(update,'Invalid selection. Open the menu again.',ui.back())
        text,markup=ui.config_menu(cfg['selected'],cfg['duration'],cfg['demo'],self.settings.max_duration)
        await self.respond(update,text,markup,edit=True)

    async def start_run(self,update,context,categories,duration,demo):
        if not valid_duration(duration,self.settings.max_duration):
            return await self.respond(update,"Invalid observation duration.",ui.back())
        if not categories:
            return await self.respond(update,'Select at least one data category before running.',ui.back())
        if not await self.pipeline.reserve():
            return await self.respond(update,CONFLICT)
        owner,chat_id=update.effective_user.id,update.effective_chat.id
        # Acquire before scheduling; no Telegram round trip between check and reserve.
        coro=self.run_background(context.bot,owner,chat_id,tuple(categories),duration,demo)
        try: context.application.create_task(coro,update=update)
        except Exception:
            coro.close()
            self.pipeline.release()
            await self.respond(update,'Unable to schedule the pipeline. Please try again.',ui.back())

    async def return_pipeline(self,update,context):
        """Show a separate live view; never replace the original bonus message."""
        if not self.pipeline.lock.locked() or (self.progress_panel and self.progress_panel['closed']):
            return await self.read_operation(update,'status',edit=False)
        def render():
            return ui.progress_text(self.pipeline, bool(self.progress_panel and self.progress_panel['demo']),
                                    self.pipeline.stage,self.pipeline.detail)
        return await self.respond(update,render(),ui.progress_controls(),edit=False,render=render,full_progress=True)

    async def health_text(self):
        try:
            info=await asyncio.to_thread(quick_info,self.settings.root,self.sampler)
            return ui.health(info,self.pipeline.state)
        except Exception:
            self.events.write('WARNING','collection_failed')
            return 'System information is temporarily unavailable. Please refresh.'

    async def refresh_health_during_run(self):
        """One service task, not a second monitor or pipeline. Only active Admin health views."""
        while True:
            await asyncio.sleep(self.health_refresh_interval)
            if not self.pipeline.lock.locked(): return
            if not any(v.get('health') for v in self.active_views.values()): continue
            body=await self.health_text()+'\n\nLive readings refresh approximately every 5 seconds.'
            async with self.progress_lock:
                if not self.pipeline.lock.locked() or (self.progress_panel and self.progress_panel['closed']): return
                for view in self.active_views.values():
                    if view.get('health'): view['body']=body
                await self._refresh_views(health_only=True)

    @staticmethod
    def sorting_summary(receipt):
        approved, rejected = receipt['approved_count'], receipt['quarantine_count']
        summary = (f'Vault Sorting — Finished\nFiles sorted: {approved + rejected}\n'
                   f'Vault: {approved} · Quarantine: {rejected}')
        if receipt.get('expected_quarantine_count'):
            summary += f"\nExpected test-file rejections: {receipt['expected_quarantine_count']}"
        if receipt.get('missing_categories'):
            summary += '\nUnavailable: '+', '.join(LABELS.get(c,c) for c in receipt['missing_categories'])
        if receipt.get('collection_warnings'):
            summary += '\nCollection warnings: '+', '.join(LABELS.get(c,c) for c in receipt['collection_warnings'])
        if receipt.get('sha256'):
            summary += f"\nCSV generated: {receipt['record_count']} records\nSHA-256 calculated."
        else:
            summary += '\nNo CSV generated.'
        return summary

    async def run_background(self,bot,owner,chat_id,categories,duration,demo):
        panel = {'owner':owner,'chat_id':chat_id,'demo':demo,'message':None,'closed':False}
        self.progress_panel = panel
        path=m=None
        health_task=asyncio.create_task(self.refresh_health_during_run())
        async def progress(stage,detail):
            async with self.progress_lock:
                text=ui.progress_text(self.pipeline,demo,stage,detail)
                message=panel['message']
                if message is None:
                    panel['message']=await self.safe(bot.send_message,chat_id=chat_id,text=text,reply_markup=ui.progress_controls(self.stop_token()))
                else:
                    result=await self.safe(bot.edit_message_text,chat_id=chat_id,message_id=message.message_id,text=text,reply_markup=ui.progress_controls(self.stop_token()),retry=True)
                    if result is None: self.events.write('WARNING','progress_update_failed')
                await self._refresh_views()
        async def finish(text,markup):
            async with self.progress_lock:
                panel['closed']=True
                message=panel['message']
                if message is not None:
                    await self.safe(bot.edit_message_text,chat_id=chat_id,message_id=message.message_id,text=text,
                                    reply_markup=markup,retry=True)
                await self._refresh_views(final='■ PIPELINE FINISHED\n'+text)
        try:
            path,m=await self.pipeline.execute(owner,categories,duration,demo,progress)
            if path is None:
                await finish(f'{result_label(m)}\nNo usable data collected. Files preserved locally.\n\n{self.sorting_summary(m)}',ui.back())
                return
            async def delivery_progress(detail):
                self.pipeline.stage, self.pipeline.detail = STAGES[2], detail
                await progress(STAGES[2], detail)
                await asyncio.sleep(FINAL_DISPLAY_SECONDS * min(1, self.pipeline.interval / INTERVAL))
            delivered=await self.deliver(bot,chat_id,path,m,progress=delivery_progress)
            if delivered:
                ending = 'SHA-256 verified · CSV delivered.'
            elif m.get('delivery') == 'Integrity failed':
                ending = 'Integrity check failed — CSV not sent. Local file retained for investigation.'
            else:
                ending = 'SHA-256 verified · Delivery unconfirmed. Report saved locally. Use Saved Reports to retrieve it.'
            await finish(f'WatchMonk · {"DEMO RUN" if demo else "PIPELINE"}\n\nStage 3/3 Complete\n{result_label(m)}\n{ending}\n\n{self.sorting_summary(m)}\n\n{ui.collection_progress(self.pipeline)}',
                         ui.keyboard([[('📊 Tasks Working Together',f'concurrency:{m["run_id"]}')],[('⌂ Main Menu','start')]]))
        except asyncio.CancelledError:
            if not panel['closed']:
                await finish('Pipeline interrupted. Available data is retained locally.',ui.back())
            raise
        except Exception:
            if path is not None and m is not None and m.get('result') in ('Successful','Completed with warnings','Stopped early (partial report)'):
                self.events.write('WARNING','report_delivery_failed')
                if m.get('delivery') == 'Pending':
                    m['delivery']='Unconfirmed'
                    try: await worker(atomic_json,path.parent.parent/'receipt.json',m)
                    except OSError: pass
                await finish('Stage 3/3 Complete\n'+result_label(m)+'\nReport saved locally; delivery could not be confirmed. Check Saved Reports.\n\n'+self.sorting_summary(m),ui.back())
            else:
                self.events.write('ERROR','pipeline_failed')
                await finish('Pipeline failed\nAn operational error occurred. Available data is retained locally.',ui.back())
        finally:
            health_task.cancel()
            await asyncio.gather(health_task,return_exceptions=True)
            async with self.progress_lock:
                panel['closed']=True
                self.progress_panel=None
                self.active_views.clear()
                self.pipeline.release()

    async def deliver(self,bot,chat_id,path,m,progress=None):
        started = time.monotonic()
        async def reject_integrity():
            self.events.write('ERROR','report_integrity_failed')
            m['delivery']='Integrity failed'
            await worker(atomic_json,path.parent.parent/'receipt.json',m)
            await self.safe(bot.send_message,chat_id=chat_id,text='Report integrity check failed. File not sent.')
            return False
        if await worker(checksum,path)!=m['sha256']:
            return await reject_integrity()
        if progress is not None:
            await progress(f"CSV ready: {m['record_count']} records · SHA-256 verified. Preparing delivery…")
            await progress('Sending verified CSV to Telegram…')
            # Recheck after the readable pauses; never send a changed local file.
            if await worker(checksum,path)!=m['sha256']:
                return await reject_integrity()
            m['elapsed'] += time.monotonic() - started
        with path.open('rb') as f:
            result=await self.safe(bot.send_document,chat_id=chat_id,document=f,filename=public_filename(m['run_id']),caption=formatted_caption(m),parse_mode='HTML',reply_markup=ui.report_controls(m['run_id']),write_timeout=20,read_timeout=15)
        if result is not None: m['delivery']='Delivered'
        else:
            if m.get('delivery')!='Delivered': m['delivery']='Unconfirmed'
            self.events.write('WARNING','report_delivery_failed')
        await worker(atomic_json,path.parent.parent/'receipt.json',m)
        return result is not None

    async def toggle_checksum(self,update,run_id,reveal):
        # Resolve by current verified administrator, not by callback-supplied identity.
        found=await asyncio.to_thread(get_report,self.pipeline.workspace,run_id,update.effective_user.id)
        msg=update.effective_message
        if not found or getattr(getattr(msg,'document',None),'file_name',None) not in (public_filename(run_id), f'ops_report_{run_id}.csv'):
            return await self.respond(update,'Report unavailable or not accessible.',ui.back())
        _,m=found
        result=await self.safe(update.callback_query.edit_message_caption,
                               caption=formatted_caption(m,reveal),parse_mode='HTML',
                               reply_markup=(ui.with_pipeline_return(ui.report_controls(run_id,reveal)) if self.pipeline.lock.locked() else ui.report_controls(run_id,reveal)),retry=True)
        if result is None:
            await self.respond(update,'Unable to update checksum visibility. Retrieve the report again from Saved Reports.',ui.back())
        elif self.pipeline.lock.locked():
            await self.respond(update,'📁 Report checksum visibility updated.',ui.back(),edit=False)

    async def show_concurrency(self,update,run_id):
        # Use the same validated owner-scoped report lookup as CSV retrieval.
        found = await asyncio.to_thread(get_report,self.pipeline.workspace,run_id,update.effective_user.id)
        if not found:
            return await self.respond(update,'Report unavailable or not accessible.',ui.back())
        _, receipt = found
        await self.respond(update,ui.concurrency_summary(receipt),
                           ui.keyboard([[('📁 Saved Reports','history:0')],[('⌂ Main Menu','start')]]),edit=bool(update.callback_query))

    async def show_history(self,update,page,edit=None):
        items,more=await asyncio.to_thread(history,self.pipeline.workspace,update.effective_user.id,page)
        text,markup=ui.history_menu(items,page,more)
        await self.respond(update,text,markup,edit=bool(update.callback_query) if edit is None else edit)

    async def retrieve(self,update,context,run_id):
        found=await asyncio.to_thread(get_report,self.pipeline.workspace,run_id,update.effective_user.id)
        if not found: return await self.respond(update,'Report unavailable or not accessible.',ui.back())
        path,m=found
        # Pending initial deliveries are excluded from history; sequential handlers serialize retrievals.
        if not await self.deliver(context.bot,update.effective_chat.id,path,m):
            await self.respond(update,'Delivery not confirmed. The local report is retained.',ui.back())
        elif self.pipeline.lock.locked():
            await self.respond(update,'📁 Report sent. Your current pipeline continues.',ui.back(),edit=False)

    async def error(self,update,context):
        # Never log raw exceptions or update payloads: they can contain identifiers/tokens.
        self.events.write('WARNING','telegram_error')
        if isinstance(update,Update) and update.effective_user and update.effective_chat and update.effective_chat.type=='private':
            if self.auth.role(update.effective_user.id)!='Unauthorized':
                await self.respond(update,'An operation could not be completed. Please try /start again.')

    async def ready(self,app):
        self.summary_task = asyncio.create_task(self.viewer_summary.run())
        await self.safe(app.bot.set_my_commands,[BotCommand('start','Open WatchMonk'),BotCommand('sysinfo','System health / summary'),BotCommand('help','Available commands')])
        print('[OK] Telegram connected. WatchMonk ONLINE · Pipeline IDLE')
        print('Use /start in the private bot chat. Press Ctrl+C to stop.')

    async def stopped(self,app):
        if self.summary_task is not None:
            self.summary_task.cancel()
            await asyncio.gather(self.summary_task,return_exceptions=True)
            self.summary_task = None

    def build(self, *, request=None, updates_request=None):
        controller=self
        class GracefulApplication(Application):
            async def stop(self):
                controller.pipeline.request_stop(controller.pipeline.run_token)
                await super().stop()
        builder=(Application.builder().application_class(GracefulApplication).token(self.settings.token).concurrent_updates(False)
                 .post_init(self.ready).post_stop(self.stopped))
        if request is None and updates_request is None:
            builder.connect_timeout(8).read_timeout(10).write_timeout(10).get_updates_connect_timeout(8).get_updates_read_timeout(15)
        elif request is not None and updates_request is not None:
            # Explicit transport injection for offline integration tests only.
            builder.request(request).get_updates_request(updates_request)
        else:
            raise ValueError('Supply both isolated transports or neither.')
        app=builder.build()
        for cmd in COMMANDS: app.add_handler(CommandHandler(cmd,self.command))
        app.add_handler(MessageHandler(filters.COMMAND,self.command))
        app.add_handler(CallbackQueryHandler(self.callback))
        app.add_handler(MessageHandler(filters.ALL,self.other_message))
        app.add_error_handler(self.error)
        return app
