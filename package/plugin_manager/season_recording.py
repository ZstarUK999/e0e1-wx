"""血月整场录制：按开关驱动游戏内录制脚本，增量取回事件落盘，场次结束后生成回放网页。

只负责"取数与落盘"，不参与血月自动化；录制是只读的，独立于血月总开关。
落盘位置：logs/season_recordings/<开录日期时间>_<战场ID>/{events.jsonl, replay.html, summary.json}
"""
from __future__ import annotations

import asyncio
import json
import logging
import time
from datetime import datetime
from pathlib import Path

from .season_recording_replay import build_from_directory

LOG = logging.getLogger('plugin_manager')

RECORD_DIR = Path('logs') / 'season_recordings'
PULL_SECONDS = 2.0


class RecordingWriter:
    """把事件按场次追加到目录；同一战场同一场（含中途重注入的新段）写进同一目录。"""

    def __init__(self, root: Path = RECORD_DIR):
        self.root = Path(root)
        self.folders: dict[str, Path] = {}

    def folder_for(self, event: dict) -> Path:
        war = str(event.get('_war') or 'unknown')
        folder = self.folders.get(war)
        if folder is None:
            stamp = datetime.fromtimestamp((event.get('wall') or time.time() * 1000) / 1000).strftime('%Y%m%d-%H%M%S')
            existing = sorted(self.root.glob(f'*_{war}')) if self.root.exists() else []
            # 断点续传：战场 ID 每场唯一，插件重启、重新挂载或中途离图再进，都接着写同一目录，收尾时重新生成回放。
            recent = existing[-1] if existing else None
            folder = recent or self.root / f'{stamp}_{war}'
            folder.mkdir(parents=True, exist_ok=True)
            self.folders[war] = folder
        return folder

    def append(self, events: list[dict]) -> list[Path]:
        finished = []
        by_folder: dict[Path, list[str]] = {}
        for event in events:
            folder = self.folder_for(event)
            row = {k: v for k, v in event.items() if k not in ('_war', 'size')}
            by_folder.setdefault(folder, []).append(json.dumps(row, ensure_ascii=False))
            if event.get('kind') == 'end':
                finished.append(folder)
                self.folders.pop(str(event.get('_war')), None)
        for folder, lines in by_folder.items():
            with (folder / 'events.jsonl').open('a', encoding='utf-8') as handle:
                handle.write('\n'.join(lines) + '\n')
        return finished


def recording_roster(war_id: str, root: Path = RECORD_DIR) -> list[dict]:
    """这场战场的录制名单（玩家 → 本场阴司），给血月数据透视对照阴司用。

    生成回放时会写 roster.json；这里只读文件，不在界面线程里解析整场录制。
    """
    war_id = str(war_id or '')
    root = Path(root)
    if not war_id or not root.exists():
        return []
    rows: dict[int, dict] = {}
    for folder in sorted(root.glob(f'*_{war_id}')):
        path = folder / 'roster.json'
        data = None
        try:
            data = json.loads(path.read_text(encoding='utf-8'))
        except (OSError, ValueError):
            continue  # 还没生成过回放（或生成于加名单之前）：在录制列表里点「重新生成」即可补上
        for row in (data or {}).get('rows') or ():
            rows[int(row['id'])] = row
    return list(rows.values())


def list_recordings(root: Path = RECORD_DIR) -> list[dict]:
    """历史录制：新的在前。未收尾的（没有 replay.html）标记为录制中/中断。"""
    root = Path(root)
    rows = []
    if not root.exists():
        return rows
    for folder in sorted((p for p in root.iterdir() if p.is_dir()), reverse=True):
        summary, title = {}, folder.name
        try:
            summary = json.loads((folder / 'summary.json').read_text(encoding='utf-8'))
            title = summary.get('title') or title
        except (OSError, ValueError):
            pass
        events = folder / 'events.jsonl'
        rows.append({'folder': folder, 'title': title, 'html': folder / 'replay.html',
                     'done': (folder / 'replay.html').exists(), 'duration': summary.get('duration'),
                     'bytes': events.stat().st_size if events.exists() else 0,
                     'saved': datetime.fromtimestamp(folder.stat().st_mtime).strftime('%m-%d %H:%M')})
    return rows


