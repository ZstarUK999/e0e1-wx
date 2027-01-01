// 日常扩展节点的正常UI链路：黄泉集市、固定玩法、阴司日常、斗法名单。
// 2026-12-13 按微信端实测重写：页面入口、控件字段、请求入口与回执都在真实游戏里核对过。
// 动作都通过游戏已绑定的按钮触发；请求用 h.observe 等服务器回执，再用自身数据确认结果。
function createRoutineRuntime(g, h) {
  const fail=(message,status)=>Object.assign(new Error(message),{status:status||'unavailable'});
  const sleep=ms=>new Promise(r=>setTimeout(r,ms));
  const chunk=p=>g.System.import('chunks:///_virtual/'+p);
  const GOLD=10004;
  let base=null;
  async function modules() {
    if (base) return base;
    const [configs,roleHelperModule,shopHelperModule,manager,baseModule,uiHelper,dateUtil]=await Promise.all(
      [chunk('configs.ts'),chunk('role-helper.ts'),chunk('shop-helper.ts'),chunk('module-manager.ts'),
        chunk('base-module.ts'),chunk('ui-helper.ts'),chunk('date-util.ts')]);
    base={configs,roleHelper:roleHelperModule.roleHelper,shop:shopHelperModule.shopHelper,
      cardType:shopHelperModule.cardType,CardState:shopHelperModule.CardState,
      GET_MODULE:manager.GET_MODULE,Type:baseModule.ModuleLocalType,UIHelper:uiHelper.UIHelper,
      clock:dateUtil.default,RT:configs.RechargeType};
    return base;
  }
  const mod=name=>{
    const type=base.Type[name];
    if (type===undefined) throw fail('未知游戏模块：'+name);
    return base.GET_MODULE(type);
  };
  const cfg=()=>h.configuration().cfg;
  const defs=()=>h.configuration().defs;
  function gold(){ return Number(g.ROLE && g.ROLE.diamond) || 0; }
  function serverNow(){ const t=Number(base && base.clock && base.clock.serverTime); return t>0 ? t : Date.now(); }
  // 有终身卡时，游戏的看广告按钮直接回调；没有终身卡会播真实广告，一律不点。
  function adFree(){ return Number(base.shop.getCurLifeCardType())!==Number(base.cardType.UnActive); }
  // ButtonPlus 在组件 start() 里才绑定点击回调；没绑定前点击会被静默丢弃。
  async function bound(button,label) {
    if (!button) throw fail(label+'未找到');
    const target=button.Button_btn || button;
    // CommonUnlockButton（如商城「特权」入口）用 init(cb) 把回调存在自身 callback，
    // 通过 Button_btn 节点的 TOUCH_END 触发，不会设置 clickCallback/clickEvents。
    await h.wait(()=>typeof target.clickCallback==='function' || (target.clickEvents||[]).length>0 ||
      (button.Button_btn && typeof button.callback==='function'),label+'尚未绑定点击');
    return button;
  }
  const active=control=>!!control && !!(control.node || control) && (control.node || control).activeInHierarchy!==false;
  async function settleRewards(response) {
    const items=response && (response.items || (response.resp && response.resp.items));
    await h.dismissRewards(Array.isArray(items) && items.length>0);
  }
  async function clock() {
    await modules();
    return {role_id:Number(g.ROLE && g.ROLE.id) || 0,server_now:serverNow()/1000,
      cross_day_at:Number(g.ROLE && g.ROLE.crossDayAt)>0?Number(g.ROLE.crossDayAt)/1000:null,
      gold:gold(),level:Number(g.ROLE && g.ROLE.level) || 0,ad_free:adFree()};
  }
  // 从页面栈里按 cfg 找已打开的页面；关不掉的残留页交给 h.home() 处理。
  async function closePage(which) {
    const screen=which && h.ui().findOpen(which);
    if (!screen) return;
    try {
      await h.click(h.closeControl(screen,'close'));
      await h.wait(()=>!h.ui().findOpen(which),'页面关闭未完成');
    } catch (e) { h.diagnostic('页面关闭未确认：'+String(which.id)+' '+String(e.message || e)); }
  }

  // ── 黄泉集市：无常驿站 ──
  // ROLE.shop.blackMarket.discounts 是「今日货架 id → 剩余可买次数」；没有这个 id 就是今天没上架。
  function stationPool() {
    return base.configs.RandomMallConfig.list.map(c=>({id:Number(c.id),name:String(c.name||''),
      type:Number(c.RechargeType),limit:Number(c.limit)||0,cost_item:Number(c.consume && c.consume[0])||0,
      cost_num:Number(c.consume && c.consume[1])||0,double_check:Number(c.doubleCheck)===1}));
  }
  function refreshTotal() {
    const privilege=base.UIHelper.ins.getServerPrivilegeValue();
    return (Number(privilege && privilege[2])||0)+(Number(base.configs.ConstantCfg.config.RandomMallRefresh)||0);
  }
  async function marketState() {
    await modules();
    const market=g.ROLE.shop.blackMarket, pool=stationPool();
    const stock=[];
    market.discounts.forEach((left,key)=>{
      const entry=pool.find(p=>p.id===Number(key)) || {};
      stock.push({id:Number(key),name:entry.name||'',type:entry.type,price:entry.cost_num||0,
        left:Number(left)||0,on_sale:Number(left)>0,bought:Number(left)>0?0:1});
    });
    return {gold:gold(),ad_free:adFree(),refresh_used:Number(market.refreshCount)||0,refresh_total:refreshTotal(),
      stock:stock.sort((a,b)=>a.id-b.id)};
  }
  async function stationPage() {
    const screen=await h.open(cfg().Shop);
    const [RandomShop,ShopItem]=await Promise.all([h.uiClass('random_shop.ts','RandomShop'),h.uiClass('random_shop_item.ts','ShopItem')]);
    const random=await h.wait(()=>screen.node.getComponentsInChildren(RandomShop)[0],'无常驿站未加载');
    const items=()=>random.list_shopItem.getComponentsInChildren(ShopItem);
    // 刷新会销毁重建全部商品节点，每次都按今日货架重新核对一遍。
    await h.wait(()=>{
      const ids=items().map(i=>Number(i.id));
      return g.ROLE.shop.blackMarket.discounts.size===ids.length &&
        [...g.ROLE.shop.blackMarket.discounts.keys()].every(id=>ids.includes(Number(id)));
    },'无常驿站商品未渲染');
    return {screen,random,items};
  }
  // 买今天在售的：看广告类直接买，兑换类只买勾选的，且扣完黄金不低于保留线。
  async function marketBuy(args) {
    await modules();
    const selected=new Set((args && args.ids || []).map(Number));
    const reserve=Math.max(0,Number(args && args.gold_reserve)||0);
    const pool=stationPool(), {RT}=base;
    const bought=[],skipped=[],failed=[];
    const wanted=[...g.ROLE.shop.blackMarket.discounts.entries()].filter(([,left])=>Number(left)>0).map(([id])=>Number(id))
      .map(id=>pool.find(p=>p.id===id)).filter(Boolean);
    const todo=[];
    for (const entry of wanted) {
      if (entry.type===RT.AD) {
        if (!adFree()) { skipped.push({id:entry.id,name:entry.name,reason:'没有终身卡，看广告商品不点'}); continue; }
        todo.push(entry);
      } else if (entry.type===RT.REDEEM) {
        if (!selected.has(entry.id)) continue;
        if (entry.cost_item===GOLD && gold()-entry.cost_num<reserve) { skipped.push({id:entry.id,name:entry.name,reason:'黄金低于保留线'}); continue; }
        if (Number(base.roleHelper.getItemCount(entry.cost_item))<entry.cost_num) { skipped.push({id:entry.id,name:entry.name,reason:'消耗道具不足'}); continue; }
        todo.push(entry);
      }
    }
    if (!todo.length) return {bought,skipped,failed,gold:gold()};
    const {items}=await stationPage();
    const {cfg:c,defs:d}=h.configuration();
    for (const entry of todo) {
      const left=()=>Number(g.ROLE.shop.blackMarket.discounts.get(entry.id))||0;
      const before=left();
      if (before<=0) continue;
      if (entry.type===RT.REDEEM && entry.cost_item===GOLD && gold()-entry.cost_num<reserve) {
        skipped.push({id:entry.id,name:entry.name,reason:'黄金低于保留线'}); continue;
      }
      const item=items().find(i=>Number(i.id)===entry.id);
      const button=item && (entry.type===RT.AD ? item.btn_rv : item.btn_change);
      if (!active(button)) { failed.push({id:entry.id,name:entry.name,reason:'购买按钮未显示'}); continue; }
      await bound(button,'驿站购买按钮');
      const goldBefore=gold();
      try {
        const response=await h.observe([d.MallService.buyBlackMarket],async()=>{
          await h.click(button,{waitCompletion:false});
          if (entry.double_check) {
            const twice=await h.wait(()=>h.ui().findOpen(c.CommonConfirmTwiceUI),'兑换数量确认未打开');
            await bound(twice.view.Button_buy,'兑换确认按钮');
            await h.click(twice.view.Button_buy,{waitCompletion:false});
          }
        },()=>left()<before);
        await settleRewards(response);
      } catch (e) {
        // 满阶提醒等额外确认一律取消，不替玩家做决定。
        for (const which of [c.CommonConfirm,c.CommonConfirmTwiceUI]) await closePage(which);
        if (e.status==='uncertain') throw e;
        failed.push({id:entry.id,name:entry.name,reason:String(e.message || e)});
        continue;
      }
      await closePage(c.CommonConfirmTwiceUI);
      bought.push({id:entry.id,name:entry.name,price:entry.type===RT.REDEEM?entry.cost_num:0});
      h.log('无常驿站已购买：'+entry.name+(entry.type===RT.REDEEM?'（黄金 '+goldBefore+'→'+gold()+'）':'（看广告）'));
    }
    return {bought,skipped,failed,gold:gold()};
  }
  async function marketRefresh() {
    await modules();
    const market=g.ROLE.shop.blackMarket, before=Number(market.refreshCount)||0, total=refreshTotal();
    if (before>=total) return {refreshed:false,reason:'刷新次数已用完',refresh_used:before,refresh_total:total};
    if (!adFree()) return {refreshed:false,reason:'没有终身卡，刷新要看广告，不刷新',refresh_used:before,refresh_total:total};
    const {random}=await stationPage();
    await bound(random.btn_refresh,'驿站刷新按钮');
    await h.observe([defs().MallService.refreshBlackMarket],()=>h.click(random.btn_refresh,{waitCompletion:false}),
      ()=>Number(g.ROLE.shop.blackMarket.refreshCount)>before);
    await stationPage();
    h.log('无常驿站已刷新：'+(before+1)+'/'+total);
    return {refreshed:true,refresh_used:Number(g.ROLE.shop.blackMarket.refreshCount),refresh_total:total};
  }
  // 路边拾遗：铜钱商店 MallConfig 601（看广告，限 1）。
  async function marketLucky(args) {
    await modules();
    const shopId=Number(args && args.shop_id)||601;
    const times=()=>Number(base.shop.getMallBuyTimes(shopId))||0;
    const mall=base.configs.MallConfig.getById(shopId);
    if (!mall) throw fail('路边拾遗配置不存在','rejected');
    const before=times();
    if (before>=Number(mall.limit||1)) return {bought:false,done:true,reason:'今日已领取'};
    if (!adFree()) return {bought:false,done:true,reason:'没有终身卡，看广告商品不点'};
    const screen=await h.open(cfg().Shop);
    const [CoinShop,ShopItem]=await Promise.all([h.uiClass('coin_shop.ts','CoinShop'),h.uiClass('random_shop_item.ts','ShopItem')]);
    const item=await h.wait(()=>{
      const coin=screen.node.getComponentsInChildren(CoinShop)[0];
      return coin && coin.list_shopItem && coin.list_shopItem.getComponentsInChildren(ShopItem).find(c=>Number(c.id)===shopId);
    },'路边拾遗商品未渲染');
    if (!active(item.btn_rv)) return {bought:false,done:true,reason:'领取按钮未显示'};
    await bound(item.btn_rv,'路边拾遗按钮');
    const response=await h.observe([defs().MallService.buy],()=>h.click(item.btn_rv,{waitCompletion:false}),()=>times()>before);
    await settleRewards(response);
    h.log('黄泉集市：路边拾遗已领取');
    return {bought:true,done:true};
  }

  // 每周限购、三尸和法器共用 WeekShop，鬼仆商店使用虚拟列表，必须先切到对应礼包页。
  async function giftItems(type) {
    const {cfg:c,Button}=h.configuration();
    const ShopItem=await h.uiClass('random_shop_item.ts','ShopItem');
    if (type===1001 || type===1002) {
      const {petHelper}=await chunk('pet-helper.ts');
      if (!petHelper.getUnlockPetShopTypes().includes(type)) return null;
      const screen=await h.open(c.PetUI);
      const {PetPageType}=await chunk('ui-pet.ts');
      if (screen.curPage!==PetPageType.Shop)
        await h.click(screen.view.node_pageList[PetPageType.Shop].getComponent(Button));
      const page=await h.wait(()=>screen.curPage===PetPageType.Shop && screen.view.node_page_shop,
        '鬼仆商店未加载');
      const index=page.mallShopTypes.indexOf(type);
      if (index<0) throw fail('未找到鬼仆礼包页');
      if (page.index!==index) await h.click(await bound(page.btn_switches[index],'礼包页签'));
      await h.wait(()=>page.index===index && page.shopCfgs[index],'礼包列表未加载');
      return async id=>{
        const idx=page.shopCfgs[index].findIndex(x=>x.id===id);
        if (idx<0) throw fail('未找到礼包');
        const node=await h.listNode(page.list_shops[index],idx);
        return h.wait(()=>node.getComponent(ShopItem)?.id===id && node.getComponent(ShopItem),'礼包未渲染');
      };
    }
    let week;
    if (type===801) {
      if (!mod('DEASIRE').isUnlock()) return null;
      const screen=await h.open(c.DesireUI);
      const page=await h.switchTab(screen,3,'三尸商店');
      week=page.week_shop;
    } else if (type===1108) {
      if (!mod('MAGIC_ARTIFACT').isUnlock) return null;
      const {MagicArtifactPageType}=await chunk('magic-artifact-types.ts');
      const screen=await h.open(c.MagicArtifactUI);
      const page=await h.switchTab(screen,MagicArtifactPageType.Mall,'法器商店');
      week=page.weekShop;
    } else {
      const screen=await h.open(c.Shop);
      const WeekShop=await h.uiClass('week_shop.ts','WeekShop');
      week=await h.wait(()=>screen.node.getComponentsInChildren(WeekShop).find(x=>Number(x.shopType)===type),
        '每周限购未加载');
    }
    return id=>h.wait(()=>week.list_shopItem.getComponentsInChildren(ShopItem).find(x=>x.id===id && active(x)),
      '赠礼商品未渲染');
  }

  async function marketWeekFree() {
    await modules();
    const {RT,shop,configs,roleHelper}=base;
    const {cfg:c,defs:d}=h.configuration();
    const claimed=[],failed=[];
    const times=id=>Number(shop.getMallBuyTimes(id))||0;
    for (const type of [301,801,1108,1001,1002]) {
      const pool=configs.MallConfig.list.filter(m=>{
        if (Number(m.shopType)!==type || times(m.id)>0) return false;
        if (m.conditions && !roleHelper.checkCondition(m.conditions)) return false;
        if (type===301 && m.rechargeType===RT.FREE) return true;
        if (m.refresh!==configs.RefreshType.DAY || Number(m.limit)!==1) return false;
        // 三尸商店红点对应商品 801，只领取这份每日免费之礼。
        if (type===801) return m.id===801 && m.rechargeType===RT.FREE;
        if (m.rechargeType===RT.FREE) return type===1108 || m.name==='免费之礼';
        return m.rechargeType===RT.AD && m.name==='每日赠礼' && adFree();
      });
      if (!pool.length) continue;
      let findItem;
      try { findItem=await giftItems(type); }
      catch (e) {
        if (e.status==='uncertain') throw e;
        failed.push({type,reason:String(e.message || e)});
        continue;
      }
      if (!findItem) continue;
      for (const mall of pool) {
        const name=String(mall.name||mall.id),video=mall.rechargeType===RT.AD;
        try {
          const item=await findItem(mall.id);
          const button=await bound(video?item.btn_rv:item.btn_free,name);
          if (times(mall.id)>0) continue;
          if (item.id!==mall.id || !active(button) || (video && !adFree())) throw fail(name+'领取按钮不可用');
          const response=await h.observe([d.MallService.buy],async()=>{
            await h.click(button,{waitCompletion:false});
            if (!video && Number(mall.doubleCheck)===1) {
              const twice=await h.wait(()=>h.ui().findOpen(c.CommonConfirmTwiceUI),'领取确认未打开');
              await bound(twice.view.Button_buy,'领取确认按钮');
              await h.click(twice.view.Button_buy,{waitCompletion:false});
            }
          },()=>times(mall.id)>0);
          await settleRewards(response);
          await closePage(c.CommonConfirmTwiceUI);
          claimed.push(name);
          h.log('黄泉集市：已领取「'+name+'」商品 '+mall.id);
        } catch (e) {
          if (e.status==='uncertain') throw e;
          for (const which of [c.CommonConfirm,c.CommonConfirmTwiceUI]) await closePage(which);
          failed.push({id:mall.id,name,reason:String(e.message || e)});
        }
      }
    }
    return {claimed,failed,done:!failed.length};
  }

  // ── 特权卡：月卡/终身卡（商店）、三尸与法器特权（墓藏页）──
  // 卡页嵌在 PrivilegeListUI 里，不能单独打开；未购买时点领取按钮会进支付，所以点前必须重新确认可领。
  async function privilegeState() {
    await modules();
    const {RT,shop,CardState,cardType}=base;
    return {
      life:{can_claim:shop.getCardStateByRechargeType(RT.LIFETIME)===CardState.CanClaim},
      month:{can_claim:shop.getCardStateByRechargeType(RT.MONTH)===CardState.CanClaim},
      mine:{can_claim:Number(shop.getMineCardType())===Number(cardType.CanCollect)},
      artifact:{can_claim:Number(shop.getMagicArtifactCardType())===Number(cardType.CanCollect)},
    };
  }
  async function embeddedCard(moduleFile,exportName) {
    const Type=await h.uiClass(moduleFile,exportName);
    const list=await h.wait(()=>h.ui().findOpen(cfg().PrivilegeListUI),'特权页未打开');
    return await h.wait(()=>{
      const node=list.view && list.view.privilege_node && list.view.privilege_node.children[0];
      const card=node && node.getComponent(Type);
      return card && card.view ? card : null;
    },'特权卡页面未加载');
  }
  async function claimCard(card,buttonKey,key,claimable) {
    const {cfg:c,defs:d}=h.configuration();
    const button=card.view[buttonKey];
    await bound(button,'特权领取按钮');
    if (!claimable()) return false;
    const response=await h.observe([d.MallService.receiveCardReward],()=>h.click(button,{waitCompletion:false}),()=>!claimable());
    await settleRewards(response);
    // Congrats 关闭后，若卡 24 小时内到期会异步弹续费提醒：只取消，不购买。
    const until=Date.now()+1500;
    while (Date.now()<until) {
      const renew=c.PrivilegeRenewConfirm && h.ui().findOpen(c.PrivilegeRenewConfirm);
      if (renew) {
        await h.click(renew.view.btn_cancel || renew.view.btn_close);
        h.diagnostic('特权卡续费提醒已取消（未购买）');
        break;
      }
      await sleep(200);
    }
    h.log('特权卡已领取：'+key);
    return true;
  }
  async function closeCard(card,buttonKey) {
    const button=card.view[buttonKey];
    if (active(button)) await h.click(button);
    await h.wait(()=>!h.ui().findOpen(cfg().PrivilegeListUI),'特权页未关闭');
  }
  async function minePage(kind) {
    const c=cfg(), index=kind==='sanshi'?0:1;
    await h.open(c.MineUI);
    const root=await h.waitPage(c.MineUI,'墓藏页面打开尚未完成',screen=>
      !!screen.view.mine_sanshi && !!screen.view.mine_magic_artifact && !!screen.view.btn_sanshi && !!screen.view.btn_magic_artifact);
    const page=index===0?root.view.mine_sanshi:root.view.mine_magic_artifact;
    if (root._mineType!==index) await h.click(index===0?root.view.btn_sanshi:root.view.btn_magic_artifact);
    await h.wait(()=>root._mineType===index && page.node.activeInHierarchy!==false,'墓藏页面未切换');
    return page;
  }
  // 特权卡每日奖励里的体力数量，和游戏特权页用同一份配置。读不到配置就报错，不当成没有体力。
  async function dailyEnergy(type) {
    const [{battleHelper},{ItemId}]=await Promise.all([chunk('battle-helper.ts'),chunk('role-helper.ts')]);
    const cards=base.configs.MallConfig.list.filter(m=>m.rechargeType===type && m.exreward);
    if (!cards.length || !(Number(ItemId && ItemId.energy)>0)) throw fail('特权卡每日奖励配置未找到');
    return Math.max(...cards.map(m=>battleHelper.getReward(m.exreward.id,[])
      .reduce((sum,x)=>sum+(Number(x.i)===Number(ItemId.energy)?Number(x.n)||0:0),0)));
  }
  async function privilegeClaim(args) {
    await modules();
    const {RT,shop,CardState,cardType}=base;
    let wanted=(args && args.pages)||['life','month','mine','artifact'];
    const claimed=[],skipped=[],failed=[];
    const state=await privilegeState();
    // 攒体力：每日奖励含体力的卡整张不领（一张卡只有一个领取按钮，不能只领其中一样）。
    if (args && args.claim_energy===false) {
      const types={life:RT.LIFETIME,month:RT.MONTH,mine:RT.MINE,artifact:RT.ARTIFACT}, keep=[];
      for (const key of wanted) {
        if (!state[key].can_claim) { keep.push(key); continue; }
        try {
          const energy=await dailyEnergy(types[key]);
          if (energy>0) skipped.push({key,energy,reason:'已关闭领取每日体力（体力 '+energy+'）'});
          else keep.push(key);
        } catch (e) { failed.push({key,reason:String(e.message || e)}); }
      }
      wanted=keep;
    }
    const cardOf=type=>()=>shop.getCardStateByRechargeType(type)===CardState.CanClaim;
    const shopKeys=['life','month'].filter(k=>wanted.includes(k));
    if (shopKeys.some(k=>state[k].can_claim)) {
      try {
        const screen=await h.open(cfg().Shop);
        await h.click(await bound(screen.view.button_privilege,'特权入口'));
        const card=await embeddedCard('ui-shop-card.ts','UIShopCard');
        for (const key of shopKeys) {
          const claimable=cardOf(key==='life'?RT.LIFETIME:RT.MONTH);
          if (!claimable()) { skipped.push({key,reason:'今日不可领取'}); continue; }
          if (await claimCard(card,key==='life'?'button_life':'button_mouth',key,claimable)) claimed.push(key);
        }
        await closeCard(card,'button_close');
      } catch (e) {
        if (e.status==='uncertain') throw e;
        failed.push({key:'card',reason:String(e.message || e)});
      }
    } else shopKeys.forEach(key=>skipped.push({key,reason:'今日不可领取'}));
    const mineCards=[['mine','sanshi','ui-mine-card.ts','UIMineCard',()=>Number(shop.getMineCardType())===Number(cardType.CanCollect)],
      ['artifact','artifact','ui-magic-artifact-card.ts','UIMagicArtifactCard',()=>Number(shop.getMagicArtifactCardType())===Number(cardType.CanCollect)]];
    for (const [key,kind,file,name,claimable] of mineCards) {
      if (!wanted.includes(key)) continue;
      if (!claimable()) { skipped.push({key,reason:'今日不可领取'}); continue; }
      try {
        const page=await minePage(kind);
        await bound(page.btn_privilege,'墓藏特权按钮');
        await h.click(page.btn_privilege);
        const card=await embeddedCard(file,name);
        if (await claimCard(card,'button_mouth',key,claimable)) claimed.push(key);
        await closeCard(card,'btn_close');
      } catch (e) {
        if (e.status==='uncertain') throw e;
        failed.push({key,reason:String(e.message || e)});
      }
    }
    return {claimed,skipped,failed};
  }

  // ── 固定玩法：五行狱 ──
  function fiveTimes() {
    const total=Number(base.roleHelper.getFiveDungeonChallengeTimes())||0;
    const used=Number(g.ROLE.stage.fivePrison.battleCnt)||0;
    return {total,used,left:Math.max(0,total-used)};
  }
  async function dungeonPage() {
    const screen=await h.open(cfg().DungeonStageUI);
    await h.wait(()=>Array.isArray(screen.curLevelStageList) && screen.curLevelStageList.length && screen.maxCanChallengeStageId>0,'五行狱关卡列表未就绪');
    return screen;
  }
  // 可快速挑战的新关卡：交给游戏自己的列表项判定（btn_skip 显示），再补上等级条件与攻击门槛。
  // 攻击不到 skipAtk 时确认页会直接开战，所以不达标一律不点。
  async function quickTarget(screen) {
    const {configs,roleHelper}=base;
    const LevelItem=await h.uiClass('dungeon-stage-level-item.ts','DungeonStageLevelItem');
    const atk=Number(g.ROLE.hero && g.ROLE.hero.attribute && g.ROLE.hero.attribute.attributes.get(1))||0;
    const maxIndex=screen.curLevelStageList.findIndex(s=>Number(s.id)===Number(screen.maxCanChallengeStageId));
    for (let index=maxIndex+1;index<screen.curLevelStageList.length;index++) {
      const stage=screen.curLevelStageList[index], point=configs.StagePointCfg.getById(stage.id);
      const node=await h.listNode(screen.view.list_items,index);
      const item=node.getComponent(LevelItem) || node.getComponentInChildren(LevelItem);
      if (!item || !item.btn_skip || item.btn_skip.active!==true) continue;
      const need=Number(point && point.skipAtk)||0;
      if (!(need>0) || atk<need) return {blocked:'攻击 '+atk+' 未达快速挑战门槛 '+need};
      if (point && point.condition && !roleHelper.checkCondition(point.condition)) return {blocked:'关卡 '+stage.id+' 等级条件未满足'};
      return {stage:Number(stage.id),index,node,need:index-maxIndex+1};
    }
    return {};
  }
  async function quickChallenge(screen,target) {
    const {cfg:c,defs:d}=h.configuration();
    const before=fiveTimes().used;
    await h.click(target.node);
    const confirm=await h.wait(()=>h.ui().findOpen(c.DungeonComfireUI),'快速挑战确认页未打开');
    await bound(confirm.view.button_start,'快速挑战开始按钮');
    await h.click(confirm.view.button_start);
    const skip=await h.wait(()=>h.ui().findOpen(c.SkipAtkUI),'快速挑战页未打开');
    if (!active(skip.view.btn_Skip)) throw fail('快速挑战按钮未显示，未开战','rejected');
    await bound(skip.view.btn_Skip,'快速挑战按钮');
    const response=await h.observe([d.BattleService.quickBattle],()=>h.click(skip.view.btn_Skip,{waitCompletion:false}),
      ()=>Number(g.ROLE.stage.fivePrison.passId)===target.stage && fiveTimes().used>before);
    await settleRewards(response);
    h.log('五行狱：快速挑战通过关卡 '+target.stage+'，次数 '+before+'→'+fiveTimes().used);
  }
  // 快速挑战越过的关卡若有一次性奖励，要领完才进下一难度；进阶动画页 DungeonUpUI 会自己关闭。
  async function claimOnceRewards(screen) {
    const {cfg:c,defs:d}=h.configuration();
    const LevelItem=await h.uiClass('dungeon-stage-level-item.ts','DungeonStageLevelItem');
    for (let round=0;round<8;round++) {
      let found=null;
      for (let index=0;index<screen.curLevelStageList.length && !found;index++) {
        const node=await h.listNode(screen.view.list_items,index);
        const item=node.getComponent(LevelItem) || node.getComponentInChildren(LevelItem);
        // 未通关的首通奖励也显示，点击只会打开 ItemTipsUI。按游戏的关卡序号判断。
        if (!item?.node_reward?.activeInHierarchy || item.btn_skip?.active || !item.stageId) continue;
        const prison=g.ROLE.stage.fivePrison;
        const indexOf=id=>base.roleHelper.getFiveDungeonStageIndex(id);
        const stage=indexOf(item.stageId);
        if (stage>indexOf(prison.recRewardId) && stage<=indexOf(prison.passId)) found=item;
      }
      if (!found) return;
      const before=Number(g.ROLE.stage.fivePrison.recRewardId)||0;
      const response=await h.observe([d.BattleService.getStageOnceReward],()=>h.click(found.node_reward,{waitCompletion:false}),
        ()=>Number(g.ROLE.stage.fivePrison.recRewardId)!==before);
      await settleRewards(response);
      if (c.DungeonUpUI) {
        const until=Date.now()+6000;
        while (Date.now()<until && (h.ui().find(c.DungeonUpUI) || h.ui().findOpen(c.DungeonUpUI))) await sleep(200);
      }
      await h.wait(()=>screen.curLevelStageList.length>0,'五行狱列表刷新未完成');
    }
  }
  async function fivePrisonRun(args) {
    await modules();
    if (fiveTimes().left<=0) return {done:true,message:'五行狱今日次数已用完',left:0};
    const {defs:d}=h.configuration();
    let screen=await dungeonPage(), quick=0, note='';
    // 两次快速挑战正好吃完一天的次数（4+3），所以只在当天还没打过时尝试。
    if (fiveTimes().used===0) {
      for (let round=0;round<2;round++) {
        const target=await quickTarget(screen);
        if (target.blocked) { note=target.blocked; break; }
        if (!target.stage) break;
        if (fiveTimes().left<target.need) { note='剩余次数不够快速挑战'; break; }
        await quickChallenge(screen,target);
        quick++;
        screen=await dungeonPage();
      }
      if (quick) await claimOnceRewards(screen);
    }
    let swept=0;
    for (let i=0;i<20 && fiveTimes().left>0;i++) {
      const pass=Number(g.ROLE.stage.fivePrison.passId)||0;
      if (!pass) return {done:true,message:'五行狱尚未通关任何关卡，未扫荡'};
      screen=await dungeonPage();
      await bound(screen.view.button_clean,'五行狱扫荡按钮');
      const before=fiveTimes().used;
      const response=await h.observe([d.BattleService.sweepStage],()=>h.click(screen.view.button_clean,{waitCompletion:false}),
        ()=>fiveTimes().used>before);
      await settleRewards(response);
      swept++;
    }
    const left=fiveTimes().left;
    const message='五行狱：快速挑战'+quick+'次，扫荡'+swept+'次，剩余'+left+'次'+(note?'（'+note+'）':'');
    h.log(message);
    return {done:left<=0,pending:left>0,delay:left>0?600:null,message,left,quick,swept};
  }

  // ── 固定玩法：黑雾之境 ──
  // 剩余次数 = UIHelper.getChallangeCount()[1]；最高已通关的关卡 = StagePhaseCfg(maxPassWave).level。
  async function blackFogState() {
    await modules();
    const stage=g.ROLE.stage.challengeStage;
    const [total,left]=base.UIHelper.ins.getChallangeCount();
    const passWave=Number(stage.maxPassWave)||0;
    const phase=passWave>0 && base.configs.StagePhaseCfg.getById(passWave);
    const passedStage=Number(phase && phase.level)||0;
    const maxStage=Number(base.roleHelper.getMaxChallengeChallengeStageId())||0;
    return {total:Number(total)||0,left:Number(left)||0,passed_stage:passedStage,max_stage:maxStage,
      can_unlock:maxStage>passedStage,never_passed:passWave<=0};
  }
  async function blackFogRun() {
    const state=await blackFogState();
    if (state.never_passed) return {done:true,message:'黑雾之境尚未通关任何关卡，无法扫荡'};
    if (state.can_unlock) return {done:true,message:'黑雾之境有新关卡可解锁，已跳过扫荡'};
    const {defs:d}=h.configuration();
    let swept=0;
    for (let i=0;i<10;i++) {
      const left=Number(base.UIHelper.ins.getChallangeCount()[1])||0;
      if (left<=0) break;
      const screen=await h.open(cfg().ChallengeStageUI);
      await bound(screen.view.button_clean,'黑雾之境扫荡按钮');
      const before=Number(g.ROLE.stage.challengeStage.battleCnt)||0;
      const response=await h.observe([d.BattleService.sweepStage],()=>h.click(screen.view.button_clean,{waitCompletion:false}),
        ()=>Number(g.ROLE.stage.challengeStage.battleCnt)>before);
      await settleRewards(response);
      swept++;
    }
    const left=Number(base.UIHelper.ins.getChallangeCount()[1])||0;
    h.log('黑雾之境：扫荡 '+swept+' 次，剩余 '+left+' 次');
    return {done:left<=0,pending:left>0,delay:left>0?600:null,message:'黑雾之境扫荡'+swept+'次，剩余'+left+'次',swept,left};
  }

  // ── 固定玩法：阴墟墓葬快速收获 ──
  // 三尸 = MINE，法器 = MAGIC_ARTIFACT_MINE；cost.num 为 0 的是免费次数，其余花黄金。
  async function tombQuick(args) {
    await modules();
    // 三尸、法器各自的黄金收获次数上限。
    const paidLimits=(args && args.paid) || {};
    const reserve=Math.max(0,Number(args && args.gold_reserve)||0);
    const {defs:d}=h.configuration();
    const kinds=[['sanshi','MINE',()=>g.ROLE.mine,d.MineService],['artifact','MAGIC_ARTIFACT_MINE',()=>g.ROLE.artifactMine,d.MagicService]];
    const result={};
    for (const [kind,moduleName,own,service] of kinds) {
      const module=mod(moduleName), paidLimit=Math.max(0,Number(paidLimits[kind])||0);
      const used=()=>(Number(own().quickDigDay)||0)+(Number(own().quickDigVipDay)||0);
      let free=0,paid=0,stop='';
      for (let i=0;i<20;i++) {
        const info=module.getQuickDigInfo();
        if (!(Number(info.left)>0)) { stop='次数已用完'; break; }
        const cost=info.cost||{}, num=Number(cost.num)||0;
        if (num>0) {
          if (paid>=paidLimit) { stop=paidLimit?'黄金次数已用完':'免费次数已用完'; break; }
          if (Number(cost.item)===GOLD && gold()-num<reserve) { stop='黄金低于保留线'; break; }
          if (Number(base.roleHelper.getItemCount(cost.item))<num) { stop='黄金不足'; break; }
        }
        const page=await minePage(kind);
        await bound(page.btn_excavate,'快速收获按钮');
        const before=used();
        const response=await h.observe([service.recDigReward],()=>h.click(page.btn_excavate,{waitCompletion:false}),()=>used()>before);
        await settleRewards(response);
        if (num>0) paid++; else free++;
      }
      result[kind]={free,paid,stop};
      h.log('阴墟墓葬快速收获：'+(kind==='sanshi'?'三尸':'法器')+' 免费'+free+'次，黄金'+paid+'次'+(stop?'（'+stop+'）':''));
    }
    return {done:true,message:'三尸免费'+result.sanshi.free+'次/黄金'+result.sanshi.paid+'次，法器免费'+
      result.artifact.free+'次/黄金'+result.artifact.paid+'次',result};
  }

  // ── 阴司 ──
  // 阴司大厅里的建筑没有按钮，游戏自己按触点命中后调 build.onClick()；这里照做。
  async function legionHall() {
    if (!(g.ROLE.legion && Number(g.ROLE.legion.legionId)>0)) throw fail('未加入阴司','rejected');
    return await h.open(cfg().LegionUI);
  }
  async function legionBuild(hall,type) {
    const build=(hall.view.builds||[]).find(b=>Number(b.build_type)===type);
    if (!build || build.node.activeInHierarchy===false) throw fail('阴司建筑未显示：'+type);
    build.onTouchStart(); build.onTouchEnd();
    await build.onClick();
  }
  async function legionSign() {
    await modules();
    const legion=mod('LEGION');
    if (!legion.canSignIn) return {done:true,message:'今日已签到'};
    const c=cfg(), hall=await legionHall();
    await bound(hall.view.btn_main,'阴司信息按钮');
    await h.click(hall.view.btn_main);
    const screen=await h.waitPage(c.LegionMainUI,'阴司信息页未打开',s=>!!(s.pages && s.pages[0] && s.pages[0].button_signIn));
    const button=screen.pages[0].button_signIn;
    if (!active(button)) throw fail('签到按钮未显示');
    await bound(button,'签到按钮');
    const response=await h.observe([defs().LegionService.signInLegion],()=>h.click(button,{waitCompletion:false}),()=>!legion.canSignIn);
    await settleRewards(response);
    h.log('阴司日常：签到完成');
    return {done:true,message:'阴司签到完成'};
  }
  async function legionSalary() {
    await modules();
    const legion=mod('LEGION'), c=cfg();
    const hall=await legionHall();
    if (!legion.myMemberInfo) throw fail('阴司成员信息未就绪');
    if (!legion.legionData.getJobPower(legion.myMemberInfo.job,'power14') || !legion.checkPaidChangeTime())
      return {pending:true,message:'当前职位或任职时间不满足俸禄条件'};
    // 原生按钮批量领取。按配置检查全部档位，不能把奖励数量当作签到人数。
    const rows=()=>legion.getLegionPaidInfos();
    const initial=rows();
    if (!initial.length) throw fail('俸禄列表为空');
    const result=()=>{
      const remaining=rows().filter(x=>x.state!==2);
      if (!remaining.length) return {done:true,message:'今日各档俸禄已全部领取'};
      const next=remaining.sort((a,b)=>a.cfg.signPeople-b.cfg.signPeople)[0];
      return {pending:true,message:'阴司签到 '+next.progress[0]+'/'+next.cfg.signPeople+'，还有'+remaining.length+'档俸禄，1小时后复查'};
    };
    if (!initial.some(x=>x.state===1)) return result();
    await h.click(await bound(hall.view.btn_main,'阴司信息'));
    const main=await h.waitPage(c.LegionMainUI,'阴司信息页未打开');
    const leader=await h.switchTab(main,1,'阎罗殿');
    await h.click(await bound(leader.btn_reward,'阴司俸禄'));
    const page=await h.waitPage(c.LegionPaidUI,'俸禄列表未加载',s=>s.infos && s.infos.length);
    for (let i=0;i<initial.length;i++) {
      const row=rows().find(x=>x.state===1);
      if (!row) break;
      const target=x=>x.cfg.id===row.cfg.id && x.cfg.signPeople===row.cfg.signPeople;
      const current=()=>rows().find(target);
      const index=page.infos.findIndex(target);
      if (index<0) throw fail('未找到可领取的俸禄档位');
      const node=await h.listNode(page.view.list_paid,index);
      const item=await h.wait(()=>(node.components||[]).find(x=>x.taskInfo && x.btn_cliam && target(x.taskInfo)),
        '俸禄条目未显示');
      const button=await bound(item.btn_cliam,'领取俸禄');
      if (item.taskInfo.state!==1 || current()?.state!==1 || !active(button)) throw fail('俸禄领取状态已变化');
      const response=await h.observe([defs().LegionService.claimSalaryReward],
        ()=>h.click(button,{waitCompletion:false}),()=>current()?.state===2);
      await settleRewards(response);
    }
    await h.home();
    return result();
  }

  async function legionShipping() {
    await modules();
    const ship=mod('LEGION_SHIPPING'), c=cfg();
    if (!ship.isUnlock() || ship.getState()!==1) return {skip:true,message:'货舫未开放或已结算'};
    const times=()=>Number(g.ROLE.legionShipping.times);
    if (times()>0) return {done:true,message:'今日已运送，不重新挑战'};
    const b=await h.battleCfg();
    if (!b.LegionShipBattleUI || !b.BattleConfirm || !b.LegionShipBattleResultUI)
      throw fail('货舫退出界面配置未就绪');
    await h.home();
    await legionBuild(await legionHall(),6);
    const page=await h.waitPage(c.LegionShippingUI,'黄泉货舫未就绪',
      s=>ship.infoGD && active(s.view.button_fight) && s.view.node_red);
    const start=await bound(page.view.button_fight,'开始运送');
    if (times()!==0 || !ship.isRed() || !page.view.node_red.active)
      throw fail('当前不是首次运送，未点击');
    await h.click(start,{waitCompletion:false});
    try {
      const battle=await h.waitPage(b.LegionShipBattleUI,'货舫战斗未加载',
        s=>s.battleWorld && active(s.view.btn_pause) && !h.ui().findOpen(c.PageTurning));
      await h.click(await bound(battle.view.btn_pause,'暂停'));
      const confirm=await h.waitPage(b.BattleConfirm,'退出运送确认框未出现',
        s=>s.view.label_confirm.string==='退出战斗');
      await h.click(await bound(confirm.view.btn_confirm,'退出战斗'),{waitCompletion:false});
      const result=await h.waitPage(b.LegionShipBattleResultUI,'货舫结算未出现',s=>active(s.view.btn_back));
      await h.click(await bound(result.view.btn_back,'返回'),{waitCompletion:false});
      await h.wait(()=>times()>0 && h.ui().findOpen(c.LegionShippingUI),'运送次数或返回状态未确认');
      await h.home();
      return {done:true,message:'已开始运送并退出'};
    } catch (e) {
      throw fail('已点击开始运送，退出未确认：'+e.message,'uncertain');
    }
  }

  async function canteen(tab) {
    const c=cfg(), hall=await legionHall();
    if (tab===3) {
      await bound(hall.view.button_bargain,'砍一刀入口');
      await h.click(hall.view.button_bargain);
    } else await legionBuild(hall,3);
    const screen=await h.waitPage(c.LegionCanteenUI,'阴司店铺未打开',s=>!!(s.view && s.view.btnTabGroup));
    if (screen.curSelectedIndex!==tab) {
      // 页签按钮在容器 start() 里才绑定，刚打开时点击会被丢弃。
      const tabButton=await bound(screen.view.btnTabGroup.children[tab].getComponent(h.configuration().Button),'阴司店铺页签');
      await h.click(tabButton);
      await h.wait(()=>screen.curSelectedIndex===tab,'阴司店铺页签未切换');
    }
    return screen;
  }
  // 阴司通宝：阴司店铺第 2 页（MallConfig shopType 1103）的 2001，看广告类，限 1。
  async function legionFreeShop() {
    await modules();
    const shopId=2001, times=()=>Number(base.shop.getMallBuyTimes(shopId))||0, before=times();
    if (before>=1) return {done:true,message:'阴司通宝今日已领取'};
    if (!adFree()) return {done:true,message:'没有终身卡，阴司通宝要看广告，跳过'};
    const screen=await canteen(1);
    const Popui=await h.uiClass('popui_shop_item.ts','PopuiShopItem');
    const item=await h.wait(()=>screen.view.list_shop.node.getComponentsInChildren(Popui).find(c=>Number(c.id)===shopId),'阴司通宝未渲染');
    if (!active(item.btn_rv)) return {done:true,message:'阴司通宝按钮未显示'};
    await bound(item.btn_rv,'阴司通宝按钮');
    const response=await h.observe([defs().MallService.buy],()=>h.click(item.btn_rv,{waitCompletion:false}),()=>times()>before);
    await settleRewards(response);
    h.log('阴司日常：阴司通宝已领取');
    return {done:true,message:'阴司通宝已领取'};
  }
  // 砍一刀：状态读游戏自己维护的 groupBuying（进游戏时拉过，之后靠服务器推送同步），插件不主动刷新；
  // 缓存没有或已过刷新时间时，打开砍一刀页，由页面自己加载。动作走砍一刀页的 btnAction（同一个按钮先砍后买）。
  async function bargainModel() {
    const model=mod('LEGION').groupBuying;
    if (!model) throw fail('砍一刀模块未就绪');
    const stale=()=>!model.state || Number(model.state.resetAt)<=serverNow();
    if (stale() && model.canShow && model.isOpen) {
      await canteen(3);
      await h.wait(()=>!stale(),'砍一刀页面数据未加载');
    }
    return model;
  }
  async function legionBargainState() {
    await modules();
    const model=await bargainModel(), state=model.state;
    if (!model.canShow || !model.isOpen) return {unavailable:true,reason:'砍一刀未开放'};
    if (!state) return {unavailable:false,ready:false,reason:'砍价商品数据未就绪'};
    return {ready:true,goods_id:state.goodsId,price:Number(state.price),original_price:Number(state.originalPrice),
      bargained:!!state.bargained,purchased:!!state.purchased,join_count:Array.isArray(state.records)?state.records.length:0,
      changed_legion_today:!!state.changedLegionToday,reset_at:Number(state.resetAt)/1000,
      unavailable:!!state.changedLegionToday};
  }
  async function legionBargainAct(args) {
    await modules();
    const buy=!!(args && args.buy), reserve=Math.max(0,Number(args && args.gold_reserve)||0);
    const model=await bargainModel(), state=model.state;
    if (!state) throw fail('砍一刀状态未就绪');
    if (state.purchased) return {done:true,message:'今日已购买'};
    if (state.changedLegionToday) return {done:true,message:'今天换过阴司，不能操作'};
    if (Number(state.resetAt)<=serverNow()) throw fail('砍价商品已到刷新时间','rejected');
    // 同一个按钮在已砍后就是"购买"：只想砍时绝不点，避免误买。
    if (!buy && state.bargained) return {done:true,message:'今日已砍过'};
    if (buy && !state.bargained) throw fail('尚未砍价，不能购买','rejected');
    if (buy) {
      const expect=Number(args && args.expect_price);
      if (Number.isFinite(expect) && Number(state.price)>expect) throw fail('售价已变为 '+state.price+'，高于预期 '+expect,'rejected');
      if (Number(state.price)>0 && gold()-Number(state.price)<reserve) throw fail('黄金低于保留线，未购买','rejected');
    }
    const current=h.ui().findOpen(cfg().LegionCanteenUI);
    const screen=current?.curSelectedIndex===3 ? current : await canteen(3);
    const page=await h.wait(()=>{
      const p=screen.pages && screen.pages[3];
      return p && p.view && p.data && p.dataOwner===model.owner ? p : null;
    },'砍一刀页面数据未就绪');
    const label=String(page.view.lbAction && page.view.lbAction.string || '');
    if (label!==(buy?'我要购买':'砍一刀')) throw fail('砍一刀按钮状态为「'+label+'」，未点击','rejected');
    await bound(page.view.btnAction,'砍一刀按钮');
    const {defs:d}=h.configuration();
    const legion=()=>g.ROLE.legion;
    const goldBefore=gold(), price=Number(state.price);
    const response=await h.observe([buy?d.LegionService.groupBuyingBuy:d.LegionService.groupBuyingBargaining],
      ()=>h.click(page.view.btnAction,{waitCompletion:false}),
      ()=>buy ? Number(legion().groupBuyingBuyNum)>0 : Number(legion().groupBuyingBargainNum)>0);
    await settleRewards(response);
    if (buy) {
      h.log('阴司日常：砍一刀已按 '+price+' 购买（黄金 '+goldBefore+'→'+gold()+'）');
      return {done:true,bought:true,price};
    }
    const after=model.state;
    h.log('阴司日常：已砍一刀，当前售价 '+(after?after.price:'?'));
    return {done:true,bargained:true,price:after?Number(after.price):null};
  }
  // ── 阴司日常：鬼门关 ──
  // 只在备战阶段处理：选我方强化等级最高的塔入驻（满员退到次高），再只用铜钱次数强化自己的塔。
  // 不主动拉数据：阶段读打开阴司大厅时游戏自己拉的鬼门关预览；战场数据由点鬼门关建筑时游戏自己拉。
  async function ghostGateRun() {
    await modules();
    const battle=mod('LEGIONBATTLE'), {cfg:c,defs:d}=h.configuration();
    const S=d.EActivityStateType;
    const bj=new Date(serverNow()+8*3600*1000), minutes=bj.getUTCHours()*60+bj.getUTCMinutes();
    if (minutes<600) return {message:'10:00 前不入驻',delay:(600-minutes)*60};
    const previous=battle.legionWarPreview;
    const reopening=!h.ui().findOpen(c.LegionUI);
    await legionHall();
    // 新开大厅会异步替换预览对象，不能用上轮结算状态结束今天的任务。
    const preview=await h.wait(()=>{
      const value=battle.legionWarPreview;
      return value && (!reopening || value!==previous || value.state===S.prepare) && value;
    },'鬼门关预览未刷新');
    const stage=Number(preview.state);
    if (stage===S.start || stage===S.reward) return {skip:true,message:'鬼门关已结束备战'};
    // 大厅打开时预览异步刷新，旧的空状态不能记作全天完成。
    if (stage!==S.prepare) return {message:'鬼门关未进入备战，稍后复查',delay:3600};
    const conditionTip=()=>c.LegionConditionTipUI && h.ui().findOpen(c.LegionConditionTipUI);
    // 点鬼门关建筑：游戏自己拉战场数据再打开鬼门关页；未满足条件时游戏弹条件提示。
    const openBattle=async()=>{
      const existing=h.ui().findOpen(c.LegionBattleUI);
      if (existing) return existing;
      const hall=await legionHall();
      await legionBuild(hall,2);
      await h.wait(()=>h.ui().findOpen(c.LegionBattleUI) || conditionTip(),'鬼门关页面未打开');
      if (conditionTip()) { await closePage(c.LegionConditionTipUI); return null; }
      return await h.waitPage(c.LegionBattleUI,'鬼门关页面未打开',s=>!!(s.view && s.view.tower));
    };
    if (!await openBattle()) return {message:'鬼门关未满足参与条件，稍后复查',delay:1800};
    if (battle.isBye?.()) return {skip:true,message:'鬼门关本轮轮空'};
    await h.wait(()=>battle.getLegionWarDataSync(),'鬼门关战场数据未加载');
    const towers=()=>[1,2,3].map(id=>({id,data:battle.getTowerDataByIdSync(id,true)})).filter(t=>t.data);
    const capacity=Number((battle.getLegionWarCfg()||{}).towerMember)||0;
    const openTower=async id=>{
      const screen=await openBattle();
      if (!screen) throw fail('鬼门关页面未打开');
      await bound(screen.view.tower[id-1],'鬼门关分路');
      await h.click(screen.view.tower[id-1]);
      return await h.waitPage(c.LegionBattleEditUI,'分路详情未打开',
        page=>page.view && page.view.btnJoin && Number(page._towerId)===id && page.isMyTower);
    };
    let mine=Number(battle.getMyTowerId())||0;
    if (!mine) {
      const sorted=towers().sort((a,b)=>(Number(b.data.level)||0)-(Number(a.data.level)||0));
      if (!sorted.length) throw fail('鬼门关塔数据为空');
      const target=sorted.find(t=>!capacity || !t.data.members || Number(t.data.members.size)<capacity);
      if (!target) return {message:'所有分路都满员，等待空位',delay:1800};
      const edit=await openTower(target.id);
      if (battle.getLegionWarState()!==S.prepare || battle.getMyTowerId())
        return {message:'鬼门关备战状态或分路已变化，稍后复查',delay:900};
      if (!active(edit.view.btnJoin) || edit.view.btnJoin.interactable===false) return {message:'分路'+target.id+'暂不可入驻',delay:1800};
      await bound(edit.view.btnJoin,'入驻按钮');
      await h.observe([d.LegionWarService.joinTower],()=>h.click(edit.view.btnJoin,{waitCompletion:false}),()=>true);
      // 入驻成功后游戏自己会重新拉战场数据，等它同步即可。
      try { await h.wait(()=>Number(battle.getMyTowerId())===target.id,'入驻后分路未同步'); }
      catch (e) { throw fail('入驻后未确认所在分路','uncertain'); }
      mine=target.id;
      h.log('阴司日常：入驻分路 '+target.id+'（强化等级 '+target.data.level+'）');
      await closePage(c.LegionBattleEditUI);
    }
    // 强化按钮在铜钱次数用完后会自动改用黄金，所以每次点之前都确认还有铜钱次数。
    let upgrades=0, stop='';
    for (let i=0;i<10;i++) {
      const options=battle.getTowerUpgradeOptions(), copper=options && options.gold;
      if (!copper || !(Number(copper.remaining)>0)) { stop='铜钱次数已用完'; break; }
      if (battle.isTowerMaxLevel(mine)) { stop='已满级'; break; }
      if (Number(base.roleHelper.getItemCount(10003))<Number(copper.cost)) { stop='铜钱不足'; break; }
      const edit=h.ui().findOpen(c.LegionBattleEditUI) || await openTower(mine);
      if (edit._towerId!==undefined && Number(edit._towerId)!==mine) { await closePage(c.LegionBattleEditUI); continue; }
      if (edit.useDiamond!==false) { stop='强化将花费黄金'; break; }
      await bound(edit.view.btnUp,'强化按钮');
      const before=Number(g.ROLE.legionWar && g.ROLE.legionWar.bonusNumDay)||0;
      const response=await h.observe([d.LegionWarService.bonusTower],()=>h.click(edit.view.btnUp,{waitCompletion:false}),
        ()=>(Number(g.ROLE.legionWar && g.ROLE.legionWar.bonusNumDay)||0)>before);
      await settleRewards(response);
      upgrades++;
    }
    await closePage(c.LegionBattleEditUI);
    h.log('阴司日常：鬼门关分路 '+mine+'，铜钱强化 '+upgrades+' 次'+(stop?'（'+stop+'）':''));
    return {done:true,message:'鬼门关分路'+mine+'，铜钱强化'+upgrades+'次'+(stop?'（'+stop+'）':''),tower:mine,upgrades};
  }

  // ── 巅峰斗法 ──
  // 阶段 ECrossArenaStage：0 准备 1 报名 2 分组 3 正赛 4 结算 5 结束；名单只在正赛页面上有。
  // 查赛程只需要入口，名单和操作才进入正赛页，不主动翻页。
  async function crossPage(statusOnly=false) {
    const ca=mod('CROSS_ARENA');
    if (statusOnly) {
      if (!h.ui().findOpen(cfg().CrossArenaUI) && !h.ui().findOpen(cfg().CrossArenaEntryUI)) {
        const method=await h.open(cfg().GameMethod);
        await h.click(method.view.btn_arena);
        await h.waitPage(cfg().CrossArenaEntryUI,'斗法入口未打开');
      }
      await h.wait(()=>ca._info,'巅峰斗法赛程未就绪');
      return {ca};
    }
    const screen=await h.open(cfg().CrossArenaUI);
    await h.wait(()=>!screen._loading && ca._info,'巅峰斗法页信息加载中');
    if (typeof screen.isBattlePanel==='function' && screen.isBattlePanel())
      await h.wait(()=>!screen._groupLoading && !screen._pageLoading && screen._group && screen._rankMembers &&
        (screen._rankMembers.size>0 || Number(screen._group.total)===0),'巅峰斗法名单加载中');
    return {ca,screen};
  }
  function crossRows(screen) {
    const members=[];
    if (screen._rankMembers && typeof screen._rankMembers.forEach==='function') screen._rankMembers.forEach(m=>members.push(m));
    return members.map(m=>({id:Number(m.id),name:String(m.name||''),legion:String(m.legionName||''),
      legion_id:Number(m.legionId)||0,rank:Number(m.rank)||0,score:Number(m.score)||0,power:Number(m.fightPower)||0}));
  }
  async function crossArenaMembers(args={}) {
    await modules();
    const {ca,screen}=await crossPage(args.status_only), info=ca._info;
    const stageAt={};
    if (info.round && info.round.stageAt && typeof info.round.stageAt.forEach==='function')
      info.round.stageAt.forEach((v,k)=>{stageAt[k]=Math.floor(Number(v)/1000);});
    const out={stage:Number(ca.getCurStage()),signed_up:!!ca.isSignedUp(),pre_signed_up:!!ca.isPreSignedUp(),
      can_sign_up:!!ca.canSignUp(),stage_at:stageAt,ticket:Number(ca.getTicketCount())||0,
      buy_left:Number(ca.getTicketBuyLeft())||0,next_cost:Number(ca.getNextTicketCost())||0,members:[]};
    if (!args.status_only && out.stage===3 && out.signed_up)
      out.members=crossRows(screen).slice(0,Math.min(200,Math.max(1,Number(args.limit)||200)));
    out.total=out.members.length;
    return out;
  }
  async function crossSignUp() {
    await modules();
    const {ca,screen}=await crossPage();
    if (!ca.canSignUp()) return {signed_up:!!ca.isSignedUp(),pre_signed_up:!!ca.isPreSignedUp(),changed:false};
    const current=ca.canSignUpCurrentRound();
    const button=screen.view.btn_signup;
    if (!active(button) || button.interactable===false) throw fail('报名按钮未显示','rejected');
    await h.click(button);
    let ok=true;
    try { await h.wait(()=>ca.isSignedUp() || ca.isPreSignedUp(),'报名结果未同步'); } catch (e) { ok=false; }
    h.log('巅峰斗法：'+(current?'报名':'预报名下一轮')+(ok?'成功':'未确认'));
    return {signed_up:!!ca.isSignedUp(),pre_signed_up:!!ca.isPreSignedUp(),changed:ok};
  }
  // 买券：点页面上的买券按钮，在游戏的购买弹窗里点购买。
  async function crossBuyTicket(screen,ca) {
    const {cfg:c,defs:d}=h.configuration();
    const before=Number(ca.getTicketCount())||0;
    await bound(screen.view.btn_buy_ticket,'买券按钮');
    await h.click(screen.view.btn_buy_ticket);
    const buy=await h.waitPage(c.CommonEnergyBuy,'买券弹窗未打开',s=>!!(s.view && s.view.btn_buy));
    await bound(buy.view.btn_buy,'购买按钮');
    try {
      await h.observe([d.CrossArenaService.buyTicket],()=>h.click(buy.view.btn_buy,{waitCompletion:false}),
        ()=>Number(ca.getTicketCount())>before);
    } finally { await closePage(c.CommonEnergyBuy); }
  }
  function crossMember(screen,id) {
    let found=null;
    if (screen._members && typeof screen._members.forEach==='function')
      screen._members.forEach((comp,key)=>{ if (!found && Number(key)===id) found=comp; });
    return found && found._roleLoaded && found.node && found.node.activeInHierarchy!==false ? found : null;
  }
  async function battleResult(resultCfg) {
    const battleCfg=(await h.battleCfg()).MineBattleUI;
    const started=Date.now();
    while (!h.ui().findOpen(resultCfg)) {
      const screen=battleCfg && h.ui().findOpen(battleCfg);
      const skip=screen && screen.view && screen.view.btn_skip;
      if (skip && skip.node.activeInHierarchy!==false && skip.interactable!==false) await h.click(skip);
      if (Date.now()-started>120000) throw fail('战斗尚未产生正常结算','uncertain');
      await sleep(200);
    }
    const root=h.ui().findOpen(resultCfg), view=h.ui().find(resultCfg);
    if (view && view.waitAfterOpen) await h.bounded(view.waitAfterOpen,'结算页打开未完成');
    const result=view && view.params && view.params[0];
    if (root.closeInteractable===false) await h.wait(()=>root.closeInteractable,'结算页暂不可关闭');
    await h.click(h.closeControl(root,'close'));
    await h.wait(()=>!h.ui().findOpen(resultCfg),'战斗结算页面仍未关闭');
    return {win:!!(result && result.result===1)};
  }
  async function crossArenaRun(args) {
    await modules();
    const excluded=new Set((args&&args.excluded_ids||[]).map(Number));
    const sameLegion=!!(args&&args.skip_same_legion);
    const buyLimit=Math.max(0,Number(args&&args.buy_tickets)||0);
    const reserve=Math.max(0,Number(args&&args.gold_reserve)||0);
    const {cfg:c,defs:d}=h.configuration();
    let {ca,screen}=await crossPage();
    if (Number(ca.getCurStage())!==3) return {done:true,message:'巅峰斗法不在正赛阶段',challenged:[],bought:0};
    if (!ca.isSignedUp()) return {done:true,message:'本轮未报名巅峰斗法',challenged:[],bought:0};
    const me=Number(g.ROLE.id), myLegion=Number(g.ROLE.legion && g.ROLE.legion.legionId)||0;
    const challenged=[]; let bought=0;
    for (let round=0;round<30;round++) {
      if (round) ({ca,screen}=await crossPage());
      // 只在页面已加载的这一屏名单里挑，不为找人另拉名单。
      const targets=crossRows(screen).filter(m=>m.id && m.id!==me && !excluded.has(m.id) &&
        !(sameLegion && myLegion && m.legion_id===myLegion) && !ca.hasChallengedToday(m.id))
        .sort((a,b)=>b.score-a.score);
      if (!targets.length) break;
      const target=targets[0];
      if (Number(ca.getTicketCount())<1) {
        if (bought>=buyLimit || !(Number(ca.getTicketBuyLeft())>0)) break;
        const cost=Number(ca.getNextTicketCost())||0;
        if (cost>0 && gold()-cost<reserve) break;
        await crossBuyTicket(screen,ca);
        bought++;
        h.log('巅峰斗法：买挑战券 1 张（'+cost+' 黄金）');
      }
      h.log('巅峰斗法：挑战 '+target.name+'（'+target.id+'，积分'+target.score+'）');
      // 点场景里的对手角色：走游戏自己的点击回调打开挑战确认页。
      const member=await h.wait(()=>crossMember(screen,target.id),'对手角色尚未显示');
      member.onSceneClk();
      const confirm=await h.wait(()=>h.ui().findOpen(c.CrossArenaChallengeUI),'巅峰斗法确认页未打开');
      await bound(confirm.view.button_challenge,'巅峰斗法挑战按钮');
      const battleCfg=(await h.battleCfg()).MineBattleUI;
      await h.observe([d.CrossArenaService.challenge],()=>h.click(confirm.view.button_challenge,{waitCompletion:false}),
        ()=>!!(battleCfg && h.ui().findOpen(battleCfg)) || !!h.ui().findOpen(c.ArenaBattleResultUI),30000);
      const result=await battleResult(c.ArenaBattleResultUI);
      challenged.push({id:target.id,name:target.name,win:result.win});
      h.log('巅峰斗法：'+target.name+(result.win?' 胜':' 负'));
    }
    // 巅峰斗法页对其他任务算阻挡页，结束前自己回大厅。
    await h.home();
    return {done:true,message:'巅峰斗法挑战'+challenged.length+'次，买券'+bought+'张',challenged,bought};
  }
  // 普通斗法：排行前 N 名（id / 名称 / 阴司），供面板勾选。
  // 打开斗法页点「排行」，只读排行页已加载的名单，不另发排行请求。
  async function arenaRankList(args) {
    await modules();
    const c=cfg();
    const count=Math.max(1,Math.min(50,Number(args&&args.count)||20));
    const arena=await h.open(c.ArenaUI);
    await bound(arena.view.btn_rank,'斗法排行按钮');
    await h.click(arena.view.btn_rank);
    const screen=await h.waitPage(c.CommonRankUI,'斗法排行页未打开',s=>Array.isArray(s.ranks) &&
      (s.ranks.length>0 || !!(s.view && s.view.node_empty && s.view.node_empty.active)));
    const rows=screen.ranks.slice(0,count);
    await closePage(c.CommonRankUI);
    return {rows:rows.map(r=>({rank:Number(r.rank)||0,score:Number(r.score)||0,
      id:Number(r.info && r.info.id || r.roleId)||0,name:String((r.info && r.info.name)||''),
      legion:String((r.info && r.info.legionName)||'')}))};
  }
  const OPS={
    routine_clock:clock,
    market_pool:async()=>{await modules();return stationPool();},
    market_state:marketState,market_buy:marketBuy,market_refresh:marketRefresh,market_lucky:marketLucky,market_week_free:marketWeekFree,
    privilege_state:privilegeState,privilege_claim:privilegeClaim,
    five_prison_run:fivePrisonRun,black_fog_state:blackFogState,black_fog_run:blackFogRun,tomb_quick_run:tombQuick,
    legion_sign:legionSign,legion_salary:legionSalary,legion_shipping:legionShipping,legion_free_shop:legionFreeShop,legion_bargain_state:legionBargainState,legion_bargain_act:legionBargainAct,
    ghost_gate_run:ghostGateRun,cross_arena_members:crossArenaMembers,cross_arena_sign_up:crossSignUp,cross_arena_run:crossArenaRun,
    arena_rank_list:arenaRankList,
  };
  return {async dispatch(op,args) {
    if(op.startsWith('routine_boss_')){
      await modules();
      const factory=g.__e0e1PluginRuntime?.features?.boss_daily;
      if(!factory)throw fail('首领对战脚本未加载');
      if(!g.__e0e1BossDaily || g.__e0e1BossDaily.owner!==h){
        g.__e0e1BossDaily?.stop();
        g.__e0e1BossDaily=factory(g,h,{mod,bound,active,clock,base});
      }
      return g.__e0e1BossDaily.dispatch(op,args);
    }
    if(op.startsWith('routine_pve_')){
      await modules();
      const factory=g.__e0e1PluginRuntime?.features?.pve_daily;
      if(!factory)throw fail('堵门日常脚本未加载');
      if(!g.__e0e1PveDaily || g.__e0e1PveDaily.owner!==h){
        g.__e0e1PveDaily?.stop();
        g.__e0e1PveDaily=factory(g,h,{mod,bound,active,legionHall,legionBuild,closePage,settleRewards});
      }
      return g.__e0e1PveDaily.dispatch(op,args||{});
    }
    if(op.startsWith('routine_gate_')){
      const factory=g.__e0e1PluginRuntime?.features?.gate_drill;
      if(!factory)throw fail('堵门演练脚本未加载');
      if(!g.__e0e1GateDrillRuntime || g.__e0e1GateDrillRuntime.owner!==h){
        g.__e0e1GateDrillRuntime?.stop();
        g.__e0e1GateDrillRuntime=factory(g,h);
      }
      return g.__e0e1GateDrillRuntime.dispatch(op,args);
    }
    if (!Object.prototype.hasOwnProperty.call(OPS,op)) throw fail('未知日常扩展操作：'+op);
    return await OPS[op](args||{});
  }};
}
