// 验证「领取每日体力」开关：只跳过每日奖励含体力的特权卡。不连接游戏。
const test=require('node:test'),assert=require('node:assert/strict'),fs=require('node:fs'),vm=require('node:vm');
const create=vm.runInNewContext(fs.readFileSync('package/daily_tasks/routine_runtime.js','utf8')+';createRoutineRuntime',{setTimeout});
const ENERGY=10002,RT={LIFETIME:4,MONTH:5,MINE:6,ARTIFACT:7};

function fixture({rewards={4:[[10004,50]],5:[[10004,100],[ENERGY,60]],6:[[1,1]],7:[[1,1]]},claimedToday=[]}={}) {
  const clicked=[],taken=new Set(claimedToday),open=new Set();
  const button=(name,act)=>({name,act,clickCallback(){}});
  const claim=(name,type)=>button(name,()=>{clicked.push(name);taken.add(type)});
  const shopCard={view:{button_life:claim('life',4),button_mouth:claim('month',5),button_close:button('close',()=>open.clear())}};
  const mineCard=(name,type)=>({view:{button_mouth:claim(name,type),btn_close:button('close',()=>open.clear())}});
  let card;
  const show=c=>()=>{card=c;open.add('PrivilegeListUI')};
  const privilege={view:{privilege_node:{children:[{getComponent:()=>card}]}}};
  const mine={_mineType:0,view:{mine_sanshi:{node:{},btn_privilege:button('p',show(mineCard('mine',6)))},
    mine_magic_artifact:{node:{},btn_privilege:button('p',show(mineCard('artifact',7)))}}};
  mine.view.btn_sanshi=button('tab',()=>{mine._mineType=0});mine.view.btn_magic_artifact=button('tab',()=>{mine._mineType=1});
  const state=type=>taken.has(type)?2:1;
  const list=Object.keys(rewards).map(t=>({rechargeType:Number(t),exreward:{id:Number(t)}}));
  const g={System:{import:async()=>({MallConfig:{list},RechargeType:RT,CardState:{CanClaim:1},cardType:{CanCollect:1,UnActive:0},
    ItemId:{energy:ENERGY},battleHelper:{getReward:id=>rewards[id].map(([i,n])=>({i,n}))},
    shopHelper:{getCardStateByRechargeType:state,getMineCardType:()=>state(6),getMagicArtifactCardType:()=>state(7)}})}};
  const h={configuration:()=>({cfg:new Proxy({},{get:(_,k)=>k==='PrivilegeRenewConfirm'?null:k}),defs:{MallService:{receiveCardReward(){}}}}),
    open:async()=>({view:{button_privilege:button('p',show(shopCard))}}),waitPage:async()=>mine,uiClass(){},
    ui:()=>({findOpen:k=>open.has(k)?privilege:null}),
    async wait(fn,msg){const v=fn();assert.ok(v,msg);return v},async click(b){b.act()},
    async observe(_,act,verify){await act();assert.ok(verify());return {}},dismissRewards(){},log(){},diagnostic(){}};
  return {clicked,run:args=>create(g,h).dispatch('privilege_claim',args)};
}

test('默认全部领取',async()=>{
  const {clicked,run}=fixture();
  const result=await run({claim_energy:true});
  assert.deepEqual(clicked,['life','month','mine','artifact']);
  assert.equal(result.failed.length,0);
});
test('关闭后只跳过含体力的卡，重新打开当天补领',async()=>{
  const {clicked,run}=fixture();
  const result=await run({claim_energy:false});
  assert.deepEqual(clicked,['life','mine','artifact']);
  assert.equal(result.failed.length,0);
  // 结果数组来自 vm，跨域比较内容即可。
  assert.equal(JSON.stringify(result.skipped.filter(x=>x.energy).map(x=>[x.key,x.energy])),'[["month",60]]');
  await run({claim_energy:true});
  assert.deepEqual(clicked,['life','mine','artifact','month']);
});
test('关闭时读不到每日奖励配置就不领这张卡',async()=>{
  const {clicked,run}=fixture({rewards:{4:[[1,1]],6:[[1,1]],7:[[1,1]]}});
  const result=await run({claim_energy:false});
  assert.deepEqual(clicked,['life','mine','artifact']);
  assert.equal(result.failed.map(x=>x.key).join(),'month');
});
test('含体力的卡当天已领时不算攒下',async()=>{
  const result=await fixture({claimedToday:[5]}).run({claim_energy:false});
  assert.equal(result.skipped.filter(x=>x.energy).length,0);
});
