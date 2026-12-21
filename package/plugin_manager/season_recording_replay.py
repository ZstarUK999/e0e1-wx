"""血月整场录制的离线重放：按游戏的合并规则还原战场，抽出时间线并生成回放网页。

只读录制文件（events.jsonl），不连游戏。合并规则与游戏 o4e 的 setValue 一致：
包里出现的字段覆盖，没出现的不动；表（按 ID 的 Map）里值为 null 的 ID 删除；数组整体替换。
keyframe / override 事件整份替换当前状态，reset 清空。
"""
from __future__ import annotations

import json
import logging
import math
from collections import defaultdict
from datetime import datetime
from functools import lru_cache
from pathlib import Path

BUILDING_TYPES = {1: '阴司营地', 2: '石鼎', 3: '铜鼎', 4: '金鼎', 5: '镇魂鼎', 6: '阎王鼎'}
# SeasonBuildingCfg.scorePerOccupy（按 cfgId，取自游戏配置缓存）。游戏界面上的阴司积分是
# getSeasonMapLegionScore = legion.score + 该阴司当前占领的每个建筑的 scorePerOccupy，并不是只看 legion.score。
SCORE_PER_OCCUPY = {1: 3, 2: 1, 3: 3, 4: 7, 5: 1, 6: 15}


def legion_score_track(legion_track, building_track, buildings):
    """把服务器的基础分和建筑占领合成游戏显示的阴司积分：每行 [t, 显示积分, 基础分]。"""
    timeline = [(row[0], 0, key, row[1]) for key, rows in legion_track.items() for row in rows]
    timeline += [(row[0], 1, key, row[1]) for key, rows in building_track.items() for row in rows]
    timeline.sort(key=lambda item: (item[0], item[1]))
    base, owner, held, last, out = {}, {}, defaultdict(float), {}, defaultdict(list)
    for t, kind, key, value in timeline:
        if kind == 0:
            base[key] = value
            touched = {key}
        else:
            if owner.get(key, '') == value:
                continue
            b = buildings.get(key) or {}
            points = SCORE_PER_OCCUPY.get(b.get('cfg') or b.get('type'), 0)
            touched = set()
            if owner.get(key):
                held[owner[key]] -= points
                touched.add(owner[key])
            if value:
                held[value] += points
                touched.add(value)
            owner[key] = value
        for lid in touched:
            total = base.get(lid, 0) + held[lid]
            if last.get(lid) != total:
                last[lid] = total
                out[lid].append([t, total, base.get(lid, 0)])
    return out, last
ROLE_STATES = {0: '未入场', 1: '待命', 2: '行军', 3: '战斗', 4: '阵亡', 5: '观战'}
NOTICES = {
    'season_notifybattleend': 'PVP战斗结束',
    'season_notifyattackbuildingend': '攻城战斗结束',
    'season_notifyfirstoccupy': '首次占领',
    'season_notifyseasonbattlesettlement': '整场结算',
    'season_notifybekicked': '被踢出战场',
    'season_startattackbuildingresp': '发起攻城',
}


def merge(target: dict, patch) -> dict:
    """游戏 setValue 的差量合并（无类型表时的等价规则）。"""
    if not isinstance(patch, dict):
        return target
    for key, value in patch.items():
        if value is None:
            target.pop(key, None)
        elif isinstance(value, dict) and '$b64' not in value:
            current = target.get(key)
            target[key] = merge(current if isinstance(current, dict) else {}, value)
        else:
            target[key] = value
    return target


def load_events(path: Path) -> list[dict]:
    events = []
    with Path(path).open(encoding='utf-8') as handle:
        for line in handle:
            line = line.strip()
            if not line:
                continue
            try:
                events.append(json.loads(line))
            except ValueError:
                continue  # 写到一半被中断的最后一行
    events.sort(key=lambda e: (e.get('wall', 0), e.get('seq', 0)))
    return events


def _payload(event):
    data = event.get('data')
    if isinstance(data, str):
        try:
            return json.loads(data)
        except ValueError:
            return None
    return data


