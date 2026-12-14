"""Selected-legion statistics, resumable report reads and explicit coverage."""
from __future__ import annotations

from datetime import datetime, timezone
import asyncio
import logging
import math
import time
from .native_diagnostics import checkpoint
from .season_affiliation import RANK, SETTLEMENT, battle_affiliation, remember_affiliations

LOG=logging.getLogger('plugin_manager')

# SeasonConstantCfg.ScorePer, verified against the extracted game config and
# retained leaderboard examples. New rank snapshots carry the live config.
DEFAULT_SCORE_RULE=[10,1,1]
REPORT_PAGE_SIZE = 500


def apply_score(row,rule=None):
    """Preserve server scores; derive missing scores only from complete counts."""
    before=(row.get('score'),row.get('scoreSource'))
    if row.get('score') is not None and row.get('scoreSource')!='规则计算':
        row['scoreSource']='服务端结算' if row.get('statisticsSource')=='服务端结算' else row.get('scoreSource') or '服务端排名'
    else:
        rule=DEFAULT_SCORE_RULE if rule is None else rule
        counts=[row.get(key) for key in ('killRoleNum','killGuardNum','dieNum')]
        valid=(isinstance(rule,(list,tuple)) and len(rule)==3
            and all(isinstance(n,(int,float)) and not isinstance(n,bool) and math.isfinite(n) and n>=0 for n in rule)
            and row.get('statisticsComplete')
            and all(isinstance(n,int) and not isinstance(n,bool) and n>=0 for n in counts))
        row['score']=sum(n*factor for n,factor in zip(counts,rule)) if valid else None
        row['scoreSource']='规则计算' if valid else '统计不完整'
    return before!=(row.get('score'),row.get('scoreSource'))


def report_participants(report):
    """Raw role IDs remain usable when the service omits a role preview."""
    for info_key, preview_key in (('roleInfo','rolePreview'),('tarRoleInfo','tarRolePreview')):
        preview=report.get(preview_key) or {}
        info=report.get(info_key) or {}
        pid=str(info.get('roleId') or preview.get('id') or '')
        if pid.isdigit() and int(pid)>=100000:
            yield dict(preview,id=int(pid),membershipSource='本场战报')


