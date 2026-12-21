// 砍一刀盘点：只分析被动钩子截获的回包；钩子只认砍一刀页开着时收到的回包，插件不发请求、不读游戏模型。
const fs=require('node:fs'),vm=require('node:vm'),assert=require('node:assert/strict');
const context={Map,Set,Date,Promise,JSON,Object,Array,Number,String,Error};vm.createContext(context);
vm.runInContext(fs.readFileSync(__dirname+'/../package/plugin_manager/season_insight_runtime.js','utf8'),context);
vm.runInContext(fs.readFileSync(__dirname+'/../package/plugin_manager/legion_runtime.js','utf8'),context);
(async()=>{
  const DAY=86400000, now=Date.now(), today=now-now%DAY;
  let replies={};
  class Isolate{send(cmd,params){const data=replies[cmd];
    return Promise.resolve(data===undefined?{code:1,getData(){throw Error('失败回包');}}:{code:0,getData(){return data;}});}}
  const game=new Isolate();
  // 玩家在游戏里打开界面：游戏自己发请求，并调用一次 getData。
  const ui=async(cmd,params)=>{const r=await game.send(cmd,params||{});return r.code===0?r.getData():null;};
  const canteen={curSelectedIndex:0};let open=false;
  const legionModule={get groupBuying(){assert.fail('不读游戏模型');},get legionInfo(){assert.fail('不读游戏模型');}};
  const mods={'define-index.ts':{Isolate},'ui-common-cfg.ts':{CommonUICfgId:{LegionCanteenUI:'canteen'}},
    'date-util.ts':{default:{serverTime:now,getServerDayTime:()=>today}},
    'service-manager.ts':{SERVICE(){assert.fail('插件不应主动请求');}},
    'module-manager.ts':{GET_MODULE:()=>legionModule},'base-module.ts':{ModuleLocalType:{LEGION:1}}};
  const g={ROLE:{id:7,legion:{legionId:42,groupBuyingBargainNum:1,groupBuyingBuyNum:0}},
    UIManager:{ins:{findOpen:id=>open&&id==='canteen'?canteen:null,openAwaitLoad(){assert.fail('不能打开页面');}}},
    System:{import:async n=>mods[n.replace('chunks:///_virtual/','')]}};
  await context.seasonInsight(g,'passive',{});
  let out=await context.readLegionBargain(g);
  assert.equal(out.ready,false);assert.match(out.reason,/还没截获到/);
  replies.legion_getgroupbuyinginfo={groupBuying:{goodsId:3,price:-12,
    joinRoles:[{roleId:7,name:'甲',price:6},{roleId:8,name:'乙',price:5}]}};
  // 游戏后台自己刷新（登录、通关）：砍一刀页没开，不记录。
  await ui('legion_getgroupbuyinginfo');
  open=true;canteen.curSelectedIndex=1;await ui('legion_getgroupbuyinginfo');
  assert.equal((await context.seasonInsight(g,'passive',{})).kinds.bargain,undefined);
  assert.equal((await context.readLegionBargain(g)).ready,false);
  // 玩家打开砍一刀页（第 3 页签）：记录。
  canteen.curSelectedIndex=3;await ui('legion_getgroupbuyinginfo');
  assert.equal((await context.seasonInsight(g,'passive',{})).kinds.bargain>0,true);
  out=await context.readLegionBargain(g);
  assert.equal(out.ready,true);assert.equal(out.price,-12);assert.equal(out.bargained,true);assert.equal(out.purchased,false);
  assert.equal(out.members,undefined,'没截获大厅回包时不编造名单');
  assert.deepEqual(JSON.parse(JSON.stringify(out.records)),[{roleId:'8',name:'乙',amount:5},{roleId:'7',name:'甲',amount:6}]);
  // 阴司大厅回包：不完整的名单不用，完整的带上。
  replies.legion_getlegioninfo={legion:{id:42,name:'测试阴司',memberNum:3,members:new Map([[7,{id:7,name:'甲'}],[8,{id:8,name:'乙'}]])}};
  await ui('legion_getlegioninfo',{legionId:42});
  assert.equal((await context.readLegionBargain(g)).members,undefined);
  replies.legion_getlegioninfo.legion.members.set(9,{id:9,name:'丙',fightPower:100,ascension:{initPower:1}});
  await ui('legion_getlegioninfo',{legionId:42});
  out=await context.readLegionBargain(g);
  assert.deepEqual(Array.from(out.members,m=>m.id),['7','8','9']);assert.equal(out.legionName,'测试阴司');
  assert.equal(out.members[2].ascension,undefined);
  // 在砍一刀页砍价：同样记录，取最新一份。
  replies.legion_groupbuyingbargaining={groupBuying:{goodsId:3,price:-15,joinRoles:[...replies.legion_getgroupbuyinginfo.groupBuying.joinRoles,{roleId:9,name:'丙',price:3}]}};
  await ui('legion_groupbuyingbargaining');
  out=await context.readLegionBargain(g);
  assert.equal(out.price,-15);assert.equal(out.records.length,3);
  // 跨天：昨天截获的不当今天用。
  mods['date-util.ts'].default.getServerDayTime=()=>Date.now()+1000;
  assert.match((await context.readLegionBargain(g)).reason,/昨天/);
  // 换号 / 换阴司：别的账号的回包不用。
  mods['date-util.ts'].default.getServerDayTime=()=>today;mods['date-util.ts'].default.serverTime=now;
  g.ROLE.legion.legionId=43;
  assert.equal((await context.readLegionBargain(g)).ready,false);
  g.ROLE.legion.legionId=0;
  await assert.rejects(()=>context.readLegionBargain(g),/未加入阴司/);
  console.log('PASS legion bargain: hook only, page-open replies only, no requests');
})().catch(e=>{console.error(e);process.exitCode=1;});
