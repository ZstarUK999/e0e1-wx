// 离线验证自动推关接入：读数、起控落点、真身识别、消寒图跟控、开关。用假战场，不连游戏。
const fs=require('node:fs'),vm=require('node:vm'),assert=require('node:assert/strict');
let time=1000;
const files=['pve_hand','pve_strategy','pve_ui','stage_strategy','stage_reader','stage_log','gate_runtime','battle_assist_runtime'];
const code='const module=undefined;\n'+files.map(n=>fs.readFileSync('package/plugin_manager/'+n+'.js','utf8')).join('\n');
const quiet={warn(...a){assert.fail(a.join(' '))},error(...a){assert.fail(a.map(String).join(' '))},info(){}};
const sandbox={Date:{now:()=>time},console:quiet,setInterval:()=>1,clearInterval(){}};
const {make,assist}=vm.runInNewContext(code+';({make:createGateRuntime,assist:createBattleAssistRuntime})',sandbox);

const COST={111300:[10,0,30,0],110600:[0,40,0,0],111800:[20,20,0,0],111700:[10,0,20,10],111100:[10,10,10,10]};
const TAG={FROZEN:1,STUN:2,SUPER_ARMOR:7,IMMUNE_STUN:12,IMMUNE_FROZEN:15,SP_STUN:17,SUPER_ARMOR_PLUS:23,STRONG_STUN:24};
function monster(id,x,{frozen=0,tags=[]}={}){
  const cfg={2003:{name:'精英·提灯人',type:1,high:[0,0]},2006:{name:'鬼将·狱火马',type:1,high:[0,0]},2004:{name:'飞尸',type:1,high:[140,180]},3001:{name:'守坟将军',type:2,high:[0,0]}}[id];
  return {uuid:id,transform:{position:{x,y:0}},compMonster:{config:{id,...cfg}},compAttributes:new Map([[301,0.2],[302,0.2]]),
    compBuffTags:{isFrozen:frozen>0,isStun:false,hasSuperArmor:tags.includes(7),has:t=>tags.includes(t)},
    compBuffAssistant:{buffs:frozen?[{cfg:{tag:1},time:1,endCond:[{time:1+frozen}]}]:[]},
    compSkillAssistant:{allSkills:new Map(),typeSkills:new Map()}};
}
const summon=(summonId,skillId,x,{end,active}={})=>({instanceId:summonId,transform:{position:{x,y:0}},compSummon:{summonId,skillId,survivalTime:0},
  compSkillAssistant:{allSkills:new Map(end?[[111388,end]]:[]),typeSkills:new Map(active?[[3,[active]]]:[])}});

