"""Replay observed guard victories and test missing-capture hypotheses."""
from __future__ import annotations

from bisect import bisect_left, bisect_right
from collections import Counter, defaultdict, deque
from dataclasses import asdict, dataclass
from itertools import groupby
import math


BUILDING_TYPES = {
    '1': ('阴司营地', 120), '2': ('石鼎', 45), '3': ('铜鼎', 75),
    '4': ('金鼎', 120), '5': ('镇魂鼎', 150), '6': ('阎王鼎', 180),
}
HEX_NEIGHBORS = (
    ((-1, -1), (0, -1), (1, -1), (1, 0), (0, 1), (-1, 0)),
    ((1, 0), (1, 1), (0, 1), (-1, 1), (-1, 0), (0, -1)),
)


@dataclass(frozen=True)
class Building:
    id: str
    name: str
    guards: int
    neighbors: tuple[str, ...]
    x: float
    y: float
    type_id: str = ''
    initial_owner: str | None = None


@dataclass(frozen=True)
class Hit:
    time: int
    node: str
    clan: str
    player: str = ''
    sequence: int | None = None


@dataclass(frozen=True)
class State:
    owner: str | None
    remaining: int
    # Boundary immediately following the event that changed the owner.
    since: int = 0
    inferred: bool = False


@dataclass(frozen=True)
class Repair:
    at: int
    node: str
    clan: str
    missing: int
    reason: str
    earliest: int | None
    latest: int


def buildings_from_json(rows):
    result = {}
    for row in rows:
        node = str(row['id'])
        guards = row['guards']
        x, y = float(row['x']), float(row['y'])
        if node in result or type(guards) is not int or guards <= 0 or not all(map(math.isfinite, (x, y))):
            raise ValueError(f'无效或重复的地图节点：{node}')
        neighbors = tuple(dict.fromkeys(str(other) for other in row['neighbors']))
        result[node] = Building(node, row.get('name') or node, guards, neighbors, x, y,
                                str(row.get('typeId') or ''), str(row['initialOwner']) if row.get('initialOwner') else None)
    for node, building in result.items():
        if any(other == node or other not in result or node not in result[other].neighbors
               for other in building.neighbors):
            raise ValueError(f'地图连线需要双向存在：{node}')
    return result


def topology_from_mesh(geometry):
    """Link buildings through direct passable corridors on the native hex grid."""
    mesh = geometry['navMesh']
    vertices = {(n['x'], n['y']): n for n in geometry['nodes']}
    ordinal = Counter()
    result = []
    for (x, y), node in sorted(vertices.items(), key=lambda item: (item[0][1], item[0][0])):
        key = str(node['typeId'])
        title, count = BUILDING_TYPES[key]
        ordinal[key] += 1
        queue = deque([(x, y)])
        visited = {(x, y)}
        links = set()
        while queue:
            center_x, center_y = queue.popleft()
            for dx, dy in HEX_NEIGHBORS[center_x & 1]:
                a, b = center_x + dx, center_y + dy
                if (a, b) in visited or not (0 <= a < len(mesh) and 0 <= b < len(mesh[a])):
                    continue
                visited.add((a, b))
                if (a, b) in vertices:
                    links.add(vertices[a, b]['id'])
                elif mesh[a][b]:
                    queue.append((a, b))
        result.append(dict(id=node['id'], name=f'{title} {ordinal[key]:02d}', typeId=key,
                           x=x * .75, y=y + (x & 1) * .5, neighbors=sorted(links), guards=count))
    return result


