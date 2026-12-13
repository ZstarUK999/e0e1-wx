"""生成一场模拟血月的录制数据（与 season_recorder.js 同格式）并出回放网页，用来先看效果。

用法：python tools/season_recording_mock.py [输出目录] [--mode 突围赛|段位赛] [--seed 7] [--minutes 40]
默认输出到 logs/season_recordings/mock_<时间>_MOCK/，生成 events.jsonl、replay.html、summary.json。
数据全部是假的：8 个阴司、每个 10 人、随机地形、建筑与行军，按游戏的差量合并规则发包。
"""
from __future__ import annotations

import argparse
import json
import math
import random
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from package.plugin_manager.season_recording_replay import build_from_directory  # noqa: E402

LEGION_NAMES = ['青冥', '赤焰', '玄武', '白虎', '朱雀', '幽冥', '无常', '阎罗']
# 阴司数量在游戏里来自 SeasonBattleTimeCfg.legionNum（服务器下发的配置表，代码里不写死）；这里按用户给的实际赛制取值。
# battleType 取 SeasonBattleFieldType：段位赛 POINTSRACE=1，突围赛 TUWEISAI=7。
# buildId 是建筑预制体分组：段位赛 map01 用组 1（盐场鼎动画），决赛地图用组 3（只有地图静态图）。
MODES = {'突围赛': {'legions': 4, 'battleType': 7, 'mapResId': 'map_2.90_champianship/map01', 'buildId': 3},
         '段位赛': {'legions': 8, 'battleType': 1, 'mapResId': 'map01/map01', 'buildId': 1}}
# 有本机原版地图（tools/season_assets.py）时直接用游戏地图：突围赛 breakout 图 4 营地，段位赛 map01 图 8 营地。
SURNAMES = '林苏沈陆顾萧叶江楚秦白谢燕柳'
GIVEN = ['长风', '若尘', '惊鸿', '无忌', '清歌', '暮雪', '孤城', '夜阑', '青衫', '断鸿', '沧海', '千山']
HP = {2: 3000, 3: 6000, 4: 12000, 5: 20000, 6: 40000}
SCORE = {1: 0, 2: 1, 3: 2, 4: 4, 5: 6, 6: 10}


def hex_neighbors(x, y):
    odd = x & 1
    return [(x, y - 1), (x, y + 1), (x - 1, y - 1 + odd), (x - 1, y + odd), (x + 1, y - 1 + odd), (x + 1, y + odd)]


