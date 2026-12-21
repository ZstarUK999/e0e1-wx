// 酆都拍卖上架前预约：目录计划、开拍前1分钟进场、结算段位/魂魄查询、按真实开拍时间购买。
const assert=require('node:assert/strict'),vm=require('vm'),fs=require('fs');
const source=fs.readFileSync(require('path').join(__dirname,'../package/plugin_manager/auction_runtime.js'),'utf8');
const T0=Date.parse('2026-12-07T12:00:00Z');// 周一 20:00 北京时间
async function setup(){
  let now=T0-600000,tab=0,open=false,opens=0,seq=0;
  const timers=new Map(),buys=[],calls=[];
  const stale={id:1,cfgId:7,activeTime:T0-7*86400000,finalTime:T0-7*86400000+7200000,result:0,type:2};
  const legion={hasLegion:true,theaterAuctionList:[stale],warAuctionList:[],isServerAuctionLimitReached:()=>false,updateAuctionList(){}};
  const theater={battleField:{level:0},myBfId:77,getMyLegionField:()=>null};
  const mods={'base-module.ts':{ModuleLocalType:{LEGION:1,LEGIONBATTLE:2,LEGION_THEATER:3}},
    'module-manager.ts':{GET_MODULE:id=>id===1?legion:id===3?theater:{}},
    'define-index.ts':{AuctionService:{getTheaterAuctionList:'theaterList',finalPrice:'buy'},
      BattlefieldService:{getSimpleInfo:'simple',getBattlefieldLegionRank:'rank'},EMBattlefieldRankType:{week:2}},
    'configs.ts':{TheaterConstantCfg:{config:{AuctionTime:['1','20:00:00']}},
      TheaterCfg:{list:[{id:1,name:'初级战场',auctionReward:1,theaterAuction:[3001]},{id:2,name:'进阶战场',auctionReward:2,theaterAuction:[3001,3002]}]},
      TheaterAuctionCfg:{list:[{group:2,num:20000,auctionId:[7]},{group:2,num:10000,auctionId:[7,4006]},{group:1,num:10000,auctionId:[4004]}]},
      AuctionCfg:{getById:id=>({name:'拍品'+id,finalPrize:99})}},
    'date-util.ts':{default:{get serverTime(){return now;}}},
    'service-manager.ts':{ServiceManager:{ins:{service:async(method,payload)=>{
      calls.push(method);
      if(method==='simple'){assert.equal(payload.bfId,77);return {resp:{auctionPoints:25000}};}
      if(method==='rank'){assert.equal(payload.bfId,77);assert.equal(payload.type,2);return {resp:{level:2}};}
      if(method==='buy'){buys.push({...payload,at:now});return {err:{error:'稍后重试'}};}
      throw Error('unexpected '+method);}}}},
    'ui-manager.ts':{OPEN_UI:()=>({waitAfterOpen:Promise.resolve().then(()=>{opens++;open=true;tab=0;})}),
      UIManager:{ins:{find:()=>open?{ui:{node:{isValid:true},_curSelect:tab,setCurSelect:n=>{tab=n;}}}:null}}},
    'ui-common-cfg.ts':{CommonUICfgId:{LegionAuctionUI:1}},'server-data.ts':{ROLE:{id:9,legion:{legionId:4}}}};
  const g={System:{import:async n=>mods[n.split('/').pop()]},setInterval:f=>{timers.set(++seq,f);return seq;},clearInterval:id=>timers.delete(id)};
  class GameDate extends Date { static now(){return now;} }
  const ctx={Date:GameDate};vm.createContext(ctx);vm.runInContext(source,ctx);
  const api=await ctx.createAuctionAssistant(g,'theater');
  const flush=async()=>{for(let n=0;n<60;n++)await Promise.resolve();};
  return {api,buys,calls,legion,theater,get opens(){return opens;},
    // 像面板轮询一样每4秒刷新心跳，逐步推进到目标时间。
    async at(t){while(now<t){now=Math.min(t,now+4000);api.status();for(const f of [...timers.values()])f();await flush();}}};
}
(async()=>{
  let s=await setup();
  let plan=s.api.status().plan;
  assert.deepEqual(JSON.parse(JSON.stringify(plan.levels)),[
    {id:1,name:'初级战场',lots:[3001],tiers:[{num:10000,lots:[4004]}]},
    {id:2,name:'进阶战场',lots:[3001,3002],tiers:[{num:10000,lots:[7,4006]},{num:20000,lots:[7]}]}]);
  assert.equal(plan.items[7].name,'拍品7');assert.equal(plan.items[7].price,99);
  assert.equal(plan.myLevel,0);assert.equal(plan.myPoints,null,'settled data is unknown until queried');
  assert.deepEqual(s.calls,[],'status polling sends no request');

  s.api.arm([{key:'7:1',name:'拍品7',price:99}]);
  assert.equal(s.api.status().waiting,true);
  await s.at(T0-120000);assert.equal(s.opens,0,'reservation does not hold the auction UI before the last minute');
  await s.at(T0-60000);assert.equal(s.opens,1,'enter the theater tab one minute before opening');
  plan=s.api.status().plan;assert.equal(plan.myLevel,2);assert.equal(plan.myPoints,25000,'settled level and points queried on entry');
  assert.equal(s.api.status().running,true);

  // 进场后游戏刷新出本场列表；上一场已结束的缓存不会被绑定。
  await s.at(T0-100);assert.equal(s.buys.length,0);
  s.legion.theaterAuctionList=[{id:601,cfgId:7,activeTime:T0+3000,finalTime:T0+7200000,result:0},{id:602,cfgId:7,activeTime:T0+3000,finalTime:T0+7200000,result:0}];
  await s.at(T0);assert.equal(s.buys.length,0,'bound job waits for the lot real activeTime');
  await s.at(T0+2900);assert.equal(s.buys.length,1);assert.equal(s.buys[0].id,602,'catalog ordinal matches the second lot of the same cfgId');
  await s.at(T0+3000);assert.equal(s.buys.length,2);assert.equal(s.api.status().running,false);

  // 战场进行中直接读本地战场数据，不再查询。
  s=await setup();s.theater.battleField.level=1;s.theater.getMyLegionField=()=>({auctionPoints:12345.6});
  plan=s.api.status().plan;assert.equal(plan.myLevel,1);assert.equal(plan.myPoints,12345);
  await s.api.prepare();assert.deepEqual(s.calls,[],'live battlefield data needs no request');
  console.log('PASS theater plan, cumulative tiers data, last-minute entry, settled query, stale list ignored, real activeTime and ordinal binding');
})().catch(e=>{console.error(e);process.exitCode=1;});
