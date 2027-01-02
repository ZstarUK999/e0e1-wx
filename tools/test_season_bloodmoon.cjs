// Offline game-module fixtures. No browser, game, sockets or real RPCs.
const fs = require('node:fs');
const vm = require('node:vm');
const assert = require('node:assert/strict');
const path = require('node:path');
const defaultSource = fs.existsSync(path.join(__dirname, 'js/season_bloodmoon.js'))
  ? path.join(__dirname, 'js/season_bloodmoon.js') : path.join(__dirname, 'season_bloodmoon.js');
const source = fs.readFileSync(process.argv[2] || defaultSource, 'utf8');
const originalGamePath = path.join(__dirname, '../output/wx6d5e82c174635a48/65/subpackages/game/game.js');
let originalSpeedCheck = null, originalCanAttack = null, originalModuleCanAttack = null, originalMarchUpdate = null;
if(fs.existsSync(originalGamePath) && fs.statSync(originalGamePath).size > 0) {
  const original=fs.readFileSync(originalGamePath,'utf8');
  const match=original.match(/l\.getSpeedUpDisabledReason = (function\(e\) \{[\s\S]*?\n          \}), l\.getAttackGuardDisabledReason/);
  assert.ok(match,'original UI speed eligibility method must be found');
  originalSpeedCheck = new Function('w','A','S','I','return '+match[1]);
  const canAttack=original.match(/r\.canAttack = (function\(e\) \{[\s\S]*?\n          \}), r\.tryStartBattle/);
  assert.ok(canAttack,'original UI attack eligibility method must be found');
  originalCanAttack = new Function('d','p','return '+canAttack[1]);
}
// Optional current Douyin cache path: execute the actual 0.1.75 eligibility
// functions against the same boundary fixtures instead of the old WX copy.
if (process.env.BLOODMOON_GAME_SOURCE) {
  const original=fs.readFileSync(process.env.BLOODMOON_GAME_SOURCE,'utf8');
  function method(moduleName,name){
    const start=original.indexOf('System.register("chunks:///_virtual/'+moduleName+'"');
    assert(start>=0,moduleName);
    const end=original.indexOf('System.register(',start+1);
    const part=original.slice(start,end<0?undefined:end);
    const match=part.match(new RegExp('\\w+\\.'+name+'=(function[\\s\\S]*?)(?=,\\w+\\.\\w+=function)'));
    assert(match,name);return match[1];
  }
  originalSpeedCheck=new Function('w','B','I','S','return '+method('ui-season-op.ts','getSpeedUpDisabledReason'));
  originalCanAttack=new Function('d','f','return '+method('ui-season-queue-detail.ts','canAttack'));
  originalModuleCanAttack=new Function('y','return '+method('season-module.ts','canAttack'));
  originalMarchUpdate=new Function('q','z','H','v','L','return '+method('season-map-scene.ts','_doMarchUpdate'));
}


function fixture(options = {}) {
  const intervals=new Map();let intervalId=0;
  const listeners = new Set();
  const exitSignal = {on(fn){listeners.add(fn);},off(fn){listeners.delete(fn);},
    emit(event){for(const fn of [...listeners])fn(event);}};
  let now = 100000, next = 0, tasks = [], logs = [], sent = [];
  const timers = (fn, ms) => { tasks.push({ id: ++next, at: now + ms, fn }); return next; };
  const me = { id: 1, name: 'self', lId: 10, state: 2, power: 1000, planPower: [1000], position: {x: 1, y: 1} };
  const enemy = { id: 2, name: 'enemy', lId: 20, state: 1, power: 500, planPower: [500] };
  const move = {id: 1, from: {x:1,y:1}, to: {x:2,y:2}, start: 90000, arrive: 500000};
  const data = { roles: new Map([[1,me],[2,enemy]]), legions: new Map(), moveInfos: new Map([[1,move]]),
    buildings: new Map([['1_1', {members: new Set([1,2])}]]) };
  const helper={isStealth(role){return !!(role && role.ext && role.ext.get(4));},
    shouldHideStealthMarch(role){return !!(role && role.id!==me.id && role.lId!==me.lId && role.ext && role.ext.get(4));}};
  const originalHide=helper.shouldHideStealthMarch;
  const scene={sourceMap:{},_dirtyMarch:false,_marchArr:[],_isTargetBuildingVisible:()=>true,
    _flyFishManager:{_flyFishMap:new Map(),syncMarches(rows){this.rows=JSON.parse(JSON.stringify(rows));
      this._flyFishMap=new Map(rows.map(row=>[row.marchId,{march:row.march}]));},refreshVisibility(fn){this.visible=fn;}}};
  const rpc = { moveSpeedUp(){}, startPVPBattle(){}, background(){} };
  const manager = { service(fn, params) {
    sent.push({fn,params});
    if (fn === rpc.background) return Promise.resolve({err:null,resp:{}});
    return new Promise((resolve,reject) => timers(() => {
      if (options.networkError) return reject(new Error('offline network failure'));
      if (!options.reject) {
        move.arrive = now + (move.arrive-now)/2;
        if (options.changeStart) {move.start=now; move.from={x:9,y:9};}
      }
      resolve(options.malformed ? {} : {err: options.reject ? {code:options.rejectCode || 7,error:options.rejectCode===350018?'目标行军中，稍后再试':'denied'} : null, resp:{}});
    }, options.delay || 100));
  }};
  const originalService = manager.service;
  let manualInjected = false;
  function button(name, click, role) {
    const b = {interactable:true, enabledInHierarchy:true, continuous:false, clickInteractable:true,
      cbTarget: role ? {role,showAttack:true} : null};
    b.node = { name, activeInHierarchy:true, emit(type) { if(type==='end') click(); } };
    return b;
  }
  const op = { _bx:2, _by:2, _speedCooldownUntil:0, _speedUpDisabledReason:'',
    getSpeedUpDisabledReason(isMarching) {
      if(!isMarching) return '当前没有可加速的行军';
      if(options.nativeDenied) return 'UI禁止加速';
      if(originalSpeedCheck) return originalSpeedCheck({config:conf}, {get serverTime(){return now;}},
          {getItemCount:()=>options.items ?? 100}, {getById:()=>({name:'道具'})}).call({_module:module,_speedCooldownUntil:this._speedCooldownUntil},isMarching);
      return move.arrive-now < 10000 ? '剩余时间不足10秒' : '';
    } };
  if (options.noNativeCheck) delete op.getSpeedUpDisabledReason;
  op._seasonMap=scene;op._marchDisabledReason='';
  op.performSpeedUp=async function(showToast){
    if(move.arrive-now<conf.MarchSpeedUpMinTime*1000)return {ok:false,errMsg:'行军时间小于'+conf.MarchSpeedUpMinTime+'秒时，无法加速行军'};
    let reply;try{reply=await manager.service(rpc.moveSpeedUp,{warId:7});}catch(e){return {ok:false,errMsg:'加速失败'};}
    if(reply.err)return {ok:false,errMsg:reply.err.error||'加速失败'};
    this._speedCooldownUntil=now+conf.MarchSpeedUpCD*1000;return {ok:true};};
  op.onStartMarch=async function(){if(this._marchDisabledReason)return;await this._seasonMap.requestMarchTo(this._bx,this._by);};
  scene.requestMarchTo=async function(x,y){if(me.state!==1 || typeof module.startMove!=='function')return false;
    const path=scene.sourceMap.navPath(me.position.x,me.position.y,x,y);
    const reply=await module.startMove({path,to:{x,y},warId:module.enteredMapId});return !!reply && reply.err==null;};
  let dialog = null;
  function sendSpeed() {
    if (options.unrelated) manager.service(rpc.background,{});
    if (!options.noRequest) manager.service(rpc.moveSpeedUp,{warId: options.wrongWar ? 99 : 7}).catch(()=>{});
    if (options.duplicate) manager.service(rpc.moveSpeedUp,{warId:7}).catch(()=>{});
  }
  function speedClick() {
    if (options.dialog) dialog={view:{btn_speed_up:button('confirm',sendSpeed)}};
    else sendSpeed();
  }
  op.btn_speed_up = button('speed', speedClick);
  if (options.disabledButton) op.btn_speed_up.interactable = false;
  if(options.staleSelection){op._bx=99;op._by=99;op._speedUpDisabledReason='旧建筑按钮状态';op.btn_speed_up.node.activeInHierarchy=false;}
  let queue = null;const queueOpens=[],toasts=[];
  const cell = {lab_name:{string:enemy.name},btn_attack:button('attack',()=>manager.service(rpc.startPVPBattle,{warId:7,targetId:options.wrongRow?1:2}).catch(()=>{}), options.wrongRow ? me : enemy)};
  class MarkNode {
    constructor(name){this.name=name;this.isValid=true;this.children=[];this.activeInHierarchy=true;}
    addComponent(){return {};}
    setPosition(){}
    addChild(child){child.parent=this;this.children.push(child);}
    destroy(){this.isValid=false;if(this.parent)this.parent.children=this.parent.children.filter(c=>c!==this);}
  }
  MarkNode.EventType={TOUCH_START:'start',TOUCH_END:'end'};
  const row = new MarkNode('row');row.getComponent=()=>cell;
  const list = {getItemByListId:index=>index===0 && !options.unrendered ? row : null};
  let roleReads=0;
  const module = { enteredMapId:7, getSeasonMapData:()=>data, getSeasonMapMyRole:()=>{
    if(options.manualDuringGuard && !manualInjected && manager.service !== originalService){
      manualInjected=true;manager.service(rpc.moveSpeedUp,{warId:7}).catch(()=>{});
      op._speedCooldownUntil=now+2000;
    }
    if(options.rebindDuringCheck && ++roleReads>=2) cell.btn_attack.cbTarget={role:me,showAttack:true};
    return me;},
    getTimerByRole:()=>options.battleRemainingMs?{startTime:now-1000,endTime:now+options.battleRemainingMs}:null,
    startPVPBattle:params=>manager.service(rpc.startPVPBattle,params),
    isSameLegion:role=>role.lId>0 && role.lId===me.lId,
    canAttack(x,y,role){return originalModuleCanAttack ? originalModuleCanAttack(me).call(this,x,y,role)
      : role.id!==me.id && data.buildings.get(x+'_'+y).members.has(role.id) && role.lId!==me.lId;},
    getBuildingDataByPos:(x,y)=>data.buildings.get(x+'_'+y), getSeasonMapMySideId:()=>me.lId,
    getSeasonMap:()=>scene,
    getBuildingOpSnapshot:()=>({attackQueue:data.moveInfos.has(enemy.id) && helper.shouldHideStealthMarch(enemy)?[]:[{role:enemy,arriveAt:0}],defenseQueue:[]}) };
  scene.module=module;
  const conf={ MarchSpeed:1, MarchSpeedUpCD:30, MarchSpeedUpMinTime:10, MarchSpeedUpItem:[101,5] };
  const uiConfig = Object.fromEntries(['SeasonMapUI','SeasonQueueDetailUI','SeasonMarchSpeedUpUI'].map(id=>[id,{id,prefabPath:id}]));
  const mods = {
    'cc': {Node:MarkNode, Label:class{},Color:class{}, Button:class{}},
    'define-index.ts': {SeasonService:rpc}, 'configs.ts':{SeasonConstantCfg:{config:conf},get SeasonWarRestraintLevelUpCfg(){return context.__seasonCfg;}},
    'role-helper.ts':{roleHelper:{getItemCount:id=>{if(options.itemThrows)throw Error('inventory unavailable');if(context.UIHelperCount)return context.UIHelperCount(id);return options.items ?? 100;}}},
    'ui-common-cfg.ts':{CommonUICfgId:uiConfig},
    'ui-season-queue-detail.ts':{UISeasonQueueDetail:class {
      isSameLegion(role){return role.lId>0 && role.lId===this.module.getSeasonMapMySideId();}
      canAttack(role){return originalCanAttack ? originalCanAttack(me,{idle:1}).call(this,role) : role.id!==me.id && me.state===1 && !this.isSameLegion(role);}
    }},
    'shop-helper.ts':{shopHelper:{}},
    'season-helper.ts':{seasonHelper:helper},
    'service-manager.ts':{ServiceManager:{ins:manager}}, 'button-plus.ts':{default:class{}},
    'season-map-signal.ts':{SeasonMapInnerSignal:{buildingInteracted:{emit(value){op._bx=value.x;op._by=value.y;if(options.staleSelection){op._speedUpDisabledReason='';op.btn_speed_up.node.activeInHierarchy=true;}if(options.wrongDestination)op._bx+=1;if(options.expireOnSelect)move.arrive=now+9000;if(options.disableOnSelect)op.btn_speed_up.interactable=false;}}}},
    'season-queue-detail-role-cell.ts':{SeasonQueueDetailRoleCell:class{}},
    'season-op-queue-cell.ts':{SeasonOpQueueCell:class{}},
    'date-util.ts':{default:{get serverTime(){return options.noClock ? 0 : now;}}}
  };
  mods['season-map-signal.ts'].SeasonMapInnerSignal.mySeasonRoleExitedBattle = exitSignal;
  function updateSignal(){const fns=new Set();return {on(fn){fns.add(fn);},off(fn){fns.delete(fn);},emit(){for(const fn of [...fns])fn();},get size(){return fns.size;}};}
  const signals=mods['season-map-signal.ts'].SeasonMapInnerSignal;
  signals.buildingUpdated=updateSignal();signals.roleUpdated=updateSignal();
  signals.marchUpdated=updateSignal();signals.mySeasonRoleStateChanged=updateSignal();signals.mySeasonRoleEnteredBattle=updateSignal();
  const context = {console:{info:(...v)=>logs.push(v)}, ROLE:me, seasonModule:module,
    System:{import:async name=>mods[name.replace('chunks:///_virtual/','')]},
    UIManager:{ins:{findOpen(cfg){assert.equal(typeof cfg,'object','UIManager requires configuration object');const name=cfg.id;assert.equal(cfg,uiConfig[name]);return name==='SeasonMapUI'?{view:{op}}:name==='SeasonQueueDetailUI'?queue:name==='SeasonMarchSpeedUpUI'?dialog:null;},
      open(cfg,params){assert.equal(cfg,uiConfig.SeasonQueueDetailUI,'open must use original config object');queueOpens.push(params);queue={buildingX:params.buildingX,buildingY:params.buildingY,attackEntries:[{roleId:2,role:enemy}],defenseEntries:[],view:{list_attack:list},module, isSameLegion:role=>role.lId>0 && role.lId===me.lId, canAttack(role){return originalCanAttack ? originalCanAttack(me,{idle:1}).call(this,role) : role.lId!==me.lId && me.state===1;},
        refresh(){const snap=this.module.getBuildingOpSnapshot(this.buildingX,this.buildingY);this.attackEntries=snap.attackQueue.filter(e=>e.role && e.role.state!==3);this.defenseEntries=snap.defenseQueue.filter(e=>e.role && e.role.state!==3);},
        async tryStartBattle(role){const mine=this.module.getSeasonMapMyRole();if(mine.state===3){toasts.push('您正在战斗中，请稍后再试！');return;}const reply=await this.module.startPVPBattle({targetId:role.id,warId:this.module.enteredMapId});toasts.push(reply.err?reply.err.error||'挑战失败':'已发起挑战');}};}}},
    Date:class extends Date { static now(){return now;} }, setTimeout:timers,clearTimeout(){},
    setInterval(fn){intervals.set(++intervalId,fn);return intervalId;}, clearInterval(id){intervals.delete(id);}, eval:undefined, Function:undefined
  };
  vm.runInNewContext('(async()=>{'+source+'})()',context);
  async function run(promise) {
    let done=false,result,error;
    promise.then(v=>{result=v;done=true},e=>{error=e;done=true});
    for(let step=0;!done && step<2000;step++){
      // Flush nested module imports/async continuations before advancing virtual time.
      for(let i=0;i<50;i++)await Promise.resolve();
      if(done)break;
      tasks.sort((a,b)=>a.at-b.at);
      const t=tasks.shift(); if(!t)throw Error('unresolved fixture promise');
      now=t.at;t.fn();
    }
    if(error)throw error;
    assert.ok(done,'fixture completed');
    // Return values must serialize over CDP/filesystem bridges, including traces.
    JSON.stringify(result);
    return result;
  }
  function renderMarches(){
    assert(originalMarchUpdate,'route tests require current game source');
    class Vec {set(x,y){this.x=x;this.y=y;}}
    originalMarchUpdate(me,()=>({getChargeLevel:()=>0}),{PAY_GIFT:1},Vec,helper).call(scene);
    scene._dirtyMarch=false;
    return scene._flyFishManager.rows;
  }
  return {api:context.e0e1Season,me,enemy,move,data,op,sent,rpc,logs,run,manager,row,cell,module,ui:context.UIManager.ins,uiConfig,context,exitSignal,listeners,helper,originalHide,scene,renderMarches,intervals,signals,queueOpens,toasts};
}

