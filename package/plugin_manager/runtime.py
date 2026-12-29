"""GUI运行控制器：把会话、调度和两个功能插件接到窗口上；只持久化配置。

这里只做编排：具体连接归 session.py，任务调度归 automation.py，摸金／伤害归 features/。
"""
from __future__ import annotations

import asyncio
import logging
import sys
import time
from datetime import datetime

from PySide6.QtCore import QObject, QTimer

from package.daily_tasks.scheduler import BEIJING
from . import whitelist
from .automation import AutomationScheduler
from .build_info import current as build_info
from .features import DamageFeature, DesireFeature, SeasonFeature, TreasureFeature
from .gate import PHASE_DENIED, PHASE_INIT, PHASE_MOUNTING, PHASE_RETRY, PHASE_WAIT_GAME
from .session import GameSession, wechat_ready
from .state import RuntimeState
from .desktop_notify import notify
from .reconnect import WechatReconnect
from .legion import LegionFeature
from .auction import AuctionFeature
from .transport import PluginTransport, TARGET_APPID, CdpConnectionPending, ContextDestroyed

LOG = logging.getLogger('plugin_manager')


def _season_account_platform(account):
    prefix=str(account).split(':',1)[0]
    return {'微信':'wechat','抖音':'douyin','抖音 PC':'douyin','应用宝':'androws',
            'wechat':'wechat','douyin':'douyin','androws':'androws'}.get(prefix,'wechat')


