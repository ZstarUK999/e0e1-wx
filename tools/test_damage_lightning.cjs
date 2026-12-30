// 新版双分数 PVP：天雷、计分结算点、结束补采、伤害吸收、最终增伤下限与控制状态。假游戏，不连微信。
// 用法：node tools/test_damage_lightning.cjs [--json]（--json 输出好友切磋与血月回放两份记录，供 Python 测试复用）
const fs=require('node:fs'),vm=require('node:vm'),assert=require('node:assert/strict'),path=require('node:path');
const source=fs.readFileSync(path.join(__dirname,'js/damage_curve_probe.js'),'utf8');
class Signal{constructor(){this.list=[];}on(fn,ctx){this.list.push([fn,ctx]);}off(fn){this.list=this.list.filter(row=>row[0]!==fn);}
 add(fn,ctx){this.on(fn,ctx);}remove(fn){this.off(fn);}dispatch(...args){this.list.slice().forEach(([fn,ctx])=>fn.apply(ctx,args));}}
const STEP=.03125,TIMES=[10,25,40,55],RATES=[.08,.1,.12,.14];
const table=rows=>({list:rows,getById:id=>rows.find(row=>row.id===Number(id))});
const cfg={SkillCfg:table([{id:10,name:'天书',type:4,skillFunctionType:4,bookId:100},{id:361240,name:'共生·烈焰·鬼焰',type:2,skillFunctionType:19,bookId:0,elementalType:1},
  {id:342000,name:'霜羽',type:2,skillFunctionType:5,bookId:0}]),SkillBookCfg:table([{id:100,name:'天书',type:0}]),
  BuffCfg:table([{id:342050,name:'饕餮霜寒'}]),SeasonStaminaCfg:table([{id:50,skillDamage:7000,finalDamage:6971}]),
  PVPcfg:table([{id:5,PVPType:5,PVPInitScore:800,PVPInitVariable:1.03,PVPBaseBonus:100,PVPLimitTime:60,PVPLighteningTime:TIMES,PVPLighteningSkill:RATES},
    {id:6,PVPType:6,PVPInitScore:800,PVPInitVariable:1.03,PVPBaseBonus:100,PVPLimitTime:60,PVPLighteningTime:TIMES,PVPLighteningSkill:RATES}])};

