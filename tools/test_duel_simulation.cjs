// Offline checks on plain fixtures. No game session or network required.
const assert = require('node:assert/strict');
const fs = require('node:fs');
const source = fs.readFileSync(require.resolve('../package/plugin_manager/friend_simulation.js'), 'utf8');
const create = Function(source.replace('  return command;', '  return {prepare, passiveFormations, petStats, updateTotals, advanceWorlds, roundSeed, traceScores};')+
  '\nreturn createFriendSimulation;')();
const table = list => ({list, getById:id=>list.find(row=>row.id===id)});
const cfg = {
  SkillBookType:{SPECIALCARD:2},
  SkillBookCfg:table([{id:11,type:2,levelMax:8,atkPct:[0,100]}, {id:12,type:2,levelMax:8}]),
  SkillBookEvolutionCfg:table([]),
  PetLevelAttrCfg:table([{id:1,type:1,attrType:2,stat:5,levelMax:800},{id:601,type:2,attrType:3,stat:28}]),
  PetSamsaraCfg:table([{id:0,attr:new Map([['3',1550]])}]),
  PetQualityCfg:table([]), PetSkillCfg:table([])
};
class Team {
  setValue(raw) {
    this.roleId=raw.roleId;
    this.team=new Map([[1,{equipSkills:new Map(raw.books),skillLevel:new Map(raw.books),
      epicAwakening:new Map(),attribute:new Map([[1,100],[2,100],[3,0]]),
      pet:{id:1,cfgId:10,level:100,quality:8,passiveSkill:[[404,10],[205,10]]},linkedPet:new Map()}]]);
  }
  toJSON(){return {roleId:this.roleId,books:[...this.team.get(1).equipSkills]};}
}
class Battle {
  setValue(raw) {
    for (const k of ['leftTeam','rightTeam']) {
      this[k]=new Team();
      this[k].setValue(raw[k]);
    }
    this.type=raw.type;
    this.version=raw.version;
    this.extData=new Map([[3,{attack:1}],[7,{attack:2}],[9,[2]]]);
  }
}
const defs={BattleTeam:Team,BattleData:Battle,EBattleType:{goodFriend:26},
  EBattleExtType:{attrTemp:3,attrTempTarget:7,leftBookSkill:8,rightBookSkill:9}};
const role={id:1,skill:{epicSkillLevel:new Map([[11,1]]),epicAwakening:new Map()}};
const {prepare,petStats}=create({ROLE:role,env:{BATTLE_VERSION:'v1'}});
const snapshot=JSON.stringify({type:26,version:'v1',leftTeam:{roleId:1,books:[[11,1],[12,1]]},
  rightTeam:{roleId:2,books:[[12,1]]}});
const edit={books:{0:{id:11,level:2}}};
const opts={snapshot,target:'2',mirror:true,left:edit,right:{}};
const data=prepare(opts,defs,cfg);
assert.equal(data.leftTeam.team.get(1).attribute.get(1),101);
assert.equal(data.rightTeam.team.get(1).equipSkills.get(11),1);
assert.equal(data.rightTeam.roleId,1);
assert.equal(data.extData.has(9),false);
assert.deepEqual(data.extData.get(7),{attack:1});
assert.notEqual(data.extData.get(7),data.extData.get(3));
assert.equal(role.skill.epicSkillLevel.get(11),1);
const duel=prepare({...opts,mirror:false,right:edit},defs,cfg);
assert.deepEqual(duel.rightTeam.toJSON(),JSON.parse(snapshot).rightTeam);
assert.throws(()=>prepare({...opts,snapshot:snapshot.replace('v1','v2')},defs,cfg),/版本/);
assert.throws(()=>prepare({...opts,left:{books:{0:{id:12}}}},defs,cfg),/重复/);
assert.throws(()=>prepare({...opts,left:{books:{2:{id:12}}}},defs,cfg),/超出/);
const pair={...opts,mirror:false,leftSnapshot:snapshot.replace('"roleId":2','"roleId":3'),
  leftTarget:'3',left:{pets:{0:{level:110}}},right:edit};
const vs=prepare(pair,defs,cfg);
assert.equal(vs.leftTeam.roleId,3);
assert.equal(vs.rightTeam.roleId,2);
assert.equal(vs.leftTeam.team.get(1).attribute.get(1),150);
assert.equal(vs.leftTeam.team.get(1).attribute.get(3),0);
assert.equal(vs.rightTeam.team.get(1).attribute.get(1),101);
assert.deepEqual(vs.extData.get(3),{attack:2});
assert.throws(()=>prepare({...pair,leftTarget:'2'},defs,cfg),/好友不匹配/);
const sameFriend=prepare({...pair,leftTarget:'2',leftSnapshot:snapshot},defs,cfg);
assert.equal(sameFriend.leftTeam.team.get(1).pet.level,110);
assert.equal(sameFriend.rightTeam.team.get(1).pet.level,100);
assert.equal(sameFriend.leftTeam.team.get(1).attribute.get(1),150);
assert.equal(sameFriend.rightTeam.team.get(1).attribute.get(1),101);
assert.throws(()=>prepare({...pair,left:{pets:{0:{uid:1}}}},defs,cfg),/背包/);
cfg.PetCfg=table([{id:10,embattleSkill:[]},{id:20,embattleSkill:[]}]);
cfg.PetSkinCfg=table([]);
cfg.PetEmbattleCfg=table([{id:1,support1Skill:[8000],support2Skill:[6800],support3Skill:[4600]}]);
const preview={id:3,pet:{id:1,cfgId:10,quality:8,level:100,entry:[601],passiveSkill:[[404,10],[205,10]]},
  formationPetInfo:{formationId:1,formationLevel:1,formationPetInfo:{
    1:{id:2,cfgId:20,level:100,quality:8,entry:[601]}}}};
