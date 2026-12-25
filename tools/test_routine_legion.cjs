const test=require('node:test'),assert=require('node:assert/strict'),fs=require('node:fs'),vm=require('node:vm');
const create=vm.runInNewContext(fs.readFileSync('package/daily_tasks/routine_runtime.js','utf8')+';createRoutineRuntime');
function fixture(){
  const clicks=[], row={cfg:{signPeople:20},progress:[19,20],state:0};
  const rows=[row];
  const role={legion:{legionId:7},legionShipping:{times:0}};
  const legion={refreshMyLegionInfo(){},myMemberInfo:{job:1},legionData:{getJobPower:()=>true},
    checkPaidChangeTime:()=>true,getLegionPaidInfos:()=>rows};
  const ship={isUnlock:()=>true,getState:()=>1,isRed:()=>true,infoGD:{}};
  const modules={LEGION:legion,LEGION_SHIPPING:ship};
  const g={ROLE:role,System:{import:async()=>({ModuleLocalType:{LEGION:'LEGION',LEGION_SHIPPING:'LEGION_SHIPPING'},GET_MODULE:key=>modules[key]})}};
  const button=name=>({name,clickCallback(){}});
  const cfg=new Proxy({},{get:(_,key)=>key});
  const screens={
    LegionMainUI:{},LegionPaidUI:{infos:rows,view:{list_paid:{}}},
    LegionShippingUI:{view:{button_fight:button('start'),node_red:{active:true}}},
    LegionShipBattleUI:{battleWorld:{},view:{btn_pause:button('pause')}},
    BattleConfirm:{view:{label_confirm:{string:'退出战斗'},btn_confirm:button('quit')}},
    LegionShipBattleResultUI:{view:{btn_back:button('back')}}
  };
  const h={configuration:()=>({cfg,defs:{LegionService:{claimSalaryReward(){}}}}),home(){},battleCfg:()=>cfg,
    open:()=>({view:{btn_main:button('main'),builds:[{build_type:6,node:{},onTouchStart(){},onTouchEnd(){},onClick(){}}]}}),
    wait(fn,msg){const value=fn();assert.ok(value,msg);return value},
    ui:()=>({findOpen:key=>screens[key]}),
    waitPage(key,msg,ready){if(ready)assert.ok(ready(screens[key]),msg);return screens[key]},
    switchTab:()=>({btn_reward:button('paid')}),listNode:(_,idx)=>({components:[{taskInfo:rows[idx],btn_cliam:button('claim')}]}),
    click(b){clicks.push(b.name);if(b.name==='claim')for(const r of rows)if(r.state===1)r.state=2;if(b.name==='quit')role.legionShipping.times++},
    async observe(_,act,verify){await act();assert.ok(verify());return {}},dismissRewards(){}};
  return {clicks,row,rows,dispatch:create(g,h).dispatch};
}
test('salary waits at 19 and claims once at 20',async()=>{
  const {row,clicks,dispatch}=fixture();
  assert.ok((await dispatch('legion_salary')).pending);
  assert.deepEqual(clicks,[]);
  row.progress[0]=20;row.state=1;
  assert.ok((await dispatch('legion_salary')).done);
  assert.ok((await dispatch('legion_salary')).done);
  assert.deepEqual(clicks,['main','paid','claim']);
});
test('shipping exits immediately and never rechallenges',async()=>{
  const {clicks,dispatch}=fixture();
  assert.ok((await dispatch('legion_shipping')).done);
  assert.ok((await dispatch('legion_shipping')).done);
  assert.deepEqual(clicks,['start','pause','quit','back']);
});

