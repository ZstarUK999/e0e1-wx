const assert=require('node:assert/strict'),vm=require('vm'),fs=require('fs');
const source=fs.readFileSync(require('path').join(__dirname,'../package/plugin_manager/auction_runtime.js'),'utf8');
async function setup(){
 let now=10000,tab=1,open=true,limited=false,opens=0;
 const timers=new Map(),buys=[];let seq=0;
 const item={id:501,cfgId:7,activeTime:11000,finalTime:20000,result:0,type:2};
 const legion={hasLegion:true,theaterAuctionList:[item],warAuctionList:[{...item,id:901,cfgId:8}],_isRealAuctionData:false,
  isServerAuctionLimitReached:()=>limited,updateAuctionList(){}};
 const mods={'base-module.ts':{ModuleLocalType:{LEGION:1,LEGIONBATTLE:2}},'module-manager.ts':{GET_MODULE:id=>id===1?legion:{getLegionWarAuctionStartTime:()=>[11000]}},
  'define-index.ts':{AuctionService:{getAuctionList:'warList',getTheaterAuctionList:'theaterList',finalPrice:'buy'}},
  'configs.ts':{TheaterConstantCfg:{config:{AuctionTime:[1,'20:00:00']}},LegionBattleCfg:{list:[{AuctionServerReward:[[8,2]]}]},AuctionCfg:{getById:id=>({name:'拍品'+id,finalPrize:99})}},'date-util.ts':{default:{get serverTime(){return now;}}},
  'service-manager.ts':{ServiceManager:{ins:{service:async(method,payload)=>{assert.equal(method,'buy');buys.push(payload);return {err:{error:'稍后重试'}};}}}},
  'ui-manager.ts':{OPEN_UI:()=>({waitAfterOpen:Promise.resolve().then(()=>{opens++;open=true;tab=0;})}),
   UIManager:{ins:{find:()=>open?{ui:{node:{isValid:true},_curSelect:tab,setCurSelect:n=>{tab=n;}}}:null}}},
  'ui-common-cfg.ts':{CommonUICfgId:{LegionAuctionUI:1}},'server-data.ts':{ROLE:{id:9,legion:{legionId:4}}}};
 const g={System:{import:async n=>mods[n.split('/').pop()]},setInterval:f=>{timers.set(++seq,f);return seq;},clearInterval:id=>timers.delete(id)};
 class GameDate extends Date { static now(){return now;} }
 const ctx={Date:GameDate};vm.createContext(ctx);vm.runInContext(source,ctx);
 const api=await ctx.createAuctionAssistant(g,'theater');
 const flush=async()=>{for(let n=0;n<15;n++)await Promise.resolve();};
 return {api,buys,item,legion,ctx,g,setTab:n=>tab=n,setLimited:x=>limited=x,close:()=>{open=false;},get opens(){return opens;},
  async at(t){now=t;for(const f of [...timers.values()])f();await flush();}};
}
(async()=>{
 let s=await setup();let status=s.api.status();
 assert.equal(status.rows.length,1);assert.equal(status.rows[0].id,501);assert.equal(status.rows[0].preview,false,'war preview flag does not apply to theater');
 s.api.arm(['7:0']);await s.at(10899);assert.equal(s.buys.length,0,'do not buy earlier than 100ms before activation');
 await s.at(10900);await s.at(10999);assert.equal(s.buys.length,1);await s.at(11000);await s.at(11100);await s.at(11200);
 assert.equal(s.buys.length,2);assert.ok(s.buys.every(x=>x.id===501 && x.cfgId===7));assert.equal(s.api.status().running,false);
 s=await setup();await s.at(12000);s.api.arm(['7:0']);await s.at(12001);assert.equal(s.buys.length,1,'support auctions already open');
 s=await setup();s.api.arm(['7:0']);s.setTab(0);await s.at(11000);assert.equal(s.buys.length,0);assert.equal(s.api.status().running,false);
 s=await setup();s.setLimited(true);assert.throws(()=>s.api.arm(['7:0']),/不可购买/);
 s=await setup();s.api.arm(['7:0']);s.setLimited(true);await s.at(11000);assert.equal(s.buys.length,0,'recheck monthly limit before purchase');
 s=await setup();s.api.arm(['7:0']);await s.at(16000);assert.equal(s.buys.length,0,'heartbeat timeout stops');
 s=await setup();await s.at(20000);assert.throws(()=>s.api.arm(['7:0']),/不可购买/);
 s=await setup();s.api.arm(['7:0']);s.api.stop();await s.at(11000);assert.equal(s.buys.length,0);
 s=await setup();await s.ctx.auctionCommand(s.g,'status',[],'theater');s.setTab(0);await s.ctx.auctionCommand(s.g,'status',[],'war');
 assert.notEqual(s.g.__e0e1FengduAuctionAssistant,s.g.__e0e1AuctionAssistant);
 assert.equal(s.g.__e0e1AuctionAssistant.status().rows[0].id,901,'war and theater lists remain separate');
 s=await setup();s.close();s.legion.theaterAuctionList=[];
 await s.at(Date.parse('2026-12-07T11:58:59Z'));
 assert.equal(s.api.status().nextOpen,Date.parse('2026-12-07T12:00:00Z'),'weekly schedule is available before the theater tab opens');
 s.legion.warAuctionList=[];
 const war=await s.ctx.auctionCommand(s.g,'status',[],'war');
 assert.equal(war.rows.length,0);
 assert.equal(Array.from(war.catalog,row=>row.key).join(','),'8:0,8:1','config rewards seed the war catalog outside the tab');
 assert.equal((await s.ctx.auctionCommand(s.g,'prepare',[],'theater')).visible,true);
 assert.equal((await s.ctx.auctionCommand(s.g,'prepare',[],'war')).visible,true);
 assert.equal(s.opens,1,'reuse the open auction UI when switching tabs');
 assert.deepEqual(s.buys,[],'preparation never requests a purchase');
 console.log('PASS theater real IDs, server activation, 100ms x2, open auctions, tab switching, limits, expiry, heartbeat, stop and separate residents');
})().catch(e=>{console.error(e);process.exitCode=1;});
