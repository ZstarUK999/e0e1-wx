// 仅自身正常UI操作：不拼协议、不改战斗/奖励、不编辑方案或交换培养。
function createEnergyRuntime(g, timing) {
  timing = timing || {};
  const timeoutMs = timing.timeoutMs || 8000;
  const pauseMs = timing.pauseMs || 500;
  // 只读列表超时后再等多久；游戏断线时约30秒会把在途请求全部取消，等到它才能确认请求已结束。
  const listGraceMs = timing.listGraceMs || 30000;
  // 全局设置里的观察延时优先；非法值回退到构造参数。
  function stepDelay() {
    const resident=g.__e0e1PluginRuntime;
    const value=resident && resident.config && resident.config.ui && Number(resident.config.ui.delay_ms);
    return Number.isInteger(value) && value>=0 && value<=5000 ? value : pauseMs;
  }
  const guard = g.__e0e1EnergyGuard || (g.__e0e1EnergyGuard = {busy: false, uncertain: false, pending: false});
  const pause = () => new Promise(resolve => setTimeout(resolve, stepDelay()));
  let cfg, data, roleHelper, shop, cardType, defs, manager, Button, magicTypes, cc;
  const classes = {};
  async function uiClass(module, name) {
    const key=module+':'+name;
    if (!classes[key]) classes[key]=(await g.System.import('chunks:///_virtual/'+module))[name];
    return classes[key];
  }
  const error = (message, status) => Object.assign(new Error(message), {status: status || 'unavailable'});
  async function initialize() {
    if (!g.ROLE || !g.UIManager || !g.System) throw error('游戏未就绪');
    const modules = await Promise.all(['configs.ts','role-helper.ts','shop-helper.ts','define-index.ts','service-manager.ts','button-plus.ts','magic-artifact-types.ts'].map(n=>g.System.import('chunks:///_virtual/'+n)));
    [data] = modules;
    roleHelper = modules[1].roleHelper;
    shop = modules[2].shopHelper;
    cardType = modules[2].cardType;
    defs = modules[3]; manager = modules[4].ServiceManager.ins;
    Button = modules[5].default; magicTypes = modules[6].MagicArtifactPageType;
    cc = await g.System.import('cc');
    cfg = g.CommonUICfgId;
    if (!cfg) cfg = (await g.System.import('chunks:///_virtual/ui-common-cfg.ts')).CommonUICfgId;
  }
  const ui = () => g.UIManager.ins;
  async function wait(predicate, message) {
    const end = Date.now() + timeoutMs;
    while (true) {
      const value = predicate();
      if (value) return value;
      // 观察延时可能大于剩余等待时间；不能因为一次长暂停就判定超时。
      const remaining = end - Date.now();
      if (remaining <= 0) throw Object.assign(error(message, 'uncertain'),{navigation:true});
      await new Promise(resolve => setTimeout(resolve, Math.min(stepDelay(), remaining)));
    }
  }
  // Retry only local UI transitions, never the enclosing claim/purchase/battle.
  async function retryUI(action,ready,message) {
    for(let attempt=1;attempt<=3;attempt++) {
      if(ready())return ready();
      try {await action();return await wait(ready,message);}
      catch(e) {
        if(guard.pending || guard.action_pending || guard.callback_count || guard.uncertain)throw e;
        if(ready())return ready();
        if(attempt===3)throw Object.assign(error(message+'（已尝试3次）','uncertain'),{navigation:true});
        if(g.console?.warn)g.console.warn('[plugin.ui]',message+'，重试 '+(attempt+1)+'/3');
      }
    }
  }
  function background(view) {
    if (view.cfg === cfg.GuideUI && cfg.GuideUI) {
      const root = view.ui && view.ui.view && view.ui.view.node_guideRoot;
      return !!root && root.active === false;
    }
    return ['Debug','MoveDebug','TipsUI','PowerUp','FightPowerUp','TreasureActionSideTipUI'].some(key=>cfg[key] && view.cfg === cfg[key]);
  }
  function normalPages() {
    return ['AttrUp','GameMethod','Hangup','DesireUI','MagicArtifactUI','PetUI','Draw','Setting','MineUI','MineOtherUI','MineOtherMagicArtifactUI','MineListUI','ArenaUI','CommonRankUI','CrossArenaEntryUI','ChatUI','ChatRecruitUI','MainMoreUI']
      .map(key=>cfg[key]).filter(Boolean);
  }
  // 扩展节点会打开的功能页：和 normalPages 一样能正常关闭，任何任务回大厅时都顺手关掉，不判为阻挡。
  const ROUTINE_PAGES=['Shop','PrivilegeListUI','DungeonStageUI','DungeonComfireUI','SkipAtkUI','DungeonUpUI','ChallengeStageUI',
    'WorldBossUI','WorldBossCrossServerUI','NationalFestivalUI','LegionUI','LegionMainUI','LegionPaidUI','LegionShippingUI','LegionCanteenUI','LegionBattleUI','LegionBattleEditUI','LegionConditionTipUI',
    // 堵门玩法日常：结算后游戏会自己回到这些页面（钟馗伏魔页、深渊地图、鬼门关页），返回大厅时要能关掉。
    'LegionBattleStartUI','LegionBattleRewardUI','LegionBattleRankUI','HyakkiUI','HyakkiNewBuffUI',
    'SeasonMainGatherUI','SeasonStageUI','SeasonStagePreviewUI','SeasonStageSweepUI'];
  // 确认类弹窗与巅峰斗法页只在扩展节点操作期间当普通页；其他任务遇到仍按阻挡处理（不打断巅峰会话）。
  const ROUTINE_DIALOGS=['FashionDetail','CommonConfirmTwiceUI','CommonConfirm','PrivilegeRenewConfirm','CrossArenaUI','CrossArenaChallengeUI'];
  // 酆都战场首领进场那一下，战场界面就是当前页；其他任何操作遇到战场界面仍按阻挡处理。
  const THEATER_PAGES=['LegionTheaterSceneUI','LegionTheaterBossUI'];
  let extraPagesActive=false, theaterPagesActive=false;
  function extraPages(){
    return [...ROUTINE_PAGES,...(extraPagesActive ? ROUTINE_DIALOGS : []),...(theaterPagesActive ? THEATER_PAGES : [])].map(key=>cfg[key]).filter(Boolean);
  }
  function blockedViews(allowItemTips=false) {
    const allowed = [cfg.MainUI, ...normalPages(), ...extraPages(), cfg.Congrats, cfg.HeroLevelUp].filter(Boolean);
    if (allowItemTips && cfg.ItemTipsUI) allowed.push(cfg.ItemTipsUI);
    return Object.values(ui().viewParams || {}).filter(v=> (v.showing || v.loading) &&
      (v.ui && (v.ui.battleWorld || v.ui.battleWorldOther) || !background(v) && !allowed.includes(v.cfg)));
  }
  function blockers() {
    const names=blockedViews().map(v=>String(v.cfg && v.cfg.id || v.cfgId || '未知界面'));
    if (!ui().findOpen(cfg.MainUI)) names.push('MainUI未就绪');
    return names;
  }
  function safe() {
    return blockers().length === 0;
  }
  function uiBusy() {
    return Object.values(ui().viewParams || {}).some(v=>v.ui && (v.ui.busy || (v.ui.pages || []).some(p=>p && p.busy)));
  }
  async function click(control, options) {
    options=options || {};
    const unlock=control && control.Button_btn;
    const button=unlock || control;
    const node=button && (button.node || button);
    if (!node || typeof node.emit!=='function' || button.interactable===false || button.enabledInHierarchy===false || node.activeInHierarchy===false)
      throw error('UI按钮不可点击');
    await wait(()=>!button.continuous && button.clickInteractable!==false, 'UI按钮仍在防连点/等待操作');
    if (g.console) g.console.info('[plugin.ui]', '点击UI：'+String(node.name || '已绑定按钮/列表条目'));
    // UI事件仍执行原绑定；只旁观返回的Promise，不直接调用业务方法。
    const original=button.clickCallback;
    let completion=Promise.resolve();
    const observed=typeof original==='function'?function(...args){
      const result=original.apply(this,args);
      if (result && typeof result.then==='function') {
        guard.callback_count=(guard.callback_count||0)+1;
        completion=Promise.resolve(result).finally(()=>{guard.callback_count--;});
      }
      return result;
    }:null;
    if (observed) button.clickCallback=observed;
    try {
      for (const type of [cc.Node.EventType.TOUCH_START,cc.Node.EventType.TOUCH_END]) {
        const event=cc.EventTouch ? new cc.EventTouch([],true,type) : {type};
        event.target=node;
        node.emit(type,event);
      }
    } finally {
      if (observed && button.clickCallback===observed) button.clickCallback=original;
    }
    if (options.waitCompletion===false) {
      completion.catch(e=>{guard.uncertain=true;if(g.console)g.console.error('[plugin.error]',String(e));});
      await pause();
      return;
    }
    await bounded(completion,'UI回调尚未完成');
    await pause();
    await wait(()=>!uiBusy() && button.clickInteractable!==false,'UI页面回调尚未收尾');
  }
  async function openNormalArenaFromEntry(which) {
    const entry=await waitPage(which,'斗法选择页尚未就绪',screen=>!!screen.view.btn_arena);
    const retained=ui().find(which);
    // btn_arena opens ArenaUI; btn_cross is the separate peak arena.
    diagnostic('斗法入口：在斗法选择页点击普通斗法');
    await retryUI(()=>click(entry.view.btn_arena),()=>ui().find(cfg.ArenaUI),'普通斗法页未打开');
    if (retained?.waitAfterClose) await bounded(retained.waitAfterClose,'斗法选择页关闭动画未完成');
    await wait(()=>!ui().find(which),'斗法选择页仍未关闭');
    return await waitPage(cfg.ArenaUI,'普通斗法页尚未就绪');
  }
  async function open(which) {
    if (!safe()) throw error('当前存在战斗或其他阻挡界面');
    const existing=ui().findOpen(which);
    if (existing) return await waitPage(which,'页面尚未就绪');
    const arenaEntry=which===cfg.ArenaUI && cfg.CrossArenaEntryUI;
    if (arenaEntry && ui().find(arenaEntry)) return await openNormalArenaFromEntry(arenaEntry);
    await home();
    const main=ui().findOpen(cfg.MainUI);
    const navigate=async(action,ready,message)=>{
      try {return await retryUI(action,ready,message);}
      catch(e) {e.navigation=true;throw e;}
    };
    let control;
    // 玩法页里的入口：墓藏、斗法、五行狱、黑雾之境；巅峰斗法要先进斗法选择页再点 btn_cross。
    const methodEntries=new Map([[cfg.MineUI,'btn_mine'],[cfg.ArenaUI,'btn_arena'],[cfg.DungeonStageUI,'btn_dungeon'],
      [cfg.ChallengeStageUI,'btn_challenge'],[cfg.CrossArenaUI,'btn_arena']]);
    if (which===cfg.GameMethod) control=main.view.button_method;
    else if (which && methodEntries.has(which)) {
      const method=await navigate(()=>click(main.view.button_method),()=>ui().findOpen(cfg.GameMethod),'玩法页面未打开');
      control=method.view[methodEntries.get(which)];
      if (which===cfg.CrossArenaUI) {
        const entry=await navigate(()=>click(control),()=>ui().findOpen(cfg.CrossArenaEntryUI),'斗法选择页未打开');
        await waitPage(cfg.CrossArenaEntryUI,'斗法选择页尚未就绪',screen=>!!screen.view.btn_cross);
        control=entry.view.btn_cross;
      }
    }
    else if (which===cfg.Shop) control=main.view.button_shop;
    else if (which===cfg.LegionUI) control=main.view.button_legion;
    else if (which===cfg.PetUI) control=main.view.button_pet;
    else if (which===cfg.Draw) control=main.view.button_draw;
    else if (which===cfg.DesireUI) control=main.view.btn_desire;
    else if (which===cfg.Hangup) {
      const Type=await uiClass('main_ui_hang_up_button.ts','main_ui_hang_up_button');
      const component=main.node.getComponentInChildren(Type);
      control=component && component.btn_hang_up;
    } else if (which===cfg.MagicArtifactUI) {
      const attr=await navigate(()=>click(main.view.button_attrUp),()=>ui().findOpen(cfg.AttrUp),'属性页面未打开');
      const Type=await uiClass('attr-attr-up.ts','AttrAttrUp');
      const contents=attr.node ? attr.node.getComponentInChildren(Type) : attr;
      const item=await wait(()=>contents && contents.magicArtifactItem,'法器入口未显示');
      const Unlock=await uiClass('common-unlock-button.ts','default');
      control=(item.getComponent && item.getComponent(Unlock)) || item.getComponentInChildren(Unlock);
    } else throw error('没有核实此页面的UI导航按钮');
    try {
      await retryUI(()=>click(control),()=>ui().find(which) || (arenaEntry && ui().find(arenaEntry)),'UI导航未打开目标页面');
      if (arenaEntry && ui().find(arenaEntry) && !ui().find(which))return await openNormalArenaFromEntry(arenaEntry);
      return await waitPage(which,'页面打开动画未结束');
    } catch(e) {e.navigation=true;throw e;}
  }
  async function switchTab(screen,index,label) {
    try {
      return await retryUI(()=>click(screen.view.btnTabGroup.children[index].getComponent(Button)),
        ()=>screen.curSelectedIndex===index && screen.pages && screen.pages[index],'UI页签未加载');
    } catch(e) {
      if(g.console && typeof g.console.error==='function')g.console.error('[plugin.error]','UI页签诊断 '+JSON.stringify({page:label,index,
        selected:screen.curSelectedIndex,loadedPages:Object.keys(screen.pages || {}).slice(0,20),
        valid:!!screen.node && screen.node.isValid!==false,active:!!screen.node && screen.node.activeInHierarchy}));
      throw e;
    }
  }
  async function listNode(list,index) {
    if (!list || typeof list.getItemByListId!=='function') throw error('UI列表不可用');
    if (!list.getItemByListId(index) && typeof list.scrollTo==='function') list.scrollTo(index,0);
    return await wait(()=>list.getItemByListId(index),'目标UI列表条目未渲染');
  }
  async function bounded(promise, message) {
    let timer;
    try {
      return await Promise.race([promise, new Promise((_,reject)=>{timer=setTimeout(()=>reject(Object.assign(error(message,'uncertain'),{navigation:true})),timeoutMs);})]);
    } finally {clearTimeout(timer);}
  }
  function idleCallbacks() {
    return !guard.pending && !guard.action_pending && !guard.callback_count && !guard.uncertain;
  }
  // PageTurning starts loadingCall from a Spine event, outside the button's Promise.
  // Track that native callback before allowing recovery to dismiss a tomb transition.
  async function trackTombTransitions() {
    if (g.__e0e1TombTransitions) return;
    const {UIPageTurning}=await g.System.import('chunks:///_virtual/ui-page-turning.ts');
    const prototype=UIPageTurning && UIPageTurning.prototype, original=prototype && prototype.onOpen;
    if (typeof original!=='function') throw error('墓藏过场回调入口不可用');
    const states=new WeakMap(), originalClose=prototype.playClose;
    if (typeof originalClose==='function') prototype.playClose=async function(...args) {
      const state=states.get(this);
      if (!state) return await originalClose.apply(this,args);
      if (state.cancelled) return;
      // Native playClose polls finishStart indefinitely. Keep that wait cancellable so recovery
      // does not leave a detached navigation coroutine polling a destroyed cover forever.
      let timer;
      const ready=new Promise(resolve=>{
        const poll=()=>{if(this.finishStart || state.cancelled)resolve();else timer=setTimeout(poll,20);};
        poll();
      });
      try {await Promise.race([ready,state.cancelSignal]);}
      finally {clearTimeout(timer);}
      if (state.cancelled) return;
      return await Promise.race([originalClose.apply(this,args),state.cancelSignal]);
    };
    prototype.onOpen=function(...args) {
      const result=original.apply(this,args);
      if (!guard.tomb_navigation || guard.effect_started) {states.delete(this);return result;}
      const state={active:0,cancelled:false,started:0,completed:0,
        external:typeof this.loadingCall!=='function',target:guard.tomb_target,kind:guard.tomb_kind};
      state.cancelSignal=new Promise(resolve=>{state.cancel=()=>{state.cancelled=true;resolve();};});
      states.set(this,state);
      for (const key of ['loadingCall','finishCall']) {
        const callback=this[key];
        if (typeof callback!=='function') continue;
        this[key]=function(...params) {
          if (state.cancelled) return;
          state.active++;state.started++;
          let result;
          try {result=callback.apply(this,params);}
          catch(e) {state.active--;state.completed++;throw e;}
          if (result && typeof result.then==='function')
            return Promise.resolve(result).finally(()=>{state.active--;state.completed++;});
          state.active--;state.completed++;
          return result;
        };
      }
      return result;
    };
    g.__e0e1TombTransitions={states};
  }
  function recoveryDiagnostics() {
    const states=g.__e0e1TombTransitions && g.__e0e1TombTransitions.states;
    return {pending:!!guard.pending,action_pending:!!guard.action_pending,callbacks:guard.callback_count || 0,
      effect_started:!!guard.effect_started,uncertain:!!guard.uncertain,
      blockers:blockedViews().map(v=>v.cfg && v.cfg.id),
      pages:Object.values(ui().viewParams || {}).map(v=>{
        const screen=v.ui, state=states && screen && states.get(screen);
        return {id:v.cfg && v.cfg.id,loading:!!v.loading,showing:!!v.showing,busy:!!screen?.busy,
          busy_pages:(screen?.pages || []).filter(p=>p && p.busy).length,
          transition:state && {active:state.active,started:state.started,completed:state.completed,
            cancelled:state.cancelled,external:state.external,target:state.target},
          tombs:[screen?.view?.mine_other_sanshi,screen?.view?.mine_other_magic_artifact].filter(Boolean).map(p=>
            ({target:p._targetId,loaded:p._loadedTargetId,help_busy:!!p._helpBusy,active:p.node?.activeInHierarchy}))};
      })};
  }
  function recoveryBlockers() {
    const views=Object.values(ui().viewParams || {}), states=g.__e0e1TombTransitions?.states;
    const isTransition=v=>{
      const state=v.ui && states?.get(v.ui);
      if (!guard.tomb_navigation || v.cfg!==cfg.PageTurning || !state) return false;
      if (!state.external) return true;
      // gotoOtherMine awaits its target UI outside loadingCall. Only its fully loaded target proves
      // that the remaining work is the cover animation, rather than a late navigation to another player.
      const retained=ui().find(cfg.MineOtherUI), root=retained && retained.ui;
      const page=root?.view?.[state.kind==='artifact'?'mine_other_magic_artifact':'mine_other_sanshi'];
      return state.target>0 && retained && retained.valid!==false && !retained.loading &&
        page?._targetId===state.target && page?._loadedTargetId===state.target && page?._helpBusy===false;
    };
    const reasons=[];
    if (!idleCallbacks() || guard.effect_started) reasons.push('未决请求或按钮回调');
    for (const v of blockedViews()) if (!isTransition(v)) reasons.push('阻挡页面：'+String(v.cfg?.id));
    for (const v of views) {
      const screen=v.ui;
      if (!screen) continue;
      const transition=states && states.get(screen);
      if (isTransition(v) && transition.active) reasons.push('墓藏过场回调仍在执行');
      const mine=screen.view && [screen.view.mine_other_sanshi,screen.view.mine_other_magic_artifact].filter(Boolean);
      if (mine?.some(p=>p._helpBusy)) reasons.push('墓藏数据或填土回调仍在加载');
      if (screen.busy || (screen.pages || []).some(p=>p && p.busy)) {
        const loadedTomb=guard.tomb_navigation && v.cfg===cfg.MineOtherUI && mine?.some(p=>
          p._targetId>0 && p._loadedTargetId===p._targetId && p._helpBusy===false);
        if (!loadedTomb) reasons.push('页面忙碌：'+String(v.cfg?.id));
      }
    }
    return reasons;
  }
  function pageInstance(which, ready) {
    const retained=ui().find(which), screen=ui().findOpen(which);
    if (!retained || retained.valid===false || retained.loading || !screen || screen.isValid===false ||
        !screen.view || screen.node && (screen.node.isValid===false || screen.node.activeInHierarchy===false) ||
        screen.state===3 || screen.state===4 || retained.ui && retained.ui!==screen) return null;
    return (!ready || ready(screen)) ? screen : null;
  }
  // A missed animation completion signal does not imply that the actual page is unusable.
  async function waitPage(which, message, ready) {
    try {
      const retained=ui().find(which);
      if (retained && retained.waitAfterOpen) await bounded(retained.waitAfterOpen,message);
      return await wait(()=>pageInstance(which,ready),message);
    } catch(e) {
      const current=pageInstance(which,ready);
      if (current && idleCallbacks()) {
        log(message+'；实际页面 '+String(which.id)+' 及控件已核实就绪，继续执行');
        return current;
      }
      log(message+'；页面核验未通过：'+JSON.stringify({expected:which.id,
        pages:Object.values(ui().viewParams || {}).map(v=>({id:v.cfg && v.cfg.id,loading:!!v.loading,
          showing:!!v.showing,state:v.ui && v.ui.state})),pending:!!guard.pending,
        action_pending:!!guard.action_pending,callbacks:guard.callback_count || 0}));
      e.navigation=true;
      throw e;
    }
  }
  // Only ordinary pages are eligible; native closeUI retains onClose/onAfterClose cleanup.
  async function recoverHome() {
    const verify=()=>{
      const reasons=recoveryBlockers();
      if (reasons.length) {
        const details=JSON.stringify(recoveryDiagnostics());
        log('恢复大厅被阻止：'+reasons.join('、')+'；'+details);
        throw error(reasons.join('、')+'；恢复诊断='+details,'uncertain');
      }
    };
    verify();
    const hall=ui().find(cfg.MainUI), main=hall && hall.ui;
    // Full-screen pages may temporarily hide the existing hall node. It must become visible after cleanup.
    if (!hall || hall.valid===false || hall.loading || !main || main.isValid===false || !main.view ||
        main.node && main.node.isValid===false || main.state===3 || main.state===4)
      throw error('大厅实例尚未就绪，不能恢复大厅','uncertain');
    const pages=[...normalPages(),...extraPages()];
    const rewardPending=()=>[cfg.Congrats,cfg.HeroLevelUp].filter(Boolean).some(which=>ui().find(which));
    for (let round=0;round<32;round++) {
      verify();
      if (rewardPending()) throw error('奖励或升级页面尚未确认','uncertain');
      const views=Object.values(ui().viewParams || {});
      const transitions=guard.tomb_navigation ? views.filter(v=>v.cfg===cfg.PageTurning &&
        v.ui && g.__e0e1TombTransitions?.states.has(v.ui)) : [];
      // Cancel deferred native callbacks before closing the cover; never close an active callback.
      const stack=transitions.length ? transitions : views.filter(v=>pages.includes(v.cfg));
      if (!stack.length) {
        await new Promise(resolve=>setTimeout(resolve,100));
        if (Object.values(ui().viewParams || {}).some(v=>pages.includes(v.cfg))) continue;
        if (pageInstance(cfg.MainUI) && safe() && idleCallbacks() && !uiBusy() && !rewardPending()) {
          log('页面导航异常，已核实返回大厅；本轮任务延后');
          return;
        }
        throw error('恢复后大厅状态尚未确认','uncertain');
      }
      const retained=stack[stack.length-1], screen=retained.ui;
      if (!screen || screen.isValid===false || !screen.view || typeof ui().closeUI!=='function')
        throw error('页面实例或原生关闭接口不可用，未强制销毁','uncertain');
      const transition=g.__e0e1TombTransitions?.states.get(screen);
      if (transition) {
        transition.cancel();
        log('墓藏过场回调已收尾，取消延迟回调并关闭残留过场');
      }
      screen.isPlayCloseEffect=false;
      await bounded(ui().closeUI(retained),'原生关闭页面尚未完成');
      if (Object.values(ui().viewParams || {}).includes(retained))
        throw error('原生关闭后页面仍残留','uncertain');
    }
    throw error('恢复大厅的页面跳转次数异常','uncertain');
  }
  async function dismissRewards(expectedItems) {
    let view = ui().find(cfg.Congrats);
    if (expectedItems || view) {
      const started=Date.now();
      let reward, stage='等待弹窗加载', button;
      const closed=()=>ui().findOpen(cfg.Congrats)!==reward;
      const state=()=>JSON.stringify({elapsed_ms:Date.now()-started,
        showing:!!ui().findOpen(cfg.Congrats), finishAni:reward?.finishAni ?? null,
        canJump:reward?.canJump ?? null, showTime:reward?.showTime ?? null,
        closeTips:reward?.view?.node_closeTips?.active ?? null,
        button:button ? {node:button.node?.name, active:button.node?.activeInHierarchy,
          enabled:button.enabledInHierarchy, interactable:button.interactable,
          clickInteractable:button.clickInteractable, continuous:button.continuous} : null});
      const trace=message=>diagnostic('奖励弹窗 Congrats：'+message+' '+state());
      try {
        trace(stage);
        if (!view) view=await wait(()=>ui().find(cfg.Congrats),'奖励界面未完成加载');
        stage='等待弹窗打开';
        if (view.waitAfterOpen) await bounded(view.waitAfterOpen,'奖励界面未正常打开');
        reward=await wait(()=>ui().findOpen(cfg.Congrats),'奖励实例未加载');
        stage='等待允许跳过或动画完成';
        trace(stage);
        await wait(()=>closed() || reward.finishAni===true || reward.canJump===true,'奖励动画尚不可跳过，也未完成');
        if (!closed() && reward.finishAni!==true) {
          stage='点击跳过';
          button=closeControl(reward,'closeSelf');
          trace(stage);
          await click(button,{waitCompletion:false});
          trace('跳过点击已发送');
          stage='等待跳过后动画完成';
          await wait(()=>closed() || reward.finishAni===true,'跳过后奖励动画仍未完成');
        }
        if (!closed()) {
          stage='点击关闭';
          button=closeControl(reward,'closeSelf');
          trace(stage);
          await click(button,{waitCompletion:false});
          stage='等待弹窗消失';
          await wait(closed,'关闭点击后奖励弹窗仍显示');
        }
        stage='等待关窗收尾';
        if (view.waitAfterClose) await bounded(view.waitAfterClose,'奖励关闭动画未完成');
        await pause();
        if (ui().find(cfg.Congrats)) throw error('仍存在奖励弹窗，请核对页面');
        trace('已关闭');
      } catch (e) {
        trace(stage+'失败：'+String(e.message || e));
        throw error('奖励弹窗关闭失败（'+stage+'）：'+String(e.message || e),'uncertain');
      }
    }
    await dismissLevelUp();
  }
  // 扫荡/领奖升级后，游戏在奖励弹窗关闭动画结束时按 UIHelper.popLevel 弹出 HeroLevelUp；
  // 这里等它出现，再点它自己绑定的关闭按钮，不直接销毁页面。
  async function levelUpFlag() {
    try {
      const {UIHelper}=await g.System.import('chunks:///_virtual/ui-helper.ts');
      const helper=UIHelper && ui().root && ui().root.getComponent && ui().root.getComponent(UIHelper);
      return !!(helper && helper.popLevel);
    } catch (e) { return false; }
  }
  async function dismissLevelUp() {
    if (!cfg.HeroLevelUp) return;
    if (!ui().find(cfg.HeroLevelUp) && !(await levelUpFlag())) return;
    let stage='等待升级界面加载', screen=null;
    const trace=message=>diagnostic('升级弹窗 HeroLevelUp：'+message+' '+JSON.stringify({level:g.ROLE && g.ROLE.level,
      energy:g.ROLE && g.ROLE.energy && g.ROLE.energy.energyValue, showing:!!ui().findOpen(cfg.HeroLevelUp)}));
    try {
      trace(stage);
      const view=await wait(()=>ui().find(cfg.HeroLevelUp),'升级界面未加载');
      stage='等待升级界面打开';
      if (view.waitAfterOpen) await bounded(view.waitAfterOpen,'升级界面未正常打开');
      screen=await wait(()=>ui().findOpen(cfg.HeroLevelUp),'升级实例未加载');
      stage='点击关闭';
      log('升级弹窗：角色升到 '+String(g.ROLE && g.ROLE.level)+' 级，点击关闭');
      await click(closeControl(screen,'close'),{waitCompletion:false});
      stage='等待升级界面消失';
      await wait(()=>ui().findOpen(cfg.HeroLevelUp)!==screen,'关闭点击后升级界面仍显示');
      if (view.waitAfterClose) await bounded(view.waitAfterClose,'升级界面关闭动画未完成');
      await pause();
      if (ui().find(cfg.HeroLevelUp)) throw error('仍存在升级弹窗，请核对页面');
      trace('已关闭');
    } catch (e) {
      const buttons=screen && screen.node && screen.node.getComponentsInChildren && cc ?
        screen.node.getComponentsInChildren(cc.Button).map(b=>({node:b.node && b.node.name,active:b.node && b.node.activeInHierarchy,
          close:b.clickCallback===screen.close,events:(b.clickEvents || []).map(x=>x.handler)})) : null;
      trace(stage+'失败：'+String(e.message || e)+' 按钮='+JSON.stringify(buttons));
      throw error('升级弹窗关闭失败（'+stage+'）：'+String(e.message || e),'uncertain');
    }
  }
  function closeControl(screen,handler) {
    const view=screen.view || {};
    if (view.btn_close || view.button_close || view.btn_Close) return view.btn_close || view.button_close || view.btn_Close;
    // 特权列表本身没有关闭按钮：关闭键在嵌入的卡页上，点它会连同列表一起关闭。
    const embedded=view.privilege_node && view.privilege_node.children && view.privilege_node.children[0];
    if (embedded) {
      const card=(embedded.components || []).find(c=>c && c.view && (c.view.button_close || c.view.btn_close));
      if (card) return card.view.button_close || card.view.btn_close;
    }
    const buttons=screen.node && screen.node.getComponentsInChildren ? screen.node.getComponentsInChildren(cc.Button) : [];
    const match=buttons.find(b=>b.clickCallback===screen[handler || 'close'] || (b.clickEvents || []).some(e=>e.handler===handler));
    if (!match) throw error('未找到页面已绑定的UI关闭按钮');
    return match;
  }
  async function home() {
    // 先查完整页面栈，不能关闭普通页后才发现正在战斗/引导/过渡。
    const blocked=blockedViews(true);
    if (blocked.length) throw error('无法返回主界面：'+blocked.map(v=>v.cfg && v.cfg.id || '未知界面').join(', '));
    // 物品详情没有关闭按钮，使用游戏页面自身的关闭流程。只在返回时允许处理。
    const tips=()=>Object.values(ui().viewParams || {}).filter(v=>cfg.ItemTipsUI && v.cfg===cfg.ItemTipsUI && (v.showing || v.loading));
    for (let round=0;tips().length;round++) {
      const view=tips().pop();
      if (round>=8 || blockedViews(true).length || !idleCallbacks() || !view.showing ||
          view.loading || typeof view.ui?.close!=='function') throw error('物品详情暂时无法关闭');
      await bounded(view.ui.close(),'物品详情关闭超时');
      await wait(()=>!tips().some(v=>v.ui===view.ui),'物品详情仍在显示');
      if (view.waitAfterClose) await bounded(view.waitAfterClose,'物品详情关闭动画未完成');
    }
    if (blockedViews().length) throw error('关闭物品详情后出现阻挡页面');
    await dismissRewards();
    if (!ui().findOpen(cfg.MainUI)) {
      const main=ui().find(cfg.MainUI);
      if (main) await waitPage(cfg.MainUI,'主界面仍在加载');
      else throw error('主界面尚未加载，不能绕过UI直接创建页面');
    }
    // 关闭回调可能另开玩法/墓藏页：每次关闭后重新读取页面栈。
    const pages=[...normalPages(),...extraPages()];
    const pending=()=>Object.values(ui().viewParams || {}).filter(v=>pages.includes(v.cfg) && (v.showing || v.loading));
    for (let round=0;round<32;round++) {
      if (blockedViews().length) throw error('返回过程中出现战斗或阻挡页面，停止返回主界面');
      let views=pending();
      if (!views.length) {
        // 给关闭回调打开后继页面的异步生命周期留出一个稳定窗口。
        await new Promise(resolve=>setTimeout(resolve,100));
        views=pending();
        if (!views.length) {
          if (!safe()) throw error('返回后主界面仍被阻挡：'+blockers().join(', '));
          return true;
        }
      }
      const view=views[views.length-1];
      const screen=await waitPage(view.cfg,'功能页面未完成加载');
      const retained=ui().find(view.cfg) || view;
      if (!screen) throw error('界面实例尚未加载');
      if (screen.battleWorld || screen.battleWorldOther || blockedViews().length)
        throw error('页面加载后出现战斗或阻挡状态，停止返回主界面');
      await retryUI(async()=>{
        if(blockedViews().length)throw error('返回过程中出现阻挡页面');
        const current=ui().findOpen(view.cfg);
        if(current)await click(closeControl(current,'close'));
      },()=>!ui().findOpen(view.cfg),'界面关闭未完成');
      if (retained.waitAfterClose) await bounded(retained.waitAfterClose,'界面关闭动画未完成');
    }
    throw error('返回主界面的页面跳转次数异常，停止继续关闭');
  }

  function serialize(value) {
    if (value instanceof Map || Object.prototype.toString.call(value)==='[object Map]')
      return Array.from(value.entries()).sort((a,b)=>String(a[0]).localeCompare(String(b[0]))).map(([k,v])=>[k,serialize(v)]);
    if (Array.isArray(value)) return value.map(serialize);
    if (value && typeof value==='object') return Object.fromEntries(Object.keys(value).sort().map(k=>[k,serialize(value[k])]));
    return value;
  }
  function capture() {
    const r = g.ROLE;
    const formation = r.pet.formation;
    const slots = formation.plan.get(formation.planOnUsed);
    return {role_id:r.id, selection:{sanshi:r.desire.planOnUsed, artifact:r.magic.onUseMagic, plan:r.magic.onUsePlan, eye:r.pet.fightId},
      formation:formation.planOnUsed, slots:[r.pet.fightId,...[1,2,3].map(i=>slots && slots.get(i) || 0)],
      contents:{sanshi:serialize(r.desire.plan), magic:serialize(r.magic.plan), pets:Array.from(r.pet.bag.entries()).map(([id,p])=>[id,serialize({level:p.level,quality:p.quality,skillLevel:p.skillLevel})]).sort((a,b)=>a[0]-b[0])}};
  }
  function gold() {
    const attributes = g.ROLE.hero && g.ROLE.hero.attribute && g.ROLE.hero.attribute.attributes;
    if (!attributes || typeof attributes.get !== 'function') throw error('未找到自身贪财属性');
    const value = attributes.get(data.BattleAttributeKey.GOLD_UP);
    if (!Number.isFinite(value)) throw error('自身贪财尚未同步');
    return value;
  }
  async function desireScreen() {
    const screen = await open(cfg.DesireUI);
    const page=await switchTab(screen,0,'三尸');
    const Type=await uiClass('ui-desire-switch-btn.ts','UIDesireSwitchBtn');
    const buttons=await wait(()=>{const items=page.switch_btns.getComponentsInChildren(Type);return items.length?items:null;},'三尸方案按钮未加载');
    return {screen,page,buttons};
  }
  async function magicScreen(pageType) {
    const screen = await open(cfg.MagicArtifactUI);
    if (!screen.module.isUnlock) throw error('法器未解锁');
    const m = screen.module;
    if ((m._pendingTemperEntryLocks && m._pendingTemperEntryLocks.size) || (m._temperEntryLockSyncs && m._temperEntryLockSyncs.size))
      throw error('法器有未保存操作，不能自动切方案');
    const page=await switchTab(screen,pageType,'法器');
    return {screen, page, module:m};
  }
  async function petScreen() {
    const screen=await open(cfg.PetUI);
    await wait(()=>Array.isArray(screen.petList) && screen.petList.length,'鬼仆UI列表未就绪');
    return screen;
  }
  function displayedPetName(pet) {
    const config=pet.skin>0 && data.PetSkinCfg ? data.PetSkinCfg.getById(pet.skin) : data.PetCfg.getById(pet.cfgId);
    return String(config && config.name || '').trim();
  }
  async function catalog(name) {
    // 先打开鬼仆页面核对UI实际显示名，不在法器页面才搜索原始背包。
    const pets=await petScreen();
    const twins=pets.petList.filter(p=>displayedPetName(p)===String(name).trim());
    if (!twins.length) {
      const message='鬼仆UI未找到“'+name+'”；当前显示名：'+pets.petList.map(displayedPetName).join(', ');
      await home();
      throw error(message);
    }
    // 同名个体随机取一个上阵，只影响本次选择，恢复仍按原阵眼ID。
    const chosen=twins[Math.floor(Math.random()*twins.length)];
    if (g.console) g.console.info('[plugin.ui]','阵眼“'+name+'”同名个体'+twins.map(p=>p.id).join(', ')+'，本次随机选中 '+chosen.id);
    await home();
    const d = await desireScreen();
    const sanshi = d.buttons.map((b,i)=>!b.isLock && g.ROLE.desire.plan.has(i)?i:null).filter(i=>i!==null);
    const m = (await magicScreen(magicTypes.Artifact)).module;
    const artifacts = m.getArtifactConfigs().filter(c=>m.isArtifactOpen(c.id) && m.isArtifactActivated(c.id)).map(c=>c.id);
    const plans = Array.from(g.ROLE.magic.plan.keys()).filter(id=>m.isTemperPlanUnlocked(id));
    const magic = artifacts.flatMap(artifact=>plans.map(plan=>({artifact,plan})));
    const original = g.ROLE;
    if (!original.pet.fightId || !original.pet.bag.has(original.pet.fightId) ||
        !original.pet.formation.planOnUsed || !sanshi.includes(original.desire.planOnUsed) ||
        !artifacts.includes(original.magic.onUseMagic) || !plans.includes(original.magic.onUsePlan)) {
      await home();
      throw error('原阵眼、法器或方案无法通过现有正常UI恢复，未改变装备');
    }
    await home();
    return {sanshi,magic,eye:chosen.id};
  }
  // 读墓藏列表不改动任何数据，超时后可以安全重试；其他请求都按可能已执行处理。
  const listQuery=fn=>!!fn && (fn===defs.MineService?.getNeighbors || fn===defs.MagicService?.getNeighbors);
  const listError=message=>Object.assign(error(message),{navigation:true,listTimeout:true});
  async function observe(expected, action, verify, waitMs) {
    if (!expected.length || expected.some(fn=>typeof fn!=='function')) throw error('正常请求入口未解析，未点击');
    const limit=waitMs || timeoutMs, listOnly=expected.every(listQuery);
    const original = manager.service;
    let started=false, receipt, failure;
    const wrapper = function(fn, ...args) {
      const watched=expected.includes(fn) && (fn !== defs.SystemService.adCallBack || (args[0] && args[0].adId === 8));
      // Even a synchronous throw after entering a business request must forbid navigation recovery.
      if (!listQuery(fn)) guard.effect_started=true;
      if (watched) {
        if (started) {guard.uncertain=true; throw error('同一步骤出现多个请求', 'uncertain');}
        started=true; guard.pending=true;
      }
      let promise;
      try {promise=original.call(this, fn, ...args);}
      catch(e) {if(watched)guard.pending=false;throw e;}
      if (watched) {
        Promise.resolve(promise).then(value=>{receipt=value;guard.pending=false;},err=>{failure=err;guard.pending=false;});
      }
      return promise;
    };
    manager.service=wrapper;
    try {
      // 按钮回调本身可能等待响应；用独立等待判断，响应未确认时不继续。
      guard.action_pending=true;
      Promise.resolve().then(action).catch(err=>{failure=err;}).finally(()=>{guard.action_pending=false;});
      // 回执轮询不用观察延时，否则大延时会把正常响应误判成超时。
      const end=Date.now()+limit;
      const poll=()=>new Promise(resolve=>setTimeout(resolve,Math.min(stepDelay(),100)));
      // 按钮回调自己的等待时限可能先到；列表请求还在途时不能据此收尾。
      const settled=()=>receipt || failure && !(listOnly && guard.pending);
      while (!settled() && Date.now()<=end) await poll();
      if (listOnly && started && !settled()) {
        log('墓藏列表'+limit+'毫秒内没有回应，继续等待请求结束');
        const lateEnd=Date.now()+listGraceMs;
        const open=()=>guard.pending || guard.action_pending || guard.callback_count;
        while (open() && Date.now()<=lateEnd) await poll();
        if (open()) throw error('读取墓藏列表的请求一直没有结束，可能已断线','uncertain');
        // 迟到的列表可能正在打开页面，先等它稳定再收尾，否则会关到半开的页面。
        if (receipt && receipt.err==null) await wait(()=>verify() && !uiBusy(),'').catch(()=>{});
        throw listError('读取墓藏列表超时，请求已结束');
      }
      if (!(receipt || failure)) {
        if (guard.action_pending || guard.callback_count)
          throw error('点击回调尚未收尾，未确认请求是否发出','uncertain');
        // 区分“点击没发出请求”和“请求已发出没回来”，两者风险不同。
        throw error(started ? '正常UI请求已发出但未收到回执，结果未知' : '点击未产生正常请求，未修改任何状态',
          started ? 'uncertain' : 'unavailable');
      }
      await wait(()=>!guard.action_pending,'按钮回调尚未完成');
      if (failure) {
        if (!started && failure.navigation) throw failure;
        throw error(String(failure), started?'uncertain':'unavailable');
      }
      if (!receipt || !Object.prototype.hasOwnProperty.call(receipt,'err')) throw error('响应形状未知', 'uncertain');
      if (receipt.err != null) {
        guard.pending=false;
        // 负数错误码来自游戏的网络层（取消、离线、超时），不是服务器的答复。
        if (listOnly && receipt.err.code<0) throw listError('读取墓藏列表失败，游戏与服务器的连接已中断');
        throw error('服务器拒绝本次正常操作：'+(receipt.err.error || receipt.err.code || '未知原因'), 'rejected');
      }
      await wait(verify, '自身状态尚未同步，禁止重复操作');
      guard.pending=false;
      return receipt.resp;
    } finally {
      if (manager.service === wrapper) manager.service=original;
    }
  }
  async function setEye(id) {
    if (g.ROLE.pet.fightId===id) return;
    if (!g.ROLE.pet.bag.has(id)) throw error('阵眼不在自身鬼仆列表');
    const screen=await petScreen();
    const index=screen.petList.findIndex(p=>p.id===id);
    if (index<0) throw error('目标鬼仆不在当前UI列表中');
    if (screen.curSelectId!==id) {
      await click(await listNode(screen.view.list_pet,index));
      await wait(()=>screen.curSelectId===id,'鬼仆UI选择未生效');
    }
    await observe([defs.PetService.petFight], ()=>click(screen.view.btn_inParty), ()=>g.ROLE.pet.fightId===id);
  }
  async function select(choice) {
    if (g.ROLE.desire.planOnUsed!==choice.sanshi) {
      const d=await desireScreen(), b=d.buttons[choice.sanshi];
      if (!b || b.isLock || !g.ROLE.desire.plan.has(choice.sanshi)) throw error('三尸方案不是已有可用方案');
      await observe([defs.DesireService.switchPlan], ()=>click(b), ()=>g.ROLE.desire.planOnUsed===choice.sanshi);
    }
    const artifact=await magicScreen(magicTypes.Artifact);
    if (!artifact.module.isArtifactOpen(choice.artifact) || !artifact.module.isArtifactActivated(choice.artifact)) throw error('法器尚未激活，不能装备');
    if (g.ROLE.magic.onUseMagic!==choice.artifact) {
      const configs=artifact.module.getArtifactConfigs();
      const index=configs.findIndex(item=>item.id===choice.artifact);
      const item=await listNode(artifact.page.artifactSelector.listArtifacts,index);
      const Type=await uiClass('magic-artifact-list-item.ts','MagicArtifactListItem');
      await click(item.getComponent(Type).btnSelect);
      await wait(()=>artifact.module.getSelectedArtifactId()===choice.artifact,'法器UI选择未生效');
      await observe([defs.MagicService.useMagicWeapon], ()=>click(artifact.page.btnEquip), ()=>g.ROLE.magic.onUseMagic===choice.artifact);
    }
    if (g.ROLE.magic.onUsePlan!==choice.plan) await applyTemperPlan(choice.plan);
    return gold();
  }
  async function applyTemperPlan(planId) {
    const temper=await magicScreen(magicTypes.Temper);
    const states=temper.module.getTemperPlanDisplayStates();
    const index=states.findIndex(p=>p.planId===planId && p.unlocked && g.ROLE.magic.plan.has(p.planId));
    if (index<0) throw error('法器方案不是已有可用方案');
    const selector=temper.page.selectPlan;
    if (!selector.isShow) await click(selector.btnOpen);
    const item=selector.list_select_item && selector.list_select_item[index];
    const node=item ? item.node : await listNode(selector.list,index);
    const Type=await uiClass('magic-artifact-temper-plan-item.ts','MagicArtifactTemperPlanItem');
    await observe([defs.MagicService.switchPlan], ()=>click(node.getComponent(Type).btnSelect), ()=>g.ROLE.magic.onUsePlan===planId);
  }
  // 法器各方案的贪财词条之和：官方词条表里 attrType 指向属性ID，可直接算，不用逐个切换实测。
  function planScores(module) {
    const goldKey=Number(data.BattleAttributeKey.GOLD_UP);
    const scores=new Map(), names=new Map();
    const rows=typeof module.getTemperPlans==='function' ? module.getTemperPlans() : null;
    const display=new Map();
    if (rows) rows.forEach(plan=>display.set(Number(plan.planId),plan));
    g.ROLE.magic.plan.forEach((saved,id)=>{
      const plan=display.get(Number(id));
      // 界面只加载了部分方案时，从角色已保存的词条补齐，每套只算一次。
      const entries=plan && plan.entries && (plan.entries.length || plan.entries.size)
        ? plan.entries : saved && saved.entry;
      if (!entries || typeof entries.forEach!=='function') return;
      let sum=0;
      entries.forEach(entry=>{
        if (!entry) return;
        const row=rowOf('MagicArtifactEntryCfg',entry.entryId ?? entry.cfgId);
        if (row && Number(row.attrType)===goldKey) sum+=Number(entry.value)||0;
      });
      scores.set(id,sum);
      names.set(id,plan?.customName || saved?.name || '');
    });
    return {scores,names,available:scores.size>0};
  }
  // 只认独立的“贪财+X%”描述，转换效果和面板属性不参与三尸选套。
  function goldBonus(desc) {
    const text=String(desc || '').replace(/<[^>]+>|\s+/g,'');
    const match=/^贪财[+＋](\d+(?:\.\d+)?)[%％]$/.exec(text);
    return match ? Number(match[1]) : 0;
  }
  function desireScores() {
    const scores=new Map(), bag=new Map();
    const source=g.ROLE.desire && g.ROLE.desire.bag;
    if (source && typeof source.forEach==='function') source.forEach((item,id)=>{ if (item) bag.set(String(item.id ?? id),item); });
    const plans=g.ROLE.desire && g.ROLE.desire.plan;
    if (!plans || typeof plans.forEach!=='function') return scores;
    plans.forEach((slots, planId)=>{
      let sum=0;
      if (slots && typeof slots.forEach==='function') slots.forEach(instanceId=>{
        const item=bag.get(String(instanceId));
        if (!item) return;
        const row=rowOf('DesireCfg',item.cfgId);
        const itemCfg=typeof row?.itemId==='object' ? row.itemId : rowOf('ItemCfg',row?.itemId);
        sum+=goldBonus(itemCfg?.desc || itemCfg?.des || descOf('DesireCfg',item.cfgId));
      });
      scores.set(planId,sum);
    });
    return scores;
  }
  // 每套方案装了几个三尸：贪财打平时优先保留配置更完整的一套。
  function desireSize(planId) {
    const slots=g.ROLE.desire && g.ROLE.desire.plan && g.ROLE.desire.plan.get(planId);
    return slots && typeof slots.size==='number' ? slots.size : 0;
  }
  async function optimize() {
    const d=await desireScreen();
    const candidates=d.buttons.map((b,i)=>i).filter(i=>!d.buttons[i].isLock && g.ROLE.desire.plan.has(i));
    if (!candidates.length) throw error('三尸页面没有可切换的已有方案');
    const dScores=desireScores();
    const dValues=candidates.map(index=>dScores.get(index) || 0);
    const best=Math.max(...dValues);
    const top=candidates.filter(index=>(dScores.get(index)||0)===best);
    const current=g.ROLE.desire.planOnUsed;
    const sanshi=top.includes(current) ? current
      : top.reduce((a,b)=>desireSize(b)>desireSize(a)?b:a,top[0]);
    if (g.ROLE.desire.planOnUsed!==sanshi) {
      await observe([defs.DesireService.switchPlan], ()=>click(d.buttons[sanshi]), ()=>g.ROLE.desire.planOnUsed===sanshi);
    }
    await home();
    const artifact=(await magicScreen(magicTypes.Artifact)).module;
    const {scores,names,available}=planScores(artifact);
    const plans=Array.from(g.ROLE.magic.plan.keys()).filter(id=>artifact.isTemperPlanUnlocked(id));
    let plan=g.ROLE.magic.onUsePlan;
    if (available) {
      const ranked=plans.slice().sort((a,b)=>(scores.get(b)||0)-(scores.get(a)||0));
      if (ranked.length && (scores.get(ranked[0])||0)>(scores.get(plan)||0)) plan=ranked[0];
    }
    if (g.ROLE.magic.onUsePlan!==plan) await applyTemperPlan(plan);
    await home();
    const choice={sanshi,plan,artifact:g.ROLE.magic.onUseMagic};
    log('方案选择：三尸'+sanshi+'（各方案贪财数据分 '+dValues.join('/')+
      '），法器方案'+plan+'「'+(names.get(plan)||'')+'」（贪财词条和'+(scores.get(plan)||0)+'）'+
      (available?'':'；词条表不可用，沿用当前方案'));
    return {choice,scores:Array.from(scores.entries()).map(([id,value])=>[id,value,names.get(id)||'']),
      desire_scores:Array.from(dScores.entries()),gold:gold()};
  }
  function multiplierOptions() {
    const options=data.ConstantCfg.config.HangUpTimes;
    return Array.isArray(options) && options.length ? options : [1];
  }
  // 体力定时用：当前体力、上限，以及"上次恢复时刻"和服务器时间（毫秒→秒）。
  async function energyTiming() {
    let now=Date.now();
    try {
      const module=await g.System.import('chunks:///_virtual/date-util.ts');
      const clock=module && module.default;
      if (clock && Number(clock.serverTime)>0) now=Number(clock.serverTime);
    } catch (e) { /* 拿不到服务器时间就用本地时间，任务会退化为粗略估算 */ }
    const raw=g.ROLE.energy && g.ROLE.energy.lastRecoveryTime;
    return {last_recovery:Number(raw)>0 ? Number(raw)/1000 : null, server_now: now/1000};
  }
  function canSwitchMultiplier(screen) {
    const button=screen && screen.view && screen.view.btn_TiemChange;
    return !!button && button.interactable!==false && button.enabledInHierarchy!==false &&
      (!button.node || button.node.activeInHierarchy!==false);
  }
  // 体力够就选最大倍率，一次扫荡花掉更多体力，减少点击次数。
  function pickMultiplier(screen, base, energy) {
    const options=multiplierOptions();
    if (!canSwitchMultiplier(screen)) return screen && screen.hangUpTime!==undefined ? screen.hangUpTime : 0;
    let best=0;
    options.forEach((times,index)=>{
      if (base*times<=energy && (options[best]===undefined || times>options[best])) best=index;
    });
    return best;
  }
  async function quote() {
    await dismissRewards();
    const screen=await open(cfg.Hangup), r=g.ROLE;
    const base=roleHelper.getHangUpCost();
    const options=multiplierOptions();
    const index=pickMultiplier(screen, base, r.energy.energyValue);
    const cost=base*options[index];
    const level=data.LevelCfg.getById(r.level);
    const adCount=r.adCallBack.get(8) || 0;
    const allowed=shop.getCurLifeCardType()!==cardType.UnActive || r.hangUp.sweepNum<level.HangUpFreeTime || adCount<level.HangUpAdTime;
    // 正常clickSweep会按账号的永久广告权益走官方流程，不代发或伪造广告回调。
    return {energy:r.energy.energyValue,sweep_num:r.hangUp.sweepNum,completed_count:r.hangUp.sweepNum+adCount,
      cost,times:options[index],times_index:index,times_options:options.slice(),
      can_switch:canSwitchMultiplier(screen),allowed,level:r.level};
  }
  async function rewardInfo() {
    const clock=(await g.System.import('chunks:///_virtual/date-util.ts')).default;
    const elapsed=(clock.serverTime-g.ROLE.hangUp.lastRewardTime)/1000;
    const minimum=data.ConstantCfg.config.HangUpRewardPeriod;
    if (!Number.isFinite(elapsed) || elapsed<0 || !Number.isFinite(minimum) || minimum<0) throw error('挂机领取时间尚未同步');
    return {elapsed,minimum};
  }
  async function rewardClaim() {
    const info=await rewardInfo();
    if (info.elapsed<info.minimum) throw error('挂机时间不足，未点击领取','rejected');
    const screen=await open(cfg.Hangup), before=g.ROLE.hangUp.lastRewardTime;
    const response=await observe([defs.RoleService.getHangUpReward],()=>click(screen.view.button_get_reward),()=>g.ROLE.hangUp.lastRewardTime>before);
    await dismissRewards(response && response.items && response.items.length>0);
    return {claimed:true};
  }
  async function sweep() {
    const before=await quote();
    if (!before.allowed || !(before.cost>0) || before.energy<before.cost) throw error('当前体力不足/次数耗尽，未点击购买入口','rejected');
    const screen=ui().findOpen(cfg.Hangup);
    // 先把左上角扫荡次数（倍率）切到体力允许的最大档，再一次扫荡。
    if (before.can_switch && screen.hangUpTime!==before.times_index) {
      const end=Date.now()+timeoutMs;
      while (screen.hangUpTime!==before.times_index && Date.now()<=end) await click(screen.view.btn_TiemChange);
      await wait(()=>screen.hangUpTime===before.times_index,'扫荡次数档位未切换成功');
    }
    const quoted=await quote();
    log('扫荡设置：'+quoted.times+'倍，消耗体力'+quoted.cost+'（剩余'+quoted.energy+'）');
    const levelBefore=g.ROLE.level;
    const response = await observe([defs.RoleService.sweepHangUp,defs.SystemService.adCallBack], ()=>click(screen.view.button_saodang),
      ()=>g.ROLE.hangUp.sweepNum+(g.ROLE.adCallBack.get(8)||0)>before.completed_count &&
        (g.ROLE.energy.energyValue<before.energy || g.ROLE.level>levelBefore));
    const items = response && (response.items || response.data);
    await dismissRewards(Array.isArray(items) && items.length>0);
    return {energy:g.ROLE.energy.energyValue,sweep_num:g.ROLE.hangUp.sweepNum,
      completed_count:g.ROLE.hangUp.sweepNum+(g.ROLE.adCallBack.get(8)||0),times:quoted.times,cost:quoted.cost,
      level:g.ROLE.level,level_before:levelBefore};
  }
  async function restore(original) {
    if (original.role_id!==g.ROLE.id || original.formation!==g.ROLE.pet.formation.planOnUsed) throw error('账号/阵法变化，不能盲目恢复','uncertain');
    await setEye(original.selection.eye);
    await select(original.selection);
    const current=capture();
    if (JSON.stringify(current)!==JSON.stringify(original)) throw error('方案内容、阵脚或培养发生变化，需人工核对','uncertain');
    return current;
  }
  // ── 配置表名称解析（与 tools/js/player_info_dump.js 同一套口径）──
  const HIDE_NAMES = {0:'天书', 1:'三尸', 2:'脸谱', 3:'鬼仆阵法', 4:'法器'};
  function hideNames(mask) {
    const names = [];
    for (let bit = 0; bit < 8; bit++) if (mask & (1 << bit)) names.push(HIDE_NAMES[bit] || ('bit' + bit));
    return names;
  }
  function cjk(text) { return !!text && /[\u4e00-\u9fa5]/.test(String(text)); }
  function rowOf(table, id) {
    try {
      const source = data && data[table];
      return source && typeof source.getById === 'function' ? source.getById(Number(id)) || null : null;
    } catch (e) { return null; }
  }
  function nameOf(table, id) {
    const row = rowOf(table, id);
    if (!row) return null;
    const item=table==='DesireCfg'?(row.itemId && typeof row.itemId==='object'?row.itemId:rowOf('ItemCfg',row.itemId)):null;
    for (const value of [row.name, row.Name, row.cfgName, row.title, row.note,item && item.name]) {
      if (cjk(value)) return String(value);
    }
    return null;
  }
  function descOf(table, id) {
    const row = rowOf(table, id);
    if (!row) return null;
    const item=table==='DesireCfg'?(row.itemId && typeof row.itemId==='object'?row.itemId:rowOf('ItemCfg',row.itemId)):null;
    for (const value of [row.desc, row.des, row.description,item && item.desc,item && item.des]) {
      if (cjk(value)) return String(value);
    }
    return null;
  }
  function attrText(attrId, value) {
    const row = rowOf('AttrCfg', attrId);
    const style = row && row.style !== undefined ? Number(row.style) : 0;
    if (style !== 2 || value === undefined || value === null) return String(value);
    return String(Math.round(Number(value) / 100 * 100) / 100) + '%';
  }
  function isMap(value) { return !!value && Object.prototype.toString.call(value) === '[object Map]'; }
  function eachMap(value, limit, fn) {
    if (!isMap(value)) return;
    let index = 0;
    value.forEach((item, key) => { if (index++ < limit) fn(item, key); });
  }
  function percentFrom(desc, keyword) {
    if (!desc) return 0;
    const text = String(desc).toLowerCase().replace(/\s+/g, '');
    const kw = String(keyword).toLowerCase();
    for (const pattern of ['([0-9]+(?:\\.[0-9]+)?)%' + kw, kw + '[+＋]?([0-9]+(?:\\.[0-9]+)?)%']) {
      const re = new RegExp(pattern, 'g');
      let match, total = 0, found = false;
      while ((match = re.exec(text)) !== null) { total += parseFloat(match[1]); found = true; }
      if (found) return Math.round(total * 100) / 100;
    }
    return 0;
  }
  function label(id, table, fallback) {
    return nameOf(table, id) || fallback || ('ID' + id);
  }
  function magicPlanPvp(plan) {
    let up=0,down=0;const missing=[];
    eachMap(plan && plan.entry,30,entry=>{
      if(!entry)return;
      const row=rowOf('MagicArtifactEntryCfg',entry.cfgId);
      if(!row){missing.push(entry.cfgId);return;}
      if(Number(row.attrType)===117)up+=Number(entry.value||0)/100;
      if(Number(row.attrType)===118)down+=Number(entry.value||0)/100;
    });
    return {up,down,total:up+down,missing};
  }

  const DEFAULT_DESIRE_PVP = 35.2;

  function bestDesirePvp(current, plans) {
    if (!plans.length && current.total < DEFAULT_DESIRE_PVP) {
      return {id:'default', title:'默认估算', total:DEFAULT_DESIRE_PVP};
    }
    return plans.reduce((best, plan) => plan.total > best.total ? plan : best, current);
  }

  function pvpEstimateInput(snapshot) {
    const missing=[];
    const value=(map,key)=>Number(map && (typeof map.get==='function'?(map.get(key)??map.get(String(key))):map[key]))||0;
    const total=map=>(value(map,117)+value(map,118))/100;
    const desireScore=map=>{
      let score=0;
      eachMap(map,200,id=>{const row=rowOf('DesireCfg',id);if(row)score+=total(row.attr);else if(Number(id)>0)missing.push('三尸'+id+'配置缺失');});
      return score;
    };
    const currentDesire=desireScore(snapshot.desirePlan);
    const desirePlans=[];
    eachMap(snapshot.allDesirePlan,30,(plan,id)=>{
      const score=desireScore(plan);
      let up=0,down=0;
      eachMap(plan,200,id=>{const row=rowOf('DesireCfg',id);if(row){up+=value(row.attr,117)/100;down+=value(row.attr,118)/100;}});
      desirePlans.push({id:String(id),up,down,total:score});
    });
    const bestDesire=bestDesirePvp({id:'当前',total:currentDesire},desirePlans);
    const magic=snapshot.magic,magicPlans=[];
    if(magic)eachMap(magic.plan,30,(plan,id)=>{
      const totals=magicPlanPvp(plan);
      missing.push(...totals.missing.map(id=>'法器词条'+id+'配置缺失'));
      magicPlans.push({id:String(id),name:String(plan && plan.name || id),up:totals.up,down:totals.down,pvp:totals.total});
    });
    const currentMagic=magicPlans.find(p=>magic && Number(p.id)===Number(magic.onUsePlan));
    const bestMagic=magicPlans.reduce((best,p)=>!best||p.pvp>best.pvp?p:best,currentMagic||null);
    const faces=[];
    eachMap(snapshot.equipment,8,(item,slot)=>{
      // Empty equipment slots carry no attributes or entries to subtract.
      if(!item || !(Number(item.configId)>0))return;
      const row=item && rowOf('EquipmentCfg',item.configId);
      const level=isMap(snapshot.equipmentLevel)?(snapshot.equipmentLevel.get(Number(slot))??snapshot.equipmentLevel.get(String(slot))??(item && item.level)):item && item.level;
      const growth=row && row.LevelGrowthAttr;
      const base=growth && growth[Number(level)];
      if(!row || !base)missing.push('脸谱部位'+slot+'基础配置或等级缺失');
      let pvp=total(base);const baseAttributes=[],entries=[];
      eachMap(base,100,(raw,id)=>baseAttributes.push({id:Number(id),name:nameOf('AttrCfg',id)||String(id),value:raw,style:(rowOf('AttrCfg',id)||{}).style}));
      if(item && Array.isArray(item.entry))item.entry.forEach(entry=>{
        const cfg=rowOf('EquipmentEntryCfg',entry.id);
        if(!cfg)missing.push('脸谱词条'+entry.id+'配置缺失');
        if(cfg && [117,118].includes(Number(cfg.group)))pvp+=Number(entry.value||0)/100;
        entries.push({...entry,name:cfg && cfg.name || String(entry.id),attribute_id:cfg && cfg.group,style:(rowOf('AttrCfg',cfg && cfg.group)||{}).style});
      });
      faces.push({slot:Number(slot),config_id:item && item.configId,name:row && row.name || '',level:Number(level)||0,
        quality:row && row.quality,star:row && row.star,item_id:item && item.id,flag:item && item.flag,pvp,base_attributes:baseAttributes,entries});
    });
    const kind=faces.length===8 && faces.every(f=>/二郎/.test(f.name))?'erlang':
      faces.length===8 && faces.every(f=>/悟空/.test(f.name))?'wukong':'other';
    if(!isMap(snapshot.attribute))missing.push('玩家属性未下发');
    else if((!snapshot.attribute.has(117)&&!snapshot.attribute.has('117'))||(!snapshot.attribute.has(118)&&!snapshot.attribute.has('118')))missing.push('PVP增伤或减免属性未下发');
    if(!isMap(snapshot.desirePlan))missing.push('当前三尸方案未下发');
    if(!desirePlans.length)missing.push('三尸其他方案未下发');
    if(!magic || !isMap(magic.plan) || !currentMagic)missing.push('当前法器方案未下发');
    if(!isMap(snapshot.equipment))missing.push('当前脸谱装备未下发');
    let erlangSnapshot=null;
    if(kind==='erlang'){
      try{erlangSnapshot=JSON.parse(JSON.stringify(snapshot,(_key,v)=>isMap(v)?{__map__:Array.from(v.entries())}:v));}
      catch(e){missing.push('完整二郎历史快照无法序列化');}
    }
    return {player_id:String(snapshot.id||''),base_up:value(snapshot.attribute,117)/100,base_down:value(snapshot.attribute,118)/100,
      desire:{current:currentDesire,best:bestDesire.total,best_id:bestDesire.id,extra:Math.max(0,bestDesire.total-currentDesire),plans:desirePlans},
      magic:{current_id:magic && magic.onUsePlan,current_name:currentMagic && currentMagic.name,current:currentMagic && currentMagic.pvp,
        best:bestMagic && bestMagic.pvp,best_id:bestMagic && bestMagic.id,best_name:bestMagic && bestMagic.name,
        plans:magicPlans,extra:bestMagic && currentMagic?Math.max(0,bestMagic.pvp-currentMagic.pvp):0},
      face_kind:kind,face_complete:faces.length===8 && !missing.some(x=>x.startsWith('脸谱')),
      face_pvp:faces.reduce((n,f)=>n+f.pvp,0),faces,erlang_snapshot:erlangSnapshot,
      equipment_plan:snapshot.equipmentUesPlan,suits:isMap(snapshot.equipmentSuit)?Array.from(snapshot.equipmentSuit.entries()):[],missing};
  }

  const SEASON_ATTRS = {
    200101:'深渊攻击力',200102:'深渊防御力',200103:'赛季最终增伤',200104:'赛季最终减伤',
    200105:'致命一击率',200106:'致命一击率抵抗',200107:'致命一击伤害',200108:'致命一击伤害抵抗',
    200109:'群攻致命一击率',200110:'群攻致命一击率抵抗',200111:'群攻致命一击伤害',200112:'群攻致命一击伤害抵抗'
  };
  const isSeasonAttr = id => !!SEASON_ATTRS[Number(id)] || !!rowOf('SeasonAttrCfg',id);
  function seasonAttributes(attributes) {
    // 原生 UIAttrPreview 的赛季区读的是本人的 SEASON 模块；这里仅用当前目标的属性表。
    const ids = new Set([200101,200103,200105,200107]);
    for (const row of data && data.SeasonAttrCfg && data.SeasonAttrCfg.list || [])
      if (row.show>0) ids.add(Number(row.id));
    if (isMap(attributes)) attributes.forEach((_,id)=>{if(isSeasonAttr(id))ids.add(Number(id));});
    return [...ids].sort((a,b)=>(rowOf('SeasonAttrCfg',a)?.namesort ?? a)-(rowOf('SeasonAttrCfg',b)?.namesort ?? b)).map(id=>{
      const row=rowOf('SeasonAttrCfg',id);
      const name=row && cjk(row.note)?row.note:SEASON_ATTRS[id] || ('赛季属性'+id);
      const value=isMap(attributes)?attributes.get(id) ?? attributes.get(String(id)):undefined;
      if(value===undefined || value===null)return name+'：未下发';
      const style=row && row.style!==undefined?Number(row.style):id===200101 || id===200102?1:2;
      return name+' '+(style===2?String(Math.round(Number(value))/100)+'%':String(value));
    });
  }
  function snapshotSections(snapshot, personalInfluence) {
    const out = [];
    const head = [];
    [['角色ID','id'],['昵称','name'],['服务器','sName'],['等级','level'],['战力','fightPower'],
     ['最高战力','maxFightPower'],['阴司','legionName'],['关卡波次','stageWave']].forEach(([title, key]) => {
      const value = snapshot[key];
      if (value !== undefined && value !== null && value !== '' && value !== 0) head.push(title + '=' + value);
    });
    head.push('个人势力值='+(Number.isFinite(personalInfluence) && personalInfluence>=0 ? personalInfluence : '未下发'));
    out.push(head.join('  '));
    const wornFashion = isMap(snapshot.fashion) ? snapshot.fashion :
      (snapshot.fashion && isMap(snapshot.fashion.onUse) ? snapshot.fashion.onUse : null);
    const fashionLevels = isMap(snapshot.allFashion) ? snapshot.allFashion :
      (snapshot.fashion && snapshot.fashion.level);
    const fashionLines = [];
    if (wornFashion) eachMap(wornFashion, 30, (id, slot) => {
      const name = nameOf('FashionCfg',id) || ('傀儡装ID'+id);
      const level = isMap(fashionLevels) ? fashionLevels.get(Number(id)) : null;
      fashionLines.push((name==='雷法尊者'?'【雷法尊者】 ':'') + name + '（已穿戴，部位'+slot+
        (level!==null && level!==undefined?'，Lv'+level:'')+'）');
    });
    fashionLines.sort((a,b)=>Number(b.includes('【雷法尊者】'))-Number(a.includes('【雷法尊者】')));
    out.push('── 傀儡装 ──\n  '+(fashionLines.length?fashionLines.join('\n  '):wornFashion?'未穿戴傀儡装':'穿戴资料未下发'));

    const books = [];
    eachMap(snapshot.equipSkill, 12, (id, slot) => books.push('槽位' + slot + ' ' + label(id, 'SkillBookCfg')));
    const levels = [];
    eachMap(snapshot.skillLevel, 40, (level, id) => levels.push(label(id, 'SkillBookCfg') + ' Lv.' + level));
    const epics = [];
    eachMap(snapshot.epicLevel, 20, (level, id) => epics.push(label(id, 'SkillBookCfg') + ' Lv.' + level));
    const awaken = [];
    eachMap(snapshot.epicAwakening, 20, (branches, bookId) => {
      if (!isMap(branches)) return;
      const main = [], parts = [];
      eachMap(branches, 20, (level, branchId) => {
        const row = rowOf('SkillBookEvolutionCfg', branchId);
        const text = label(branchId, 'SkillBookEvolutionCfg') + ' Lv.' + level;
        (row && Number(row.evolutionPath) === 2 ? main : parts).push(text);
      });
      if (main.length || parts.length) {
        awaken.push(label(bookId, 'SkillBookCfg') + (main.length ? ' · 主阶：' + main.join('、') : ' · 主阶资料未下发'));
        if (parts.length) awaken.push('    分支：' + parts.join('、'));
      }
    });
    const combines = [];
    eachMap(snapshot.skillCombineLevel, 20, (level, id) =>
      combines.push((nameOf('RareskillCombCfg', id) || nameOf('SkillBookCfg', id) || ('ID' + id)) + ' Lv.' + level));
    const bookLines = [].concat(
      books.length ? ['装备中：' + books.join('、')] : [],
      levels.length ? ['天书等级：', ...levels.map(line => '  ' + line)] : [],
      epics.length ? ['顶级天书：', ...epics.map(line => '  ' + line)] : [],
      awaken.length ? ['顶级天书觉醒：', ...awaken.map(line => '  ' + line)] : [],
      combines.length ? ['天书组合：', ...combines.map(line => '  ' + line)] : []);
    if (bookLines.length) out.push('── 天书 ──\n  ' + bookLines.join('\n  '));

    const desire = (planMap, title) => {
      const lines = [];
      const grouped = {};
      let up = 0, down = 0;
      eachMap(planMap, 80, (id, key) => {
        if (!(Number(id)>0)) return;
        const slot = Math.floor(Number(key) / 65536);
        const name = nameOf('DesireCfg', id) || ('三尸ID'+id+'（名称未识别）');
        const desc = descOf('DesireCfg', id);
        const text = name + (desc ? ' —— ' + desc.replace(/\s+/g, ' ').slice(0, 60) : '');
        (grouped[slot] = grouped[slot] || []).push(text);
        const config=rowOf('DesireCfg',id),attrs=config && config.attr;
        const attr=key=>Number(attrs && (typeof attrs.get==='function'?(attrs.get(key)??attrs.get(String(key))):attrs[key]))||0;
        up += attr(117)/100;
        down += attr(118)/100;
      });
      Object.keys(grouped).sort().forEach(slot => grouped[slot].forEach((text, index) => {
        lines.push(title + ' 槽' + slot + '#' + (index + 1) + ' ' + text);
      }));
      const fmt=n=>String(Math.round(n*100)/100);
      lines.push(title + ' 常驻属性汇总：PVP增伤 ' + fmt(up) + '%、PVP减伤 ' + fmt(down) + '%、PVP合计 '+fmt(up+down)+'%');
      return {title,total:up+down,lines};
    };
    const signature=map=>isMap(map)?JSON.stringify(Array.from(map.entries()).map(([k,v])=>[String(k),String(v)]).sort((a,b)=>a[0].localeCompare(b[0]))):null;
    const describePlans = (current, all) => {
      const plans=[], active=signature(current);
      eachMap(all, 30, (plan, id) => {
        const selected=active!==null && signature(plan)===active;
        plans.push(desire(plan, '[方案' + id + ']'+(selected?'[当前使用]':'')));
      });
      return plans;
    };
    const currentDesireTotal=desire(snapshot.desirePlan, '[当前]');
    const desirePlans=describePlans(snapshot.desirePlan,snapshot.allDesirePlan);
    const desireLines=currentDesireTotal.lines.concat(desirePlans.flatMap(plan=>plan.lines));
    const bestDesireTotal=bestDesirePvp(currentDesireTotal,desirePlans);
    desireLines.push('三尸补差：最高 '+Math.round(bestDesireTotal.total*100)/100+'%（'+bestDesireTotal.title+'） − 当前 '+Math.round(currentDesireTotal.total*100)/100+'% = +'+Math.round(Math.max(0,bestDesireTotal.total-currentDesireTotal.total)*100)/100+'%');
    if (desireLines.length) out.push('── 三尸 ──\n  ' + desireLines.join('\n  '));

    const currentArtifactDesire=snapshot.magicDesirePlan;
    const artifactDesireLines=isMap(currentArtifactDesire) && currentArtifactDesire.size
      ? desire(currentArtifactDesire,'[当前]').lines : ['当前装备未下发或为空'];
    for (const plan of describePlans(currentArtifactDesire,snapshot.allMagicDesirePlan)) {
      artifactDesireLines.push(...plan.lines);
    }
    out.push('── 法器三尸 ──\n  ' + artifactDesireLines.join('\n  '));

    const equipLines = [];
    const levelMap = snapshot.equipmentLevel;
    eachMap(snapshot.equipment, 10, (item, slot) => {
      if (!item || item.configId === undefined) return;
      const row = rowOf('EquipmentCfg', item.configId);
      const name = nameOf('EquipmentCfg', item.configId);
      if (!name) return;
      const parts = [name];
      const level = isMap(levelMap) ? levelMap.get(slot) : undefined;
      if (level !== undefined && level !== null) parts.push('等级' + level);
      if (row && row.quality) parts.push('品质' + row.quality);
      let line = '· ' + parts.join(' ');
      if (Array.isArray(item.entry) && item.entry.length) {
        const entries = [];
        item.entry.slice(0, 8).forEach(entry => {
          const entryRow = rowOf('EquipmentEntryCfg', entry.id);
          const entryName = nameOf('EquipmentEntryCfg', entry.id);
          if (!entryName) return;
          entries.push(entryName + ' ' + attrText(entryRow && entryRow.group, entry.value) + (entry.unlock ? '(已解锁)' : ''));
        });
        if (entries.length) line += '\n   词条：' + entries.join('、');
      }
      equipLines.push(line);
    });
    eachMap(snapshot.equipmentSuit, 10, (count, id) => {
      const name = nameOf('EquipmentSuitCfg', id);
      if (name) equipLines.push('· 套装 ' + name + ' ' + count + '件');
    });
    if (equipLines.length) out.push('── 脸谱 ──\n  ' + equipLines.join('\n  '));

    const petLines = [];
    const pet = snapshot.pet;
    if (pet && pet.cfgId !== undefined && nameOf('PetCfg', pet.cfgId)) {
      petLines.push('· 出战 ' + nameOf('PetCfg', pet.cfgId) + ' 等级' + pet.level + (pet.quality ? ' 品质' + pet.quality : ''));
      if (Array.isArray(pet.entry) && pet.entry.length) {
        const entries = [];
        pet.entry.slice(0, 8).forEach(id => { const name = nameOf('PetEntryCfg', id); if (name) entries.push(name); });
        if (entries.length) petLines.push('   词条：' + entries.join('、'));
      }
      const skills = [];
      eachMap(pet.skillLevel, 10, (level, id) => { const name = nameOf('SkillBookCfg', id); if (name) skills.push(name + ' Lv.' + level); });
      if (skills.length) petLines.push('   技能：' + skills.join('、'));
    }
    const info = snapshot.formationPetInfo;
    if (info && info.formationLevel !== undefined) petLines.push('· 阵法等级 ' + info.formationLevel);
    if (info) eachMap(info.formationPetInfo, 6, (slotPet, slot) => {
      if (!slotPet || slotPet.cfgId === undefined) return;
      const name = nameOf('PetCfg', slotPet.cfgId);
      if (name) petLines.push('· 阵位' + slot + ' ' + name + ' 等级' + slotPet.level);
    });
    if (petLines.length) out.push('── 鬼仆阵法 ──\n  ' + petLines.join('\n  '));

    const magicLines = [];
    const magic = snapshot.magic;
    if (magic) {
      const head2 = [];
      const current = nameOf('MagicArtifactBaseCfg', magic.onUseMagic);
      if (current) head2.push('当前法器 ' + current);
      if (magic.onUsePlan !== undefined) {
        const selected=isMap(magic.plan)?(magic.plan.get(Number(magic.onUsePlan))??magic.plan.get(String(magic.onUsePlan))):null;
        head2.push('当前法器方案 '+magic.onUsePlan+(selected && selected.name?'「'+selected.name+'」':''));
      }
      if (magic.refineLevel !== undefined) head2.push('精炼' + magic.refineLevel + '阶');
      if (head2.length) magicLines.push('· ' + head2.join(' '));
      if(magic.onUsePlan!==undefined){
        const selected=isMap(magic.plan)?(magic.plan.get(Number(magic.onUsePlan))??magic.plan.get(String(magic.onUsePlan))):null;
        magicLines.push('· 当前实际装备：方案'+magic.onUsePlan+(selected?'「'+(selected.name||magic.onUsePlan)+'」':''));
      }
      const magicTotals=[];
      eachMap(magic.plan, 8, (item, planId) => {
        if (!item) return;
        const parts = [];
        const totals=magicPlanPvp(item);
        magicTotals.push({id:String(planId),name:String(item.name||planId),...totals});
        eachMap(item.entry, 8, (entry) => {
          if (!entry || entry.cfgId === undefined) return;
          const row = rowOf('MagicArtifactEntryCfg', entry.cfgId);
          const name = row && cjk(row.des) ? row.des : null;
          parts.push((name || ('词条ID' + entry.cfgId)) + ' ' + attrText(row && row.attrType, entry.value));
        });
        magicLines.push('· '+(Number(planId)===Number(magic.onUsePlan)?'[当前使用／实际装备] ':'[备用，未装备] ')+'方案'+planId+'「' + (item.name || planId) + '」' + (parts.length ? '：' + parts.join('、') : ''));
        const fmt=n=>Math.round(n*100)/100;
        magicLines.push('   └ 汇总：PVP增伤 '+fmt(totals.up)+'%、PVP减伤 '+fmt(totals.down)+'%、PVP合计 '+fmt(totals.total)+'%');
      });
      const used=magicTotals.find(p=>Number(p.id)===Number(magic.onUsePlan));
      const best=magicTotals.reduce((best,p)=>!best || p.total>best.total?p:best,used||null);
      if(best)magicLines.push('最高PVP候选：方案'+best.id+'「'+best.name+'」'+(used && best.id===used.id?'（当前已装备，无需补差）':'（未装备，仅用于补差预估）'));
      if(used && best)magicLines.push('法器补差：最高 '+Math.round(best.total*100)/100+'%（方案'+best.id+'「'+best.name+'」） − 当前 '+Math.round(used.total*100)/100+'%（方案'+used.id+'「'+used.name+'」） = +'+Math.round(Math.max(0,best.total-used.total)*100)/100+'%');
    }
    if (magicLines.length) out.push('── 法器 ──\n  ' + magicLines.join('\n  '));

    const attrs = [];
    eachMap(snapshot.attribute, 80, (value, attrId) => {
      if (isSeasonAttr(attrId)) return;
      const name = nameOf('AttrCfg', attrId);
      if (name) attrs.push(name + ' ' + attrText(attrId, value));
    });
    if (attrs.length) out.push('── 属性 ──\n  ' + attrs.join('\n  '));
    out.push('── 赛季属性 ──\n  '+seasonAttributes(snapshot.attribute).join('\n  '));
    if (Array.isArray(snapshot.unlockModuleIds) && snapshot.unlockModuleIds.length)
      out.push('── 玩法 ──\n  已解锁 ' + snapshot.unlockModuleIds.length + ' 项：' + snapshot.unlockModuleIds.join(', '));
    return out;
  }
  // 登录鉴权用：只读本地角色快照，不依赖任何页面是否打开。
  // 实测游戏里 g.ROLE.heroId 是空的，真正的账号号在 g.ROLE.id（纯数字），
  // 所以 player_id 以 role_id 为准，hero_id 只在它没有时才兜底。
  function identity() {
    const r=g.ROLE||{};
    const role=r.id!=null?String(r.id):'';
    const hero=r.heroId!=null?String(r.heroId):'';
    const legion=(r.legion && (r.legion.legionName||r.legion.name)) || r.legionName || '';
    // 主界面头像与改名窗口均读取 ROLE.userInfo.name。
    // USER.userName 是平台昵称，不能当作游戏角色名上报。
    const name=(r.userInfo && r.userInfo.name) || '';
    return {player_id:role||hero, role_id:role, hero_id:hero,
            name:String(name), legion_name:String(legion||'')};
  }

  function playerInformation() {
    const screen=ui().findOpen(cfg.Setting);
    if (!screen || screen.isValid===false || screen.isPreview===true) return null;
    const profile=screen.content || screen;
    const page=profile.pageInfo || profile.view?.page_info;
    const isSelf=profile.isSelf;
    if (!page || profile.isValid===false || page.isValid===false || page.node?.activeInHierarchy!==true ||
        typeof isSelf!=='boolean' || isSelf!==page.isPersonal) return null;
    if (!isSelf && (!profile.info || page.info!==profile.info ||
        (Number(profile.otherId)>0 && Number(profile.info.id)!==Number(profile.otherId)))) return null;
    // 本人与他人都按 player_info_dump.js 的口径解析本地快照（GDRoleSnap），含对方界面上隐藏的分区。
    let snapshot = isSelf ? ((profile===screen && profile.info) || g.ROLE) : profile.info;
    if (!snapshot) return null;
    // ROLE 本人与 GDRoleSnap 的属性路径不同，仅本人页面可以读取 ROLE.hero。
    if (isSelf) {
      snapshot={...snapshot,attribute:snapshot.attribute || g.ROLE?.hero?.attribute?.attributes};
      const artifact=g.ROLE?.artifactDesire;
      if (isMap(artifact?.plan) && isMap(artifact.bag)) {
        const plans=new Map();
        eachMap(artifact.plan, 30, (slots,planId) => {
          const equipped=new Map();
          eachMap(slots, 80, (instanceId,slot) => {
            const id=artifact.bag.get(instanceId)?.cfgId;
            if (Number(id)>0) equipped.set(slot,id);
          });
          plans.set(planId,equipped);
        });
        snapshot.magicDesirePlan=plans.get(artifact.planOnUsed) ?? plans.get(String(artifact.planOnUsed));
        snapshot.allMagicDesirePlan=plans;
      }
    }
    let sections;
    try {
      sections = snapshotSections(snapshot, isSelf ? g.ROLE?.season?.initPower : snapshot.seasonInitPower);
    } catch (e) {
      sections = [];
    }
    if (isSelf) {
      return {subject:'本人（完整信息）',pvp_estimate:pvpEstimateInput(snapshot), text:sections.length ? sections.join('\n') : '快照中没有可展示的数据'};
    }
    const hidden = hideNames(Number(snapshot.previewHide) || 0);
    const head = ['玩家信息（本地快照全量，参考 player_info_dump）',
      hidden.length ? '对方设置了隐藏：' + hidden.join('、') : '对方未设置隐藏'];
    return {subject:'玩家信息（全量快照）',pvp_estimate:pvpEstimateInput(snapshot), text:head.concat(sections).join('\n')};
  }
  const log=message=>{ if (g.console) g.console.info('[plugin.ui]', String(message)); };
  // Keep important UI steps in the receipt so both transports log them even
  // when the game console is unavailable. Keep each command's trace bounded.
  let activeDiagnostics=null;
  function diagnostic(message) {
    if (activeDiagnostics && activeDiagnostics.length<32) activeDiagnostics.push(String(message).slice(0,1000));
  }
  // 战斗界面（MineBattleUI 等）在独立的 BattleUICfgId 里，不在 CommonUICfgId。
  let battleCfg=null;
  async function battleConfig() {
    if (!battleCfg) {
      const module=await g.System.import('chunks:///_virtual/ui-battle-cfg.ts');
      battleCfg=module.BattleUICfgId || {};
    }
    return battleCfg;
  }
  const helpers={ui,uiClass,click,open,wait,waitPage,bounded,observe,dismissRewards,home,switchTab,closeControl,
    configuration:()=>({cfg,data,defs,cc,Button}),listNode,log,diagnostic,battleCfg:battleConfig,
    gold:()=>Number(g.ROLE && g.ROLE.diamond)||0};
  let extra=null,desire=null;
  function extraRuntime(){
    const factory=typeof createDailyRuntime==='function'?createDailyRuntime:
      g.__e0e1PluginRuntime && g.__e0e1PluginRuntime.features && g.__e0e1PluginRuntime.features.daily;
    if(!extra && factory)extra=factory(g,helpers);
    return extra;
  }
  let routine=null;
  // 扩展节点是独立功能：工厂可能只注册未实例化，先 ensure 再取实例。
  async function routineRuntime(){
    if(routine)return routine;
    let factory=typeof createRoutineRuntime==='function'?createRoutineRuntime:null;
    const resident=g.__e0e1PluginRuntime;
    if(!factory && resident && typeof resident.ensure==='function'){
      try { factory=await resident.ensure('routine'); }
      catch(e) { log('扩展节点功能脚本未加载：'+String(e.message || e)); return null; }
    }
    if(!factory)return null;
    routine=factory(g,helpers);
    return routine;
  }
  function desireRuntime(){
    const factory=typeof createDesireRuntime==='function'?createDesireRuntime:
      g.__e0e1PluginRuntime && g.__e0e1PluginRuntime.features && g.__e0e1PluginRuntime.features.desire;
    if(!desire && factory)desire=factory(g,helpers);
    return desire;
  }
  // 三尸合成是独立的运行时（package/plugin_manager/desire_runtime.js），
  // 只借用这里的通用UI辅助，不进日常任务的任何分支。
  const ROUTINE_OPS=['routine_','market_','privilege_','legion_','cross_arena_','five_prison_','black_fog_',
    'tomb_quick_','ghost_gate_','arena_rank_'];
  const DESIRE_OPS=['desire_bag_stats','desire_compose_probe','desire_compose_open','desire_compose_preview_all','desire_compose_once','desire_compose_close'];
  return {async dispatch(op, args) {
    args=args || {};
    const overlay=g.__e0e1AutomationOverlay;
    const stopAllowed=['routine_boss_stop','routine_boss_loadout','routine_pve_stop','routine_pve_state','inspect','identity','capture','home','restore','player_information','reward_info','tomb_state','arena_state','free_summon_state','pet_hatch_state','pet_fodder_state',
      'routine_clock','market_state','market_pool','privilege_state','black_fog_state'];
    if(overlay && overlay.shouldStop() && !stopAllowed.includes(op))
      return {status:'unavailable',message:'已请求退出托管，未发起新的游戏操作'};
    if(overlay) {
      const names={home:'返回主界面',pet_fodder_merge:'鬼仆狗粮合成',free_summon:'免费召唤',pet_hatch_start:'解封阴契',pet_hatch_claim:'领取解封结果',tomb_state:'读取墓藏状态',tomb_targets:'扫描墓藏目标',tomb_fill:'为目标填土',tomb_raid:'盗掠并等待战斗结算',tomb_collect:'收取墓藏',tomb_start:'重新开启墓藏',tomb_recruit:'发布墓藏招募',sweep:'体力扫荡',reward_claim:'领取挂机收益',arena_challenge:'斗法并等待战斗结算',restore:'恢复原方案'};
      if(names[op])overlay.setOperation(names[op]);
    }
    const readOnly=(op==='player_information' && !args.target_id) || ['routine_boss_loadout','routine_pve_state','inspect','capture','reward_info','desire_bag_stats','desire_compose_probe','identity','pet_fodder_state',
      'routine_clock','market_state','market_pool','privilege_state','black_fog_state'].includes(op);
    if (guard.busy && !readOnly) return {status:'uncertain',message:'已有正常UI操作未完成'};
    if (guard.uncertain && !readOnly) return {status:'uncertain',message:'前次操作结果未知，需核对恢复记录'};
    const diagnostics=[];
    const resultWithDiagnostics=result=>diagnostics.length ? {...result,ui_diagnostics:diagnostics} : result;
    if (!readOnly) {
      activeDiagnostics=diagnostics;
      guard.busy=true;guard.effect_started=false;guard.tomb_navigation=op.startsWith('tomb_');
      guard.tomb_target=Number(args.id) || 0;guard.tomb_kind=args.kind;
    }
    try {
      // home 也要能关掉日常扩展留下的页面（如巅峰斗法中途失败留下的 CrossArenaUI），
      // 否则它们在 home 里被算作阻挡页，所有任务都会卡在「无法返回主界面」。
      extraPagesActive=op==='home' || ROUTINE_OPS.some(prefix=>op.startsWith(prefix));
      theaterPagesActive=op==='routine_boss_start' && args?.kind==='dragon';
      await initialize();
      if (guard.tomb_navigation && !g.__e0e1TombTransitions) {
        try {await trackTombTransitions();}
        catch(e) {log('墓藏过场回调监测不可用，保持保守恢复：'+String(e.message || e));}
      }
      let value;
      if (op==='inspect') value={...(await energyTiming()),energy:g.ROLE.energy.energyValue,maximum:roleHelper.getMaxEnergy(),safe:safe()&&!guard.busy&&!guard.uncertain,
        blockers:[...blockers(),...(guard.busy || guard.pending || guard.action_pending?['存在未完成操作']:[]),...(guard.uncertain?['前次操作结果未知']:[])]};
      else if (op==='capture') value=capture();
      else if (op==='player_information') {
        if(args.target_id){
          const id=Number(args.target_id);
          if(!Number.isSafeInteger(id)||id<=0)throw Error('玩家ID无效');
          const manager=ui();
          let page=manager.findOpen(cfg.Setting);
          const profile=()=>page?.content?.info || page?.info;
          if(page && Number(profile()?.id)!==id)throw error('请先关闭当前玩家资料页');
          if(!page){
            if(!safe())throw error('当前界面被阻挡，请先返回主界面');
            await bounded(manager.openAwaitLoad(cfg.Setting,false,id),'玩家资料页未打开');
            page=manager.findOpen(cfg.Setting);
          }
          const account=String(g.ROLE.id)+':'+String(Number(g.ROLE.legion?.legionId)||0);
          const entries=g.__e0e1Passive?.replies;
          const response={preview:await wait(()=>Number(profile()?.id)===id && profile(),'玩家资料页尚未同步')};
          if(entries){
            const hit=Array.from(entries.values()).reverse().find(e=>e.account===account &&
              e.cmd==='game_getrolepreviewinfo' && Number(e.params.targetId)===id);
            if(Number(hit?.data?.preview?.id)===id)response.ascension=hit.data.ascension;
          }
          const snapshot=response?.preview;
          if(!snapshot || Number(snapshot.id)!==id)throw Error('玩家公开资料ID不匹配');
          const hidden=hideNames(Number(snapshot.previewHide)||0);
          value={subject:'玩家 '+String(snapshot.name||'')+' · '+id,pvp_estimate:pvpEstimateInput(snapshot),
            text:['玩家信息（公开资料快照）',hidden.length?'对方设置了隐藏：'+hidden.join('、'):'对方未设置隐藏',
              ...snapshotSections(snapshot,response.ascension?.initPower ?? snapshot.seasonInitPower)].join('\n')};
        }else value=playerInformation();
      }
      else if (op==='identity') value=identity();
      else if (op==='reward_info') value=await rewardInfo();
      else if (op==='pet_fodder_state') value=await extraRuntime().dispatch(op,args);
      else if (op==='home') value=await home();
      else if (op==='routine_boss_poll' || op==='routine_boss_stop' || op==='routine_boss_loadout' ||
               op==='routine_pve_poll' || op==='routine_pve_stop' || op==='routine_pve_state') {
        // 战场没有 MainUI，仅已绑定本局的轮询与停止可以在此分支执行。
        const runtime=await routineRuntime();
        value=await runtime.dispatch(op,args);
      }
      else {
        if (!safe()) throw error('当前界面被阻挡：'+blockers().join(', '));
        if (op==='catalog') value=await catalog(args.name);
        else if (op==='optimize') value=await optimize();
        else if (op==='eye') value=await setEye(args.eye);
        else if (op==='select') value=await select(args);
        else if (op==='quote') value=await quote();
        else if (op==='sweep') value=await sweep();
        else if (op==='reward_claim') value=await rewardClaim();
        else if (op==='restore') value=await restore(args.original);
        // 三尸的操作必须走它自己的运行时：daily_runtime 对不认识的操作是 throw，
        // 放到后面就永远轮不到 desire。
        else if (DESIRE_OPS.includes(op) && desireRuntime()) value=await desireRuntime().dispatch(op,args);
        else if (ROUTINE_OPS.some(prefix=>op.startsWith(prefix))) {
          const runtime=await routineRuntime();
          if(!runtime) throw error('扩展节点功能脚本未加载');
          value=await runtime.dispatch(op,args);
        }
        else if (extraRuntime()) value=await extraRuntime().dispatch(op,args);
        else throw error('未知操作');
      }
      return resultWithDiagnostics({status:'ok',value:value===undefined?null:value});
    } catch (e) {
      if (!readOnly && (e.navigation || op==='home' && e.status==='uncertain') && !guard.effect_started && idleCallbacks()) {
        try {
          await recoverHome();
          return resultWithDiagnostics({status:'unavailable',recovered_home:true,...(e.listTimeout?{list_timeout:true}:{}),message:String(e.message || e)+'；已返回大厅，本轮延后'});
        } catch(recoveryError) {
          e=error(String(e.message || e)+'；恢复大厅未完成：'+String(recoveryError.message || recoveryError),'uncertain');
        }
      }
      const status=guard.pending || e.status==='uncertain'?'uncertain':e.status || 'unavailable';
      if (status==='uncertain') guard.uncertain=true;
      if (g.console) g.console.error('[plugin.error]',String(e.message || e));
      return resultWithDiagnostics({status,message:String(e.message || e)});
    } finally {
      if (!readOnly) {activeDiagnostics=null;guard.busy=false;guard.tomb_navigation=false;}
    }
  }};
}