async def scan_battlefield(feature,args,session,generation):
    """Scan ranked legions first, then close the accessible report graph."""
    panel=feature.panel;account=panel.account;bucket=panel.cache[account]
    war=str(args['warId']);prefix=war+':'
    ranks=bucket['ranks'][war]
    live_rows = panel.refresh_battle_affiliations(war)
    remember_affiliations(bucket, war, ranks.get('roles', ()), RANK)
    groups=bucket.setdefault('legion_statistics',{})
    scans=bucket.setdefault('battlefield_scans',{})
    previous=scans.get(war,{})
    members={}
    failures={};processed=set();round_no=0
    legion_names={str(r['id']):r.get('name','') for r in ranks.get('legions',[])}

    def add(row):
        pid=str(row.get('id') or '')
        if not pid.isdigit() or int(pid)<100000:return
        target=members.setdefault(pid,{'id':int(pid)})
        # Enrich missing identity fields without discarding completed statistics.
        for key,value in row.items():
            if key in ('legionId','legionName','affiliationSource'):continue
            if value is not None and (key not in target or target[key] in (None,'')):
                target[key]=value
        target.update(battle_affiliation(bucket, war, pid))

    def import_groups():
        for key,snapshot in groups.items():
            if key.startswith(prefix):
                for row in snapshot.get('rows',[]):
                    add(row)
                    members[str(row['id'])].update({k:v for k,v in row.items()
                                                   if k not in ('legionId','legionName','affiliationSource')})
        for row in ranks.get('roles',[]):
            target=members.get(str(row['id']))
            if target and row.get('score') is not None and (target.get('score') is None or target.get('scoreSource')=='规则计算'):
                target.update(score=row['score'],scoreSource='服务端排名')

    def discover():
        for key,snapshot in bucket['reports'].items():
            if key.startswith(prefix) and not key.endswith(':guards'):
                for report in snapshot.get('rows',[]):
                    for row in report_participants(report):add(row)

    def save_group_member(pid):
        row=members[pid]
        legion_id=row.get('legionId')
        if str(legion_id or '0')=='0':return
        key=prefix+str(legion_id)
        group=groups.setdefault(key,dict(args,legionId=legion_id,
            legionName=legion_names.get(str(legion_id),row.get('legionName','')),rows=[]))
        rows={str(r['id']):r for r in group['rows']};rows[pid]=dict(row)
        group.update(rows=list(rows.values()),complete=not group.get('note') and all(r.get('statisticsComplete') and r.get('killGuardNum') is not None for r in rows.values()),
            fetchedAt=datetime.now(timezone.utc).isoformat())

    def save(phase,complete=False):
        for row in members.values():apply_score(row,ranks.get('scoreRule'))
        scans[war]=dict(warId=war,rows=list(members.values()),round=round_no,
            processed=len(processed),phase=phase,complete=complete,failures=dict(failures),
            fetchedAt=datetime.now(timezone.utc).isoformat())
        if phase=='已结束':
            gaps=[]
            for lid,name in legion_names.items():
                group=groups.get(prefix+lid,{})
                if has_roster_gap(group):
                    gaps.append(dict(name=name or lid,found=len(group['rows']),expected=group['memberNum']))
            scans[war]['rosterGaps']=gaps
        panel.save()

    for row in previous.get('rows',[]):
        add(row)
    for row in live_rows:
        add(dict(row, membershipSource='实战地图'))
    for pid, record in bucket.get('battle_affiliations', {}).get(war, {}).items():
        add(dict(id=int(pid), membershipSource=record['affiliationSource']))
    for row in ranks.get('roles',[]):
        add(row)
        if row.get('score') is not None:
            members[str(row['id'])].update(score=row['score'],scoreSource='服务端排名')
    import_groups()
    for index,legion in enumerate(ranks.get('legions',[]),1):
        if not feature.current(session,generation):return
        panel.message.setText(f"第一轮：阴司 {index}/{len(legion_names)} · {legion.get('name',legion['id'])}")
        checkpoint(f"season-scan legion war={war} legion={legion['id']} index={index}")
        try:
            await load_legion_statistics(feature,dict(args,legionId=legion['id'],
                legionName=legion.get('name',''),memberNum=legion.get('memberNum'),firstPassOnly=True),session,generation)
        except Exception as exc:
            if not feature.current(session,generation):return
            failures['legion:'+str(legion['id'])]=str(exc)
            LOG.exception('全场扫描阴司失败：%s',legion['id'])
        if not feature.current(session,generation):return
        group=groups.get(prefix+str(legion['id']),{})
        if group.get('note'):failures['legion:'+str(legion['id'])]=group['note']
        import_groups();save('阴司扫描')
        await asyncio.sleep(0)

    # Own-legion settlement and complete legion snapshots may have skipped
    # reports. Every known player still enters this frontier exactly once/run.
    discover()
    while feature.current(session,generation):
        frontier=[pid for pid in members if pid not in processed]
        if not frontier:break
        round_no+=1
        for index,pid in enumerate(frontier,1):
            if not feature.current(session,generation):return
            row=members[pid]
            panel.message.setText(f'战报扩展第 {round_no} 轮：{index}/{len(frontier)} · 已发现 {len(members)} 人 · 失败 {len(failures)} 项')
            checkpoint(f'season-scan player war={war} round={round_no} player={pid}')
            try:
                reports=await load_reports(feature,dict(args,roleId=int(pid),reportFilter='players'),session,generation,account)
                if reports is None:return
                if not row.get('statisticsComplete'):
                    player_rows=[r for r in reports['rows'] if len(list(report_participants(r)))==2]
                    counts=report_statistics(player_rows,pid);unresolved=counts.pop('unresolved')
                    counts.pop('killGuardNum')
                    row.update(counts,statisticsComplete=not unresolved,statisticsSource='玩家战报统计'+('（含未结算记录）' if unresolved else ''))
                guards = await load_reports(feature, dict(args, roleId=int(pid), reportFilter='guards'),
                                            session, generation, account)
                if guards is None:return
                if row.get('statisticsSource') != '服务端结算' or row.get('killGuardNum') is None:
                    row.update(killGuardNum=guard_kills(guards['rows'], pid), guardSource='守卫击杀战报')
                if not row.get('statisticsComplete'):failures[pid]='战报包含未结算记录'
            except Exception as exc:
                if not feature.current(session,generation):return
                failures[pid]=str(exc)
                LOG.exception('全场扫描玩家失败：战场=%s 玩家=%s',war,pid)
            processed.add(pid)
            # Import even partial pages after a failure: their participants are
            # valid leads. Failed IDs are retried on the next click, never spun.
            for key in (prefix+pid,prefix+pid+':players'):
                for report in bucket['reports'].get(key,{}).get('rows',[]):
                    for participant in report_participants(report):add(participant)
            apply_score(row,ranks.get('scoreRule'))
            save_group_member(pid)
            save('战报扩展')
            await asyncio.sleep(0)
    if not feature.current(session,generation):return
    save('已结束',complete=not failures)
    panel.show_all_roles()
    gaps=scans[war]['rosterGaps']
    coverage='；'.join(f"{gap['name']} {gap['found']}/{gap['expected']}" for gap in gaps)
    panel.message.setText(f'全场扫描结束：战报扩展 {round_no} 轮 · 已发现 {len(members)} 人 · 失败 {len(failures)} 项。'
        '已读战报中没有新的玩家；无战报或不可访问的玩家仍可能遗漏。结果已缓存，再次拉取可补读失败项。'
        + (f'\n名单有缺口（已发现/参考人数）：{coverage}。再次拉取会重新查询这些阴司的名单。' if gaps else '')
        + ('\n失败项：'+'；'.join(f'{key}：{value}' for key,value in list(failures.items())[:5]) if failures else ''))
    LOG.info('全场扫描结束：战场=%s 轮次=%s 玩家=%s 失败=%s',war,round_no,len(members),failures)
    # 全部玩家战报读完后，自动把本场所有阴司的成员归属同步到阴司数据库（阴司透视）。
    panel.sync_all_to_legion(war)


