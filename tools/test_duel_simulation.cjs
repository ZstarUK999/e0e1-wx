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
    this.options=new Map();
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
    this.id=raw.id;
    this.randomSeed=raw.randomSeed;
    this.extData=new Map([[3,{attack:1}],[7,{attack:2}],[9,[2]]]);
  }
}
const defs={BattleTeam:Team,BattleData:Battle,EBattleType:{goodFriend:26},
  EBattleExtType:{attrTemp:3,attrTempTarget:7,leftBookSkill:8,rightBookSkill:9}};
const role={id:1,skill:{epicSkillLevel:new Map([[11,1]]),epicAwakening:new Map()}};
const {prepare,petStats}=create({ROLE:role,env:{BATTLE_VERSION:'v1'}});
const snapshot=JSON.stringify({type:26,version:'v1',id:555,randomSeed:777,leftTeam:{roleId:1,books:[[11,1],[12,1]]},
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

// Blood moon sets through the real command: only the game modules are replaced.
// `script` lists [A wins, A HP left, B HP left] for each fight.
async function streakRun(script, args={}, {ignoreHp=false, noHp=false, entryMs=0}={}) {
  const starts=[], ids=[];
  const ops={seasonEnergy:2, ...(noHp ? {} : {seasonHp:3})};
  const world=(team, isSelf, battle)=>{
    const energy=team.options.get(2), max=10*energy, inherited=team.options.get(3);
    const life={max, current:inherited && !ignoreHp ? Math.min(max,inherited) : max};
    return {isQuitted:false,timeManager:{tickInterval:1/32},battleTime:{battleTick:0},life,getFightHero:()=>({compLife:life}),
      systemManager:{getSystem:()=>null},quitBattle(){this.isQuitted=true;},
      update(time){
        if(time<entryMs)return;
        if(!battle._battleStartTriggered){battle.tryTriggerPvpBattleStart();return;}
        if(!isSelf || !battle.fightIng)return;
        const [win,a,b]=script[starts.length-1];
        battle.selfBattleWorld.life.current=a;battle.otherBattleWorld.life.current=b;
        battle.endFight(win);
      }};
  };
  class Manager {
    constructor(){this._deferSelf={resolve(){}};this._deferOther={resolve(){}};this.selfScoreInfo={score:900};this.otherScoreInfo={score:700};this.curFightTime=9;}
    mountBattles(data){
      ids.push(data.id);
      starts.push({seed:data.randomSeed,energy:[data.leftTeam,data.rightTeam].map(t=>t.options.get(2)),
        hp:[data.leftTeam,data.rightTeam].map(t=>t.options.get(3)??null)});
      this.selfBattleWorld=world(data.leftTeam,true,this);this.otherBattleWorld=world(data.rightTeam,false,this);
      this._startStateTriggered=true;
    }
    tryTriggerPvpBattleStart(){this._battleStartTriggered=true;}
    disableBattleViewSystems(){} setTimeScale(){} configureSkipLogicClock(){}
  }
  const root=()=>({isValid:true,getChildByName:()=>({}),destroy(){}});
  const modules={
    'module-manager':{GET_MODULE:()=>({getFriendListCache:()=>[{id:2}]})}, 'base-module':{ModuleLocalType:{FRIEND:1}},
    'define-index':{...defs,EBattleType:{goodFriend:26,season:20},EBattleTeamOpType:ops},
    'battle-helper':{battleHelper:{getPvpCfg:()=>({PVPStageId:5,PVPInitScore:800,PVPInitVariable:1.03,PVPBaseBonus:100,PVPLimitTime:60})}},
    'configs':{...cfg,StagePointCfg:table([{id:5}])},
    'battle-manager':{BattleManager:{ins:{timestamp:0,inBattle:()=>false,detachBattleWorlds(){}}}},
    'dual-score-pvp-battle-manager':{DualScorePvpBattleManager:Manager}, 'view-helper':{viewHelper:{createArenaBattleWorld:async()=>root()}},
    'system-mine-special-card-logic':{}, 'ui-manager':{}
  };
  const command=Function(source+'\nreturn createFriendSimulation;')()({ROLE:role,env:{BATTLE_VERSION:'v1'},
    CommonUICfgId:{MainUI:1,FriendUI:2,FriendCompetitionDeployUI:3,FriendCompetitionBattleResultUI:4},
    UIManager:{ins:{findOpen:id=>id===1}},
    System:{import:async name=>modules[name.replace('chunks:///_virtual/','').replace('.ts','')]}});
  await command({op:'simulate',role:'1',id:'x',snapshot,target:'2',mirror:true,left:{},right:{},mode:'season',
    seed:7,count:1,streak:{cost:[5,6]},...args});
  let info;
  do {
    await new Promise(resolve=>setTimeout(resolve,2));
    info=await command({op:'status',role:'1',id:'x'});
  } while(!info.done);
  return {info,starts,ids};
}
(async()=>{
  // A wins twice and then falls: stamina and HP follow the winner, B always revives fresh.
  let {info,starts,ids}=await streakRun([[true,600.7,0],[true,450,0],[false,0,300]]);
  assert.equal(info.rounds.length,3,info.message);
  // Each fight has its own battle id, so the game's own rule can seal different books; same seed, same ids.
  assert.equal(new Set(ids).size,3);
  assert.deepEqual(ids,starts.map(x=>x.seed));
  const again=await streakRun([[true,600.7,0],[true,450,0],[false,0,300]]);
  assert.deepEqual(again.ids,ids);
  const plain=await streakRun([[true,900,0],[false,0,900]],{streak:undefined,count:2});
  assert.equal(new Set(plain.ids).size,2);
  // An actual replay keeps the captured battle id and seed.
  const replay=await streakRun([[true,900,0]],{streak:undefined,replaySeed:true,seed:undefined});
  assert.deepEqual([replay.ids[0],replay.starts[0].seed],[555,777]);
  // The slowest base skin takes 5 seconds to enter; a stuck entry still fails.
  assert.equal((await streakRun([[false,0,900],[true,900,0]],{},{entryMs:5100})).info.rounds.length,2);
  assert.match((await streakRun([[true,900,0]],{},{entryMs:60000})).info.message,/未完成入场/);
  assert.deepEqual(starts.map(x=>x.energy),[[100,100],[95,100],[90,100]]);
  assert.deepEqual(starts.map(x=>x.hp),[[null,null],[601,null],[450,null]]);
  assert.deepEqual(info.rounds.map(x=>x.start),[[1000,1000],[601,1000],[450,1000]]);
  assert.deepEqual(info.rounds.map(x=>x.set),[0,0,0]);
  assert.equal(new Set(starts.map(x=>x.seed)).size,3);
  // B wins first, each side pays its own cost, and the configured stamina only applies to the first fight.
  ({info,starts}=await streakRun([[false,0,500],[true,200,0],[true,100,0],[false,0,1]],
    {count:2,left:{energy:80},right:{energy:70}}));
  assert.deepEqual(starts.map(x=>x.energy),[[80,70],[100,64],[80,70],[75,100]]);
  assert.deepEqual(starts.map(x=>x.hp),[[null,null],[null,500],[null,null],[100,null]]);
  assert.deepEqual(info.rounds.map(x=>x.set),[0,0,1,1]);
  assert.match(info.message,/2 轮连战共 4 局/);
  // Endless winners stop at the cap, with stamina held at 1.
  ({info,starts}=await streakRun(Array(40).fill([true,5,0])));
  assert.equal(info.rounds.length,30);
  assert.equal(starts.at(-1).energy[0],1);
  // Never report results when the client drops the inherited HP.
  ({info}=await streakRun([[true,300,0],[false,0,1]],{},{ignoreHp:true}));
  assert.match(info.message,/未应用继承/);
  ({info}=await streakRun([[true,300,0]],{},{noHp:true}));
  assert.match(info.message,/不支持血月生命继承/);
  await assert.rejects(streakRun([],{mode:'goodFriend'}),/仅支持血月/);
  // Without the switch every round is still independent.
  ({info,starts}=await streakRun([[true,600,0],[true,600,0]],{count:2,streak:undefined}));
  assert.deepEqual(starts,[7,7+104729].map(seed=>({seed,energy:[100,100],hp:[null,null]})));
  assert.deepEqual(Object.keys(info.rounds[0]).sort(),['rows','scores','seconds','seed','win']);
  console.log('Duel snapshot, seed, clock, isolation, attribute and streak tests passed');
})().catch(error=>{console.error(error);process.exit(1);});