function setup(books,{type=1,enemies=[],canUse=()=>true}={}){
  const casts=[], logs=[], ctx={pickupMonsters:enemies,pickupSummons:[]};
  const logic={cardCountForLimit:0,cardMaxCount:10,curCardCountDown:5,cardCountDownFixed:7,
    specialCardList:books.map(cardId=>({cardId,cd:0,cardLevel:8})),cardScore:new Map([[1,99],[2,99],[3,99],[4,99]]),cardList:[],
    getModifiedSpecialCardCost:id=>new Map((COST[id]||[0,0,0,0]).map((n,i)=>[i+1,n])),canUseSpecialCard:(id,skill,end)=>canUse(id,end)};
  const signal=()=>({on(){},off(){},dispatch(){}});
  const world={options:{battleData:{type,toJSON:()=>null},stageConfig:{id:5,phase:[1]}},battleState:{curState:1},battleTime:{battleTime:0,timeScale:1},
    statistics:{get:(k,d)=>d},getHeroByHeroIndex:()=>({compAttributes:new Map()}),getFightHero:()=>null,getLayerRoot:()=>({}),getPetByHeroIndex:()=>null,
    sceneEntity:{getComponent:()=>ctx}};
  const b={world,heroIndex:0,logic};
  world.battleSignal={playerAutoUseCard:signal(),battleResultSignal:signal(),cardAddSync:signal(),battleUseSkill:signal(),
    useSkill:{emit(hi,skill,start,end,manual,id,uid){casts.push([id,end.x]);world.onCast?world.onCast(id,uid):api.confirm(b,id,uid);}}};
  const comp={cardLogic:logic,cardList:[],specialCardList:books.map(cardId=>({cardId,blockTime:0}))};
  const g={UIManager:{ins:{viewParams:{battle:{showing:true,ui:{battleWorld:world,view:{cardComp:comp}}}},dialog:{children:[]}}},
    console:{info:(tag,text)=>logs.push(JSON.parse(text))}};
  const cc={Vec2:class{constructor(x,y){this.x=x;this.y=y}}};
  const table=rows=>({getById:id=>rows[id]});
  const modules={consts:{BattleConst:{HERO_INIT_POS:{clone:()=>({})}}},vector:{Vector2:cc.Vec2},context:{CompBattleContext:1},
    helper:{getMergeTargetId:()=>0,getBattleDefaultMonsterPos:()=>1035,getEvolutionSkillId:id=>id,battleSkillViewIndicatorFixBattlePos:p=>p},
    types:{CardItemState:{Common:1}},
    cfg:{SkillType:{ENERGY:5,ACTIVE:3},BuffTag:TAG,BattleAttributeKey:{RESIST_ICE:301,RESIST_VERTIGO:302,ENHANCE_VERTIGO:304,ENHANCE_ICE:305},
      SkillBookCfg:{getById:()=>({type:2,quality:4,elementalType:1})},SkillCfg:{getById:id=>({bookId:id})},
      StagePhaseCfg:table({1:{waves:[11,12,13]}}),StageRoundCfg:table({11:{group:1,enemyId:[2003]},12:{group:2,enemyId:[2006]},13:{group:0,enemyId:[2023]}}),
      MonsterCfg:table({2003:{type:1,name:'精英·提灯人'},2006:{type:1,name:'鬼将·狱火马'},2023:{type:1,name:'鬼将·牛头将军'}})}};
  const api=make(g,modules,cc);
  const tick=(dt=1)=>{world.battleTime.battleTime+=dt;time+=200;api.tick(b);};
  return {casts,logs,logic,world,b,ctx,api,tick,modules,cc,g};
}