def has_roster_gap(snapshot):
    expected=str(snapshot.get('memberNum'))
    return expected.isdecimal() and len(snapshot.get('rows',[]))<int(expected)


def complete_statistics(snapshot):
    return (snapshot.get('complete') and not has_roster_gap(snapshot)
            and all(r.get('killGuardNum') is not None for r in snapshot.get('rows',[])))


def report_cache_key(war_id, role_id, scope='all'):
    base = f'{war_id}:{role_id}'
    return base if scope == 'all' else f'{base}:{scope}'


def complete_reports(cache, war_id, role_id, scope):
    filtered = report_cache_key(war_id, role_id, scope)
    full = report_cache_key(war_id, role_id)
    for candidate in dict.fromkeys((filtered, full)):
        snapshot = cache.get(candidate, {})
        if snapshot.get('complete') and len(snapshot['rows']) == snapshot.get('total', len(snapshot['rows'])):
            return snapshot
    return None


def complete_player_reports(cache, war_id, role_id):
    return complete_reports(cache, war_id, role_id, 'players')


def guard_report(row, role_id):
    """A record involving the selected player and a guard."""
    sides = [str((row.get(key) or {}).get('roleId') or '') for key in ('roleInfo', 'tarRoleInfo')]
    return str(role_id) in sides and any(side.isdigit() and 0 < int(side) < 100000 for side in sides)