async function battle({type,swapped=false,skip=false,startHp=[1000,800],immune=false,absorb=.67,winLine=Infinity}){
 const helper={
  subLifeValue(entity,damage){if(entity.immune)return 0;const real=Math.min(entity.compLife.current,damage);entity.compLife.current-=real;return real;},
  subLifeMechanism(entity,damage){this.subLifeValue(entity,damage,true,{source:null,reallyDamage:true});},
  subLife(ctx){const w=ctx.battleWorld;w.boss+=ctx.damage;w.battleSignal.$skillDamageCollect.dispatch(ctx.source,ctx.skillId,ctx.damage,ctx.target,false);return ctx.damage;}};
 const originals={...helper};
 const attrs=values=>{const group={attributes:new Map(),get:key=>values[key]||0};return {attributes:group,get:group.get};};
 const manager={battles:[],getBattles(){return this.battles;},detachBattleWorlds(list){this.battles=this.battles.filter(w=>!list.includes(w));},
  createBattle(battleType,options){
   const self=options.mineInfo.isSelf,hp=options.hp,id=self?1:2;
   const hero={uuid:id,name:'主角',immune:options.immune,compAttributes:attrs({1:100,4:hp,117:.2,123:.1}),compLife:{current:hp,max:1000}};
   const boss={uuid:id+10,name:'饕餮',compBoss:{},compMonster:{},compAttributes:attrs({142:self?absorb:0,141:.1}),compLife:{current:1e9,max:1e9},
     compBuffTags:{isControlled:true,isCtrlDmgTarget:true,isFrozen:true},getComponent(){return null;}};
   const signal=()=>new Signal();
   const w={instanceId:id,options,hero,boss:0,battleTime:{battleTime:0},battleSignal:{$skillDamageCollect:signal(),timeBattleTickSignal:signal(),battleRunningSignal:signal(),pvpLighteningStrike:signal()},
    statistics:{get:()=>w.boss},getFightHero:()=>hero,next:0,frame:0,update(){
     this.frame++;this.battleTime.battleTime=this.frame*STEP;const t=this.battleTime.battleTime;this.battleSignal.timeBattleTickSignal.dispatch(t);
     while(this.next<4 && t>=TIMES[this.next]){
      const metrics=options.mineInfo.pvpMetrics,damage=Math.floor((metrics.selfStartHp+metrics.otherStartHp)*RATES[this.next]);
      this.battleSignal.pvpLighteningStrike.dispatch(this.next,TIMES[this.next],damage,hero);helper.subLifeMechanism(hero,damage,{hideTxt:true});this.next++;
     }
     if(this.frame%8===0)helper.subLife({battleWorld:this,source:hero,target:boss,skillId:this.frame%16?10:361240,damage:self?30:20+(this.frame%3),atk:100,sourceAttr:hero.compAttributes.attributes,targetAttr:boss.compAttributes.attributes,
       multiplier:{baseCoeff:1,dmgAddRate:.9,elementAddRate:1,dmgTypeRate:0,hpDmgAddRate:0,skillTypeAddRate:0,attackDmgRate:0,pvpDmgRate:.2,finalDmgRate:-.4},finalDmgRateLowest:1,skillContext:{shareData:{}}});
    }};
   options.mineInfo.pvpMetrics[self?'selfStartHp':'otherStartHp']=hp;this.battles.push(w);return w;
  }};
 // 与游戏一致：先 createBattle，再由（交换后的）首个 World 的时钟驱动逐秒结算。
 class Controller{
  start(options){
   const metrics={selfPvpDmgRed:0,otherPvpDmgRed:0,selfFinalDmgRed:0,otherFinalDmgRed:5000};
   this.selfScoreInfo={isSelf:true,score:800,pvpMetrics:metrics};this.otherScoreInfo={isSelf:false,score:800,pvpMetrics:metrics};
   this.last=0;this.a=0;this.b=0;this.fightIng=true;this.settled=[];
   const make=self=>{const world=manager.createBattle(type,{hp:startHp[self?0:1],immune:immune && !self,mineInfo:self?this.selfScoreInfo:this.otherScoreInfo,
     battleData:{type,randomSeed:5,leftTeam:{options:new Map([[9,50]])}}});if(self)this.selfBattleWorld=world;else this.otherBattleWorld=world;};
   if(options.swapped){make(false);make(true);}else{make(true);make(false);}
   (options.swapped?this.otherBattleWorld:this.selfBattleWorld).battleSignal.timeBattleTickSignal.on(this.timeTick,this);
  }
  timeTick(t){if(!this.fightIng)return;this.curFightTime=t;if(t-this.last>=1){this.last=t;this.updateScore();}
   if(t>=60 || Math.max(this.selfScoreInfo.score,this.otherScoreInfo.score)>=winLine)this.endFight();}
  updateScore(){const r=this.selfBattleWorld.boss,o=this.otherBattleWorld.boss,a=r-this.a,s=o-this.b;this.a=r;this.b=o;
   if(a+s>0){const g=1.03**Math.floor(this.curFightTime)*100;this.selfScoreInfo.score+=g*(a/(a+s)-.5);this.otherScoreInfo.score+=g*(s/(a+s)-.5);}
   this.settled.push([Math.floor(this.curFightTime),this.selfScoreInfo.score,this.otherScoreInfo.score,r,o]);}
  endFight(){this.fightIng=false;this.endBoss=[this.selfBattleWorld.boss,this.otherBattleWorld.boss];}
  skipBattle(){if(this.refuse)return;this.fightIng=false;} // 血月回放：只停下并显示服务器结果
  skipBattleLocalFastForward(){manager.detachBattleWorlds([this.selfBattleWorld,this.otherBattleWorld]);this.run([this.otherBattleWorld,this.selfBattleWorld]);}
  run(worlds,stop){while(this.fightIng){worlds.forEach(w=>{if(this.fightIng)w.update();}); // 结束后两边时钟都停

   if(worlds.some(w=>w.hero.compLife.current<=0) ){this.endFight();break;}
   if(stop && worlds[0].battleTime.battleTime>=stop){this.refuse=true;this.skipBattle();this.refused=this.fightIng;this.refuse=false;this.skipBattle();}}}
 }
 const natives={skipBattle:Controller.prototype.skipBattle,updateScore:Controller.prototype.updateScore,endFight:Controller.prototype.endFight};
 const api=await vm.runInNewContext('(async()=>{'+source+`;return {setup(){E0E1_RECORD_ONLY=true;E0E1_CFG=cfg;E0E1_CHARACTER={characterHelper:helper};E0E1_BM={BattleManager:{ins:manager}};
   E0E1_DEFINE={EBattleTeamOpType:{seasonEnergy:9}};if(type===26)E0E1_LOCAL_DUAL={DualScorePvpBattleManager:Controller};else E0E1_DUAL={ArenaDualScorePvpBattleManager:Controller};},
   patch:e0e1PatchBattleManager,collect:damageCurveJson,status:()=>E0E1_LAST_ERROR,stop:damageCurveStop};})()`,
  {cfg,helper,manager,Controller,type,console:{log(){}},Map,WeakMap,Set,Date,Promise,setTimeout,clearTimeout,setInterval:()=>1,clearInterval(){},__e0e1RegisterRuntimeToggle(){}});
 api.setup();api.patch();
 const controller=new Controller();controller.start({swapped,isReplay:type===20});
 const signals=[controller.selfBattleWorld,controller.otherBattleWorld].map(w=>w.battleSignal);
 if(skip===true)controller.skipBattleLocalFastForward();else controller.run(swapped?[controller.otherBattleWorld,controller.selfBattleWorld]:[controller.selfBattleWorld,controller.otherBattleWorld],skip||0);
 const data=JSON.parse(JSON.stringify(api.collect()));assert.equal(api.status(),null);
 api.stop();
 assert.equal(helper.subLifeValue,originals.subLifeValue);assert.equal(helper.subLife,originals.subLife);
 assert.equal(Controller.prototype.updateScore,natives.updateScore);assert.equal(Controller.prototype.endFight,natives.endFight);assert.equal(Controller.prototype.skipBattle,natives.skipBattle);
 signals.forEach(signal=>assert.equal(signal.pvpLighteningStrike.list.length,0));
 return {data,controller};
}
function checkScores({data,controller}){
 const rows=new Map(data.pvp.samples.map(row=>[row.sec,row]));
 controller.settled.forEach(([sec,self,other,a,b])=>{const row=rows.get(sec);assert.ok(row,'第 '+sec+' 秒没有样本');
  assert.deepEqual([row.selfScore,row.otherScore,row.selfBoss,row.otherBoss],[self,other,a,b],'第 '+sec+' 秒与游戏结算一致');});
 assert.equal(data.pvp.final.selfScore,controller.selfScoreInfo.score);assert.equal(data.pvp.final.otherScore,controller.otherScoreInfo.score);
 assert.deepEqual([data.pvp.final.selfBoss,data.pvp.final.otherBoss],controller.endBoss);
 assert.equal(data.self.events.reduce((n,e)=>n+e.dmg,0),controller.selfBattleWorld.boss);
}
(async()=>{
 const friend=await battle({type:26,skip:true,startHp:[1000,1000]}),season=await battle({type:20,swapped:true,startHp:[1000,600]});
 // 左右互换时计分的一方先结束，最后一秒也要采到：打满 60 秒、分数到线各一场。
 const timeup=await battle({type:20,swapped:true}),line=await battle({type:20,swapped:true,winLine:900}),friendFull=await battle({type:26});
 assert.equal(timeup.data.pvp.samples.at(-1).sec,60);assert.equal(friend.data.pvp.samples.at(-1).sec,60);assert.equal(friendFull.data.pvp.samples.at(-1).sec,60);
 assert.ok(line.data.pvp.final.t<60);assert.equal(line.data.pvp.attrSeconds.at(-1).sec,line.data.pvp.final.t);
 for(const result of [friend,season,timeup,line,friendFull,await battle({type:20})])checkScores(result);
 // 1600（继承血量）→ 8/10/12/14%：对方 600 在第 55 秒前后按累计值扣血。
 assert.deepEqual(season.data.self.lightning.map(row=>[row.index,row.second,row.damage,row.actual,row.hpBefore,row.hpAfter]),
  [[0,10,128,128,1000,872],[1,25,160,160,872,712],[2,40,192,192,712,520],[3,55,224,224,520,296]]);
 assert.deepEqual(season.data.other.lightning.map(row=>[row.damage,row.actual,row.hpAfter]),[[128,128,472],[160,160,312],[192,192,120],[224,120,0]],'致死时记录实际扣血');
 assert.equal(season.data.pvp.final.otherHp,0);assert.deepEqual(season.data.pvp.startHp,{self:1000,other:600});assert.equal(season.data.self.lightning[0].energy,50);
 // 跳过快进在同一次同步调用里也能采全两边。
 assert.equal(friend.data.self.lightning.length,4);assert.equal(friend.data.other.lightning.length,4);assert.equal(friend.data.self.lightning[0].damage,160);
 const blocked=await battle({type:20,immune:true});assert.deepEqual(blocked.data.other.lightning.map(row=>row.actual),[0,0,0,0]);
 const cut=await battle({type:20,skip:20.5});assert.equal(cut.data.self.lightning.length,1);assert.equal(cut.controller.refused,true);
 assert.equal(cut.data.pvp.final.t,20.5);assert.equal(cut.data.pvp.final.selfBoss,cut.controller.selfBattleWorld.boss);
 const hit=season.data.self.hits[0];assert.equal(hit.finalFloor,1);assert.equal(hit.inputs.target[142],.67);assert.equal(hit.context.targetFrozen,true);
 if(process.argv.includes('--json'))process.stdout.write(JSON.stringify({friend:friend.data,season:season.data,cut:cut.data,timeup:timeup.data,line:line.data}));
 else console.log('PASS 天雷双方各四次、致死/免疫/快进；逐秒分数与游戏结算点一致（含左右互换的回放）；结束补采；钩子全部还原');
})().catch(error=>{console.error(error);process.exitCode=1;});
