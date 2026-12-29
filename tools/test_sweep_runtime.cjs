// 本地假游戏测试：只调用待测运行脚本，不连接微信。
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const path = require('node:path');

const sourcePath = path.join(__dirname, '../package/daily_tasks/sweep_runtime.js');
function fixture() {
  assert.ok(fs.existsSync(sourcePath), '缺少扫荡正常UI运行脚本');
  const cfg = Object.fromEntries(['MainUI','GameMethod','Hangup','DesireUI','MagicArtifactUI','PetUI','Congrats','HeroLevelUp'].map(n=>[n, {id:n}]));
  const role = {id:123, level:10, energy:{energyValue:90}, hangUp:{sweepNum:0}, adCallBack:new Map(),
    desire:{planOnUsed:0,plan:new Map([[0,new Map([[1,100]])],[1,new Map([[1,101]])]])},
    magic:{onUseMagic:201,onUsePlan:1,plan:new Map([[1,{entry:[1]}],[2,{entry:[2]}]])},
    pet:{fightId:10,bag:new Map([[10,{cfgId:10,level:3,quality:2}],[11,{cfgId:11,level:2,quality:2}]]),formation:{planOnUsed:1,plan:new Map([[1,new Map([[1,11],[2,0],[3,0]])]])}},
    hero:{attribute:{attributes:new Map([[42,0]])}}};
  const requests=[];
  const roleService={sweepHangUp:()=>{}};
  const petService={petFight:()=>{}};
  const define={RoleService:roleService,PetService:petService,SystemService:{adCallBack:()=>{}}};
  const manager={async service(fn,params){ requests.push({fn,params}); return {err:null,resp:{items:[]}}; }};
  function score(){role.hero.attribute.attributes.set(42, role.desire.planOnUsed*100+role.magic.onUsePlan*10+(role.pet.fightId===11?1:0));}
  const desire={async switchPlan(i){await manager.service(desireFn,{planIdx:i});role.desire.planOnUsed=i;score();}};
  const desireFn=()=>{};
  const magic={isUnlock:true,_pendingTemperEntryLocks:new Map(),_temperEntryLockSyncs:new Map(),
    getArtifactConfigs:()=>[{id:201},{id:202},{id:203}],isArtifactOpen:i=>i!==203,isArtifactActivated:i=>i===201||i===202,
    isTemperPlanUnlocked:i=>i===1||i===2,getSelectedArtifactId(){return this.selected||201;},setSelectedArtifactId(i){this.selected=i;},
    getTemperPlanDisplayStates:()=>[1,2,3].map(i=>({planId:i,unlocked:i<3})),
    async equipArtifact(i){await manager.service(artifactFn,{magicId:i});role.magic.onUseMagic=i;return true;},
    async switchTemperPlan(i){await manager.service(planFn,{planId:i});role.magic.onUsePlan=i;score();return true;}};
  const artifactFn=()=>{},planFn=()=>{};
  define.DesireService={switchPlan:desireFn};
  define.MagicService={useMagicWeapon:artifactFn,switchPlan:planFn};
  const helper={getMaxEnergy:()=>100,getHangUpCost:()=>[10,20,30][Math.min(role.hangUp.sweepNum,2)]};
  const shop={getCurLifeCardType:()=>1};
  let mode='success';
  const windows=new Map();
  const main={};windows.set(cfg.MainUI,main);
  const button=cb=>({interactable:true,enabledInHierarchy:true,node:{activeInHierarchy:true},clickCallback:cb,cbTarget:null});
  const desireUI={module:desire,pages:[{switch_btns:{getComponentsInChildren:()=>[0,1,2].map(i=>({...button(()=>desire.switchPlan(i)),isLock:i===2}))}}]};
  const magicUI={module:magic,pages:[],gotoPage(i){this.pages[i]=i===1?{async onEquip(){await magic.equipArtifact(magic.getSelectedArtifactId());}}:{async onPlanSelect(index){await magic.switchTemperPlan(index+1);}};}};
  const petUI={curSelectId:10,refreshSelect(){},view:{btn_inParty:button(async function(){const id=petUI.curSelectId;await manager.service(petService.petFight,{petId:id});const old=role.pet.fightId;const slots=role.pet.formation.plan.get(1);for(const [slot,pet]of slots){if(pet===id)slots.set(slot,old);}role.pet.fightId=id;score();})}};
  const hang={hangUpTime:0,refreshSaoDangButtonShow(){},view:{Icon_HangUpTime:[{},{}],button_saodang:button(()=>{}),btn_TiemChange:button(()=>{hang.hangUpTime=(hang.hangUpTime+1)%2;})},
    clickSweep(){const cost=helper.getHangUpCost()*[1,2][this.hangUpTime];manager.service(roleService.sweepHangUp,{times:[1,2][this.hangUpTime],adCallBack:false}).then(r=>{if(!r.err&&mode!=='no_sync'){role.energy.energyValue-=cost;role.hangUp.sweepNum++;}});}};
  const realService=manager.service;
  manager.service=async function(fn,params){if(fn===roleService.sweepHangUp){if(mode==='pending'){requests.push({fn,params});return new Promise(()=>{});}if(mode==='reject'){requests.push({fn,params});return {err:{code:1},resp:null};}}return await realService.call(this,fn,params);};
  const ui={findOpen:c=>windows.get(c)||null,find:c=>windows.has(c)?{ui:windows.get(c),showing:true}:null,
    get viewParams(){return Object.fromEntries([...windows].map(([c,u],i)=>[i,{cfg:c,ui:u,showing:true}]));},
    async openAwaitLoad(c){const instance=new Map([[cfg.DesireUI,desireUI],[cfg.MagicArtifactUI,magicUI],[cfg.PetUI,petUI],[cfg.Hangup,hang]]).get(c);assert.ok(instance,'不得打开未知/付费UI');windows.set(c,instance);instance.close=()=>windows.delete(c);return instance;}};
  const modules={'configs.ts':{BattleAttributeKey:{GOLD_UP:42},ConstantCfg:{config:{HangUpTimes:[1,2]}},LevelCfg:{getById:()=>({HangUpFreeTime:5,HangUpAdTime:0})},PetCfg:{getById:i=>({name:i===11?'双子僵尸':'其他'})}},
    'role-helper.ts':{roleHelper:helper},'shop-helper.ts':{shopHelper:shop,cardType:{UnActive:0}},'define-index.ts':define,
    'service-manager.ts':{ServiceManager:{ins:manager}},'button-plus.ts':{default:class Button{}},
    'magic-artifact-types.ts':{MagicArtifactPageType:{Temper:0,Artifact:1}}};
  const g={ROLE:role,UIManager:{ins:ui},CommonUICfgId:cfg,System:{import:async uri=>{const name=uri.split('/').pop();assert.ok(modules[name],name);return modules[name];}}};
  // 完整UI输入路径：运行脚本只能触发已绑定节点事件，不能直接赋选择字段。
  const inputs=[];
  class CocosButton {}
  class Label {}
  class RichText {}
  class DesireSwitch {}
  class HangButton {}
  class CommonUnlock {}
  class ArtifactListItem {}
  class PlanItem {}
  const uiNode=(label,cb)=>{const node={activeInHierarchy:true,children:[],emit(event,...args){
    if(event==='touch-end'){inputs.push(label);return typeof node.button.clickCallback==='function'?node.button.clickCallback(...args):cb(...args);}
  },getComponent(){return this.button;}};node.button={node,interactable:true};return node;};
  const inputButton=(label,cb)=>{const b=button(cb);b.node=uiNode(label,cb);b.node.button=b;return b;};
  const closeScreen=(label,c)=>inputButton(label,()=>{const s=windows.get(c);if(s&&s.close)return s.close();});
  main.view={button_pet:inputButton('open:PetUI',()=>ui.openAwaitLoad(cfg.PetUI)),
    btn_desire:{Button_btn:inputButton('open:DesireUI',()=>ui.openAwaitLoad(cfg.DesireUI))},
    button_attrUp:{Button_btn:inputButton('open:AttrUp',()=>ui.openAwaitLoad(cfg.AttrUp))}};
  cfg.AttrUp={id:'AttrUp'};
  const attr={magicArtifactItem:{getComponentInChildren:()=>({Button_btn:inputButton('open:MagicArtifactUI',()=>ui.openAwaitLoad(cfg.MagicArtifactUI))})},view:{}};
  const opener=ui.openAwaitLoad;
  ui.openAwaitLoad=async c=>{if(c===cfg.AttrUp){windows.set(c,attr);attr.close=()=>windows.delete(c);attr.view.btn_close=closeScreen('close:AttrUp',c);return attr;}return opener(c);};
  main.node={getComponentInChildren:()=>({btn_hang_up:{Button_btn:inputButton('open:Hangup',()=>ui.openAwaitLoad(cfg.Hangup))}})};
  desireUI.curSelectedIndex=0;
  desireUI.pages[0].switch_btns.getComponentsInChildren=type=>[0,1,2].map(i=>({...inputButton('sanshi:'+i,()=>desire.switchPlan(i)),isLock:i===2}));
  desireUI.view={btn_close:closeScreen('close:DesireUI',cfg.DesireUI),btnTabGroup:{children:[uiNode('desire-tab:0',()=>{desireUI.curSelectedIndex=0;})]}};
  magicUI.view={btn_close:closeScreen('close:MagicArtifactUI',cfg.MagicArtifactUI),btnTabGroup:{children:[0,1].map(i=>uiNode('magic-tab:'+i,()=>{magicUI.curSelectedIndex=i;magicUI.gotoPage(i);} ))}};
  const originalGoto=magicUI.gotoPage;
  magicUI.gotoPage=function(i){originalGoto.call(this,i);const p=this.pages[i];if(i===1){
    p.btnEquip=inputButton('equip-artifact',()=>p.onEquip());
    p.artifactSelector={listArtifacts:{getItemByListId(index){const id=[201,202,203][index];return {activeInHierarchy:true,getComponent:()=>({btnSelect:inputButton('artifact:'+id,()=>{magic.setSelectedArtifactId(id);})})};},scrollTo(){}}};
  }else{p.selectPlan={isShow:false,btnOpen:inputButton('open-plan-options',()=>{p.selectPlan.isShow=true;}),list_select_item:[1,2,3].map((id,index)=>({node:{activeInHierarchy:true,getComponent:()=>({btnSelect:inputButton('magic-plan:'+id,()=>{p.selectPlan.isShow=false;return p.onPlanSelect(index);})})}}))};}};
  petUI.petList=Array.from(role.pet.bag,([id,p])=>({id,...p}));
  petUI.view.btn_close=closeScreen('close:PetUI',cfg.PetUI);
  const petFightClick=petUI.view.btn_inParty.clickCallback;
  petUI.view.btn_inParty=inputButton('set-eye',()=>petFightClick());
  petUI.view.list_pet={getItemByListId(index){const pet=petUI.petList[index];if(!pet)return null;const node=uiNode('select-pet:'+pet.id,()=>{petUI.curSelectId=pet.id;});return node;},scrollTo(){}};
  hang.view.button_saodang=inputButton('sweep',()=>hang.clickSweep());
 hang.view.btn_TiemChange=inputButton('times',()=>{hang.hangUpTime=(hang.hangUpTime+1)%2;});
  hang.view.button_close=closeScreen('close:Hangup',cfg.Hangup);
  modules['cc']={Button:CocosButton,Label,RichText,Node:{EventType:{TOUCH_START:'touch-start',TOUCH_END:'touch-end'}}};
  modules['ui-desire-switch-btn.ts']={UIDesireSwitchBtn:DesireSwitch};
  modules['main_ui_hang_up_button.ts']={main_ui_hang_up_button:HangButton};
  modules['common-unlock-button.ts']={default:CommonUnlock};
  modules['attr-attr-up.ts']={AttrAttrUp:class AttrAttrUp{}};
  modules['magic-artifact-list-item.ts']={MagicArtifactListItem:ArtifactListItem};
  modules['magic-artifact-temper-plan-item.ts']={MagicArtifactTemperPlanItem:PlanItem};
  const sandbox={setTimeout,clearTimeout,Map,Promise,console};
  vm.runInNewContext(fs.readFileSync(sourcePath,'utf8').replace('let extra=null,desire=null;','g.testHelpers=helpers; let extra=null,desire=null;'),sandbox);
  return {runtime:sandbox.createEnergyRuntime(g,{timeoutMs:50,pauseMs:1}),sandbox,g,role,requests,manager,roleService,petService,windows,cfg,inputs,petUI,uiNode,inputButton,setMode:v=>mode=v};
}