def guard_kills(rows, role_id):
    role_id = str(role_id)
    return sum(guard_report(row, role_id) and str(row.get('winRoleId')) == role_id
               for row in rows)


def report_key(row):
    battle_id = str(row.get('battleId') or '')
    return ('battle', battle_id) if battle_id not in ('', '0') else (
        'record', row.get('time'), (row.get('roleInfo') or {}).get('roleId'),
        (row.get('tarRoleInfo') or {}).get('roleId'), row.get('buildingId'), row.get('winRoleId'),
        (row.get('roleInfo') or {}).get('energy'), (row.get('tarRoleInfo') or {}).get('energy'))


def report_statistics(reports, role_id):
    role_id = str(role_id)
    kills = guards = deaths = unresolved = 0
    seen = set()
    for row in reports:
        key = report_key(row)
        if key in seen:
            continue
        seen.add(key)
        attacker = str((row.get('roleInfo') or {}).get('roleId', ''))
        defender = str((row.get('tarRoleInfo') or {}).get('roleId', ''))
        winner = str(row.get('winRoleId') or '')
        if role_id not in (attacker, defender) or not winner or winner not in (attacker, defender):
            unresolved += 1
            continue
        other = defender if attacker == role_id else attacker
        if winner != role_id:
            deaths += 1
        elif other.isdigit() and 0 < int(other) < 100000:
            guards += 1
        elif other.isdigit() and int(other) >= 100000:
            kills += 1
        else:
            unresolved += 1
    return dict(killRoleNum=kills, killGuardNum=guards, dieNum=deaths, unresolved=unresolved)


def apply_player_report_statistics(row, reports):
    player_rows = [report for report in reports if all(
        int((report.get(key) or {}).get('roleId') or 0) >= 100000
        for key in ('roleInfo', 'tarRoleInfo'))]
    counts = report_statistics(player_rows, row['id'])
    unresolved = counts.pop('unresolved')
    counts.pop('killGuardNum')
    row.update(counts, statisticsSource='玩家战报统计' + ('（含未结算记录）' if unresolved else ''),
               reportScope='players', statisticsComplete=not unresolved)


def local_legion_statistics(bucket, war_id, legion):
    legion_id = str(legion['id'])
    saved = bucket.get('legion_statistics', {}).get(f'{war_id}:{legion_id}', {})
    ranks = bucket['ranks'].get(war_id, {})
    reports = bucket['reports']
    members = {str(row['id']): dict(row) for row in saved.get('rows', [])}
    for row in ranks.get('roles', []):
        if str(row.get('legionId')) == legion_id:
            members.setdefault(str(row['id']), dict(row, membershipSource=RANK))

    for pid, row in members.items():
        if not row.get('statisticsComplete'):
            players = complete_player_reports(reports, war_id, pid)
            if players is not None:
                apply_player_report_statistics(row, players['rows'])
            elif not row.get('statisticsSource') or row['statisticsSource'].startswith('读取失败：'):
                row['statisticsSource'] = '本地缺少完整玩家战报'
        if row.get('killGuardNum') is None or row.get('guardSource') == '守卫战报首页 total':
            guards = complete_reports(reports, war_id, pid, 'guards')
            if guards is not None:
                row.update(killGuardNum=guard_kills(guards['rows'], pid), guardSource='守卫击杀战报')
        apply_score(row, ranks.get('scoreRule'))

    return dict(saved, warId=war_id, legionId=legion_id, legionName=legion.get('name', legion_id),
                rows=list(members.values()), memberNum=saved.get('memberNum') or legion.get('memberNum'),
                note='当前战场仅显示此账号的本地缓存。')