class SeasonRecordingFeature:
    def __init__(self, transport, state, panel, root: Path = RECORD_DIR):
        self.transport, self.state, self.panel = transport, state, panel
        self.writer = RecordingWriter(root)
        self.root = Path(root)
        self.cursor = 0
        self.instance = None
        self.session_key = None
        self.configured = None
        self.next_pull = 0.0
        self._finishing = False
        self.war_by_sid: dict[str, str] = {}
        self.jobs: set[asyncio.Task] = set()
        self.last_status = None
        # 由 runtime 接上：血月透视的战报库路径，和"拉取本场战报"的协程（返回是否拉到）。
        # 回放用战报确定每次击杀/阵亡的真正对手。
        self.reports_path: Path | None = None
        self.fetch_reports = None

    def reset(self):
        """新挂载：游戏里的录制脚本与游标都可能是新的。已写入的文件保持不动。"""
        self.cursor = 0
        self.instance = None
        self.configured = None
        self.session_key = None
        self.next_pull = 0.0
        self._finishing = False
        self.war_by_sid.clear()

    def _supported(self):
        return callable(getattr(self.transport, 'season_record', None))

    async def poll(self, config: dict):
        enabled = bool(((config.get('bloodmoon') or {}).get('recording') or {}).get('enabled'))
        if not self._supported() or not self.state.installed or not self.transport.connected:
            return
        if self.session_key != self.state.installed:
            self.reset()
            self.session_key = self.state.installed
        if not enabled and self.configured is not True and not self._finishing:
            return  # 从未开过录制：不注入脚本
        now = time.monotonic()
        if self.configured != enabled:
            self._finishing = not enabled
            status = await self.transport.season_record('configure', {'enabled': enabled})
            self.configured = enabled
            self.next_pull = 0.0
            self._show(status)
            LOG.info('血月录制开关已同步：enabled=%s status=%s', enabled, _brief(status))
        if now < self.next_pull:
            return
        self.next_pull = now + PULL_SECONDS
        await self._drain()

    async def _drain(self):
        deadline = time.monotonic() + .04
        for _ in range(20):
            result = await self.transport.season_record('pull', {'ack': self.cursor, 'instance': self.instance})
            if not isinstance(result, dict) or not result.get('ok'):
                if result is None:
                    self.configured = None  # 脚本不见了：下一拍重注入并重新下发开关
                return
            if result.get('instance') != self.instance:
                # 游戏里的录制脚本是新实例：游标从头算，开关重新下发。
                if self.instance is not None:
                    self.configured = None
                self.instance, self.cursor = result.get('instance'), 0
            events = result.get('events') or []
            if events:
                for event in events:
                    if event.get('kind') == 'session':
                        try:
                            self.war_by_sid[event['sid']] = str(json.loads(event.get('data') or '{}').get('warId') or 'unknown')
                        except ValueError:
                            self.war_by_sid[event['sid']] = 'unknown'
                    event['_war'] = self.war_by_sid.get(event.get('sid'), 'unknown')
                finished = await asyncio.to_thread(self.writer.append, events)
                self.cursor = max(int(e.get('seq') or 0) for e in events)
                for event in events:
                    if event.get('kind') == 'end':
                        self.war_by_sid.pop(event.get('sid'), None)
                for folder in finished:
                    self._build(folder)
            self._show(result)
            if not result.get('more') and not (self._finishing and events):
                self._finishing = False
                return
            if time.monotonic() >= deadline:
                break
        # Resume on the next poll. On disable, also acknowledge the final disk write.
        self.next_pull = 0.0

    def _build(self, folder: Path):
        async def run():
            try:
                path = await asyncio.to_thread(build_from_directory, folder, self.reports_path)
                LOG.info('血月回放已生成：%s', path)
                if self.panel is not None:
                    self.panel.set_recording_message(f'回放已生成：{path}')
                    self.panel.refresh_recordings()
                war, ended = _war_of(folder)
                if self.fetch_reports is not None and war and ended:
                    # 战场已结束：走血月透视的全场扫描拉玩家对战战报，拉完再生成一次，回放里就有确切的击杀对手。
                    if self.panel is not None:
                        self.panel.set_recording_message(f'回放已生成，正在拉取本场战报以确定击杀对手…（{war}）')
                    if await self.fetch_reports(war):
                        path = await asyncio.to_thread(build_from_directory, folder, self.reports_path)
                        LOG.info('血月回放已按战报更新：%s', path)
                        if self.panel is not None:
                            self.panel.set_recording_message(f'回放已按战报更新：{path}')
                            self.panel.refresh_recordings()
                    elif self.panel is not None:
                        self.panel.set_recording_message(f'回放已生成：{path}（未能拉取战报，击杀对手为推测；可在血月透视里拉取后点"重新生成回放"）')
            except Exception as exc:  # 回放失败不影响录制文件
                LOG.exception('血月回放生成失败：%s', folder)
                if self.panel is not None:
                    self.panel.set_recording_message(f'回放生成失败：{exc}（原始录制已保存在 {folder}）')
        job = asyncio.ensure_future(run())
        self.jobs.add(job)
        job.add_done_callback(self.jobs.discard)

    def rebuild(self, folder: Path):
        """面板手动重新生成（中断未收尾的录制也能出回放）。"""
        self._build(Path(folder))

    def _show(self, status):
        if self.panel is None or not isinstance(status, dict):
            return
        self.last_status = status
        self.panel.set_recording_status(status)


def _war_of(folder: Path) -> tuple[str, bool]:
    """从 summary.json 取战场 ID，以及战场是否已结束（结束后服务端战报才完整）。"""
    try:
        summary = json.loads((Path(folder) / 'summary.json').read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return '', False
    meta = summary.get('meta') or {}
    end = meta.get('endTime') or 0
    try:
        end = float(end)
    except (TypeError, ValueError):
        end = 0
    return str(meta.get('warId') or ''), bool(end) and time.time() * 1000 > end


def _brief(status):
    if not isinstance(status, dict):
        return repr(status)
    return {k: status.get(k) for k in ('enabled', 'recording', 'buffered', 'dropped', 'lastError')}