def guard_events(reports, affiliations, buildings):
    """Use exact locations, or a report's type when the map has just one such node."""
    nodes_by_type = defaultdict(list)
    for building in buildings.values():
        nodes_by_type[building.type_id].append(building.id)
    hits = []
    blocked = Counter()
    activity = Counter()
    best = {}
    timestamps = []
    for snapshot in reports.values():
        scope = snapshot.get('reportFilter', 'all')
        if scope not in ('guards', 'all'):
            continue
        player = str(snapshot.get('roleId') or '')
        if not player:
            continue
        quality = (bool(snapshot.get('complete')), scope == 'guards')
        if player not in best or quality > best[player][0]:
            best[player] = (quality, snapshot)
    for player, (_, snapshot) in best.items():
        for row in snapshot.get('rows', ()):
            attacker = str((row.get('roleInfo') or {}).get('roleId') or '')
            defender = str((row.get('tarRoleInfo') or {}).get('roleId') or '')
            if attacker != player or not defender.isdecimal() or not 0 < int(defender) < 100000:
                continue
            if str(row.get('winRoleId')) != player:
                continue
            place = str(row.get('place') or row.get('buildingId') or '未知')
            activity[place] += 1
            stamp = row.get('time')
            if type(stamp) is not int or stamp <= 0:
                blocked['缺少时间'] += 1
                continue
            timestamps.append(stamp)
            linked = str(row.get('nodeId') or row.get('buildingId') or '')
            candidates = nodes_by_type[str(row.get('buildingId') or '')]
            # Numeric historical buildingId is a type, even if a node has this ID.
            exact = linked if (row.get('nodeId') or '_' in linked) and linked in buildings else (
                candidates[0] if len(candidates) == 1 else None)
            if exact is None:
                blocked['无法定位具体鼎'] += 1
                continue
            clan = affiliations.get(player, {}).get('legionId')
            if not clan or affiliations.get(player, {}).get('affiliationInferred'):
                blocked['本场阴司无确证'] += 1
                continue
            sequence = row.get('sequence')
            hits.append(Hit(stamp, exact, str(clan), player, sequence if type(sequence) is int else None))
    completed = sum(quality[0] for quality, _ in best.values())
    return hits, dict(blocked), dict(activity), completed, timestamps


def replay_report(nodes, hits, *, blocked=None, activity=None, coverage=None, timestamps=(), names=None):
    unverified = dict(blocked or {})
    assigned = {building.initial_owner for building in nodes.values() if building.initial_owner}
    missing = {hit.clan for hit in hits} - assigned
    if missing:
        unverified['缺少开场营地归属'] = sum(hit.clan in missing for hit in hits)
    usable = [hit for hit in hits if hit.clan in assigned]
    # Skipping ambiguous location evidence is allowed for diagnosis. Captures
    # produced from the remainder must be labeled as limited coverage.
    output = replay(nodes, usable)
    output.update(unverified=unverified, activity=activity or {}, coverage=coverage or {},
                  located=len(hits), names=names or {},
                  timeRange=[min(timestamps, default=0), max(timestamps, default=0)])
    return output


def _hit_order(hits):
    ordered = sorted(hits, key=lambda hit: (hit.time, hit.sequence if hit.sequence is not None else -1))
    ambiguous = []
    usable = []
    for _, rows in groupby(ordered, key=lambda hit: hit.time):
        batch = list(rows)
        sequence = [row.sequence for row in batch]
        if len({row.clan for row in batch}) > 1 and (None in sequence or len(set(sequence)) != len(batch)):
            competing = {node for node, group in _event_nodes(batch).items()
                         if len({row.clan for row in group}) > 1}
            if competing:
                for hit in batch:
                    if hit.node in competing:
                        ambiguous.append(dict(time=hit.time, node=hit.node, clan=hit.clan,
                                              kind='顺序不明'))
                    else:
                        usable.append(hit)
                continue
        usable.extend(batch)
    return usable, ambiguous


def _event_nodes(hits):
    nodes = defaultdict(list)
    for hit in hits:
        nodes[hit.node].append(hit)
    return nodes