// 第一个遣将阵先放在门口，提灯人随后起控；读得到整关精英。
{
  const t=setup([111300,110600,111100],{enemies:[monster(2003,905)]});
  t.tick();
  assert.deepEqual(t.casts[0],[111300,850]);
  t.logic.specialCardList[0].cd=30;t.tick();
  assert.deepEqual(t.casts[1],[110600,905]);
  const sample=t.logs.find(x=>x.stage==='gate-sample');
  assert.deepEqual(sample.push.elites,['精英·提灯人','鬼将·狱火马']);
}
// 有牛头将军的关：连续放满 4 个黄天令才轮到遣将阵，两者同一个落点。
{
  const t=setup([111300,111700]);
  t.modules.cfg.StageRoundCfg=({getById:()=>({group:1,enemyId:[2023]})});
  t.logic.cardScore.set(3,45);
  for(const at of [0,30,60,90]){
    t.world.battleTime.battleTime=at;t.logic.specialCardList[1].cd=0;t.tick();
    t.logic.specialCardList[1].cd=29;t.tick();
  }
  assert.deepEqual(t.casts.slice(0,4),Array(4).fill([111700,905]));
  assert.deepEqual(t.casts[4],[111300,850]);
}
// 带风煞阵时，遣将阵、风煞阵、黄天令都放门口，黄天令中心落在真身范围内。
{
  const t=setup([111300,111200,111700]);
  for(let i=0;i<4;i++){t.tick();for(const c of t.logic.specialCardList)if(c.cardId===t.casts.at(-1)[0])c.cd=30;}
  assert.deepEqual(t.casts.slice(0,2),[[111300,850],[111200,905]]);
  for(const c of t.logic.specialCardList)c.cd=c.cardId===111700?0:30;
  t.b.gate.stage.decoyCasts.push(9,17);t.b.gate.stage.galeCasts.push(9,13);
  t.ctx.pickupMonsters=[monster(2003,905,{frozen:4})];t.tick();
  assert.deepEqual(t.casts.at(-1),[111700,905]);
}
// 目标还冻着：不重复起控，消寒图铺到它脚下；脚下已有画卷就不再铺。
{
  const t=setup([110600,111800],{enemies:[monster(2003,905,{frozen:4})]});
  t.tick();
  assert.deepEqual(t.casts,[[111800,905]]);
  t.ctx.pickupSummons=[summon(1,111800,905,{active:{cd:30,cdTimer:1}})];t.tick();
  assert.equal(t.casts.length,1);
}
// 真身在场（按召唤物 id 认）时狱火马放过来撞；真身快消失就控。首领始终要控。
{
  const t=setup([110600],{enemies:[monster(2006,905)]});
  t.ctx.pickupSummons=[summon(111343,1,500,{end:{cd:8,cdTimer:2}})];
  t.tick();assert.deepEqual(t.casts,[]);
  t.ctx.pickupSummons=[summon(111343,1,500,{end:{cd:8,cdTimer:7.99}})];
  t.tick();assert.equal(t.casts.length,1);
  t.ctx.pickupSummons=[summon(1113964,1,500)];t.ctx.pickupMonsters=[monster(3001,700)];
  t.tick(2);assert.deepEqual(t.casts.at(-1),[110600,775]);
}
// 免疫冰冻、霸体不浪费青女；已放下的青女马上能接上时不重复放。
{
  for(const tags of [[15],[7]]){
    const t=setup([110600],{enemies:[monster(2003,905,{tags})]});t.tick();assert.deepEqual(t.casts,[]);
  }
  const t=setup([110600],{enemies:[monster(2003,905,{frozen:1})]});
  t.ctx.pickupSummons=[summon(9,110600,905,{active:{cd:18,cdTimer:17}})];
  t.tick();assert.deepEqual(t.casts,[]);
  t.ctx.pickupSummons=[summon(9,110600,905,{active:{cd:18,cdTimer:9}})];
  t.tick();assert.equal(t.casts.length,1);
}
// 没带风煞阵时万尸瀑也固定放门口，不跟怪。
{
  const t=setup([111500],{enemies:[monster(2003,905)]});t.tick();assert.deepEqual(t.casts,[[111500,880]]);
}
// 第二个万尸瀑按场上第一个的倒计时对准。
{
  const t=setup([111500]);
  t.tick();assert.equal(t.casts.length,1);
  const at=t.world.battleTime.battleTime;
  for(const dt of [5,8,9,9.98,10.5]){
    // 真实延迟 1.4 秒：现场量出来，正好在放下后 10 秒放第二个。
    t.world.battleTime.battleTime=at+dt;time+=200;
    t.ctx.pickupSummons=[summon(9,111500,880,{active:{cd:20,cdTimer:dt-1.4}})];t.api.tick(t.b);
    assert.equal(t.casts.length,dt<9.98?1:2,'放下后 '+dt+' 秒');
  }
}
// 刚放出、还没命中时不对同一只怪再补一本；命中落空（被抵抗）后才补。没控成功的 Buff 不算剩余时间。
{
  const t=setup([110600,111400],{enemies:[monster(2003,905)]});
  t.tick(0.2);t.tick(0.2);t.tick(0.2);assert.equal(t.casts.length,1);
  t.tick(1.5);assert.equal(t.casts.length,2);
  const f=setup([110600],{enemies:[monster(2003,905)]});
  f.ctx.pickupSummons=[summon(9,110600,905,{active:{cd:18,cdTimer:0.4}})];
  f.tick();assert.deepEqual(f.casts,[]);
  const m=monster(2003,905,{frozen:4});m.compBuffAssistant.buffs[0].tagSetSuccess=false;
  const r=setup([110600],{enemies:[m]});r.tick();assert.equal(r.casts.length,1);
}
// 目标脚下不合法时退回出怪口落点。
{
  const t=setup([110600],{enemies:[monster(2003,905)],canUse:(id,end)=>end.x>950});
  t.tick();assert.deepEqual(t.casts,[[110600,990]]);
}
// 复盘记录：开局、施放理由、断控、漏怪、掉血、阵亡方式、结算都在；读数出错只停记录，不停出牌。
{
  const t=setup([111300,110600]), handlers={};
  for(const key of ['$dead','$killBySkill','battleResultSignal'])t.world.battleSignal[key]={on(f,o){handlers[key]=(...a)=>f.apply(o,a);},off(){}};
  const life={current:100,max:100}, own={};
  const hero={compAttributes:new Map([[1,500]]),compLife:life,compCharacterSignal:Object.fromEntries(['$charHpChange','$SkillDamageBear'].map(k=>[k,{on(f,o){own[k]=(...a)=>f.apply(o,a);},off(){delete own[k];}}]))};
  t.world.getHeroByHeroIndex=()=>hero;t.modules.cfg.BattleAttributeKey.ATK_V=1;
  t.world.statistics.get=(k,d)=>({SpecialCardDamage110600:300,TotalDamage:1000,PetDamage:200})[k]??d;
  t.world.options.stageConfig={id:10105,stageName:'第5章',phase:[1]};
  const lamp=monster(2003,905), horse=monster(2006,300), imp=monster(2006,60);
  imp.uuid=77;imp.compMonster.config={type:0,name:'小鬼'};
  t.ctx.pickupMonsters=[lamp,horse,imp];
  for(let i=0;i<3;i++)t.tick();
  own.$charHpChange(-4,96,100);own.$charHpChange(-6,90,100);own.$SkillDamageBear(10006,6,null,false);
  life.current=90;horse.transform.position.x=250;t.tick();
  lamp.compBuffTags.isFrozen=true;lamp.compBuffAssistant.buffs=[{cfg:{tag:1},time:1,endCond:[{time:4}]}];t.tick();
  handlers.$dead(imp,imp,2);handlers.$dead(lamp,lamp,1);handlers.$killBySkill(null,null,111100,null,null,lamp);
  t.ctx.pickupMonsters=[horse];t.tick();t.tick();
  // 最后一击：小鬼撞死主角后立即销毁，结算紧跟着到，中间没有轮询。
  const last={...imp,uuid:78,compMonster:{config:{type:0,name:'小鬼'}}};handlers.$dead(last,last,2);last.compMonster=undefined;last.uuid='';
  life.current=0;handlers.battleResultSignal(t.world,{isWin:false});
  t.api.close(t.b,'解绑');
  const rows=t.g.__e0e1StageLog.items, of=e=>rows.filter(r=>r.e===e);
  assert.equal(of('broken').length,0,JSON.stringify(of('broken')));
  assert.equal(of('open')[0].name,'第5章');
  assert.ok(rows.every((r,i)=>/^\d+-10105$/.test(r.m) && (!i || r.seq>rows[i-1].seq)));
  assert.equal(of('cast')[0].why,'第一个遣将阵');
  assert.equal(of('spawn').length,2);
  assert.ok(of('free').some(r=>r.name==='精英·提灯人' && r.books.length===2));
  assert.equal(of('held')[0].by,'冰冻');
  assert.deepEqual([of('leak')[0].name,of('leak')[0].x],['鬼将·狱火马',250]);
  assert.deepEqual([...of('hurt').map(r=>r.loss)],[10,90]);
  assert.deepEqual([of('dead')[0].how,of('dead')[0].skill],['打死',111100]);
  assert.deepEqual({...of('hurt')[0].from},{自损或其他:4,怪物10006:6});
  assert.deepEqual([of('end')[0].damage[110600],of('end')[0].damage.总,of('state')[0].damage.鬼仆],[300,1000,200]);
  assert.equal(of('deck')[0].attrs.ATK_V,500);assert.deepEqual(Object.keys(own),[],'解绑时撤掉主角监听');
  assert.equal(of('end')[0].forecast.length,4);assert.equal(of('end')[0].draws,0);
  assert.equal(of('end').length,1);
  assert.deepEqual([of('end')[0].win,of('end')[0].hp,of('end')[0].smallHits['小鬼'],of('end')[0].alive[0][0]],[false,0,2,'鬼将·狱火马']);
  assert.ok(of('state').length>=1);
  if(process.env.STAGE_LOG_OUT)fs.writeFileSync(process.env.STAGE_LOG_OUT,JSON.stringify(rows));
  // 出牌前的手牌和符能要记下，复盘才看得出为什么打这张。
  const h=setup([]), book=h.modules.cfg.SkillBookCfg.getById;
  h.modules.cfg.SkillBookCfg.getById=id=>id<100000?{type:1,quality:Math.floor(id/1000)%10,elementalType:Math.floor(id/10000)-1}:book(id);
  h.logic.cardCountForLimit=10;h.logic.curCardCountDown=0.1;
  h.g.UIManager.ins.viewParams.battle.ui.view.cardComp.cardList=[22100,31100].map((cardId,i)=>({skillId:cardId,cardData:{uid:i+1,cardId,cardState:1}}));
  h.logic.cardList=[22100,31100].map((cardId,i)=>({uid:i+1,cardId}));
  h.tick();
  const played=h.g.__e0e1StageLog.items.find(r=>r.e==='card');
  assert.deepEqual([played.id,[...played.cards],[...played.energy]],[22100,[22100,31100],[99,99,99,99]]);
  const q=setup([110600]);let order=[];
  q.world.battleSignal.battleQuitSignal={on(f,o,first){order.push(first);q.quit=()=>f.call(o);},off(){}};
  q.tick();q.quit();q.api.close(q.b,'解绑');
  assert.deepEqual(order,[1]);assert.equal(q.g.__e0e1StageLog.items.at(-1).quit,true);
  const bad=setup([110600],{enemies:[monster(2003,905)]});
  bad.world.getHeroByHeroIndex=()=>({compAttributes:new Map(),get compLife(){throw Error('x');}});
  bad.tick();bad.tick();assert.equal(bad.casts.length>0,true);
  assert.equal(bad.g.__e0e1StageLog.items.filter(r=>r.e==='broken').length,1);
}
// 开关：默认关闭；只开推关时接管主线，不接管鬼门关；关掉立即停手。
(async()=>{
  const run=async(type,config)=>{
    const t=setup([110600],{type,enemies:[monster(2003,905)]});
    const {modules}=t;
    const system={onTick(){},...t.logic};system.specialCardList=t.logic.specialCardList;system.useSpecialCardNum=0;
    const comp=Object.values(t.g.UIManager.ins.viewParams)[0]?.ui.view.cardComp;comp.cardLogic=system;
    t.world.systemManager={getSystem:()=>system};
    const imports={'battle-manager.ts':{BattleManager:{ins:{getBattles:()=>[t.world]}}},'system-card-logic.ts':{SystemCardLogic:1},
      'configs.ts':modules.cfg,'battle-helper.ts':{battleHelper:{...modules.helper,isFrameSyncType:()=>false,isServerResultPvpType:()=>false}},
      'types-battle.ts':{...modules.types,BattleState:{Running:1}},'vector2.ts':modules.vector,'battle-const.ts':modules.consts,
      'comp-battle-context.ts':modules.context,'boos-line-cut.ts':{},'comp-hero.ts':{},cc:t.cc};
    t.g.System={import:async n=>imports[n.split('/').pop()]??{}};
    t.world.onCast=()=>{};
    const api=assist(t.g,false);
    await api.configure({enabled:true,books:{},...config});
    const step=()=>{t.world.battleTime.battleTime+=1;time+=200;system.onTick(.1);};
    step();
    return {t,api,step};
  };
  assert.equal((await run(1,{})).t.casts.length,0,'默认不接管');
  assert.equal((await run(1,{gate_auto:true})).t.casts.length,0,'自动堵门不管主线');
  assert.equal((await run(6,{stage_auto:true})).t.casts.length,0,'自动推关不管鬼门关');
  const on=await run(1,{stage_auto:true});
  assert.equal(on.t.casts.length,1);
  await on.api.configure({enabled:true,books:{},stage_auto:false});
  on.step();on.step();
  assert.equal(on.t.casts.length,1,'关掉开关立即停手');
  console.log('通过：推关读数、落点、真身识别、消寒图跟控、接力判断、开关');
})().catch(e=>{console.error(e);process.exit(1);});
