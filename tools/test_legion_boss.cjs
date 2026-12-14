// 跨服战场 Boss：只整理被动截获的游戏回包，插件自己不发请求。
const fs=require('fs'),vm=require('vm'),assert=require('assert');
const context={};vm.createContext(context);
vm.runInContext(fs.readFileSync(__dirname+'/../package/plugin_manager/legion_boss_runtime.js','utf8'),context);
function fixture(){
  const role={id:10};
  const roster={id:42,name:'本阴司',memberNum:2,members:{10:{name:'同名',job:1},11:{name:'同名',job:9}}};
  const module={legionId:42,legionInfo:{sentinel:true}};
  const theater={myBfId:'bf-current',getRoleInfo:()=>null};
  const store={version:'test',seq:0,replies:new Map(),kinds:{}};
  const capture=(cmd,params,data,account='10:42')=>{
    const entry={seq:++store.seq,cmd,params,data,account,at:0};
    const key=cmd+'|'+JSON.stringify(params);store.replies.delete(key);store.replies.set(key,entry);};
  const rankPage=(size,start,end)=>({rankList:Array.from({length:size},(_,i)=>({roleId:1000+i,info:{name:'外服'},rank:i+1,score:1000-i})).slice(start-1,end),me:{rank:0,score:0}});
  const forbidden=()=>{throw Error('插件不应主动请求');};
  const imports={'module-manager.ts':{GET_MODULE:type=>type===1?module:theater},
    'base-module.ts':{ModuleLocalType:{LEGION:1,LEGION_THEATER:2}},
    'define-index.ts':{LegionService:{getBattlefieldInfo:forbidden},BattlefieldService:new Proxy({},{get:()=>forbidden})},
    'server-data.ts':{ROLE:role},
    'configs.ts':{TheaterMonsterCfg:{getById:id=>({type:id===8?8:id===9?9:1}),list:[]},TheaterMonsterType:{EIGHT:8,NINE:9}}};
  const g={__e0e1Passive:store,System:{import:async uri=>{const name=uri.split('/').pop();assert(imports[name],'unexpected module '+name);return imports[name];}}};
  return {g,store,capture,rankPage,module,theater,role,roster,imports};
}
(async()=>{
  let f=fixture();
  // 没开过任何界面：明确提示去游戏里打开，不伪造数据。
  await assert.rejects(()=>context.readLegionCrossBoss(f.g),/成员列表/);
  delete f.g.__e0e1Passive;await assert.rejects(()=>context.readLegionCrossBoss(f.g),/被动截获尚未就绪/);
  f=fixture();f.theater.myBfId=undefined;await assert.rejects(()=>context.readLegionCrossBoss(f.g),/跨服战场界面/);
  // 只有成员列表：排名、贡献、日志都留空并说明。
  f=fixture();f.capture('legion_getlegioninfo',{legionId:42},{legion:f.roster});
  let out=await context.readLegionCrossBoss(f.g);
  assert.equal(out.members.length,2);assert.equal(out.ranks.length,0);assert.equal(out.stop,'unavailable');
  assert.equal(out.passive,true);assert.equal(out.logTotal,null);
  assert(out.notes.some(n=>/伤害排名/.test(n)) && out.notes.some(n=>/贡献排名/.test(n)) && out.notes.some(n=>/战场日志/.test(n)));
  assert.equal(f.module.legionInfo.sentinel,true,'不改写游戏内存');
  // 游戏内存里有完整成员时直接用。
  f=fixture();f.module.legionInfo=f.roster;out=await context.readLegionCrossBoss(f.g);assert.equal(out.members.length,2);
  f.roster.memberNum=3;await assert.rejects(()=>context.readLegionCrossBoss(f.g),/不完整/);
  // 玩家在游戏里翻了排名前两页（1-100、101-200），共 123 人。
  f=fixture();f.module.legionInfo=f.roster;
  f.capture('legion_getbattlefieldinfo',{legionId:42},{info:{bfId:'bf-current',bossDmgMax:5}});
  f.capture('battlefield_getbattlefieldrolebossdmgrank',{bfId:'bf-current',start:1,end:100},f.rankPage(123,1,100));
  f.capture('battlefield_getbattlefieldrolebossdmgrank',{bfId:'bf-current',start:101,end:200},f.rankPage(123,101,200));
  f.capture('battlefield_getbattlefieldrolebossdmgrank',{bfId:'bf-other',start:1,end:100},f.rankPage(5,1,100));
  out=await context.readLegionCrossBoss(f.g);
  assert.equal(out.ranks.length,123);assert.equal(out.stop,'end');assert.equal(out.me.id,'10');
  assert.equal(out.bfId,'bf-current');assert.equal(out.selfDamage,5);
  // 只翻了第一页：排名只含前 100，并说明。
  f=fixture();f.module.legionInfo=f.roster;
  f.capture('battlefield_getbattlefieldrolebossdmgrank',{bfId:'bf-current',start:1,end:100},f.rankPage(500,1,100));
  out=await context.readLegionCrossBoss(f.g);
  assert.equal(out.ranks.length,100);assert.equal(out.stop,'limit');assert(out.notes.some(n=>/前 100 名/.test(n)));
  assert.equal(out.selfDamage,null,'没打开过战场信息时不伪造伤害');
  // 跳着看的分页只用从第 1 名起连续的部分。
  f=fixture();f.module.legionInfo=f.roster;
  f.capture('battlefield_getbattlefieldrolebossdmgrank',{bfId:'bf-current',start:101,end:200},f.rankPage(500,101,200));
  out=await context.readLegionCrossBoss(f.g);assert.equal(out.ranks.length,0);assert(out.notes.some(n=>/连续/.test(n)));
  // 其他账号截获的数据不用。
  f=fixture();f.module.legionInfo=f.roster;
  f.capture('battlefield_getbattlefieldrolebossdmgrank',{bfId:'bf-current',start:1,end:100},f.rankPage(10,1,100),'99:42');
  out=await context.readLegionCrossBoss(f.g);assert.equal(out.ranks.length,0);
  f=fixture();f.module.legionId=0;await assert.rejects(()=>context.readLegionCrossBoss(f.g),/未加入/);
  // 贡献与日志：翻过两页日志（1-100、101-200）即完整。
  f=fixture();f.module.legionInfo=f.roster;
  f.capture('battlefield_getbattlefieldrolerank',{bfId:'bf-current'},{rankList:[{roleId:10,rank:1,score:500}]});
  const all=Array.from({length:123},(_,i)=>({roleId:10,monsterId:i===0?8:1,roundId:i%2?3:1,
    targetRoleId:20,targetLegionId:99,isWin:false,wave:2,point:4,timeAt:i}));
  f.capture('battlefield_getlegionbattlelog',{bfId:'bf-current',start:1,end:100},{logList:all.slice(0,100),totalCount:123});
  out=await context.readLegionCrossBoss(f.g);
  assert.equal(out.logComplete,false);assert.equal(out.logs.length,100);assert(out.notes.some(n=>/100\/123/.test(n)));
  f.capture('battlefield_getlegionbattlelog',{bfId:'bf-current',start:101,end:200},{logList:all.slice(100),totalCount:123});
  out=await context.readLegionCrossBoss(f.g);
  assert.equal(out.logComplete,true);assert.equal(out.logs.length,123);
  assert.equal(out.logs[0].kind,'player');assert.equal(out.logs[1].kind,'monster');assert.equal(out.contributions[0].score,500);
  // 总数变了（新日志插入）时旧页不拼。
  f.capture('battlefield_getlegionbattlelog',{bfId:'bf-current',start:1,end:100},{logList:all.slice(0,100),totalCount:124});
  out=await context.readLegionCrossBoss(f.g);assert.equal(out.logTotal,124);assert.equal(out.logs.length,100);assert.equal(out.logComplete,false);
  // Boss 阶段与奖励预估仍来自游戏内存和配置。
  f.theater.isBossStage=()=>true;
  f.theater.getBattleField=()=>({level:1,roles:new Map([[11,{bossDmgMax:44,bossBattleCnt:1}]])});
  Object.assign(f.imports['configs.ts'],{TheaterCfg:{getById:()=>({monster:1})},
    TheaterMonsterCfg:{getById:id=>({type:id===8?8:1}),list:[{group:1,type:9,stageId:101}]},
    FinalDayCfg:{getById:()=>({rankReward:14})},RankRewardCfg:{list:[{group:14,num:[1,1],reward:[{item:10035,num:15000}]}]}});
  out=await context.readLegionCrossBoss(f.g);assert.equal(out.bossOngoing,true);
  assert.equal(out.bossRewardRules[0].points,15000);assert.equal(out.memberBoss['11'].count,1);
  f.theater.getRoleInfo=(bfId,id)=>{assert.equal(bfId,'bf-current');assert.equal(id,10);return {id:10,bossDmgMax:0};};
  out=await context.readLegionCrossBoss(f.g);assert.equal(out.selfDamage,0);
  // 胜负缺失的日志。
  f=fixture();f.module.legionInfo=f.roster;
  const battles=[{roleId:10,monsterId:1,roundId:1,isWin:false},{roleId:11,monsterId:8,roundId:3,isWin:true},{roleId:11,monsterId:1,roundId:3}];
  f.capture('battlefield_getlegionbattlelog',{bfId:'bf-current',start:1,end:100},{logList:battles,totalCount:3});
  out=await context.readLegionCrossBoss(f.g);
  assert.equal(out.logComplete,true);assert.equal(out.logResultsComplete,false);assert.equal(out.logs[2].isWin,null);
  console.log('PASS passive boss ranks, contributions, logs, own roster, partial pages, account filter and no plugin requests');
})().catch(e=>{console.error(e);process.exitCode=1;});