const cache=new Map([[1,{account:'1:0',at:123,cmd:'game_getrolepreviewinfo',params:{targetId:3},data:{preview}}]]);
const {passiveFormations}=create({ROLE:role,__e0e1Passive:{replies:cache}});
const friends=new Set(['3']);
const profile=passiveFormations(cfg,{},friends)['3'];
assert.deepEqual(profile.weights,[10000,8000,6800,4600]);
assert.deepEqual(passiveFormations(cfg,{3:123},friends),{});
assert.deepEqual(passiveFormations(cfg,{},new Set()),{});
const support={...pair,leftProfile:profile,left:{pets:{1:{level:110}}}};
const attr=prepare(support,defs,cfg).leftTeam.team.get(1).attribute;
assert.equal(attr.get(2),140);
assert.equal(attr.get(3),224);
assert.equal(attr.get(1),143);
assert.throws(()=>prepare({...support,leftProfile:{...profile,target:'2'}},defs,cfg),/未参战/);
assert.throws(()=>prepare({...support,leftProfile:{...profile,passives:[]}},defs,cfg),/未参战/);
const p={entry:[601],level:500,rank:0,quality:8};
assert.equal(petStats(p,0,10000,cfg).get(3),15550);
assert.equal(petStats(p,1,7000,cfg).get(3),9800);
assert.equal(petStats(p,1,7000,cfg).get(2),1750);
cfg.PetSkillCfg = table([
  {id:404,levelMax:10,attrType:[115],stat:[250]},
  {id:504,levelMax:10,attrType:[115],stat:[320]},
  {id:205,levelMax:10,attrType:[105],stat:[0]},
  {id:505,levelMax:2,attrType:[501,502],stat:[],spStat:[[2,2],[3,3]]},
  {id:501,levelMax:2,attrType:[105],stat:[0],skillId:[100,101]}
]);
const withPassives=passives=>prepare({...opts,left:{pets:{0:{id:10,passives}}}},defs,cfg);
const changed=withPassives({0:[504,10],1:[505,2]});
const edited=changed.leftTeam.team.get(1);
assert.equal(edited.attribute.get(115),700);
assert.equal(edited.attribute.get(501),3);
assert.equal(edited.attribute.get(502),3);
assert.deepEqual(changed.rightTeam.team.get(1).pet.passiveSkill,[[404,10],[205,10]]);
assert.deepEqual(withPassives({1:[501,2]}).leftTeam.team.get(1).pet.passiveSkill,[[404,10],[501,2]]);
assert.throws(()=>withPassives({1:[404,3]}),/重复/);
assert.throws(()=>withPassives({0:[504,11]}),/超出/);
assert.throws(()=>withPassives({2:[504,1]}),/超出/);
assert.throws(()=>withPassives({1:[999,1]}),/不可用/);
const {advanceWorlds, roundSeed, traceScores} = create({});
assert.equal(roundSeed(1797638961584, 0), 1797638961584);
assert.equal(roundSeed(1797638961584, 1), 1797639066313);
assert.throws(()=>roundSeed(Number.MAX_SAFE_INTEGER, 1),/种子/);

for (const lag of [0, 1, 3, -2]) {
  const rows = [];
  let detached = false;
  const manager = {timestamp:100, detachBattleWorlds(){detached=true;}};
  const battle = {
    fightIng:true, configureSkipLogicClock(w){w.timeManager.tickInterval=1/32;},
    selfScoreInfo:{score:800}, otherScoreInfo:{score:800},
    updateScore(){this.selfLastIntervalDmg=100;this.otherLastIntervalDmg=50;},
  };
  function world(isSelf) {
    return {timeManager:{},battleTime:{battleTick:0},time:100,update(t) {
      assert.ok(detached);
      assert.equal(t-this.time,31.25);
      this.time=t;
      if (t<=100+32*31.25) {
        if (!isSelf && t===1100) battle._battleStartTriggered=true;
        return;
      }
      const tick=++this.battleTime.battleTick;
      if (isSelf && tick%32===0) {
        battle.curFightTime=tick/32;
        battle.updateScore();
        if (tick===64) battle.fightIng=false;
      }
    }};
  }
  const worlds=[battle.selfBattleWorld=world(true), battle.otherBattleWorld=world(false)];
  const old=battle.updateScore;
  const detach=traceScores(battle,rows);
  advanceWorlds(battle,manager,worlds,lag,60);
  detach();
  assert.equal(battle.updateScore,old);
  assert.deepEqual(rows,[[1,800,800,100,50,31,31-lag],[2,800,800,100,50,63,63-lag]]);
}
console.log('Duel snapshot, seed, clock, isolation and attribute tests passed');