function profilePage(f,get){
  f.cfg.Setting={id:'Setting'};
  f.g.UIManager.ins.openAwaitLoad=async (which,self,id)=>{
    assert.equal(which,f.cfg.Setting);assert.equal(self,false);assert.equal(get().id,id);
    f.windows.set(which,{content:{get info(){return get();}}});
  };
}
test('selected player opens the native profile and uses captured ascension data',async()=>{
  const f=fixture();
  const preview={id:12300123,name:'扫描玩家',previewHide:0,attribute:new Map(),seasonInitPower:9390000,seasonModulePower:20020000};
  profilePage(f,()=>preview);
  const hit={account:'123:0',cmd:'game_getrolepreviewinfo',params:{targetId:preview.id},data:{preview,ascension:{initPower:17760000}}};
  f.g.__e0e1Passive={replies:new Map([['entry',hit]])};
  const result=await f.runtime.dispatch('player_information',{target_id:'12300123'});
  assert.equal(result.status,'ok');assert.match(result.value.subject,/扫描玩家.*12300123/);
  assert.match(result.value.text,/个人势力值=17760000/);
  hit.data.ascension.initPower=0;
  assert.match((await f.runtime.dispatch('player_information',{target_id:12300123})).value.text,/个人势力值=0(?:\s|$)/);
  delete hit.data.ascension;
  assert.match((await f.runtime.dispatch('player_information',{target_id:12300123})).value.text,/个人势力值=9390000/);
  assert.equal(f.inputs.length,0);
  preview.id=999;
  const failed=await f.runtime.dispatch('player_information',{target_id:'12300123'});
  assert.notEqual(failed.status,'ok');assert.match(failed.message,/关闭当前玩家资料页/);
});

test('season attributes use the selected target and SeasonAttrCfg, beyond the normal attribute limit',async()=>{
  const f=fixture(),original=f.g.System.import;
  const configs=await original('chunks:///_virtual/configs.ts');
  configs.SeasonAttrCfg={list:[{id:200103,note:'赛季最终增伤',style:2,show:1,namesort:2}],
    getById:id=>id===200103?{note:'赛季最终增伤',style:2}:null};
  // 本人与目标故意设为不同值，防止错误读取 ROLE 或本地赛季模块。
  f.role.hero.attribute.attributes=new Map([[200101,99999],[200103,9900]]);
  const attribute=new Map(Array.from({length:90},(_,i)=>[i+1,0]));
  attribute.set(200101,10300);attribute.set('200103',5000);
  attribute.set(200105,3300);attribute.set(200107,26500);
  const snapshot={id:12300123,name:'目标玩家',attribute};
  profilePage(f,()=>snapshot);
  const result=await f.runtime.dispatch('player_information',{target_id:12300123});
  assert.equal(result.status,'ok');
  assert.match(result.value.text,/── 赛季属性 ──/);
  assert.match(result.value.text,/个人势力值=未下发/);
  for(const expected of ['深渊攻击力 10300','赛季最终增伤 50%','致命一击率 33%','致命一击伤害 265%'])
    assert.ok(result.value.text.includes(expected),expected);
  assert.doesNotMatch(result.value.text,/99999|99%/);
  assert.equal(f.requests.length,0);assert.equal(f.inputs.length,0);
});

test('player page season attributes never fill missing target data with local values',async()=>{
  const f=fixture();f.cfg.Setting={id:'Setting'};
  f.role.hero.attribute.attributes=new Map([[200101,99999],[200103,9900],[200105,8800]]);
  const snapshot={id:777,name:'目标',attribute:new Map([[200103,0],[200107,26550]])};
  const page={isPersonal:false,node:{activeInHierarchy:true},info:snapshot};
  const screen={isValid:true,isSelf:false,view:{page_info:page},info:snapshot};
  f.windows.set(f.cfg.Setting,screen);
  let result=await f.runtime.dispatch('player_information');
  assert.equal(result.status,'ok');
  assert.match(result.value.text,/深渊攻击力：未下发/);
  assert.match(result.value.text,/赛季最终增伤 0%/);
  assert.match(result.value.text,/致命一击伤害 265\.5%/);
  assert.doesNotMatch(result.value.text,/99999|99%|88%/);
  delete snapshot.attribute;
  result=await f.runtime.dispatch('player_information');
  assert.match(result.value.text,/致命一击率：未下发/);
  screen.info=null;page.info=null;
  result=await f.runtime.dispatch('player_information');
  assert.equal(result.value,null);
  assert.equal(f.requests.length,0);assert.equal(f.inputs.length,0);
});

test('self season attributes use the ROLE hero attributes and do not mutate the role',async()=>{
  const f=fixture();f.cfg.Setting={id:'Setting'};
  f.role.hero.attribute.attributes=new Map([[200101,10300],[200103,5000],[200105,3300],[200107,26500]]);
  const page={isPersonal:true,node:{activeInHierarchy:true}};
  f.windows.set(f.cfg.Setting,{isValid:true,isSelf:true,view:{page_info:page}});
  const result=await f.runtime.dispatch('player_information');
  assert.equal(result.status,'ok');
  assert.match(result.value.text,/深渊攻击力 10300/);
  assert.match(result.value.text,/致命一击率 33%/);
  assert.equal(f.role.attribute,undefined);
});