class PluginRuntime(QObject):
    def __init__(self, window, *, service=None, transport=None, process_ready=wechat_ready):
        super().__init__(window)
        if service is None:
            from package.devtools.service import DevtoolsService
            service = DevtoolsService(self)
        self.window, self.service = window, service
        self.transport = transport or PluginTransport()
        self.target_appid = getattr(self.transport, 'TARGET_APPID', TARGET_APPID)
        self.platform_name = getattr(self.transport, 'platform_name', '微信')
        self.wechat_reconnect = (WechatReconnect(self.transport) if self.platform_name == '微信' and hasattr(self.transport, 'wechat_reconnect_status') else None)
        self._reconnect_message = None
        if self.platform_name != '微信':
            for name in ('wechat_reconnect', 'reconnect_seconds'):
                widget = getattr(window.pages['global'], name, None)
                if widget is not None:
                    widget.setEnabled(False)
        self.window.TARGET_APPID = self.target_appid
        self.record = {'id': 1, 'name': '遗弃之地插件管理器'}
        if self.platform_name == '微信':
            self.record['_target_miniapp'] = self.target_appid
        if self.platform_name == '应用宝':
            self.record.update(_channel='androws', _miniapp_debug_port=9422,
                               _devtools_cdp_port=63000, name='遗弃之地插件管理器·应用宝')
        self.state = RuntimeState()
        self.session = GameSession(service, self.transport, self.state, record=self.record, process_ready=process_ready)
        if self.platform_name == '微信':
            self.transport.before_wechat_reopen = self.session.prepare_reopen
        self.automation = AutomationScheduler(self.transport, self.state, window)
        self.treasure = TreasureFeature(self.transport, self.state, window.pages['treasure'])
        self.damage = DamageFeature(self.transport, self.state, window.pages['damage'], window.store)
        self.desire = DesireFeature(self.transport, self.state, window.pages['desire'], window.store)
        self.season = SeasonFeature(self.transport, self.state, window.pages['bloodmoon'], window.store)
        from .season_recording import SeasonRecordingFeature
        self.season_recording = SeasonRecordingFeature(self.transport, self.state, window.pages['bloodmoon'])
        window.pages['bloodmoon'].rebuild_requested.connect(self.season_recording.rebuild)
        from .voice_service import VoiceFeature
        self.voice = VoiceFeature(self.transport, self.state, window.pages['voice'], window.store, self.season)
        self.season.voice = self.voice
        from .season_insight import SeasonInsightFeature
        self.season_insight = SeasonInsightFeature(self.transport,self.state,window.pages['season_insight'],self.damage,
            busy=lambda:self.automation.busy or self.desire.busy, activity=window.pages['season_activity'],
            activity_settlements=window.pages['legion'].bloodmoon)
        self.season_recording.reports_path = window.store.path.with_name('season_reports.sqlite3')
        # 录制结束后不再自动走全场扫描拉战报（已永久停用）；回放只用游戏里打开过、被动截获的战报。
        self.season_recording.fetch_reports = None
        from .flag_upgrade import FlagUpgradeFeature
        self.flag_upgrade = FlagUpgradeFeature(self.transport, self.state, window.pages['flag_upgrade'])
        self.legion=LegionFeature(self.transport,self.state,window.pages['legion'],
                                  busy=lambda:self.automation.busy or self.desire.busy)
        self.season.player_db=self.legion.scanner.db
        window.pages['season_insight'].live_affiliations=self.bloodmoon_affiliations
        window.pages['season_insight'].sync_requested.connect(self.sync_season_members)
        self.legion.scanner.set_auto_start(window.store.snapshot('ui')['ui']['legion_scan_auto_start'])
        window.store.changed.connect(lambda config: self.legion.scanner.set_auto_start(config['ui']['legion_scan_auto_start']))
        self.legion.scanner.set_control_enabled(window.store.snapshot('ui')['ui']['legion_scan_enabled'])
        window.store.changed.connect(lambda config: self.legion.scanner.set_control_enabled(config['ui']['legion_scan_enabled']))
        from .player_pvp import PlayerPvpHistory
        self.player_pvp=PlayerPvpHistory(window.store.path.with_name('legion_scan.sqlite3'),
            {'微信':'wechat', '抖音':'douyin', '应用宝':'androws'}.get(self.platform_name, 'douyin'))
        self.auction=AuctionFeature(self.transport,self.state,window.pages['auction']) if 'auction' in window.pages and not build_info().is_release else None
        self.fengdu_auction=AuctionFeature(self.transport,self.state,window.pages['fengdu_auction']) if 'fengdu_auction' in window.pages else None
        self._closed = asyncio.Event()
        self._poll_lock = asyncio.Lock()
        self._poll_job = None
        self._controls_job = None
        self._controls_applied = None
        self._controls_lock = asyncio.Lock()
        self._next_controls_sync = 0.0
        self._overlay_session = None
        self._shutdown_job = None
        self._next_overlay_sync = 0.0
        self._overlay_error = False
        self._next_battle_timing = 0.0
        self._next_talisman_log = 0.0
        self._talisman_cursor = 0
        self._next_stage_log = 0.0
        self._stage_cursor = 0
        self._next_bloodmoon_roster = 0.0
        self._passive_seen = None   # (实例, {类别: 序号})：被动截获各类数据上次处理到哪
        self._next_energy = 0.0
        self._next_summary = time.monotonic() + 3600
        from .runtime_memory import RuntimeMemoryMonitor
        self.memory_monitor=RuntimeMemoryMonitor()
        from .keep_awake import KeepAwake
        self.keep_awake=KeepAwake()
        from .blank_recovery import BlankScreenRecovery
        self.blank_recovery = BlankScreenRecovery(restart=self._restart_blank_game) if self.platform_name == '微信' and sys.platform == 'win32' else None
        # 截图恢复靠 Win32 截图+窗口激活，只在 Windows 用；绘图环境丢失的检测和游戏内重启两个平台共用。
        self._recovery_job = None
        from .graphics_recovery import GraphicsRecovery
        self.graphics_recovery = (GraphicsRecovery(self.transport.graphics_lost, self._restart_lost_graphics)
                                  if self.platform_name == '微信' and hasattr(self.transport, 'graphics_lost') else None)
        from .connection_recovery import ConnectionRecovery
        self.connection_recovery = (ConnectionRecovery(self.transport.game_disconnected, self._restart_disconnected)
                                    if self.platform_name == '微信' and hasattr(self.transport, 'game_disconnected') else None)
        self._graphics_job = None
        from .restart_resume import RestartResume
        self.restart_resume = RestartResume()
        if self.platform_name == '微信':
            self.transport.on_wechat_reopened = self._mark_reopened
            self.transport.before_wechat_restart = self._arm_restart_tasks
        self._last_check_error = None
        self._next_check_error_log = 0.0
        self._player_snapshot = None
        self._player_target_id=None
        self._exclude_job=None
        self._loadout_job=None
        self._player_request_job=None
        self._feature_ready_session = None
        self._startup_ready_session = None
        self._startup_cleanup_job = None
        self._debug_export = None
        if self.platform_name == '微信' and self.target_appid == TARGET_APPID and not build_info().is_release:
            try:
                from .wechat_debug_export import WechatDebugExport
                self._debug_export = WechatDebugExport(TARGET_APPID)
            except ImportError:
                LOG.debug('此构建未包含微信代码提取模块')
        self._authorized = None      # 账号门禁结论；None=还没判定
        self._bound_id = None        # 游戏里读到的主角ID，也就是绑定ID
        self._identity_misses = 0
        self.timer = QTimer(self)
        self.timer.setInterval(100 if window.store.snapshot().get('bloodmoon', {}).get('enabled') else 1000)
        self.timer.timeout.connect(self._schedule_poll)
        service.state_changed.connect(self._on_state)
        # 自动检测偏移时弹独占窗口（FakeService 等没有该信号时跳过）。
        offset_signal = getattr(service, 'offset_detecting_changed', None)
        if offset_signal is not None:
            offset_signal.connect(self.window.set_offset_detecting)
        window.configuration_changed.connect(self._on_config)
        window.test_requested.connect(self._on_test)
        drill_signal = getattr(window, "gate_drill_requested", None)
        if drill_signal is not None:
            drill_signal.connect(self._on_gate_drill)
        # 老测试替身没有这两个信号；真实窗口一定有，缺了就跳过接线。
        for name, handler in (("stock_requested", self._on_stock_requested),
                              ("exclude_requested", self._on_exclude_requested),
                              ("loadout_requested", self._on_loadout_requested)):
            signal = getattr(window, name, None)
            if signal is not None:
                signal.connect(handler)
        window.automation_requested.connect(self._on_automation_requested)
        window.treasure_requested.connect(self.treasure.request)
        window.damage_requested.connect(self.damage.request)
        simulation = window.pages.get('friend_sim')
        self.friend_simulation = None
        if simulation is not None:
            if self.player_pvp.platform in ('wechat', 'douyin') and hasattr(self.transport, 'friend_simulation'):
                snapshots = window.store.path.parent / 'friend-snapshots'
                simulation.bind(self.transport, self.state, snapshots)
                simulation.damage = self.damage
                self.friend_simulation = simulation
            elif 'friend_sim' in window.items:
                window.items['friend_sim'].setHidden(True)
        window.desire_requested.connect(self._on_desire_requested)
        window.bloodmoon_requested.connect(self.season.request)
        window.shutdown_requested.connect(self.request_shutdown)
        window.player_requested.connect(self._request_scanned_player)
        window.attach_runtime(self.automation.capabilities)
        window.action_label.setText(f'{self.platform_name}运行服务已接入，等待游戏就绪')
        window.set_connection(connected=False, message=f'等待{self.platform_name}／游戏')
        for task_id, panel in window.task_panels.items():
            panel.runtime_message.setText('功能尚未就绪，等待连接游戏并完成挂载')

    def _request_scanned_player(self,player_id):
        panel=self.window.pages['player']
        if not player_id:
            self._player_target_id=None;self._player_snapshot=None
            panel.message.setText('已切回当前游戏页面；启用玩家信息展示后自动读取')
            return
        if not self.state.installed or self.state.closing:
            panel.message.setText('请先连接游戏并完成挂载');return
        self._player_target_id=str(player_id)
        if self._player_request_job and not self._player_request_job.done():return
        self._player_request_job=asyncio.create_task(self._fetch_scanned_player())

    async def _fetch_war_reports(self, war_id):
        """给录制回放用：按血月透视"全场扫描"拉本场玩家对战战报（走透视自己的任务槽，忙时不抢）。"""
        insight = self.season_insight
        panel = insight.panel

        async def wait_job():
            job = insight.job
            if job is not None:
                try:
                    await asyncio.shield(job)
                except Exception:
                    pass

        def find_war():
            bucket = panel.cache.get(panel.account or '', {}) if panel.account else {}
            return (bucket.get('wars') or {}).get(war_id)

        def scanned():
            bucket = panel.cache.get(panel.account or '', {}) if panel.account else {}
            return bool(((bucket.get('battlefield_scans') or {}).get(war_id) or {}).get('complete'))

        # 本地已有这场完整的全场扫描（战报已缓存在 season_reports.sqlite3）就直接用，不再请求。
        if scanned():
            return True
        if insight.job is not None and not insight.job.done():
            LOG.info('血月回放：透视正忙，跳过拉取战报 %s', war_id)
            return False
        war = find_war()
        if not war:
            insight.request('history', {})
            await wait_job()
            war = find_war()
        if not war or not war.get('live'):
            LOG.info('血月回放：透视历史里没有可拉取的战场 %s', war_id)
            return False
        insight.request('scan', dict(war))
        await wait_job()
        return True

    def bloodmoon_affiliations(self, account, war_id):
        db=self.legion.scanner.db
        rows=db.bloodmoon_affiliations(war_id) if _season_account_platform(account)==db.platform else []
        # 本机录过这场时，用录制名单补上实战地图没抓到的玩家（录制里每个玩家都带本场阴司）
        from .season_recording import recording_roster
        try:
            recorded=recording_roster(war_id)
        except Exception as exc:
            LOG.debug('读取血月录制名单失败：%s', exc)
            recorded=[]
        known={int(row['id']):row for row in rows if row.get('id') is not None}
        for row in recorded:
            current=known.get(int(row['id']))
            if current is None:
                rows.append(dict(row))
            elif not current.get('legionId'):
                current.update(legionId=row['legionId'],legionName=row.get('legionName') or current.get('legionName') or '')
        return rows

    async def _capture_bloodmoon_roster(self, epoch, now):
        read = getattr(self.transport, 'season_insight', None)
        if read is None or now < self._next_bloodmoon_roster:
            return
        self._next_bloodmoon_roster = now + 5
        capture = getattr(self.transport, 'season_capture', None)
        packet = None
        if capture:
            try:
                packet = await capture()
            except Exception as exc:
                LOG.debug('读取血月状态失败：%s', exc)
                return
            if not isinstance(packet, dict):
                return
            async def cached_status(op, args):
                return packet.get('status')
            await self._poll_passive_capture(cached_status, epoch)
            if packet.get('matchError'):
                self.season.note_match_missing({'why': '读取出错', 'error': packet['matchError']}, logging.WARNING)
            elif packet.get('match') and not self.state.closing and not self.session.stale(epoch):
                self.season.set_match(packet['match'])
        else:
            await self._poll_passive_capture(read, epoch)
        try:
            if packet and packet.get('error'):
                LOG.debug('读取血月实战名单失败：%s', packet['error'])
            snapshot = packet.get('roster') if packet is not None else await read('live_roster', {})
            if not snapshot or self.state.closing or self.session.stale(epoch):
                return
            await asyncio.to_thread(self.legion.scanner.db.save_bloodmoon_participants,
                                    snapshot['warId'], snapshot['rows'])
        except Exception as exc:
            LOG.debug('读取或保存血月实战名单失败：%s', exc)

    async def _poll_passive_capture(self, read, epoch):
        """被动截获：确保游戏内钩子在位，并在玩家打开对应游戏界面后自动读取新数据。

        读取只查游戏里已收到的回包副本，不向服务器发请求；忙时跳过，下一拍再看。
        """
        try:
            status = await read('passive', {})
        except Exception as exc:
            LOG.debug('被动截获状态读取失败：%s', exc)
            return
        if not isinstance(status, dict) or self.state.closing or self.session.stale(epoch):
            return
        kinds = {key: int(value) for key, value in (status.get('kinds') or {}).items()
                 if isinstance(value, (int, float))}
        session = self.state.installed
        simulation = getattr(self, 'friend_simulation', None)
        if self._passive_seen is None or self._passive_seen[0] != session:
            # 新连接：只记下起点；游戏里已有的副本等玩家手动读取或下次变化时再处理。
            self._passive_seen = (session, dict(kinds))
            if simulation:
                # 连上游戏时若正停留在斗法模拟器页，同样自动打开好友列表。
                simulation.sync_friends(open_list=simulation.isVisible())
            if not status.get('installed'):
                LOG.info('被动截获钩子未就绪：%r', status)
            return
        seen = self._passive_seen[1]
        changed = {key for key, value in kinds.items() if value > seen.get(key, 0)}
        if not changed:
            return
        insight = self.season_insight
        insight_idle = insight.job is None or insight.job.done()
        handled = set()
        if simulation and ('friends' in changed or 'player' in changed):
            simulation.sync_friends()
        if 'boss' in changed and hasattr(self.transport, 'legion_boss_read'):
            if self.legion.job is None or self.legion.job.done():
                self.legion.request_boss(passive=True)
                handled.add('boss')
        if 'bargain' in changed and hasattr(self.transport, 'legion_bargain_read'):
            if self.legion.request_bargain(passive=True):
                handled.add('bargain')
        if insight_idle and 'activity' in changed:
            insight.request('activity', {})
            handled.add('activity')
        elif insight_idle and 'ranks' in changed:
            insight.panel.refresh_history()
            handled.add('ranks')
        elif insight_idle and 'reports' in changed:
            panel = insight.panel
            if panel.war and panel.role and panel.war.get('live'):
                panel.requested.emit('reports', dict(panel.war, roleId=panel.role['id'], reportFilter='players',
                                                     includeGuards=True))
            handled.add('reports')
        handled.update(changed - {'boss', 'activity', 'ranks', 'reports', 'bargain'})
        # 没处理成的（忙）留到下一拍；处理过的记下序号。
        for key in handled & changed:
            seen[key] = kinds[key]

    def sync_season_members(self, payload):
        panel=self.window.pages['season_insight']
        platform=_season_account_platform(payload['account'])
        scanner=self.legion.scanner
        current={'微信':'wechat','抖音':'douyin','应用宝':'androws'}.get(self.platform_name,'douyin')
        # 自动同步（全场扫描结束后）接在扫描结果后面显示，不覆盖扫描摘要。
        prefix=panel.message.text()+'\n' if payload.get('auto') else ''
        if platform!=current or platform!=scanner.db.platform:
            panel.message.setText(prefix+'缓存所属平台与当前阴司数据库不一致，请切换对应平台后同步');return
        try:
            count=scanner.import_bloodmoon(payload['groups'])
            legion_panel=getattr(self.legion,'panel',None)
            if legion_panel is not None:
                legion_panel.remember_synced(payload['groups'])
            panel.message.setText(prefix+f"已同步 {len(payload['groups'])} 个阴司、{count} 名成员的归属到阴司数据库；"
                                  '阴司透视的历史记录里可查看这些阴司的名单并补查资料。')
        except Exception as exc:
            LOG.exception('血月成员同步失败')
            panel.message.setText(prefix+f'同步失败：{exc}')

    async def _fetch_scanned_player(self):
        session=self.state.installed
        while not self.state.closing and session==self.state.installed:
            player_id=self._player_target_id
            if player_id is None:return
            try:
                result=await self.transport.call('player_information',{'target_id':player_id})
                if self.state.closing or session!=self.state.installed:return
                if player_id!=self._player_target_id:continue
                if not isinstance(result,dict) or not result.get('text'):raise RuntimeError('未返回玩家资料')
                history=getattr(self,'player_pvp',None)
                if history is not None:result=history.decorate(result)
                self.window.set_player_information(result['text'],result.get('subject',f'玩家 {player_id}'))
                self.window.pages['player'].message.setText('已读取所选玩家公开资料')
            except Exception as exc:
                if self.state.closing or session!=self.state.installed:return
                if player_id!=self._player_target_id:continue
                self.window.pages['player'].message.setText(f'查询玩家 {player_id} 失败：{exc}')
                LOG.exception('扫描玩家透视查询失败：玩家ID=%s',player_id)
            return

    def start(self):
        self._startup_checked = False
        self._next_startup_retry = 0.0
        self.timer.start()
        self._schedule_poll()

    def _link_phase(self, state: dict) -> str:
        """拿不到 CDP 时门禁该显示哪一档。

        frida 还没装上才是"初始化中"（这时插件确实在干活，转圈有意义）；
        hook 装好之后剩下的就是等玩家开游戏，不该再转圈假装还在加载。
        """
        if state.get('transport_key'):
            return PHASE_INIT if state.get('error') else PHASE_WAIT_GAME
        if state.get('error') or not state.get('frida'):
            return PHASE_INIT
        return PHASE_WAIT_GAME

    def _schedule_poll(self):
        if self.state.closing:
            return
        self._observe_restart_tasks()
        self.keep_awake.update(self.automation.running and self.window.store.snapshot('ui')['ui'].get('keep_awake_on_ac', False))
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            return
        if self._controls_job is None or self._controls_job.done():
            self._controls_job = loop.create_task(self._sync_optional_controls())
        recovery_enabled = self.window.store.snapshot('ui')['ui'].get('blank_recovery', True)
        graphics = self.graphics_recovery
        connection = getattr(self, 'connection_recovery', None)
        recovering = any(item is not None and item.active for item in (graphics, connection))
        if self.blank_recovery is not None and recovery_enabled and not recovering:
            active = bool(self.state.installed) or self.automation.running or self.automation.busy or self.desire.busy
            self.blank_recovery.observe(active)
            if ((self._recovery_job is None or self._recovery_job.done())
                    and time.monotonic() >= max(self.blank_recovery.next_check, self.blank_recovery.next_restart)):
                self._recovery_job = loop.create_task(self._check_blank_game(active))
            if self.blank_recovery.restarting:
                return
        if (graphics is not None and recovery_enabled and graphics.due()
                and (self._graphics_job is None or self._graphics_job.done())):
            self._graphics_job = loop.create_task(self._check_graphics())
        if self._poll_job and not self._poll_job.done():
            return
        self._poll_job = loop.create_task(self.poll())

    async def _check_blank_game(self, active):
        try:
            # Recheck the game context, not a stale timeout flag or screenshot.
            unresponsive = bool(getattr(self.transport, 'unresponsive', False))
            context = getattr(self.transport, 'context_id', None)
            if unresponsive and self.transport.connected and context is not None:
                try:
                    await self.transport._evaluate('true', context, timeout_ms=1000)
                    unresponsive = False
                except (TimeoutError, ConnectionError, OSError):
                    pass
                except Exception:
                    # A destroyed/changed context is handled by session recovery.
                    unresponsive = False

            await self.blank_recovery.poll(
                active=active,
                unresponsive=unresponsive,
                disconnected=bool(getattr(self.transport, 'unresponsive', False) or not self.transport.connected),
                kicked=bool(self.wechat_reconnect and self.wechat_reconnect.event),
                closing=self.state.closing)
        except Exception as exc:
            # 截图/窗口激活失败也有冷却，不按秒刷屏或抢焦点。
            self.blank_recovery.next_check = time.monotonic() + 30
            LOG.warning('白屏黑屏重开检查未完成：%s', exc)

    async def _restart_blank_game(self):
        from .wechat_launch import prepare_wechat_game, reopen_wechat_game
        self._observe_restart_tasks()
        self.restart_resume.arm()
        prepared=await prepare_wechat_game()
        self.state.stop_operation = True
        reason = self.blank_recovery.reason
        self.state.blocked = '正在重启游戏：' + reason
        self.state.blocked_session = self.state.installed
        if self.automation.running:
            self.automation.set_automation(False)
        self.desire.request('stop')
        self.window.action_label.setText(reason + '，正在重新打开游戏')
        await reopen_wechat_game(before_open=self.session.prepare_reopen,prepared=prepared)
        self._mark_reopened()

    async def _check_graphics(self):
        try:
            await self.graphics_recovery.poll(
                self.state.installed if self.transport.connected else None,
                kicked=bool(self.wechat_reconnect and self.wechat_reconnect.event), closing=self.state.closing)
        except (TimeoutError, ConnectionError, OSError, ContextDestroyed):
            pass  # 游戏正忙或会话正在切换，下一轮再查。
        except Exception as exc:
            self.graphics_recovery.next_check = time.monotonic() + 30
            LOG.warning('绘图环境检查未完成：%s', exc)
        await self._check_connection()

    async def _check_connection(self):
        """只在日常托管期间恢复断线；玩家自己操作时由游戏的弹窗询问。"""
        recovery = self.connection_recovery
        if recovery is None or not recovery.due():
            return
        try:
            await recovery.poll(
                self.state.installed if self.transport.connected and self.automation.running else None,
                kicked=bool(self.wechat_reconnect and self.wechat_reconnect.event), closing=self.state.closing)
        except (TimeoutError, ConnectionError, OSError, ContextDestroyed):
            pass  # 游戏正忙或会话正在切换，下一轮再查。
        except Exception as exc:
            recovery.next_check = time.monotonic() + 30
            LOG.warning('游戏连接检查未完成：%s', exc)

    async def _wait_until(self, ready, timeout):
        deadline = time.monotonic() + timeout
        while not ready():
            if self.state.closing or time.monotonic() >= deadline:
                return False
            await asyncio.sleep(0.2)
        return True

    async def _restart_lost_graphics(self):
        return await self._restart_broken_game('绘图环境丢失', '绘图环境丢失，画面全黑', self._continue_after_failed_restart)

    async def _restart_disconnected(self):
        return await self._restart_broken_game('与服务器断线', '与服务器断线且重连失败', self._pause_after_failed_reconnect)

    async def _restart_broken_game(self, cause, detail, on_failure):
        """停下当前任务后在游戏内重启；失败时 Windows 改用窗口重开，Mac 提醒玩家手动重开。"""
        session = self.state.installed
        self._observe_restart_tasks()
        self.restart_resume.arm()
        reason = '正在重启游戏：' + detail
        LOG.warning('游戏%s已确认，停下当前任务后重启游戏', cause)
        self.state.stop_operation = True
        self.state.blocked, self.state.blocked_session = reason, session
        if self.automation.running:
            self.automation.set_automation(False)
        if self.desire.busy:
            self.desire.request('stop')
        self.window.action_label.setText(reason)
        if not await self._wait_until(lambda: not self.automation.busy and not self.desire.busy, 120):
            if self.state.closing:
                return False
            LOG.warning('当前任务120秒内未收尾，仍继续重启；未确认的操作不重发')
        if self.state.installed != session:
            # 等待期间玩家已手动重开。
            self._mark_reopened()
            return True
        # 新会话几秒内就会就绪，先标记，之后手动重开也能接着托管。
        self._mark_reopened()
        try:
            accepted = await self.transport.restart_in_game()
        except (TimeoutError, ConnectionError, OSError, ContextDestroyed):
            accepted = True  # 回执丢失不等于没重启，以会话是否变化为准，不重发。
        if accepted and await self._wait_until(lambda: self.state.installed != session, 20):
            LOG.info('游戏已重启，等待重新接入')
            if self.blank_recovery is not None:
                self.blank_recovery.next_check = time.monotonic() + 60
            return True
        if self.state.closing:
            return False
        LOG.warning('游戏内重启未生效：%s', '会话20秒内没有变化' if accepted else '微信没有提供重启接口')
        if self.blank_recovery is not None and await self._reopen_broken_game(cause):
            return True
        on_failure(session)
        return False

    async def _reopen_broken_game(self, cause):
        self.blank_recovery.reason = cause
        self.blank_recovery.restarting = True
        try:
            await self._restart_blank_game()
            return True
        except Exception as exc:
            LOG.warning('窗口方式重开失败：%s', exc)
            return False
        finally:
            self.blank_recovery.next_restart = time.monotonic() + 300
            self.blank_recovery.restarting = False

    def _pause_after_failed_reconnect(self, session):
        """断线后旧会话什么都做不了，保持暂停；玩家手动重开后自动接着托管。"""
        message = '游戏已断线，自动重启未成功，请手动重新打开游戏'
        LOG.error(message)
        if self.state.installed == session:
            self.state.blocked, self.state.blocked_session = message, session
        self.window.action_label.setText(message)
        notify('遗弃之地日常已暂停', message)

    def _continue_after_failed_restart(self, session):
        LOG.error('自动重启未成功，请手动关闭并重新打开游戏；本次不再自动尝试')
        # 黑屏不影响后台执行：旧会话还在就让托管接着跑，等玩家手动重开。
        if self.state.installed == session and self.state.blocked.startswith('正在重启游戏：'):
            self.state.blocked, self.state.blocked_session = '', None
            if 'daily' in self.restart_resume.pending and not self.automation.busy:
                self.automation.set_automation(True)
        self.window.action_label.setText('画面黑屏且自动重启未成功，请手动重新打开游戏')

    def _observe_restart_tasks(self):
        tasks = set()
        if self.automation.running:
            tasks.add('daily')
        elif self.automation.busy and self.automation.active == 'pet_fodder' and not self.state.stop_operation:
            tasks.add('pet_fodder')
        if self.desire.busy and not self.desire._stop:
            tasks.add('desire')
        self.restart_resume.observe(tasks, self.state.installed,
            healthy=self.transport.connected and not getattr(self.transport, 'unresponsive', False)
            and not self.state.blocked and not (self.wechat_reconnect and self.wechat_reconnect.event))

    def _mark_reopened(self):
        self.restart_resume.launched = True

    def _arm_restart_tasks(self):
        self._observe_restart_tasks()
        self.restart_resume.arm()

    def _on_automation_requested(self, running):
        if running:
            self.restart_resume.cancel('daily')
        else:
            self.restart_resume.cancel('daily', 'pet_fodder')
        self.automation.set_automation(running)

    def _on_desire_requested(self, op, args):
        if op in ('start', 'stop'):
            self.restart_resume.cancel('desire')
        self.desire.request(op, args)

    def _resume_restarted_tasks(self):
        if self.state.closing or self.state.blocked or self.automation.busy or self.desire.busy:
            return False
        task = self.restart_resume.next_task(self.state.installed)
        if task is None:
            return False
        # 在启动前消费标记，下一轮轮询不能再次创建同一任务。
        self.restart_resume.consumed(task)
        if task == 'desire':
            self.desire.request('start')
        elif task == 'pet_fodder':
            if self.automation.handle('pet_fodder') is None:
                return False
            self.automation.reset_handlers()
            self.automation.begin('pet_fodder', manual=True)
        else:
            daily = self.window.store.snapshot()['daily']
            if not daily['enabled'] and not any(task['enabled'] for task in daily['tasks'].values()):
                return False
            self.automation.reset_handlers()
            self.automation.set_automation(True)
        LOG.info('游戏重启后从头启动任务：%s', {'daily':'日常自动化','desire':'三尸合成','pet_fodder':'狗粮自动合成'}[task])
        return True

    def _on_state(self, state):
        if self.session.note_engine_state(state):
            self.voice.reset()
            self.voice.cancel_manual()
            self.legion.scanner.set_ready(None)
            self._player_snapshot = None
            self.window.reset_session()
            # 会话变了就退回门禁：游戏关了就是等玩家重开，还在就只是要重新挂载脚本。
            if state.get('miniapp'):
                self.window.set_gate(PHASE_MOUNTING, '游戏会话已变化，正在重新挂载脚本')
            else:
                self.window.set_gate(PHASE_WAIT_GAME, '游戏会话已变化，等待重新接入')

    def _on_config(self, state):
        self.timer.setInterval(100 if state.get('bloodmoon', {}).get('enabled') else 1000)
        tasks_enabled = any(task['enabled'] for task in state['daily']['tasks'].values())
        LOG.info('插件配置更新：存在启用任务=%s，启用任务=%s，玩家信息=%s',tasks_enabled,[k for k,v in state['daily']['tasks'].items() if v['enabled']],state['player']['enabled'])
        self.state.configured = None
        self._next_overlay_sync = 0
        self._next_controls_sync = 0
        if not state['ui'].get('blank_recovery', True) and self.graphics_recovery is not None:
            self.graphics_recovery.reset()
            if self.connection_recovery is not None:
                self.connection_recovery.reset()
        if not state['ui'].get('blank_recovery', True) and self.blank_recovery is not None:
            if self._recovery_job and not self._recovery_job.done():self._recovery_job.cancel()
            self.blank_recovery.candidate = None
            self.blank_recovery.samples = 0
        if not tasks_enabled:
            self.restart_resume.cancel('daily')
            # 全部任务被反选时自动化没有意义，按钮同步回到“开始”。
            self.state.stop_operation = True
            self.automation.running = False
            self.window.set_automation_running(False)
        elif self.automation.active and not state['daily']['tasks'][self.automation.active]['enabled']:
            self.state.stop_operation = True

    def _on_exclude_requested(self, task_id, kind):
        """打开原生斗法界面，读取游戏已加载的排行或分组。"""
        panel = self.window.task_panels.get(task_id)
        if panel is None:
            return
        if not self.state.installed or self.state.blocked or self.transport is None:
            panel.message.setText('无法读取：游戏尚未就绪')
            return
        if self.automation.busy or self.desire.busy or (self._exclude_job and not self._exclude_job.done()):
            panel.message.setText('已有操作进行中，请稍后再读取名单');return
        panel.message.setText('正在读取斗法名单…')
        self._exclude_job = asyncio.create_task(self._fetch_exclude(task_id, kind))

    async def _fetch_exclude(self, task_id, kind):
        panel = self.window.task_panels.get(task_id)
        if panel is None:
            return
        try:
            if kind == "cross":
                state = await self.transport.call('cross_arena_members', {"limit": 200})
                rows = (state or {}).get('members') if isinstance(state, dict) else None
                if rows is None:
                    raise RuntimeError('巅峰斗法回执无效')
                if not rows:
                    # 分组前（或本轮没报名）没有名单：保留已保存的排除名单，只提示状态。
                    stage = state.get('stage')
                    reason = '未分组' if type(stage) is int and stage < 2 else ('本轮未报名' if not state.get('signed_up') else '名单为空')
                    panel.message.setText(f'巅峰斗法{reason}，暂无分组名单；已保存的排除名单仍然有效')
                    return
            else:
                state = await self.transport.call('arena_rank_list', {"count": 20})
                rows = (state or {}).get('rows') if isinstance(state, dict) else None
                if rows is None:
                    raise RuntimeError('斗法排行回执无效')
            if kind == "cross" and hasattr(panel, "set_cross_rows"):
                panel.set_cross_rows(rows)
            else:
                panel.set_exclude_rows(rows)
            panel.message.setText(f"已读取 {len(rows)} 名玩家；勾选后点「保存参数」生效")
            LOG.info('斗法名单已读取：%s，%d 名', kind, len(rows))
        except Exception as exc:
            LOG.exception('读取斗法名单失败')
            panel.message.setText(f'读取失败：{exc}')

    def _on_loadout_requested(self, task_id):
        """只读读取本人当前鬼仆、三尸、法器和傀儡装，不打开界面、不换装。"""
        panel = self.window.task_panels.get(task_id)
        if panel is None:
            return
        if not self.state.installed or self.state.blocked or self.transport is None:
            panel.message.setText('无法读取：游戏尚未就绪')
            return
        panel.message.setText('正在读取当前出战配置…')
        self._loadout_job = asyncio.create_task(self._fetch_loadout(task_id))

    async def _fetch_loadout(self, task_id):
        panel = self.window.task_panels.get(task_id)
        if panel is None:
            return
        try:
            state = await self.transport.call('routine_boss_loadout', {'loadouts': panel.loadouts})
            if not isinstance(state, dict):
                raise RuntimeError('回执无效')
            panel.set_loadout_state(state)
            panel.message.setText('已读取当前出战配置；修改后点「保存参数」生效')
        except Exception as exc:
            LOG.exception('读取首领出战配置失败')
            panel.message.setText(f'读取失败：{exc}')

    def _on_stock_requested(self, task_id):
        """只读读取驿站今日在售，不购买、不切页面以外的任何操作。"""
        panel = self.window.task_panels.get(task_id)
        if panel is None:
            return
        if not self.state.installed or self.state.blocked or self.transport is None:
            panel.message.setText('无法读取：游戏尚未就绪')
            return
        panel.message.setText('正在读取今日在售…')
        self._stock_job = asyncio.create_task(self._fetch_stock(task_id))

    async def _fetch_stock(self, task_id):
        panel = self.window.task_panels.get(task_id)
        if panel is None:
            return
        try:
            state = await self.transport.call('market_state')
            if not isinstance(state, dict):
                raise RuntimeError('回执无效')
            stock = {row['id']: row for row in state.get('stock') or [] if isinstance(row, dict) and 'id' in row}
            panel.set_station_stock(stock)
            panel.message.setText(f"今日在售 {sum(1 for r in stock.values() if r.get('on_sale'))} 项；刷新已用 "
                                  f"{state.get('refresh_used')}/{state.get('refresh_total')}")
            LOG.info('驿站今日在售已读取：%d 项，刷新 %s/%s', len(stock),
                     state.get('refresh_used'), state.get('refresh_total'))
        except Exception as exc:
            LOG.exception('读取驿站今日在售失败')
            panel.message.setText(f'读取失败：{exc}')

    def _on_gate_drill(self, kind):
        if self.state.closing or not self.state.installed or self.state.blocked or self.automation.busy:
            self.window.finish_gate_drill('无法演练：当前会话不允许操作或已有操作正在进行')
            return
        self.automation.begin_gate_drill(kind)

    def _on_test(self, task_id, options):
        if self.state.closing or self.automation.handle(task_id) is None or not self.state.installed or self.state.blocked or self.automation.busy:
            self.window.finish_test(task_id, '无法执行：任务尚未接入或当前会话不允许操作')
            return
        if task_id == 'pet_fodder':
            self.restart_resume.cancel('pet_fodder')
        self.automation.begin(task_id, manual=True)

    async def _sync_optional_controls(self):
        """Apply off switches even while a daily command owns the action lock."""
        if self._controls_lock.locked() or time.monotonic() < self._next_controls_sync:return
        self._next_controls_sync = time.monotonic() + 1.0
        async with self._controls_lock:
            await self._apply_optional_controls()

    async def _apply_optional_controls(self):
        if not self.state.installed or self.state.closing or not self.transport.connected:return
        config = self.window.store.snapshot()
        async def apply(name, operation):
            try:
                await operation()
                return True
            except Exception as exc:
                LOG.warning('后台开关清理未确认：%s；将重试：%s', name, exc)
                return False
        signature = (self.state.installed, config['ui']['game_overlays'], config['battle_assist'])
        setter = getattr(self.transport, 'optional_controls', None)
        if setter and signature != self._controls_applied:
            if await apply('PVE辅助', lambda: setter(config)):
                self._controls_applied = signature
        config = self.window.store.snapshot('treasure')
        if not config['treasure']['enabled']:
            await apply('摸金', lambda: self.treasure.poll(config))
        elif not config['treasure']['overlay'] and self.treasure._injected and self.treasure._overlay is not False:
            if await apply('摸金标注', lambda: self.transport.treasure_overlay(False)):
                self.treasure._overlay = False
        config = self.window.store.snapshot('damage')
        if not config['damage']['enabled']:
            await apply('伤害采集', lambda: self.damage.poll(config))
        config = self.window.store.snapshot()
        if not config['bloodmoon']['enabled']:
            await apply('血月', lambda: self.season.poll(config))
        elif self.season._injected and not config['bloodmoon']['stealth_mark']['enabled'] and self.season._marks:
            await apply('血月标注', lambda: self.season._sync_marks(config['bloodmoon']))
        if (config['bloodmoon']['enabled'] and self.season._injected and self.season._hp_forecast
                and not config['bloodmoon']['hp_forecast']['enabled']):
            await apply('血月换鬼仆测试', lambda: self.season._sync_hp_forecast(config['bloodmoon']))
        if self.auction and not self.window.store.snapshot('ui')['ui'].get('auction_poll', False):
            await apply('拍卖', lambda: self.auction.poll(read_daily=False))
        if self.fengdu_auction and not self.window.store.snapshot('ui')['ui'].get('fengdu_auction_poll', False):
            await apply('酆都拍卖', lambda: self.fengdu_auction.poll(read_daily=False))
        await apply('日常浮层', self._sync_automation_overlay)

    async def _poll_recording(self):
        # 录制只读且与血月自动化无关：失败只记日志，不能卡住其它功能的轮询。
        try:
            await self.season_recording.poll(self.window.store.snapshot('bloodmoon'))
        except ContextDestroyed:
            raise
        except Exception as exc:
            LOG.warning('血月录制本轮失败：%s', exc)
            self.season_recording.configured = None

    async def _sync_automation_overlay(self):
        sync = getattr(self.transport, 'automation_overlay', None)
        if not sync or not self.state.installed or not self.transport.connected or time.monotonic() < self._next_overlay_sync:
            return
        self._next_overlay_sync = time.monotonic() + 1.0
        enabled = self.window.store.snapshot('ui')['ui'].get('automation_overlay', False)
        if not enabled or not (self.automation.running or self.automation.stopping):
            if self._overlay_session == self.state.installed:
                await sync({'active': False, 'run_id': self.automation.run_id})
                self._overlay_session = None
            return
        self._overlay_session = self.state.installed
        active = self.automation.active
        payload = {'run_id': self.automation.run_id,
                   'active': True,
                   'task': '',
                   'phase': 'running' if active else 'waiting',
                   'status': '等待当前操作安全收尾' if self.state.stop_operation else '等待下一项定时任务'}
        if active:
            payload['task'] = self.automation.daily_config().tasks[active].name
        elif self.automation.running and not self.state.blocked:
            upcoming = self.automation.next_check(datetime.now(BEIJING))
            payload['home_warning'] = self.automation.home_warning
            payload['next_task'] = upcoming['name'] if upcoming else ''
            payload['next_check_at'] = (time.time() + upcoming['delay_seconds']) * 1000 if upcoming else None
            payload['status'] = '当前没有启用的定时任务' if upcoming is None else '本轮已完成，正在等待下次检查'
        if self.state.blocked:
            payload.update(phase='paused', status='托管已暂停：' + self.state.blocked)
        elif self.automation.stopping:
            payload['phase'] = 'stopping'
        try:
            reply = await sync(payload)
            if (isinstance(reply, dict) and reply.get('run_id') == self.automation.run_id
                    and reply.get('stop_requested') and self.automation.running):
                LOG.info('游戏内按钮请求退出日常托管')
                self.automation.set_automation(False)
            self._overlay_error = False
        except Exception as exc:
            if not self._overlay_error:
                LOG.warning('游戏托管状态浮层暂不可用：%s', str(exc) or type(exc).__name__)
            self._overlay_error = True

    def _publish_battle_assist_timing(self, rows):
        panel=self.window.pages.get('control_chain')
        if panel is not None and hasattr(panel,'set_timing_preview'):
            panel.set_timing_preview(rows)

    def _publish_zhongkui(self, status, stale=False):
        panel=self.window.pages.get('zhongkui')
        if panel is not None and hasattr(panel,'set_monster_status'):
            panel.set_monster_status(status, stale=stale)

    async def _sync_talisman_log(self, config):
        getter = getattr(self.transport, 'talisman_log', None)
        enabled = ((config.get('battle_assist') or {}).get('talisman') or {}).get('enabled')
        # 取到过记录就继续取：关掉开关后还有最后一场的汇总。
        if not getter or not (enabled or self._talisman_cursor):
            return
        if time.monotonic() < self._next_talisman_log:
            return
        self._next_talisman_log = time.monotonic() + 5
        try:
            rows = await getter(self._talisman_cursor)
        except Exception:
            return  # 游戏正忙或重连中，下次从同一序号继续取。
        from .talisman_log import record
        self._talisman_cursor = record(rows, self._talisman_cursor)

    async def _sync_stage_log(self, config):
        getter = getattr(self.transport, 'stage_log', None)
        # 取到过记录就继续取：关掉开关后还有最后一局的结算。
        if not getter or not ((config.get('battle_assist') or {}).get('stage_auto') or self._stage_cursor):
            return
        if time.monotonic() < self._next_stage_log:
            return
        self._next_stage_log = time.monotonic() + 5
        from .stage_log import record
        for _ in range(5):
            try:
                rows = await getter(self._stage_cursor)
            except Exception:
                return  # 游戏正忙或重连中，下次从同一序号继续取。
            self._stage_cursor = record(rows, self._stage_cursor)
            if not isinstance(rows, list) or len(rows) < 200:
                return

    async def _sync_battle_assist_timing(self, config):
        visible = self.window.stack.currentWidget()
        pages = self.window.pages
        if visible is None:
            return
        if visible is pages.get('zhongkui'):
            getter = getattr(self.transport, 'battle_assist_status', None)
            publish = self._publish_zhongkui
            empty = None
        elif visible is pages.get('control_chain'):
            getter = getattr(self.transport, 'battle_assist_timing', None)
            publish = self._publish_battle_assist_timing
            empty = []
        else:
            return
        settings = config.get('battle_assist') or {}
        if (not settings.get('enabled') or not getter
                or (visible is pages.get('zhongkui') and not settings.get('zhongkui', {}).get('enabled'))):
            publish(empty)
            return
        if time.monotonic()<self._next_battle_timing:return
        self._next_battle_timing=time.monotonic()+1
        epoch=(self.session.engine_state.get('cdp_port') or self.session.engine_state.get('transport_key'), self.session.engine_state.get('miniapp_epoch'))
        try:
            value=await getter()
        except Exception:
            if visible is pages.get('zhongkui'):
                self._publish_zhongkui(None, stale=True)
            else:
                publish(empty)
            return
        if self.state.closing or not self.state.installed or self.session.stale(epoch):
            publish(empty)
            return
        expected = dict if visible is pages.get('zhongkui') else list
        publish(value if isinstance(value, expected) else empty)

    async def _ensure_startup(self):
        if getattr(self,'_startup_checked',True):return True
        if self.platform_name in ('微信', '抖音 PC'):
            # Keep the launcher available for explicit restart flows, but platform
            # selection only prepares debugging and waits for a manual game launch.
            self.session.request_debug()
            self._startup_checked = True
            self._next_startup_retry = 0.0
            self.window.action_label.setText(f'等待手动打开{self.platform_name}中的《遗弃之地》')
            LOG.info('%s调试监听已请求，等待手动打开游戏', self.platform_name)
            return True
        now=time.monotonic()
        if now<getattr(self,'_next_startup_retry',0.0):return False
        self._next_startup_retry=now+20
        from .startup_launch import ensure_game_started
        checking=f'正在检查{self.platform_name}游戏，未运行时自动打开'
        self.window.action_label.setText(checking)
        self.window.set_gate(PHASE_INIT,checking)
        if self.platform_name not in ('微信','应用宝'):
            self.session.request_debug()
        try:
            await ensure_game_started(self.platform_name,
                before_open=self.session.prepare_reopen if self.platform_name in ('微信','应用宝') else None)
        except Exception as exc:
            if self.state.closing:return False
            self._next_startup_retry=time.monotonic()+20
            message=f'20秒后自动重试：{exc}'
            self.window.action_label.setText(message)
            self.window.set_gate(PHASE_RETRY,message)
            LOG.warning('%s游戏启动检查未完成，20秒后自动重试：%s',self.platform_name,exc)
            return False
        if self.state.closing:return False
        self._startup_checked=True
        self._next_startup_retry=0.0
        return True

    def _poll_config(self):
        store = self.window.store
        revision = getattr(store, 'revision', None)
        if revision is None:
            return store.snapshot()
        if getattr(self, '_poll_revision', None) != (store, revision):
            self._poll_snapshot = store.snapshot()
            self._poll_revision = (store, revision)
        return self._poll_snapshot

    async def poll(self):
        if self.state.closing or self._poll_lock.locked():
            return
        async with self._poll_lock:
            try:
                # Bloodmoon needs 50–100 ms target checks, not a full GUI/CDP
                # refresh at that rate. Keep connection/configuration work at 1 Hz.
                config = self._poll_config()
                poll_commands_ready = getattr(self.transport,'poll_commands_ready',None)
                if self.season_insight.replay_job and not self.season_insight.replay_job.done():
                    # Replay owns the temporary collector and game scene until
                    # its final snapshot is saved; do not schedule game actions.
                    return
                now = time.monotonic()
                if (config.get('bloodmoon', {}).get('enabled')
                        and self.state.installed and not self.state.blocked
                        and self.transport.connected
                        and self._feature_ready_session == self.state.installed
                        and not self.session.stale(self.state.epoch)
                        and config == self.state.configured
                        and now < getattr(self, '_next_full_poll', 0.0)):
                    if not self.automation.busy and (not poll_commands_ready or poll_commands_ready()):
                        await self.season.poll(config)
                        self.timer.setInterval(self.season.scan_interval_ms)
                    return
                self._next_full_poll = now + 1.0
                if not await self._ensure_startup():return
                self._observe_restart_tasks()
                if not poll_commands_ready:
                    await self._sync_optional_controls()
                    if self.window.store.snapshot('ui')['ui'].get('memory_poll', False):
                        await self.memory_monitor.sample(self.transport,self.state.installed)
                if self.wechat_reconnect and self.transport.connected and getattr(self.transport, 'context_id', None) is not None:
                    try:
                        message = await self.wechat_reconnect.poll(self.window.store.snapshot('ui')['ui'])
                    except TimeoutError as exc:
                        # 顶号状态未确认时跳过本轮，不改动执行中的任务或已有暂停原因。
                        raise CdpConnectionPending('微信顶号状态检查超时，等待下一轮检查') from exc
                    if message:
                        self.state.stop_operation = True
                        self.state.blocked = message
                        self._reconnect_message = message
                        self.state.blocked_session = self.state.installed
                        if self.automation.running:
                            self.automation.set_automation(False)
                        self.desire.request('stop')
                        self.window.action_label.setText(message)
                        self.window.set_connection(connected=True, target_appid=self.target_appid, runtime_ready=False, message=message)
                        return
                    if self._reconnect_message and self.state.blocked == self._reconnect_message:
                        self.state.blocked = ''
                        self.state.blocked_session = None
                    self._reconnect_message = None
                await self._sync_automation_overlay()
                if not await self.session.process_available():
                    self._publish_battle_assist_timing([])
                    self._publish_zhongkui(None)
                    # 微信都没起来，frida 也无从挂起，这里就是在等玩家打开游戏。
                    self.window.set_connection(connected=False, message=f'等待{self.platform_name}小游戏运行')
                    self.window.set_gate(PHASE_WAIT_GAME, f'等待{self.platform_name}运行，请打开并进入《遗弃之地》')
                    return
                if self.state.closing:
                    return
                self.session.request_debug()
                state = self.session.engine_state
                if state.get('owner_key') not in ('1', '', None) or not state.get('miniapp') or not (state.get('cdp_port') or state.get('transport_ready')):
                    # 没拿到 CDP 时优先展示引擎的进度提示（自动检测偏移等），再是错误，最后才是默认等待文案。
                    self.window.set_connection(
                        connected=False,
                        message=state.get('error') or state.get('message') or '等待游戏连接内部CDP服务',
                    )
                    self.window.set_gate(
                        self._link_phase(state),
                        state.get('error') or state.get('message') or '正在建立调试链路',
                    )
                    return
                if self.automation.busy and not poll_commands_ready:
                    return
                epoch = (state.get('cdp_port') or state.get('transport_key'), state.get('miniapp_epoch'))
                await self.session.connect(state.get('cdp_port') or state.get('transport_key'), epoch)
                # 先只读确认上一命令终态；不把超时当取消，不重放游戏动作。
                if not poll_commands_ready:
                    await self.transport.wait_idle()
                probe = await self.session.probe()
                if self.state.closing or self.automation.busy:
                    return
                if probe.get('appid') != self.target_appid:
                    self.voice.reset()
                    self.state.installed = None
                    self.window.reset_session()
                    self.window.set_connection(connected=False, message='等待遗弃之地，当前不是目标游戏')
                    self.window.set_gate(PHASE_WAIT_GAME, '当前打开的不是《遗弃之地》')
                    return
                if poll_commands_ready:
                    if not poll_commands_ready():
                        return
                    await self._sync_optional_controls()
                    if self.window.store.snapshot('ui')['ui'].get('memory_poll', False):
                        await self.memory_monitor.sample(self.transport,self.state.installed)
                # 挂载只依赖游戏运行环境，不要求大厅或任何开屏已经关闭。
                if self.state.installed and (epoch != self.state.epoch or probe.get('resident_id') != self.state.installed):
                    self.state.installed = self.state.configured = None
                    self.automation.reset_handlers()
                    self.season.reset()
                    self.window.reset_session()
                if not self.state.installed:
                    if not probe.get('ready'):
                        self.window.set_connection(connected=True, target_appid=self.target_appid, runtime_ready=False)
                        self.window.action_label.setText(probe.get('message') or '等待游戏角色和运行环境加载，完成后自动挂载')
                        self.window.set_gate(PHASE_MOUNTING, '已连接《遗弃之地》，等待游戏运行环境')
                        return
                    # 大厅已确认，接下来就是挂载脚本；挂之前先把门禁切到"正在挂载"。
                    self.window.set_gate(PHASE_MOUNTING, '游戏运行环境已确认，正在挂载插件脚本')
                    LOG.info('开始挂载插件：平台=%s，当前实例=%s', self.platform_name, probe.get('resident_id') or '无')
                    installed = await self.session.install()
                    if self.state.closing or self.session.stale(epoch):
                        return
                    self.state.installed = installed
                    self.treasure.reset()
                    self.season.reset()
                    self._player_snapshot = None
                    LOG.info('目标游戏运行环境已确认，脚本注入成功：%s', installed)
                    self.state.epoch = epoch
                    self.automation.reset_handlers()
                    if installed != self.state.blocked_session:
                        self.state.blocked = ''
                        self.state.blocked_session = None
                    self.state.configured = None
                    self._next_overlay_sync = 0.0
                    self._overlay_error = False
                    self._next_energy = 0.0
                # Popup cleanup is housekeeping, never a mounting/readiness gate.
                self._schedule_startup_cleanup(epoch)
                if self._debug_export is not None:
                    self._debug_export.schedule(self.state.installed)
                if self.state.configured is None:
                    self.window.action_label.setText('插件已挂载，正在检查账号与功能配置')
                if not await self._ensure_authorized():
                    return
                config = self._poll_config()
                if config != self.state.configured and not self.state.blocked:
                    enabled={key:bool((config.get(key) or {}).get('enabled')) for key in ('daily','player','bloodmoon','damage','treasure','desire')}
                    LOG.info('开始同步插件配置：实例=%s；功能开关=%s', self.state.installed,enabled)
                    await self.transport.call('configure', config)
                    LOG.info('插件配置同步成功：实例=%s', self.state.installed)
                    self.state.configured = config
                if not self.state.closing and not self.session.stale(epoch) and hasattr(self.legion,'scanner'):
                    self.legion.scanner.set_ready(self.state.installed)
                    if (not self.state.blocked and self.state.configured == config and
                            (not poll_commands_ready or poll_commands_ready())):
                        await self._capture_bloodmoon_roster(epoch, now)
                if self.state.closing or self.automation.busy or self.session.stale(epoch):
                    return
                config = self._poll_config()
                # These manual readers only need an authorized, configured session.
                # Restore readiness on every reconnect, including a surviving
                # resident with the same ID, before unrelated feature polls run.
                readers_ready = self.state.configured == config and not bool(self.state.blocked)
                self.window.pages['season_insight'].set_ready(readers_ready)
                self.window.pages['season_activity'].set_ready(readers_ready)
                self.window.pages['flag_upgrade'].set_ready(readers_ready)
                self.window.set_debug_link(f'devtools://devtools/bundled/inspector.html?ws=127.0.0.1:{state["cdp_port"]}' if state.get('cdp_port') else '')
                initializing = self._feature_ready_session != self.state.installed
                if initializing:
                    self.window.set_connection(connected=True, target_appid=self.target_appid, runtime_ready=False)
                if self.state.blocked:
                    self.window.task_panels['energy'].runtime_message.setText(self.state.blocked)
                def feature_stage(name):
                    if initializing:
                        self.window.action_label.setText('正在初始化功能：' + name)
                        LOG.info('功能初始化阶段：%s；实例=%s', name, self.state.installed)
                feature_stage('血月战场')
                await self.season.poll(self._poll_config())
                await self._sync_battle_assist_timing(self._poll_config())
                await self._sync_talisman_log(self._poll_config())
                await self._sync_stage_log(self._poll_config())
                await self._poll_recording()
                self.timer.setInterval(self.season.scan_interval_ms if config.get('bloodmoon', {}).get('enabled') else 1000)
                player_visible = self.window.stack.currentWidget() is self.window.pages['player']
                if player_visible and self.window.store.snapshot('player')['player']['enabled'] and self._player_target_id is None:
                    feature_stage('玩家信息')
                    snapshot = await self.transport.call('player_information')
                    if self.state.closing or self.session.stale(epoch):
                        return
                    if self.window.store.snapshot('player')['player']['enabled'] and self._player_target_id is None and isinstance(snapshot, dict) and snapshot != self._player_snapshot:
                        self._player_snapshot = snapshot
                        rendered=self.player_pvp.decorate(snapshot)
                        self.window.set_player_information(rendered.get('text', ''), rendered.get('subject', '玩家信息'))
                        LOG.info('玩家信息页面更新：%s', snapshot.get('subject', '玩家信息'))
                feature_stage('摸金地图')
                await self.treasure.poll(self.window.store.snapshot('treasure'))
                await self.legion.poll()
                if self.auction is not None:
                    await self.auction.poll()
                if self.fengdu_auction is not None:
                    await self.fengdu_auction.poll()
                feature_stage('PVP伤害采集')
                await self.damage.poll(self.window.store.snapshot('damage'))
                feature_stage('三尸合成')
                await self.desire.poll(self.window.store.snapshot('ui'))
                if self.state.closing or self.session.stale(epoch):
                    return
                self.window.set_connection(connected=True, target_appid=self.target_appid, runtime_ready=not bool(self.state.blocked))
                if initializing:
                    self._feature_ready_session = self.state.installed
                    LOG.info('功能初始化完成：平台=%s；实例=%s',self.platform_name,self.state.installed)
                    self.window.action_label.setText('游戏与插件已就绪')
                if self.state.closing or self.session.stale(epoch):
                    return
                if time.monotonic() >= self._next_summary:
                    if self.state.blocked:
                        summary = '任务已暂停：' + self.state.blocked
                    elif self.automation.busy:
                        summary = '正在执行：' + str(self.automation.active)
                    else:
                        summary = '自动化运行中，等待下次任务' if self.automation.running else '自动化未启动'
                    LOG.info('插件日常摘要：%s', summary)
                    self._next_summary = time.monotonic() + config['daily']['summary_interval_seconds']
                if self._resume_restarted_tasks():
                    return
                if self.automation.running and not self.state.blocked and not self.desire.busy:
                    selected = self.automation.pick(datetime.now(BEIJING))
                    if selected:
                        self.automation.begin(selected)
            except CdpConnectionPending as exc:
                self._publish_zhongkui(None, stale=True)
                self._publish_battle_assist_timing([])
                error_key=(type(exc).__name__,str(exc),self.state.installed)
                now=time.monotonic()
                if error_key!=self._last_check_error or now>=self._next_check_error_log:
                    self._last_check_error=error_key;self._next_check_error_log=now+30
                    LOG.warning('%s',exc)
                self.window.set_connection(connected=False,message=str(exc))
                self.window.action_label.setText('正在等待游戏调试连接恢复')
                self.window.set_gate(self._link_phase(self.session.engine_state),str(exc))
            except Exception as exc:
                self._publish_zhongkui(None, stale=True)
                self._publish_battle_assist_timing([])
                detail=str(exc) or ('游戏或调试链路未响应' if isinstance(exc,TimeoutError) else type(exc).__name__)
                if isinstance(exc,TimeoutError) and self.automation.running:
                    self.state.stop_operation=True
                    self.state.blocked='游戏调试链路超时，已暂停日常；请核对当前操作后重新连接'
                    self.state.blocked_session=self.state.installed or self.state.blocked_session
                error_key=(type(exc).__name__,str(exc),self.state.installed)
                now=time.monotonic()
                if error_key!=self._last_check_error or now>=self._next_check_error_log:
                    self._last_check_error=error_key;self._next_check_error_log=now+30
                    LOG.exception('插件检查错误：平台=%s；实例=%s；已配置=%s；错误类型=%s；详情=%s',
                                  self.platform_name,self.state.installed,self.state.configured is not None,type(exc).__name__,detail)
                self.window.set_connection(connected=False, message='CDP检查失败：' + detail)
                self.window.action_label.setText('等待目标游戏就绪；不会重复未确认的任务')
                self.window.set_gate(self._link_phase(self.session.engine_state), 'CDP检查失败：' + detail)

    async def _ensure_authorized(self) -> bool:
        """账号门禁：游戏里读到的角色ID在白名单里才放出主 UI。调试版不查，直接放行。"""
        if self._authorized is not None:
            if self._authorized:
                self.window.show_main_ui()
            return self._authorized
        # 只有 release 构建才读主角ID：调试版不做任何鉴权相关的事
        if not build_info().is_release:
            self._authorized = True
            LOG.info('调试版：跳过账号门禁')
            self.window.show_main_ui()
            return True

        if self._bound_id is None:
            identity = await self.transport.call('identity') or {}
            # player_id 由脚本按 role_id 优先给出，这里再兜一层旧的字段名
            player_id = str(
                identity.get('player_id') or identity.get('role_id') or identity.get('hero_id') or ''
            )
            if not player_id:
                self._identity_misses += 1
                # 每秒一次，只在前几次和之后每 20 次记一条，避免刷屏
                if self._identity_misses <= 3 or self._identity_misses % 20 == 0:
                    LOG.warning('未读到账号ID（第%d次），identity 返回：%s', self._identity_misses, identity)
                self.window.set_connection(connected=True, target_appid=self.target_appid, runtime_ready=False)
                self.window.action_label.setText('正在读取账号ID，用于白名单校验')
                self.window.set_gate(PHASE_MOUNTING, '脚本已挂载，正在读取账号信息用于授权校验')
                return False
            self._bound_id = player_id
            self.window.set_bound_player_id(player_id)
            LOG.info('读取到账号ID：%s（阴司：%s）', player_id, identity.get('legion_name') or '无')

        if not whitelist.is_allowed(self._bound_id):
            self._reject_gate('账号不在白名单内')
            return False
        LOG.info('白名单校验通过：%s', self._bound_id)
        self._authorized = True
        self.window.show_main_ui()
        return True

    def _reject_gate(self, reason: str) -> None:
        """账号不在白名单：门禁面板上明示原因和读到的ID，不进主 UI。

        这里刻意不做"看起来还在等连接"的处理——没授权就说没授权。
        """
        message = f'此账号未授权：{reason}'
        LOG.error('%s', message)
        self._authorized = False
        self.state.blocked = message
        self.window.set_gate(PHASE_DENIED, f'{reason}\n当前登录账号ID：{self._bound_id or "未读取"}')
        self.window.action_label.setText(message)

    def _schedule_startup_cleanup(self, epoch):
        cleanup = getattr(self.transport, 'dismiss_startup', None)
        if cleanup is None or self.state.closing:
            return
        if (self._startup_ready_session != self.state.installed
                or getattr(self, '_startup_ready_epoch', None) != epoch):
            previous = self._startup_cleanup_job
            if previous is not None and not previous.done():
                previous.cancel()
            self._startup_cleanup_job = None
            self._startup_ready_session = self.state.installed
            self._startup_ready_epoch = epoch
            self._startup_watch_until = time.monotonic()+60
        if time.monotonic() >= getattr(self, '_startup_watch_until', 0):
            return
        if self._startup_cleanup_job is None or self._startup_cleanup_job.done():
            self._startup_cleanup_job = asyncio.create_task(self._cleanup_startup_once(cleanup,epoch,self.state.installed))

    async def _cleanup_startup_once(self, cleanup, epoch, session):
        try:
            async with asyncio.timeout(8):
                result = await cleanup()
            if self.state.closing or self.state.installed != session or self.session.stale(epoch):
                return
            if isinstance(result, dict) and (result.get('ready') or result.get('pendingStartup') is False):
                # Startup cleanup ends at the first stable hall or user-owned
                # page. Later navigation must not restart the opening sequence.
                self._startup_watch_until = 0
                LOG.info('开屏后台检查结束：实例=%s；原因=%s', session, result.get('message') or '大厅已就绪')
                return
            key = (session,repr(result))
            now = time.monotonic()
            if key != getattr(self,'_startup_wait_key',None) or now >= getattr(self,'_next_startup_wait_log',0):
                LOG.debug('开屏后台检查（不阻塞功能就绪）：实例=%s；状态=%r',session,result)
                self._startup_wait_key=key;self._next_startup_wait_log=now+30
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            LOG.warning('开屏后台检查失败，不影响脚本挂载和功能就绪：%s',exc)

    async def wait_operation(self):
        await self.automation.wait_operation()

    def request_shutdown(self):
        if self._shutdown_job is None:
            # 抖音已有明确退出等待上限；其他平台显示估计值，仍以实际收尾为准。
            if hasattr(self.transport, 'detach_for_shutdown'):
                self.window.set_shutdown_estimate(self.transport.shutdown_timeout)
            self.state.closing = True
            self.state.stop_operation = True
            self.timer.stop()
            self._shutdown_job = asyncio.create_task(self.shutdown())

    async def shutdown(self):
        LOG.info('开始退出收尾：平台=%s；实例=%s；轮询在途=%s',self.platform_name,self.state.installed,
                 bool(self._poll_job and not self._poll_job.done()))
        if self._closed.is_set():
            return
        self.state.closing = True
        self.state.stop_operation = True
        self.timer.stop()
        if self._debug_export is not None:
            await self._debug_export.close()
        if self._startup_cleanup_job is not None and not self._startup_cleanup_job.done():
            self._startup_cleanup_job.cancel()
            try:await self._startup_cleanup_job
            except asyncio.CancelledError:pass
        await self.season_insight.close()
        await self.voice.close()
        await self.flag_upgrade.close()
        if self._controls_job and not self._controls_job.done():
            await self._controls_job
        if self._recovery_job is not None and not self._recovery_job.done():
            self._recovery_job.cancel()
            try:await self._recovery_job
            except asyncio.CancelledError:pass
        if self._graphics_job is not None and not self._graphics_job.done():
            self._graphics_job.cancel()
            try:await self._graphics_job
            except asyncio.CancelledError:pass
        if self.auction is not None:
            await self.auction.close()
        if self.fengdu_auction is not None:
            await self.fengdu_auction.close()
        if hasattr(self.transport, 'detach_for_shutdown'):
            await self._shutdown_douyin()
            return
        try:
            await self.desire.wait_operation()
            await self.season.wait_operation()
            await self.legion.wait_operation()
            await self.wait_operation()
            if self._poll_job and self._poll_job is not asyncio.current_task():
                await asyncio.shield(self._poll_job)
            await self.transport.wait_idle()
            if self.state.installed and self.transport.connected:
                # The WeChat resident stop only destroyed its own overlays.
                # Remove the persistent collector before closing the CDP channel.
                if hasattr(self.transport, 'damage_stop'):
                    try:
                        await self.transport.damage_stop()
                    except Exception as exc:
                        LOG.warning('退出时停止伤害采集失败：%s', exc)
                if hasattr(self.transport, 'season_call'):
                    try:
                        await self.transport.season_call('stop')
                        if self.season._injected:
                            await self.season.drain_events()
                    except Exception as exc:
                        LOG.warning('退出时停止血月标注失败：%s', exc)
                try:
                    await self.transport.call('stop')
                except Exception:
                    pass
            await self.transport.close()
            # 插件操作全部收尾后才停止内部调试worker；不停止微信进程。
        finally:
            if sys.platform == 'win32':
                # 微信控件会话（PowerShell UIA + Win32）只在 Windows 上会被拉起。
                from .wechat_ui_worker import close as close_wechat_ui
                await close_wechat_ui()
                from .wechat_launch import close_native
                try:await close_native()
                except Exception as exc:LOG.warning('微信原生会话收尾失败：%s',exc)
            # 前面的游戏清理失败时也必须回收监听 9421 的 worker。
            self.service.shutdown(wait=True)
            self.state.installed = self.state.configured = None
            self.window.reset_session()
            self.keep_awake.release()
            self._closed.set()
            LOG.info('游戏操作收尾完成，关闭插件窗口：平台=%s',self.platform_name)
            self.window.complete_shutdown()

    async def _shutdown_douyin(self):
        """抖音游戏失联时也能退出桌面；不据此认定在途请求已取消。"""
        drain = None
        try:
            try:
                self.transport.begin_shutdown()
            except Exception as exc:
                LOG.warning('抖音退出通知写入失败：%s', exc)

            async def finish():
                await self.desire.wait_operation()
                await self.season.wait_operation()
                await self.legion.wait_operation()
                await self.wait_operation()
                if self._poll_job and self._poll_job is not asyncio.current_task():
                    await asyncio.shield(self._poll_job)
                await self.transport.wait_idle()
                if self.state.installed and self.transport.connected:
                    try:
                        await self.transport.call('stop')
                    except Exception:
                        pass
                await self.transport.close()

            drain = asyncio.create_task(finish())
            done, _ = await asyncio.wait({drain}, timeout=self.transport.shutdown_timeout)
            if done:
                await drain
            else:
                LOG.warning('抖音退出等待已到上限，断开本地通道；未确认的游戏操作不重发')
                self.transport.detach_for_shutdown()
        except Exception as exc:
            LOG.warning('抖音退出收尾异常，继续关闭本地窗口：%s', exc)
        finally:
            self.transport.detach_for_shutdown()
            if drain is not None and not drain.done():
                drain.cancel()
                drain.add_done_callback(lambda task: task.exception() if not task.cancelled() else None)
            self.service.shutdown(wait=False)
            self.state.installed = self.state.configured = None
            self.window.set_operation_running(False)
            self.window.reset_session()
            self.keep_awake.release()
            self._closed.set()
            LOG.info('游戏操作收尾完成，关闭插件窗口：平台=%s',self.platform_name)
            self.window.complete_shutdown()

    async def wait_closed(self):
        await self._closed.wait()