def _simulate(nodes, hits, repairs, skipped):
    states = {node: State(b.initial_owner, b.guards) for node, b in nodes.items()}
    past = {node: [(0, state)] for node, state in states.items()}
    changes = []

    def put(node, state, boundary):
        states[node] = state
        past[node].append((boundary, state))

    for index, hit in enumerate(hits):
        for repair in repairs.get(index, ()):
            old = states[repair.node]
            building = nodes[repair.node]
            if (old.owner == repair.clan or old.remaining != repair.missing or
                    not any(states[other].owner == repair.clan for other in building.neighbors)):
                return (index, '补记与前序状态冲突'), states, past, changes
            owner = State(repair.clan, building.guards, index, True)
            put(repair.node, owner, index)
            changes.append(dict(time=repair.latest, node=repair.node, clan=repair.clan,
                                before=old.owner, kind='补记占领', remaining=owner.remaining,
                                missing=repair.missing, earliest=repair.earliest,
                                reason=repair.reason, inferred=True))
        if index in skipped:
            continue
        current = states[hit.node]
        building = nodes[hit.node]
        if current.owner == hit.clan:
            return (index, '攻击己方鼎'), states, past, changes
        if not any(states[other].owner == hit.clan for other in building.neighbors):
            return (index, '攻击不接壤鼎'), states, past, changes
        left = current.remaining - 1
        new = (State(current.owner, left, current.since, current.inferred) if left else
               State(hit.clan, building.guards, index + 1, True))
        put(hit.node, new, index + 1)
        if not left:
            changes.append(dict(time=hit.time, node=hit.node, clan=hit.clan,
                                before=current.owner, kind='计数占领', remaining=new.remaining,
                                inferred=True))
    return None, states, past, changes


def _state_at(past, node, boundary):
    history = past[node]
    return history[bisect_right(history, boundary, key=lambda item: item[0]) - 1][1]


def _proposals(nodes, hits, indexes, states, past, index, issue, skipped):
    hit = hits[index]
    if issue == '攻击己方鼎':
        start = states[hit.node].since
        enemies = dict.fromkeys(hits[i].clan for i in indexes[hit.node]
                                if start <= i < index and i not in skipped and hits[i].clan != hit.clan)
        for clan in enemies:
            history = indexes[hit.node]
            last = history[bisect_left(history, index) - 1]
            yield Repair(index, hit.node, clan, states[hit.node].remaining, issue,
                         hits[last].time if last < index else None, hit.time)
        return
    if issue != '攻击不接壤鼎':
        return
    proposals = []
    for node in nodes[hit.node].neighbors:
        if states[node].owner == hit.clan or not any(
                states[other].owner == hit.clan for other in nodes[node].neighbors):
            continue
        observed = [i for i in indexes[node] if i not in skipped]
        position = bisect_left(observed, index)
        last = observed[position - 1] if position else None
        for boundary in (last + 1, last) if last is not None else (index,):
            state = _state_at(past, node, boundary)
            next_position = bisect_left(observed, boundary)
            following = observed[next_position] if next_position < len(observed) else None
            if state.owner == hit.clan or (following is not None and hits[following].clan == hit.clan):
                continue
            if not any(_state_at(past, other, boundary).owner == hit.clan for other in nodes[node].neighbors):
                continue
            previous = observed[next_position - 1] if next_position else None
            proposals.append(Repair(boundary, node, hit.clan, state.remaining, issue,
                                    hits[previous].time if previous is not None else None,
                                    hits[boundary].time))
    yield from sorted(proposals, key=lambda r: (r.missing, r.node, -r.at))


def replay(nodes, guard_hits):
    """Advance until a contradiction, backtrack and replay each proposed correction."""
    located = [hit for hit in guard_hits if hit.node in nodes]
    hits, ambiguous = _hit_order(located)
    diagnostics = list(ambiguous)
    if len(located) != len(guard_hits):
        diagnostics.append(dict(kind='未知地图节点', count=len(guard_hits) - len(located)))
    indexes = defaultdict(list)
    for index, hit in enumerate(hits):
        indexes[hit.node].append(index)
    repairs = {}
    skipped = set()
    while True:
        conflict, states, past, timeline = _simulate(nodes, hits, repairs, skipped)
        if conflict is None:
            break
        index, kind = conflict
        event = hits[index]
        issue = dict(kind=kind, time=event.time, node=event.node, clan=event.clan)
        for proposal in _proposals(nodes, hits, indexes, states, past, index, kind, skipped):
            proposed = dict(repairs)
            proposed[proposal.at] = (*repairs.get(proposal.at, ()), proposal)
            trial, *_ = _simulate(nodes, hits, proposed, skipped)
            if trial is None or trial[0] > index:
                repairs = proposed
                issue['repair'] = asdict(proposal)
                break
        else:
            skipped.add(index)
        diagnostics.append(issue)
    return dict(nodes=[asdict(node) for node in nodes.values()], hits=len(hits),
                timeline=timeline, diagnostics=diagnostics,
                final={key: asdict(state) for key, state in states.items()})
