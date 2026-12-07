"""Export a Blood Moon replay from normalized events or an existing report cache."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import sqlite3
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from package.plugin_manager.season_affiliation import backfill_affiliations
from package.plugin_manager.season_replay import (
    Hit, buildings_from_json, guard_events, replay_report, topology_from_mesh,
)
from package.plugin_manager.season_replay_html import write_replay_html


def read_json(path):
    return json.loads(path.read_text(encoding='utf-8-sig'))


def read_snapshot(cache, war_id):
    buckets = read_json(cache / 'season_insight.json')
    candidates = [(account, bucket) for account, bucket in buckets.items()
                  if war_id in bucket.get('wars', {}) or war_id in bucket.get('activity_wars', {})]
    if not candidates:
        raise ValueError(f'缓存中没有战场 {war_id}')
    account, bucket = max(candidates, key=lambda item: item[1].get('activity_updated_at', 0))
    database = (cache / 'season_reports.sqlite3').resolve()
    with sqlite3.connect(database.as_uri() + '?mode=ro', uri=True) as db:
        reports = {key: json.loads(payload) for key, payload in db.execute(
            'SELECT key,payload FROM reports WHERE account=? AND key LIKE ?', (account, war_id + ':%'))}
    war = bucket.get('activity_wars', {}).get(war_id) or bucket['wars'][war_id]
    return bucket, war, reports


def from_cache(nodes, cache, war_id):
    bucket, war, reports = read_snapshot(cache, war_id)
    backfill_affiliations(bucket)
    affiliations = bucket.get('battle_affiliations', {}).get(war_id, {})
    hits, blocked, activity, completed, times = guard_events(reports, affiliations, nodes)
    names = {str(row['id']): row.get('name') for row in bucket.get('ranks', {}).get(war_id, {}).get('legions', ())}
    coverage = {
        '已发现玩家': len(bucket.get('battlefield_scans', {}).get(war_id, {}).get('rows', ())),
        '完整守卫战报': completed,
        '守卫击杀记录': sum(activity.values()),
    }
    output = replay_report(nodes, hits, blocked=blocked, coverage=coverage, activity=activity,
                           timestamps=times, names=names)
    return f"血月{war.get('name') or war_id} · 战局回放", output


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument('--input', type=Path, help='JSON with nodes and timestamped hits using exact node IDs')
    source.add_argument('--cache-dir', type=Path, help='Plugin configuration directory containing the report cache')
    parser.add_argument('--war-id')
    parser.add_argument('--map', type=Path, help='Map JSON with nodes/edges or native geometry and navMesh')
    parser.add_argument('--output', type=Path, required=True, help='Standalone HTML output')
    args = parser.parse_args()
    if args.input:
        source = read_json(args.input)
        nodes = buildings_from_json(source['nodes'])
        hits = [Hit(**record) for record in source['hits']]
        title = source.get('title', '血月战场回放')
        report = replay_report(nodes, hits, timestamps=[hit.time for hit in hits], names=source.get('names'))
    else:
        if not args.war_id:
            parser.error('--cache-dir requires --war-id')
        geometry = read_json(args.map) if args.map else {}
        rows = topology_from_mesh(geometry) if 'navMesh' in geometry else geometry.get('nodes', ())
        nodes = buildings_from_json(rows)
        title, report = from_cache(nodes, args.cache_dir, args.war_id)
    write_replay_html(args.output, title, report)
    print(json.dumps({k: report[k] for k in ('coverage','activity','located','hits','unverified','diagnostics')},
                     ensure_ascii=False))


if __name__ == '__main__':
    main()
