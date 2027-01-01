// 用模拟商品列表验证领取范围和当日去重，不连接游戏。
const test=require('node:test'),assert=require('node:assert/strict'),fs=require('node:fs'),vm=require('node:vm');
const create=vm.runInNewContext(fs.readFileSync('package/daily_tasks/routine_runtime.js','utf8')+';createRoutineRuntime');

const desirePages=['desire_sanshi_page','desire_artifact_page','desire_compose_page','desire_gacha_page','desire_mall_page'];
function fixture(hasCard,desireUnlocked=true,tabs=desirePages) {
  const clicked=[],taken=new Set();
  const list=[
    [301,1,'每日赠礼'],[1108,0,'免费礼包'],[1001,0,'免费之礼'],[1002,1,'每日赠礼'],
    [301,2,'每日赠礼'],[1108,3,'免费礼包'],[1002,1,'其他广告'],[301,0,'其他免费项']
  ].map(([shopType,rechargeType,name],id)=>({shopType,rechargeType,name,id,limit:1,refresh:1}));
  list.push({shopType:801,id:801,name:'免费之礼',rechargeType:0,limit:1,refresh:1},
    {shopType:801,id:802,name:'每日赠礼',rechargeType:1,limit:1,refresh:1});
  const button=(id,kind)=>({id,kind,clickCallback(){}});
  const item=m=>({id:m.id,btn_free:button(m.id,'free'),btn_rv:button(m.id,'rv')});
  const week=type=>({shopType:type,list_shopItem:{getComponentsInChildren:()=>list.filter(x=>x.shopType===type).map(item)}});
  const page={index:0,mallShopTypes:[1001,1002],btn_switches:[button(0,'tab'),button(1,'tab')]};
  page.shopCfgs=page.mallShopTypes.map(type=>list.filter(m=>m.shopType===type));
  page.list_shops=page.shopCfgs;
  const pet={curPage:0,view:{node_pageList:{4:{getComponent:()=>button(4,'pet')}},node_page_shop:page}};
  const screens={Shop:{node:{getComponentsInChildren:()=>[week(301)]}},MagicArtifactUI:{},PetUI:pet};
  screens.DesireUI={getPageConfigs:()=>tabs.map(pagePrefabPath=>({pagePrefabPath}))};
  const g={System:{import:async()=>({MallConfig:{list},RechargeType:{AD:1,FREE:0},RefreshType:{DAY:1},
    shopHelper:{getCurLifeCardType:()=>Number(hasCard),getMallBuyTimes:id=>Number(taken.has(id))},
    cardType:{UnActive:0},ModuleLocalType:{MAGIC_ARTIFACT:1,DEASIRE:2},
    GET_MODULE:type=>type===2?{isUnlock:()=>desireUnlocked}:{isUnlock:true},
    MagicArtifactPageType:{Mall:2},PetPageType:{Shop:4},petHelper:{getUnlockPetShopTypes:()=>page.mallShopTypes}})}};
  const h={configuration:()=>({cfg:new Proxy({},{get:(_,k)=>k}),defs:{MallService:{buy(){}}}}),
    open:key=>screens[key],uiClass(){},ui:()=>({findOpen(){}}),
    switchTab:(screen,index)=>screen===screens.DesireUI?(tabs[index]==='desire_mall_page'?{week_shop:week(801)}:{}):{weekShop:week(1108)},
    wait(fn,msg){const v=fn();assert.ok(v,msg);return v},listNode:(rows,i)=>({getComponent:()=>item(rows[i])}),
    click(b){
      if(b.kind==='pet')pet.curPage=b.id;
      else if(b.kind==='tab')page.index=b.id;
      else {clicked.push([b.id,b.kind]);taken.add(b.id)}
    },
    async observe(_,act,verify){await act();assert.ok(verify());return {}},dismissRewards(){},log(){}};
  return {clicked,run:()=>create(g,h).dispatch('market_week_free')};
}

test('每日赠礼只点对应按钮，已领、付费和其他广告不点',async()=>{
  const {clicked,run}=fixture(true);
  assert.equal((await run()).claimed.length,6);
  assert.equal((await run()).claimed.length,0);
  assert.deepEqual(clicked,[[0,'rv'],[7,'free'],[801,'free'],[1,'free'],[2,'free'],[3,'rv']]);
});
test('没有免广告权益仍领取免费商品',async()=>{
  const {clicked,run}=fixture(false);
  assert.equal((await run()).claimed.length,4);
  assert.deepEqual(clicked,[[7,'free'],[801,'free'],[1,'free'],[2,'free']]);
});
test('三尸未解锁时跳过，其他商店照常领取',async()=>{
  const {clicked,run}=fixture(false,false);
  assert.equal((await run()).claimed.length,3);
  assert.deepEqual(clicked,[[7,'free'],[1,'free'],[2,'free']]);
});
test('三尸商店页签换位置仍能领取，找不到时不点别的页',async()=>{
  const old=fixture(false,true,desirePages.filter(x=>x!=='desire_artifact_page'));
  assert.equal((await old.run()).failed.length,0);
  assert.ok(old.clicked.some(x=>x[0]===801));
  const none=fixture(false,true,desirePages.slice(0,4)),result=await none.run();
  assert.equal(result.failed[0].reason,'未找到三尸商店页签');
  assert.ok(!none.clicked.some(x=>x[0]===801));
});
