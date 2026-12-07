"""Infer historical affiliation from retained combat evidence, never from profiles."""
from __future__ import annotations

import math
from collections import defaultdict

from .season_affiliation import _positive_id

GUARD_WINDOW_MS = 5000
MIN_GUARD_MATCHES = 3


def backfill_inferences(bucket):
    if bucket.get('battle_affiliation_inference_version') == 1:
        return False
    wars = set(bucket.get('wars', ())) | set(bucket.get('ranks', ())) | set(bucket.get('activity_wars', ()))
    if not wars:
        return False
    for war_id in sorted(wars):
        refresh_inferences(bucket, war_id)
    bucket['battle_affiliation_inference_version'] = 1
    return True


def _server_keys(row):
    name = ''.join(str(row.get('sName') or '').split()).casefold()
    server = _positive_id(row.get('sId'))
    return {value for value in (('name', name) if name else None,
                                ('id', server) if server else None) if value}


def _guard_matches(kills, reference):
    """Match distinct kills one to one within the time window for each cauldron type."""
    count = 0
    samples = []
    for place, times in sorted(kills.items()):
        other = sorted(reference.get(place, ()))
        cursor = 0
        for stamp in sorted(times):
            while cursor < len(other) and other[cursor] < stamp - GUARD_WINDOW_MS:
                cursor += 1
            if cursor < len(other) and other[cursor] <= stamp + GUARD_WINDOW_MS:
                count += 1
                if len(samples) < MIN_GUARD_MATCHES:
                    samples.append(dict(place=place, playerTime=stamp, anchorTime=other[cursor]))
                cursor += 1
    return count, samples


def _fight_side(row, info, preview, participants, servers):
    profile = row.get(preview) or {}
    player = _positive_id((row.get(info) or {}).get('roleId') or profile.get('id'))
    if player and int(player) >= 100000:
        participants.add(player)
        servers[player].update(_server_keys(profile))
    return player


def refresh_inferences(bucket, war_id, live_rows=()):
    war_id = str(war_id)
    confirmed = bucket.get('battle_affiliations', {}).get(war_id, {})
    ranks = bucket.get('ranks', {}).get(war_id, {})
    clans = {record['legionId'] for record in confirmed.values()}
    names = {str(row['id']): row.get('name') for row in ranks.get('legions', ())}
    names.update({v['legionId']: v['legionName'] for v in confirmed.values() if v.get('legionName')})
    servers, opponents = defaultdict(set), defaultdict(set)
    guard_kills = defaultdict(lambda: defaultdict(set))
    participants = set(confirmed)

    for row in (*ranks.get('roles', ()), *live_rows,
                *bucket.get('activity_wars', {}).get(war_id, {}).get('rows', ())):
        player = str(row['id'])
        participants.add(player)
        servers[player].update(_server_keys(row))
    for key, snapshot in bucket.get('reports', {}).items():
        if not key.startswith(war_id + ':'):
            continue
        for row in snapshot.get('rows', ()):
            a = _fight_side(row, 'roleInfo', 'rolePreview', participants, servers)
            d = _fight_side(row, 'tarRoleInfo', 'tarRolePreview', participants, servers)
            if not a or not d:
                continue
            if int(a) >= 100000 and int(d) >= 100000 and a != d:
                opponents[a].add(d)
                opponents[d].add(a)
            elif (int(a) >= 100000 and int(d) < 100000 and str(row.get('winRoleId')) == a
                  and '鼎' in str(row.get('place') or '') and _positive_id(row.get('buildingId'))):
                try:
                    stamp = float(row['time'])
                except (KeyError, TypeError, ValueError, OverflowError):
                    continue
                if math.isfinite(stamp) and stamp > 0:
                    guard_kills[a][(str(row['buildingId']), str(row['place']))].add(stamp)

    by_server = defaultdict(set)
    for player, record in confirmed.items():
        for server in servers[player]:
            by_server[server].add(record['legionId'])
    by_clan = defaultdict(lambda: defaultdict(set))
    for player, record in confirmed.items():
        for place, times in guard_kills.get(player, {}).items():
            by_clan[record['legionId']][place].update(times)

    result = {}
    for player in sorted(participants - confirmed.keys()):
        matching = set().union(*(by_server[server] for server in servers[player]))
        excluded = {confirmed[other]['legionId'] for other in opponents[player] if other in confirmed}
        candidates = (matching or clans) - excluded
        source = '同区服与交战排除' if matching & excluded else '同区服'
        evidence = dict(serverCandidates=sorted(matching), excludedByCombat=sorted(excluded))
        if matching and len(candidates) == 1:
            legion = next(iter(candidates))
        else:
            matches = {}
            for clan in sorted(candidates):
                count, samples = _guard_matches(guard_kills.get(player, {}), by_clan[clan])
                if count >= MIN_GUARD_MATCHES:
                    matches[clan] = (count, samples)
            if len(matches) != 1:
                continue
            legion, (count, samples) = next(iter(matches.items()))
            evidence.update(guardMatches=count, guardSamples=[
                dict(sample, place=sample['place'][1]) for sample in samples])
            source = '同类鼎守卫击杀'
        result[player] = dict(legionId=legion, legionName=names.get(legion) or f'阴司 #{legion}',
                              affiliationSource=source, affiliationEvidence=evidence)
    cache = bucket.setdefault('battle_affiliation_inferences', {})
    if cache.get(war_id, {}) == result:
        return False
    cache[war_id] = result
    return True
