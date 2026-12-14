"""回放报告里的「数据透视」页：把血月数据透视面板的阴司列表和全场个人排名带进离线网页。

数据只读本机缓存（插件数据目录下 season_insight.json 与 season_reports.sqlite3），算法与面板相同：
全场扫描结果优先，其次是本场排名；缺服务端积分时按规则补算；主动复活次数取完整玩家战报。
"""
from __future__ import annotations

import json
import os
from pathlib import Path

LEGION_COLUMNS = [('rank', '排名'), ('name', '阴司'), ('sName', '服务器'), ('score', '积分'),
                  ('fightPower', '战力'), ('memberNum', '人数'), ('id', '阴司ID')]
ROLE_COLUMNS = [('rank', '排名'), ('name', '玩家'), ('legionName', '本场阴司'), ('sName', '服务器'),
                ('score', '积分'), ('killRoleNum', '杀敌'), ('killGuardNum', '攻城'), ('dieNum', '死亡'),
                ('activeReviveCount', '主动复活'), ('fightPower', '战力'), ('statisticsSource', '统计来源'),
                ('scoreSource', '积分来源'), ('id', '玩家ID')]


def default_data_dir() -> Path | None:
    """插件数据目录：Windows 即 %LOCALAPPDATA%/e0e1/e0e1-wx-plugins，Mac 见 paths.data_dir。"""
    from .paths import data_dir
    found = data_dir()
    if found is not None:
        return found
    root = os.environ.get('LOCALAPPDATA')
    return Path(root) / 'e0e1' / 'e0e1-wx-plugins' if root else None


def _plain(value):
    if isinstance(value, (int, float, str)) or value is None:
        return value
    return str(value)


def insight_tables(war_id: str, data_dir: Path | None = None) -> dict | None:
    """本机有这场战场的数据透视缓存时返回 {'legions': {...}, 'roles': {...}}，否则 None。"""
    from .season_affiliation import battle_affiliation
    from .season_legion_statistics import active_revive_count, apply_score, complete_player_reports
    data_dir = Path(data_dir) if data_dir else default_data_dir()
    if not war_id or not data_dir:
        return None
    try:
        cache = json.loads((data_dir / 'season_insight.json').read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return None
    war_id = str(war_id)
    found = [(account, bucket) for account, bucket in cache.items() if isinstance(bucket, dict)
             and (war_id in (bucket.get('ranks') or {}) or war_id in (bucket.get('battlefield_scans') or {}))]
    if not found:
        return None
    # 多个账号都有这场时，取扫描到人数最多的那份
    account, bucket = max(found, key=lambda item: len(((item[1].get('battlefield_scans') or {}).get(war_id) or {}).get('rows') or []))
    ranks = (bucket.get('ranks') or {}).get(war_id) or {}
    scan = (bucket.get('battlefield_scans') or {}).get(war_id)
    reports = dict(bucket.get('reports') or {})
    try:
        from .season_report_store import SeasonReportStore
        reports.update(SeasonReportStore(data_dir / 'season_reports.sqlite3').load_war(account, war_id))  # 只读这场，整库解析要好几秒
    except Exception:
        pass
    if scan and scan.get('rows'):
        rows = [dict(r) for r in scan['rows']]
        for row in rows:
            apply_score(row, ranks.get('scoreRule'))
        rows.sort(key=lambda r: (r.get('score') is None, -(r.get('score') or 0), int(r['id'])))
        rows = [dict(r, rank=i + 1 if r.get('score') is not None else None) for i, r in enumerate(rows)]
    else:
        rows = [dict(r) for r in ranks.get('roles') or []]
    out_roles = []
    for row in rows:
        row.update(battle_affiliation(bucket, war_id, row['id'], include_inferred=True))
        if row.get('observedName'):
            row['name'] = row['observedName']
        snapshot = complete_player_reports(reports, war_id, row['id'])
        row['activeReviveCount'] = active_revive_count(snapshot['rows'], row['id']) if snapshot is not None else None
        out_roles.append([_plain(row.get(key)) for key, _ in ROLE_COLUMNS])
    legions = [[_plain(row.get(key)) for key, _ in LEGION_COLUMNS] for row in ranks.get('legions') or []]
    personal = player_reports(reports, war_id, [row['id'] for row in rows])
    return {'reports': personal, 'warId': war_id, 'fetchedAt': (scan or {}).get('fetchedAt') or '',
            'complete': bool((scan or {}).get('complete')),
            'legions': {'columns': [name for _, name in LEGION_COLUMNS], 'keys': [k for k, _ in LEGION_COLUMNS], 'rows': legions},
            'roles': {'columns': [name for _, name in ROLE_COLUMNS], 'keys': [k for k, _ in ROLE_COLUMNS], 'rows': out_roles}}


def player_reports(reports: dict, war_id: str, role_ids) -> dict:
    """个人战报页用：本场每名玩家缓存过的战报（玩家对战 + 守卫战报），全场按 battleId 去重后压成数组。

    rows 每条：[时间ms, 进攻方ID, 防守方ID, 胜者ID, 地点, 进攻方体力, 防守方体力, 进攻方战力, 防守方战力, battleId]；
    byRole：玩家 → 行下标；complete：玩家 → {'players': 完整?, 'guards': 完整?}；names：战报里的名字。"""
    from .season_legion_statistics import complete_reports, report_cache_key, report_key
    from .season_recording_replay import _ms  # 战报时间可能是毫秒数或 ISO 字符串
    out, index, by_role, complete, names = [], {}, {}, {}, {}
    for rid in role_ids:
        rid = str(rid)
        mine, flags = [], {}
        for scope in ('players', 'guards'):
            flags[scope] = complete_reports(reports, war_id, rid, scope) is not None
        for key in (report_cache_key(war_id, rid), report_cache_key(war_id, rid, 'players'), report_cache_key(war_id, rid, 'guards')):
            for row in (reports.get(key) or {}).get('rows') or []:
                if not isinstance(row, dict):
                    continue
                k = report_key(row)
                if k not in index:
                    a, d = row.get('roleInfo') or {}, row.get('tarRoleInfo') or {}
                    ap, dp = row.get('rolePreview') or {}, row.get('tarRolePreview') or {}
                    aid, did = str(a.get('roleId') or ap.get('id') or ''), str(d.get('roleId') or dp.get('id') or '')
                    for pid, pv in ((aid, ap), (did, dp)):
                        if pid and pv.get('name'):
                            names.setdefault(pid, pv.get('name'))
                    index[k] = len(out)
                    out.append([_ms(row.get('time')) or 0, aid, did, str(row.get('winRoleId') or ''), _plain(row.get('place')),
                                _plain(a.get('energy')), _plain(d.get('energy')), _plain(ap.get('fightPower')),
                                _plain(dp.get('fightPower')), _plain(row.get('battleId'))])
                i = index[k]
                if i not in mine:
                    mine.append(i)
        if mine:
            by_role[rid] = sorted(set(mine), key=lambda i: out[i][0])
        complete[rid] = flags
    return {'rows': out, 'byRole': by_role, 'complete': complete, 'names': names}
