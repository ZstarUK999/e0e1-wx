// 血月数据透视运行时：只读被动截获的游戏回包，自己不发任何请求。
const fs=require('node:fs'),vm=require('node:vm'),assert=require('node:assert/strict');
const source=fs.readFileSync('package/plugin_manager/season_insight_runtime.js','utf8');
function fixture(){
  const sent=[],decoded=[],replays=[];
  const own={warId:'war-a',rank:2,score:200};
  const season={seasonId:10,bTimeInfos:new Map([[101,own]])};
  const role={id:100001,legion:{legionId:42},season:{seasonId:10,hisWarMap:new Map([
    [101,{warId:'war-a',legionId:42}],[99,{warId:'old-own',legionId:42}],
    [98,{warId:'foreign',legionId:99}],[102,{warId:'styx',legionId:42}]])}};
  const report=n=>({battleId:8000+n,roleInfo:{roleId:100001,energy:80},tarRoleInfo:{roleId:100002,energy:60},
    rolePreview:{id:100001,name:'甲',fightPower:123456789},tarRolePreview:{id:100002,name:'乙',fightPower:90000000},
    time:1792840000000+n,buildingId:7,winRoleId:100002,statistic:new Map([[1,200]])});
  // 游戏统一的服务出口：插件只能在这里旁观游戏自己发出的请求。
  class Isolate{send(cmd,params){sent.push({cmd,params});const data=this.server(cmd,params);
    return Promise.resolve(data===undefined?{code:1,error:'无数据',getData(){throw Error('不应解码失败回包');}}:
      {code:0,getData(){decoded.push(cmd);return data;}});}}
  const game=new Isolate();
  game.server=(cmd,p)=>({
    legion_getlegionseasoninfo:{legionSeason:season},
    legion_getseasonbflegionrank:{rank:[{id:42,name:'本阴司',rank:2}]},
    legion_getseasonbfrolerank:{rank:[{id:100001,name:'甲',rank:1}]},
    legion_getseasonbfroleresult:{result:[{id:100001,rolePreview:{id:100001,name:'甲'},score:20,killRoleNum:3,killGuardNum:4,dieNum:2},
      {id:100002,name:'乙',score:100,killRoleNum:0,killGuardNum:10,dieNum:0}]},
    legion_getlegionpreview:p&&p.legionId===99?{legion:{id:99,memberNum:56,leaderId:100003,leaderName:'司主',
      members:new Map([[100002,{name:'其他阴司成员'}]])}}:undefined,
    legion_getseasonbattlereportdetail:p?{battleReports:Array.from({length:Math.min(p.end,19)-p.start+1},(_,i)=>report(p.start+i)),total:20}:undefined,
    game_getrolepreviewinfo:{preview:{id:1}},
  })[cmd];
  // 玩家在游戏里打开界面：游戏发请求，并像 ServiceManager.service 那样调用一次 getData。
  const ui=async(cmd,params)=>{const reply=await game.send(cmd,params);return reply.code===0?reply.getData():null;};
  const module={async replaySeasonBattleReport(...args){replays.push(args);if(module.fail)throw Error('expired');}};
  const ownLegion={id:42,memberNum:3,members:new Map([[100001,{fightPower:100000000}],
    [100004,{fightPower:'99990000'}],[100005,{}]])};
  const legionModule={legionInfo:null};
  const defs={Isolate,EMSeasonBattleReportType:{all:0,role:1,guard:2},SeasonBattleFieldType:{MINHE:9},
    ESeasonBattleState:{prepare:0,start:1,end:2},ESeasonRoleState:{idle:1,move:2,battle:3,death:4,watch:5}};
  const mods={'define-index.ts':defs,'configs.ts':{SeasonBattleTimeCfg:{getById:id=>({name:'战场'+id,battleType:id===102?9:1})},
    SeasonConstantCfg:{config:{ScorePer:[10,1,1]}},
    SeasonBuildingCfg:{getById:()=>({buildingName:'黄泉城'})}},
    'service-manager.ts':{SERVICE(){throw Error('插件不应主动请求');}},
    'base-module.ts':{ModuleLocalType:{LEGION:1}},
    'module-manager.ts':{GET_MODULE:()=>legionModule}};
  const context={Map,Set,Date,Promise,JSON,Object,Array,Number,String,Error};vm.createContext(context);vm.runInContext(source,context);
  const g={ROLE:role,seasonModule:module,System:{import:async n=>mods[n.replace('chunks:///_virtual/','')]}};
  return {g,season,role,sent,decoded,replays,module,ownLegion,legionModule,ui,game,Isolate,
    call:(op,args)=>context.seasonInsight(g,op,args)};
}
(async()=>{
  {
    const t=fixture(),opened=[];
    const original=t.g.System.import;
    t.g.System.import=async n=>n.endsWith('ui-common-cfg.ts')?{CommonUICfgId:{SeasonWarRankUI:'rank'}}:original(n);
    t.g.UIManager={ins:{findOpen:()=>opened.length,openAwaitLoad:async(...args)=>{
      opened.push(args);t.g.__e0e1Passive.kinds.ranks=1;
    }}};
    await t.call('passive');assert.equal(opened.length,0);
    await t.call('open_view',{view:'ranks',bTimeId:101});
    await t.call('open_view',{view:'ranks',bTimeId:101});
    assert.deepEqual(opened,[['rank',101,0]]);
    assert.equal(t.sent.length,0);
    await assert.rejects(t.call('open_view',{view:'invalid'}));
  }
  const f=fixture();
  // 第一次调用只挂钩子；此前游戏发出的请求不会被记下。
  const status=await f.call('passive');
  assert.equal(status.installed,true);assert.equal(status.seq,0);
  assert.equal(f.Isolate.prototype.send.__e0e1Original!==undefined,true);
  await f.call('passive');
  assert.equal(f.Isolate.prototype.send.__e0e1Original.__e0e1Passive,undefined,'重复挂钩不嵌套');
  // 没打开过界面：只有角色自带的历史战场，读排名等都报“请先在游戏里打开”。
  let history=await f.call('history');
  assert.deepEqual(Array.from(history.rows,r=>r.warId),['war-a','old-own']);
  assert.match(history.note,/打开阴司血月战绩界面/);
  await assert.rejects(f.call('ranks',{warId:'war-a'}),/插件不再主动请求/);
  await assert.rejects(f.call('statistics',{warId:'war-a'}),/本阴司战绩/);
  await assert.rejects(f.call('legion_roster',{own:true}),/成员列表/);
  await assert.rejects(f.call('reports',{warId:'war-a',roleId:100001}),/战报/);
  assert.equal(f.sent.length,0,'插件自己没有发出任何请求');
  // 玩家在游戏里打开各界面。
  await f.ui('legion_getlegionseasoninfo',{});
  await f.ui('legion_getseasonbfrolerank',{bTimeId:101});
  await f.ui('legion_getseasonbfroleresult',{bTimeId:101});
  await f.ui('legion_getlegionpreview',{legionId:99});
  await f.ui('legion_getlegionpreview',{legionId:98});
  await f.ui('legion_getseasonbattlereportdetail',{warId:'war-a',roleId:100001,start:0,end:14,filter:1});
  await f.ui('legion_getseasonbattlereportdetail',{warId:'war-a',roleId:100001,start:0,end:14,filter:2});
  await f.ui('game_getrolepreviewinfo',{targetId:1});
  await f.ui('legion_unrelated',{});
  const sentByGame=f.sent.length;
  assert.deepEqual(f.decoded.filter(c=>c==='legion_getseasonbfrolerank').length,1,'回包只按游戏自己的调用解码一次');
  const after=await f.call('passive');
  assert.equal(after.count,7);
  assert.ok(after.bytes>0 && after.evicted===0);
  const cachedEntry=[...f.g.__e0e1Passive.replies.values()][0];
  assert.equal(typeof Object.getOwnPropertyDescriptor(cachedEntry,'data').get,'function');
  assert.equal(cachedEntry.data,cachedEntry.data,'parse cached reply once');
  assert.ok(after.kinds.ranks>0 && after.kinds.activity>0 && after.kinds.reports>0 && after.kinds.legion>0);
  history=await f.call('history',{includeReportKeys:true});
  assert.deepEqual(Array.from(history.reportKeys).sort(),['war-a:100001:guards','war-a:100001:players']);
  assert.equal(history.account,'100001:42');
  // 本阴司名单：游戏内存里的阴司信息。
  f.legionModule.legionInfo=f.ownLegion;
  const current=await f.call('legion_roster',{own:true});
  assert.deepEqual(Array.from(current.memberIds),['100001','100004','100005']);
  assert.deepEqual(JSON.parse(JSON.stringify(current.memberPowers)),{'100001':100000000,'100004':99990000});
  f.ownLegion.memberNum=4;
  await assert.rejects(f.call('legion_roster',{own:true}),/名单不完整/);
  f.ownLegion.memberNum=3;
  const roster=await f.call('legion_roster',{warId:'war-a',legionId:99});
  assert.equal(roster.memberNum,56);assert.deepEqual(Array.from(roster.members,m=>m.id),['100002','100003']);
  await assert.rejects(f.call('legion_roster',{warId:'war-a',legionId:98}),/详情/);
  // 排名：只看过个人排名时阴司排名为空并标记不完整。
  const ranks=await f.call('ranks',{warId:'war-a'});
  assert.equal(ranks.roles[0].name,'甲');assert.equal(ranks.legions.length,0);assert.equal(ranks.partial,true);
  assert.deepEqual(Array.from(ranks.scoreRule),[10,1,1]);
  await assert.rejects(f.call('ranks',{warId:'old-own'}),/当前排名/);
  const stats=await f.call('statistics',{warId:'war-a'});
  assert.equal(stats.rows[0].id,'100002');assert.equal(stats.rows[1].dieNum,2);assert.equal(stats.warId,'war-a');
  await assert.rejects(f.call('statistics',{warId:'old-own'}),/当前战绩/);
  // 战报：游戏翻过第一页（0-14），插件只能读到这一页；后面的提示继续翻页。
  const first=await f.call('reports',{warId:'war-a',roleId:100001,start:0,reportFilter:'players'});
  assert.equal(first.total,20);assert.equal(first.rows.length,15);assert.equal(first.rows[0].place,'黄泉城');
  await assert.rejects(f.call('reports',{warId:'war-a',roleId:100001,start:15,reportFilter:'players'}),/前 15 条/);
  await assert.rejects(f.call('reports',{warId:'war-a',roleId:100001,reportFilter:'all'}),/全部战报/);
  await f.ui('legion_getseasonbattlereportdetail',{warId:'war-a',roleId:100001,start:15,end:29,filter:1});
  const second=await f.call('reports',{warId:'war-a',roleId:100001,start:15,reportFilter:'players'});
  assert.equal(second.rows.length,5);assert.equal(second.rows[0].battleId,8015);
  const whole=await f.call('reports',{warId:'war-a',roleId:100001,start:0,pageSize:500,reportFilter:'players'});
  assert.equal(whole.rows.length,20);
  assert.equal((await f.call('guard_count',{warId:'war-a',roleId:100001})).total,20);
  await assert.rejects(f.call('reports',{warId:'war-a',roleId:100001,pageSize:501}),/分页参数/);
  await assert.rejects(f.call('reports',{warId:'war-a',roleId:100001,reportFilter:'invalid'}),/筛选/);
  // 回放仍是玩家双击触发的原生回放。
  const replay=await f.call('replay',{warId:'war-a',roleId:100001,battleId:8001});
  for(let i=0;i<10;i++)await Promise.resolve();
  assert.equal(f.replays.length,1);assert.equal(f.replays[0][1],100001);
  assert.equal((await f.call('replay_status')).token,replay.token);
  assert.equal(f.sent.length,sentByGame+1,'除玩家在游戏里的操作外，插件没有发出请求');
  // 换阴司后旧账号的截获数据不再使用。
  f.role.legion.legionId=43;
  await assert.rejects(f.call('reports',{warId:'war-a',roleId:100001,reportFilter:'players'}),/刷新本阴司战场列表|战报/);
  const payload={name:'old',items:new Map([[1,2n]])};
  f.game.server=()=>payload;
  await f.ui('game_getrolepreviewinfo',{targetId:10});
  payload.name='new';
  const saved=[...f.g.__e0e1Passive.replies.values()].at(-1);
  assert.equal(saved.data.name,'old');
  assert.equal(saved.data.items[1],'2');
  const beforeReplace=await f.call('passive');
  await f.ui('game_getrolepreviewinfo',{targetId:10});
  assert.equal((await f.call('passive')).bytes,beforeReplace.bytes);
  for(let i=11;i<620;i++)await f.ui('game_getrolepreviewinfo',{targetId:i});
  const full=await f.call('passive');
  assert.equal(full.count,600);
  assert.ok(full.evicted>0);
  assert.equal(full.bytes,[...f.g.__e0e1Passive.replies.values()].reduce((sum,e)=>sum+e.bytes,0));
  // 匹配结果：只读游戏页面留下的名单。
  {
    const day=Date.UTC(2026,11,25,16);   // 北京时间 2026-12-26 零点
    const make=()=>{
      const t=fixture(),original=t.g.System.import;t.now=day+13*3600000;
      t.g.System.import=async n=>n.endsWith('date-util.ts')?{default:{get serverTime(){return t.now;}}}:original(n);
      const info=(id,name)=>({id,name,memberNum:50+id%10});
      t.result=[{warId:'w-other',infos:[info(7,'别组')]},{warId:'w-mine',infos:[info(42,'本阴司'),info(43,'甲'),info(44,'乙')]}];
      Object.assign(t.module,{war:'w-mine',getCurrentBattleTimeId:()=>101,getCurrentSeasonId:()=>10,getSeasonBattleTime:()=>day,
        getSeasonBattleMatchStartTime:()=>day+12*3600000,shouldFilterSeasonMatchAsSecondary:()=>false,
        getSeasonBattleWarId(){return this.war;},_seasonMatchInfoCache:null,_seasonMatchInfoLastFetchAt:0});
      t.open=at=>{t.module._seasonMatchInfoCache={err:null,resp:{result:t.result}};t.module._seasonMatchInfoLastFetchAt=at;};
      t.read=async()=>JSON.parse(JSON.stringify(await t.call('match_legions')));
      return t;
    };
    const t=make();
    assert.equal((await t.read()).why,'还没打开过匹配结果页面');
    t.open(t.now);
    assert.deepEqual(await t.read(),{day:'2026-12-26',bTimeId:101,warId:'w-mine',selfId:42,
      rows:[{id:43,name:'甲',members:53},{id:44,name:'乙',members:54}]});
    t.module.war='w-new';assert.equal((await t.read()).why,'名单里没有本场的本阴司分组');
    t.module.war='';assert.equal((await t.read()).warId,'w-mine','战场编号未同步时按读取时间认');
    t.open(day+3600000);assert.equal((await t.read()).why,'名单里没有本场的本阴司分组');
    t.module.war='w-mine';t.now=day+86400000;assert.equal((await t.read()).why,'今天没有血月');
    t.now=day+13*3600000;t.role.legion.legionId=99;assert.equal((await t.read()).why,'名单里没有本场的本阴司分组');
    const s=make();
    s.module.competition={snapshot:{legions:new Map([[43,{name:'甲',memberNum:60}]])},
      groups:id=>id===101?[{warId:'w-x',legions:[{legionId:7}]},{warId:'w-mine',legions:[{legionId:42},{legionId:43},{legionId:0}]}]:[]};
    assert.deepEqual((await s.read()).rows,[{id:43,name:'甲',members:60}],'突围赛和冠军赛读赛程分组');
    s.module.getCurrentBattleTimeId=()=>102;assert.equal((await s.read()).why,'今天是冥河，不按阴司设置');
    assert.equal(t.sent.length+s.sent.length,0,'不发请求');
  }
  console.log('PASS passive hook, no plugin requests, captured history/ranks/statistics/rosters, paged reports and account switch');
})().catch(e=>{console.error(e);process.exitCode=1;});