def active_revive_count(reports, role_id):
    """Count stamina resets to 100 immediately after a PvP win."""
    role_id = str(role_id)
    battles = []
    seen = set()
    for row in reports:
        players = [str(player['id']) for player in report_participants(row)]
        if len(players) != 2 or role_id not in players:
            continue
        key = report_key(row)
        if key in seen:
            continue
        seen.add(key)
        info = row.get('roleInfo' if players[0] == role_id else 'tarRoleInfo') or {}
        battles.append((row.get('time'), info.get('energy'), str(row.get('winRoleId') or '') == role_id))
    if len(battles) < 2:
        return 0
    try:
        # Pages are newest-first. Reverse first to preserve that order at equal timestamps.
        battles = sorted(reversed(battles), key=lambda battle: float(battle[0]))
    except (TypeError, ValueError, OverflowError):
        return None
    count = 0
    previous_energy, previous_win = None, False
    for _, energy, won in battles:
        try:
            energy = float(energy)
        except (TypeError, ValueError, OverflowError):
            energy = None
        if energy == 100 and previous_win and previous_energy is not None and 0 <= previous_energy < 100:
            count += 1
        previous_energy, previous_win = energy, won
    return count


async def load_reports(feature, args, session, generation, account, *, force=False):
    """Persist every page, including the resume offset; never label partial data complete."""
    panel = feature.panel
    cache = panel.cache[account]['reports']
    scope = args.get('reportFilter', 'all')
    key = report_cache_key(args['warId'], args['roleId'], scope)
    # A complete all-report snapshot covers both filters, but its cursor does not.
    if not force:
        complete = complete_reports(cache, args['warId'], args['roleId'], scope)
        if complete is not None:
            return complete
    saved = cache.get(key, {}) if not force else {}
    if saved.get('complete'):
        saved = {}
    # Legacy snapshots lack a trustworthy page cursor: re-read them once.
    rows = list(saved.get('rows', [])) if 'nextStart' in saved else []
    start = saved.get('nextStart', 0)
    if start != len(rows):
        rows, start = [], 0
    previous_total = saved.get('total') if start else None
    seen = {report_key(r) for r in rows if report_key(r)[0] == 'battle'}
    restarted = False
    while feature.current(session, generation):
        page_size = REPORT_PAGE_SIZE
        if previous_total is not None and start < previous_total:
            page_size = min(page_size, previous_total - start)
        checkpoint(f"season-report-request begin war={args['warId']} player={args['roleId']} start={start}")
        page = await feature.transport.season_insight('reports', dict(args, start=start, pageSize=page_size))
        checkpoint(f"season-report-request done player={args['roleId']} count={len(page.get('rows',[]))} total={page.get('total')}")
        if not feature.current(session, generation):
            return None
        batch = page['rows']
        total = page.get('total')
        if type(total) is not int or total < 0:
            raise RuntimeError('战报总条数无效')
        if previous_total is not None and previous_total != total:
            if restarted:
                raise RuntimeError('战报总条数持续变化，已保留进度')
            rows, start, previous_total = [], 0, None
            seen.clear()
            restarted = True
            continue
        if len(batch) > page_size or start + len(batch) > total or (not batch and start < total):
            raise RuntimeError('战报分页与总条数不一致，已保留进度')
        # Guard reports can all have battleId=0. Preserve their server positions
        # even when multiple records have identical visible fields.
        for identity in map(report_key, batch):
            if identity[0] == 'battle':
                if identity in seen:
                    raise RuntimeError('战报分页包含重复战斗，已保留进度')
                seen.add(identity)
        rows.extend(batch)
        start += len(batch)
        previous_total = total
        complete = start == total
        saved = dict(args, reportFilter=scope, rows=list(rows), nextStart=start, total=total, complete=complete,
                     fetchedAt=datetime.now(timezone.utc).isoformat())
        panel.save_report(account,key,saved)
        LOG.info('血月战报进度：战场=%s 玩家=%s 已保存=%s 总数=%s 完整=%s',args['warId'],args['roleId'],len(rows),total,complete)
        await asyncio.sleep(0)
        if complete:
            return saved
    return None


