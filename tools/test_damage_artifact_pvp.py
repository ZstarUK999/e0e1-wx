"""抖音 0.1.82 新版 PVP 公式：法器PVP增减伤、PVP最终减伤读对局指标、跨服斗法类型。"""
from package.plugin_manager.damage_report.analysis import PVP_BATTLE_TYPES, attr_zone, factor_parts
from package.plugin_manager.features.damage import DamageFeature


class Catalog:
    def __init__(self, sft):
        self.sft = sft

    def row(self, table, key):
        return {'skillFunctionType': self.sft, 'type': 2} if table == 'SkillCfg' else {}


FACTORS = {'attack': 1, 'coefficient': 1, 'damage': 1, 'element': 1, 'targetType': 0, 'hp': 0,
           'skillType': 0, 'attackBonus': 0, 'pvp': 1.5, 'final': 1.2}
INPUTS = {'self': {'117': .4, '138': .3, '123': .1, '129': .05, '137': .08},
          'target': {'118': .2, '139': .1, '124': .03}}


def labels(parts, zone):
    return {(row.get('key'), row.get('side')): row['value'] for row in parts.get(zone, [])}


def test_artifact_skill_in_pvp_uses_artifact_pvp_terms_and_match_metrics():
    context = {'opponentPvpRed': .2, 'opponentArtifactPvpRed': .15, 'opponentFinalRed': .07}
    parts = factor_parts({'skillId': 1, 'pairs': {}}, INPUTS, FACTORS, context, Catalog(16), 20)
    pvp, final = labels(parts, 'pvp'), labels(parts, 'final')
    assert pvp[(138, 'self')] == .3 and pvp[(139, 'opponent')] == -.15 and pvp[(118, 'opponent')] == -.2
    assert final[(137, 'self')] == .08 and final[(124, 'opponent')] == -.07
    assert (124, 'target') not in final


def test_non_artifact_skill_keeps_old_terms():
    parts = factor_parts({'skillId': 1, 'pairs': {}}, INPUTS, FACTORS, {}, Catalog(4), 20)
    assert (138, 'self') not in labels(parts, 'pvp') and (137, 'self') not in labels(parts, 'final')
    assert labels(parts, 'final')[(124, 'target')] == -.03


def test_cross_arena_is_pvp_and_new_attrs_have_zones():
    assert 28 in PVP_BATTLE_TYPES
    assert DamageFeature._is_pvp_data({'self': {'battleType': 28}, 'other': {'battleType': 28}})
    assert attr_zone(138).startswith('PVP') and attr_zone(137) == '最终增伤区' and '被控' in attr_zone(135)