test('巅峰斗法只读入口赛程和已加载的成员，不发起分页查询',async()=>{
  const ca={_info:{round:{stageAt:new Map([[4,9000]])}},getCurStage:()=>3,isSignedUp:()=>true,
    isPreSignedUp:()=>false,canSignUp:()=>false,getTicketCount:()=>0,getTicketBuyLeft:()=>1,getNextTicketCost:()=>1,
    getInfo:()=>assert.fail('强制刷新'),getGroupInfo:()=>assert.fail('主动翻页'),hasChallengedToday:()=>false,
    buyTicket:()=>assert.fail('没有候选人不能买券')};
  const cfg={CrossArenaUI:1,CrossArenaEntryUI:2,GameMethod:3},pages=new Map([[2,{}]]);
  const page={_rankMembers:new Map([[1,{id:55,rank:1}],[2,{id:56,rank:2}]])};
  const g={ROLE:{id:55},System:{import:async()=>({ModuleLocalType:{CROSS_ARENA:1},GET_MODULE:()=>ca})}};
  const h={configuration:()=>({cfg}),ui:()=>({findOpen:key=>pages.get(key)}),home(){},
    open(key){assert.equal(key,1);pages.set(key,page);return page},wait(fn,msg){assert.ok(fn(),msg)}};
  const api=create(g,h);
  const status=await api.dispatch('cross_arena_members',{status_only:true});
  assert.equal(status.stage_at[4],9);assert.equal(status.members.length,0);assert.equal(pages.has(1),false);
  assert.equal((await api.dispatch('cross_arena_members',{limit:1})).members.length,1);
  assert.equal((await api.dispatch('cross_arena_run',{excluded_ids:[56],buy_tickets:1})).bought,0);
});

test('俸禄批量领完前两档后继续等最后一档，已领不重复点',async()=>{
  const {rows,row,clicks,dispatch}=fixture();
  row.state=1;
  rows.unshift({cfg:{signPeople:10},state:1,progress:[10,10]});
  rows.push({cfg:{signPeople:30},state:0,progress:[20,30]});
  assert.ok((await dispatch('legion_salary')).pending);
  assert.ok((await dispatch('legion_salary')).pending);
  rows[2].state=1;
  assert.ok((await dispatch('legion_salary')).done);
  assert.ok((await dispatch('legion_salary')).done);
  assert.equal(clicks.filter(x=>x==='claim').length,2);
});

test('鬼门关空预览不永久跳过，低等级塔可镇守，满员顺延，不重复加入',async()=>{
  const btn=name=>({name,clickCallback(){}});
  const cfg=new Proxy({},{get:(_,key)=>key}),screens={},clicks=[];
  let mine=0;
  const battle={legionWarPreview:{state:0},getLegionWarState:()=>battle.legionWarPreview.state,
    getLegionWarDataSync:()=>({}),getLegionWarCfg:()=>({towerMember:2}),
    getTowerDataByIdSync:id=>({level:id===1?2:1,members:{size:id===1?2:0}}),
    getMyTowerId:()=>mine,getTowerUpgradeOptions:()=>({gold:{remaining:0}})};
  const build={build_type:2,node:{},onTouchStart(){},onTouchEnd(){},onClick(){
    screens.LegionBattleUI={view:{tower:[btn(1),btn(2),btn(3)]}};
  }};
  const g={ROLE:{legion:{legionId:1}},System:{import:async()=>({ModuleLocalType:{LEGIONBATTLE:6},
    GET_MODULE:()=>battle,default:{serverTime:Date.UTC(2026,11,20,3)}})}};
  const h={configuration:()=>({cfg,defs:{EActivityStateType:{prepare:1,start:2,reward:3},LegionWarService:{joinTower(){}}}}),
    open:()=>{battle.legionWarPreview={...battle.legionWarPreview};return {view:{builds:[build]}}},
    ui:()=>({findOpen:k=>screens[k]}),waitPage(k,msg,ready){assert.ok(ready(screens[k]),msg);return screens[k]},
    wait(fn,msg){const x=fn();assert.ok(x,msg);return x},log(){},closeControl:()=>btn('close'),
    click(b){clicks.push(b.name);
      if(b.name===2)screens.LegionBattleEditUI={_towerId:2,isMyTower:true,view:{btnJoin:btn('join')}};
      if(b.name==='join')mine=2;
      if(b.name==='close')delete screens.LegionBattleEditUI;
    },async observe(_,act,verify){await act();assert.ok(verify())}};
  const run=()=>runtime.dispatch('ghost_gate_run'),runtime=create(g,h);
  assert.ok((await run()).delay);
  battle.legionWarPreview.state=1;
  assert.equal((await run()).tower,2);
  assert.ok((await run()).done);
  assert.deepEqual(clicks,[2,'join','close']);
});