async def load_legion_statistics(feature, args, session, generation):
    panel = feature.panel
    account = panel.account
    bucket = panel.cache[account]
    groups = bucket.setdefault('legion_statistics', {})
    war_id = str(args['warId'])
    key = str(args['warId']) + ':' + str(args['legionId'])
    force = bool(args.get('force'))
    first_pass = args.get('firstPassOnly')
    report_cache = bucket['reports']
    previous = groups.get(key, {})
    score_rule=bucket['ranks'].get(str(args['warId']),{}).get('scoreRule')
    ranked={str(r['id']):r for r in bucket['ranks'].get(str(args['warId']),{}).get('roles',[])}
    for row in previous.get('rows',[]):
        server=ranked.get(str(row['id']),{})
        if server.get('score') is not None and (row.get('score') is None or row.get('scoreSource')=='规则计算'):
            row.update(score=server['score'],scoreSource='服务端排名')
        apply_score(row,score_rule)
    if complete_statistics(previous) and not force and (first_pass or all(
            row.get('guardSource') != '守卫战报首页 total' and
            all(complete_reports(report_cache, args['warId'], row['id'], scope) is not None
                for scope in ('players', 'guards'))
            for row in previous['rows'])):
        panel.save()
        panel.show_legion_statistics(previous)
        return
    target = str(args['legionId'])
    members = {str(r['id']): dict(r, **battle_affiliation(bucket, war_id, r['id']))
               for r in previous.get('rows', [])}
    ranks = bucket['ranks'].get(str(args['warId']), {})
    for row in ranks.get('roles', []):
        if str(row.get('legionId')) == target:
            members.setdefault(str(row['id']), {}).update(row, membershipSource=RANK)
            if row.get('score') is not None:members[str(row['id'])]['scoreSource']='服务端排名'
    expected = previous.get('memberNum') or args.get('memberNum')
    note = ''
    try:
        roster = await feature.transport.season_insight('legion_roster', args)
        if not feature.current(session, generation):
            return
        expected = roster.get('memberNum') or expected
        for row in roster['members']:
            members.setdefault(str(row['id']), dict(row, **battle_affiliation(bucket, war_id, row['id'])))
    except Exception as exc:
        note = '当前阴司预览不可用：' + str(exc)
    direct = {}
    if target == account.split(':')[-1]:
        try:
            stats = await feature.transport.season_insight('statistics', args)
            if not feature.current(session, generation):
                return
            direct = {str(r['id']): r for r in stats['rows']}
            remember_affiliations(bucket, war_id, direct.values(), SETTLEMENT, legion_id=target,
                                  legion_name=args.get('legionName', ''))
            for pid, row in direct.items():
                members.setdefault(pid, {}).update(row, membershipSource=SETTLEMENT)
        except Exception as exc:
            note += '；本阴司结算不可用：' + str(exc)

    def discover():
        if args.get('firstPassOnly'):return
        for cache_key, snapshot in bucket['reports'].items():
            if cache_key.endswith(':guards') or not cache_key.startswith(str(args['warId']) + ':'):
                continue
            for report in snapshot.get('rows', []):
                for preview in (report.get('rolePreview'), report.get('tarRolePreview')):
                    if preview and str(preview.get('legionId')) == target and int(preview.get('id') or 0) >= 100000:
                        members.setdefault(str(preview['id']), dict(preview, membershipSource='本场战报',
                            **battle_affiliation(bucket, war_id, preview['id'])))
    discover()
    processed = set()
    failures = []
    snapshot = None
    next_render = 0
    LOG.info('开始阴司统计：战场=%s 阴司=%s 已知成员=%s 强制刷新=%s',args['warId'],target,len(members),force)
    # Reports can reveal further members outside the global top 100.
    while feature.current(session, generation):
        todo = [pid for pid in members if pid not in processed]
        if not todo:
            break
        pid = todo[0]
        processed.add(pid)
        row = members[pid]
        row.update(battle_affiliation(bucket, war_id, pid))
        needs_revive_reports = not first_pass and (force or
            complete_player_reports(report_cache, args['warId'], pid) is None)
        needs_guard_reports = not first_pass and (force or row.get('guardSource') == '守卫战报首页 total' or
            complete_reports(report_cache, args['warId'], pid, 'guards') is None)
        if (row.get('statisticsComplete') and row.get('killGuardNum') is not None and
                not force and not needs_revive_reports and not needs_guard_reports):
            # The per-member snapshot is already durable; resuming need not
            # re-render and rewrite it for every completed member.
            await asyncio.sleep(0)
            continue
        LOG.info('阴司统计成员开始：战场=%s 阴司=%s 玩家=%s 进度=%s/%s',args['warId'],target,pid,len(processed),len(members))
        checkpoint(f"season-member begin war={args['warId']} legion={target} player={pid} progress={len(processed)}/{len(members)}")
        panel.message.setText(f"正在统计 {args.get('legionName', target)}：{len(processed)}/{len(members)} · {row.get('name', pid)}")
        needs_counts = pid not in direct and (force or not row.get('statisticsComplete'))
        if pid in direct:
            row.update({k: direct[pid].get(k) for k in ('killRoleNum', 'killGuardNum', 'dieNum', 'score')},
                       statisticsSource='服务端结算', statisticsComplete=True,scoreSource='服务端结算')
        if needs_counts or needs_revive_reports:
            try:
                reports = await load_reports(feature, dict(args, roleId=int(pid),reportFilter='players'), session, generation, account, force=force)
                if reports is None:
                    return
                if needs_counts:
                    apply_player_report_statistics(row, reports['rows'])
            except Exception as exc:
                if not feature.current(session, generation):
                    return
                if needs_counts:
                    row.update(killRoleNum=None, killGuardNum=None, dieNum=None,
                               statisticsSource='读取失败：' + str(exc), statisticsComplete=False)
                else:
                    LOG.exception('主动复活战报读取失败：战场=%s 玩家=%s', args['warId'], pid)
                failures.append(pid)
        if needs_guard_reports or (pid not in direct and (row.get('killGuardNum') is None or force)):
            try:
                guards = await load_reports(feature, dict(args, roleId=int(pid), reportFilter='guards'),
                                            session, generation, account, force=force)
                if guards is None:return
                if pid not in direct or row.get('killGuardNum') is None:
                    row.update(killGuardNum=guard_kills(guards['rows'], pid), guardSource='守卫击杀战报')
            except Exception as exc:
                if not feature.current(session,generation):return
                LOG.warning('守卫战报读取失败：战场=%s 玩家=%s · %s', args['warId'], pid, exc)
                failures.append(pid)
        apply_score(row,score_rule)
        discover()
        snapshot = dict(args, rows=list(members.values()), memberNum=expected,
                        fetchedAt=datetime.now(timezone.utc).isoformat(), complete=False, note=note)
        groups[key] = snapshot
        panel.save()
        LOG.info('阴司统计成员已保存：玩家=%s 完整=%s',pid,row.get('statisticsComplete'))
        checkpoint(f"season-member saved player={pid} complete={row.get('statisticsComplete')}")
        # Keep incremental persistence, but coalesce table replacement. Yield so
        # cached members cannot monopolize Qt's event loop during a resume.
        if time.monotonic() >= next_render:
            panel.show_legion_statistics(snapshot)
            next_render=time.monotonic()+1
        await asyncio.sleep(0)
    if not feature.current(session, generation):
        return
    snapshot = dict(args, rows=list(members.values()), memberNum=expected,
                    fetchedAt=datetime.now(timezone.utc).isoformat(),
                    complete=not failures and not note and all(r.get('statisticsComplete') and r.get('killGuardNum') is not None for r in members.values()), note=note)
    groups[key] = snapshot
    panel.save()
    panel.show_legion_statistics(snapshot)
    LOG.info('阴司统计完成：战场=%s 阴司=%s 成员=%s 完整=%s',args['warId'],target,len(members),snapshot['complete'])
