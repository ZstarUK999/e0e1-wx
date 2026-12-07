from package.plugin_manager.season_replay import (
    Hit, buildings_from_json, guard_events, replay, replay_report,
)


def battlefield():
    return buildings_from_json([
        dict(id='base-a', x=0, y=0, guards=120, neighbors=['stone', 'other'], initialOwner='A'),
        dict(id='base-b', x=0, y=1, guards=120, neighbors=['stone', 'other'], initialOwner='B'),
        dict(id='stone', x=1, y=0, guards=3, neighbors=['base-a', 'base-b', 'bronze'], typeId='2'),
        dict(id='other', x=1, y=1, guards=3, neighbors=['base-a', 'base-b', 'bronze'], typeId='2'),
        dict(id='bronze', x=2, y=0, guards=4, neighbors=['stone', 'other'], typeId='3'),
    ])


def test_rewinds_apparent_last_hit_and_replays_the_next_assault():
    nodes = battlefield()
    hits = [Hit(1000, 'stone', 'A'), Hit(2000, 'stone', 'A'),
            Hit(3000, 'stone', 'B'), Hit(4000, 'bronze', 'A')]
    result = replay(nodes, hits)
    repair = result['diagnostics'][0]['repair']
    assert (repair['node'], repair['clan'], repair['missing'], repair['earliest'], repair['latest']) == (
        'stone', 'A', 1, 2000, 3000)
    assert result['final']['stone']['owner'] == 'A'
    assert result['final']['stone']['remaining'] == 2
    assert result['final']['bronze']['remaining'] == 3


def test_adjacency_tiebreak_uses_lowest_remaining_durability():
    nodes = battlefield()
    hits = [Hit(1000, 'stone', 'A'), Hit(2000, 'other', 'A'),
            Hit(3000, 'stone', 'A'), Hit(4000, 'bronze', 'A')]
    result = replay(nodes, hits)
    assert result['diagnostics'][0]['repair']['node'] == 'stone'
    assert result['diagnostics'][0]['repair']['missing'] == 1


def test_own_node_attack_recovers_the_first_enemy_with_evidence():
    hits = [Hit(index * 1000, 'stone', clan) for index, clan in enumerate(
        ['A', 'A', 'A', 'B', 'B', 'A'], 1)]
    result = replay(battlefield(), hits)
    issue = result['diagnostics'][0]
    assert issue['kind'] == '攻击己方鼎'
    assert issue['repair']['clan'] == 'B' and issue['repair']['missing'] == 1
    assert result['final']['stone']['owner'] == 'B'
    assert result['final']['stone']['remaining'] == 2


def test_ambiguous_simultaneous_rival_hits_are_not_counted():
    result = replay(battlefield(), [Hit(1000, 'stone', 'A'), Hit(1000, 'stone', 'B')])
    assert [row['kind'] for row in result['diagnostics']] == ['顺序不明', '顺序不明']
    assert not result['timeline']


def test_type_id_only_resolves_a_unique_node_and_preferred_guard_cache_is_used_once():
    def kill(kind, time):
        return dict(buildingId=kind, time=time, winRoleId=100001,
                    roleInfo={'roleId': 100001}, tarRoleInfo={'roleId': 1})

    rows = [kill(2, 1000), kill(3, 2000)]
    full = dict(rows=rows, roleId=100001, complete=True, reportFilter='all')
    guards = dict(full, reportFilter='guards')
    hits, blocked, counts, complete, times = guard_events(
        {'game:100001': full, 'game:100001:guards': guards},
        {'100001': {'legionId': 'A'}}, battlefield())
    assert hits == [Hit(2000, 'bronze', 'A', '100001')]
    assert blocked == {'无法定位具体鼎': 1}
    assert sum(counts.values()) == 2 and complete == 1 and times == [1000, 2000]


def test_missing_initial_base_is_a_data_issue_not_a_territory_contradiction():
    hit = Hit(1000, 'stone', 'UNKNOWN')
    result = replay_report(battlefield(), [hit], timestamps=[hit.time])
    assert result['located'] == 1 and result['hits'] == 0
    assert result['unverified'] == {'缺少开场营地归属': 1}
    assert not result['diagnostics']