async function test(name, fn) { await fn(); console.log('PASS',name); }
(async()=>{
  function voiceFixture(){
    const f=fixture();f.me.state=1;f.enemy.state=2;f.enemy.flagId=7;f.enemy.ext=new Map([[4,1]]);
    f.enemy.power=999999999;f.enemy.planPower=[25000000,30000000];
    f.data.moveInfos.set(2,{from:{x:9,y:9},to:{x:1,y:1},start:90000,arrive:200000});
    f.module.seasonBattleFlagData={getFlagConfig:id=>({name:id===7?'水旗':'火旗'})};
    f.module.buildingNameMap=new Map([['1_1',['镇魂鼎',12]]]);
    f.module.getBuildingDisplayNameAt=()=> '镇魂鼎 12';
    return f;
  }
  await test('water stealth snapshot uses native building numbering and excludes flag power',async()=>{
    const f=voiceFixture();const s=await f.run(f.api.voiceSnapshot());
    assert.equal(s.events.length,1);assert.equal(s.events[0].power,25000000);
    assert.equal(s.events[0].place_name,'镇魂鼎');assert.equal(s.events[0].place_number,12);
    assert.deepEqual(Array.from(s.events[0].members,m=>m.id),[1]);assert.equal(f.sent.length,0);
    assert.equal(s.diagnostics.matched,1);assert.equal(s.diagnostics.stealth_water,1);
  });
  await test('voice requires an open visible bloodmoon map even when battle data remains cached',async()=>{
    const f=voiceFixture(),find=f.ui.findOpen;
    assert.equal((await f.run(f.api.voiceSnapshot())).map_ui,true);
    const mapData=f.module.getSeasonMapData, myRole=f.module.getSeasonMapMyRole;
    let reads=0;
    f.module.getSeasonMapData=()=>{reads++;return mapData();};
    f.module.getSeasonMapMyRole=()=>{reads++;return myRole();};
    for(const map of [null,{node:{active:false}},{node:{activeInHierarchy:false}},{node:{isValid:false}}]){
      f.ui.findOpen=function(cfg){return cfg.id==='SeasonMapUI'?map:find.call(this,cfg);};
      const snapshot=await f.run(f.api.voiceSnapshot());
      assert.equal(snapshot.map_ui,false);assert.equal(snapshot.events.length,0);assert.equal(snapshot.scope,'');
      assert.equal(snapshot.diagnostics.reason,'map_closed');
      assert.equal(snapshot.server_now,0);
    }
    assert.equal(reads,0,'a closed or hidden map must not read cached battle data or the player');
    f.ui.findOpen=find;assert.equal((await f.run(f.api.voiceSnapshot())).events.length,1);
  });
  for(const reason of ['fire','notStealth','friendly','noGarrison','arrived','notMarching','unknownFlag','unknownPlace']){
    await test('voice snapshot excludes '+reason,async()=>{
      const f=voiceFixture();
      if(reason==='fire')f.enemy.flagId=8;
      if(reason==='notStealth')f.enemy.ext=new Map();
      if(reason==='friendly')f.enemy.lId=f.me.lId;
      if(reason==='noGarrison')f.data.buildings.get('1_1').members=new Set([2]);
      if(reason==='arrived')f.data.moveInfos.get(2).arrive=99999;
      if(reason==='notMarching')f.enemy.state=1;
      if(reason==='unknownFlag')delete f.module.seasonBattleFlagData;
      if(reason==='unknownPlace'){f.module.buildingNameMap.clear();f.module.getBuildingDisplayNameAt=()=> '目标建筑 00';}
      const s=await f.run(f.api.voiceSnapshot());assert.equal(s.events.length,0);assert.equal(f.sent.length,0);
    });
  }
  await test('accelerated march keeps voice identity while genuine reentry gets a new one',async()=>{
    const f=voiceFixture();const first=(await f.run(f.api.voiceSnapshot())).events[0].key;
    const move=f.data.moveInfos.get(2);move.start=100000;move.arrive=180000;move.from={x:5,y:5};
    assert.equal((await f.run(f.api.voiceSnapshot())).events[0].key,first);
    f.enemy.ext=new Map();let snapshot=await f.run(f.api.voiceSnapshot());
    assert.equal(snapshot.events.length,0);assert(snapshot.march_keys.includes(first));
    f.enemy.ext=new Map([[4,1]]);f.enemy.state=1;await f.run(f.api.voiceSnapshot());
    f.enemy.state=2;assert.notEqual((await f.run(f.api.voiceSnapshot())).events[0].key,first);
  });
  await test('voice roster uses complete own-legion information and verifies current identity',async()=>{
    const f=voiceFixture();await f.run(f.api.flags());f.me.legion={legionId:10};
    const configs=await f.context.System.import('chunks:///_virtual/configs.ts');
    configs.SeasonBuildingCfg={list:[{buildingName:'金鼎'},{buildingName:'石鼎'}]};
    const original=f.context.System.import;let queried;
    f.context.System.import=async name=>{
      if(name.endsWith('module-manager.ts'))return {GET_MODULE:()=>({legionInfo:{
        id:10,memberNum:2,members:new Map([[1,{id:1,name:'甲'}],[2,{id:2,name:'乙'}]])}})};
      if(name.endsWith('base-module.ts'))return {ModuleLocalType:{LEGION:1}};
      return original(name);
    };
    const s=await f.run(f.api.voiceRoster());assert.equal(s.ok,true);assert.equal(queried,undefined);
    assert.deepEqual(Array.from(s.members,m=>m.id),['1','2']);assert.equal(s.places.length,2);
    const success=f.context.System.import;
    f.context.System.import=async name=>name.endsWith('module-manager.ts')?
      {GET_MODULE:()=>({legionInfo:{id:11,members:new Map()}})}:success(name);
    const mismatch=await f.run(f.api.voiceRoster());assert.equal(mismatch.ok,false);
  });
  await test('flag power reads only profiles captured for this account',async()=>{
    const f=fixture();
    const entry={account:'1:0',cmd:'game_getrolepreviewinfo',params:{targetId:2},data:{preview:{id:2,fightPower:700}}};
    f.context.__e0e1Passive={replies:new Map([['profile',entry]])};
    const target=async()=> (await f.run(f.api.flags())).groups.flatMap(x=>x.members).find(x=>x.roleId===2);
    assert.equal((await target()).profile_power,700);
    entry.account='9:0';assert.equal((await target()).profile_power,undefined);
    entry.account='1:0';entry.data.preview.id=3;assert.equal((await target()).profile_power,undefined);
    assert.equal(f.api.playerPower,undefined);assert.equal(f.sent.length,0);
  });
  await test('stop invalidates a marks activation awaiting module loading',async()=>{
    const f=fixture();const pending=f.api.marks({on:true});
    await f.api.stop();await f.run(pending);
    assert.equal((await f.run(f.api.diagnose())).marks_enabled,false);
  });
  await test('compact busy scan avoids queue construction and trace duplication',async()=>{
    const f=fixture();f.me.state=3;
    const original=f.module.getBuildingOpSnapshot;let calls=0;
    f.module.getBuildingOpSnapshot=function(...args){calls++;return original.apply(this,args);};
    const result=await f.run(f.api.candidates({compact:true}));assert.equal(result.ok,true);assert.equal(calls,0);
    f.me.state=1;const ready=await f.run(f.api.candidates({compact:true}));assert.equal(calls,1);
    assert.equal(ready.trace.find(row=>row.step==='candidates.end').values.result.attack,undefined);
  });
  await test('read-only polling keeps trace receipts without console spam',async()=>{
    const f=fixture();const n=f.logs.length;
    for(let i=0;i<20;i++){const result=await f.run(f.api.candidates());assert(result.trace.some(row=>row.step==='candidates.end'));}
    assert.equal(f.logs.length,n);
  });
  for (const options of [{nativeDenied:true},{noNativeCheck:true},{disabledButton:true},{staleSelection:true},{dialog:true}]) {
    await test('direct speed ignores UI state '+JSON.stringify(options),async()=>{
      const f=fixture(options);f.ui.findOpen=()=>{throw Error('must not inspect UI');};
      const result=await f.run(f.api.speedUp({}));
      assert.equal(result.confirmed,true);assert.equal(result.mode,'direct');
      assert.equal(f.sent.length,1);assert.equal(f.sent[0].fn,f.rpc.moveSpeedUp);
      assert.deepEqual(JSON.parse(JSON.stringify(f.sent[0].params)),{warId:7});
    });
  }
  await test('slow explicit service receipt is accepted',async()=>{
    const f=fixture({delay:2200});const r=await f.run(f.api.speedUp({max_times:3}));
    assert.equal(r.confirmed,true);assert(r.trace.some(x=>x.step==='rpc.settled'));
  });
  await test('timeout latches uncertain; no retry or unsafe reset while request in flight',async()=>{
    const f=fixture({delay:20000}); const r=await f.run(f.api.speedUp({}));
    assert.equal(r.status,'uncertain'); const n=f.sent.length;
    assert.equal((await f.run(f.api.speedUp({}))).status,'uncertain');
    assert.equal(f.sent.length,n); assert.equal((await f.run(f.api.reset())).ok,false);
  });
  await test('arrival/start/from sync changes retain budget; max_times enforced in JS',async()=>{
    const f=fixture({changeStart:true});
    const result=await f.run(f.api.speedUp({max_times:1}));
    assert.equal(result.times,1);
    assert.equal(result.trace.find(x=>x.step==='speed.preflight').values.remaining,400000);
    const march=await f.run(f.api.march()); assert.equal(march.speed_up.times,1);
    assert.equal((await f.run(f.api.speedUp({max_times:1}))).status,'waiting');
    assert.equal(f.sent.length,1);
    f.me.state=1; await f.run(f.api.march()); f.me.state=2;
    assert.equal((await f.run(f.api.march())).speed_up.times,0);
  });
  for (const opt of [{networkError:true},{malformed:true}]) {
    await test('ambiguous outcome stops '+JSON.stringify(opt),async()=>{
      const f=fixture(opt);assert.equal((await f.run(f.api.speedUp({}))).status,'uncertain');
      const n=f.sent.length; await f.run(f.api.speedUp({})); assert.equal(f.sent.length,n);
    });
  }
  await test('definite speed rejection waits instead of permanently stopping',async()=>{
    const f=fixture({reject:true});const r=await f.run(f.api.speedUp({}));
    assert.equal(r.status,'retry_later');assert.ok(r.message.includes('7'));
    assert.equal((await f.run(f.api.speedUp({}))).status,'waiting');assert.equal(f.sent.length,1);
  });
  for (const opt of [{items:0},{itemThrows:true},{noClock:true}]) {
    await test('invalid prerequisites never send '+JSON.stringify(opt),async()=>{
      const f=fixture(opt);const m=await f.run(f.api.march()); assert.equal(m.speed_up.available,false);
      assert.equal((await f.run(f.api.speedUp({}))).ok,false);assert.equal(f.sent.length,0);
    });
  }
  await test('correct rendered target and current threshold permit challenge',async()=>{
    const f=fixture();f.me.state=1; const r=await f.run(f.api.attack({roleId:2,power_ratio:100}));
    assert.equal(r.dispatched,true);assert.equal(r.roleId,2);
  });
  await test('direct attack does not depend on recycled UI row',async()=>{
    const f=fixture({wrongRow:true});f.me.state=1;
    assert.equal((await f.run(f.api.attack({roleId:2}))).dispatched,true);assert.equal(f.sent[0].params.targetId,2);
  });
  await test('direct request targets explicit role despite UI recycling',async()=>{
    const f=fixture({rebindDuringCheck:true});f.me.state=1;
    assert.equal((await f.run(f.api.attack({roleId:2}))).dispatched,true);assert.equal(f.sent[0].params.targetId,2);
  });
  await test('threshold recheck prevents stale or over-limit target',async()=>{
    const f=fixture();f.me.state=1;
    assert.equal((await f.run(f.api.attack({roleId:2,power_limit:400}))).ok,false);assert.equal(f.sent.length,0);
  });
  for(const remain of [7999,8000,9000,10000,10001]) {
    await test('direct speed boundary '+remain+'ms',async()=>{
      const f=fixture();f.move.arrive=100000+remain;
      const r=await f.run(f.api.speedUp({}));assert.equal(r.ok,remain>=8000);
      assert.equal(f.sent.length,remain>=8000?1:0);
      if(remain>=8000)assert.equal(r.final_attempt,remain<=10000);
    });
  }
  for(const state of [0,2,3,4,5]) {
    await test('non-idle state never challenges '+state,async()=>{
      const f=fixture();f.me.state=state;
      assert.equal((await f.run(f.api.attack({roleId:2}))).ok,false);
      assert.equal(f.sent.length,0);
    });
  }
  for(const change of ['sameSide','selfAbsent','targetAbsent','unknownPower','equalPower','lowerCap']) {
    await test('attack eligibility blocks '+change,async()=>{
      const f=fixture();f.me.state=1;
      if(change==='sameSide')f.enemy.lId=f.me.lId;
      if(change==='selfAbsent')f.data.buildings.get('1_1').members.delete(1);
      if(change==='targetAbsent')f.data.buildings.get('1_1').members.delete(2);
      if(change==='unknownPower'){f.enemy.planPower=[0];f.enemy.power=0;}
      if(change==='equalPower'){f.enemy.planPower=[1000];f.enemy.power=1000;}
      const result=await f.run(f.api.attack({roleId:2,power_limit:change==='lowerCap'?500:0}));
      assert.equal(result.ok,false);assert.equal(f.sent.length,0);
    });
  }
  await test('flag reading sorts synchronized members without sending RPC',async()=>{
    const f=fixture();f.me.flagId=3;f.enemy.flagId=4;
    f.module.seasonBattleFlagData={getFlagConfig:id=>({name:'战旗'+id})};
    const flags=await f.run(f.api.flags());
    assert.equal(flags.source,'season_map');assert.equal(flags.groups[0].members[0].roleId,1);
    assert.equal(flags.groups[0].members[0].flag,'战旗3');assert.equal(f.sent.length,0);
  });
  for(const mode of ['visible','unrendered','inactive','recycled','notStealth']) {
    await test('stealth marker respects rendered UI '+mode,async()=>{
      const f=fixture({unrendered:mode==='unrendered'});f.enemy.ext=new Map([[4,mode==='notStealth'?0:1]]);
      f.ui.open(f.uiConfig.SeasonQueueDetailUI,{buildingX:1,buildingY:1});
      if(mode==='inactive')f.row.activeInHierarchy=false;
      if(mode==='recycled')f.cell.lab_name.string='other role';
      const result=await f.run(f.api.marks({on:true}));
      assert.equal(result.marked,mode==='visible'?1:0);assert.equal(f.sent.length,0);
      await f.run(f.api.stop());assert.equal(f.row.children.length,0);
    });
  }
  await test('hot upgrade preserves action budgets and replaces stale script',async()=>{
    const f=fixture();await f.run(f.api.speedUp({max_times:1}));
    f.api.version='old-fixture';
    await f.run(vm.runInNewContext('(async()=>{'+source+'})()',f.context));
    const updated=f.context.e0e1Season;
    assert.equal(updated.version,'2027-01-02-bloodmoon-fight-first-v70');assert.notEqual(updated,f.api);
    assert.equal((await f.run(updated.march())).speed_up.times,1);
    assert.equal((await f.run(updated.speedUp({max_times:1}))).ok,false);
    assert.equal(f.sent.length,1);
  });
  await test('hot upgrade refuses unresolved outcome without resetting old script',async()=>{
    const f=fixture({networkError:true});await f.run(f.api.speedUp({}));f.api.version='old-fixture';
    await assert.rejects(f.run(vm.runInNewContext('(async()=>{'+source+'})()',f.context)),/旧血月脚本/);
    assert.equal(f.context.e0e1Season,f.api);
    assert.equal((await f.run(f.api.diagnose())).uncertain,true);
  });
  await test('native and custom speed intervals use dispatch time',async()=>{
    const f=fixture();assert.equal((await f.run(f.api.speedUp({}))).confirmed,true);
    assert.equal((await f.run(f.api.speedUp({}))).status,'waiting');
    assert.equal((await f.run(f.api.march())).speed_up.interval_seconds,30);
    await f.run(new Promise(r=>f.context.setTimeout(r,1000)));
    assert.equal((await f.run(f.api.speedUp({interval_seconds:1}))).confirmed,true);
    assert.equal(f.sent.length,2);
  });
  await test('fractional speed interval preserves the millisecond dispatch boundary',async()=>{
    const f=fixture();
    assert.equal((await f.run(f.api.speedUp({interval_seconds:0.25}))).confirmed,true);
    const first=await f.run(f.api.march({interval_seconds:0.25}));
    assert.equal(first.speed_up.interval_seconds,0.25);
    const wait=first.speed_up.cool_down_until-first.server_now;
    assert(wait>0);
    await f.run(new Promise(r=>f.context.setTimeout(r,wait-1)));
    assert.equal((await f.run(f.api.speedUp({interval_seconds:0.25}))).status,'waiting');
    assert.equal(f.sent.length,1);
    await f.run(new Promise(r=>f.context.setTimeout(r,1)));
    assert.equal((await f.run(f.api.speedUp({interval_seconds:0.25}))).confirmed,true);
    assert.equal(f.sent.length,2);
  });
  await test('final window rejection is attempted once and does not affect next march',async()=>{
    const options={reject:true};const f=fixture(options);f.move.arrive=109000;
    assert.equal((await f.run(f.api.speedUp({interval_seconds:1}))).status,'retry_later');
    await f.run(new Promise(r=>f.context.setTimeout(r,1000)));f.move.arrive=109500;
    assert.equal((await f.run(f.api.speedUp({interval_seconds:1}))).status,'waiting');assert.equal(f.sent.length,1);
    f.me.state=1;await f.run(f.api.march());f.me.state=2;f.move.arrive=500000;options.reject=false;
    assert.equal((await f.run(f.api.speedUp({interval_seconds:1}))).confirmed,true);assert.equal(f.sent.length,2);
  });









  await test('native battle timer supports 200ms preparation without premature request',async()=>{
    const f=fixture({battleRemainingMs:200});f.me.state=3;
    const snapshot=await f.run(f.api.candidates());
    assert.equal(snapshot.battle_end_time-snapshot.server_now,200);
    assert.equal((await f.run(f.api.attack({roleId:2}))).ok,false);assert.equal(f.sent.length,0);
  });

  await test('arrival lead uses destination queue and permits pre-arrival request at exact boundary',async()=>{
    const f=fixture();f.move.arrive=100401;
    f.data.buildings.set('2_2',{members:new Set([2])});
    f.data.buildings.get('1_1').members=new Set([1]);
    const reads=[];
    f.module.getBuildingOpSnapshot=(x,y)=>{reads.push([x,y]);return {attackQueue:x===2&&y===2?[{role:f.enemy,arriveAt:0}]:[],defenseQueue:[]};};
    assert.equal((await f.run(f.api.candidates({compact:true,lead_ms:400,dynamic_lead:true}))).early_attack,false);
    assert.equal((await f.run(f.api.attack({roleId:2,lead_ms:400,dynamic_lead:true}))).request_sent,false);
    await f.run(new Promise(r=>f.context.setTimeout(r,1)));
    const snapshot=await f.run(f.api.candidates({compact:true,lead_ms:400,dynamic_lead:true}));
    assert.equal(snapshot.early_kind,'arrival');assert.equal(snapshot.node.x,2);
    assert.equal(snapshot.attack[0].attackable,true);
    assert.equal((await f.run(f.api.attack({roleId:2,lead_ms:400,dynamic_lead:true}))).dispatched,true);
    assert.equal(f.sent.length,1);assert(reads.some(p=>p[0]===2&&p[1]===2));
    assert.equal(f.me.state,2);assert.equal(f.data.buildings.get('2_2').members.has(1),false);
  });
  await test('shared zero lead disables both early windows and missing clock prevents early dispatch',async()=>{
    for(const phase of [2,3]){
      const f=fixture();f.me.state=phase;f.move.arrive=100100;
      f.module.getTimerByRole=()=>({startTime:99000,endTime:100100});
      assert.equal((await f.run(f.api.candidates({lead_ms:0}))).early_attack,false);
      assert.equal((await f.run(f.api.attack({roleId:2,lead_ms:0}))).request_sent,false);
    }
    const f=fixture({noClock:true});f.move.arrive=100100;
    assert.equal((await f.run(f.api.attack({roleId:2,lead_ms:400,dynamic_lead:true}))).request_sent,false);
  });
  await test('early requests retain qualification and use current destination after the bridge',async()=>{
    for(const kind of ['sameSide','targetAbsent','moving','unknownPower']){
      const f=fixture();f.move.arrive=100300;f.data.buildings.set('2_2',{members:new Set([2])});
      if(kind==='sameSide')f.enemy.lId=10;
      if(kind==='targetAbsent')f.data.buildings.get('2_2').members.clear();
      if(kind==='moving')f.enemy.state=2;
      if(kind==='unknownPower'){f.enemy.power=0;f.enemy.planPower=[0];}
      assert.equal((await f.run(f.api.attack({roleId:2,lead_ms:400,dynamic_lead:true}))).request_sent,false);
      assert.equal(f.sent.length,0);
    }
    const f=fixture();f.move.arrive=100300;f.data.buildings.set('2_2',{members:new Set([2])});
    assert.equal((await f.run(f.api.candidates({lead_ms:400}))).early_kind,'arrival');
    f.move.to={x:9,y:9}; // State changed while Python would be crossing the bridge.
    assert.equal((await f.run(f.api.attack({roleId:2,lead_ms:400,dynamic_lead:true}))).request_sent,false);
  });

  await test('expired arrival record no longer blocks a resident idle target',async()=>{
    const f=fixture();f.me.state=1;
    f.module.getBuildingOpSnapshot=()=>({attackQueue:[{role:f.enemy,arriveAt:99999}],defenseQueue:[]});
    assert.equal((await f.run(f.api.candidates())).attack[0].attackable,true);
    assert.equal((await f.run(f.api.attack({roleId:2}))).dispatched,true);
  });
  await test('incoming target is eligible only within shared lead and on this node',async()=>{
    const f=fixture();f.me.state=1;f.enemy.state=2;
    f.data.buildings.get('1_1').members.delete(2);
    const move={id:2,from:{x:9,y:9},to:{x:1,y:1},start:90000,arrive:100401};
    f.data.moveInfos.set(2,move);
    f.module.getBuildingOpSnapshot=()=>({attackQueue:[{role:f.enemy,arriveAt:move.arrive}],defenseQueue:[]});
    assert.equal((await f.run(f.api.candidates({lead_ms:400,dynamic_lead:true}))).attack[0].attackable,false);
    await f.run(new Promise(r=>f.context.setTimeout(r,1)));
    assert.equal((await f.run(f.api.candidates({lead_ms:400,dynamic_lead:true}))).attack[0].incoming,true);
    assert.equal((await f.run(f.api.candidates({lead_ms:0}))).attack[0].attackable,false);
    move.to={x:2,y:2};
    assert.equal((await f.run(f.api.attack({roleId:2,lead_ms:400,dynamic_lead:true}))).request_sent,false);
    move.to={x:1,y:1};
    assert.equal((await f.run(f.api.attack({roleId:2,lead_ms:400,dynamic_lead:true}))).dispatched,true);
  });
  await test('incoming dispatch yields to fresh legal resident but not an over-limit resident',async()=>{
    const f=fixture();f.me.state=1;f.enemy.state=2;
    f.data.buildings.get('1_1').members.delete(2);
    const move={id:2,to:{x:1,y:1},start:90000,arrive:100300};f.data.moveInfos.set(2,move);
    const resident={id:3,lId:20,state:1,power:400,planPower:[400]};
    f.data.roles.set(3,resident);f.data.buildings.get('1_1').members.add(3);
    f.module.getBuildingOpSnapshot=()=>({attackQueue:[{role:f.enemy,arriveAt:move.arrive},{role:resident,arriveAt:0}],defenseQueue:[]});
    assert.equal((await f.run(f.api.attack({roleId:2,lead_ms:400,dynamic_lead:true}))).request_sent,false);
    resident.power=2000;resident.planPower=[2000];
    assert.equal((await f.run(f.api.attack({roleId:2,lead_ms:400,dynamic_lead:true}))).dispatched,true);
  });


  await test('visible resident stealth role remains attackable without changing visibility',async()=>{
    const f=fixture();f.me.state=1;f.enemy.ext=new Map([[4,1]]);
    const snapshot=await f.run(f.api.candidates());
    assert.equal(snapshot.attack[0].stealth,true);assert.equal(snapshot.attack[0].attackable,true);
    f.ui.findOpen=()=>{throw Error('must not require UI');};
    assert.equal((await f.run(f.api.attack({roleId:2}))).dispatched,true);
    assert.equal(f.enemy.ext.get(4),1);
  });
  await test('map sidebar uses its own cell type without opening full queue',async()=>{
    const f=fixture();f.enemy.ext=new Map([[4,1]]);
    f.op._attackEntries=[{role:f.enemy}];f.op.list_attack={getItemByListId:()=>f.row};
    f.cell.lab_name=undefined;
    f.cell.head={node:{getChildByName:name=>name==='nd_sneath'?{active:true}:null}};
    const result=await f.run(f.api.marks({on:true}));assert.equal(result.marked,1);
    assert.equal(f.ui.findOpen(f.uiConfig.SeasonQueueDetailUI),null);assert.equal(f.sent.length,0);
    assert.equal((await f.run(f.api.diagnose())).marks_enabled,true);
    await f.run(f.api.stop());assert.equal(f.row.children.length,0);
  });
  await test('flag probe uses queue base power instead of combined power',async()=>{
    const f=fixture();f.me.power=2000;f.me.planPower=[800,1200];f.enemy.power=1500;f.enemy.planPower=[1000,500];
    f.enemy.lId=f.me.lId;
    const result=await f.run(f.api.flags());const members=result.groups[0].members;
    assert.equal(members[0].roleId,2);assert.equal(members[0].power,1000);
    assert.equal(members[0].season_power,500);assert.equal(members[0].total_power,1500);
    delete f.enemy.planPower;
    const next=await f.run(f.api.flags());assert.equal(next.groups[0].members.find(r=>r.roleId===2).power,null);
  });
  await test('unsent arrival and missing clock recover without permanent rejection',async()=>{
    for(const options of [{noClock:true},{}]){
      const f=fixture(options);if(!options.noClock)f.me.state=1;
      const r=await f.run(f.api.speedUp({}));
      assert(['waiting','unavailable'].includes(r.status));assert.equal(r.request_sent,false);
      assert.equal(f.sent.length,0);assert.equal((await f.run(f.api.diagnose())).uncertain,false);
      options.noClock=false;f.me.state=2;
      assert.equal((await f.run(f.api.speedUp({}))).confirmed,true);
    }
  });


  await test('reveal restores native march and route data and stop restores original filter',async()=>{
    const f=fixture();f.me.state=1;f.enemy.ext=new Map([[4,1]]);f.enemy.state=2;
    const hidden={id:2,from:{x:3,y:4},to:{x:5,y:6},start:90000,arrive:200000};
    f.data.moveInfos.set(2,hidden);
    assert.equal((await f.run(f.api.candidates())).attack.length,0);
    if(originalMarchUpdate)assert.equal(f.renderMarches().some(row=>row.marchId===2),false);
    const result=await f.run(f.api.marks({on:true}));assert.equal(result.routes_enabled,true);
    assert.equal(f.scene._dirtyMarch,true);
    assert.equal((await f.run(f.api.candidates())).attack.length,1);
    assert.equal((await f.run(f.api.candidates())).attack[0].attackable,false);
    if(originalMarchUpdate){
      const march=f.renderMarches().find(row=>row.marchId===2).march;
      assert.deepEqual(march.from,{x:3,y:4});assert.deepEqual(march.to,{x:5,y:6});
      assert.equal(march.startTime,90000);assert.equal(march.endTime,200000);
      assert.equal(march.player.isStealth,true);assert.equal(march.player.roleId,2);
    }
    assert.equal(f.enemy.ext.get(4),1);assert.equal(f.data.moveInfos.get(2),hidden);
    await f.run(f.api.stop());
    assert.equal(f.helper.shouldHideStealthMarch,f.originalHide);
    assert.equal(f.scene._dirtyMarch,true);assert.equal(f.intervals.size,0);
    if(originalMarchUpdate)assert.equal(f.renderMarches().some(row=>row.marchId===2),false);
    assert.equal((await f.run(f.api.diagnose())).routes_enabled,false);assert.equal(f.sent.length,0);
  });
  await test('reveal refreshes a replacement scene and hot upgrade restores hooks without stacking',async()=>{
    const f=fixture();await f.run(f.api.marks({on:true}));const oldHook=f.helper.shouldHideStealthMarch;
    const next={sourceMap:{},_dirtyMarch:false};f.module.getSeasonMap=()=>next;
    for(const fn of f.intervals.values())fn();assert.equal(next._dirtyMarch,true);
    f.api.version='old-fixture';await f.run(vm.runInNewContext('(async()=>{'+source+'})()',f.context));
    assert.equal(f.helper.shouldHideStealthMarch,f.originalHide);
    const api=f.context.e0e1Season;await f.run(api.marks({on:true}));
    assert.notEqual(f.helper.shouldHideStealthMarch,oldHook);assert.equal(f.intervals.size,1);
    await f.run(api.marks({on:false}));assert.equal(f.helper.shouldHideStealthMarch,f.originalHide);
    assert.equal(f.intervals.size,0);
  });
  await test('route reveal tolerates native map getter throwing outside the battlefield',async()=>{
    const f=fixture();f.module.getSeasonMap=()=>{throw Error('season_map is absent');};
    assert.equal((await f.run(f.api.marks({on:true}))).routes_enabled,true);
    for(const fn of f.intervals.values())fn();
    const info=await f.run(f.api.diagnose());assert.equal(info.ok,true);
    assert.equal(info.rendered_marches,0);assert.equal(info.mark_error,null);
    await f.run(f.api.stop());assert.equal(f.helper.shouldHideStealthMarch,f.originalHide);
  });
  function controlledFixture(options={}) {
    const f=fixture(options);f.me.state=1;const packets=[];
    f.module.startPVPBattle=params=>new Promise((resolve,reject)=>packets.push({params,resolve,reject}));
    return {...f,packets};
  }
  async function advance(f,ms){await f.run(new Promise(r=>f.context.setTimeout(r,ms)));await f.run(new Promise(r=>f.context.setTimeout(r,0)));}
  await test('pipeline dispatch returns immediately and sends N while first packet is unresolved',async()=>{
    const f=controlledFixture();
    const first=await f.run(f.api.attack({roleId:2}));
    assert.equal(first.dispatched,true);assert.equal(f.context.Date.now(),100000);
    for(let n=0;n<3;n++){await advance(f,200);assert.equal((await f.run(f.api.attack({roleId:2}))).dispatched,true);}
    assert.equal(f.packets.length,4);
    const snapshot=await f.run(f.api.candidates());
    assert(snapshot.attack_requests.every(r=>r.status==='sent'));
    assert.equal((await f.run(f.api.diagnose())).pending,false);
    assert.equal((await f.run(f.api.diagnose())).outstanding,4);
  });
  await test('Nth response first then first rejection cannot stop dispatch or rewrite selection',async()=>{
    const f=controlledFixture();
    for(let n=0;n<3;n++){if(n)await advance(f,200);await f.run(f.api.attack({roleId:2}));}
    f.packets[2].resolve({err:null,resp:{}});await f.run(f.api.candidates());
    f.packets[0].resolve({err:{code:7,error:'old rejection'},resp:{}});
    const snapshot=await f.run(f.api.candidates());
    assert.equal(snapshot.attack_requests[0].status,'rejected');
    assert.equal(snapshot.attack_requests[2].status,'accepted');
    assert.equal(snapshot.attack_last_rejection,null);
    assert.equal(snapshot.attack[0].retry_deferred,false);
    assert.equal(snapshot.battles,0);
    await advance(f,200);
    assert.equal((await f.run(f.api.attack({roleId:2}))).dispatched,true);
  });
  await test('timeouts network errors and malformed old responses never latch attack uncertainty',async()=>{
    const f=controlledFixture();await f.run(f.api.attack({roleId:2}));
    await advance(f,8000);
    assert.equal((await f.run(f.api.candidates())).attack_requests[0].status,'timeout');
    assert.equal((await f.run(f.api.attack({roleId:2}))).dispatched,true);
    f.packets[0].resolve({err:{code:7},resp:{}});f.packets[1].reject(new Error('old network failure'));
    await f.run(f.api.candidates());await advance(f,200);
    assert.equal((await f.run(f.api.attack({roleId:2}))).dispatched,true);
    f.packets[2].resolve({});await f.run(f.api.candidates());await advance(f,200);
    assert.equal((await f.run(f.api.attack({roleId:2}))).dispatched,true);
    const snapshot=await f.run(f.api.candidates());
    assert.equal(snapshot.attack_requests[0].status,'late_rejected');
    assert.equal(snapshot.attack_requests[1].status,'network_error');
    assert.equal(snapshot.attack_requests[2].status,'malformed');
    assert.equal((await f.run(f.api.diagnose())).uncertain,false);
  });
  await test('accepted response is not battle entry and does not stop next packet',async()=>{
    const f=controlledFixture();await f.run(f.api.attack({roleId:2}));
    f.packets[0].resolve({err:null,resp:{}});await f.run(f.api.candidates());
    await advance(f,200);
    assert.equal((await f.run(f.api.attack({roleId:2}))).dispatched,true);
    assert.equal((await f.run(f.api.candidates())).battles,0);
  });
  await test('actual battle entry ends burst then shared local timer opens next burst',async()=>{
    const f=controlledFixture();await f.run(f.api.attack({roleId:2}));
    f.me.state=3;f.module.getTimerByRole=()=>({startTime:100000,endTime:200000});
    const started=await f.run(f.api.candidates({lead_ms:400,compact:true}));
    assert.equal(started.entered_battle,true);assert.equal(started.battles,1);
    assert.equal((await f.run(f.api.attack({roleId:2,lead_ms:400,dynamic_lead:true}))).request_sent,false);
    await advance(f,99700);
    const next=await f.run(f.api.candidates({lead_ms:400,compact:true}));
    assert.equal(next.early_kind,'battle');assert.equal(next.entered_battle,false);
    assert.equal((await f.run(f.api.attack({roleId:2,lead_ms:400,dynamic_lead:true}))).dispatched,true);
    assert.equal(f.packets.length,2);
    f.packets[0].resolve({err:{code:7},resp:{}});
    assert.equal((await f.run(f.api.candidates({lead_ms:400,dynamic_lead:true}))).attack_last_rejection,null);
  });
  await test('latest rejection deprioritizes its target without awaiting any older packet',async()=>{
    const f=controlledFixture();await f.run(f.api.attack({roleId:2,lead_ms:400,dynamic_lead:true}));
    const next={id:3,lId:20,state:1,power:300,planPower:[300]};
    f.data.roles.set(3,next);f.data.buildings.get('1_1').members.add(3);
    f.module.getBuildingOpSnapshot=()=>({attackQueue:[{role:f.enemy,arriveAt:0},{role:next,arriveAt:0}],defenseQueue:[]});
    await advance(f,100);
    f.packets[0].resolve({err:{code:350018},resp:{}});
    const snapshot=await f.run(f.api.candidates({lead_ms:400,dynamic_lead:true}));
    assert.equal(snapshot.attack_last_rejection.seq,1);
    assert.equal((await f.run(f.api.attack({roleId:3,lead_ms:400,dynamic_lead:true}))).dispatched,true);
    assert.equal(f.context.Date.now(),100100);
    assert.equal(f.packets.length,2);
  });
  await test('each packet rechecks target and empty queue never dispatches a stale target',async()=>{
    const f=controlledFixture();await f.run(f.api.attack({roleId:2}));
    await advance(f,200);f.data.buildings.get('1_1').members.delete(2);
    assert.equal((await f.run(f.api.attack({roleId:2}))).request_sent,false);
    f.data.buildings.get('1_1').members.add(2);f.enemy.state=2;
    f.data.moveInfos.set(2,{id:2,to:{x:1,y:1},arrive:100500});
    assert.equal((await f.run(f.api.attack({roleId:2,lead_ms:400,dynamic_lead:true}))).dispatched,true);
    f.data.moveInfos.get(2).to={x:9,y:9};await advance(f,200);
    assert.equal((await f.run(f.api.attack({roleId:2,lead_ms:400,dynamic_lead:true}))).request_sent,false);
    assert.equal(f.packets.length,2);
  });
  await test('speed uncertainty does not block independent freshly qualified attack packets',async()=>{
    const f=fixture({networkError:true});await f.run(f.api.speedUp({}));
    assert.equal((await f.run(f.api.diagnose())).uncertain,true);
    f.me.state=1;
    assert.equal((await f.run(f.api.attack({roleId:2}))).dispatched,true);
  });
  await test('UI end-time correction does not invent another battle or end the active burst',async()=>{
    const f=controlledFixture();await f.run(f.api.attack({roleId:2}));
    f.me.state=3;let end=200000;
    f.module.getTimerByRole=()=>({startTime:100000,endTime:end});
    assert.equal((await f.run(f.api.candidates())).battles,1);
    end=210000;
    const corrected=await f.run(f.api.candidates());
    assert.equal(corrected.entered_battle,false);assert.equal(corrected.battles,1);
  });
  await test('10-second latency average matches each request even when replies arrive out of order',async()=>{
    const f=controlledFixture();await f.run(f.api.attack({roleId:2}));
    await advance(f,200);await f.run(f.api.attack({roleId:2}));
    await advance(f,100);f.packets[1].resolve({err:null,resp:{}});await f.run(f.api.candidates());
    await advance(f,100);f.packets[0].resolve({err:{code:7},resp:{}});
    const snapshot=await f.run(f.api.candidates({lead_ms:400,dynamic_lead:true}));
    assert.equal(snapshot.attack_latency.sample_count,2);
    assert.equal(snapshot.attack_latency.mean_rtt_ms,250);
    assert.equal(snapshot.attack_latency.mean_one_way_ms,125);
    assert.equal(snapshot.effective_lead_ms,125);
    assert.equal(snapshot.attack_last_rejection,null);
    f.me.state=2;f.move.arrive=f.context.Date.now()+126;
    assert.equal((await f.run(f.api.candidates({lead_ms:400,dynamic_lead:true}))).early_attack,false);
    await advance(f,1);
    assert.equal((await f.run(f.api.candidates({lead_ms:400,dynamic_lead:true}))).early_kind,'arrival');
    f.me.state=3;const end=f.context.Date.now()+126;
    f.module.getTimerByRole=()=>({startTime:99000,endTime:end});
    assert.equal((await f.run(f.api.candidates({lead_ms:400,dynamic_lead:true}))).early_attack,false);
    await advance(f,1);
    assert.equal((await f.run(f.api.candidates({lead_ms:400,dynamic_lead:true}))).early_kind,'battle');
    f.me.state=1;f.enemy.state=2;f.data.buildings.get('1_1').members.delete(2);
    f.data.moveInfos.set(2,{id:2,to:{x:1,y:1},arrive:f.context.Date.now()+126});
    assert.equal((await f.run(f.api.candidates({lead_ms:400,dynamic_lead:true}))).attack[0].incoming,false);
    await advance(f,1);
    assert.equal((await f.run(f.api.candidates({lead_ms:400,dynamic_lead:true}))).attack[0].incoming,true);
    assert.equal((await f.run(f.api.candidates({lead_ms:0}))).attack[0].incoming,false);
  });
  await test('latency samples expire exactly 10 seconds after their reply and fall back to configured lead',async()=>{
    const f=controlledFixture();await f.run(f.api.attack({roleId:2}));
    await advance(f,101);f.packets[0].resolve({err:null,resp:{}});await f.run(f.api.candidates());
    assert.equal((await f.run(f.api.candidates({lead_ms:400,dynamic_lead:true}))).effective_lead_ms,51);
    await advance(f,9999);
    assert.equal((await f.run(f.api.candidates())).attack_latency.sample_count,1);
    await advance(f,1);
    const expired=await f.run(f.api.candidates({lead_ms:400,dynamic_lead:true}));
    assert.equal(expired.attack_latency.sample_count,0);assert.equal(expired.effective_lead_ms,400);
    assert.equal(expired.attack_latency.mean_rtt_ms,null);
  });
  await test('missing malformed and network-error replies are not latency samples; valid late reply is',async()=>{
    const f=controlledFixture();await f.run(f.api.attack({roleId:2}));
    await advance(f,200);f.packets[0].reject(new Error('network'));
    await f.run(f.api.attack({roleId:2}));f.packets[1].resolve({});
    assert.equal((await f.run(f.api.candidates())).attack_latency.sample_count,0);
    await advance(f,200);await f.run(f.api.attack({roleId:2}));
    await advance(f,9000);
    assert.equal((await f.run(f.api.candidates())).attack_latency.sample_count,0);
    f.packets[2].resolve({err:null,resp:{}});
    const late=await f.run(f.api.candidates({lead_ms:400,dynamic_lead:true}));
    assert.equal(late.attack_latency.sample_count,1);assert.equal(late.effective_lead_ms,4500);
    assert.equal((await f.run(f.api.candidates({lead_ms:0}))).effective_lead_ms,0);
    assert.equal((await f.run(f.api.diagnose())).uncertain,false);
  });
  await test('latency uses monotonic clock independently of wall-clock movement',async()=>{
    const f=controlledFixture();let tick=100;f.context.performance={now:()=>tick};
    await f.run(f.api.attack({roleId:2}));await advance(f,200);tick=350;
    f.packets[0].resolve({err:null,resp:{}});
    assert.equal((await f.run(f.api.candidates())).attack_latency.mean_rtt_ms,250);
    await advance(f,20000);
    assert.equal((await f.run(f.api.candidates())).attack_latency.sample_count,1);
    tick=10350;
    assert.equal((await f.run(f.api.candidates())).attack_latency.sample_count,0);
  });
  await test('latency window includes all replies independently of the packet diagnostic ring size',async()=>{
    const f=controlledFixture();let current;
    f.module.getBuildingOpSnapshot=()=>({attackQueue:[{role:current,arriveAt:0}],defenseQueue:[]});
    for(let id=2;id<152;id++){
      current={id,lId:20,state:1,power:300,planPower:[300]};
      f.data.roles.set(id,current);f.data.buildings.get('1_1').members.add(id);
      assert.equal((await f.run(f.api.attack({roleId:id}))).dispatched,true);
    }
    await advance(f,100);for(const packet of f.packets)packet.resolve({err:null,resp:{}});
    const snapshot=await f.run(f.api.candidates({lead_ms:400,dynamic_lead:true}));
    assert.equal(snapshot.attack_latency.sample_count,150);
    assert.equal(snapshot.effective_lead_ms,50);
  });

  await test('dynamic lead is opt-in and toggles immediately without discarding samples',async()=>{
    const f=controlledFixture();await f.run(f.api.attack({roleId:2}));
    await advance(f,100);f.packets[0].resolve({err:null,resp:{}});
    const disabled=await f.run(f.api.candidates({lead_ms:400}));
    assert.equal(disabled.effective_lead_ms,400);
    assert.equal(disabled.attack_latency.mean_one_way_ms,50);
    assert.equal((await f.run(f.api.candidates({lead_ms:400,dynamic_lead:true}))).effective_lead_ms,50);
    assert.equal((await f.run(f.api.candidates({lead_ms:400,dynamic_lead:false}))).effective_lead_ms,400);
    await advance(f,100);f.me.state=2;f.data.moveInfos.set(1,{to:{x:1,y:1},arrive:100400});
    assert.equal((await f.run(f.api.attack({roleId:2,lead_ms:400,dynamic_lead:true}))).request_sent,false);
    assert.equal((await f.run(f.api.attack({roleId:2,lead_ms:400,dynamic_lead:false}))).dispatched,true);
  });

  await test('JS dispatch has no second cadence or response barrier',async()=>{
    const f=controlledFixture();
    assert.equal((await f.run(f.api.attack({roleId:2}))).dispatched,true);
    assert.equal((await f.run(f.api.attack({roleId:2}))).dispatched,true);
    assert.equal(f.packets.length,2); // The Python loop alone owns y; neither reply has arrived.
    assert.equal(f.context.Date.now(),100000);
  });

  await test('incoming target never bypasses a legal resident due to recent dispatch or rejection',async()=>{
    const f=controlledFixture();await f.run(f.api.attack({roleId:2,lead_ms:400}));
    const incoming={id:3,lId:20,state:2,power:300,planPower:[300]};
    f.data.roles.set(3,incoming);f.data.moveInfos.set(3,{to:{x:1,y:1},arrive:100150});
    f.module.getBuildingOpSnapshot=()=>({attackQueue:[{role:f.enemy,arriveAt:0},{role:incoming,arriveAt:100150}],defenseQueue:[]});
    await advance(f,100);f.packets[0].resolve({err:{code:7},resp:{}});
    const blocked=await f.run(f.api.attack({roleId:3,lead_ms:400}));
    assert.equal(blocked.request_sent,false);assert.equal(f.packets.length,1);
    f.data.buildings.get('1_1').members.delete(2);
    assert.equal((await f.run(f.api.attack({roleId:3,lead_ms:400}))).dispatched,true);
  });

  await test('one local queue snapshot per dispatch with no repeated eligibility pass',async()=>{
    const f=controlledFixture();let reads=0,checks=0;
    const snapshot=f.module.getBuildingOpSnapshot,canAttack=f.module.canAttack;
    f.module.getBuildingOpSnapshot=(...args)=>{reads++;return snapshot(...args);};
    f.module.canAttack=(...args)=>{checks++;return canAttack.apply(f.module,args);};
    assert.equal((await f.run(f.api.attack({roleId:2}))).dispatched,true);
    assert.equal(reads,1);assert.equal(checks,1);
    assert.equal(f.context.Date.now(),100000);assert.equal(f.packets.length,1);
  });


  function autoConfig(attack={},speed_up={},extra={}) {
    return {enabled:true,attack:{enabled:true,mode:'predictive',lead_ms:400,interval_ms:200,...attack},
      speed_up:{enabled:false,...speed_up},...extra};
  }
  await test('event mode never predicts self arrival, target arrival or battle completion',async()=>{
    for(const phase of ['selfArrival','targetArrival','battleEnd']){
      const f=controlledFixture();
      if(phase==='selfArrival'){
        f.me.state=2;f.move.arrive=100001;
        f.data.buildings.set('2_2',{members:new Set([2])});
      }else if(phase==='targetArrival'){
        f.enemy.state=2;f.data.buildings.get('1_1').members.delete(2);
        f.data.moveInfos.set(2,{to:{x:1,y:1},arrive:100001});
      }else{
        f.me.state=3;f.module.getTimerByRole=()=>({startTime:90000,endTime:100001});
      }
      const config=autoConfig({lead_ms:10000,dynamic_lead:true,interval_ms:1});
      delete config.attack.mode;
      await f.run(f.api.automationConfigure(config));
      await advance(f,1000);assert.equal(f.packets.length,0,phase);
      assert.equal((await f.run(f.api.automationEvents())).effective_lead_ms,0);
      f.me.state=1;f.me.position={x:1,y:1};f.enemy.state=1;
      f.data.buildings.get('1_1').members.add(2);f.data.moveInfos.delete(2);
      f.signals.buildingUpdated.emit();f.signals.roleUpdated.emit();
      await advance(f,0);assert.equal(f.packets.length,1,phase);
      await advance(f,1000);assert.equal(f.packets.length,1,'no periodic event-mode packets');
    }
  });
  await test('event mode coalesces refreshed members and never loops while RPC unresolved',async()=>{
    const f=controlledFixture();f.data.buildings.get('1_1').members.delete(2);
    await f.run(f.api.automationConfigure(autoConfig({mode:'event'})));
    assert.equal(f.packets.length,0);
    f.data.buildings.get('1_1').members.add(2);
    for(let n=0;n<30;n++){f.signals.buildingUpdated.emit();f.signals.roleUpdated.emit();}
    await advance(f,0);assert.equal(f.packets.length,1);
    const other={id:3,state:1,lId:20,power:100,planPower:[100]};
    f.data.roles.set(3,other);f.data.buildings.get('1_1').members.add(3);
    f.signals.buildingUpdated.emit();await advance(f,9000);
    assert.equal(f.packets.length,1,'membership refresh/timeout cannot duplicate an unconfirmed challenge');
  });
  await test('battle-end before idle sync waits for role refresh and ignores old RPCs in next battle',async()=>{
    const f=controlledFixture();
    await f.run(f.api.automationConfigure(autoConfig({mode:'event'})));assert.equal(f.packets.length,1);
    f.me.state=3;f.module.getTimerByRole=()=>({startTime:100000,endTime:100010});
    f.signals.roleUpdated.emit();await advance(f,0);
    f.exitSignal.emit({buildingId:'1_1',isMeAtk:true,isRobot:false});await advance(f,100);
    assert.equal(f.packets.length,1,'notification alone must not override battle state');
    f.me.state=1;f.signals.roleUpdated.emit();await advance(f,0);
    assert.equal(f.packets.length,2,'actual previous battle permits next challenge despite a delayed old RPC');
    f.packets[0].resolve({err:{code:7},resp:{}});await advance(f,0);
    f.exitSignal.emit({buildingId:'1_1'});await advance(f,0);
    assert.equal(f.packets.length,2,'old receipt/end event cannot duplicate a current unresolved request');
  });
  await test('event mode uses fresh power/membership filters and ignores unrelated buildings',async()=>{
    const f=controlledFixture();f.enemy.planPower=[2000];
    await f.run(f.api.automationConfigure(autoConfig({mode:'event'})));assert.equal(f.packets.length,0);
    f.data.buildings.set('9_9',{members:new Set([99])});f.signals.buildingUpdated.emit();
    await advance(f,0);assert.equal(f.packets.length,0);
    f.enemy.planPower=[500];f.signals.roleUpdated.emit();await advance(f,0);assert.equal(f.packets.length,1);
  });
  await test('event-mode listeners detach on disable and mode switching never duplicates them',async()=>{
    const f=controlledFixture();f.enemy.planPower=[2000];
    await f.run(f.api.automationConfigure(autoConfig({mode:'event'})));
    assert.equal(f.signals.buildingUpdated.size,1);assert.equal(f.signals.roleUpdated.size,1);assert.equal(f.listeners.size,2,'攻击监听 + 复盘日志监听');
    await f.run(f.api.automationConfigure(autoConfig({mode:'event'},{},{revision:2})));
    assert.equal(f.signals.buildingUpdated.size,1);assert.equal(f.listeners.size,2);
    f.enemy.planPower=[500];f.signals.roleUpdated.emit();
    await f.run(f.api.automationConfigure(autoConfig({enabled:false,mode:'event'},{},{revision:3})));
    await advance(f,1000);assert.equal(f.packets.length,0);
    assert.equal(f.signals.buildingUpdated.size,0);assert.equal(f.listeners.size,1,'只剩复盘日志监听');
    await f.run(f.api.automationConfigure(autoConfig({mode:'predictive'},{},{revision:4})));
    assert.equal(f.listeners.size,1);assert.equal(f.packets.length,1);
    await advance(f,200);assert.equal(f.packets.length,2);
    await f.run(f.api.stop());assert.equal(f.listeners.size,0,'停止后不留监听');
  });
  await test('event mode requires supported signals and an open map',async()=>{
    const f=controlledFixture();delete f.signals.buildingUpdated;
    await f.run(f.api.automationConfigure(autoConfig({mode:'event'})));
    await advance(f,400);assert.equal(f.packets.length,0);assert.equal(f.listeners.size,1,'只有复盘日志监听');
    assert.match((await f.run(f.api.automationEvents())).attack_status,/事件监听不可用/);
    const h=controlledFixture(),find=h.ui.findOpen;
    h.ui.findOpen=function(cfg){return cfg.id==='SeasonMapUI'?null:find.call(this,cfg);};
    await h.run(h.api.automationConfigure(autoConfig({mode:'event'})));
    h.signals.roleUpdated.emit();await advance(h,200);assert.equal(h.packets.length,0);
  });
  await test('accepted or rejected responses do not cause event-mode resend loops',async()=>{
    for(const err of [null,{code:7,error:'denied'}]){
      const f=controlledFixture();await f.run(f.api.automationConfigure(autoConfig({mode:'event'})));
      f.packets[0].resolve({err,resp:{}});await advance(f,1000);assert.equal(f.packets.length,1);
      if(err===null){f.exitSignal.emit({buildingId:'1_1'});await advance(f,0);
        assert.equal(f.packets.length,1,'late end notices cannot unlock an accepted challenge');}
      for(let n=0;n<5;n++)f.signals.buildingUpdated.emit();await advance(f,0);
      assert.equal(f.packets.length,1,'unchanged node data does not generate repeat attacks');
    }
  });

  await test('own arrival requires both idle and confirmed node membership, never elapsed ETA',async()=>{
    const f=controlledFixture();f.me.state=2;f.move.arrive=100010;
    f.data.buildings.set('2_2',{members:new Set([2])});
    await f.run(f.api.automationConfigure(autoConfig({mode:'event',lead_ms:10000})));
    await advance(f,500);assert.equal(f.packets.length,0);
    f.me.state=1;f.me.position={x:2,y:2};f.signals.mySeasonRoleStateChanged.emit();
    await advance(f,0);assert.equal(f.packets.length,0,'idle alone is not arrival');
    f.data.buildings.get('2_2').members.add(1);f.signals.buildingUpdated.emit();
    await advance(f,0);assert.equal(f.packets.length,1);assert.equal(f.packets[0].params.targetId,2);
    f.signals.marchUpdated.emit();await advance(f,1000);assert.equal(f.packets.length,1);
  });
  await test('enemy arrival split across membership, idle and march cleanup eventually attacks',async()=>{
    const f=controlledFixture();f.enemy.state=2;f.data.buildings.get('1_1').members.delete(2);
    f.data.moveInfos.set(2,{to:{x:1,y:1},arrive:200000});
    f.module.getBuildingOpSnapshot=()=>({attackQueue:[{role:f.enemy,arriveAt:f.data.moveInfos.get(2)?.arrive || 0}],defenseQueue:[]});
    await f.run(f.api.automationConfigure(autoConfig({mode:'event',lead_ms:10000})));
    f.data.buildings.get('1_1').members.add(2);f.signals.buildingUpdated.emit();
    await advance(f,0);assert.equal(f.packets.length,0,'membership alone does not bypass marching state');
    f.enemy.state=1;f.signals.roleUpdated.emit();await advance(f,0);
    assert.equal(f.packets.length,0,'stale arrival queue still blocks selection');
    f.data.moveInfos.delete(2);f.signals.marchUpdated.emit();await advance(f,0);
    assert.equal(f.packets.length,1);
  });
  await test('resident enemies become attackable only after actual idle/native eligibility refresh',async()=>{
    const f=controlledFixture();f.enemy.state=3;
    const native=f.module.canAttack;let permitted=false;
    f.module.canAttack=function(...args){return permitted && native.apply(this,args);};
    await f.run(f.api.automationConfigure(autoConfig({mode:'event'})));
    permitted=true;f.signals.roleUpdated.emit();await advance(f,0);
    assert.equal(f.packets.length,0,'an enemy still in battle is not selected');
    permitted=false;f.enemy.state=1;f.signals.roleUpdated.emit();await advance(f,0);
    assert.equal(f.packets.length,0,'native eligibility must also permit the challenge');
    permitted=true;f.signals.buildingUpdated.emit();await advance(f,0);
    assert.equal(f.packets.length,1,'native eligibility changes wake selection even with unchanged member IDs');
  });
  await test('same-turn battle start and end retain phase evidence while selection is coalesced',async()=>{
    const f=controlledFixture();await f.run(f.api.automationConfigure(autoConfig({mode:'event'})));
    assert.equal(f.packets.length,1);
    f.me.state=3;f.module.getTimerByRole=()=>({startTime:100000,endTime:100001});
    f.signals.mySeasonRoleEnteredBattle.emit();
    f.me.state=1;f.signals.mySeasonRoleStateChanged.emit();
    f.exitSignal.emit({buildingId:'1_1',isMeAtk:true});
    await advance(f,0);assert.equal(f.packets.length,2,'next battle need not wait for old RPC receipt');
    assert.equal((await f.run(f.api.automationEvents())).battles,1);
    await advance(f,1000);assert.equal(f.packets.length,2);
  });
  await test('enabling and changed power/order settings reselect immediately without waiting for events',async()=>{
    const f=controlledFixture(),weak={id:3,lId:20,state:1,power:200,planPower:[200]};
    f.data.roles.set(3,weak);f.data.buildings.get('1_1').members.add(3);
    f.module.getBuildingOpSnapshot=()=>({attackQueue:[{role:f.enemy},{role:weak}],defenseQueue:[]});
    await f.run(f.api.automationConfigure(autoConfig({mode:'event',power_limit:100})));
    assert.equal(f.packets.length,0);
    await f.run(f.api.automationConfigure(autoConfig({mode:'event',power_limit:600,lowest_power_first:true},{},{revision:1})));
    assert.equal(f.packets.length,1);assert.equal(f.packets[0].params.targetId,3);
    f.packets[0].resolve({err:{code:7},resp:{}});await advance(f,0);
    await f.run(f.api.automationConfigure(autoConfig({mode:'event',power_limit:600,lowest_power_first:false},{},{revision:2})));
    assert.equal(f.packets.length,2);assert.equal(f.packets[1].params.targetId,2);
  });
  await test('configuration changes and disable/enable retain accepted or unknown challenge deduplication',async()=>{
    for(const receipt of ['pending','accepted','malformed']){
      const f=controlledFixture();await f.run(f.api.automationConfigure(autoConfig({mode:'event'})));
      if(receipt==='accepted')f.packets[0].resolve({err:null,resp:{}});
      if(receipt==='malformed')f.packets[0].resolve({});
      await advance(f,0);
      await f.run(f.api.automationConfigure(autoConfig({mode:'event',lowest_power_first:true},{},{revision:1})));
      assert.equal(f.packets.length,1,receipt+' selection setting change');
      await f.run(f.api.automationConfigure(autoConfig({mode:'event',enabled:false},{},{revision:2})));
      await f.run(f.api.automationConfigure(autoConfig({mode:'event'},{},{revision:3})));
      assert.equal(f.packets.length,1,receipt+' disable/enable');
    }
  });
  await test('unrelated node/role refreshes do not wake selection and hook failures do not escape into game',async()=>{
    const f=controlledFixture();f.enemy.planPower=[2000];
    await f.run(f.api.automationConfigure(autoConfig({mode:'event'})));
    let reads=0;const snapshot=f.module.getBuildingOpSnapshot;
    f.module.getBuildingOpSnapshot=(...args)=>{reads++;return snapshot(...args);};
    f.data.roles.set(99,{id:99,state:1,lId:20,power:10});
    f.data.buildings.set('9_9',{members:new Set([99])});
    f.signals.roleUpdated.emit();f.signals.buildingUpdated.emit();f.signals.marchUpdated.emit();
    await advance(f,0);assert.equal(reads,0);
    const native=f.module.canAttack;f.module.canAttack=()=>{throw Error('temporary unavailable');};
    assert.doesNotThrow(()=>f.signals.roleUpdated.emit());
    f.module.canAttack=native;f.enemy.planPower=[500];f.signals.roleUpdated.emit();
    await advance(f,0);assert.equal(f.packets.length,1);
  });

  await test('UI mode opens the queue window of my node and challenges through its own attack handler',async()=>{
    const f=controlledFixture();
    await f.run(f.api.automationConfigure(autoConfig({mode:'event'})));
    assert.equal(f.packets.length,1);assert.equal(f.packets[0].params.targetId,2);
    assert.deepEqual(f.queueOpens.map(p=>[p.buildingX,p.buildingY]),[[1,1]]);
    f.packets[0].resolve({err:null,resp:{}});await advance(f,0);
    assert.deepEqual(f.toasts,['已发起挑战']);
    const events=(await f.run(f.api.automationEvents())).events;
    assert(events.some(e=>e.kind==='challenge_sent' && e.detail.mode==='ui'));
  });
  await test('UI mode never opens the queue window when nobody is attackable',async()=>{
    const f=controlledFixture();f.enemy.planPower=[2000];
    await f.run(f.api.automationConfigure(autoConfig({mode:'event'})));
    f.signals.roleUpdated.emit();await advance(f,1000);
    assert.equal(f.queueOpens.length,0);assert.equal(f.packets.length,0);
  });
  await test('UI mode tries another legal target right after a rejection and retries a target once it changes',async()=>{
    const f=controlledFixture(),weak={id:3,name:'weak',lId:20,state:1,power:200,planPower:[200]};
    f.data.roles.set(3,weak);f.data.buildings.get('1_1').members.add(3);
    f.module.getBuildingOpSnapshot=()=>({attackQueue:[{role:f.enemy},{role:weak}],defenseQueue:[]});
    await f.run(f.api.automationConfigure(autoConfig({mode:'event',lowest_power_first:true})));
    assert.equal(f.packets[0].params.targetId,3);
    f.packets[0].resolve({err:{code:7,error:'denied'},resp:{}});await advance(f,0);
    assert.equal(f.packets.length,2);assert.equal(f.packets[1].params.targetId,2);
    f.packets[1].resolve({err:{code:7,error:'denied'},resp:{}});await advance(f,1000);
    assert.equal(f.packets.length,2,'both deferred, nothing changed');
    weak.planPower=[210];f.signals.roleUpdated.emit();await advance(f,0);
    assert.equal(f.packets.length,3);assert.equal(f.packets[2].params.targetId,3);
  });
  await test('UI mode releases an accepted challenge that never turns into a battle',async()=>{
    const f=controlledFixture();
    await f.run(f.api.automationConfigure(autoConfig({mode:'event'})));
    f.packets[0].resolve({err:null,resp:{}});await advance(f,2900);assert.equal(f.packets.length,1);
    await advance(f,200);assert.equal(f.packets.length,1,'same unchanged target stays deferred');
    f.enemy.power=501;f.signals.roleUpdated.emit();await advance(f,0);
    assert.equal(f.packets.length,2,'no permanent lock after an accepted challenge without battle');
  });
  await test('autonomous JS sends repeatedly with one configure call and unresolved replies',async()=>{
    const f=controlledFixture();let reads=0;const original=f.module.getBuildingOpSnapshot;
    f.module.getBuildingOpSnapshot=(...args)=>{reads++;return original(...args);};
    await f.run(f.api.automationConfigure(autoConfig({interval_ms:75})));
    assert.equal(f.packets.length,1);assert.equal(reads,1);
    await advance(f,224);assert.equal(f.packets.length,3);
    await advance(f,1);assert.equal(f.packets.length,4);
    assert(f.packets.every(p=>p.params.targetId===2));
    const summary=await f.run(f.api.automationEvents());
    assert.equal(summary.attack,undefined);assert.equal(summary.defense,undefined);
    assert.equal(summary.attack_requests,undefined);
    assert.equal(summary.events.filter(e=>e.kind==='target_changed').length,1);
    assert(summary.events.filter(e=>e.kind==='attack_state').length<=2);
  });
  await test('autonomous JS honors phase windows and actual battle entry without Python polling',async()=>{
    const f=controlledFixture();f.me.state=2;f.move.arrive=100400;
    f.data.buildings.set('2_2',{members:new Set([2])});
    await f.run(f.api.automationConfigure(autoConfig({lead_ms:100,interval_ms:75})));
    await advance(f,299);assert.equal(f.packets.length,0);
    await advance(f,1);assert.equal(f.packets.length,1);
    await advance(f,75);assert.equal(f.packets.length,2);
    f.me.state=3;f.me.position={x:2,y:2};f.data.buildings.get('2_2').members.add(1);
    f.module.getTimerByRole=()=>({startTime:100400,endTime:101000});
    await advance(f,100);const before=f.packets.length;
    await advance(f,424);assert.equal(f.packets.length,before);
    await advance(f,1);assert.equal(f.packets.length,before+1);
    assert.equal((await f.run(f.api.automationEvents())).battles,1);
  });
  await test('autonomous JS selects power order and incoming only after legal residents disappear',async()=>{
    const f=controlledFixture(),weak={id:3,lId:20,state:1,power:200,planPower:[200]};
    const incoming={id:4,lId:20,state:2,power:800,planPower:[800]};
    f.data.roles.set(3,weak);f.data.roles.set(4,incoming);f.data.buildings.get('1_1').members.add(3);
    f.data.moveInfos.set(4,{to:{x:1,y:1},arrive:100300});
    f.module.getBuildingOpSnapshot=()=>({attackQueue:[{role:f.enemy},{role:weak},{role:incoming}],defenseQueue:[]});
    await f.run(f.api.automationConfigure(autoConfig({lowest_power_first:true})));
    assert.equal(f.packets[0].params.targetId,3);
    await advance(f,200);assert.equal(f.packets[1].params.targetId,3);
    await f.run(f.api.automationConfigure(autoConfig({lowest_power_first:false},{},{revision:1})));
    await advance(f,200);assert.equal(f.packets[2].params.targetId,2);
    f.data.buildings.get('1_1').members.delete(2);f.data.buildings.get('1_1').members.delete(3);
    await advance(f,200);assert.equal(f.packets[3].params.targetId,4);
    incoming.state=1;f.data.moveInfos.delete(4);
    await advance(f,200);assert.equal(f.packets.length,4);
    f.data.buildings.get('1_1').members.add(4);
    await advance(f,100);assert.equal(f.packets.length,5);
  });
  await test('autonomous rejection and old late errors do not reset y or stop new packets',async()=>{
    const f=controlledFixture(),other={id:3,lId:20,state:1,power:300,planPower:[300]};
    f.data.roles.set(3,other);f.data.buildings.get('1_1').members.add(3);
    f.module.getBuildingOpSnapshot=()=>({attackQueue:[{role:f.enemy},{role:other}],defenseQueue:[]});
    await f.run(f.api.automationConfigure(autoConfig()));
    await advance(f,50);f.packets[0].resolve({err:{code:7},resp:{}});
    await advance(f,149);assert.equal(f.packets.length,1);
    await advance(f,1);assert.equal(f.packets[1].params.targetId,3);
    await advance(f,200);assert.equal(f.packets.length,3);
    f.packets[1].reject(new Error('old failure'));
    await advance(f,200);assert.equal(f.packets.length,4);
  });
  await test('legacy battle count limits no longer stop attacks and stale config cannot restart a stopped loop',async()=>{
    const f=controlledFixture();await f.run(f.api.automationConfigure(autoConfig({}, {}, {revision:1})));
    f.me.state=3;f.module.getTimerByRole=()=>({startTime:100000,endTime:100500});
    await advance(f,100);
    await f.run(f.api.automationConfigure(autoConfig({max_battles:1},{},{revision:2})));
    await advance(f,400);assert(f.packets.length>1,'legacy max_battles must not stop later challenges');
    const continued=f.packets.length;
    await f.run(f.api.automationConfigure(autoConfig({max_battles:2},{},{revision:3})));
    assert.equal(f.packets.length,continued);
    await f.run(f.api.automationConfigure(autoConfig({}, {}, {enabled:false,revision:4})));
    await f.run(f.api.automationConfigure(autoConfig({}, {}, {revision:2})));
    await advance(f,1000);assert.equal(f.packets.length,continued);
    await f.run(f.api.stop());await advance(f,500);assert.equal(f.packets.length,continued);
  });
  await test('autonomous speed clicks the native speed button on the destination and follows game cooldown',async()=>{
    const f=fixture(),times=[];const service=f.manager.service;
    f.manager.service=(fn,args)=>{if(fn===f.rpc.moveSpeedUp)times.push(f.context.Date.now());return service(fn,args);};
    f.op._bx=9;f.op._by=9;
    await f.run(f.api.automationConfigure(autoConfig({enabled:false},{enabled:true,interval_seconds:.25,max_times:2})));
    await advance(f,700);
    assert.equal(f.op._bx,2);assert.equal(f.op._by,2);
    assert.deepEqual(times,[100000],'custom sub-second interval is ignored; game cooldown applies');
    await advance(f,30000);
    assert.equal(times.length,2);assert(times[1]-times[0]>=30000);
    assert.equal((await f.run(f.api.automationEvents())).speed_times,2);
    await advance(f,60000);assert.equal(times.length,2,'max_times stops clicking');
    assert((await f.run(f.api.automationEvents())).events.some(e=>e.kind==='speed_sent' && e.detail.mode==='ui'));
  });
  await test('speed stops below the game minimum and a new march wakes it by signal',async()=>{
    const f=fixture();f.move.arrive=105000;
    await f.run(f.api.automationConfigure(autoConfig({enabled:false},{enabled:true})));
    await advance(f,5000);assert.equal(f.sent.length,0);
    assert.match((await f.run(f.api.automationEvents())).speed_status,/剩余不足/);
    f.move.start=f.context.Date.now();f.move.arrive=f.context.Date.now()+300000;f.move.to={x:3,y:3};
    f.signals.marchUpdated.emit();await advance(f,0);
    assert.equal(f.sent.length,1);assert.equal(f.op._bx,3);
  });
  await test('slow speed response does not block autonomous attack timer or duplicate clicks',async()=>{
    const f=controlledFixture({delay:30000});f.me.state=2;f.move.arrive=110000;
    f.data.buildings.set('2_2',{members:new Set([2])});
    await f.run(f.api.automationConfigure(autoConfig({lead_ms:10000,interval_ms:75},
      {enabled:true,max_times:1})));
    await advance(f,8000);
    assert.equal(f.sent.length,1);assert(f.packets.length>=6);
    await f.run(f.api.stop());const count=f.packets.length;
    await advance(f,1000);assert.equal(f.packets.length,count);
  });
  await test('events have bounded storage and cursor reads never gate the JS timer',async()=>{
    const f=controlledFixture();await f.run(f.api.automationConfigure(autoConfig()));
    const first=await f.run(f.api.automationEvents());
    await advance(f,1000);
    const next=await f.run(f.api.automationEvents({after_seq:first.cursor}));
    assert(next.events.every(e=>e.seq>first.cursor));assert.equal(f.packets.length,6);
    assert(next.events.some(e=>e.kind==='challenge_sent' && e.level==='INFO'));
    assert(first.events.some(e=>e.level==='DEBUG'));
    assert.equal((await f.run(f.api.automationEvents({after_seq:next.cursor}))).events.length,0);
  });
  await test('waiting for a battlefield role keeps status and direct diagnostics without periodic traces',async()=>{
    const f=fixture();
    f.module.getSeasonMapMyRole=()=>null;
    await f.run(f.api.automationConfigure(autoConfig({}, {enabled:true})));
    await advance(f,500);
    const direct=await f.run(f.api.march());
    assert.match(direct.message,/当前没有自己的战场角色/);
    assert(direct.trace.some(row=>row.step==='branch.stop'));
    const result=await f.run(f.api.automationEvents());
    assert.match(result.speed_status,/等待战场角色入场/);
    assert(!result.events.some(event=>event.kind==='debug_trace' && event.detail.step==='branch.stop'));
  });
  await test('automatic attack and speed skip all battle data until map and role are ready',async()=>{
    const f=fixture();
    const find=f.ui.findOpen, getMapData=f.module.getSeasonMapData;
    let mapOpen=false, reads=0;
    f.ui.findOpen=function(cfg){return cfg.id==='SeasonMapUI'&&!mapOpen?null:find.call(this,cfg);};
    f.module.getSeasonMapData=()=>{reads++;return getMapData();};
    f.me.state=0;
    await f.run(f.api.automationConfigure(autoConfig({}, {enabled:true})));
    await advance(f,1000);
    assert.equal(reads,0);
    mapOpen=true;
    await advance(f,1000);
    assert.equal(reads,0);
    assert.equal((await f.run(f.api.automationEvents())).scan_ready,false);
    f.me.state=2;f.signals.mySeasonRoleStateChanged.emit();
    await advance(f,1000);
    assert.equal((await f.run(f.api.automationEvents())).scan_ready,true);
    assert(reads>0);
    assert(f.sent.some(packet=>packet.fn===f.rpc.moveSpeedUp));
    const afterEntry=reads;
    mapOpen=false;
    await advance(f,1000);
    assert.equal(reads,afterEntry);
  });
  await test('early admission enables flag reads only, then releases normal features at formal battle',async()=>{
    const f=voiceFixture();
    f.me.state=0;
    f.data.roles.set(3,{id:3,lId:f.me.lId,state:1,planPower:[1000]});
    f.data.buildings.get('1_1').members.add(3);
    f.data.bTimeId=29;
    f.data.id=f.module.enteredMapId;
    const opens=f.context.Date.now()+100;
    const starts=opens+10*60*1000;
    f.data.moveInfos.get(2).arrive=starts+100000;
    f.module.getSeasonBattleDisplayBattleStartTime=id=>id===29?opens:0;
    f.module.getSeasonBattleFormalBattleStartTime=id=>id===29?starts:0;
    await f.run(f.api.automationConfigure(autoConfig({}, {enabled:true})));
    assert.equal((await f.run(f.api.automationEvents())).scan_ready,false);
    assert.equal((await f.run(f.api.voiceSnapshot())).events.length,0);
    await advance(f,100);
    const early=await f.run(f.api.automationEvents());
    assert.equal(early.scan_ready,true);
    assert.equal(early.battle_live,false);
    assert.equal((await f.run(f.api.voiceSnapshot())).events.length,0);
    f.me.state=2;
    await advance(f,10*60*1000-1);
    assert.equal(f.sent.length,0);
    await advance(f,1);
    assert.equal((await f.run(f.api.automationEvents())).battle_live,true);
    assert.equal((await f.run(f.api.voiceSnapshot())).events.length,1);
    f.module.enteredMapId='other-war';
    assert.equal((await f.run(f.api.automationEvents())).scan_ready,false);
  });

  await test('incoming window starts at x even between normal idle scan ticks',async()=>{
    const f=controlledFixture();f.enemy.state=2;f.data.buildings.get('1_1').members.delete(2);
    f.data.moveInfos.set(2,{to:{x:1,y:1},arrive:100501});
    await f.run(f.api.automationConfigure(autoConfig({lead_ms:400})));
    await advance(f,100);assert.equal(f.packets.length,0);
    await advance(f,1);assert.equal(f.packets.length,1);
  });
  await test('JS dynamic x uses reply RTT while selection and dispatch stay local',async()=>{
    const f=controlledFixture();
    await f.run(f.api.automationConfigure(autoConfig({dynamic_lead:true,lead_ms:400})));
    await advance(f,100);f.packets[0].resolve({err:null,resp:{}});
    f.me.state=2;f.move.arrive=100500;f.data.buildings.set('2_2',{members:new Set([2])});
    await advance(f,349);assert.equal(f.packets.length,1);
    await advance(f,1);assert.equal(f.packets.length,2);
    const summary=await f.run(f.api.automationEvents());
    assert.equal(summary.effective_lead_ms,50);assert.equal(summary.attack_latency.mean_one_way_ms,50);
  });
  for(const [mine,power,cap] of [[0,100,0],[-1,100,0],[1000,0,0],[1000,-1,0],[1000,1000,0],[1000,500,500]]){
    await test('autonomous eligibility excludes unknown/equal/over-limit power '+[mine,power,cap],async()=>{
      const f=controlledFixture();f.me.power=mine;f.me.planPower=[mine];f.enemy.power=power;f.enemy.planPower=[power];
      await f.run(f.api.automationConfigure(autoConfig({power_limit:cap})));
      await advance(f,400);assert.equal(f.packets.length,0);
    });
  }
  await test('one broken native target check cannot prevent selecting another legal player',async()=>{
    const f=controlledFixture(),other={id:3,lId:20,state:1,power:300,planPower:[300]};
    f.data.roles.set(3,other);f.data.buildings.get('1_1').members.add(3);
    f.module.getBuildingOpSnapshot=()=>({attackQueue:[{role:f.enemy},{role:other}],defenseQueue:[]});
    const check=f.module.canAttack;
    f.module.canAttack=(x,y,role)=>{if(role.id===2)throw Error('bad target');return check.call(f.module,x,y,role);};
    await f.run(f.api.automationConfigure(autoConfig()));assert.equal(f.packets[0].params.targetId,3);
    assert((await f.run(f.api.automationEvents())).events.some(e=>e.kind==='eligibility_error' && e.level==='ERROR'));
  });
  await test('configuration stopped during async initialization cannot restart either timer',async()=>{
    const f=fixture();let release;
    const original=f.context.System.import;f.context.System.import=name=>{f.context.System.import=original;return new Promise(r=>{release=()=>original(name).then(r);});};
    const configuring=f.api.automationConfigure(autoConfig({}, {enabled:true}));
    await f.run(f.api.stop());release();await f.run(configuring);
    await advance(f,1000);assert.equal(f.sent.length,0);
  });
  await test('new controller can take over and old controllers cannot resume automation',async()=>{
    const f=controlledFixture();await f.run(f.api.automationConfigure(autoConfig({}, {}, {controller:'old',revision:50})));
    await f.run(f.api.automationConfigure(autoConfig({}, {}, {controller:'new',revision:0,enabled:false})));
    await f.run(f.api.automationConfigure(autoConfig({}, {}, {controller:'old',revision:51})));
    await advance(f,1000);assert.equal(f.packets.length,1);
  });
  await test('log cursor batches cannot skip a backlog, and overflow is explicitly reported',async()=>{
    const f=controlledFixture();await f.run(f.api.automationConfigure(autoConfig({interval_ms:1})));
    for(let i=0;i<5;i++)await advance(f,1000);
    const first=await f.run(f.api.automationEvents());
    assert(first.dropped>0);assert.equal(first.events.length,512);
    const second=await f.run(f.api.automationEvents({after_seq:first.cursor}));
    assert.equal(second.events[0].seq,first.cursor+1);assert.equal(second.dropped,0);
    assert(f.packets.length>=5000);
  });

  await test('stop during asynchronous local speed read prevents native dispatch',async()=>{
    const f=fixture();const role=f.module.getSeasonMapMyRole;let armed=true;
    f.module.getSeasonMapMyRole=()=>{if(armed){armed=false;f.api.stop();}return role();};
    await f.run(f.api.automationConfigure(autoConfig({enabled:false},{enabled:true})));
    await advance(f,1000);assert.equal(f.sent.length,0);
  });

  function retreatFixture(){
    const f=controlledFixture(),moves=[];
    f.data.buildings.set('1_1',Object.assign(f.data.buildings.get('1_1'),{ownerId:20}));
    f.data.buildings.set('3_1',{id:'3_1',ownerId:10});
    f.data.buildings.set('1_4',{id:'1_4',ownerId:10});
    f.scene.sourceMap.navPath=(x,y,tx,ty)=>{
      const rows=[{x,y}];while(x!==tx || y!==ty){if(x!==tx)x+=Math.sign(tx-x);else y+=Math.sign(ty-y);rows.push({x,y});}return rows;
    };
    f.module.startMove=params=>new Promise((resolve,reject)=>moves.push({params,resolve,reject,at:f.context.Date.now()}));
    return {...f,moves};
  }
  await test('retreat pauses attack and clicks the native march button once on the friendly node',async()=>{
    const f=retreatFixture();await f.run(f.api.automationConfigure(autoConfig({interval_ms:200})));
    assert.equal(f.packets.length,1);
    const result=await f.run(f.api.emergencyRetreat({on:true}));
    assert.equal(result.retreat.active,true);assert.equal(f.moves.length,1);assert.equal(f.moves[0].params.to.x,3);
    assert.equal(f.op._bx,3);assert.equal(f.op._by,1);
    await advance(f,2000);assert.equal(f.moves.length,1,'no repeated move packets while the click is unanswered');
    assert.equal(f.packets.length,1);
    f.moves[0].resolve({err:null,resp:{}});await advance(f,0);
    const status=await f.run(f.api.automationEvents());
    assert.equal(status.retreat.active,false);assert.match(status.retreat.status,/撤离完成/);
    await advance(f,400);assert(f.packets.length>1,'attack resumes after retreat');
    await f.run(f.api.stop());await advance(f,1000);assert.equal(f.moves.length,1);
  });
  await test('rejected march clicks retry once per second and stop after five attempts',async()=>{
    const f=retreatFixture();await f.run(f.api.automationConfigure(autoConfig({enabled:false})));
    await f.run(f.api.emergencyRetreat());
    for(let n=0;n<5;n++){assert.equal(f.moves.length,n+1);f.moves[n].resolve({err:{code:7},resp:{}});await advance(f,1000);}
    await advance(f,3000);assert.equal(f.moves.length,5);
    const status=await f.run(f.api.automationEvents());
    assert.equal(status.retreat.active,false);assert.match(status.retreat.status,/5次/);
  });
  await test('retreat chooses native shortest route instead of a geometrically nearer friendly node',async()=>{
    const f=retreatFixture();f.data.buildings.delete('1_4');f.data.buildings.delete('3_1');
    f.data.buildings.set('2_1',{ownerId:10});f.data.buildings.set('5_1',{ownerId:10});f.data.buildings.set('1_2',{ownerId:20});
    const path=f.scene.sourceMap.navPath;
    f.scene.sourceMap.navPath=(x,y,tx,ty)=>tx===2?[{x:1,y:1},{x:1,y:2},{x:1,y:3},{x:2,y:3},{x:2,y:2},{x:2,y:1}]:path(x,y,tx,ty);
    await f.run(f.api.automationConfigure(autoConfig({enabled:false})));
    await f.run(f.api.emergencyRetreat());assert.equal(f.moves[0].params.to.x,5);assert.equal(f.moves[0].params.path.length,5);
  });
  await test('march retreat waits for the arrival signal and then clicks from the arrival node',async()=>{
    const f=retreatFixture();f.me.state=2;f.move.to={x:2,y:1};f.move.arrive=101000;
    await f.run(f.api.automationConfigure(autoConfig({enabled:false})));
    await f.run(f.api.emergencyRetreat());await advance(f,3000);assert.equal(f.moves.length,0);
    assert.match((await f.run(f.api.automationEvents())).retreat.status,/行军结束后点击行军/);
    f.me.state=1;f.me.position={x:2,y:1};f.data.moveInfos.delete(1);f.signals.mySeasonRoleStateChanged.emit();
    await advance(f,0);assert.equal(f.moves.length,1);
    assert.equal(f.moves[0].params.path[0].x,2);assert.equal(f.moves[0].params.to.x,3);
  });
  await test('combat retreat waits for the battle-end signal and never sends during battle',async()=>{
    const f=retreatFixture();f.me.state=3;f.module.getTimerByRole=()=>({endTime:101000});
    await f.run(f.api.automationConfigure(autoConfig({enabled:false})));
    await f.run(f.api.emergencyRetreat());await advance(f,3000);assert.equal(f.moves.length,0);
    f.me.state=1;f.exitSignal.emit({buildingId:'1_1'});
    await advance(f,0);assert.equal(f.moves.length,1);assert.equal(f.moves[0].params.to.x,3);
  });
  await test('desktop configuration preserves the temporary retreat gate without changing attack preference',async()=>{
    const f=retreatFixture();await f.run(f.api.automationConfigure(autoConfig()));
    const status=await f.run(f.api.emergencyRetreat());
    assert.equal(status.overlay_controls.seq,0);assert.equal(Object.keys(status.overlay_controls.patch).length,0);
    await f.run(f.api.automationConfigure(autoConfig({}, {}, {revision:2,control_ack:0})));
    await advance(f,600);assert.equal(f.packets.length,1);assert.equal(f.moves.length,1);
    assert.equal((await f.run(f.api.automationEvents())).retreat.active,true);
    await f.run(f.api.automationConfigure(autoConfig({enabled:false}, {}, {revision:3,control_ack:0})));
    await f.run(f.api.emergencyRetreat({on:false}));await advance(f,400);assert.equal(f.packets.length,1);
    await f.run(f.api.overlayControl({control:'attack',value:true}));assert(f.packets.length>1);
  });
  await test('ownership changes retarget the next click; leaving the map stops retreat',async()=>{
    const f=retreatFixture();await f.run(f.api.automationConfigure(autoConfig({enabled:false})));
    await f.run(f.api.emergencyRetreat());f.data.buildings.get('3_1').ownerId=20;
    f.moves[0].resolve({err:{code:7},resp:{}});await advance(f,1000);
    assert.equal(f.moves.length,2);assert.equal(f.moves[1].params.to.y,4);
    f.module.enteredMapId=8;f.moves[1].resolve({err:{code:7},resp:{}});await advance(f,1500);
    assert.equal((await f.run(f.api.automationEvents())).retreat.active,false);assert.equal(f.moves.length,2);
  });
  await test('already friendly idle role does not send; fighting on a friendly node waits instead of sending',async()=>{
    const f=retreatFixture();f.data.buildings.get('1_1').ownerId=10;
    await f.run(f.api.automationConfigure(autoConfig({enabled:false})));
    assert.equal((await f.run(f.api.emergencyRetreat())).retreat.active,false);assert.equal(f.moves.length,0);
    f.me.state=3;f.module.getTimerByRole=()=>({endTime:100100});
    assert.equal((await f.run(f.api.emergencyRetreat())).retreat.active,true);
    await advance(f,1000);assert.equal(f.moves.length,0);
  });
  await test('unreachable or neutral nodes never produce guessed move requests',async()=>{
    const f=retreatFixture();f.scene.sourceMap.navPath=()=>[];
    await f.run(f.api.automationConfigure(autoConfig({enabled:false})));
    await f.run(f.api.emergencyRetreat());await advance(f,1000);assert.equal(f.moves.length,0);
    assert.match((await f.run(f.api.automationEvents())).retreat.status,/未找到可达/);
  });

  function overlayFixture(){
    const f=retreatFixture();
    class Transform{setContentSize(w,h){this.width=w;this.height=h;}}
    class Graphics{clear(){}roundRect(){}circle(){}fill(){}}
    class Label{static Overflow={CLAMP:1};static CacheMode={CHAR:1};}
    class Node{
      static EventType={TOUCH_START:'start',TOUCH_MOVE:'move',TOUCH_END:'end'};
      constructor(name){this.name=name;this.children=[];this.parts=new Map();this.handlers={};this.isValid=true;this.layer=1;}
      addComponent(Type){if(Type===Graphics || Type===Label){assert(!this.renderer,'one renderer per Cocos node');this.renderer=Type;}const c=new Type();c.node=this;this.parts.set(Type,c);return c;}
      getComponent(Type){return this.parts.get(Type);}
      addChild(n){n.parent=this;this.children.push(n);}
      setPosition(x,y){this.position={x,y};}
      on(type,fn){this.handlers[type]=fn;}
      destroy(){this.isValid=false;for(const n of [...this.children])n.destroy();if(this.parent)this.parent.children=this.parent.children.filter(n=>n!==this);}
    }
    const cc={Node,UITransform:Transform,Graphics,Label,Color:class{constructor(...a){this.values=a;}},BlockInputEvents:class{},
      HorizontalTextAlignment:{CENTER:1},view:{getVisibleSize:()=>({width:900,height:700})}};
    const host=new Node('system');host.addComponent(Transform).setContentSize(900,700);f.ui.system=host;
    const originalImport=f.context.System.import;f.context.System.import=async uri=>uri==='cc'?cc:originalImport(uri);
    const find=(name,n=host)=>n.name===name?n:n.children.map(c=>find(name,c)).find(Boolean);
    return {...f,host,cc,find};
  }
  await test('gold ding displays the strongest unflagged enemy and cleans up independently',async()=>{
    const f=overlayFixture();
    f.me.planPower=[16000000,50000000];
    f.me.power=66000000;
    f.enemy.planPower=[18200000,50000000];
    f.enemy.power=68200000;
    const marcher={id:3,lId:20,state:2,planPower:[19999999],power:19999999};
    const unknown={id:4,lId:20,state:1,power:90000000};
    const ally={id:5,lId:10,state:1,planPower:[95000000]};
    const equal={id:6,lId:20,state:1,planPower:[16000000],power:92000000};
    for(const role of [marcher,unknown,ally,equal])f.data.roles.set(role.id,role);
    const goldHost=new f.cc.Node('gold'),otherHost=new f.cc.Node('other'),equalHost=new f.cc.Node('equal');
    const add=(key,name,host,ids)=>{
      f.host.addChild(host);
      f.scene.sourceMap.BuildingTileMap.set(key,{buildingCfg:{buildingName:name},getTopUI:()=>({node:host})});
      f.data.buildings.set(key,{members:new Set(ids)});
    };
    f.scene.sourceMap.BuildingTileMap=new Map();
    add('1_1','金鼎',goldHost,[f.enemy.id,unknown.id,ally.id]);
    add('1_2','铜鼎',otherHost,[f.enemy.id]);
    add('1_3','金鼎',equalHost,[equal.id]);
    f.data.moveInfos.set(marcher.id,{to:{x:1,y:1},arrive:500000});
    const tick=()=>{for(const fn of f.intervals.values())fn();};
    const label=node=>node.children.find(child=>child.name==='e0e1_gold_ding_power');
    const renderText=node=>label(node)?.getComponent(f.cc.Label);

    await f.run(f.api.automationConfigure({enabled:true}));
    const first=label(goldHost);
    assert.equal(renderText(goldHost).string,'1999万在途');
    assert.deepEqual(renderText(goldHost).color.values,[255,255,255,255]);
    assert.deepEqual(renderText(goldHost).outlineColor.values,[0,0,0,255]);
    assert.equal(label(otherHost),undefined);
    assert.equal(label(equalHost),undefined);
    marcher.planPower[0]=f.enemy.planPower[0];tick();
    assert.equal(label(goldHost),first,'reuses label when strongest or suffix changes');
    assert.equal(renderText(goldHost).string,'1820万','stationed enemy wins an equal-power tie');
    marcher.planPower[0]=30000000;f.data.moveInfos.get(marcher.id).arrive=0;tick();
    assert.equal(renderText(goldHost).string,'1820万','expired march is ignored');
    f.data.moveInfos.get(marcher.id).arrive=500000;
    marcher.ext=new Map([[4,1]]);tick();
    assert.equal(renderText(goldHost).string,'1820万','label does not reveal an undisplayed march');
    f.scene._flyFishManager._flyFishMap.set(marcher.id,{});tick();
    assert.equal(renderText(goldHost).string,'3000万在途','previously displayed march can contribute');
    f.module.enteredMapId=8;tick();
    assert(!first.isValid && label(goldHost),'war change replaces the previous label');
    const findOpen=f.ui.findOpen;
    f.ui.findOpen=cfg=>cfg.id==='SeasonMapUI'?null:findOpen.call(f.ui,cfg);
    const getScene=f.module.getSeasonMap;
    let reads=0;
    f.module.getSeasonMap=()=>{reads++;return getScene();};
    tick();tick();assert.equal(label(goldHost),undefined);
    assert.equal(reads,0,'ding labels must not read the map scene while the map is closed');
    assert.equal(f.intervals.size,1,'labels share the original control overlay timer');
    f.ui.findOpen=findOpen;tick();assert(label(goldHost));
    delete f.me.planPower;tick();assert.equal(label(goldHost),undefined);
    f.me.planPower=[16000000];tick();assert(label(goldHost));
    assert(f.find('e0e1_bloodmoon_overlay'),'control overlay remains independent');
    assert.equal(f.sent.length,0,'labels do not send any requests');
    assert.equal(f.helper.shouldHideStealthMarch,f.originalHide);
    await f.run(f.api.stop());assert.equal(label(goldHost),undefined);
    assert.equal(f.intervals.size,0);
  });
  await test('Cocos bloodmoon controls mount, drag, toggle, sync labels and tear down',async()=>{
    const f=overlayFixture();assert.equal((await f.run(f.api.automationConfigure(autoConfig({enabled:false,lowest_power_first:true})))).ok,true);
    let panel=f.find('e0e1_bloodmoon_overlay');assert(panel);assert.equal(f.intervals.size,1);
    const title=f.find('血月控制（拖动）');title.handlers.move({getUIDelta:()=>({x:1000,y:1000})});
    assert(panel.position.x<=324 && panel.position.y<=293);
    f.find('bloodmoon_speed').handlers.end({});await f.run(Promise.resolve());
    f.find('bloodmoon_mode').handlers.end({});await f.run(Promise.resolve());
    let result=await f.run(f.api.automationEvents());
    assert.equal(result.overlay_controls.patch.speed_up.enabled,true);
    assert.equal(result.overlay_controls.patch.attack.lowest_power_first,false);
    assert.equal(f.find('bloodmoon_mode').children[0].getComponent(f.cc.Label).string,'高战');
    f.find('bloodmoon_retreat').handlers.end({});await f.run(Promise.resolve());
    result=await f.run(f.api.automationEvents());assert.equal(result.retreat.active,true);
    assert.equal(f.find('bloodmoon_retreat').children[0].getComponent(f.cc.Label).string,'停止');
    f.find('bloodmoon_retreat').handlers.end({});await f.run(Promise.resolve());
    assert.equal((await f.run(f.api.automationEvents())).retreat.active,false);
    f.find('bloodmoon_attack').handlers.end({});await f.run(Promise.resolve());
    assert.equal((await f.run(f.api.automationEvents())).overlay_controls.patch.attack.enabled,true);
    assert(f.packets.length>0);
    f.find('bloodmoon_attack').handlers.end({});await f.run(Promise.resolve());
    assert.equal((await f.run(f.api.automationEvents())).overlay_controls.patch.attack.enabled,false);
    f.context.__e0e1GameOverlaysEnabled=false;for(const fn of f.intervals.values())fn();
    assert(!f.find('e0e1_bloodmoon_overlay'));
    f.context.__e0e1GameOverlaysEnabled=true;for(const fn of f.intervals.values())fn();
    assert(f.find('e0e1_bloodmoon_overlay'));
    await f.run(f.api.automationConfigure(autoConfig({enabled:false},{},{enabled:false,revision:2,control_ack:999})));
    assert(!f.find('e0e1_bloodmoon_overlay'));assert.equal(f.intervals.size,0);
  });
  await test('bloodmoon minimizes to draggable ball, restores controls and keeps automation running',async()=>{
    const f=overlayFixture();await f.run(f.api.automationConfigure(autoConfig()));
    const before=f.packets.length,original=f.find('e0e1_bloodmoon_overlay');
    f.find('bloodmoon_collapse').handlers.end({});
    assert.equal(original.isValid,false);assert(f.find('bloodmoon_ball'));
    assert(!f.find('bloodmoon_attack'));assert.equal(f.intervals.size,1);
    await advance(f,400);assert(f.packets.length>before,'minimizing must not pause automation');
    let status=await f.run(f.api.automationEvents());
    assert.equal(status.overlay_controls.seq,0);
    const ball=f.find('bloodmoon_ball');ball.handlers.start({});
    ball.handlers.move({getUIDelta:()=>({x:1000,y:1000})});ball.handlers.end({});
    assert(f.find('bloodmoon_ball'),'dragging must not expand the panel');
    const compact=f.find('e0e1_bloodmoon_overlay');
    assert(compact.position.x<=414 && compact.position.y<=314);
    ball.handlers.start({});ball.handlers.end({});
    assert(!f.find('bloodmoon_ball'));assert(f.find('bloodmoon_attack'));
    const restored=f.find('e0e1_bloodmoon_overlay');assert(restored.position.x<=324 && restored.position.y<=293);
    f.find('bloodmoon_attack').handlers.end({});await f.run(Promise.resolve());
    status=await f.run(f.api.automationEvents());assert.equal(status.overlay_controls.patch.attack.enabled,false);
    for(let i=0;i<5;i++){
      f.find('bloodmoon_collapse').handlers.end({});f.find('bloodmoon_ball').handlers.end({});
      assert.equal(f.host.children.filter(n=>n.name==='e0e1_bloodmoon_overlay').length,1);
    }
    await f.run(f.api.stop());assert(!f.find('e0e1_bloodmoon_overlay'));assert.equal(f.intervals.size,0);
  });
  await test('minimized bloodmoon ball survives temporary hiding and stays within resized viewport',async()=>{
    const f=overlayFixture();await f.run(f.api.automationConfigure(autoConfig({enabled:false})));
    f.find('bloodmoon_collapse').handlers.end({});
    f.context.__e0e1GameOverlaysEnabled=false;for(const fn of f.intervals.values())fn();
    assert(!f.find('e0e1_bloodmoon_overlay'));
    f.context.__e0e1GameOverlaysEnabled=true;for(const fn of f.intervals.values())fn();
    assert(f.find('bloodmoon_ball'));assert(!f.find('bloodmoon_attack'));
    f.host.getComponent(f.cc.UITransform).setContentSize(400,300);
    for(const fn of f.intervals.values())fn();
    const panel=f.find('e0e1_bloodmoon_overlay');assert(panel.position.x<=164 && panel.position.y<=114);
    f.me.state=0;for(const fn of f.intervals.values())fn();assert(!f.find('bloodmoon_ball'));
    f.me.state=1;for(const fn of f.intervals.values())fn();assert(f.find('bloodmoon_ball'));
    await f.run(f.api.stop());assert.equal(f.intervals.size,0);
  });
  await test('overlay can mount after master is reenabled with both automatic actions off',async()=>{
    const f=overlayFixture();await f.run(f.api.automationConfigure(autoConfig({enabled:false},{},{enabled:false,revision:1})));
    assert(!f.find('e0e1_bloodmoon_overlay'));
    await f.run(f.api.automationConfigure(autoConfig({enabled:false},{},{enabled:true,revision:2})));
    assert(f.find('e0e1_bloodmoon_overlay'));
    f.me.state=0;for(const fn of f.intervals.values())fn();assert(!f.find('e0e1_bloodmoon_overlay'));
    f.me.state=1;for(const fn of f.intervals.values())fn();assert(f.find('e0e1_bloodmoon_overlay'));
    await f.run(f.api.stop());assert.equal(f.intervals.size,0);
  });

  await test('one broken native route does not block other reachable friendly nodes',async()=>{
    const f=retreatFixture(),nav=f.scene.sourceMap.navPath;
    f.scene.sourceMap.navPath=(x,y,tx,ty)=>{if(tx===3)throw Error('bad nav tile');return nav(x,y,tx,ty);};
    await f.run(f.api.automationConfigure(autoConfig({enabled:false})));
    await f.run(f.api.emergencyRetreat());assert.equal(f.moves[0].params.to.y,4);
  });
  await test('retreat follows authoritative side ownership rather than legacy legion identity',async()=>{
    const f=retreatFixture();f.module.getSeasonMapMySideId=()=>42;f.data.buildings.get('3_1').ownerId=42;
    await f.run(f.api.automationConfigure(autoConfig({enabled:false})));
    await f.run(f.api.emergencyRetreat());assert.equal(f.moves[0].params.to.x,3);
  });
  await test('overlay rendering errors cannot prevent autonomous attacks from starting',async()=>{
    const f=overlayFixture();f.ui.system.getComponent=()=>{throw Error('temporary Cocos layout failure');};
    assert.equal((await f.run(f.api.automationConfigure(autoConfig()))).ok,true);
    await advance(f,400);assert.equal(f.packets.length,3);
    assert((await f.run(f.api.automationEvents())).events.some(e=>e.kind==='overlay_render_error'));
    await f.run(f.api.stop());assert.equal(f.intervals.size,0);
  });
  await test('an unanswered march click is not repeated and cancellation stops retreat',async()=>{
    const f=retreatFixture();await f.run(f.api.automationConfigure(autoConfig({enabled:false,interval_ms:200})));
    await f.run(f.api.emergencyRetreat());await advance(f,8200);
    assert.equal(f.moves.length,1);
    assert((await f.run(f.api.automationEvents())).retreat.active);
    await f.run(f.api.emergencyRetreat({on:false}));
    f.moves[0].resolve({err:null,resp:{}});await advance(f,1500);assert.equal(f.moves.length,1);
    assert.equal((await f.run(f.api.automationEvents())).retreat.active,false);
  });

  for(const enabled of [true,false])await test('march confirmation preserves automatic attack setting '+enabled+' without configuration edits',async()=>{
    const f=retreatFixture();await f.run(f.api.automationConfigure(autoConfig({enabled,lead_ms:400,interval_ms:200})));
    const start=await f.run(f.api.emergencyRetreat());assert.equal(start.retreat.active,true);
    assert.equal(start.overlay_controls.seq,0);assert.equal(Object.keys(start.overlay_controls.patch).length,0);
    const attacks=f.packets.length;
    f.moves[0].resolve({err:null,resp:{}});
    f.me.state=2;f.move.to={x:3,y:1};f.move.arrive=f.context.Date.now()+1000;
    f.data.buildings.get('3_1').members=new Set([1,2]);
    await advance(f,100);
    const status=await f.run(f.api.automationEvents());assert.equal(status.retreat.active,false);
    assert.match(status.retreat.status,/撤离完成/);
    assert.equal(f.moves.length,1);assert.equal(f.packets.length,attacks,'resume still respects march lead time');
    assert.equal(status.overlay_controls.seq,0);assert.equal(Object.keys(status.overlay_controls.patch).length,0);
    await advance(f,800);
    assert.equal(f.moves.length,1);
    if(enabled)assert(f.packets.length>attacks);else assert.equal(f.packets.length,attacks);
  });
  await test('manual retreat cancellation resumes an enabled attack loop without touching its saved switch',async()=>{
    const f=retreatFixture();await f.run(f.api.automationConfigure(autoConfig()));
    await f.run(f.api.emergencyRetreat());await advance(f,200);const moves=f.moves.length;
    const status=await f.run(f.api.emergencyRetreat({on:false}));assert.equal(status.overlay_controls.seq,0);
    const attacks=f.packets.length;await advance(f,400);
    assert(f.packets.length>attacks);assert.equal(f.moves.length,moves);
  });
  await test('already marching to a friendly node finishes retreat immediately and preserves disabled attack',async()=>{
    const f=retreatFixture();f.me.state=2;f.move.to={x:3,y:1};f.move.arrive=101000;
    await f.run(f.api.automationConfigure(autoConfig({enabled:false})));
    const status=await f.run(f.api.emergencyRetreat());assert.equal(status.retreat.active,false);
    assert.match(status.retreat.status,/已向己方节点行军/);
    await advance(f,1000);assert.equal(f.moves.length,0);assert.equal(f.packets.length,0);
    assert.equal(status.overlay_controls.seq,0);
  });
  await test('overlay continues to display the enabled attack preference throughout retreat',async()=>{
    const f=overlayFixture();await f.run(f.api.automationConfigure(autoConfig()));
    const label=()=>f.find('bloodmoon_attack').children[0].getComponent(f.cc.Label).string;
    assert.equal(label(),'挑战');
    await f.run(f.api.emergencyRetreat());for(const tick of f.intervals.values())tick();
    assert.equal(label(),'挑战');
    f.me.state=2;f.move.to={x:3,y:1};f.move.arrive=101000;
    await advance(f,100);for(const tick of f.intervals.values())tick();assert.equal(label(),'挑战');
    assert.equal((await f.run(f.api.automationEvents())).overlay_controls.seq,0);
  });

  function farmConfig(farm={},execution='event'){
    return autoConfig({}, {}, {profile:'farm',execution,farm:{enabled:true,escape:true,mark:true,reserve_ms:1000,...farm}});
  }
  function farmer(){
    const f=retreatFixture(), guards=[];
    f.data.buildings.get('1_1').members.delete(2);
    f.module.getBuildingOpSnapshot=()=>({atkType:'Robot'});
    f.helper.getSeasonBattleTimeInMs=()=>5000;
    f.module.startAttackBuilding=async()=>{guards.push('direct');return true;};
    f.op.getAttackGuardDisabledReason=()=>'';f.op.onAttackGuardClick=async()=>{guards.push('ui');return 1;};
    const incoming=(ms,power=2000)=>{
      f.enemy.state=2;f.enemy.planPower=[power];
      f.data.moveInfos.set(2,{to:{x:1,y:1},arrive:f.context.Date.now()+ms});
      f.signals.marchUpdated.emit();
    };
    return {...f,guards,incoming};
  }
  await test('farm UI suspends native chaining, handles one click per wave and restores on exit',async()=>{
    const f=farmer(),native=[];
    Object.assign(f.module,{_autoAttackGuardBx:1,_autoAttackGuardBy:1,auto:true,
      isAutoAttackGuardEnabled(){return this.auto;},setAutoAttackGuardEnabled(v,x,y){this.auto=v;native.push([v,x,y]);}});
    await f.run(f.api.automationConfigure(farmConfig()));
    f.signals.roleUpdated.emit();await advance(f,400);
    assert.deepEqual(f.guards,['ui']);assert.equal(f.module.auto,false);
    f.me.state=3;f.signals.mySeasonRoleEnteredBattle.emit();await advance(f,20);
    f.me.state=1;f.exitSignal.emit({isRobot:true});await advance(f,20);
    assert.deepEqual(f.guards,['ui','ui']);assert.equal(f.packets.length,0);
    await f.run(f.api.stop());assert.deepEqual(native.at(-1),[true,1,1]);
    f.signals.roleUpdated.emit();await advance(f,500);assert.equal(f.guards.length,2);
  });
  await test('low power resident blocks farming; escape selects safe alternate, never PVP',async()=>{
    const f=farmer();f.data.buildings.get('1_1').members.add(2);
    f.data.roles.set(3,{id:3,lId:20,state:2,planPower:[5000]});
    f.data.moveInfos.set(3,{to:{x:3,y:1},arrive:110000});
    await f.run(f.api.automationConfigure(farmConfig()));
    assert.equal(f.moves.length,1);assert.equal(f.moves[0].params.to.y,4);
    f.moves[0].resolve({err:null});await advance(f,5);
    f.signals.buildingUpdated.emit();await advance(f,5);
    assert.equal(f.moves.length,1);assert.equal(f.guards.length+f.packets.length,0);
  });
  await test('incoming enemy timing includes reserve, equality retreats, escape off pauses',async()=>{
    for(const [ms,power,escape,guards,moves] of [[6001,2000,true,1,0],[6000,500,true,0,1],[8000,2000,false,0,0]]){
      const f=farmer();f.incoming(ms,power);
      await f.run(f.api.automationConfigure(farmConfig({escape})));
      assert.equal(f.guards.length,guards);assert.equal(f.moves.length,moves);assert.equal(f.packets.length,0);
    }
  });
  await test('UI re-evaluates after enemy acceleration and leaves at battle exit',async()=>{
    const f=farmer();f.me.state=3;f.module.getTimerByRole=()=>({endTime:102000});
    f.incoming(14000);await f.run(f.api.automationConfigure(farmConfig()));
    f.incoming(5000);await advance(f,100);assert.equal(f.moves.length,0);
    f.me.state=1;f.exitSignal.emit({isRobot:true});await advance(f,1);
    assert.equal(f.moves.length,1);assert.equal(f.guards.length,0);
  });
  await test('predictive farm uses direct guard calls and rechecks the next window for retreat',async()=>{
    const f=farmer();f.me.state=3;let end=100800;
    f.module.getTimerByRole=()=>({endTime:end});
    await f.run(f.api.automationConfigure(farmConfig({},'predictive')));
    await advance(f,300);assert.equal(f.guards.length,0);
    await advance(f,150);assert.deepEqual(f.guards,['direct']);
    end=105800;f.incoming(6000);await advance(f,4800);assert.equal(f.moves.length,0);
    await advance(f,400);assert.equal(f.moves.length,1);assert.equal(f.op._bx,2);
    assert.equal(f.packets.length,0);assert.equal(f.guards.length,1);
  });
  await test('predictive march keeps accelerating despite danger, then rechecks destination',async()=>{
    const f=farmer();f.me.state=2;f.move.to={x:1,y:1};f.move.arrive=120000;
    f.incoming(18000);await f.run(f.api.automationConfigure(farmConfig({march:true},'predictive')));
    await advance(f,300);assert.equal(f.sent[0].fn,f.rpc.moveSpeedUp);assert.equal(f.moves.length,0);
    assert.equal(f.guards.length,0);f.me.state=1;f.signals.mySeasonRoleStateChanged.emit();
    await advance(f,5);assert.deepEqual(f.guards,['direct']);
  });
  await test('automatic speed with no receipt does not latch: retried later, attacks and retreat stay available',async()=>{
    const f=farmer();f.me.state=2;f.move.to={x:1,y:1};f.move.arrive=200000;
    const service=f.manager.service;let speeds=0;
    f.manager.service=(fn,args)=>{if(fn===f.rpc.moveSpeedUp){speeds++;f.sent.push({fn,params:args});return new Promise(()=>{});}return service(fn,args);};
    f.incoming(60000);await f.run(f.api.automationConfigure(farmConfig({march:true},'predictive')));
    await advance(f,300);assert.equal(speeds,1);
    await advance(f,9000);
    assert.equal((await f.run(f.api.diagnose())).uncertain,false);
    const ev=await f.run(f.api.automationEvents());
    assert(ev.events.some(e=>e.kind==='speed_unknown_retry'));
    await advance(f,40000);assert(speeds>=2,'speed retried after the unknown result');
  });
  await test('predictive guard retries rejections and holds acceptance through transient idle',async()=>{
    const f=farmer();f.me.state=2;f.move.to={x:1,y:1};f.move.arrive=100400;
    const attempts=[];
    f.module.startAttackBuilding=async()=>{attempts.push(f.context.Date.now());return attempts.length>1;};
    await f.run(f.api.automationConfigure(farmConfig({},'predictive')));
    await advance(f,350);assert.deepEqual(attempts,[100000,100200]);
    f.me.state=1;f.signals.mySeasonRoleStateChanged.emit();await advance(f,500);
    assert.equal(attempts.length,2);
    f.me.state=3;f.module.getTimerByRole=()=>({endTime:102000});
    f.signals.mySeasonRoleEnteredBattle.emit();await advance(f,900);
    assert.equal(attempts.length,3);
    await f.run(f.api.automationConfigure(autoConfig({enabled:false},{},{execution:'event',profile:'semi'})));
    f.me.state=1;f.signals.roleUpdated.emit();await advance(f,1000);
    assert.equal(attempts.length,3);assert.equal(f.listeners.size,1,'只剩复盘日志监听');
  });
  await test('guard uncertainty halts the loop; missing retreat receipt retries unless already marching',async()=>{
    const f=farmer();let attempts=0;
    f.module.startAttackBuilding=async()=>{attempts++;throw Error('lost receipt');};
    await f.run(f.api.automationConfigure(farmConfig({},'predictive')));
    await advance(f,1000);assert.equal(attempts,1);assert(f.api.pendingState().uncertain);
    const g=farmer();g.incoming(1000);
    await g.run(g.api.automationConfigure(farmConfig({},'predictive')));
    g.moves[0].resolve({});await advance(g,1500);
    assert.equal(g.moves.length,2);assert(!g.api.pendingState().uncertain);
    g.me.state=2;g.moves[1].resolve({});await advance(g,1500);
    assert.equal(g.moves.length,2);
    assert.equal((await g.run(g.api.automationEvents())).retreat.active,false);
  });
  await test('owned buildings stop farming and disabling auto retreat suspends a pending retreat',async()=>{
    const f=farmer();f.data.buildings.get('1_1').ownerId=10;
    await f.run(f.api.automationConfigure(farmConfig()));
    assert.equal(f.guards.length,0);assert.equal(f.moves.length,0);
    f.data.buildings.get('1_1').ownerId=20;f.data.buildings.get('1_1').members.add(2);
    f.me.state=3;f.signals.buildingUpdated.emit();await advance(f,10);
    assert.equal((await f.run(f.api.automationEvents())).retreat.active,true);
    await f.run(f.api.overlayControl({control:'escape',value:false}));
    f.me.state=1;f.exitSignal.emit({});await advance(f,2000);
    assert.equal(f.moves.length+f.guards.length+f.packets.length,0);
  });
  await test('farm overlay switches and markers only on adjacent non-friendly dings',async()=>{
    const f=overlayFixture(),source=f.scene.sourceMap;
    source.forceMap={1:{2:10},2:{},5:{}};
    source.BuildingTileMap=new Map();
    for(const [key,name,ownerId] of [['1_1','铜鼎',0],['1_2','金鼎',10],['5_5','石鼎',0],['2_2','营地',20]]){
      const host=new f.cc.Node(key);f.host.addChild(host);
      source.BuildingTileMap.set(key,{buildingCfg:{buildingName:name},getTopUI:()=>({node:host})});
      f.data.buildings.set(key,{ownerId,members:new Set()});
    }
    await f.run(f.api.automationConfigure(farmConfig({enabled:false,escape:false})));
    assert(f.find('bloodmoon_dig') && f.find('bloodmoon_escape') && !f.find('bloodmoon_attack'));
    const label=()=>f.find('e0e1_border_ding')?.getComponent(f.cc.Label)?.string;
    assert.equal(label(),'安全');
    for(const k of ['1_2','5_5','2_2'])assert.equal(f.find(k).children.length,0);
    f.enemy.planPower=[9000];f.enemy.state=2;f.enemy.ext=new Map([[4,1]]);
    f.data.moveInfos.set(2,{to:{x:1,y:1},arrive:110000});
    for(const tick of f.intervals.values())tick();assert.equal(label(),'危险');
    source.forceMap[1][2]=20;
    for(const tick of f.intervals.values())tick();assert.equal(label(),undefined);
    f.find('bloodmoon_speed').handlers.end({});await advance(f,1);
    assert.equal((await f.run(f.api.automationEvents())).overlay_controls.patch.farm.march,true);
    await f.run(f.api.automationConfigure(autoConfig({enabled:false})));
    assert(!f.find('bloodmoon_dig') && f.find('bloodmoon_attack'));
  });
  // ── 落地延迟校准与两发 ──
  const shotRows=async f=>JSON.parse(JSON.stringify((await f.run(f.api.candidates())).attack_requests.filter(r=>r.shot)));
  await test('calibrated mode fires exactly two shots per self arrival, planned from fallback landing delay',async()=>{
    const f=controlledFixture();f.me.state=2;f.move.arrive=100400;
    f.data.buildings.set('2_2',{members:new Set([2])});
    await f.run(f.api.automationConfigure(autoConfig({calibrate:true,lead_ms:150,interval_ms:200})));
    await advance(f,200);assert.equal(f.packets.length,0);
    await advance(f,100);assert.equal(f.packets.length,2);
    const rows=await shotRows(f);
    assert.deepEqual(rows.map(r=>r.shot),[1,2]);
    assert.deepEqual(rows.map(r=>r.planned_send),[100250,100270]);  // 400-150; gap=max(10,15+5)
    assert(rows.every(r=>r.event_kind==='arrival' && r.event_at===100400 && r.low===150 && r.high===165));
    await advance(f,1000);assert.equal(f.packets.length,2,'no third shot for the same event');
    const summary=await f.run(f.api.automationEvents());
    assert.equal(summary.calibrate,true);assert.equal(summary.timing.challenge.source,'fallback');
    assert.equal(summary.timing.gap_ms,20);
  });
  await test('accepted challenges become landing samples from our own battle start time',async()=>{
    const f=controlledFixture();let battle=null;
    f.module.seasonMapFindBattleByRoleId=id=>id===1?battle:null;
    for(let i=0;i<5;i++){
      if(i)await advance(f,1000);
      const sent=f.context.Date.now();
      await f.run(f.api.attack({roleId:2}));
      await advance(f,100);battle={startTime:sent+150+i,tId:2};
      f.packets[i].resolve({err:null,resp:{}});await f.run(f.api.candidates());
    }
    const timing=(await f.run(f.api.automationEvents())).timing;
    assert.equal(timing.challenge.count,5);assert.equal(timing.challenge.source,'challenge');
    assert.equal(timing.challenge.low,150);assert.equal(timing.challenge.high,154);
    assert.equal(timing.speed.source,'pooled');assert.equal(timing.speed.low,160);  // default +10 offset
  });
  await test('speed-up landing sample is 2*new arrive - old arrive - send time',async()=>{
    const f=fixture();assert.equal((await f.run(f.api.speedUp({}))).confirmed,true);
    const timing=(await f.run(f.api.automationEvents())).timing;
    assert.equal(timing.speed.count,1);
    const event=(await f.run(f.api.automationEvents())).events.find(e=>e.kind==='landing_sample');
    assert.equal(event.detail.kind,'speed');assert.equal(event.detail.value,100);
  });
  await test('calibrated mode targets the end of an enemy battle hidden from the attack queue',async()=>{
    const f=controlledFixture();
    f.enemy.state=3;
    f.module.getBuildingOpSnapshot=()=>({attackQueue:[],defenseQueue:[],
      battleQueue:[{attacker:f.enemy,defender:{id:200001,lId:30},robotDefender:false,startTime:95500}]});
    f.module.getTimerByRole=role=>role && role.id===2?{startTime:95500,endTime:100500}:null;
    f.module.seasonMapFindBattleByRoleId=id=>id===2?{startTime:95500,tId:200001}:null;
    await f.run(f.api.automationConfigure(autoConfig({calibrate:true,lead_ms:150,interval_ms:200})));
    assert.equal(f.packets.length,0,'not before the battle-end window');
    const pending=(await f.run(f.api.candidates({calibrate:true,mode:'predictive',lead_ms:150}))).attack[0];
    assert.deepEqual(JSON.parse(JSON.stringify(pending.reasons)),['目标战斗中']);assert.equal(pending.battle_window_ms,350);
    await advance(f,400);assert.equal(f.packets.length,2);
    const rows=await shotRows(f);
    assert.deepEqual(rows.map(r=>[r.shot,r.event_kind,r.event_at,r.planned_send]),[[1,'battle',100500,100350],[2,'battle',100500,100370]]);
  });
  await test('guard battles use the guard barrier (tId below 100000, as in the game)',async()=>{
    const f=controlledFixture();f.me.state=3;
    f.module.getTimerByRole=()=>({startTime:95000,endTime:100500});
    f.module.seasonMapFindBattleByRoleId=id=>id===1?{startTime:95000,tId:99999}:null;
    await f.run(f.api.automationConfigure(autoConfig({calibrate:true,lead_ms:150,barrier_guard_ms:10})));
    await advance(f,400);
    assert.deepEqual((await shotRows(f)).map(r=>[r.event_kind,r.barrier,r.planned_send]),[['guard',10,100360],['guard',10,100380]]);
  });
  await test('timing hook wraps SEASON_MAP.setValue, re-plans on patches and is removed on stop',async()=>{
    const f=controlledFixture();const original=function(p){this.v=p;return 'ok';};
    f.context.SEASON_MAP={setValue:original};
    await f.run(f.api.automationConfigure(autoConfig({calibrate:true,lead_ms:150})));
    assert.notEqual(f.context.SEASON_MAP.setValue,original);
    assert.equal(f.context.SEASON_MAP.setValue({a:1}),'ok');assert.deepEqual(f.context.SEASON_MAP.v,{a:1});
    await f.run(f.api.stop());assert.equal(f.context.SEASON_MAP.setValue,original);
  });
  // ── 胜率模型与阴司关系 ──
  const winArgs=(extra={})=>autoConfig({win_rate:95,interval_ms:200,...extra});
  await test('win model: 95% needs ~1.25x effective power, energy and season level both count',async()=>{
    const f=controlledFixture();
    f.context.__seasonCfg={list:[{seasonId:3,level:0,attr:[{200103:0},{200105:0},{200107:0}]},
      {seasonId:3,level:10,attr:[{200103:2000},{200105:300},{200107:5000}]}]};
    const pick=async(power,extra={})=>{
      Object.assign(f.enemy,{planPower:[power],power,energy:100,flagLv:0},extra);
      return (await f.run(f.api.candidates({win_rate:95}))).attack[0].reasons;
    };
    f.me.energy=100;f.me.flagLv=0;
    await f.run(f.api.automationConfigure(winArgs({enabled:false})));
    const elig=async power=>{Object.assign(f.enemy,{planPower:[power],power});
      return f.run(f.api.winCheck({roleId:2}));};
    assert((await elig(790)).win>=0.95);assert((await elig(810)).win<0.95);   // 1000/1.249≈800
    f.enemy.energy=40;assert((await elig(1100)).win>=0.95,'tired enemy is beatable');
    f.enemy.energy=100;assert((await elig(760)).win>=0.95);f.enemy.flagLv=10;assert((await elig(760)).win<0.95,'season damage multiplies (1.23^0.412)');
  });
  await test('relations: allies are skipped unless under the farm line and digging our ding; neutral ranks after enemy',async()=>{
    const f=controlledFixture();
    const ally={id:3,name:'ally',lId:30,state:1,power:300,planPower:[300],energy:100};
    const neutral={id:4,name:'neutral',lId:40,state:1,power:200,planPower:[200],energy:100};
    f.data.roles.set(3,ally);f.data.roles.set(4,neutral);
    f.data.buildings.get('1_1').members=new Set([1,2,3,4]);
    f.module.getBuildingOpSnapshot=()=>({attackQueue:[{role:f.enemy,arriveAt:0},{role:ally,arriveAt:0},{role:neutral,arriveAt:0}],defenseQueue:[]});
    const relations={legions:{30:'ally',40:'neutral'},ally_farm_line_wan:0.05};
    await f.run(f.api.automationConfigure(autoConfig({win_rate:95,interval_ms:200,lowest_power_first:true},{},{relations})));
    assert.equal(f.packets.length,1);assert.equal(f.packets[0].params.targetId,2,'enemy first even though neutral is weaker');
    const check=async id=>f.run(f.api.winCheck({roleId:id}));
    assert.equal((await check(3)).allowed,false,'ally not digging');
    f.data.buildings.set('5_5',{ownerId:10,members:new Set([3]),battleInfo:new Map([[3,{tId:1234}]])});
    await advance(f,600);
    assert.equal((await check(3)).allowed,true,'ally digging our ding below the line');
    ally.planPower=[600];ally.power=600;
    assert.equal((await check(3)).allowed,false,'ally above the farm line');
    assert.equal((await check(4)).allowed,true);
  });
  // ── 全自动 ──
  function autoFixture(){
    const f=controlledFixture();const calls=[];
    f.module.resurrection=p=>{calls.push(['resurrection',p]);return Promise.resolve({err:null});};
    f.module.confirmEnter=()=>{calls.push(['enter']);return Promise.resolve(true);};
    f.module.rebirth=()=>{calls.push(['rebirth']);return Promise.resolve(true);};
    f.module.startMove=p=>{calls.push(['move',p]);return Promise.resolve({err:null});};
    f.module.getSeasonMapMarchTimeByLength=steps=>steps*5;
    return {...f,calls};
  }
  const autoArgs=(auto={},extra={})=>autoConfig({win_rate:95},{enabled:false},{profile:'auto',auto:{pill_limit:2,...auto},...extra});
  await test('full auto waits for the free revive countdown, then confirms entry',async()=>{
    const f=autoFixture();f.me.state=4;f.me.allowRevive=true;f.me.reTime=100000+30000;f.me.dieNum=1;
    await f.run(f.api.automationConfigure(autoArgs()));
    await advance(f,1000);
    assert.equal(f.calls.length,0);
    let ev=await f.run(f.api.automationEvents());assert.match(ev.auto.status,/等待免费复活/);
    f.me.state=0;await advance(f,400);
    assert.deepEqual(f.calls.map(c=>c[0]),['enter']);
  });
  await test('full auto: free revives used up = watching state; pills are eaten there, but not after the legion is out',async()=>{
    const f=autoFixture();f.me.state=5;f.me.allowRevive=true;f.me.dieNum=6;f.me.reTimes=5;
    await f.run(f.api.automationConfigure(autoArgs({pill_limit:1})));await advance(f,400);
    assert.deepEqual(f.calls.map(c=>c[0]),['resurrection']);
    const g=autoFixture();g.me.state=5;g.me.allowRevive=false;g.me.dieNum=6;g.me.reTimes=5;
    await g.run(g.api.automationConfigure(autoArgs()));await advance(g,400);
    assert.deepEqual(g.calls,[],'阴司已淘汰，不吃丹');
  });
  await test('full auto: an active rebirth without any death still confirms entry; waiting for the first entry does not',async()=>{
    const f=autoFixture();f.me.state=0;f.me.dieNum=0;f.me.reTimes=1;
    await f.run(f.api.automationConfigure(autoArgs()));await advance(f,400);
    assert.deepEqual(f.calls.map(c=>c[0]),['enter']);
    const g=autoFixture();g.me.state=0;g.me.dieNum=0;g.me.reTimes=0;
    await g.run(g.api.automationConfigure(autoArgs()));await advance(g,400);assert.deepEqual(g.calls,[]);
  });
  await test('full auto eats revive pills when no free revive is allowed, and stops at the limit',async()=>{
    const f=autoFixture();f.me.state=4;f.me.allowRevive=false;f.me.dieNum=2;
    let count=10;f.context.UIHelperCount=()=>count;
    f.module.resurrection=p=>{f.calls.push(['resurrection',p]);count--;return Promise.resolve({err:null});};
    await f.run(f.api.automationConfigure(autoArgs({pill_limit:2})));
    await advance(f,400);assert.equal(f.calls.filter(c=>c[0]==='resurrection').length,1);
    await advance(f,3200);assert.equal(f.calls.filter(c=>c[0]==='resurrection').length,2);
    await advance(f,3200);assert.equal(f.calls.filter(c=>c[0]==='resurrection').length,2,'limit reached');
    let ev=await f.run(f.api.automationEvents());
    assert.equal(ev.auto.manual,true);assert.equal(ev.auto.pills_used,2);
    count--;await advance(f,400);   // a pill eaten by hand also counts
    assert.equal((await f.run(f.api.automationEvents())).auto.pills_used,3);
    await f.run(f.api.overlayControl({control:'pill_plus',value:true}));
    await advance(f,400);
    assert.equal(f.calls.filter(c=>c[0]==='resurrection').length,3,'+10 resumes automatic revives');
  });
  await test('full auto: low energy triggers active rebirth',async()=>{
    const f=autoFixture();f.me.state=1;f.me.energy=20;f.me.reTimes=0;
    f.data.buildings.get('1_1').members=new Set([1]);
    await f.run(f.api.automationConfigure(autoArgs({min_energy:30})));
    await advance(f,400);
    assert.deepEqual(f.calls.map(c=>c[0]),['rebirth']);
  });
  await test('full auto: a threat at my node makes me march to a safe own node; otherwise seek kills',async()=>{
    const f=autoFixture();f.me.state=1;f.me.energy=100;f.me.position={x:1,y:1};
    const boss={id:9,name:'boss',lId:20,state:1,power:5000,planPower:[5000],energy:100};
    f.data.roles.set(9,boss);
    f.data.buildings=new Map([['1_1',{ownerId:20,members:new Set([1,9])}],['2_2',{ownerId:10,members:new Set()}],
      ['3_3',{ownerId:20,members:new Set([2])}]]);
    f.enemy.state=1;
    f.scene.sourceMap.navPath=(x1,y1,x2,y2)=>[{x:x1,y:y1},{x:x2,y:y2}];
    f.scene.sourceMap.BuildingTileMap=new Map([['1_1',{buildingCfg:{buildingName:'金鼎'}}],['2_2',{buildingCfg:{buildingName:'木鼎'}}],['3_3',{buildingCfg:{buildingName:'水鼎'}}]]);
    await f.run(f.api.automationConfigure(autoArgs()));
    await advance(f,400);
    const moves=f.calls.filter(c=>c[0]==='move');
    assert.equal(moves.length,1);assert.deepEqual(JSON.parse(JSON.stringify(moves[0][1].to)),{x:2,y:2});
    boss.state=4;f.data.buildings.get('1_1').members=new Set([1]);
    await advance(f,1600);
    const seek=f.calls.filter(c=>c[0]==='move');
    assert.equal(seek.length,2);assert.deepEqual(JSON.parse(JSON.stringify(seek[1][1].to)),{x:3,y:3},'goes to the node with a beatable enemy');
  });
  function seekMap(f){
    f.me.state=1;f.me.energy=100;f.me.position={x:1,y:1};
    f.data.buildings=new Map([['1_1',{ownerId:10,members:new Set([1])}],['2_2',{ownerId:20,members:new Set()}],
      ['3_3',{ownerId:20,members:new Set([2])}]]);
    f.enemy.state=1;
    f.scene.sourceMap.navPath=(x1,y1,x2,y2)=>[{x:x1,y:y1},{x:x2,y:y2}];
    f.scene.sourceMap.BuildingTileMap=new Map([['1_1',{buildingCfg:{buildingName:'金鼎'}}],['2_2',{buildingCfg:{buildingName:'木鼎'}}],['3_3',{buildingCfg:{buildingName:'水鼎'}}]]);
  }
  // 1_1 是我所在的节点：3 号正飞过来，eta 秒后到；far=true 时 3_3 有一个现成能打的人。
  async function waitCase(eta,{far=true,auto={},steps=5}={}){
    const f=autoFixture();seekMap(f);
    f.module.getSeasonMapMarchTimeByLength=()=>steps;
    f.data.roles.set(3,{id:3,name:'慢',lId:20,state:2,power:400,planPower:[400],energy:100});
    f.data.moveInfos.set(3,{to:{x:1,y:1},start:90000,arrive:f.context.Date.now()+eta*1000});
    if(!far)f.enemy.state=4;
    await f.run(f.api.automationConfigure(autoArgs(auto)));await advance(f,400);
    const ev=await f.run(f.api.automationEvents());
    return {f,ev,moves:f.calls.filter(c=>c[0]==='move').map(c=>c[1].to.x+'_'+c[1].to.y)};
  }
  await test('full auto seek: an enemy node is left in two marches, each timed from a standing start',async()=>{
    const f=autoFixture();seekMap(f);f.uiCount=1e6;f.data.moveInfos.clear();
    f.data.roles.set(3,{id:3,name:'e3',lId:20,state:1,power:400,planPower:[400],energy:100});
    const own=()=>({ownerId:10,members:new Set()});
    f.data.buildings=new Map([['1_1',{ownerId:20,members:new Set([1])}],['2_2',own()],['4_4',own()],['3_3',{ownerId:20,members:new Set([2,3])}]]);
    // 2_2：2+30 步；4_4：8+8 步。都要先停下再出发。
    const steps={'1_1>2_2':2,'2_2>3_3':30,'1_1>4_4':8,'4_4>3_3':8};
    f.scene.sourceMap.navPath=(x1,y1,x2,y2)=>{const n=steps[x1+'_'+y1+'>'+x2+'_'+y2];
      return n?Array.from({length:n+1},(_,i)=>i?{x:x2,y:y2}:{x:x1,y:y1}):[];};
    f.module.getSeasonMapMarchTimeByLength=n=>n;
    await f.run(f.api.automationConfigure(autoArgs({gold_reserve:0},{speed_up:{enabled:true,max_times:0,interval_seconds:0}})));await advance(f,400);
    const plan=JSON.parse(JSON.stringify((await f.run(f.api.automationEvents())).events)).find(e=>e.kind==='auto_plan').detail;
    assert.equal(plan.key,'3_3');assert.equal(plan.leg,'home');assert.deepEqual(plan.dest,{x:4,y:4});assert.equal(plan.seconds,17,'8+8 秒再加 1 秒中转');
  });
  await test('full auto seek: skips a far node with one or two people left',async()=>{
    const go=async steps=>{const f=autoFixture();seekMap(f);f.uiCount=1e6;f.data.moveInfos.clear();f.module.getSeasonMapMarchTimeByLength=()=>steps;
      await f.run(f.api.automationConfigure(autoArgs({gold_reserve:0},{speed_up:{enabled:true,max_times:0,interval_seconds:0}})));
      await advance(f,400);return {moves:f.calls.filter(c=>c[0]==='move').length,status:(await f.run(f.api.automationEvents())).auto.status};};
    assert.equal((await go(5)).moves,1,'近的单人照去');
    const far=await go(60);assert.equal(far.moves,0);assert.match(far.status,/别处人太少/);
  });
  await test('full auto: does not sit waiting for a slow flyer when another kill is quicker',async()=>{
    const slow=await waitCase(24);
    assert.deepEqual(slow.moves,['3_3']);assert.match(slow.ev.auto.status,/^等人太慢，改去寻敌/);
    const plan=JSON.parse(JSON.stringify(slow.ev.events)).find(e=>e.kind==='auto_plan').detail;
    assert.equal(plan.stay.wait,24);assert(plan.score>plan.stay.rate);
    const soon=await waitCase(4);
    assert.deepEqual(soon.moves,[],'几秒内就到：留下来打');assert.match(soon.ev.auto.status,/本节点可杀 1 人$/);
    for(const eta of [8,18]){const near=await waitCase(eta);assert.deepEqual(near.moves,[],'20 秒内能打到：等他');assert.match(near.ev.auto.status,/等人飞来/);}
    const costly=await waitCase(24,{steps:400});
    assert.deepEqual(costly.moves,[],'去别处更慢：留下来等');assert.match(costly.ev.auto.status,/等人飞来/);
    const only=await waitCase(20,{far:false});
    assert.deepEqual(only.moves,[],'没有别的目标：等他');
    const off=await waitCase(20,{auto:{seek:false}});
    assert.deepEqual(off.moves,[],'寻敌关闭时不离开');
  });
  await test('full auto: a node whose only enemy arrives long after me ranks below one I can hit at once',async()=>{
    const f=autoFixture();seekMap(f);
    f.module.getSeasonMapMarchTimeByLength=()=>5;
    f.data.roles.set(3,{id:3,name:'慢',lId:20,state:2,power:400,planPower:[400],energy:100});
    f.data.moveInfos.set(3,{to:{x:2,y:2},start:90000,arrive:f.context.Date.now()+25000});
    await f.run(f.api.automationConfigure(autoArgs()));await advance(f,400);
    assert.deepEqual(f.calls.filter(c=>c[0]==='move').map(c=>c[1].to.x),[3]);
  });
  // 主攻 = 双击过并且已经到过的 3_3，之后人回到 30_3（例如复活）。near / far 两个鼎各有一个能打的人，far 离我更近、收益更高。
  async function mainCase({main=true,near=true,wait=400,threat=false}={}){
    const f=autoFixture();f.me.state=1;f.me.energy=100;f.me.position={x:30,y:3};f.me.lId=10;
    const extra=id=>f.data.roles.set(id,{id,name:'e'+id,lId:20,state:1,power:400,planPower:[400],energy:100});
    extra(3);extra(4);f.enemy.state=4;const foes=[3,4].map(id=>f.data.roles.get(id));foes.forEach(role=>{role.state=4;});
    f.data.buildings=new Map([['30_3',{ownerId:10,members:new Set([1])}],['3_3',{ownerId:20,members:new Set()}],
      ['5_5',{ownerId:threat?10:20,members:new Set(near?[3]:[])}],['28_3',{ownerId:threat?10:20,members:new Set([4])}]]);
    f.module.getSeasonMapMarchTimeByLength=steps=>steps;
    f.scene.sourceMap.navPath=(x1,y1,x2,y2)=>Array.from({length:Math.abs(x1-x2)+1},(_,i)=>i===Math.abs(x1-x2)?{x:x2,y:y2}:{x:x1-i*Math.sign(x1-x2),y:y1});
    f.scene.sourceMap.BuildingTileMap=new Map([...f.data.buildings.keys()].map(k=>[k,{buildingCfg:{buildingName:'金鼎'}}]));
    f.data.moveInfos.clear();f.uiCount=1e6;
    await f.run(f.api.automationConfigure(autoArgs({gold_reserve:0},{speed_up:{enabled:true,max_times:0,interval_seconds:0}})));
    if(main){
      await f.run(f.api.target({x:3,y:3}));await advance(f,400);
      f.me.position={x:3,y:3};f.data.buildings.get('30_3').members.delete(1);f.data.buildings.get('3_3').members.add(1);await advance(f,2000);
      const ev=await f.run(f.api.automationEvents());
      assert.deepEqual(JSON.parse(JSON.stringify([ev.march_target,ev.strike])),[{x:3,y:3},null],'到达后主攻保留，不会自己变成强攻');
      f.me.position={x:30,y:3};f.data.buildings.get('3_3').members.delete(1);f.data.buildings.get('30_3').members.add(1);
    }
    f.calls.length=0;foes.forEach(role=>{role.state=1;});
    if(threat){f.data.roles.set(9,{id:9,name:'boss',lId:20,state:1,power:5000,planPower:[5000],energy:100});f.data.buildings.get('30_3').members.add(9);}
    await advance(f,wait);
    return {f,ev:JSON.parse(JSON.stringify(await f.run(f.api.automationEvents()))),moves:f.calls.filter(c=>c[0]==='move').map(c=>c[1].to.x+'_'+c[1].to.y)};
  }
  await test('full auto seeks around the double-tapped main ding first, and crosses the map only after waiting',async()=>{
    const plain=await mainCase({main:false});assert.equal(plain.moves[0],'28_3','没有主攻：照旧按收益选');
    const main=await mainCase();assert.equal(main.moves[0],'5_5','有主攻：先去主攻附近');
    const plan=main.ev.events.filter(e=>e.kind==='auto_plan').at(-1).detail;assert.equal(plan.tier,0);assert.equal(plan.seek.main,'3_3');
    const hold=await mainCase({near:false,wait:5000});
    assert.deepEqual(hold.moves,[]);assert.match(hold.ev.auto.status,/主攻附近没有可杀的人/);
    const far=await mainCase({near:false,wait:11000});assert.equal(far.moves[0],'28_3','等了 10 秒仍没有才去远处');
    // 手动飞去别处不改主攻；取消后恢复按收益选。
    main.f.me.state=2;main.f.data.moveInfos.set(1,{to:{x:28,y:3},start:main.f.context.Date.now(),arrive:main.f.context.Date.now()+9000});
    await advance(main.f,400);
    assert.deepEqual(JSON.parse(JSON.stringify((await main.f.run(main.f.api.automationEvents())).march_target)),{x:3,y:3});
    assert.equal((await main.f.run(main.f.api.target({clear:true}))).target,null);
  });
  await test('full auto retreats toward the main-attack ding instead of the far side',async()=>{
    const away=await mainCase({threat:true,near:false});
    assert.equal(away.moves[0],'5_5');assert.equal(away.ev.events.filter(e=>e.kind==='auto_plan').at(-1).detail.why,'避战撤离');
    const plain=await mainCase({threat:true,near:false,main:false});assert.equal(plain.moves[0],'28_3');
  });
  await test('full auto low energy: revives at once when my node has nobody, instead of flying off weak',async()=>{
    const run=async(auto,setup=()=>{})=>{const f=autoFixture();seekMap(f);f.me.energy=20;f.me.reTimes=0;f.enemy.energy=5;setup(f);
      (await f.context.System.import('chunks:///_virtual/configs.ts')).SeasonConstantCfg.config.ReviveCountFree=3;
      await f.run(f.api.automationConfigure(autoArgs({min_energy:30,...auto})));await advance(f,400);return f.calls.map(c=>c[0]);};
    assert.deepEqual(await run({}),['rebirth'],'别的鼎有人可打也先复活');
    assert.deepEqual(await run({},f=>{f.me.energy=30;}),['move'],'没低于设定值：照常寻敌');
    assert.deepEqual(await run({},f=>{f.data.buildings.get('3_3').members.clear();f.data.buildings.get('1_1').members.add(2);}),[],'本节点有人可打：先打');
    assert.deepEqual(await run({low_energy:'crash'}),['move'],'撞死模式不变');
    const spent=f=>{f.me.reTimes=99;};
    assert.deepEqual(await run({},spent),['move'],'免费次数用完：不为此吃复活丹');
    assert.deepEqual(await run({},f=>{spent(f);f.enemy.state=4;}),['rebirth'],'全图没人可杀才按老规则复活');
  });
  await test('full auto seek: skips enemies our own side is already there to beat',async()=>{
    // 3_3 有一个 400 战力的敌人；guard 是同在 3_3 的我方战力，2_2 另有一个敌人时可作备选。
    const run=async({guard=0,enemies=1,other=false,marching=false,legion=10,relations,energy=100,free=0,wait=400}={})=>{
      const f=autoFixture();seekMap(f);f.me.energy=energy;f.me.reTimes=0;f.enemy.energy=5;
      (await f.context.System.import('chunks:///_virtual/configs.ts')).SeasonConstantCfg.config.ReviveCountFree=free;
      f.uiCount=1e6;f.data.moveInfos.clear();f.module.getSeasonMapMarchTimeByLength=()=>3;
      const add=(id,node,power,lId)=>{f.data.roles.set(id,{id,name:'r'+id,lId,state:1,power,planPower:[power],energy:100});f.data.buildings.get(node).members.add(id);};
      for(let i=1;i<enemies;i++)add(20+i,'3_3',400,20);
      if(other)add(30,'2_2',400,20);
      if(guard){add(40,'3_3',guard,legion);
        if(marching){f.data.buildings.get('3_3').members.delete(40);f.data.roles.get(40).state=2;f.data.moveInfos.set(40,{to:{x:3,y:3},start:90000,arrive:f.context.Date.now()+1000});}}
      await f.run(f.api.automationConfigure(autoArgs({gold_reserve:0},{speed_up:{enabled:true,max_times:0,interval_seconds:0},...(relations?{relations}:{})})));await advance(f,wait);
      const look=JSON.parse(JSON.stringify((await f.run(f.api.automationEvents())).events)).find(e=>e.kind==='auto_look').detail;
      return {calls:f.calls.map(c=>c[0]),status:(await f.run(f.api.automationEvents())).auto.status,to:f.calls.filter(c=>c[0]==='move').map(c=>c[1].to.x+'_'+c[1].to.y),look};
    };
    assert.deepEqual((await run()).to,['3_3']);
    const held=await run({guard:600});
    assert.deepEqual(held.to,[],'战力比我低但打得过的自己人在场，不去抢');assert.deepEqual(held.look.seek.guarded,['3_3']);
    assert.match(held.status,/剩下 1 个鼎有自己人能打/);
    // 与低耐力规则共存：有免费次数照常复活，用完了不为“被自己人占着”吃复活丹。
    assert.deepEqual((await run({guard:600,energy:45,wait:25000})).calls,[]);
    assert((await run({guard:600,energy:45,free:3,wait:25000})).calls.includes('rebirth'));
    // 不重复扣分：自己人比我强但打不完时，收益按剩下的人算，不再减半。
    const strong=await run({guard:1200,enemies:4}), alone=await run({enemies:3});
    assert.equal(strong.look.seek.best[0].score,alone.look.seek.best[0].score);assert.equal(strong.look.seek.best[0].taken,1);
    assert.deepEqual((await run({guard:600,other:true})).to,['2_2'],'去没有自己人的鼎');
    assert.deepEqual((await run({guard:600,marching:true})).to,[],'自己人先到也一样');
    assert.deepEqual((await run({guard:100})).to,['3_3'],'自己人打不过：照去');
    assert.deepEqual((await run({guard:600,enemies:4})).to,['3_3'],'人多，自己人打不完：照去');
    assert.deepEqual((await run({guard:600,relations:{legions:{},default:'enemy',priority:'weighted',neutral_weight:50,ally_threat:true,ally_cover:false}})).to,['3_3'],'关掉开关：不看自己人');
  });
  // 我在敌方鼎 5_5；唯一出口是己方 4_4，再往后是己方 2_2；另有己方 6_6 只在 twoDoors 时相邻。
  async function exitCase({trapped=false,falling=false,raided=false,boss=false,twoDoors=false,free=3,auto={},reject=false,prey=false,here=false,wait=400}={}){
    const f=autoFixture();f.me.state=1;f.me.energy=100;f.me.position={x:5,y:5};f.me.reTimes=0;f.enemy.state=4;
    (await f.context.System.import('chunks:///_virtual/configs.ts')).SeasonConstantCfg.config.ReviveCountFree=free;
    const own=(...ids)=>({ownerId:10,members:new Set(ids),curHP:1000,maxHP:1000});
    f.data.buildings=new Map([['5_5',{ownerId:20,members:new Set([1])}],['4_4',own()],['2_2',own()],['6_6',own()],['8_8',{ownerId:20,members:new Set()}]]);
    const add=(id,node,power,state=1)=>{f.data.roles.set(id,{id,name:'r'+id,lId:20,state,power,planPower:[power],energy:100});if(node)f.data.buildings.get(node).members.add(id);};
    if(prey)add(5,'8_8',400);
    if(here)add(6,'5_5',300);
    f.scene.sourceMap.navPath=(x1,y1,x2,y2)=>{
      const from=x1+'_'+y1,to=x2+'_'+y2,p=(...keys)=>keys.map(k=>({x:Number(k[0]),y:Number(k[2])}));
      if(from!=='5_5')return to==='4_4' && from==='8_8' || from==='4_4'?p(from,to):[];
      if(trapped)return [];
      if(to==='4_4')return p(from,to);
      if(to==='6_6')return twoDoors?p(from,to):p(from,'4_4',to);
      return p(from,'4_4',to);
    };
    f.scene.sourceMap.searchProbabilityPath=(x1,y1,x2,y2)=>[{x:x1,y:y1},{x:x2,y:y2}];   // 不看归属的路线：服务器会拒
    f.scene.sourceMap.BuildingTileMap=new Map([...f.data.buildings.keys()].map(k=>[k,{buildingCfg:{buildingName:'金鼎'}}]));
    f.data.moveInfos.clear();f.uiCount=1e6;f.module.getSeasonMapMarchTimeByLength=()=>3;
    if(reject)f.module.startMove=p=>{f.calls.push(['move',p]);return Promise.resolve({err:{error:'行军路线不通'}});};
    await f.run(f.api.automationConfigure(autoArgs({gold_reserve:0,seek:prey,...auto},{speed_up:{enabled:true,max_times:0,interval_seconds:0}})));
    await advance(f,700);const before=f.calls.length;
    if(boss)add(9,'5_5',5000);
    if(raided)add(7,'4_4',300);
    if(falling)f.data.buildings.get('4_4').curHP=200;
    if(raided)f.data.buildings.get('4_4').curHP=950;
    await advance(f,wait);
    const calls=f.calls.map(c=>c[0]==='move'?c[1].to.x+'_'+c[1].to.y:c[0]), ev=await f.run(f.api.automationEvents());
    return {before,calls,status:ev.auto.status,risk:JSON.parse(JSON.stringify(ev.events)).filter(e=>e.kind==='exit_risk').map(e=>e.detail),f};
  }
  await test('full auto trapped: revives out when a strong enemy comes, and never spams impossible marches',async()=>{
    const hit=await exitCase({trapped:true,boss:true});
    assert.deepEqual(hit.calls,['rebirth']);assert.equal(hit.risk[0].risk,'trapped');
    const broke=await exitCase({trapped:true,boss:true,free:0,wait:20000});
    assert.deepEqual(broke.calls,[],'没有免费次数：不发走不通的行军，也不吃丹');assert.match(broke.status,/走不了/);
    assert.deepEqual((await exitCase({trapped:true,prey:true,wait:5000})).calls,[],'刚被困先等一等');
    assert.deepEqual((await exitCase({trapped:true,prey:true,wait:10500})).calls.slice(0,1),['rebirth'],'困 10 秒没人可打');
    assert.deepEqual((await exitCase({trapped:true,wait:20000})).calls,[],'寻敌关闭且没有威胁：玩家自己决定');
  });
  await test('full auto leaves before its last way home falls',async()=>{
    assert.deepEqual((await exitCase()).calls,[],'出口稳固：不动');
    const cut=await exitCase({falling:true});
    assert.equal(cut.before,0);assert(['2_2','6_6'].includes(cut.calls[0]),'撤到不会失守的己方鼎：'+cut.calls);assert.equal(cut.risk[0].risk,'cut');
    assert(['2_2','6_6'].includes((await exitCase({raided:true})).calls[0]),'唯一出口正在被打');
    assert.deepEqual((await exitCase({falling:true,here:true})).calls.filter(c=>c!=='attack' && /_/.test(c)),[],'身边有人可杀：先打，不撤');
    assert.deepEqual((await exitCase({falling:true,twoDoors:true})).calls,[],'还有另一个稳固出口：不用撤');
    assert.deepEqual((await exitCase({falling:true,auto:{avoid:false}})).calls,[],'避战关闭：不撤');
  });
  await test('full auto seek does not enter a node whose only way home is falling',async()=>{
    const go=async hurt=>{const f=(await exitCase({prey:true,twoDoors:true,auto:{seek:false}})).f;f.calls.length=0;
      f.me.position={x:4,y:4};f.data.buildings.get('5_5').members.delete(1);f.data.buildings.get('4_4').members.add(1);
      if(hurt)f.data.buildings.get('4_4').curHP=200;
      await f.run(f.api.automationConfigure(autoArgs({gold_reserve:0},{speed_up:{enabled:true,max_times:0,interval_seconds:0}})));await advance(f,400);
      return f.calls.map(c=>c[0]==='move'?c[1].to.x+'_'+c[1].to.y:c[0]);};
    assert.deepEqual(await go(false),['8_8']);assert(!(await go(true)).includes('8_8'));
  });
  await test('rejected marches back off instead of repeating',async()=>{
    const r=await exitCase({boss:true,reject:true,wait:20000});
    assert(r.calls.length>=2 && r.calls.length<=5,'20 秒内最多 5 次，实际 '+r.calls.length);
    assert.equal(new Set(r.calls).size,r.calls.length,'同一个目的地不重发：'+r.calls);
  });
  await test('predictive speed-up waits out the cooldown and slows down when rejected',async()=>{
    const run=async refuse=>{
      const f=autoFixture();f.me.state=2;f.uiCount=1e6;f.data.moveInfos.set(1,{to:{x:3,y:3},start:90000,arrive:f.context.Date.now()+4000000});
      (await f.context.System.import('chunks:///_virtual/configs.ts')).SeasonConstantCfg.config.MarchSpeedUpCD=2;
      const at=[],service=f.manager.service;
      f.manager.service=(fn,args)=>{if(fn!==f.rpc.moveSpeedUp)return service(fn,args);at.push(f.context.Date.now());
        return Promise.resolve(refuse?{err:{code:350038,error:'行军加速CD中，请稍后再试'}}:{err:null,resp:{}});};
      await f.run(f.api.automationConfigure(autoArgs({gold_reserve:0},{execution:'predictive',speed_up:{enabled:true,max_times:0,interval_seconds:0}})));
      await advance(f,9000);return at.map((t,i)=>i?t-at[i-1]:0).slice(1);
    };
    const ok=await run(false);assert(ok.length>=3);assert(ok.every(g=>g>=2052 && g<=2300),'成功后按冷却发：'+ok);
    const no=await run(true);assert(no.length>=3 && no.length<=6);assert(no.at(-1)>=1200,'连续被拒越等越久：'+no);
  });
  await test('full auto march: keeps speeding up even when someone I cannot beat is at the destination',async()=>{
    for(const execution of [undefined,'predictive']){
      const f=autoFixture();seekMap(f);f.uiCount=1e6;f.data.moveInfos.clear();f.module.getSeasonMapMarchTimeByLength=()=>5;
      const speeds=()=>f.sent.filter(p=>p.fn===f.rpc.moveSpeedUp).length;
      f.module.startMove=async p=>{f.calls.push(['move',p]);f.me.state=2;f.data.moveInfos.set(1,{to:{...p.to},start:f.context.Date.now(),arrive:f.context.Date.now()+400000});
        f.data.roles.set(9,{id:9,name:'boss',lId:20,state:1,power:5000,planPower:[5000],energy:100});f.data.buildings.get('3_3').members.add(9);return {err:null};};
      await f.run(f.api.automationConfigure(autoArgs({gold_reserve:0},{...(execution?{execution}:{}),speed_up:{enabled:true,max_times:0,interval_seconds:0}})));
      await advance(f,400);f.signals.marchUpdated.emit();await advance(f,800);assert(speeds()>=1);
      await advance(f,61000);assert.equal((await f.run(f.api.automationEvents())).march_target,null,'自己发的长途行军不会被当成手动指定');
    }
  });
  await test('full auto: fights whoever is beatable here before retreating from a threat; waits for nobody',async()=>{
    const go=async setup=>{const f=autoFixture();f.me.state=1;f.me.energy=100;f.me.position={x:1,y:1};f.data.moveInfos.clear();
      f.data.roles.set(9,{id:9,name:'boss',lId:20,state:1,power:5000,planPower:[5000],energy:100});
      f.data.buildings=new Map([['1_1',{ownerId:20,members:new Set([1,2,9])}],['2_2',{ownerId:10,members:new Set()}]]);
      f.scene.sourceMap.navPath=(x1,y1,x2,y2)=>[{x:x1,y:y1},{x:x2,y:y2}];
      f.enemy.state=1;setup(f);await f.run(f.api.automationConfigure(autoArgs()));await advance(f,400);return f;};
    const moves=f=>f.calls.filter(c=>c[0]==='move').length;
    const f=await go(()=>{});assert.equal(moves(f),0);assert.equal(f.packets[0].params.targetId,2);
    f.enemy.state=4;f.data.buildings.get('1_1').members.delete(2);await advance(f,400);assert.equal(moves(f),1,'打完就撤');
    const late=await go(f=>{f.enemy.state=2;f.data.buildings.get('1_1').members.delete(2);f.data.moveInfos.set(2,{to:{x:1,y:1},start:90000,arrive:120000});});
    assert.equal(moves(late),1,'能打的人还要等很久：先撤');
    // 都在路上：能打的先到就留下，强敌先到就撤。
    const race=(prey,boss)=>go(f=>{const now=f.context.Date.now();f.enemy.state=2;f.data.roles.get(9).state=2;
      const here=f.data.buildings.get('1_1').members;here.delete(2);here.delete(9);
      f.data.moveInfos.set(2,{to:{x:1,y:1},start:90000,arrive:now+prey});f.data.moveInfos.set(9,{to:{x:1,y:1},start:90000,arrive:now+boss});});
    const first=await race(7500,9000);assert.equal(moves(first),0,'低战先到：留下');
    // 低战落地先打他；他没了、只剩强敌，就撤。
    first.data.moveInfos.delete(2);first.enemy.state=1;first.data.buildings.get('1_1').members.add(2);await advance(first,400);
    assert.equal(moves(first),0);assert.equal(first.packets.at(-1).params.targetId,2);
    first.data.moveInfos.delete(9);first.data.roles.get(9).state=1;first.data.buildings.get('1_1').members.add(9);
    first.enemy.state=4;first.data.buildings.get('1_1').members.delete(2);await advance(first,400);assert.equal(moves(first),1,'打完只剩强敌：撤');
    assert.equal(moves(await race(9000,7500)),1,'强敌先到：撤');
  });
  await test('full auto seek: a lone target is discounted against a node with several',async()=>{
    const f=autoFixture();seekMap(f);
    [3,4].forEach(id=>f.data.roles.set(id,{id,name:'e'+id,lId:20,state:1,power:400,planPower:[400],energy:100}));
    f.data.buildings.get('2_2').members=new Set([3,4]);   // 2_2 两个人但更远，3_3 一个人更近
    f.scene.sourceMap.navPath=(x1,y1,x2,y2)=>Array.from({length:x2===3?6:24},(_,i)=>i?{x:x2,y:y2}:{x:x1,y:y1});
    f.uiCount=1e6;f.data.moveInfos.clear();f.module.getSeasonMapMarchTimeByLength=steps=>steps;
    await f.run(f.api.automationConfigure(autoArgs({gold_reserve:0},{speed_up:{enabled:true,max_times:0,interval_seconds:0}})));await advance(f,400);
    const plan=JSON.parse(JSON.stringify((await f.run(f.api.automationEvents())).events)).find(e=>e.kind==='auto_plan').detail;
    const score=Object.fromEntries(plan.seek.best.map(b=>[b.key,b.score]));
    assert.equal(plan.key,'2_2');assert(score['3_3']*2>score['2_2'],'不打折的话会去单人鼎：'+JSON.stringify(score));
  });
  await test('full auto: under 50 energy falls back after 20s with nobody killable; above 50 only warns',async()=>{
    const f=autoFixture();seekMap(f);f.enemy.state=4;f.me.energy=45;f.me.reTimes=0;
    await f.run(f.api.automationConfigure(autoArgs({min_energy:30})));
    await advance(f,10000);
    assert.equal(f.calls.length,0);
    let ev=await f.run(f.api.automationEvents());
    assert.match(ev.auto.status,/找不到可杀的人.*秒后执行兜底/);
    assert(ev.events.some(e=>e.kind==='auto_no_target'));
    await advance(f,10500);
    assert.deepEqual(f.calls.map(c=>c[0]),['rebirth']);
    const g=autoFixture();seekMap(g);g.enemy.state=4;g.me.energy=60;
    await g.run(g.api.automationConfigure(autoArgs({min_energy:30})));
    await advance(g,30000);
    assert.equal(g.calls.length,0);
    assert.match((await g.run(g.api.automationEvents())).auto.status,/找不到可杀的人（耐力 60）$/);
    const h=autoFixture();seekMap(h);h.enemy.state=4;h.me.energy=45;
    await h.run(h.api.automationConfigure(autoArgs({min_energy:30,seek:false})));
    await advance(h,30000);
    assert.equal(h.calls.length,0,'seek off: player is in control, no 20s fallback');
  });
  await test('full auto: crash fallback stays put when a strong enemy is already on my node',async()=>{
    const f=autoFixture();seekMap(f);f.enemy.state=4;f.me.energy=20;
    f.data.roles.set(9,{id:9,name:'boss',lId:20,state:1,power:5000,planPower:[5000],energy:100});
    f.data.buildings.get('1_1').members=new Set([1,9]);f.data.buildings.get('2_2').members=new Set([9]);
    await f.run(f.api.automationConfigure(autoArgs({min_energy:30,low_energy:'crash'})));
    await advance(f,3000);
    assert.equal(f.calls.length,0);
    assert.match((await f.run(f.api.automationEvents())).auto.status,/留在强敌所在节点/);
  });
  await test('full auto re-plans when a march is rejected, and retries a hung request after 10s',async()=>{
    const f=autoFixture();seekMap(f);
    f.data.buildings.get('2_2').members=new Set([4]);
    f.data.roles.set(4,{id:4,name:'e2',lId:20,state:1,power:400,planPower:[400],energy:100});
    let reject=true;
    f.module.startMove=p=>{f.calls.push(['move',p]);
      return Promise.resolve(reject && p.to.x===f.calls.find(c=>c[0]==='move')[1].to.x?{err:{code:1}}:{err:null});};
    await f.run(f.api.automationConfigure(autoArgs()));
    await advance(f,400);
    const first=f.calls[0][1].to.x;
    await advance(f,400);
    const moves=f.calls.filter(c=>c[0]==='move');
    assert.equal(moves.length,2);assert.notEqual(moves[1][1].to.x,first,'rejected destination skipped');
    assert((await f.run(f.api.automationEvents())).events.some(e=>e.kind==='auto_replan'));
    const g=autoFixture();seekMap(g);let hung=0;
    g.module.startMove=p=>{g.calls.push(['move',p]);hung++;return new Promise(()=>{});};
    await g.run(g.api.automationConfigure(autoArgs()));
    await advance(g,5000);assert.equal(hung,1);
    await advance(g,6000);
    const ev=await g.run(g.api.automationEvents());
    assert(ev.events.some(e=>e.kind==='auto_march' && /请求超时/.test(e.detail.error)));
    assert.match(ev.auto.status,/找不到可杀的人/,'timed out request does not freeze the autopilot');
  });
  await test('full auto adopts a manual march as the target; our own marches are not adopted',async()=>{
    const f=autoFixture();seekMap(f);f.enemy.state=4;
    await f.run(f.api.automationConfigure(autoArgs()));
    f.me.state=2;f.data.moveInfos.set(1,{to:{x:2,y:2},start:100500,arrive:130000});
    await advance(f,400);
    let ev=await f.run(f.api.automationEvents());
    assert.deepEqual(JSON.parse(JSON.stringify(ev.march_target)),{x:2,y:2});
    assert(ev.events.some(e=>e.kind==='manual_march'));
    const g=autoFixture();seekMap(g);
    await g.run(g.api.automationConfigure(autoArgs()));
    await advance(g,400);
    const to=g.calls.find(c=>c[0]==='move')[1].to;
    g.me.state=2;g.data.moveInfos.set(1,{to:{x:to.x,y:to.y},start:100500,arrive:130000});
    await advance(g,400);
    assert.equal((await g.run(g.api.automationEvents())).march_target,null);
  });
  await test('target and strike are dropped when the battlefield changes; pause reason is shown',async()=>{
    const f=autoFixture();seekMap(f);f.enemy.state=4;
    await f.run(f.api.automationConfigure(autoArgs()));
    await f.run(f.api.strike({x:3,y:3}));
    f.module.enteredMapId=8;f.data.id=8;await advance(f,400);
    const ev=await f.run(f.api.automationEvents());
    assert.equal(ev.march_target,null);assert.equal(ev.strike,null);
  });
  // ── 强攻 ──
  function strikeMap(f){
    f.me.state=1;f.me.energy=100;f.me.position={x:1,y:1};
    const boss={id:9,name:'boss',lId:20,state:1,power:5000,planPower:[5000],energy:100};
    f.data.roles.set(9,boss);f.enemy.state=1;
    f.data.buildings=new Map([['1_1',{ownerId:10,members:new Set([1])}],['2_2',{ownerId:10,members:new Set()}],
      ['3_3',{ownerId:20,members:new Set([2,9])}]]);
    f.scene.sourceMap.navPath=(x1,y1,x2,y2)=>[{x:x1,y:y1},{x:x2,y:y2}];
    f.scene.sourceMap.BuildingTileMap=new Map([['1_1',{buildingCfg:{buildingName:'金鼎'}}],['2_2',{buildingCfg:{buildingName:'木鼎'}}],['3_3',{buildingCfg:{buildingName:'水鼎'}}]]);
    return boss;
  }
  await test('strike: full auto marches to the target even with a stronger enemy there, and leaves when the challenge misses',async()=>{
    const f=autoFixture();const boss=strikeMap(f);
    await f.run(f.api.automationConfigure(autoArgs()));
    assert.equal((await f.run(f.api.strike({x:3,y:3}))).strike.x,3);
    await advance(f,400);
    let moves=f.calls.filter(c=>c[0]==='move');
    assert.equal(moves.length,1);assert.deepEqual(JSON.parse(JSON.stringify(moves[0][1].to)),{x:3,y:3});
    f.me.position={x:3,y:3};f.data.buildings.get('3_3').members=new Set([1,2,9]);
    await advance(f,400);assert.equal(f.calls.filter(c=>c[0]==='move').length,1,'gives the challenge a moment first');
    await advance(f,1200);
    moves=f.calls.filter(c=>c[0]==='move');
    assert.equal(moves.length,2);assert.equal(moves[1][1].to.x,2,'retreats to the nearest safe own node');
    const ev=await f.run(f.api.automationEvents());assert.deepEqual(JSON.parse(JSON.stringify(ev.strike)),{x:3,y:3});
    assert.equal((await f.run(f.api.strike({clear:true}))).strike,null);
  });
  await test('strike: no beatable target means a prompt and no march',async()=>{
    const f=autoFixture();strikeMap(f);f.data.buildings.get('3_3').members=new Set([9]);
    await f.run(f.api.automationConfigure(autoArgs()));
    await f.run(f.api.strike({x:3,y:3}));await advance(f,400);
    assert.equal(f.calls.filter(c=>c[0]==='move').length,0);
    assert.match((await f.run(f.api.automationEvents())).auto.status,/没有能打过的人/);
  });
  await test('double tap sets the next target; the button on it toggles strike; a new target drops the old strike',async()=>{
    const f=autoFixture();strikeMap(f);
    const proto={openBuilding(x,y){this.opened=[x,y];}};const op=Object.create(proto);
    f.ui.findOpen=cfg=>cfg.id==='SeasonMapUI'?{view:{op}}:null;
    await f.run(f.api.automationConfigure(autoConfig({win_rate:95},{enabled:false})));
    const view=async()=>JSON.parse(JSON.stringify(await f.run(f.api.automationEvents())));
    op.openBuilding(3,3);await advance(f,200);op.openBuilding(3,3);
    let ev=await view();assert.deepEqual(ev.march_target,{x:3,y:3});assert.equal(ev.strike,null,'double tap does not set strike');
    await f.run(f.api.pressTargetButton());
    ev=await view();assert.deepEqual(ev.strike,{x:3,y:3});
    await f.run(f.api.pressTargetButton());
    assert.equal((await view()).strike,null,'pressing again cancels strike');
    await f.run(f.api.pressTargetButton());
    op.openBuilding(2,2);await advance(f,100);op.openBuilding(2,2);
    ev=await view();assert.deepEqual(ev.march_target,{x:2,y:2});assert.equal(ev.strike,null,'switching target drops strike');
    op.openBuilding(2,2);await advance(f,100);op.openBuilding(2,2);
    assert.equal((await view()).march_target,null,'double tap again clears the target');
    await f.run(f.api.stop());assert.equal(proto.openBuilding.__e0e1Strike,undefined,'unhooked on stop');
  });
  // 地图触摸层铺满全屏并先收到触摸，按 Cocos 的顺序派发：捕获监听在前，再到地图自己的监听。
  function strikeButtonFixture(){
    const f=overlayFixture();strikeMap(f);f.me.state=2;
    class Vec3{constructor(x=0,y=0,z=0){Object.assign(this,{x,y,z});}}
    f.cc.Vec3=Vec3;f.cc.Node.EventType.TOUCH_CANCEL='cancel';
    f.cc.UITransform.prototype.convertToNodeSpaceAR=function(w,out){out.x=w.x-500;out.y=w.y-300;return out;};
    const name=new f.cc.Node('name');
    f.scene.sourceMap.BuildingTileMap.set('3_3',{buildingCfg:{buildingName:'水鼎'},getTopUI:()=>({buildingNameLabel:{node:name},node:name})});
    const caught=[],map=[];
    f.scene._touchNode={isValid:true,on(type,fn,target,capture){assert.equal(capture,true);caught.push({type,fn,target});},
      off(type,fn,target,capture){const i=caught.findIndex(c=>c.type===type && c.fn===fn && c.target===target && capture);if(i>=0)caught.splice(i,1);}};
    f.scene._mapScreenToWorld=(from,to)=>{to.x=from.x*2;to.y=from.y*2;};
    const touch=(type,x,y,fingers=1)=>{
      const e={type,getLocation:()=>({x,y}),getAllTouches:()=>Array(fingers).fill({})};
      for(const c of caught.filter(c=>c.type===type)){c.fn.call(c.target,e);if(e.propagationImmediateStopped)break;}
      if(!e.propagationImmediateStopped)map.push(type);
    };
    const view=async()=>JSON.parse(JSON.stringify(await f.run(f.api.automationEvents())));
    return {...f,name,caught,map,touch,view,button:()=>f.find('e0e1_strike_button',name)};
  }
  await test('strike button on the map: a tap reaches it through the map touch layer and never reaches the map',async()=>{
    const f=strikeButtonFixture();
    await f.run(f.api.automationConfigure(autoConfig({win_rate:95},{enabled:false})));
    f.touch('start',250,150);f.touch('end',250,150);assert.deepEqual(f.map,['start','end'],'no target: the map is untouched');
    await f.run(f.api.target({x:3,y:3}));assert(f.button());assert.equal(f.caught.length,4);f.map.length=0;
    f.touch('start',250,150);f.touch('move',251,150);f.touch('end',252,150);
    assert.deepEqual((await f.view()).strike,{x:3,y:3});assert.deepEqual(f.map,[]);
    f.touch('start',250,150);f.touch('end',250,150);assert.equal((await f.view()).strike,null,'tapping again cancels');
    f.touch('start',250,150);f.touch('end',400,150);assert.equal((await f.view()).strike,null,'sliding off cancels the tap');
    f.map.length=0;
    f.touch('start',300,150);f.touch('move',300,151);f.touch('end',300,151);
    assert.deepEqual(f.map,['start','move','end'],'beside the button the map works as usual');
    f.touch('start',250,150,2);f.touch('end',250,150);assert.equal((await f.view()).strike,null,'two fingers are a pinch');
    await f.run(f.api.target({clear:true}));assert.equal(f.caught.length,0,'unhooked with the button');
    await f.run(f.api.target({x:3,y:3}));assert.equal(f.caught.length,4);
    await f.run(f.api.stop());assert.equal(f.caught.length,0,'unhooked on stop');
  });
  await test('strike button in the overlay follows the main target; farming shows neither button',async()=>{
    const f=strikeButtonFixture(),text=()=>f.find('bloodmoon_strike').children[0].getComponent(f.cc.Label).string;
    for(const args of [autoConfig({win_rate:95},{enabled:false}),autoArgs()]){
      await f.run(f.api.automationConfigure(args));await f.run(f.api.target({clear:true}));
      f.find('bloodmoon_strike').handlers.end({});assert.equal((await f.view()).strike,null,'nothing to strike yet');
      await f.run(f.api.target({x:3,y:3}));
      f.find('bloodmoon_strike').handlers.end({});assert.deepEqual((await f.view()).strike,{x:3,y:3});assert.equal(text(),'停攻');
      f.find('bloodmoon_strike').handlers.end({});assert.equal((await f.view()).strike,null);assert.equal(text(),'强攻');
    }
    const log=(await f.view()).events.filter(e=>e.kind==='strike_button');
    assert(log.length>=6 && log.every(e=>e.detail.from==='悬浮窗'));
    await f.run(f.api.automationConfigure(autoConfig({win_rate:95},{enabled:false},{profile:'farm'})));
    await f.run(f.api.target({x:3,y:3}));
    assert(!f.find('bloodmoon_strike'));assert(!f.button());
  });
  await test('full auto goes to the marked target as soon as it can march, even past threats, then resumes normal play',async()=>{
    const f=autoFixture();const boss=strikeMap(f);
    f.data.buildings.get('1_1').members=new Set([1,9]);f.data.buildings.get('1_1').ownerId=20;  // threat at my node
    f.data.buildings.get('3_3').members=new Set([9]);
    await f.run(f.api.target({x:3,y:3}));
    await f.run(f.api.automationConfigure(autoArgs()));await advance(f,400);
    let moves=f.calls.filter(c=>c[0]==='move');
    assert.equal(moves.length,1);assert.deepEqual(JSON.parse(JSON.stringify(moves[0][1].to)),{x:3,y:3},'forced target, not the safe retreat');
    f.me.position={x:3,y:3};f.data.buildings.get('1_1').members=new Set();f.data.buildings.get('3_3').members=new Set([1]);
    await advance(f,1600);
    const ev=JSON.parse(JSON.stringify(await f.run(f.api.automationEvents())));
    assert.deepEqual(JSON.parse(JSON.stringify(ev.march_target)),{x:3,y:3},'到达后仍是主攻');
  });
  await test('semi-auto also marches to a double-tapped target, and stops after reaching it',async()=>{
    const f=autoFixture();strikeMap(f);
    await f.run(f.api.automationConfigure(autoConfig({win_rate:95},{enabled:false})));
    await advance(f,400);assert.equal(f.calls.filter(c=>c[0]==='move').length,0,'semi does not seek by itself');
    await f.run(f.api.target({x:3,y:3}));await advance(f,400);
    let moves=f.calls.filter(c=>c[0]==='move');
    assert.equal(moves.length,1);assert.deepEqual(JSON.parse(JSON.stringify(moves[0][1].to)),{x:3,y:3});
    f.me.position={x:3,y:3};f.data.buildings.get('3_3').members=new Set([1]);
    await advance(f,1600);
    f.me.position={x:1,y:1};await advance(f,2000);
    assert.equal(f.calls.filter(c=>c[0]==='move').length,1,'no further marches once the target is done');
  });
  await test('semi-auto strike marches like full auto and leaves when the challenge misses',async()=>{
    const f=autoFixture();strikeMap(f);
    await f.run(f.api.automationConfigure(autoConfig({win_rate:95},{enabled:false})));
    await f.run(f.api.strike({x:3,y:3}));await advance(f,400);
    assert.equal(f.calls.filter(c=>c[0]==='move').length,1);
    f.me.position={x:3,y:3};f.data.buildings.get('3_3').members=new Set([1,2,9]);
    await advance(f,1600);
    const moves=f.calls.filter(c=>c[0]==='move');
    assert.equal(moves.length,2);assert.equal(moves[1][1].to.x,2);
  });
  await test('full auto keeps fighting when the marked target cannot be marched to',async()=>{
    const f=autoFixture();strikeMap(f);
    f.data.buildings.get('1_1').members=new Set([1,2]);
    f.scene.sourceMap.navPath=(x1,y1,x2,y2)=>x2===3?[]:[{x:x1,y:y1},{x:x2,y:y2}];
    await f.run(f.api.automationConfigure(autoArgs()));
    await f.run(f.api.target({x:3,y:3}));await advance(f,400);
    assert.equal(f.calls.filter(c=>c[0]==='move').length,0);
    assert.match((await f.run(f.api.automationEvents())).auto.status,/指定目标暂不可行军；本节点可杀/);
  });
  await test('full auto picks by win rate only and has its own speed switch',async()=>{
    const f=autoFixture();seekMap(f);
    await f.run(f.api.automationConfigure(autoConfig({win_rate:95,power_limit:1},{enabled:false},{profile:'auto',auto:{}})));await advance(f,400);
    assert.deepEqual(f.calls.filter(c=>c[0]==='move').map(c=>c[1].to.x),[3],'战力上限不拦全自动');
    const config=async()=>JSON.parse(JSON.stringify(await f.run(f.api.automationEvents()))).events.filter(e=>e.kind==='configured').pop().detail;
    assert.equal((await config()).speed_up.enabled,true,'半自动的自动行军关着也加速');
    await f.run(f.api.overlayControl({control:'speed',value:false}));
    assert.equal((await config()).speed_up.enabled,false);
    const patch=JSON.parse(JSON.stringify((await f.run(f.api.automationEvents())).overlay_controls.patch));
    assert.deepEqual(patch,{auto:{speed:false}},'只改全自动自己的开关');
  });
  // ── 自动强攻 ──
  // 我在 1_1（己方），2_2 己方；3_3、4_4 是别家的鼎，5_5 是别家营地。crowd 往节点上放 n 个能打的和 b 个强敌。
  function stormMap(f){
    f.me.state=1;f.me.energy=100;f.me.position={x:1,y:1};f.data.roles.delete(2);
    const node=(owner,extra)=>({ownerId:owner,members:new Set(),...extra});
    f.data.buildings=new Map([['1_1',node(10)],['2_2',node(10)],['3_3',node(20)],['4_4',node(30)],['5_5',node(30,{bType:1})]]);
    f.data.buildings.get('1_1').members.add(1);
    f.scene.sourceMap.navPath=(x1,y1,x2,y2)=>[{x:x1,y:y1},{x:x2,y:y2}];
    f.scene.sourceMap.BuildingTileMap=new Map([...f.data.buildings.keys()].map(k=>[k,{buildingCfg:{buildingName:k==='5_5'?'营地':'石鼎'}}]));
    f.module.getSeasonMapMarchTimeByLength=()=>5;
    let id=100;
    f.crowd=(key,lId,n,b=0)=>{for(let i=0;i<n+b;i++){const power=i<n?100:5000;id++;
      f.data.roles.set(id,{id,name:'r'+id,lId,state:1,power,planPower:[power],energy:100});f.data.buildings.get(key).members.add(id);}};
    f.goes=()=>f.calls.filter(c=>c[0]==='move').map(c=>c[1].to.x+'_'+c[1].to.y);
    f.view=async()=>JSON.parse(JSON.stringify(await f.run(f.api.automationEvents())));
    f.ends=async()=>(await f.view()).events.filter(e=>e.kind==='storm_end').map(e=>e.detail);
    f.land=key=>{const [x,y]=key.split('_').map(Number);f.data.buildings.forEach(b=>b.members.delete(1));f.me.position={x,y};f.data.buildings.get(key).members.add(1);};
    return f;
  }
  const neutral30={relations:{legions:{30:'neutral'}}};
  await test('storm: one strong enemy guarding a crowd is attacked; too few kills or too many strong ones is not',async()=>{
    for(const [n,b,go] of [[4,1,true],[3,1,false],[6,2,true],[6,3,false]]){
      const f=stormMap(autoFixture());f.crowd('3_3',20,n,b);
      await f.run(f.api.automationConfigure(autoArgs()));await advance(f,400);
      assert.deepEqual(f.goes(),go?['3_3']:[],n+' 可杀 '+b+' 强敌');
      const ev=await f.view();
      assert.equal(!!ev.auto.storm,go);assert.equal(ev.strike,null,'自动强攻不冒充玩家设的强攻');assert.equal(ev.march_target,null);
    }
    const off=stormMap(autoFixture());off.crowd('3_3',20,6,1);
    await off.run(off.api.automationConfigure(autoArgs({storm:false})));await advance(off,400);assert.deepEqual(off.goes(),[]);
  });
  await test('storm: hostile legions come before neutral ones; the next legion is used when the first has nothing worth it',async()=>{
    const f=stormMap(autoFixture());f.crowd('3_3',20,4,1);f.crowd('4_4',30,9,1);
    await f.run(f.api.automationConfigure(autoArgs({},neutral30)));await advance(f,400);
    assert.deepEqual(f.goes(),['3_3'],'敌对先于中立，哪怕中立人更多');
    assert.deepEqual((await f.view()).auto.rank.map(r=>r.relation),['enemy','neutral']);
    const g=stormMap(autoFixture());g.crowd('3_3',20,6,3);g.crowd('4_4',30,9,1);
    await g.run(g.api.automationConfigure(autoArgs({},neutral30)));await advance(g,400);
    assert.deepEqual(g.goes(),['4_4'],'敌对没有值得打的，看下一家');
    const h=stormMap(autoFixture());h.crowd('3_3',20,4,1);h.crowd('4_4',30,9,1);
    await h.run(h.api.automationConfigure(autoArgs()));await advance(h,400);
    assert.deepEqual(h.goes(),['4_4'],'都敌对时能打过的人多的阴司在前');
  });
  await test('legion order dragged by the player decides storms and who is hit first at one node',async()=>{
    const order={relations:{legions:{30:'neutral'},order:['30']}};
    const f=stormMap(autoFixture());f.crowd('3_3',20,9,1);f.crowd('4_4',30,9,1);
    await f.run(f.api.automationConfigure(autoArgs({},order)));await advance(f,400);
    assert.deepEqual(f.goes(),['4_4'],'拖到最前的中立先打');
    assert.deepEqual((await f.view()).auto.rank.map(r=>r.relation),['neutral','enemy'],'没排到的接在后面');
    const g=stormMap(autoFixture());g.crowd('3_3',30,3,1);g.crowd('4_4',20,9,1);
    await g.run(g.api.automationConfigure(autoArgs({},order)));await advance(g,400);
    assert.deepEqual(g.goes(),['4_4'],'排第一的没有值得打的，看下一家');
    const pick=async ids=>{const h=controlledFixture();h.enemy.power=h.enemy.planPower[0]=500;
      const other={id:3,name:'o',lId:30,state:1,power:400,planPower:[400]};
      h.data.roles.set(3,other);h.data.buildings.get('1_1').members.add(3);
      h.module.getBuildingOpSnapshot=()=>({attackQueue:[{role:h.enemy,arriveAt:0},{role:other,arriveAt:0}],defenseQueue:[]});
      await h.run(h.api.automationConfigure(autoConfig({win_rate:95},{},{relations:{legions:{30:'neutral'},order:ids}})));
      return h.packets[0].params.targetId;};
    assert.equal(await pick([]),2);assert.equal(await pick(['30','20']),3);assert.equal(await pick(['20','30']),2);
  });
  await test('storm: enemy camps are storm targets only; a better safe node still wins',async()=>{
    const f=stormMap(autoFixture());f.crowd('5_5',30,5,1);
    await f.run(f.api.automationConfigure(autoArgs()));await advance(f,400);assert.deepEqual(f.goes(),['5_5']);
    const w=stormMap(autoFixture());w.crowd('5_5',30,5,1);w.data.buildings.get('5_5').pTime=w.context.Date.now()+3000;
    await w.run(w.api.automationConfigure(autoArgs()));await advance(w,400);assert.deepEqual(w.goes(),[],'护盾期间不去');
    await advance(w,4000);assert.deepEqual(w.goes(),['5_5'],'护盾结束就去');
    const g=stormMap(autoFixture());g.crowd('5_5',30,2);
    await g.run(g.api.automationConfigure(autoArgs()));await advance(g,400);assert.deepEqual(g.goes(),[],'人少的营地不去');
    const h=stormMap(autoFixture());h.crowd('3_3',20,5,1);h.crowd('4_4',30,6);
    await h.run(h.api.automationConfigure(autoArgs()));await advance(h,400);assert.deepEqual(h.goes(),['4_4'],'安全又人多的鼎更划算');
  });
  await test('storm: misses retreat and return, two misses in a row give the node up; a won fight resets the clock',async()=>{
    const f=stormMap(autoFixture());f.crowd('3_3',20,6,1);
    await f.run(f.api.automationConfigure(autoArgs()));await advance(f,400);assert.deepEqual(f.goes(),['3_3']);
    f.land('3_3');f.me.state=3;await advance(f,1500);f.me.state=1;await advance(f,300);
    assert.equal(f.goes().length,1,'刚打完一局：先接着打，不急着撤');
    await advance(f,1500);assert.deepEqual(f.goes(),['3_3','2_2'],'没接上就撤');
    f.land('2_2');await advance(f,2000);assert.deepEqual(f.goes().slice(2),['3_3'],'撤完再回');
    f.land('3_3');await advance(f,2500);f.land('2_2');await advance(f,2000);f.land('3_3');await advance(f,2500);
    const end=(await f.ends()).pop();assert.match(end.reason,/连续 2 次没打上/);assert.equal(end.battles,1);
    const n=f.goes().length;f.land('2_2');await advance(f,5000);assert.equal(f.goes().length,n,'一分钟内不再去');
  });
  await test('storm: ends when the crowd leaves, more strong enemies come, I die, or the player picks a target',async()=>{
    const start=async()=>{const f=stormMap(autoFixture());f.crowd('3_3',20,6,1);
      await f.run(f.api.automationConfigure(autoArgs()));await advance(f,400);assert.deepEqual(f.goes(),['3_3']);
      f.me.state=2;f.data.moveInfos.set(1,{start:100000,arrive:f.context.Date.now()+60000,to:{x:3,y:3}});return f;};
    let f=await start();f.data.buildings.get('3_3').members=new Set();await advance(f,400);assert.match((await f.ends())[0].reason,/人走了/);
    f=await start();f.crowd('3_3',20,0,2);await advance(f,400);assert.match((await f.ends())[0].reason,/强敌增加到 3/);
    f=await start();f.me.state=4;await advance(f,400);assert.equal((await f.ends())[0].reason,'阵亡');
    f=await start();await f.run(f.api.target({x:4,y:4}));await advance(f,400);assert.equal((await f.ends())[0].reason,'玩家取消或改了目标');
    f=await start();await f.run(f.api.automationConfigure({...autoArgs({storm:false}),revision:99}));await advance(f,400);assert.equal((await f.ends())[0].reason,'自动强攻已关闭');
  });
  // ── 第五期 ──
  await test('learns which node a legion enters from',async()=>{
    const f=controlledFixture();f.me.position={x:1,y:1};f.enemy.position={x:1,y:1};f.enemy.state=0;f.enemy.dieNum=1;
    f.context.SEASON_MAP={setValue(){}};
    await f.run(f.api.automationConfigure(autoConfig({win_rate:95,calibrate:true,lead_ms:150})));
    f.context.SEASON_MAP.setValue({});await advance(f,0);
    f.enemy.state=1;f.context.SEASON_MAP.setValue({});await advance(f,0);
    assert.deepEqual(JSON.parse(JSON.stringify((await f.run(f.api.automationEvents())).learned.spawns)),{20:{'1_1':1}});
  });
  await test('auto tune: first shot rejected and second accepted raises that barrier by 5ms',async()=>{
    const f=controlledFixture();f.me.state=2;f.move.arrive=100400;
    f.data.buildings.set('2_2',{members:new Set([2])});
    await f.run(f.api.automationConfigure(autoConfig({calibrate:true,lead_ms:150,interval_ms:200,auto_tune:true})));
    await advance(f,300);assert.equal(f.packets.length,2);
    f.packets[0].resolve({err:{code:7,error:'not yet'},resp:{}});f.packets[1].resolve({err:null,resp:{}});
    await f.run(f.api.candidates());
    assert.equal((await f.run(f.api.automationEvents())).learned.tune.arrival,5);
  });
  async function runBursts(f,n,firstOk,kind='arrival'){
    for(let i=0;i<n;i++){
      const base=f.packets.length;
      const at=f.context.Date.now()+500;
      if(kind==='battle'){f.me.state=3;f.module.getTimerByRole=()=>({startTime:at-5000,endTime:at});}
      else{f.me.state=2;f.move.arrive=at;}
      await advance(f,600);
      const sent=f.packets.slice(base);
      sent.forEach((p,k)=>p.resolve(k===0 && firstOk || k===1 && !firstOk || sent.length===1?{err:null,resp:{}}:{err:{code:7,error:'no'},resp:{}}));
      await f.run(f.api.candidates());
    }
  }
  await test('adaptive shots: arrivals always keep both shots',async()=>{
    for(const firstOk of [true,false]){
      const f=controlledFixture();f.data.buildings.set('2_2',{members:new Set([2])});
      await f.run(f.api.automationConfigure(autoConfig({calibrate:true,lead_ms:150,interval_ms:200,adaptive_shots:true})));
      await runBursts(f,13,firstOk);
      assert.equal((await f.run(f.api.automationEvents())).timing.shot_modes.arrival,undefined);
      const base=f.packets.length;await runBursts(f,1,firstOk);
      assert.equal(f.packets.length-base,2);
    }
  });
  await test('adaptive shots: battle-end bursts still switch to one early or one late shot',async()=>{
    for(const firstOk of [true,false]){
      const f=controlledFixture();f.me.position={x:1,y:1};
      await f.run(f.api.automationConfigure(autoConfig({calibrate:true,lead_ms:150,interval_ms:200,adaptive_shots:true})));
      await runBursts(f,12,firstOk,'battle');
      assert.equal((await f.run(f.api.automationEvents())).timing.shot_modes.battle,firstOk?'early':'late');
      const base=f.packets.length;await runBursts(f,1,firstOk,'battle');
      assert.equal(f.packets.length-base,1,'single shot');
      const row=JSON.parse(JSON.stringify((await f.run(f.api.candidates())).attack_requests)).pop();
      assert.equal(row.shot,firstOk?1:2);
    }
  });
  await test('adaptive shots are off by default',async()=>{
    const f=controlledFixture();f.data.buildings.set('2_2',{members:new Set([2])});
    await f.run(f.api.automationConfigure(autoConfig({calibrate:true,lead_ms:150,interval_ms:200})));
    await runBursts(f,13,true);
    const base=f.packets.length;await runBursts(f,1,true);
    assert.equal(f.packets.length-base,2);
  });

  // ── 自己下一场的预估血量与换鬼仆记录 ──
  async function hpFixture(testing=true){
    const f=overlayFixture();f.me.state=1;f.me.energy=100;f.me.curHP=0;
    const load=f.context.System.import, signal=f.exitSignal;
    const defs=await load('chunks:///_virtual/define-index.ts'), data=await load('chunks:///_virtual/configs.ts');
    defs.EBattleType={season:20};defs.EBattleTeamOpType={seasonEnergy:2,seasonHp:3};
    data.SeasonConstantCfg.config.InitialStamina=100;data.SeasonConstantCfg.config.StaminaWeakness=[1,1];
    data.BattleAttributeKey={HP_V:5};data.PetCfg={getById:id=>({407:{name:'更鬼'},412:{name:'玄冥'}})[id]};
    class Arena {loadReplayData(){return Promise.resolve(this.reply);}}
    const arena=new Arena();
    f.module.replaySeasonBattleReport=async function(report){f.shown=await arena.loadReplayData({id:report.battleId});};
    const extra={'battle-helper.ts':{battleHelper:{getAttributeValue:team=>[...team.values()][0].full}},
      'module-manager.ts':{GET_MODULE:id=>id==='arena'?arena:null},'base-module.ts':{ModuleLocalType:{ARENA:'arena'}}};
    f.context.System.import=async name=>extra[name.replace('chunks:///_virtual/','')] || load(name);
    f.context.ROLE.pet={fightId:7,bag:new Map([[7,{id:7,cfgId:407}],[8,{id:8,cfgId:412,quality:7}]])};
    const string=(node,child)=>{const n=f.find(node);const l=n && (child?n.children.find(c=>c.name===child):n);return l?l.getComponent(f.cc.Label).string:null;};
    f.label=()=>string('当前血量');f.swapText=()=>string('bloodmoon_swap_pet','文字');f.ballText=()=>string('血月展开');
    f.tone=()=>f.find('当前血量').getComponent(f.cc.Label).color.values.slice(0,3).join();
    f.sentBefore=f.sent.length;
    // 假时钟只在有待办定时器时推进，给脚本初始化各留一个空任务。
    f.context.setTimeout(()=>{},0);await f.run(f.api.automationConfigure({enabled:true}));
    f.context.setTimeout(()=>{},0);
    if(testing)await f.run(f.api.hpForecast({on:true}));
    f.tick=async ms=>{await advance(f,ms || 500);for(const fn of [...f.intervals.values()])fn();};
    f.fight=async(after,exit)=>{f.me.state=3;await f.tick();Object.assign(f.me,after);f.me.state=after.state || 1;
      signal.emit({other:2,isRobot:false,isMeAtk:true,isWin:true,...exit});await f.tick();await f.tick(1300);};
    f.events=async kind=>JSON.parse(JSON.stringify((await f.run(f.api.automationEvents())).events)).filter(e=>e.kind===kind).map(e=>e.detail);
    f.arena=arena;return f;
  }
  await test('next hp: inherited absolute hp over a limit that shrinks 1% per stamina',async()=>{
    const f=await hpFixture();
    assert.equal(f.label(),'血量 100%','满耐力且无继承血量按满血');
    f.me.curHP=1000;await f.tick();assert.equal(f.label(),'血量 100%（1000）');
    await f.fight({energy:95,curHP:475});
    assert.equal(f.label(),'血量 50%（475）','475 / (1000×95%)');
    f.me.energy=80;await f.tick();assert.equal(f.label(),'血量 59.3%（475）','同样的血，耐力越低百分比越高');
    f.me.curHP=990;await f.tick();assert.equal(f.label(),'血量 100%（990）','超过上限按上限截断');
    f.me.state=3;await f.tick();assert.equal(f.label(),'血量 战斗中');
    f.me.state=4;await f.tick();assert.equal(f.label(),null,'半自动阵亡时不显示悬浮窗');f.me.state=1;await f.tick();
    const [row]=await f.events('hp_battle');
    assert.equal(row.start_text,'100%');assert.equal(row.next_text,'50%');assert.equal(row.hp_after,475);
    assert.equal(row.result,'胜');assert.equal(row.energy_before,100);assert.equal(row.full_exact,true);
    assert.equal(f.sent.length,f.sentBefore,'只读：不发任何请求');
  });
  await test('next hp: missing or uncalibrated data is never shown as an exact value',async()=>{
    const f=await hpFixture();
    f.me.energy=95;await f.tick();assert.equal(f.label(),'血量 未知（服务器未下发）');
    f.me.curHP=800;await f.tick();assert.equal(f.label(),'血量 未校准（800）','中途接入时只有下界');
    f.me.curHP=300;await f.tick();assert.equal(f.label(),'血量 ≤39.4%（300）','下界上限给出的是最大可能值');
    f.me.planPower=[2000];await f.tick();assert.equal(f.label(),'血量 未校准（300）','换方案后旧样本作废');
  });
  function replay(f,pet,time){
    const fighter=(id,full)=>({full,pet:{cfgId:id}});
    f.arena.reply={isDefend:false,battleData:{type:20,
      leftTeam:{roleId:2,team:new Map([[1,fighter(401,5)]]),options:new Map()},
      rightTeam:{roleId:1,team:new Map([[1,fighter(pet,1000)]]),options:new Map([[2,90],[3,450]])}}};
    return f.run(f.module.replaySeasonBattleReport({battleId:55,time:time/1000,winRoleId:1,statistic:new Map([[2,300]])}));
  }
  await test('pet swap: own replay decides whether the change applied without a revival',async()=>{
    const f=await hpFixture();f.me.energy=95;f.me.curHP=600;await f.tick();
    await f.fight({energy:90,curHP:450});
    f.context.ROLE.pet.fightId=8;await f.tick();
    const at=f.context.Date.now();await f.fight({energy:85,curHP:300});
    assert.equal(f.label(),'血量 ≤58.8%（300）');
    await replay(f,412,at);
    let row=(await f.events('hp_replay')).pop();
    assert.equal(row.matched,2);assert.equal(row.verdict,'换鬼仆后未复活即生效');assert.equal(row.pet_name,'玄冥');
    assert.equal(row.start_hp,450);assert.equal(row.max_hp,900);assert.equal(row.start_percent,50);assert.equal(row.winner_hp,300);
    await f.tick();assert.equal(f.label(),'血量 35.2%（300）','回放校准后变为准确值：300 / 850');
    await replay(f,407,at);
    row=(await f.events('hp_replay')).pop();assert.equal(row.verdict,'换鬼仆后未复活不生效');
    assert.equal((await f.events('hp_pet_changed')).length,1);
  });
  await test('pet swap: a revival in between gives no verdict',async()=>{
    const f=await hpFixture();f.context.ROLE.pet.fightId=8;await f.tick();
    f.me.state=4;await f.tick();f.me.state=1;await f.tick();
    const at=f.context.Date.now();await f.fight({energy:95,curHP:500});await replay(f,412,at);
    const row=(await f.events('hp_replay')).pop();assert.equal(row.matched,1);assert.equal(row.verdict,'');
  });
  await test('back-to-back battles without an idle sample are recorded separately',async()=>{
    const f=await hpFixture();f.me.curHP=1000;await f.tick();
    let start=1;f.module.seasonMapFindBattleByRoleId=()=>({startTime:start,tId:2});
    f.me.state=3;await f.tick();start=2;f.me.energy=95;f.me.curHP=570;await f.tick();
    f.me.state=1;f.me.energy=90;f.me.curHP=270;await f.tick();await f.tick(1300);
    const rows=await f.events('hp_battle');assert.equal(rows.length,2);
    assert.equal(rows[0].settled,false);assert.equal(rows[1].start_text,'60%');assert.equal(rows[1].next_text,'30%');
  });
  await test('current hp is always in the overlay; test switch only adds the button, records and hooks',async()=>{
    const f=await hpFixture(false);
    assert.equal(f.label(),'血量 100%');assert.equal(f.swapText(),null);
    assert(!Object.hasOwn(f.arena,'loadReplayData'));
    f.me.curHP=1000;await f.tick();await f.fight({energy:95,curHP:475});
    assert.equal(f.label(),'血量 50%（475）');assert.equal(f.tone(),'255,82,82','正好 50% 不满足玄冥条件');
    f.me.curHP=600;await f.tick();assert.equal(f.tone(),'255,196,0');
    f.me.curHP=900;await f.tick();assert.equal(f.tone(),'73,237,128');
    assert.equal((await f.events('hp_battle')).length,0);
    assert.equal((await f.run(f.api.swapPet())).message,'请先开启换鬼仆测试');
    f.find('bloodmoon_collapse').handlers.end({});assert.equal(f.ballText(),'血月\n94.7%');
    f.me.curHP=475;await f.tick();assert.equal(f.ballText(),'血月\n50%');
    assert.equal(f.sent.length,f.sentBefore);
  });
  // ── 复盘日志 ──
  const recapEvents=async f=>JSON.parse(JSON.stringify((await f.run(f.api.automationEvents())).events));
  await test('recap log: phase, legions with relations, own state and battle result, all read-only',async()=>{
    const f=await hpFixture({testing:false});
    await f.run(f.api.automationConfigure(autoConfig({enabled:false},{},{revision:5,relations:{legions:{20:'ally'}}})));
    f.enemy.lId=20;f.enemy.state=1;f.me.energy=88;f.me.curHP=700;await f.tick(6000);
    await f.fight({energy:78,curHP:300},{buildingId:'1_1',isWin:false});
    const rows=await recapEvents(f), of=kind=>rows.filter(e=>e.kind===kind).map(e=>e.detail);
    assert.equal(of('battle_phase').at(-1).phase,'battle');
    assert.equal(of('battle_legions').at(-1).legions.find(l=>l.id===20).relation,'ally');
    assert.equal(of('configured').at(-1).relations.legions[20],'ally');
    const [result]=of('battle_result');
    assert.deepEqual([result.result,result.guard,result.node,result.other.id,result.other.lId,result.other.relation],['负',false,'1_1',2,20,'ally']);
    const states=of('self_state');
    assert(states.some(s=>s.to==='战斗'));assert.deepEqual([states.at(-1).to,states.at(-1).energy,states.at(-1).hp],['待命',78,300]);
    const count=rows.length;await f.tick();await f.tick();
    assert.equal((await recapEvents(f)).length,count,'没有变化就不重复记');
    assert.equal(f.sent.length,f.sentBefore);
  });
  await test('recap log: every skipped enemy carries the reason, and the reason follows real selection',async()=>{
    const f=controlledFixture();
    await f.run(f.api.automationConfigure(autoConfig({mode:'event',win_rate:95},{},{relations:{legions:{20:'ally'}}})));
    assert.equal(f.packets.length,0);
    let row=(await recapEvents(f)).filter(e=>e.kind==='attack_skipped').at(-1);
    assert.deepEqual([row.level,row.detail.rows[0].id,row.detail.rows[0].why],['DEBUG',2,'relation_ally']);
    f.enemy.planPower=[5000];
    await f.run(f.api.automationConfigure(autoConfig({mode:'event',win_rate:95},{},{revision:9})));
    row=(await recapEvents(f)).filter(e=>e.kind==='attack_skipped').at(-1);
    assert.equal(row.detail.rows[0].why,'win_rate');assert(row.detail.rows[0].win<5);
    f.enemy.planPower=[500];f.signals.roleUpdated.emit();await advance(f,0);
    assert.equal(f.packets.length,1);
    const sent=(await recapEvents(f)).filter(e=>e.kind==='challenge_sent').at(-1).detail;
    assert.equal(sent.target.relation,'enemy');assert(sent.target.win>=95);assert.equal(sent.self.power,1000);
  });
  await test('recap log: full auto records why it marched, what it rejected and every receipt',async()=>{
    const f=autoFixture();seekMap(f);
    f.data.roles.set(9,{id:9,name:'boss',lId:30,state:1,power:5000,planPower:[5000],energy:100});
    f.data.buildings.get('2_2').members=new Set([9]);
    await f.run(f.api.automationConfigure(autoArgs()));await advance(f,2500);
    const rows=await recapEvents(f), plans=rows.filter(e=>e.kind==='auto_plan').map(e=>e.detail), marches=rows.filter(e=>e.kind==='auto_march').map(e=>e.detail);
    assert.equal(plans[0].key,'3_3');assert.equal(plans[0].seek.threat,1);
    assert.deepEqual([plans[0].seek.threats[0].key,plans[0].seek.threats[0].by.name],['2_2','boss']);
    assert(marches.length>=2,'相同结果的行军回执每次都记');assert.deepEqual(marches.map(m=>m.n),plans.map(p=>p.n));
    assert(rows.some(e=>e.kind==='auto_look' && e.detail.plan.key==='3_3'));
  });
  await test('recap log: farm records guard replies and the numbers behind each retreat',async()=>{
    const f=farmer();await f.run(f.api.automationConfigure(farmConfig()));await advance(f,10);
    f.incoming(3000);await advance(f,50);
    const rows=await recapEvents(f), guard=rows.find(e=>e.kind==='farm_guard').detail, leave=rows.find(e=>e.kind==='farm_leave').detail;
    assert.equal(guard.ok,true);assert.deepEqual([leave.reason,leave.battle_ms,leave.reserve_ms],['时间不足',5000,1000]);
  });
  await test('recap log: a warning that keeps repeating is logged again every 30s with its count',async()=>{
    const f=controlledFixture();f.module.canAttack=()=>{throw Error('boom');};
    await f.run(f.api.automationConfigure(autoConfig({interval_ms:1000})));await advance(f,35000);
    const rows=(await recapEvents(f)).filter(e=>e.kind==='eligibility_error');
    assert.equal(rows.length,2);assert(rows[1].detail.repeated>10);
  });
  await test('test switch off or stop removes the button and restores both hooks',async()=>{
    for(const [off,removed] of [[f=>f.api.hpForecast({on:false}),1],[f=>f.api.stop(),2]]){
      const f=await hpFixture();const listeners=f.listeners.size;
      assert.equal(f.swapText(),'换玄冥');assert(Object.hasOwn(f.arena,'loadReplayData'));
      await f.run(off(f));
      assert.equal(f.swapText(),null);assert(!Object.hasOwn(f.arena,'loadReplayData'));
      assert.equal(f.listeners.size,listeners-removed);
      assert.equal((await f.run(f.api.diagnose())).hp_forecast.on,false);
    }
  });
  function petPage(f,{reply=true,preopened=false,onOpen}={}){
    const cfg=f.uiConfig.PetUI={id:'PetUI'}, pet=f.context.ROLE.pet, clicks=[], page={opens:0,closes:0,clicks};
    let ui=null;const find=f.ui.findOpen;
    const build=()=>{ui={petList:[...pet.bag.values()],curSelectId:pet.fightId,view:{list_pet:{set selectedId(i){ui.curSelectId=ui.petList[i].id;}},
      btn_inParty:{interactable:true,enabledInHierarchy:true,node:{get activeInHierarchy(){return ui.curSelectId!==pet.fightId;},
        emit(type){if(type==='end'){clicks.push(ui.curSelectId);if(reply)pet.fightId=ui.curSelectId;}}}}},close(){page.closes++;ui=null;}};};
    f.ui.findOpen=c=>c===cfg?ui:find(c);
    f.ui.open=c=>{assert.equal(c,cfg);page.opens++;build();if(onOpen)onOpen();};
    if(preopened)build();
    return page;
  }
  await test('swap button uses the native pet page once, then offers the previous pet back',async()=>{
    const f=await hpFixture(), page=petPage(f), pet=f.context.ROLE.pet;
    f.find('bloodmoon_swap_pet').handlers.end({});await f.tick();
    assert.equal(pet.fightId,8);assert.deepEqual(page.clicks,[8]);assert.equal(page.opens,1);assert.equal(page.closes,1);
    assert.equal(f.label(),'已换成玄冥');assert.equal(f.swapText(),'换回更鬼');
    await f.tick(4100);assert.equal(f.label(),'血量 100%');
    assert.equal((await f.events('hp_pet_changed')).length,1);
    assert.equal((await f.run(f.api.swapPet())).swapped,true);
    assert.equal(pet.fightId,7);assert.equal(f.swapText(),'换玄冥');
    assert.equal(f.sent.length,f.sentBefore,'插件自己不发请求');
  });
  await test('swap button never clicks in battle and never retries an unconfirmed click',async()=>{
    let f=await hpFixture(), page=petPage(f);
    f.me.state=3;assert.match((await f.run(f.api.swapPet())).message,/战斗/);assert.equal(page.opens,0);
    f=await hpFixture();page=petPage(f,{onOpen:()=>{f.me.state=3;}});
    assert.match((await f.run(f.api.swapPet())).message,/已进入战斗/);assert.equal(page.clicks.length,0);assert.equal(page.closes,1);
    f=await hpFixture();page=petPage(f,{reply:false,preopened:true});
    const result=await f.run(f.api.swapPet());
    assert.equal(result.uncertain,true);assert.equal(page.clicks.length,1);
    assert.equal(page.opens+page.closes,0,'玩家自己开着的鬼仆页不关');
    f=await hpFixture();f.context.ROLE.pet.bag.delete(8);page=petPage(f);await f.tick();
    assert.equal(f.swapText(),'没有玄冥');assert.equal((await f.run(f.api.swapPet())).swapped,false);assert.equal(page.opens,0);
  });
  console.log('Original UI eligibility source: '+(process.env.BLOODMOON_GAME_SOURCE || (originalSpeedCheck ? 'verified from output game.js' : 'not available; fallback fixture')));
  console.log('All offline bloodmoon JS fixtures passed');
})().catch(e=>{console.error(e);process.exitCode=1;});
