"""Historical Blood Moon affiliations, independent of current player profiles."""
from __future__ import annotations

RANK = '本场排名'
LIVE = '实战地图'
SETTLEMENT = '本场结算'
UNKNOWN = '阴司未知'
_PRIORITY = {RANK: 1, LIVE: 2, SETTLEMENT: 3}


def _positive_id(value):
    value = str(value or '')
    return value if value.isascii() and value.isdecimal() and int(value) > 0 else None


def remember_affiliations(bucket, war_id, rows, source, *, legion_id=None, legion_name=''):
    """Keep the first observation at a given authority, plus stronger evidence."""
    war_id = str(war_id)
    names = {str(r['id']): r.get('name') for r in
             bucket.get('ranks', {}).get(war_id, {}).get('legions', ())}
    by_war = bucket.setdefault('battle_affiliations', {})
    changed = False
    for row in rows:
        player = _positive_id(row.get('id'))
        legion = _positive_id(legion_id if legion_id is not None else row.get('legionId'))
        if player is None or legion is None:
            continue
        records = by_war.setdefault(war_id, {})
        previous = records.get(player, {})
        old_source = previous.get('affiliationSource')
        old_legion = previous.get('legionId')
        name = names.get(legion) or legion_name or row.get('legionName') or ''
        if _PRIORITY[source] > _PRIORITY.get(old_source, 0):
            if not name and old_legion == legion:
                name = previous.get('legionName', '')
            records[player] = dict(legionId=legion, legionName=name, affiliationSource=source)
            if previous.get('observedName'):
                records[player]['observedName'] = previous['observedName']
            changed = True
        elif old_legion == legion and name and not previous.get('legionName'):
            previous['legionName'] = name
            changed = True
        if source == LIVE and row.get('name') and not records[player].get('observedName'):
            records[player]['observedName'] = row['name']
            changed = True
    return changed


def backfill_affiliations(bucket):
    """Use retained battle sources to migrate caches without querying profiles."""
    history = bucket.get('wars', {})
    changed = False
    for war_id, ranks in bucket.get('ranks', {}).items():
        changed |= remember_affiliations(bucket, war_id, ranks.get('roles', ()), RANK)
    for war_id, battle in bucket.get('activity_wars', {}).items():
        legion = _positive_id(battle.get('legionId') or history.get(war_id, {}).get('legionId'))
        if legion:
            changed |= remember_affiliations(bucket, war_id, battle.get('rows', ()), SETTLEMENT,
                                             legion_id=legion)
    for group in bucket.get('legion_statistics', {}).values():
        war_id = str(group.get('warId') or '')
        legion = _positive_id(history.get(war_id, {}).get('legionId'))
        if legion and legion == str(group.get('legionId')):
            settled = [row for row in group.get('rows', ()) if row.get('statisticsSource') == '服务端结算']
            changed |= remember_affiliations(bucket, war_id, settled, SETTLEMENT,
                                             legion_id=legion, legion_name=group.get('legionName', ''))
    return changed


def battle_affiliation(bucket, war_id, player_id, *, include_inferred=False):
    war_id = str(war_id)
    record = bucket.get('battle_affiliations', {}).get(war_id, {}).get(str(player_id))
    if not record:
        if include_inferred:
            estimate = bucket.get('battle_affiliation_inferences', {}).get(war_id, {}).get(str(player_id))
            if estimate:
                return dict(estimate, legionName=f"{estimate['legionName']}（推断）", affiliationInferred=True)
        return dict(legionId=None, legionName=UNKNOWN, affiliationSource=None)
    legion = record['legionId']
    name = record.get('legionName') or next((r.get('name') for r in
        bucket.get('ranks', {}).get(war_id, {}).get('legions', ()) if str(r['id']) == legion), None)
    return dict(record, legionName=name or f'阴司 #{legion}')


def sync_affiliations(bucket, war_id):
    """Include explicit, non-conflicting cached report memberships in roster sync."""
    war_id = str(war_id)
    confirmed = bucket.get('battle_affiliations', {}).get(war_id, {})
    for pid in confirmed:
        yield pid, battle_affiliation(bucket, war_id, pid)

    candidates = {}
    for key, snapshot in bucket.get('reports', {}).items():
        if not key.startswith(war_id + ':') or key.endswith(':guards'):
            continue
        for report in snapshot.get('rows', ()):
            for role_key, preview_key in (('roleInfo', 'rolePreview'), ('tarRoleInfo', 'tarRolePreview')):
                preview = report.get(preview_key) or {}
                pid = _positive_id((report.get(role_key) or {}).get('roleId'))
                legion = _positive_id(preview.get('legionId'))
                if (not pid or pid in confirmed or not 100000 <= int(pid) <= 9007199254740991
                        or pid != _positive_id(preview.get('id')) or not legion):
                    continue
                legions = candidates.setdefault(pid, {})
                legions[legion] = legions.get(legion) or preview.get('legionName') or ''

    names = {str(row['id']): row.get('name') for row in
             bucket.get('ranks', {}).get(war_id, {}).get('legions', ())}
    for pid, legions in candidates.items():
        if len(legions) == 1:
            lid, name = next(iter(legions.items()))
            yield pid, dict(legionId=lid, legionName=names.get(lid) or name or f'阴司 #{lid}')