class Mock:
    def __init__(self, seed, minutes, mode='突围赛'):
        self.mode, self.spec = mode, MODES[mode]
        self.rng = random.Random(seed)
        self.t0 = int(datetime.now().timestamp() * 1000)
        self.minutes = minutes
        self.events, self.seq = [], 0
        self.tile_w, self.tile_h, self.extra_tiles = 128, 111, []
        if not self._real_terrain():
            self._terrain()

    # ── 地形：仿游戏的同心六边形布局，道路只沿六边形的六个轴向直走 ──
    CUBE_DIRS = [(1, -1, 0), (1, 0, -1), (0, 1, -1), (-1, 1, 0), (-1, 0, 1), (0, -1, 1)]

    def _offset(self, q, r):
        """立方坐标 → 游戏格子坐标（平顶、奇数列下错，与 SeasonSourceMap 一致）。中心列取偶数。"""
        x = self.cq + q
        return x, self.cr + r + (q - (q & 1)) // 2

    def _ring(self, radius):
        if radius == 0:
            return [(0, 0, 0)]
        q, r, s = (d * radius for d in self.CUBE_DIRS[4])
        out = []
        for side in range(6):
            dq, dr, ds = self.CUBE_DIRS[side]
            for _ in range(radius):
                out.append((q, r, s))
                q, r, s = q + dq, r + dr, s + ds
        return out

    def _real_terrain(self):
        try:
            from package.plugin_manager.season_map_art import ASSET_DIR, building_cells, data_mesh, find_tmx, parse_tmx
        except ImportError:
            return False
        path = find_tmx(ROOT / ASSET_DIR, self.spec['mapResId'])
        if path is None:
            return False
        tmx = parse_tmx(path)
        self.w, self.h, self.tile_w, self.tile_h = tmx['width'], tmx['height'], tmx['tilewidth'], tmx['tileheight']
        mesh = data_mesh(tmx)
        self.walk = [[mesh[x][y] == '1' for y in range(self.h)] for x in range(self.w)]
        self.buildings, self.links, bid = {}, [], 1
        for (x, y), (btype, source) in sorted(building_cells(tmx).items(), key=lambda kv: (kv[0][1], kv[0][0])):
            if not btype:
                continue
            if btype == 6 and not source.startswith('my_ds'):
                self.extra_tiles.append([x, y, 6])  # 阎王鼎周边格：属于中心建筑
                continue
            key = f'B{bid}'
            bid += 1
            self.walk[x][y] = True
            self.buildings[key] = {'id': key, 'bType': btype, 'cfgId': 100 + btype, 'position': {'x': x, 'y': y},
                                   'maxHP': HP.get(btype, 0), 'curHP': HP.get(btype, 0), 'ownerId': 0, 'members': {}}
        camps = sum(1 for b in self.buildings.values() if b['bType'] == 1)
        self.spec = dict(self.spec, legions=min(camps, len(LEGION_NAMES)))
        return True

    def _terrain(self):
        radius = 13
        self.w = self.h = radius * 2 + 3
        self.cq, self.cr = radius + 1 + ((radius + 1) & 1), radius + 1
        self.w += 1
        self.walk = [[False] * self.h for _ in range(self.w)]
        self.buildings, self.links = {}, []
        bid = 1

        def place(cube, btype):
            nonlocal bid
            x, y = self._offset(cube[0], cube[1])
            key = f'B{bid}'
            self.buildings[key] = {'id': key, 'bType': btype, 'cfgId': 100 + btype, 'position': {'x': x, 'y': y},
                                   'maxHP': HP.get(btype, 0), 'curHP': HP.get(btype, 0), 'ownerId': 0, 'members': {}, '_cube': cube}
            bid += 1
            return key

        def road(cells):
            for q, r, _s in cells:
                x, y = self._offset(q, r)
                if 0 <= x < self.w and 0 <= y < self.h:
                    self.walk[x][y] = True

        center = place((0, 0, 0), 6)
        rings = {}
        # 每圈：六个角 + 每边等分点；同一圈沿圈走，相邻圈之间角对角直连（角方向就是轴向，路是直的）。
        for radius_k, corner_type, side_type, per_side in ((3, 5, None, 0), (6, 4, 3, 1), (9, 2, 2, 2)):
            ring = self._ring(radius_k)
            road(ring)
            nodes = []
            for i, cube in enumerate(ring):
                if i % radius_k == 0:
                    nodes.append((i, place(cube, corner_type)))
                elif per_side and (i % radius_k) % (radius_k // (per_side + 1)) == 0:
                    nodes.append((i, place(cube, side_type)))
            rings[radius_k] = (ring, nodes)
            for (i, a), (j, b) in zip(nodes, nodes[1:] + nodes[:1]):
                self.links.append((a, b))
        for inner, outer in ((0, 3), (3, 6), (6, 9)):
            for corner in range(6):
                dq, dr, ds = self.CUBE_DIRS[(corner + 4) % 6]
                road([(dq * k, dr * k, ds * k) for k in range(inner, outer + 1)])
        # 营地：最外圈按阴司数量均分，沿角方向直连到第 9 圈。
        camps = self.spec['legions']
        outer_ring = self._ring(radius - 1)
        for i in range(camps):
            # 4 家：两两相对放在角上（角方向直通中心）；其它数量沿外圈均分。
            idx = [0, 1, 3, 4][i] * (radius - 1) if camps == 4 else round(i * len(outer_ring) / camps)
            cube = outer_ring[idx % len(outer_ring)]
            place(cube, 1)
            # 直着往里走到第 9 圈：沿从该点指向中心最近的轴向
            best = min(range(6), key=lambda d: sum(abs(c + self.CUBE_DIRS[d][n] * 3) for n, c in enumerate(cube)))
            dq, dr, ds = self.CUBE_DIRS[best]
            cells, cur = [], cube
            while max(abs(v) for v in cur) > 9:
                cells.append(cur)
                cur = (cur[0] + dq, cur[1] + dr, cur[2] + ds)
            cells.append(cur)
            road(cells)
        for b in self.buildings.values():
            b.pop('_cube', None)

    def emit(self, t, kind, **fields):
        self.seq += 1
        row = {'seq': self.seq, 'sid': 'Smock', 'kind': kind, 'wall': self.t0 + int(t * 1000), 'st': self.t0 + int(t * 1000) + 120}
        row.update(fields)
        self.events.append(row)

    def patch(self, t, body):
        self.emit(t, 'patch', data=json.dumps(body, ensure_ascii=False))

    def run(self):
        rng = self.rng
        legions, roles = {}, {}
        camps = [b for b in self.buildings.values() if b['bType'] == 1]
        for i, name in enumerate(LEGION_NAMES[:self.spec['legions']]):
            lid = str(1000 + i)
            camp = camps[i]
            camp['ownerId'] = lid
            legions[lid] = {'id': lid, 'name': name, 'power': 0, 'score': 0, 'position': camp['position']}
            for j in range(10):
                rid = str(20000 + i * 100 + j)
                power = int(rng.lognormvariate(16.3, 0.35))
                legions[lid]['power'] += power
                roles[rid] = {'id': rid, 'lId': lid, 'name': rng.choice(SURNAMES) + rng.choice(GIVEN) + (str(j) if j > 8 else ''),
                              'power': power, 'state': 1, 'position': dict(camp['position']), 'score': 0, 'curHP': 100,
                              'killRoleNum': 0, 'dieNum': 0, 'killGuardNum': 0, 'flagId': rng.randint(1, 12),
                              'skin': rng.choice([0, 0, 0, 1002, 1003, 1004, 1005, 1006, 1007, 1008, 1009, 1010, 1011])}
        me = roles['20000']
        meta = {'warId': 'MOCK', 'seasonId': 3, 'bTimeId': 71, 'bfId': 1, 'groupId': 1, 'startTime': self.t0,
                'endTime': self.t0 + self.minutes * 60000, 'battleType': self.spec['battleType'], 'secondary': False,
                'cfg': {'battleType': self.spec['battleType'], 'group': 1, 'mapResId': self.spec['mapResId'], 'buildId': self.spec['buildId'], 'seasonBattleId': 0, 'legionNum': self.spec['legions']},
                'battleName': f'{self.mode}（模拟数据）', 'self': {'roleId': int(me['id']), 'legionId': int(me['lId']), 'name': me['name']}}
        self.emit(0, 'session', data=json.dumps(meta, ensure_ascii=False), version='mock')
        state = {'id': 'MOCK', 'battleState': 1, 'roles': roles, 'legions': legions, 'buildings': self.buildings, 'moveInfos': {}}
        self.emit(0, 'keyframe', reason='start', data=json.dumps(state, ensure_ascii=False))
        tiles = []
        for b in self.buildings.values():
            x, y = int(b['position']['x']), int(b['position']['y'])
            cells = [(x, y)] + (hex_neighbors(x, y) if b['bType'] in (1, 6) and not self.extra_tiles else [])
            tiles += [[cx, cy, b['bType']] for cx, cy in cells if 0 <= cx < self.w and 0 <= cy < self.h]
            for cx, cy in cells:
                if 0 <= cx < self.w and 0 <= cy < self.h:
                    self.walk[cx][cy] = True
        tiles += self.extra_tiles
        mesh = [''.join('1' if self.walk[x][y] else '0' for y in range(self.h)) for x in range(self.w)]
        self.emit(1, 'geometry', data=json.dumps({'mapResId': self.spec['mapResId'], 'width': self.w, 'height': self.h, 'dataMesh': mesh,
                                                   'navMesh': mesh, 'buildingTiles': tiles, 'oddStaggerDown': True, 'tileW': self.tile_w, 'tileH': self.tile_h,
                                                   'links': [{'name': f'{a}-{b}', 'linkPoints': ''} for a, b in self.links]}))

        busy_until = {rid: 0.0 for rid in roles}
        respawn = {}
        targets = sorted(self.buildings.values(), key=lambda b: b['bType'])
        duration = self.minutes * 60
        t, last_score, last_key = 2.0, 0.0, 0.0
        while t < duration:
            # 复活
            for rid, when in list(respawn.items()):
                if when <= t:
                    role = roles[rid]
                    camp = legions[role['lId']]['position']
                    role.update(state=1, position=dict(camp), curHP=100)
                    respawn.pop(rid)
                    self.patch(t, {'roles': {rid: {'state': 1, 'position': camp, 'curHP': 100}}})
            # 空闲的人出发去一个建筑：越往后越往中心打
            for rid, role in roles.items():
                if role['state'] != 1 or busy_until[rid] > t or rng.random() > 0.08:
                    continue
                phase = min(1.0, t / duration * 1.4)
                pool = [b for b in targets if b['ownerId'] != role['lId'] and b['bType'] > 1 and b['bType'] <= 2 + int(phase * 4)]
                if not pool:
                    continue
                goal = rng.choice(pool)['position']
                src = role['position']
                dist = math.hypot(goal['x'] - src['x'], goal['y'] - src['y'])
                travel = 6 + dist * rng.uniform(2.2, 3.2)
                move = {'id': rid, 'pathLen': int(dist), 'from': src, 'to': goal,
                        'start': (self.t0 + t * 1000) / 1000, 'arrive': (self.t0 + (t + travel) * 1000) / 1000}
                role.update(state=2)
                busy_until[rid] = t + travel
                role['_dest'] = goal
                self.patch(t, {'moveInfos': {rid: move}, 'roles': {rid: {'state': 2}}})
            # 到达：攻打或驻守
            for rid, role in roles.items():
                if role['state'] != 2 or busy_until[rid] > t:
                    continue
                goal = role.pop('_dest')
                role['position'] = goal
                building = next(b for b in self.buildings.values() if b['position'] == goal)
                body = {'moveInfos': {rid: None}, 'roles': {rid: {'state': 1, 'position': goal}}}
                role['state'] = 1
                defenders = [r for r in roles.values() if r['state'] == 1 and r['position'] == goal and r['lId'] == building['ownerId']]
                if defenders and building['ownerId'] != role['lId']:
                    enemy = rng.choice(defenders)
                    win = rng.random() < role['power'] / (role['power'] + enemy['power'])
                    winner, loser = (role, enemy) if win else (enemy, role)
                    winner['killRoleNum'] += 1
                    winner['score'] += 3
                    loser['dieNum'] += 1
                    loser.update(state=4, curHP=0)
                    respawn[loser['id']] = t + 25
                    body['roles'][winner['id']] = {'killRoleNum': winner['killRoleNum'], 'score': winner['score'], 'state': 1, 'position': winner['position']}
                    body['roles'][loser['id']] = {'state': 4, 'dieNum': loser['dieNum'], 'curHP': 0}
                    self.patch(t, body)
                    self.emit(t, 'msg', cmd='season_notifybattleend', time=self.t0 + int(t * 1000),
                              data=json.dumps({'winRoleId': winner['id'], 'loseRoleId': loser['id']}))
                    continue
                if building['ownerId'] != role['lId']:
                    damage = int(role['power'] / 400 * rng.uniform(0.6, 1.4))
                    building['curHP'] = max(0, building['curHP'] - damage)
                    role['killGuardNum'] += 1 if rng.random() < 0.3 else 0
                    body['roles'][rid]['killGuardNum'] = role['killGuardNum']
                    bbody = {'curHP': building['curHP']}
                    if building['curHP'] == 0:
                        first = not building.get('firstOccupied')
                        building.update(ownerId=role['lId'], curHP=building['maxHP'], firstOccupied=True, members={rid: {'enTime': int(t)}})
                        bbody.update(ownerId=role['lId'], curHP=building['maxHP'], firstOccupied=True, members={rid: {'enTime': int(t)}})
                        if first:
                            self.emit(t, 'msg', cmd='season_notifyfirstoccupy', time=self.t0 + int(t * 1000),
                                      data=json.dumps({'buildingId': building['id'], 'legionId': role['lId']}))
                    body['buildings'] = {building['id']: bbody}
                    busy_until[rid] = t + rng.uniform(4, 12)
                self.patch(t, body)
            # 积分：每 10 秒按占领建筑结算
            if t - last_score >= 10:
                last_score = t
                changes = {}
                for lid, legion in legions.items():
                    gain = sum(SCORE[b['bType']] for b in self.buildings.values() if b['ownerId'] == lid)
                    if gain:
                        legion['score'] += gain
                        changes[lid] = {'score': legion['score']}
                if changes:
                    self.patch(t, {'legions': changes})
            if t - last_key >= 300:
                last_key = t
                self.emit(t, 'keyframe', reason='interval', data=json.dumps(state, ensure_ascii=False))
            t += 1.0
        self.emit(duration, 'msg', cmd='season_notifyseasonbattlesettlement', time=self.t0 + duration * 1000,
                  data=json.dumps({'rank': 1 + sorted(legions, key=lambda k: -legions[k]['score']).index(me['lId'])}))
        self.emit(duration, 'keyframe', reason='end', data=json.dumps(state, ensure_ascii=False))
        self.emit(duration, 'end', reason='left', settled=self.t0 + duration * 1000)
        return self.events


def main():
    if hasattr(sys.stdout, 'reconfigure'):
        sys.stdout.reconfigure(encoding='utf-8')
    parser = argparse.ArgumentParser(description='生成模拟血月录制并出回放网页')
    parser.add_argument('folder', nargs='?')
    parser.add_argument('--seed', type=int, default=7)
    parser.add_argument('--minutes', type=int, default=40)
    parser.add_argument('--mode', choices=sorted(MODES), default='突围赛')
    args = parser.parse_args()
    folder = Path(args.folder) if args.folder else ROOT / 'logs' / 'season_recordings' / f"mock_{datetime.now():%Y%m%d-%H%M%S}_MOCK"
    folder.mkdir(parents=True, exist_ok=True)
    events = Mock(args.seed, args.minutes, args.mode).run()
    (folder / 'events.jsonl').write_text('\n'.join(json.dumps(e, ensure_ascii=False) for e in events) + '\n', encoding='utf-8')
    path = build_from_directory(folder)
    print(f'{len(events)} 条事件 → {path}')


if __name__ == '__main__':
    main()