test('player information shows public and local artifact sanshi without adding them to ordinary sanshi estimates',async()=>{
  const f=fixture(),original=f.g.System.import;
  f.cfg.Setting={id:'Setting'};
  const configs=await original('chunks:///_virtual/configs.ts');
  configs.DesireCfg={getById:id=>({name:'套件'+id,attr:new Map([[117,id===702?5000:1000]])})};
  const preview={id:12000100,desirePlan:new Map([[65536,701]]),allDesirePlan:new Map(),
    magicDesirePlan:new Map([[131072,702]]),allMagicDesirePlan:new Map([[2,new Map([[131072,703]])]])};
  profilePage(f,()=>preview);
  const remote=(await f.runtime.dispatch('player_information',{target_id:preview.id})).value;
  assert.match(remote.text,/── 法器三尸 ──\n  \[当前\] 槽2#1 套件702/);
  assert.match(remote.text,/\[方案2\] 槽2#1 套件703/);
  assert.equal(remote.pvp_estimate.desire.best,35.2);

  f.role.artifactDesire={planOnUsed:2,bag:new Map([[9001,{cfgId:704}],[9002,{cfgId:705}]]),
    plan:new Map([[2,new Map([[131072,9001]])],[3,new Map([[131072,9002]])]])};
  f.windows.set(f.cfg.Setting,{content:{isSelf:true,pageInfo:{isPersonal:true,node:{activeInHierarchy:true}}}});
  const own=(await f.runtime.dispatch('player_information')).value;
  assert.match(own.text,/── 法器三尸 ──\n  \[当前\] 槽2#1 套件704/);
  assert.match(own.text,/\[方案2\]\[当前使用\] 槽2#1 套件704/);
  assert.match(own.text,/\[方案3\] 槽2#1 套件705/);
  assert.equal(f.role.allMagicDesirePlan,undefined);
});

test('player information reads the themed Setting content after the active player loads',async()=>{
  const f=fixture();f.cfg.Setting={id:'Setting'};
  const snapshot={id:12000100,name:'新资料页',seasonInitPower:17760000};
  const page={isPersonal:false,node:{activeInHierarchy:true},info:snapshot};
  const profile={isSelf:false,otherId:snapshot.id,info:snapshot,pageInfo:page};
  f.windows.set(f.cfg.Setting,{isValid:true,view:{root:{}},content:profile});
  const read=()=>f.runtime.dispatch('player_information');
  assert.match((await read()).value.text,/新资料页.*个人势力值=17760000/);

  profile.otherId=12000101;
  assert.equal((await read()).value,null);
  const next={id:12000101,name:'下一位玩家'};
  profile.info=next;
  assert.equal((await read()).value,null);
  page.info=next;
  assert.match((await read()).value.text,/下一位玩家/);
  page.node.activeInHierarchy=false;
  assert.equal((await read()).value,null);

  page.node.activeInHierarchy=true;page.isPersonal=true;
  profile.isSelf=true;
  f.role.season={initPower:11040000};
  const own=(await read()).value;
  assert.equal(own.subject,'本人（完整信息）');
  assert.match(own.text,/个人势力值=11040000/);
  assert.doesNotMatch(own.text,/下一位玩家/);
  assert.equal(f.requests.length,0);
});

test('empty alternate sanshi plans use the 35.2 percent PVP estimate without changing the current value',async()=>{
  const f=fixture(),original=f.g.System.import;
  const configs=await original('chunks:///_virtual/configs.ts');
  configs.DesireCfg={getById:id=>({name:'三尸',attr:new Map([[117,id===1?1000:4000]])})};
  const preview={id:12300123,desirePlan:new Map([[65536,1]]),allDesirePlan:new Map()};
  profilePage(f,()=>preview);
  const read=async()=>(await f.runtime.dispatch('player_information',{target_id:preview.id})).value;
  let result=await read();
  assert.equal(result.pvp_estimate.desire.current,10);
  assert.equal(result.pvp_estimate.desire.best,35.2);
  assert.equal(result.pvp_estimate.desire.best_id,'default');
  assert.match(result.text,/最高 35\.2%（默认估算） − 当前 10% = \+25\.2%/);

  preview.desirePlan=new Map([[65536,2]]);
  result=await read();
  assert.equal(result.pvp_estimate.desire.best,40);
  assert.equal(result.pvp_estimate.desire.extra,0);
});

test('PVP inputs use raw permanent attributes, plan differences and complete Erlang gear',async()=>{
  const f=fixture(),original=f.g.System.import;
  const snapshot={id:12324803,name:'测试',attribute:new Map([[117,10000],[118,5000]]),
    desirePlan:new Map([[65536,1]]),allDesirePlan:new Map([[0,new Map([[65536,1]])],[1,new Map([[65536,2]])]]),
    magic:{onUsePlan:0,plan:new Map([[0,{name:'日常',entry:new Map([[1,{cfgId:1,value:2000}]])}],
      [1,{name:'PVP',entry:new Map([[1,{cfgId:2,value:5000}]])}]])},
    equipment:new Map(Array.from({length:8},(_,i)=>[i+1,{id:100+i,configId:6000+i,level:40,entry:[{id:1,value:100,unlock:false}]}])),
    equipmentLevel:new Map(Array.from({length:8},(_,i)=>[i+1,40])),equipmentSuit:new Map([[6001,8]])};
  const configs=await original('chunks:///_virtual/configs.ts');
  configs.DesireCfg={getById:id=>({name:'三尸',attr:new Map([[id===1?'117':'118',id===1?1000:3000]]),desc:'触发后PVP增伤999%'})};
  configs.MagicArtifactEntryCfg={getById:id=>({attrType:id===1?117:118,des:'PVP'})};
  configs.EquipmentCfg={getById:()=>({name:'二郎',quality:6,star:1,LevelGrowthAttr:Array.from({length:41},()=>new Map([['117',400],['118',100]]))})};
  configs.EquipmentEntryCfg={getById:()=>({group:117,name:'PVP增伤'})};
  configs.AttrCfg={getById:id=>({note:id===117?'PVP增伤':'PVP减免',style:2})};
  profilePage(f,()=>snapshot);
  let result=await f.runtime.dispatch('player_information',{target_id:12324803});
  assert.equal(result.status,'ok');
  let p=result.value.pvp_estimate;
  assert.equal(p.face_kind,'erlang');assert.equal(p.face_pvp,48);assert.equal(p.face_complete,true);
  assert.equal(p.desire.extra,20);assert.equal(p.magic.extra,30);assert.equal(p.base_up+p.base_down,150);
  assert.equal(p.desire.plans[0].total,10);assert.equal(p.desire.plans[1].total,30);
  assert.match(result.value.text,/\[方案0\]\[当前使用\].*PVP合计 10%/);
  assert.match(result.value.text,/\[方案1\].*PVP合计 30%/);
  assert.match(result.value.text,/三尸补差：最高 30%.*当前 10% = \+20%/);
  assert.deepEqual(Array.from(p.missing),[]);
  assert.equal(p.erlang_snapshot.equipment.__map__.length,8);
  assert.equal(p.erlang_snapshot.equipment.__map__[0][1].entry[0].unlock,false);
  assert.match(result.value.text,/当前法器方案 0「日常」/);
  snapshot.desirePlan=snapshot.allDesirePlan.get(1);snapshot.magic.onUsePlan=1;
  result=await f.runtime.dispatch('player_information',{target_id:12324803});
  assert.equal(result.value.pvp_estimate.desire.extra,0);assert.equal(result.value.pvp_estimate.magic.extra,0);
  assert.match(result.value.text,/三尸补差：最高 30%.*当前 30% = \+0%/);
  // Empty slots are not missing configurations; partial pieces retain both
  // their base and entry contributions for per-piece replacement in Python.
  snapshot.equipment=new Map([[1,{configId:6000,entry:[{id:1,value:100}]}],[2,null],[3,{configId:0}]]);
  result=await f.runtime.dispatch('player_information',{target_id:12324803});
  p=result.value.pvp_estimate;
  assert.equal(p.face_kind,'other');assert.equal(p.face_complete,false);
  assert.equal(p.faces.length,1);assert.equal(p.face_pvp,6);
  assert.deepEqual(Array.from(p.missing),[]);
  snapshot.equipment=new Map([[1,null],[2,{configId:0}]]);
  result=await f.runtime.dispatch('player_information',{target_id:12324803});
  assert.equal(result.value.pvp_estimate.faces.length,0);assert.equal(result.value.pvp_estimate.face_pvp,0);
  delete snapshot.equipment;
  result=await f.runtime.dispatch('player_information',{target_id:12324803});
  assert.ok(result.value.pvp_estimate.missing.includes('当前脸谱装备未下发'));
});

test('desire details resolve real nested item configs and never silently omit unknown IDs',async()=>{
  const f=fixture(),original=f.g.System.import,configs=await original('chunks:///_virtual/configs.ts');
  configs.DesireCfg={getById:id=>id===601?{itemId:{name:'贪尸核心',desc:'概率触发PVP增伤99%'},attr:new Map([[117,1000]])}:
    id===602?{itemId:9002,attr:new Map([[118,2000]])}:null};
  configs.ItemCfg={getById:id=>id===9002?{name:'嗔尸舍利',desc:'PVP减免20%'}:null};
  const snapshot={id:12324803,name:'测试',desirePlan:new Map([[65536,601]]),
    allDesirePlan:new Map([[1,new Map([[65536,602],[131072,999]])]])};
  profilePage(f,()=>snapshot);
  const result=await f.runtime.dispatch('player_information',{target_id:12324803});
  assert.equal(result.status,'ok');
  assert.match(result.value.text,/── 三尸 ──/);assert.match(result.value.text,/\[当前\].*贪尸核心.*概率触发PVP增伤99%/);
  assert.match(result.value.text,/\[方案1\].*嗔尸舍利/);
  assert.match(result.value.text,/三尸ID999（名称未识别）/);
  assert.match(result.value.text,/常驻属性汇总：PVP增伤 10%/);
  assert.doesNotMatch(result.value.text,/汇总：PVP增伤 99%/);
});

test('12324803 magic fixture distinguishes equipped Greed from named Bloodmoon alternatives',async()=>{
  const f=fixture(),original=f.g.System.import,configs=await original('chunks:///_virtual/configs.ts');
  configs.MagicArtifactEntryCfg={getById:id=>({attrType:id===19?'117':21,des:id===19?'PVP增伤':'PVP生命'})};
  const plan=(name,values)=>({name,entry:new Map(values.map((value,i)=>[i+1,{cfgId:19,value}]))});
  const snapshot={id:12324803,name:'屿澈',magic:{onUsePlan:5,plan:new Map([
    ['3',plan('血月最佳',[720,780,720,630,580])],['4',plan('无敌血月',[600,690,610,750,600,460])],['5',plan('贪财',[])]])}};
  snapshot.magic.plan.get('3').entry.set(6,{cfgId:22,value:1372});
  profilePage(f,()=>snapshot);
  let result=await f.runtime.dispatch('player_information',{target_id:12324803});
  const p=result.value.pvp_estimate.magic;
  assert.equal(p.current_id,5);assert.equal(p.current_name,'贪财');assert.equal(p.current,0);
  assert.equal(p.best_id,'4');assert.equal(p.best_name,'无敌血月');assert.equal(p.extra,37.1);
  assert.match(result.value.text,/当前实际装备：方案5「贪财」/);
  assert.match(result.value.text,/\[备用，未装备\] 方案3「血月最佳」/);
  assert.match(result.value.text,/最高PVP候选：方案4「无敌血月」（未装备，仅用于补差预估）/);
  snapshot.magic.onUsePlan=4;
  result=await f.runtime.dispatch('player_information',{target_id:12324803});
  assert.equal(result.value.pvp_estimate.magic.extra,0);
  assert.match(result.value.text,/当前实际装备：方案4「无敌血月」/);
});

test('identity reads the game role name instead of the platform nickname without opening any UI or sending requests',async()=>{
  const f=fixture();
  f.g.USER={userName:'微信昵称'};
  f.role.userInfo={name:'柱子大'};
  f.role.name='旧昵称';
  f.role.legion={legionName:'阴司'};
  const result=await f.runtime.dispatch('identity');
  assert.equal(result.status,'ok');
  assert.equal(result.value.name,'柱子大');
  assert.equal(result.value.player_id,'123');
  assert.equal(result.value.legion_name,'阴司');
  assert.equal(f.requests.length,0);
  assert.equal(f.inputs.length,0);
  f.role.userInfo.name='新昵称';
  assert.equal((await f.runtime.dispatch('identity')).value.name,'新昵称');
});

test('identity never substitutes platform or unrelated names for a missing game role name',async()=>{
  const f=fixture();
  f.g.USER={userName:'微信昵称'};
  f.role.name='非角色名字字段';
  assert.equal((await f.runtime.dispatch('identity')).value.name,'');
  f.role.userInfo={name:''};
  assert.equal((await f.runtime.dispatch('identity')).value.name,'');
  f.role.userInfo.name='游戏名字';
  delete f.g.USER;
  assert.equal((await f.runtime.dispatch('identity')).value.name,'游戏名字');
});

test('all mutations use registered UI node inputs and pet lookup is first',async()=>{
  const f=fixture();const original=(await f.runtime.dispatch('capture')).value;
  const found=await f.runtime.dispatch('catalog',{name:'双子僵尸'});assert.equal(found.status,'ok',JSON.stringify(found));
  assert.equal(f.inputs.find(v=>v.startsWith('open:')),'open:PetUI');
  assert.equal((await f.runtime.dispatch('eye',{eye:11})).status,'ok');
  assert.ok(f.inputs.includes('select-pet:11'));assert.ok(f.inputs.includes('set-eye'));
  const selected=await f.runtime.dispatch('select',{sanshi:1,artifact:202,plan:2});assert.equal(selected.status,'ok');
  for(const input of ['sanshi:1','open:AttrUp','open:MagicArtifactUI','magic-tab:1','artifact:202','equip-artifact','open-plan-options','magic-plan:2'])assert.ok(f.inputs.includes(input),input);
  assert.equal((await f.runtime.dispatch('sweep')).status,'ok');assert.ok(f.inputs.includes('sweep'));
  assert.equal((await f.runtime.dispatch('restore',{original})).status,'ok');
  const source=fs.readFileSync(sourcePath,'utf8');
  for(const forbidden of [/\.curSelectId\s*=(?!=)/,/\.setSelectedArtifactId\(/,/\.gotoPage\(/,/\.onEquip\(/,/\.onPlanSelect\(/,/\.clickSweep\(/,/\.openAwaitLoad\(/,/screen\.close\(/])assert.ok(!forbidden.test(source.replace('manager.openAwaitLoad(cfg.Setting,false,id)','nativeProfile')),String(forbidden));
});

test('missing pet name still stops in pet page and returns home',async()=>{
  const f=fixture();
  f.petUI.petList=f.petUI.petList.filter(p=>p.id!==11);
  const result=await f.runtime.dispatch('catalog',{name:'双子僵尸'});
  assert.equal(result.status,'unavailable');assert.match(result.message,/未找到/);
  assert.ok(f.inputs.includes('close:PetUI'));assert.equal(f.windows.size,1);
  assert.equal(f.requests.length,0);
});

test('same-name pets pick one at random and continue without leaving the pet page',async()=>{
  const f=fixture();
  f.petUI.petList.push({id:12,cfgId:11});f.role.pet.bag.set(12,{cfgId:11});
  const result=await f.runtime.dispatch('catalog',{name:'双子僵尸'});
  assert.equal(result.status,'ok',JSON.stringify(result));
  assert.ok([11,12].includes(result.value.eye));
  assert.ok(f.inputs.includes('open:MagicArtifactUI'),'同名不应中断后续流程');
  assert.equal(f.requests.length,0);
});

test('pet lookup uses visible skin name instead of missing raw cfg match',async()=>{
  const f=fixture();const configs=await f.g.System.import('chunks:///_virtual/configs.ts');
  configs.PetCfg.getById=id=>({name:'僵尸'});configs.PetSkinCfg={getById:id=>({name:'双子僵尸'})};
  f.petUI.petList.find(p=>p.id===11).skin=7;f.role.pet.bag.get(11).skin=7;
  const result=await f.runtime.dispatch('catalog',{name:'双子僵尸'});
  assert.equal(result.status,'ok');assert.equal(result.value.eye,11);
});

test('player information dumps the full snapshot for other players and marks hidden sections',async()=>{
  const f=fixture();f.cfg.Setting={id:'Setting'};
  const configs=await f.g.System.import('chunks:///_virtual/configs.ts');
  configs.SkillBookCfg={getById:()=>({name:'天书甲'})};
  configs.AttrCfg={getById:()=>({note:'技能暴击概率',style:2})};
  configs.DesireCfg={getById:()=>({name:'三尸甲',desc:'pvp增伤10%'})};
  configs.MagicArtifactBaseCfg={getById:()=>({name:'法器甲'})};
  const cc=await f.g.System.import('cc');
  const label=text=>({activeInHierarchy:true,children:[],getComponent:Type=>Type===cc.Label?{enabledInHierarchy:true,string:text}:null});
  const root={activeInHierarchy:true,children:[label('玩家A')],getComponent:()=>null};
  const snapshot={name:'玩家A',level:20,fightPower:100,seasonInitPower:9390000,previewHide:2,
    equipSkill:new Map([[1001,0]]),skillLevel:new Map([[1001,3]]),attribute:new Map([[42,66057]]),
    desirePlan:new Map([[1,2001]]),
    magic:{onUseMagic:201,plan:new Map([[1,{name:'方案1',entry:new Map([[1,{cfgId:301,value:500}]])}]])}};
  const page={isPersonal:false,node:root,info:snapshot};
  f.windows.set(f.cfg.Setting,{isValid:true,isSelf:false,view:{page_info:page},info:snapshot});
  const result=await f.runtime.dispatch('player_information');
  assert.equal(result.status,'ok');
  assert.match(result.value.subject,/全量快照/);
  assert.match(result.value.text,/玩家A/);
  assert.match(result.value.text,/个人势力值=9390000/);
  assert.match(result.value.text,/── 天书 ──/);
  assert.match(result.value.text,/── 三尸 ──/);
  assert.match(result.value.text,/── 法器 ──/);
  assert.match(result.value.text,/对方设置了隐藏：三尸/);
  assert.equal(f.requests.length,0);assert.equal(f.inputs.length,0);
});

test('a click that never issues a request is unavailable and does not block later actions',async()=>{
  const f=fixture();const configs=await f.g.System.import('chunks:///_virtual/configs.ts');
  configs.ConstantCfg.config.HangUpRewardPeriod=60;f.role.hangUp.lastRewardTime=0;
  const importer=f.g.System.import;f.g.System.import=async name=>name.endsWith('date-util.ts')?{default:{serverTime:3600000}}:importer(name);
  const defs=await f.g.System.import('chunks:///_virtual/define-index.ts');defs.RoleService.getHangUpReward=()=>{};
  const hang=await f.g.UIManager.ins.openAwaitLoad(f.cfg.Hangup);
  hang.view.button_get_reward=f.inputButton('claim-nothing',()=>{});
  const result=await f.runtime.dispatch('reward_claim');
  assert.equal(result.status,'unavailable');
  assert.match(result.message,/未产生正常请求/);
  assert.equal(f.g.__e0e1EnergyGuard.uncertain,false);
  assert.equal((await f.runtime.dispatch('inspect')).status,'ok');
});

test('global ui delay slows every UI step without changing behaviour',async()=>{
  const f=fixture();
  f.g.__e0e1PluginRuntime={id:'delay-test',config:{ui:{delay_ms:20}},pending:false};
  const start=Date.now();
  const result=await f.runtime.dispatch('eye',{eye:11});
  assert.equal(result.status,'ok',JSON.stringify(result));
  assert.ok(Date.now()-start>=20,'未应用全局UI延时');
});

test('own player information renders translated snapshot sections',async()=>{
  const f=fixture();f.cfg.Setting={id:'Setting'};
  f.role.season={initPower:11040000};
  const configs=await f.g.System.import('chunks:///_virtual/configs.ts');
  configs.SkillBookCfg={getById:()=>({name:'天书甲'})};
  configs.AttrCfg={getById:()=>({note:'技能暴击概率',style:2})};
  configs.DesireCfg={getById:()=>({name:'三尸甲',desc:'pvp增伤10%'})};
  configs.MagicArtifactBaseCfg={getById:()=>({name:'法器甲'})};
  const snapshot={name:'本人甲',level:10,fightPower:100,sName:'561服',
    equipSkill:new Map([[1001,0]]),skillLevel:new Map([[1001,3]]),attribute:new Map([[42,66057]]),
    desirePlan:new Map([[1,2001]]),
    magic:{onUseMagic:201,plan:new Map([[1,{name:'方案1',entry:new Map([[1,{cfgId:301,value:500}]])}]])},
    unlockModuleIds:[1,2]};
  const node={activeInHierarchy:true,children:[],getComponent:()=>null};
  const page={isPersonal:true,node,info:snapshot};
  f.windows.set(f.cfg.Setting,{isValid:true,isSelf:true,view:{page_info:page},info:snapshot});
  const result=await f.runtime.dispatch('player_information');
  assert.equal(result.status,'ok');
  assert.equal(result.value.subject,'本人（完整信息）');
  assert.match(result.value.text,/本人甲/);
  assert.match(result.value.text,/个人势力值=11040000/);
  assert.match(result.value.text,/── 天书 ──/);
  assert.match(result.value.text,/天书甲 Lv\.3/);
  assert.match(result.value.text,/── 三尸 ──/);
  assert.match(result.value.text,/技能暴击概率 660\.57%/);
  assert.match(result.value.text,/── 法器 ──/);
  assert.equal(f.requests.length,0);
});

test('player information marks equipped Leifa before other sections without using display skin',async()=>{
  const f=fixture();f.cfg.Setting={id:'Setting'};
  const configs=await f.g.System.import('chunks:///_virtual/configs.ts');
  configs.FashionCfg={getById:id=>({name:id===5001?'雷法尊者':'其他傀儡装'})};
  const snapshot={name:'甲',fashion:new Map([[5,5001]]),allFashion:new Map([[5001,3]])};
  const node={activeInHierarchy:true,children:[],getComponent:()=>null};
  const page={isPersonal:false,node,info:snapshot};
  f.windows.set(f.cfg.Setting,{isValid:true,isSelf:false,view:{page_info:page},info:snapshot});
  let result=await f.runtime.dispatch('player_information');
  assert.match(result.value.text,/【雷法尊者】.*已穿戴.*Lv3/);
  snapshot.fashion=new Map();snapshot.onShow=new Map([[5,5001]]);
  result=await f.runtime.dispatch('player_information');
  assert.match(result.value.text,/未穿戴傀儡装/);assert.doesNotMatch(result.value.text,/【雷法尊者】/);
  assert.equal(f.requests.length,0);
});

test('体力扫荡全程使用贪财最高的法器和三尸方案，结束恢复原装',async()=>{
  const f=fixture();
  const configs=await f.g.System.import('chunks:///_virtual/configs.ts');
  configs.MagicArtifactEntryCfg={getById:id=>({attrType:id===23?42:107})};
  f.role.magic.plan.get(1).entry=[{cfgId:23,value:500}];
  f.role.magic.plan.get(2).entry=new Map([[1,{cfgId:23,value:300}],[2,{cfgId:23,value:400}]]);
  configs.DesireCfg={getById:id=>id===11?{itemId:{desc:'贪财30%'},attr:{42:3000}}:{itemId:31}};
  configs.ItemCfg={getById:()=>({desc:'贪财+12%'})};
  f.role.desire.bag=new Map([[100,{id:100,cfgId:11}],[101,{id:101,cfgId:12}]]);
  const run=async(op,args)=>{
    const result=await f.runtime.dispatch(op,args);
    assert.equal(result.status,'ok',JSON.stringify(result));
    return result.value;
  };
  const original=await run('capture');
  await run('eye',{eye:11});
  const best=await run('optimize');
  assert.deepEqual(Array.from(best.desire_scores,p=>p[1]),[0,12]);
  for(let i=0;i<2;i++){
    await run('quote');
    assert.equal(f.role.desire.planOnUsed,1);
    assert.equal(f.role.magic.onUsePlan,2);
    await run('sweep');
  }
  assert.deepEqual(await run('restore',{original}),original);
});

test('法器按词条选择，三尸没有直接加成描述时不试穿',async()=>{
  const f=fixture();
  const configs=await f.g.System.import('chunks:///_virtual/configs.ts');
  // 三尸方案1的模拟面板读数更高，但没有直接加成描述。
  configs.MagicArtifactEntryCfg={getById:id=>({des:id===23?'贪财':'法术暴伤',attrType:id===23?42:107})};
  f.g.ROLE.magic.plan.set(2,{name:'贪财方案',entry:[23]});
  f.magicModuleGetTemperPlans=()=>[
    {planId:1,customName:'法爆',entries:[{slot:1,entryId:8,value:800}]},
    {planId:2,customName:'贪财',entries:[{slot:1,entryId:23,value:680},{slot:2,entryId:23,value:560}]}];
  const magicUI=f.windows.get(f.cfg.MagicArtifactUI)||await f.g.UIManager.ins.openAwaitLoad(f.cfg.MagicArtifactUI);
  magicUI.module.getTemperPlans=f.magicModuleGetTemperPlans;
  const result=await f.runtime.dispatch('optimize');
  assert.equal(result.status,'ok',JSON.stringify(result));
  assert.equal(result.value.choice.plan,2,'应按词条数据选贪财方案');
  assert.equal(result.value.choice.sanshi,0);
  assert.equal(f.g.ROLE.magic.onUsePlan,2);
  assert.equal(f.g.ROLE.desire.planOnUsed,0);
  assert.ok(f.inputs.includes('magic-plan:2'));
  assert.equal(f.requests.length,1,'只切换法器一次');
});

test('optimize prefers desire plan scores from item descriptions over live measurement',async()=>{
  const f=fixture();
  const configs=await f.g.System.import('chunks:///_virtual/configs.ts');
  // 三尸描述文本里带“贪财+X%”：按文本算分，不需要逐个切换实测。
  // 只有“贪财+X%”算加成；“每拥有8%贪财，获得2.25%增伤”是把贪财转成增伤，不能计入。
  configs.DesireCfg={getById:id=>({itemId:{name:'舍利'+(id%10),
    desc:id===11761?'贪财+8%':(id===11762?'每拥有8%贪财，获得2.25%增伤':'攻击力+320')}})};
  f.role.desire.bag=new Map([[100,{id:100,cfgId:11761}],[101,{id:101,cfgId:11762}]]);
  const result=await f.runtime.dispatch('optimize');
  assert.equal(result.status,'ok',JSON.stringify(result));
  assert.deepEqual(JSON.parse(JSON.stringify(result.value.desire_scores)).sort((a,b)=>a[0]-b[0]).map(([,v])=>v),[8,0]);
  assert.equal(result.value.choice.sanshi,0,'应选中带贪财词条的方案');
  assert.equal(f.g.ROLE.desire.planOnUsed,0);
  // 只切了一次三尸（选中方案），没有逐方案测量。
  assert.equal(f.requests.filter(r=>r.fn===f.g.__desireSwitch||false).length,0);
});

test('desire scoring ignores "per 8% gold" conversion text and keeps the current tied plan',async()=>{
  const f=fixture();
  const configs=await f.g.System.import('chunks:///_virtual/configs.ts');
  configs.DesireCfg={getById:id=>({itemId:{name:'贪尸舍利',
    desc:id===11761?'贪财+19.2%':(id===11762?'每拥有8%贪财，获得2.25%增伤':'攻击力+320')}})};
  f.role.desire.bag=new Map([[100,{id:100,cfgId:11761}],[101,{id:101,cfgId:11762}]]);
  // 方案0/1都装贪财三尸(19.2)，方案2只装“每拥有8%贪财”的转换三尸(应为0)。
  f.role.desire.plan.set(1,new Map([[1,100]]));
  f.role.desire.plan.set(2,new Map([[1,101]]));
  f.role.desire.planOnUsed=1;
  const result=await f.runtime.dispatch('optimize');
  assert.equal(result.status,'ok',JSON.stringify(result));
  const scores=JSON.parse(JSON.stringify(result.value.desire_scores));
  const scoreOf=plan=>(scores.find(([id])=>id===plan)||[])[1];
  assert.equal(scoreOf(1),19.2);
  assert.equal(scoreOf(2),0,'转换类文本不能算成贪财加成');
  assert.equal(result.value.choice.sanshi,1,'并列最高且当前已是方案1，不应切换');
  assert.equal(f.g.ROLE.desire.planOnUsed,1);
});

test('hourly reward uses normal UI claim and confirms authoritative reward timestamp',async()=>{
  const f=fixture();const configs=await f.g.System.import('chunks:///_virtual/configs.ts');
  configs.ConstantCfg.config.HangUpRewardPeriod=60;
  f.role.hangUp.lastRewardTime=0;
  const importer=f.g.System.import;f.g.System.import=async name=>name.endsWith('date-util.ts')?{default:{serverTime:3600000}}:importer(name);
  const defs=await f.g.System.import('chunks:///_virtual/define-index.ts');defs.RoleService.getHangUpReward=()=>{};
  const hang=await f.g.UIManager.ins.openAwaitLoad(f.cfg.Hangup);
  hang.view.button_get_reward=f.inputButton('claim-reward',()=>f.manager.service(defs.RoleService.getHangUpReward,{}).then(r=>{if(!r.err)f.role.hangUp.lastRewardTime=3600000;}));
  const info=await f.runtime.dispatch('reward_info');assert.equal(info.status,'ok');assert.equal(info.value.elapsed,3600);
  const claimed=await f.runtime.dispatch('reward_claim');assert.equal(claimed.status,'ok');assert.equal(claimed.value.claimed,true);
  assert.ok(f.inputs.includes('claim-reward'));assert.equal(f.requests.length,1);
});

test('UI callback Promise tail must finish before sweep receipt is reported',async()=>{
  const f=fixture();const hang=await f.g.UIManager.ins.openAwaitLoad(f.cfg.Hangup);
  const original=hang.view.button_saodang.clickCallback;let ended=false;
  hang.view.button_saodang.clickCallback=async()=>{original();await new Promise(resolve=>setTimeout(resolve,20));ended=true;};
  const result=await f.runtime.dispatch('sweep');assert.equal(result.status,'ok');assert.equal(ended,true);
});

test('inspect exposes energy recovery timestamps for timers',async()=>{
  const f=fixture();
  f.role.energy.lastRecoveryTime=1792008134083;
  const result=await f.runtime.dispatch('inspect');
  assert.equal(result.status,'ok',JSON.stringify(result));
  assert.equal(result.value.last_recovery,1792008134.083);
  assert.ok(Number.isFinite(result.value.server_now));
});

test('inspect/catalog are read-only and include only existing unlocked choices',async()=>{
  const f=fixture();
  const result=await f.runtime.dispatch('inspect');assert.equal(result.value.energy,90);assert.equal(result.value.safe,true);
  const catalog=await f.runtime.dispatch('catalog',{name:'双子僵尸'});
  assert.deepEqual(Array.from(catalog.value.sanshi),[0,1]);
  assert.equal(catalog.value.magic.length,4);assert.equal(catalog.value.eye,11);
  assert.equal(f.requests.length,0);
});

for(const field of ['eye','artifact','plan'])test(`unrestorable original ${field} stops catalog before spending or changing equipment`,async()=>{
  const f=fixture();
  if(field==='eye')f.role.pet.bag.delete(f.role.pet.fightId);
  if(field==='artifact')f.role.magic.onUseMagic=0;
  if(field==='plan')f.role.magic.plan.delete(f.role.magic.onUsePlan);
  const result=await f.runtime.dispatch('catalog',{name:'双子僵尸'});
  assert.equal(result.status,'unavailable');assert.equal(f.requests.length,0);
});

test('UI selection, twin eye and original slots restore with no cultivation exchange',async()=>{
  const f=fixture();const original=(await f.runtime.dispatch('capture')).value;
  assert.equal((await f.runtime.dispatch('eye',{eye:11})).status,'ok');
  const selected=await f.runtime.dispatch('select',{sanshi:1,artifact:202,plan:2});
  assert.equal(selected.status,'ok');assert.equal(selected.value,121);
  const restored=await f.runtime.dispatch('restore',{original});assert.equal(restored.status,'ok');
  assert.equal(JSON.stringify(restored.value),JSON.stringify(original));
  assert.ok(f.requests.some(r=>r.fn===f.petService.petFight));
  assert.ok(!f.requests.some(r=>r.params.source));
});

test('sweep clicks normal handler once, captures response and synchronised cost',async()=>{
  const f=fixture();const real=f.manager.service;
  // 体力90、单次8/10体力时自动选最大可用倍率（2倍=20），一次扫荡花掉更多体力。
  const quote=await f.runtime.dispatch('quote');assert.equal(quote.value.times,2);assert.equal(quote.value.cost,20);
  const result=await f.runtime.dispatch('sweep');assert.equal(result.status,'ok');assert.equal(result.value.energy,70);assert.equal(result.value.sweep_num,1);
  const requests=f.requests.filter(r=>r.fn===f.roleService.sweepHangUp);assert.equal(requests.length,1);assert.deepEqual(requests[0].params,{times:2,adCallBack:false});
  assert.equal(f.manager.service,real);
});

test('sweep multiplier follows remaining energy and the switch button state',async()=>{
  for(const [energy,times] of [[90,2],[25,2],[15,1],[5,null]]){
    const f=fixture();f.role.energy.energyValue=energy;
    const result=await f.runtime.dispatch('sweep');
    if(times===null){assert.equal(result.status,'rejected');continue;}
    assert.equal(result.status,'ok',JSON.stringify(result));
    assert.equal(result.value.times,times);
    assert.equal(result.value.energy,energy-10*times);
  }
});

test('unavailable multiplier button keeps the current single sweep',async()=>{
  const f=fixture();
  const hang=await f.g.UIManager.ins.openAwaitLoad(f.cfg.Hangup);
  hang.view.btn_TiemChange.node.activeInHierarchy=false;
  const quote=await f.runtime.dispatch('quote');
  assert.equal(quote.value.can_switch,false);assert.equal(quote.value.times,1);
  assert.equal((await f.runtime.dispatch('sweep')).value.times,1);
});

test('no strength or daily allowance never opens purchase or sends sweep',async()=>{
  const f=fixture();f.role.energy.energyValue=5;
  assert.equal((await f.runtime.dispatch('sweep')).status,'rejected');assert.equal(f.requests.length,0);
});

test('exhausted free and ad allowance never calls sweep or purchase',async()=>{
  const f=fixture();
  const modules=await f.g.System.import('chunks:///_virtual/configs.ts');
  modules.LevelCfg.getById=()=>({HangUpFreeTime:0,HangUpAdTime:0});
  const shop=await f.g.System.import('chunks:///_virtual/shop-helper.ts');shop.shopHelper.getCurLifeCardType=()=>0;
  const result=await f.runtime.dispatch('sweep');assert.equal(result.status,'rejected');assert.equal(f.requests.length,0);
});

for(const mode of ['pending','no_sync'])test(`unconfirmed ${mode} locks later mutations and removes response hook`,async()=>{
  const f=fixture();f.setMode(mode);const real=f.manager.service;
  const result=await f.runtime.dispatch('sweep');assert.equal(result.status,'uncertain');assert.equal(f.manager.service,real);
  assert.equal((await f.runtime.dispatch('eye',{eye:11})).status,'uncertain');
  assert.equal(f.requests.filter(r=>r.fn===f.roleService.sweepHangUp).length,1);
});

test('permanent-ad privilege still uses normal callback and consumes legitimate allowance',async()=>{
  const f=fixture();
  const modules=await f.g.System.import('chunks:///_virtual/configs.ts');
  modules.LevelCfg.getById=()=>({HangUpFreeTime:0,HangUpAdTime:2});
  const shop=await f.g.System.import('chunks:///_virtual/shop-helper.ts');shop.shopHelper.getCurLifeCardType=()=>0;
  const defines=await f.g.System.import('chunks:///_virtual/define-index.ts');
  const hang=await f.g.UIManager.ins.openAwaitLoad(f.cfg.Hangup);
  hang.clickSweep=function(){f.manager.service(defines.SystemService.adCallBack,{adId:8,useRetain:false}).then(r=>{if(!r.err){f.role.energy.energyValue-=10;f.role.adCallBack.set(8,(f.role.adCallBack.get(8)||0)+1);}});};
  const quote=await f.runtime.dispatch('quote');assert.equal(quote.value.allowed,true);
  const result=await f.runtime.dispatch('sweep');assert.equal(result.status,'ok');assert.equal(result.value.energy,80);
  assert.equal(result.value.completed_count,1);assert.equal(f.role.hangUp.sweepNum,0);
  assert.equal(f.requests.length,1);assert.deepEqual(f.requests[0].params,{adId:8,useRetain:false});
});

test('unknown sync result distinguishes completed callback from pending network',async()=>{
  const f=fixture();f.setMode('no_sync');
  const result=await f.runtime.dispatch('sweep');assert.equal(result.status,'uncertain');
  assert.equal(f.g.__e0e1EnergyGuard.pending,false);
  assert.equal(f.g.__e0e1EnergyGuard.action_pending,false);
  assert.equal(f.g.__e0e1EnergyGuard.uncertain,true);
});

test('server rejection stops attempt but is not reported as a successful sweep',async()=>{
  const f=fixture();f.setMode('reject');
  const result=await f.runtime.dispatch('sweep');assert.equal(result.status,'rejected');assert.equal(f.role.hangUp.sweepNum,0);
});

test('sweep waits for delayed reward load and close before returning',async()=>{
  const f=fixture();let fullyClosed=false;
  const ui=f.g.UIManager.ins;
  const views=[];
  const realFind=ui.find;
  ui.find=c=>c===f.cfg.Congrats && views.length?views[0]:realFind(c);
  const realService=f.manager.service;
  f.manager.service=async function(fn,params){
    const receipt=await realService.call(this,fn,params);
    if(fn===f.roleService.sweepHangUp){
      let opened,closed;
      const view={ui:null,waitAfterOpen:new Promise(r=>opened=r),waitAfterClose:new Promise(r=>closed=r)};
      views.push(view);
      setTimeout(()=>{const reward={finishAni:true,closeSelf(){f.windows.delete(f.cfg.Congrats);setTimeout(()=>{fullyClosed=true;views.shift();closed();},5);}};reward.view={button_close:f.inputButton('close-reward',()=>reward.closeSelf())};view.ui=reward;f.windows.set(f.cfg.Congrats,reward);opened(reward);},5);
      receipt.resp.items=[{id:1,num:1}];
    }
    return receipt;
  };
  const result=await f.runtime.dispatch('sweep');assert.equal(result.status,'ok');assert.equal(fullyClosed,true);
});

test('inactive permanent GuideUI does not block main screen but active guide does',async()=>{
  const f=fixture();f.cfg.GuideUI={id:'GuideUI'};
  const root={active:false};f.windows.set(f.cfg.GuideUI,{view:{node_guideRoot:root}});
  let result=await f.runtime.dispatch('inspect');assert.equal(result.value.safe,true);
  root.active=true;
  result=await f.runtime.dispatch('inspect');assert.equal(result.value.safe,false);
  assert.ok(result.value.blockers.includes('GuideUI'));
  assert.equal((await f.runtime.dispatch('home')).status,'unavailable');
  assert.equal(f.requests.length,0);
});

test('home closes normal pages and waits for full close even if main is covered',async()=>{
  const f=fixture();const ui=f.g.UIManager.ins;
  f.cfg.Setting={id:'Setting'};
  let finished=false;
  const screen={close(){f.windows.delete(f.cfg.Setting);setTimeout(()=>{finished=true;resolve();},5);}};
  screen.view={btn_close:f.inputButton('close-setting',()=>screen.close())};
  let resolve;const view={cfg:f.cfg.Setting,ui:screen,showing:true,waitAfterClose:new Promise(r=>resolve=r)};
  f.windows.set(f.cfg.Setting,screen);
  const original=ui.find;
  ui.find=c=>c===f.cfg.Setting?view:original(c);
  const result=await f.runtime.dispatch('home');
  assert.equal(result.status,'ok');assert.equal(finished,true);
  assert.equal((await f.runtime.dispatch('inspect')).value.safe,true);
  assert.equal(f.requests.length,0);
});

test('home dismisses item details before dungeon and never through a blocking dialog',async()=>{
  const f=fixture(), order=[];
  const tip=f.cfg.ItemTipsUI={id:'ItemTipsUI'}, dungeon=f.cfg.DungeonStageUI={id:'DungeonStageUI'};
  const unknown={id:'PaymentConfirm'};
  f.windows.set(dungeon,{view:{btn_close:f.inputButton('close-dungeon',()=>{order.push('dungeon');f.windows.delete(dungeon);})}});
  f.windows.set(tip,{async close(){order.push('tip');f.windows.delete(tip);}});
  f.windows.set(unknown,{});
  assert.equal((await f.runtime.dispatch('home')).status,'unavailable');
  assert.deepEqual(order,[]);
  f.windows.delete(unknown);
  assert.equal((await f.runtime.dispatch('inspect')).value.safe,false);
  assert.equal((await f.runtime.dispatch('home')).status,'ok');
  assert.deepEqual(order,['tip','dungeon']);
  assert.equal(f.windows.size,1);
  assert.equal(f.requests.length,0);
});

test('home never closes a battle even if other closable pages exist',async()=>{
  const f=fixture();let closed=false;
  f.windows.set(f.cfg.PetUI,{close(){closed=true;f.windows.delete(f.cfg.PetUI);}});
  f.windows.set({id:'BattleUI'},{battleWorld:{},close(){throw new Error('不得强制关闭战斗');}});
  const result=await f.runtime.dispatch('home');assert.equal(result.status,'unavailable');assert.equal(closed,false);
});

test('home rechecks blocking state after normal page has loaded',async()=>{
  const f=fixture();const ui=f.g.UIManager.ins;
  const screen={view:{}};let closed=false;
  screen.close=()=>{closed=true;f.windows.delete(f.cfg.ArenaUI);};
  f.cfg.ArenaUI={id:'ArenaUI'};
  f.windows.set(f.cfg.ArenaUI,screen);
  const originalFind=ui.find;
  const view={cfg:f.cfg.ArenaUI,ui:screen,showing:true,waitAfterOpen:new Promise(resolve=>setTimeout(()=>{screen.battleWorld={};resolve(screen);},5))};
  ui.find=c=>c===f.cfg.ArenaUI?view:originalFind(c);
  const result=await f.runtime.dispatch('home');
  assert.equal(result.status,'unavailable');assert.equal(closed,false);
});

test('battle/foreign screen and pending temper edits prevent actions',async()=>{
  const f=fixture();f.windows.set({id:'BattleUI'},{});
  assert.equal((await f.runtime.dispatch('inspect')).value.safe,false);
  assert.equal((await f.runtime.dispatch('sweep')).status,'unavailable');assert.equal(f.requests.length,0);
});

test('desire ops are routed to the standalone desire runtime, never to the daily-task one',async()=>{
  const f=fixture();
  const seen=[];
  // 日常任务运行时对不认识的操作是 throw，路由顺序错了这里就会炸
  f.sandbox.createDesireRuntime=()=>({async dispatch(op,args){seen.push(op);return {confirmed:true};}});
  f.sandbox.createDailyRuntime=()=>({async dispatch(op,args){throw new Error('不该轮到日常任务运行时：'+op);}});
  const runtime=f.sandbox.createEnergyRuntime(f.g,{timeoutMs:50,pauseMs:1});
  const out=await runtime.dispatch('desire_bag_stats',{});
  assert.equal(out.status,'ok',out.message);
  assert.deepEqual(seen,['desire_bag_stats']);
});

test('persistent treasure side tip does not block hall operations; unknown dialog still blocks',async()=>{
  const f=fixture();
  f.cfg.TreasureActionSideTipUI={id:'TreasureActionSideTipUI'};
  f.windows.set(f.cfg.TreasureActionSideTipUI,{view:{btn_cancel:{node:{activeInHierarchy:false}}}});
  const ready=await f.runtime.dispatch('inspect');
  assert.equal(ready.value.safe,true);
  assert.equal(f.inputs.length,0);
  f.windows.set({id:'PaymentConfirm'},{view:{}});
  const blocked=await f.runtime.dispatch('inspect');
  assert.equal(blocked.value.safe,false);
  assert(blocked.value.blockers.includes('PaymentConfirm'));
});


test('home closes pages opened by previous close callbacks before reporting success',async()=>{
 const f=fixture();f.cfg.MineOtherUI={id:'MineOtherUI'};f.cfg.MineUI={id:'MineUI'};
 const mine={view:{btn_close:f.inputButton('close-mine',()=>{f.windows.delete(f.cfg.MineUI);})}};
 const other={view:{btn_close:f.inputButton('close-other',()=>{
   f.windows.delete(f.cfg.MineOtherUI);
   setTimeout(()=>f.windows.set(f.cfg.MineUI,mine),10);
 })}};
 f.windows.set(f.cfg.MineOtherUI,other);
 assert.equal((await f.runtime.dispatch('home')).status,'ok');
 assert.ok(f.inputs.includes('close-other'));assert.ok(f.inputs.includes('close-mine'));
 assert.equal(f.windows.size,1);
});

test('home retries a missed close using the current page',async()=>{
  const f=fixture();let closes=0;
  f.petUI.close=()=>{if(++closes===2)f.windows.delete(f.cfg.PetUI);};
  f.windows.set(f.cfg.PetUI,f.petUI);
  const result=await f.runtime.dispatch('home',{});
  assert.equal(result.status,'ok');assert.equal(closes,2);assert.equal(f.requests.length,0);
});
test('navigation retries a missed page open without replaying a business request',async()=>{
  const f=fixture(),b=f.windows.get(f.cfg.MainUI).view.button_pet,original=b.clickCallback;let clicks=0;
  b.clickCallback=function(...args){if(++clicks===2)return original.apply(this,args);};
  const result=await f.runtime.dispatch('catalog',{name:'双子僵尸'});
  assert.equal(result.status,'ok');assert.equal(clicks,2);assert.equal(f.requests.length,0);
});
test('home stops after three ineffective closes',async()=>{
  const f=fixture();let closes=0;f.petUI.close=()=>{closes++;};f.windows.set(f.cfg.PetUI,f.petUI);
  const result=await f.runtime.dispatch('home',{});
  assert.equal(result.status,'uncertain');assert.match(result.message,/已尝试3次/);assert.equal(closes,3);
});

function navigationFixture(){
  const f=fixture(),ui=f.g.UIManager.ins,originalFind=ui.find.bind(ui);
  f.cfg.Setting={id:'Setting'};
  const screen={view:{btn_close:{}},node:{isValid:true,activeInHierarchy:true},state:1};
  const retained={cfg:f.cfg.Setting,ui:screen,valid:true,showing:true,loading:false,waitAfterOpen:new Promise(()=>{})};
  f.windows.set(f.cfg.Setting,screen);
  ui.find=c=>c===f.cfg.Setting && f.windows.has(c)?retained:originalFind(c);
  let closes=0;
  ui.closeUI=async param=>{assert.equal(param.ui,screen);assert.equal(screen.isPlayCloseEffect,false);closes++;f.windows.delete(param.cfg);};
  // Match native viewParams identity so cleanup can verify the exact instance disappeared.
  Object.defineProperty(ui,'viewParams',{get:()=>Object.fromEntries([...f.windows].map(([c,u],i)=>[i,c===f.cfg.Setting?retained:{cfg:c,ui:u,valid:true,showing:true}]))});
  return {...f,ui,screen,retained,closes:()=>closes};
}

test('missed open completion signal continues only when live page and controls match',async()=>{
  const f=navigationFixture();await f.runtime.dispatch('capture');
  const screen=await f.g.testHelpers.waitPage(f.cfg.Setting,'missing animation',s=>!!s.view.btn_close);
  assert.equal(screen,f.screen);assert.equal(f.closes(),0);
  f.screen.node.activeInHierarchy=false;
  await assert.rejects(f.g.testHelpers.waitPage(f.cfg.Setting,'hidden page'),e=>e.navigation===true);
});

test('page mismatch forces native close and confirms hall without poisoning the next task',async()=>{
  const f=navigationFixture();f.retained.loading=true;
  const result=await f.runtime.dispatch('home');
  assert.equal(result.status,'unavailable');assert.equal(result.recovered_home,true);
  assert.equal(f.closes(),1);assert.equal(f.g.__e0e1EnergyGuard.uncertain,false);
  assert.equal((await f.runtime.dispatch('home')).status,'ok');
});

test('unsettled button callback forbids forced page cleanup',async()=>{
  const f=navigationFixture();f.retained.loading=true;f.g.__e0e1EnergyGuard.callback_count=1;
  const result=await f.runtime.dispatch('home');
  assert.equal(result.status,'uncertain');assert.equal(f.closes(),0);
});

test('battle or unrecognized modal forbids forced cleanup',async()=>{
  const f=navigationFixture();f.retained.loading=true;
  f.sandbox.createDailyRuntime=(g,h)=>({dispatch:()=>h.waitPage(f.cfg.Setting,'wrong page',()=>false)});
  const battleCfg={id:'BattleUI'};f.windows.set(battleCfg,{battleWorld:{},view:{}});
  // home checks blockers before navigation, so it must leave all windows untouched.
  const result=await f.runtime.dispatch('home');
  assert.notEqual(result.status,'ok');assert.equal(f.closes(),0);assert.ok(f.windows.has(battleCfg));
});

test('confirmed business request followed by navigation failure cannot be replayed as a recovered task',async()=>{
  const f=navigationFixture();f.retained.loading=true;
  f.sandbox.createDailyRuntime=(g,h)=>({async dispatch(){
    await h.observe([f.roleService.sweepHangUp],()=>f.manager.service(f.roleService.sweepHangUp,{}),()=>true);
    await h.waitPage(f.cfg.Setting,'page mismatch',()=>false);
  }});
  const result=await f.runtime.dispatch('tomb_targets');
  assert.equal(result.status,'uncertain');assert.equal(f.closes(),0);
  assert.equal(f.requests.length,1);assert.equal(result.recovered_home,undefined);
});

test('failed native closure stays uncertain instead of reporting hall recovery',async()=>{
  const f=navigationFixture();f.retained.loading=true;
  f.ui.closeUI=async()=>{throw Error('native close failed');};
  const result=await f.runtime.dispatch('home');
  assert.equal(result.status,'uncertain');assert.match(result.message,/恢复大厅未完成/);
  assert.equal(result.recovered_home,undefined);
});

test('page verification reacquires a replacement instance after old opening promise stalls',async()=>{
  const f=navigationFixture();await f.runtime.dispatch('capture');
  const replacement={view:{btn_close:{}},node:{activeInHierarchy:true},state:2};
  setTimeout(()=>{f.windows.set(f.cfg.Setting,replacement);f.retained.ui=replacement;},5);
  assert.equal(await f.g.testHelpers.waitPage(f.cfg.Setting,'replaced',s=>!!s.view.btn_close),replacement);
});

test('neighbor list queries are recoverable but business requests are not',async()=>{
  const f=navigationFixture();f.retained.loading=true;
  const defs=await f.g.System.import('chunks:///_virtual/define-index.ts');
  const getNeighbors=()=>{};defs.MineService={getNeighbors};
  f.sandbox.createDailyRuntime=(g,h)=>({async dispatch(){
    await h.observe([getNeighbors],()=>f.manager.service(getNeighbors,{}),()=>true);
    await h.waitPage(f.cfg.Setting,'wrong list',()=>false);
  }});
  const result=await f.runtime.dispatch('tomb_targets');
  assert.equal(result.recovered_home,true);assert.equal(f.closes(),1);
  assert.equal(f.requests.length,1);assert.equal(f.g.__e0e1EnergyGuard.uncertain,false);
});

async function listFixture(respond,{listGraceMs=400}={}){
  const f=navigationFixture(),defs=await f.g.System.import('chunks:///_virtual/define-index.ts');
  const getNeighbors=()=>{};defs.MineService={getNeighbors};
  let sent=0;f.manager.service=()=>{sent++;return respond();};
  f.sandbox.createDailyRuntime=(g,h)=>({async dispatch(){
    await h.observe([getNeighbors],()=>{f.manager.service(getNeighbors,{});},()=>true);return {targets:[]};
  }});
  f.runtime=f.sandbox.createEnergyRuntime(f.g,{timeoutMs:50,pauseMs:1,listGraceMs});
  return {...f,sent:()=>sent,guard:f.g.__e0e1EnergyGuard};
}
const after=(ms,value)=>()=>new Promise(resolve=>setTimeout(()=>resolve(value),ms));

for(const [name,value] of [['answered late',{err:null,resp:{}}],['cancelled by a dropped connection',{err:{code:-5,error:'canceled'},resp:null}]])
test('a list request '+name+' returns to the hall without locking the session',async()=>{
  const f=await listFixture(after(120,value));
  const result=await f.runtime.dispatch('tomb_targets');
  assert.equal(result.status,'unavailable');assert.equal(result.recovered_home,true);assert.equal(result.list_timeout,true);
  assert.equal(f.sent(),1);assert.equal(f.guard.uncertain,false);assert.equal(f.guard.pending,false);
  assert.equal((await f.runtime.dispatch('home')).status,'ok');
});

test('an offline list failure is deferred at once but a server rejection keeps its old meaning',async()=>{
  const offline=await listFixture(after(1,{err:{code:-5,error:'offline'},resp:null}));
  assert.equal((await offline.runtime.dispatch('tomb_targets')).list_timeout,true);
  const rejected=await listFixture(after(1,{err:{code:7,error:'busy'},resp:null}));
  const result=await rejected.runtime.dispatch('tomb_targets');
  assert.equal(result.status,'rejected');assert.equal(result.list_timeout,undefined);
});

test('a list request that never ends still locks the session',async()=>{
  const f=await listFixture(()=>new Promise(()=>{}),{listGraceMs:80});
  const result=await f.runtime.dispatch('tomb_targets');
  assert.equal(result.status,'uncertain');assert.equal(f.closes(),0);assert.equal(f.guard.uncertain,true);
  assert.equal((await f.runtime.dispatch('home')).status,'uncertain');
});

test('a business request answered after the deadline stays uncertain and gets no extra wait',async()=>{
  const f=await listFixture(after(120,{err:null,resp:{}}));
  f.sandbox.createDailyRuntime=(g,h)=>({dispatch:()=>h.observe([f.roleService.sweepHangUp],
    ()=>{f.manager.service(f.roleService.sweepHangUp,{});},()=>true)});
  const result=await f.runtime.dispatch('tomb_fill');
  assert.equal(result.status,'uncertain');assert.equal(result.list_timeout,undefined);assert.equal(f.guard.pending,true);
});

test('an outstanding reward presentation prevents hall recovery',async()=>{
  const f=navigationFixture();f.retained.loading=true;
  f.windows.set(f.cfg.Congrats,{view:{}});
  f.sandbox.createDailyRuntime=(g,h)=>({dispatch:()=>h.waitPage(f.cfg.Setting,'wrong page',()=>false)});
  const result=await f.runtime.dispatch('tomb_targets');
  assert.equal(result.status,'uncertain');assert.equal(f.closes(),0);
  assert.ok(f.windows.has(f.cfg.Congrats));
});

test('a native close that leaves a retained page is never reported as recovered',async()=>{
  const f=navigationFixture();f.retained.loading=true;f.ui.closeUI=async()=>{};
  const result=await f.runtime.dispatch('home');
  assert.equal(result.status,'uncertain');assert.match(result.message,/页面仍残留/);
});

test('unsettled navigation action is not retried even if no request was observed',async()=>{
  const f=fixture();
  f.sandbox.createDailyRuntime=(g,h)=>({async dispatch(){
    await h.observe([f.roleService.sweepHangUp],()=>new Promise(()=>{}),()=>true);
  }});
  const result=await f.runtime.dispatch('tomb_targets');
  assert.equal(result.status,'uncertain');assert.match(result.message,/回调尚未收尾/);
  assert.equal(f.requests.length,0);
});

test('recovery can close a full-screen page hiding the hall and verifies the hall becomes visible',async()=>{
  const f=navigationFixture();f.retained.loading=true;
  const main=f.windows.get(f.cfg.MainUI);main.node.activeInHierarchy=false;
  const close=f.ui.closeUI;f.ui.closeUI=async param=>{await close(param);main.node.activeInHierarchy=true;};
  const result=await f.runtime.dispatch('home');
  assert.equal(result.recovered_home,true);assert.equal(f.closes(),1);
});

test('return home closes the newly verified page instead of the stale component',async()=>{
  const f=navigationFixture();
  const replacement={state:2,view:{btn_close:f.inputButton('close-replacement',()=>f.windows.delete(f.cfg.Setting))}};
  setTimeout(()=>{f.windows.set(f.cfg.Setting,replacement);f.retained.ui=replacement;},5);
  const result=await f.runtime.dispatch('home');
  assert.equal(result.status,'ok');assert.ok(f.inputs.includes('close-replacement'));
  assert.equal(f.closes(),0);
});

test('a synchronous business service failure is uncertain and is never replayed',async()=>{
  const f=fixture();let attempts=0;
  f.manager.service=()=>{attempts++;throw Error('service threw after entry');};
  f.sandbox.createDailyRuntime=(g,h)=>({dispatch:()=>h.observe([f.roleService.sweepHangUp],()=>f.manager.service(f.roleService.sweepHangUp,{}),()=>true)});
  assert.equal((await f.runtime.dispatch('tomb_targets')).status,'uncertain');
  assert.equal((await f.runtime.dispatch('tomb_targets')).status,'uncertain');
  assert.equal(attempts,1);
});

test('a plain page or tab readiness timeout also returns to the hall',async()=>{
  const f=navigationFixture();
  f.sandbox.createDailyRuntime=(g,h)=>({dispatch:()=>h.wait(()=>false,'tab not ready')});
  const result=await f.runtime.dispatch('tomb_targets');
  assert.equal(result.recovered_home,true);assert.equal(f.closes(),1);
});

function tombTransitionFixture(){
  const f=navigationFixture(),originalImport=f.g.System.import;
  f.cfg.PageTurning={id:'PageTurning'};f.cfg.MineOtherUI={id:'MineOtherUI'};
  class Turning {onOpen(loading,finish){this.loadingCall=loading;this.finishCall=finish;} async playClose(finish){if(finish)finish();return true;}}
  f.g.System.import=async uri=>uri.endsWith('/ui-page-turning.ts')?{UIPageTurning:Turning}:originalImport(uri);
  const page={_targetId:11,_loadedTargetId:11,_helpBusy:false,node:{activeInHierarchy:true},btn_help:{interactable:false}};
  const root={busy:true,view:{mine_other_sanshi:page},node:{activeInHierarchy:true}};
  const closed=[];
  f.ui.closeUI=async retained=>{assert.equal(retained.ui.isPlayCloseEffect,false);closed.push(retained.cfg.id);f.windows.delete(retained.cfg);};
  return {...f,Turning,page,root,closed};
}

test('stalled tomb cover and stale UI busy flag recover after the native loading callback completes',async()=>{
  const f=tombTransitionFixture();let loaded=0,finished=0,turn;
  f.sandbox.createDailyRuntime=(g,h)=>({async dispatch(){
    f.windows.set(f.cfg.MineOtherUI,f.root);
    turn=new f.Turning();turn.view={};turn.onOpen(()=>{loaded++;},()=>{finished++;});
    f.windows.set(f.cfg.PageTurning,turn);
    await turn.loadingCall();
    await h.wait(()=>false,'目标墓藏信息仍在加载、切换或目标不匹配');
  }});
  const result=await f.runtime.dispatch('tomb_fill',{kind:'sanshi',id:11});
  assert.equal(result.recovered_home,true);
  assert.deepEqual(f.closed,['PageTurning','MineOtherUI','Setting']);
  assert.equal(f.requests.length,0);assert.equal(loaded,1);
  await turn.loadingCall();await turn.finishCall();
  assert.equal(loaded,1);assert.equal(finished,0,'deferred callbacks cannot reopen UI after hall recovery');
  assert.equal(f.g.__e0e1EnergyGuard.uncertain,false);
  assert.equal((await f.runtime.dispatch('home')).status,'ok');
});

test('a running native tomb transition callback prevents cleanup with a specific diagnostic',async()=>{
  const f=tombTransitionFixture();let release,pending;
  f.sandbox.createDailyRuntime=(g,h)=>({async dispatch(){
    f.windows.set(f.cfg.MineOtherUI,f.root);
    const turn=new f.Turning();turn.view={};turn.onOpen(()=>new Promise(r=>release=r));
    f.windows.set(f.cfg.PageTurning,turn);pending=turn.loadingCall();
    await h.wait(()=>false,'target not ready');
  }});
  const result=await f.runtime.dispatch('tomb_fill',{kind:'sanshi',id:11});
  assert.equal(result.status,'uncertain');assert.match(result.message,/墓藏过场回调仍在执行/);
  assert.match(result.message,/"active":1/);assert.deepEqual(f.closed,[]);
  release();await pending;
});

test('a tracked but not yet started transition can be cancelled before its animation fires',async()=>{
  const f=tombTransitionFixture();let turn,loaded=0;
  f.sandbox.createDailyRuntime=(g,h)=>({async dispatch(){
    f.windows.set(f.cfg.MineOtherUI,f.root);
    turn=new f.Turning();turn.view={};turn.onOpen(()=>{loaded++;});
    f.windows.set(f.cfg.PageTurning,turn);
    await h.wait(()=>false,'animation never fired');
  }});
  const result=await f.runtime.dispatch('tomb_fill',{kind:'sanshi',id:11});
  assert.equal(result.recovered_home,true);assert.equal(loaded,0);
  await turn.loadingCall();assert.equal(loaded,0);
});

test('an untracked PageTurning remains protected instead of guessing its callback state',async()=>{
  const f=tombTransitionFixture();
  f.sandbox.createDailyRuntime=(g,h)=>({async dispatch(){
    f.windows.set(f.cfg.MineOtherUI,f.root);
    f.windows.set(f.cfg.PageTurning,{view:{}});
    await h.wait(()=>false,'unknown cover');
  }});
  const result=await f.runtime.dispatch('tomb_fill',{kind:'sanshi',id:11});
  assert.equal(result.status,'uncertain');assert.match(result.message,/阻挡页面：PageTurning/);
  assert.deepEqual(f.closed,[]);
});

test('a tomb data reload is not mistaken for a stale UI busy flag',async()=>{
  const f=tombTransitionFixture();f.page._helpBusy=true;
  f.sandbox.createDailyRuntime=(g,h)=>({async dispatch(){
    f.windows.set(f.cfg.MineOtherUI,f.root);
    const turn=new f.Turning();turn.view={};turn.onOpen(()=>{});
    f.windows.set(f.cfg.PageTurning,turn);turn.loadingCall();
    await h.wait(()=>false,'data reload pending');
  }});
  const result=await f.runtime.dispatch('tomb_fill',{kind:'sanshi',id:11});
  assert.equal(result.status,'uncertain');assert.match(result.message,/墓藏数据或填土回调仍在加载/);
  assert.deepEqual(f.closed,[]);
});

test('real tomb_fill readiness timeout clears an idle tracked cover without sending legionHelp',async()=>{
  const f=tombTransitionFixture(),logs=[];
  f.g.ROLE.mine={helpNumDay:0};f.g.console={info:(...args)=>logs.push(args.join(' ')),error(){}};
  f.root._mineType=0;f.root._openMineType=0;f.page._sameLegion=true;
  const defs=await f.g.System.import('chunks:///_virtual/define-index.ts');
  defs.MineService={legionHelp:()=>{},getNeighbors:()=>{}};
  vm.runInNewContext(fs.readFileSync(path.join(__dirname,'../package/daily_tasks/daily_runtime.js'),'utf8'),f.sandbox);
  const daily=f.sandbox.createDailyRuntime;
  f.sandbox.createDailyRuntime=(g,h)=>{
    f.windows.set(f.cfg.MineOtherUI,f.root);
    const turn=new f.Turning();turn.view={};turn.onOpen(()=>{});turn.loadingCall();
    f.windows.set(f.cfg.PageTurning,turn);
    return daily(g,h);
  };
  const result=await f.runtime.dispatch('tomb_fill',{kind:'sanshi',id:11});
  assert.equal(result.recovered_home,true);
  assert.equal(f.requests.length,0);assert.equal(f.g.ROLE.mine.helpNumDay,0);
  assert.ok(logs.some(line=>line.includes('目标墓藏等待诊断')&&line.includes('"turning":true')));
  assert.deepEqual(f.closed,['PageTurning','MineOtherUI','Setting']);
});

test('tracking does not cancel PageTurning callbacks used outside tomb navigation',async()=>{
  const f=tombTransitionFixture();let calls=0;
  f.sandbox.createDailyRuntime=()=>({dispatch:async()=>true});
  assert.equal((await f.runtime.dispatch('tomb_state',{kind:'sanshi'})).status,'ok');
  const turn=new f.Turning();turn.onOpen(()=>{calls++;},()=>{calls++;});
  turn.loadingCall();turn.finishCall();
  assert.equal(calls,2);assert.equal(f.g.__e0e1TombTransitions.states.has(turn),false);
});

test('a cover created after a business request is never eligible for recovery',async()=>{
  const f=tombTransitionFixture();let turn;
  f.sandbox.createDailyRuntime=(g,h)=>({async dispatch(){
    await h.observe([f.roleService.sweepHangUp],()=>f.manager.service(f.roleService.sweepHangUp,{}),()=>true);
    turn=new f.Turning();turn.view={};turn.onOpen(()=>{});
    f.windows.set(f.cfg.PageTurning,turn);
    await h.wait(()=>false,'business result transition pending');
  }});
  const result=await f.runtime.dispatch('tomb_fill',{kind:'sanshi',id:11});
  assert.equal(result.status,'uncertain');assert.equal(f.requests.length,1);
  assert.equal(f.g.__e0e1TombTransitions.states.has(turn),false);assert.deepEqual(f.closed,[]);
});

test('gotoOtherMine cover without loadingCall is recoverable only after the exact target loaded',async()=>{
  const f=tombTransitionFixture();
  f.sandbox.createDailyRuntime=(g,h)=>({async dispatch(){
    f.windows.set(f.cfg.MineOtherUI,f.root);
    const turn=new f.Turning();turn.view={};turn.onOpen();
    f.windows.set(f.cfg.PageTurning,turn);
    await h.wait(()=>false,'native goto close animation stalled');
  }});
  const result=await f.runtime.dispatch('tomb_fill',{kind:'sanshi',id:11});
  assert.equal(result.recovered_home,true);assert.equal(f.closed[0],'PageTurning');
});

for (const loaded of [0,12]) test('external goto cover cannot be removed while expected target is missing: '+loaded,async()=>{
  const f=tombTransitionFixture();f.page._loadedTargetId=loaded;
  f.sandbox.createDailyRuntime=(g,h)=>({async dispatch(){
    f.windows.set(f.cfg.MineOtherUI,f.root);
    const turn=new f.Turning();turn.view={};turn.onOpen();
    f.windows.set(f.cfg.PageTurning,turn);
    await h.wait(()=>false,'target still loading');
  }});
  const result=await f.runtime.dispatch('tomb_fill',{kind:'sanshi',id:11});
  assert.equal(result.status,'uncertain');assert.match(result.message,/阻挡页面：PageTurning/);
  assert.deepEqual(f.closed,[]);
});

test('hall recovery cancels playClose waiting for an animation that never started',async()=>{
  const f=tombTransitionFixture();let turn,closePromise,nativeCalls=0,finished=0;
  f.Turning.prototype.playClose=async()=>{nativeCalls++;};
  f.sandbox.createDailyRuntime=(g,h)=>({async dispatch(){
    f.windows.set(f.cfg.MineOtherUI,f.root);
    turn=new f.Turning();turn.view={};turn.finishStart=false;turn.onOpen(()=>{},()=>{finished++;});
    f.windows.set(f.cfg.PageTurning,turn);closePromise=turn.playClose(turn.finishCall);
    await h.wait(()=>false,'start animation stalled');
  }});
  assert.equal((await f.runtime.dispatch('tomb_fill',{kind:'sanshi',id:11})).recovered_home,true);
  await closePromise;turn.finishStart=true;
  assert.equal(nativeCalls,0);assert.equal(finished,0);
});

test('hall recovery releases a native close-animation Promise without running its late finish callback',async()=>{
  const f=tombTransitionFixture();let closePromise,release,finished=0,nativeCalls=0;
  f.Turning.prototype.playClose=function(finish){nativeCalls++;return new Promise(resolve=>{release=()=>{finish();resolve();};});};
  f.sandbox.createDailyRuntime=(g,h)=>({async dispatch(){
    f.windows.set(f.cfg.MineOtherUI,f.root);
    const turn=new f.Turning();turn.view={};turn.finishStart=true;turn.onOpen(()=>{},()=>{finished++;});
    f.windows.set(f.cfg.PageTurning,turn);closePromise=turn.playClose(turn.finishCall);
    await h.wait(()=>false,'close animation stalled');
  }});
  assert.equal((await f.runtime.dispatch('tomb_fill',{kind:'sanshi',id:11})).recovered_home,true);
  await closePromise;assert.equal(nativeCalls,1);
  release();assert.equal(finished,0);
});
const testReward = (f, {finishAni=false, canJump=false, skip=()=>{}, close=true}={}) => {
  const reward={finishAni,canJump,showTime:0.001,view:{}};
  reward.view.btn_close=f.inputButton('reward:touch',()=>{
    if(reward.finishAni){if(close)f.windows.delete(f.cfg.Congrats);}
    else if(reward.canJump){reward.showTime=0;skip(reward);}
    else assert.fail('must wait until skip is allowed');
  });
  f.windows.set(f.cfg.Congrats,reward);
  return reward;
};

test('reward popup skips once after it is allowed and closes only after animation completion',async()=>{
  const f=fixture();
  const reward=testReward(f,{skip:screen=>setTimeout(()=>{screen.finishAni=true;},5)});
  setTimeout(()=>{reward.canJump=true;},5);
  const result=await f.runtime.dispatch('home');
  assert.equal(result.status,'ok');
  assert.equal(f.inputs.filter(i=>i==='reward:touch').length,2);
  assert.match(result.ui_diagnostics.join('\n'),/点击跳过.*"finishAni":false[\s\S]*点击关闭.*"finishAni":true[\s\S]*已关闭/);
  assert.equal(f.requests.length,0);
});

test('already finished reward popup receives only one close click',async()=>{
  const f=fixture();testReward(f,{finishAni:true,canJump:true});
  const result=await f.runtime.dispatch('home');
  assert.equal(result.status,'ok');
  assert.equal(f.inputs.filter(i=>i==='reward:touch').length,1);
  assert.doesNotMatch(result.ui_diagnostics.join('\n'),/点击跳过/);
});

for(const [options,stage] of [[{canJump:true},'等待跳过后动画完成'],[{finishAni:true,close:false},'等待弹窗消失'],[{},'等待允许跳过或动画完成']]){
  test('reward popup timeout identifies phase: '+stage,async()=>{
    const f=fixture();testReward(f,options);
    const result=await f.runtime.dispatch('home');
    assert.equal(result.status,'uncertain');
    assert.match(result.message,new RegExp(stage));
    assert.match(result.ui_diagnostics.join('\n'),new RegExp(stage+'失败.*"showing":true'));
    assert.equal(f.inputs.filter(i=>i==='reward:touch').length,options.canJump||options.finishAni?1:0);
    assert.equal(f.requests.length,0);
  });
}


function arenaNavigation({entry=true,startAtEntry=false,startAtPeak=false}={}) {
  const f=fixture(),{cfg,windows}=f;
  cfg.ArenaUI={id:'ArenaUI'};
  if(entry)cfg.CrossArenaEntryUI={id:'CrossArenaEntryUI'};
  cfg.CrossArenaUI={id:'CrossArenaUI'};
  const arena={view:{},opponents:[]};
  const method={view:{}},selector={view:{}};
  const main=windows.get(cfg.MainUI);
  main.view.button_method=f.inputButton('玩法',()=>windows.set(cfg.GameMethod,method));
  method.view.btn_arena=f.inputButton('斗法入口',()=>windows.set(entry?cfg.CrossArenaEntryUI:cfg.ArenaUI,entry?selector:arena));
  selector.view.btn_arena=f.inputButton('普通斗法',()=>{
    windows.set(cfg.ArenaUI,arena);
    setTimeout(()=>windows.delete(cfg.CrossArenaEntryUI),4);
  });
  selector.view.btn_cross=f.inputButton('巅峰斗法',()=>assert.fail('scheduled task must never touch the peak arena button'));
  if(startAtEntry)windows.set(cfg.CrossArenaEntryUI,selector);
  if(startAtPeak)windows.set(cfg.CrossArenaUI,{view:{}});
  f.g.__e0e1PluginRuntime={features:{daily:(_g,h)=>({dispatch:async()=>{
    assert.equal(await h.open(cfg.ArenaUI),arena);
    assert(!cfg.CrossArenaEntryUI || !windows.has(cfg.CrossArenaEntryUI),'must finish closing the selector before inspecting opponents');
    return {tickets:2};
  }})}};
  return f;
}

test('arena task chooses the ordinary button in the new two-mode selector',async()=>{
  const f=arenaNavigation();const r=await f.runtime.dispatch('arena_state');
  assert.equal(r.status,'ok',r.message);
  assert.deepEqual(f.inputs,['玩法','斗法入口','普通斗法']);
  assert.match(r.ui_diagnostics.join(' '),/点击普通斗法/);
});

test('arena task retains direct entry on older or peak-locked accounts',async()=>{
  const f=arenaNavigation({entry:false});const r=await f.runtime.dispatch('arena_state');
  assert.equal(r.status,'ok',r.message);assert.deepEqual(f.inputs,['玩法','斗法入口']);
});

test('arena task can reuse an open selector, but never navigates a peak session',async()=>{
  const f=arenaNavigation({startAtEntry:true});const r=await f.runtime.dispatch('arena_state');
  assert.equal(r.status,'ok',r.message);assert.deepEqual(f.inputs,['普通斗法']);
  const peak=arenaNavigation({startAtPeak:true});const blocked=await peak.runtime.dispatch('arena_state');
  assert.equal(blocked.status,'unavailable');assert.match(blocked.message,/CrossArenaUI/);assert.deepEqual(peak.inputs,[]);
});
test('sweep that levels up accepts bonus energy and closes the level-up popup through its bound button',async()=>{
  const f=fixture();
  const ui=f.g.UIManager.ins;
  const helper={popLevel:false};
  class UIHelper {}
  ui.root={getComponent:T=>T===UIHelper?helper:null};
  const original=f.g.System.import;
  f.g.System.import=async uri=>uri.endsWith('ui-helper.ts')?{UIHelper}:original(uri);
  const realService=f.manager.service;
  let closedLevel=false;
  f.manager.service=async function(fn,params){
    const receipt=await realService.call(this,fn,params);
    if(fn===f.roleService.sweepHangUp){
      // 升级：等级+1、奖励体力超过本次消耗，再稍后弹出升级界面。
      setTimeout(()=>{f.role.level++;f.role.energy.energyValue+=100;helper.popLevel=true;
        setTimeout(()=>{helper.popLevel=false;const screen={};screen.close=()=>{f.windows.delete(f.cfg.HeroLevelUp);closedLevel=true;};
          screen.view={btn_close:f.inputButton('close-level-up',()=>screen.close())};f.windows.set(f.cfg.HeroLevelUp,screen);},10);},1);
    }
    return receipt;
  };
  const before=f.role.energy.energyValue;
  const result=await f.runtime.dispatch('sweep');
  assert.equal(result.status,'ok',JSON.stringify(result));
  assert.equal(closedLevel,true);
  assert.ok(f.inputs.includes('close-level-up'));
  assert.ok(result.value.energy>=before);
  assert.equal(result.value.level,11);assert.equal(result.value.level_before,10);
  assert.match(result.ui_diagnostics.join('\n'),/升级弹窗 HeroLevelUp：已关闭/);
});