def _num(value, default=0.0):
    # 快路径：录制里绝大多数是现成的数字（全场要调用两百多万次）
    if type(value) is int:
        return float(value)
    if type(value) is float:
        return value if math.isfinite(value) else default
    try:
        number = float(value)
    except (TypeError, ValueError):
        return default
    return number if math.isfinite(number) else default


def _ms(value):
    """游戏时间戳统一成毫秒：秒级（~1e9）乘 1000，毫秒级（~1e12）原样；Date 字段录下来是 ISO 字符串。"""
    if type(value) is str and 'T' in value:
        return _iso_ms(value)
    number = _num(value)
    if number <= 0:
        return 0.0
    return number if number > 1e11 else number * 1000.0


@lru_cache(maxsize=65536)
def _iso_ms(value: str) -> float:
    # 同一个 enTime / startTime 会随建筑每次补丁重复出现上百次，解析结果缓存起来
    try:
        return datetime.fromisoformat(value.replace('Z', '+00:00')).timestamp() * 1000.0
    except ValueError:
        return 0.0


def _pos(row):
    pos = row.get('position') if isinstance(row, dict) else None
    if not isinstance(pos, dict):
        return None
    return [_num(pos.get('x')), _num(pos.get('y'))]


def _clock(events):
    """事件时刻：优先服务器时间；缺的用本机时间加中位偏移补齐。"""
    offsets = sorted(_ms(e['st']) - e['wall'] for e in events if _ms(e.get('st')) > 0 and e.get('wall'))
    offset = offsets[len(offsets) // 2] if offsets else 0.0
    return lambda e: _ms(e.get('st')) if _ms(e.get('st')) > 0 else _num(e.get('wall')) + offset


LOG = logging.getLogger('plugin_manager')


class _Tracker:
    """逐事件维护战场状态，只在实体字段变化时记一条轨迹点。"""

    def __init__(self):
        self.state: dict = {}
        self.roles, self.buildings, self.legions = {}, {}, {}
        self.role_track, self.building_track, self.legion_track = defaultdict(list), defaultdict(list), defaultdict(list)
        self.moves, self.events = {}, []
        # 建筑队列：members（谁在建筑上、何时入驻）与 battleInfo（进攻方 → 对手 tId、开战时间），和游戏队列面板同源
        self.queue_track, self._last_queue = defaultdict(list), {}
        self._last_role, self._last_building, self._last_legion = {}, {}, {}
        # 首占（building.firstOccupied：阴司 → 结算时刻 ms）。游戏在开打后固定时刻按当时归属结算，只有营地、金鼎、阎王鼎有
        self.first_occupied: dict = {}

    def legion_name(self, legion_id):
        row = self.legions.get(str(legion_id))
        return row['name'] if row and row.get('name') else (f'阵营{legion_id}' if legion_id else '无主')

    def role_name(self, role_id):
        row = self.roles.get(str(role_id))
        return row['name'] if row and row.get('name') else f'#{role_id}'

    def observe(self, t, touched=None):
        state = self.state

        def items(section):
            # 增量补丁只看改动过的键（逐条补丁都扫全部玩家/建筑会让生成慢很多）
            table = state.get(section) or {}
            if touched is None:
                return table.items()
            return [(key, table[key]) for key in touched.get(section, ()) if key in table]
        for key, legion in items('legions'):
            if not isinstance(legion, dict):
                continue
            self.legions[key] = {'id': key, 'name': str(legion.get('name') or ''), 'power': _num(legion.get('power'))}
            snapshot = (_num(legion.get('score')),)
            if self._last_legion.get(key) != snapshot:
                self._last_legion[key] = snapshot
                self.legion_track[key].append([t, *snapshot])
        for key, role in items('roles'):
            if not isinstance(role, dict):
                continue
            self.roles[key] = {'id': key, 'name': str(role.get('name') or ''), 'legion': str(role.get('lId') or ''),
                               'power': _num(role.get('power')) or _num((role.get('planPower') or [0])[0] if isinstance(role.get('planPower'), list) and role.get('planPower') else 0),
                               # planPower = [本体战力, 赛季战力]；power 是游戏算好的总战力
                               'basePower': _num(role['planPower'][0]) if isinstance(role.get('planPower'), list) and role['planPower'] else self.roles.get(key, {}).get('basePower', 0),
                               'seasonPower': _num(role['planPower'][1]) if isinstance(role.get('planPower'), list) and len(role['planPower']) > 1 else 0,
                               'flag': int(_num(role.get('flagId'))),
                               'skin': int(_num(role.get('skin'))) or self.roles.get(key, {}).get('skin', 0),
                               # 头像：平台头像地址 img 与 headIcon [头像 id, 框 id]，补丁里没带时沿用上次的
                               'img': str(role.get('img') or '') or self.roles.get(key, {}).get('img', ''),
                               'head': [int(_num(v)) for v in role['headIcon']] if isinstance(role.get('headIcon'), list) and role.get('headIcon')
                               else self.roles.get(key, {}).get('head', [])}
            pos = _pos(role) or [None, None]
            snapshot = (int(_num(role.get('state'))), pos[0], pos[1], _num(role.get('score')),
                        int(_num(role.get('killRoleNum'))), int(_num(role.get('dieNum'))),
                        int(_num(role.get('killGuardNum'))), _num(role.get('curHP')), int(_num(role.get('energy'))))
            previous = self._last_role.get(key)
            if previous != snapshot:
                if previous is not None:
                    name = f"{self.role_name(key)}（{self.legion_name(self.roles[key]['legion'])}）"
                    if snapshot[4] > previous[4]:
                        self.events.append([t, 'kill', f'{name} 击杀玩家 +{snapshot[4] - previous[4]}', key])
                    if snapshot[6] > previous[6]:
                        self.events.append([t, 'guard', f'{name} 击杀守卫 +{snapshot[6] - previous[6]}', key])
                    if snapshot[5] > previous[5]:
                        self.events.append([t, 'death', f'{name} 阵亡', key])
                self._last_role[key] = snapshot
                self.role_track[key].append([t, *snapshot])
        for key, building in items('buildings'):
            if not isinstance(building, dict):
                continue
            pos = _pos(building) or [0, 0]
            self.buildings[key] = {'id': key, 'type': int(_num(building.get('bType'))), 'cfg': int(_num(building.get('cfgId'))),
                                   'x': pos[0], 'y': pos[1], 'maxHP': _num(building.get('maxHP'))}
            members = building.get('members') if isinstance(building.get('members'), dict) else {}
            owner = str(building.get('ownerId') or '')
            owner = '' if owner == '0' else owner
            snapshot = (owner, _num(building.get('curHP')), _num(building.get('maxHP')), len(members))
            previous = self._last_building.get(key)
            if previous != snapshot:
                if previous is not None and previous[0] != owner:
                    title = BUILDING_TYPES.get(self.buildings[key]['type'], '建筑')
                    text = (f'{self.legion_name(owner)} 占领 {title}' + (f'（原属 {self.legion_name(previous[0])}）' if previous[0] else '')
                            if owner else f'{title} 变为无主（原属 {self.legion_name(previous[0])}）')
                    self.events.append([t, 'capture', text, key])
                self._last_building[key] = snapshot
                self.building_track[key].append([t, *snapshot])
            first = building.get('firstOccupied')
            if isinstance(first, dict):
                for lid, when in first.items():
                    if when is not None and str(lid) not in self.first_occupied.get(key, {}):
                        self.first_occupied.setdefault(key, {})[str(lid)] = (_ms(when), t)
            battles = building.get('battleInfo') if isinstance(building.get('battleInfo'), dict) else {}
            queue = (tuple(sorted((str(rid), _ms((m or {}).get('enTime')) if isinstance(m, dict) else 0) for rid, m in members.items())),
                     tuple(sorted((str(rid), str(int(_num((b or {}).get('tId')))), _ms((b or {}).get('startTime'))) for rid, b in battles.items() if isinstance(b, dict))))
            if self._last_queue.get(key) != queue:
                self._last_queue[key] = queue
                self.queue_track[key].append([t, [list(m) for m in queue[0]], [list(b) for b in queue[1]]])
        for key, move in items('moveInfos'):
            if not isinstance(move, dict):
                continue
            start, arrive = _ms(move.get('start')), _ms(move.get('arrive'))
            src, dst = move.get('from') or {}, move.get('to') or {}
            if start <= 0 or arrive <= start:
                continue
            skin = int(_num((move.get('player') or {}).get('skin'))) if isinstance(move.get('player'), dict) else 0
            if skin and key in self.roles:
                self.roles[key]['skin'] = skin
            self.moves[(key, start)] = [key, start, arrive, _num(src.get('x')), _num(src.get('y')),
                                        _num(dst.get('x')), _num(dst.get('y'))]


def _touched(patch):
    out = {}
    if isinstance(patch, dict):
        for section in ('roles', 'buildings', 'legions', 'moveInfos'):
            value = patch.get(section)
            if isinstance(value, dict):
                out[section] = set(value)
    return out


def build_replay(events: list[dict]) -> dict:
    """把录制事件还原成回放数据。时间单位：相对开录的秒。"""
    clock = _clock(events)
    tracker = _Tracker()
    meta, geometry, raw_count, notices, segments, gaps, dropped = {}, None, 0, 0, [], [], 0
    times = [clock(e) for e in events] or [0.0]
    origin = min(times)
    last_sid, last_t = None, None
    for event, absolute in zip(events, times):
        t = round((absolute - origin) / 1000.0, 3)
        kind, sid = event.get('kind'), event.get('sid')
        if sid != last_sid:
            if last_sid is not None and last_t is not None and t - last_t > 2:
                gaps.append([last_t, t])
                tracker.events.append([t, 'gap', f'录制中断 {t - last_t:.0f} 秒后恢复', ''])
            segments.append(sid)
            last_sid = sid
        last_t = t
        if kind == 'session':
            meta = _payload(event) or meta
        elif kind == 'geometry':
            geometry = _payload(event) or geometry
        elif kind in ('keyframe', 'override'):
            data = _payload(event)
            if isinstance(data, dict):
                tracker.state = data
                tracker.observe(t)
        elif kind == 'patch':
            data = _payload(event)
            if isinstance(data, dict):
                merge(tracker.state, data)
                tracker.observe(t, _touched(data))
        elif kind == 'reset':
            tracker.state = {}
        elif kind == 'msg':
            if event.get('raw'):
                raw_count += 1
            cmd = event.get('cmd') or ''
            if cmd in NOTICES and cmd != 'season_gzipresp':
                notices += 1
                body = _payload(event)
                detail = ''
                if isinstance(body, dict):
                    parts = [f'{k}={v}' for k, v in body.items() if isinstance(v, (int, float, str)) and str(v)][:4]
                    detail = '：' + '，'.join(parts) if parts else ''
                tracker.events.append([t, 'notice', NOTICES[cmd] + detail, cmd])
        elif kind == 'end':
            tracker.events.append([t, 'end', '录制结束（' + {'left': '离开战场', 'switched': '切换战场', 'disabled': '关闭录制',
                                                       'stopped': '手动停止', 'map_replaced': '战场数据重置'}.get(event.get('reason'), str(event.get('reason') or '')) + '）', ''])
    duration = max(0.0, (max(times) - origin) / 1000.0)
    moves = sorted(([m[0], round((m[1] - origin) / 1000.0, 3), round((m[2] - origin) / 1000.0, 3), *m[3:]]
                    for m in tracker.moves.values()), key=lambda m: m[1])
    tracker.events.sort(key=lambda e: e[0])
    rel = lambda ms: round((ms - origin) / 1000.0, 1) if ms else None
    # 差量存：[t, 新入驻 [[rid, 入驻秒]], 离开 [rid], 新交战 [[进攻方, 对手tId, 开战秒]], 结束交战 [进攻方]]，网页按时间顺序叠加还原
    queue_track = {}
    for key, rows in tracker.queue_track.items():
        if not any(row[1] or row[2] for row in rows):
            continue
        out, prev_m, prev_b = [], {}, None
        for t, members, battles in rows:
            cur = dict(members)
            add = [[rid, rel(en)] for rid, en in members if prev_m.get(rid) != en]
            gone = [rid for rid in prev_m if rid not in cur]
            fights = {a: [b, rel(st)] for a, b, st in battles}
            prev_f = prev_b or {}
            f_add = [[a, *v] for a, v in fights.items() if prev_f.get(a) != v]
            f_gone = [a for a in prev_f if a not in fights]
            out.append([t, add, gone, f_add, f_gone])
            prev_m, prev_b = cur, fights
        queue_track[key] = out
    legion_track, final_score = legion_score_track(tracker.legion_track, tracker.building_track, tracker.buildings)
    stats = []
    for key, legion in tracker.legions.items():
        members = [r for r in tracker.roles.values() if r['legion'] == key]
        kills = sum(tracker._last_role.get(r['id'], (0,) * 8)[4] for r in members)
        deaths = sum(tracker._last_role.get(r['id'], (0,) * 8)[5] for r in members)
        guards = sum(tracker._last_role.get(r['id'], (0,) * 8)[6] for r in members)
        held = 0.0
        for bid, track in tracker.building_track.items():
            for index, row in enumerate(track):
                end = track[index + 1][0] if index + 1 < len(track) else duration
                if row[1] == key:
                    held += max(0.0, end - row[0])
        stats.append({'id': key, 'name': legion['name'] or f'阵营{key}', 'members': len(members),
                      'score': final_score.get(key, tracker._last_legion.get(key, (0,))[0]), 'kills': kills, 'deaths': deaths,
                      'guardKills': guards, 'holdSeconds': round(held, 1),
                      'buildings': sum(1 for v in tracker._last_building.values() if v[0] == key)})
    stats.sort(key=lambda s: (-s['score'], -s['buildings']))
    return {
        'meta': meta, 'geometry': geometry, 'duration': round(duration, 3), 'origin': origin,
        'roles': tracker.roles, 'buildings': tracker.buildings, 'legions': tracker.legions,
        'roleTrack': tracker.role_track, 'buildingTrack': tracker.building_track, 'legionTrack': legion_track,
        'moves': moves, 'events': tracker.events, 'stats': stats, 'queueTrack': queue_track,
        'firstOccupied': {bid: [[lid, rel(ms) if ms else seen] for lid, (ms, seen) in rows.items()] for bid, rows in tracker.first_occupied.items()},
        'coverage': {'事件数': len(events), '录制段数': len(segments), '中断': len(gaps), '原始gzip包': raw_count,
                     '通知': notices, '行军': len(moves), '缓冲丢弃': dropped,
                     '地图几何': '已记录' if geometry else '未取到'},
    }


def replay_title(replay: dict) -> str:
    meta = replay.get('meta') or {}
    cfg = meta.get('cfg') or {}
    name = meta.get('battleName') or '血月战场'
    return f"{name} · 战场 {meta.get('warId') or '?'} · 地图 {cfg.get('mapResId') or (replay.get('geometry') or {}).get('mapResId') or '?'}"


def write_replay_html(replay: dict, path: Path) -> Path:
    from .season_recording_html import render
    path = Path(path)
    path.write_text(render(replay_title(replay), replay), encoding='utf-8')
    return path


def attach_art(replay: dict, folder: Path, asset_dirs=None) -> None:
    """有本机原版素材（tools/season_assets.py 下载）时给回放加原版底图；没有就保持纯色六边形。"""
    from .season_map_art import ASSET_DIR, data_mesh, building_cells, find_tmx, parse_tmx, replay_art
    meta, geometry = replay.get('meta') or {}, replay.get('geometry')
    map_res_id = (meta.get('cfg') or {}).get('mapResId') or (geometry or {}).get('mapResId') or ''
    for asset_dir in asset_dirs or (Path(folder).parent.parent / 'season_assets', ASSET_DIR):
        try:
            skins = {r.get('skin') for r in (replay.get('roles') or {}).values() if r.get('skin')}
            art = replay_art(asset_dir, folder, map_res_id, geometry, build_id=(meta.get('cfg') or {}).get('buildId') or 0, skins=skins)
        except (OSError, ValueError, AttributeError):
            LOG.warning('血月地图素材解析失败：%s，地图 %s', asset_dir, map_res_id, exc_info=True)
            art = None
        if art and art.get('images'):
            replay['art'] = art
            try:
                from .season_map_art import avatar_art
                art['avatars'] = avatar_art(asset_dir, replay.get('roles') or {})
            except Exception:  # 头像只是锦上添花，失败不影响回放
                art['avatars'] = {}
            if not geometry:  # 没录到几何时用原版地图补
                tmx = parse_tmx(find_tmx(asset_dir, map_res_id, geometry))
                replay['geometry'] = {'mapResId': art['map'], 'width': tmx['width'], 'height': tmx['height'],
                                      'dataMesh': data_mesh(tmx), 'navMesh': data_mesh(tmx), 'oddStaggerDown': True,
                                      'buildingTiles': [[x, y, t] for (x, y), (t, _s) in building_cells(tmx).items() if t],
                                      'tileW': tmx['tilewidth'], 'tileH': tmx['tileheight']}
            return


def default_reports_path() -> Path | None:
    """血月透视的战报库（插件数据目录下 season_reports.sqlite3）；找不到返回 None。"""
    import os
    root = os.environ.get('LOCALAPPDATA')
    path = Path(root) / 'e0e1' / 'e0e1-wx-plugins' / 'season_reports.sqlite3' if root else None
    return path if path and path.exists() else None


def attach_duels(replay: dict, reports_path: Path | None) -> int:
    """从血月透视缓存的"玩家对战"战报里取本场一对一记录：[相对秒, 进攻方, 对手, 胜者, 建筑类型]。

    战报只覆盖被拉取过的玩家（一般是本阴司全员，含他们与任何人的对局），按 battleId 去重。"""
    war = str((replay.get('meta') or {}).get('warId') or '')
    if not war or not reports_path or not Path(reports_path).exists():
        return 0
    import sqlite3
    origin = replay.get('origin') or 0
    duels = {}
    try:
        db = sqlite3.connect(f'file:{Path(reports_path).as_posix()}?mode=ro', uri=True, timeout=5)
        try:
            rows = db.execute("SELECT payload FROM reports WHERE key LIKE ? AND key LIKE '%:players'", (war + ':%',)).fetchall()
        finally:
            db.close()
    except sqlite3.Error:
        LOG.exception('读取血月战报库失败：%s', reports_path)
        return 0
    for (payload,) in rows:
        try:
            snapshot = json.loads(payload)
        except ValueError:
            continue
        for row in snapshot.get('rows') or []:
            try:
                bid = str(row['battleId'])
                atk = str(row['roleInfo']['roleId'])
                tar = str(row['tarRoleInfo']['roleId'])
            except (KeyError, TypeError):
                continue
            t = _ms(row.get('time'))
            if not t or bid in duels:
                continue
            duels[bid] = [round((t - origin) / 1000.0, 1), atk, tar, str(row.get('winRoleId') or ''), int(_num(row.get('buildingId')))]
    replay['duels'] = sorted(duels.values(), key=lambda d: d[0])
    replay.setdefault('coverage', {})['玩家对战战报'] = len(replay['duels'])
    return len(replay['duels'])


def attach_insight(replay: dict, data_dir: Path | None = None) -> bool:
    """本机有这场的血月数据透视缓存时，把阴司列表和全场个人排名带进报告的「数据透视」页。"""
    try:
        from .season_recording_insight import insight_tables
        tables = insight_tables((replay.get('meta') or {}).get('warId'), data_dir)
    except Exception:
        tables = None
    if tables:
        # 透视缓存里没对上阴司的玩家（「阴司未知」或只是「（推断）」），用录制里玩家自带的 lId 补上：录制看到的是本场实际阴司
        roles, legions = replay.get('roles') or {}, replay.get('legions') or {}
        keys = tables['roles']['keys']
        li, ii = keys.index('legionName'), keys.index('id')
        filled = 0
        for row in tables['roles']['rows']:
            role = roles.get(str(row[ii])) or {}
            name = (legions.get(str(role.get('legion') or '')) or {}).get('name')
            if name and (not row[li] or row[li] in ('阴司未知', '未知') or str(row[li]).endswith('（推断）')):
                row[li] = name
                filled += 1
        tables['legionFilledFromRecording'] = filled
        # 对照：录制里玩家数据自带的杀敌、攻城、死亡（游戏实时计数），和透视按战报统计的放在一起，不一致的网页上标黄
        track = replay.get('roleTrack') or {}
        tables['roles']['columns'] += ['录制杀敌', '录制攻城', '录制死亡']
        tables['roles']['keys'] += ['recKillRoleNum', 'recKillGuardNum', 'recDieNum']
        for row in tables['roles']['rows']:
            last = (track.get(str(row[ii])) or [[]])[-1]
            row += [last[5], last[7], last[6]] if len(last) > 7 else [None, None, None]
        replay['insight'] = tables
    return bool(tables)


def roster_rows(replay: dict) -> list[dict]:
    """录制看到的本场名单：玩家 → 实际所在阴司（玩家数据自带 lId，比战报推断可靠）。"""
    legions = replay.get('legions') or {}
    rows = []
    for key, role in (replay.get('roles') or {}).items():
        legion = str(role.get('legion') or '')
        if not key.isdecimal() or int(key) < 100000 or not legion.isdecimal() or int(legion) <= 0:
            continue
        rows.append({'id': int(key), 'name': role.get('name') or '', 'legionId': legion,
                     'legionName': (legions.get(legion) or {}).get('name') or ''})
    return rows


def write_roster(replay: dict, folder: Path) -> list[dict]:
    rows = roster_rows(replay)
    war = str((replay.get('meta') or {}).get('warId') or '')
    try:
        (Path(folder) / 'roster.json').write_text(json.dumps({'warId': war, 'rows': rows}, ensure_ascii=False), encoding='utf-8')
    except OSError:
        pass
    return rows


_BASE_CACHE: dict = {}


def _base_replay(folder: Path) -> dict:
    """只缓存录制事件的还原结果。素材可在录制结束后补入，图片编码另有文件缓存。"""
    events = folder / 'events.jsonl'
    stat = events.stat()
    key = (str(events.resolve()), stat.st_mtime_ns, stat.st_size)
    cached = _BASE_CACHE.get('key') == key and _BASE_CACHE.get('replay')
    if not cached:
        _BASE_CACHE.clear()
        cached = build_replay(load_events(events))
        _BASE_CACHE.update(key=key, replay=cached)
    replay = dict(cached)  # 浅拷贝：后面只会新增/覆盖顶层键和 coverage
    replay['coverage'] = dict(cached.get('coverage') or {})
    attach_art(replay, folder)
    return replay


def build_from_directory(folder: Path, reports_path: Path | None = None) -> Path:
    """读目录里的 events.jsonl，生成同目录的 replay.html 与 summary.json。"""
    folder = Path(folder)
    replay = _base_replay(folder)
    attach_duels(replay, reports_path or default_reports_path())
    write_roster(replay, folder)
    attach_insight(replay)
    summary = {'title': replay_title(replay), 'duration': replay['duration'], 'stats': replay['stats'],
               'coverage': replay['coverage'], 'meta': replay['meta']}
    (folder / 'summary.json').write_text(json.dumps(summary, ensure_ascii=False, indent=1), encoding='utf-8')
    return write_replay_html(replay, folder / 'replay.html')
