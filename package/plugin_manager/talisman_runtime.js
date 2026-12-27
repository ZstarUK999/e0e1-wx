// 符咒自动管理：只管玩家手动对局里的普通符咒（火水土风 × 白蓝紫橙），不放天书、法器、鬼仆和彼岸花。
// 勾选保留的符咒不会被自动打出；其余的先留着等三合一，满手快抽牌时打最不值得留的一张，不能再合成的直接打出。
// 合成由游戏自己完成（三张同名自动合），这里只在卡住时催一次，保留的符咒凑齐三张同样会合成。
// 首领（4、9、12、14、17）不接管；自动堵门和首领日常占用的战场由调用方先行排除。
const TALISMAN_TYPES=[1,2,5,6,7,10,11,21,22,23,27];
const TALISMAN_NEAR=new Set([43000,43100,43200]); // 召唤物放在身前，与游戏自动用牌一致
function createTalismanRuntime(g,modules,settings){
  const ui=createPveUi(), hand=createPveHand();
  const kept=(element,quality)=>!!settings()?.keep?.[element]?.includes(quality);
  const battles=()=>modules.manager.BattleManager.ins.getBattles();
  function open(b){
    const w=b.world;
    return {world:w,hero:b.heroIndex,type:w.options.battleData.type,types:TALISMAN_TYPES,cards:0,skip:new Set(),
      auto:modules.autoUse && w.systemManager.getSystem(modules.autoUse)};
  }
  function findPage(j,wall){
    const usable=v=>v?.battleWorld===j.world && v.view?.cardComp && v.node?.isValid!==false;
    if(usable(j.page))return j.page;
    j.page=Object.values(g.UIManager?.ins?.viewParams||{}).map(v=>v?.ui).find(usable);
    // 界面没登记时才搜节点树，每秒最多一次。
    const type=modules.speedUi?.UIBattleBase;
    if(!j.page && type && wall>=(j.nextSearch||0)){
      j.nextSearch=wall+1000;
      j.page=g.UIManager?.ins?.root?.getComponentsInChildren?.(type)?.find(usable);
    }
    return j.page;
  }
  // 游戏自带的自动用牌会打掉要保留的符咒。只在本场去掉四系符咒，鬼仆和法器照旧；不改玩家保存的设置。
  function muteNative(j){
    const auto=j.auto?.autoUseConfig;
    if(!auto?.inAuto || !auto.autoUseTypes?.some(x=>x>=1 && x<=4))return;
    j.muted=true;
    j.world.battleSignal.autoUseSettingsChangedSignal.dispatch(
      auto.autoUseTypes.filter(x=>x>4),(auto.autoUseQuality||[]).slice(),true,!!auto.autoUseArtifact);
  }
  function close(b){
    const j=b.talisman;
    if(!j)return;
    b.talisman=null;
    const comp=j.page?.view?.cardComp;
    // 对局中途关掉开关：把本场的自动用牌还原成玩家当前的设置。战斗已结束就不用管。
    if(j.muted && comp?.inAuto && comp.isValid!==false && battles().includes(j.world))
      j.world.battleSignal.autoUseSettingsChangedSignal.dispatch((comp.autoUseTypes||[]).slice(),
        (comp.autoUseQuality||[]).slice(),true,!!comp.autoUseArtifact);
    g.console?.info?.('[plugin.diagnostic]',JSON.stringify({version:1,stage:'talisman-summary',wallTime:Date.now(),
      type:j.type,cards:j.cards,merges:j.world.statistics?.get?.('CardMergeTotal',0)??null,unconfirmed:j.skip.size}));
  }
  function confirm(b,uid){
    const j=b.talisman;
    if(j?.pending && j.pending.uid===uid){j.pending=null;j.cards++;}
  }
  function read(j,comp,logic,target){
    const {helper,types,cfg}=modules, w=j.world;
    return comp.cardList.flatMap(item=>{
      const c=item?.cardData;
      if(!c || c.cardState!==types.CardItemState.Common || j.skip.has(c.uid))return [];
      const x=cfg.SkillBookCfg.getById(c.cardId);
      if(x?.type!==1 || !(x.elementalType>=1 && x.elementalType<=4))return [];
      return [{item,skill:item.skillId,uid:c.uid,id:c.cardId,quality:x.quality,element:x.elementalType,ready:true,
        point:TALISMAN_NEAR.has(c.cardId)?{x:100,y:0}:target,
        mergeable:x.quality<4 && !!helper.getMergeTargetId(c.cardId,w,j.hero),
        extraDraws:x.quality===4?logic.orangeCardUseAddNumber||0:0}];
    });
  }
  // 返回要打出的符咒；没有就返回 undefined。
  function pick(list,{free,refill,preview,mergeStalled}){
    const {merging,cards}=rankPveHand({cards:list,preview,mergeStalled},
      {free,lookahead:true,tilt:()=>1,eligible:c=>!kept(c.element,c.quality)});
    if(free<=0 && refill && !merging && cards.length)return cards[0];
    // 不能再合成的留着没有收益；打出后会连抽的，等牌位放得下再打。
    return cards.find(c=>!c.mergeable && c.extraDraws<=free+1);
  }
  function tick(b){
    const w=b.world;
    if(b.heroIndex===undefined || !TALISMAN_TYPES.includes(w.options.battleData.type) || w.isPaused)return;
    if(b.talisman && (b.talisman.hero!==b.heroIndex || b.talisman.logic!==b.logic))close(b);
    const j=b.talisman??=Object.assign(open(b),{logic:b.logic});
    const wall=Date.now(), time=w.battleTime.battleTime;
    if(wall<j.next || j.last===time)return;
    j.next=wall+130;
    j.last=time;
    hand.measure(j,time);
    const page=findPage(j,wall), comp=page?.view.cardComp, logic=comp?.cardLogic;
    if(!comp || logic!==b.logic)return;
    muteNative(j);
    if(page.magicWeaponCallPausing || comp.node_autoTips?.active || ui.blocked(comp,g.UIManager.ins,modules.types))return;
    const mergeStalled=hand.merge(j,comp,time,modules.types,modules.helper);
    // 「符咒封禁」期间不出牌；没有怪进入攻击范围时也不空放。
    if(j.auto?.isSkillAutoUseBaned?.())return;
    const at=j.auto?.findValidTargetPosition?.();
    if(!at)return;
    const list=read(j,comp,logic,{x:at.x,y:at.y});
    const near=hand.near(j,w.battleTime.timeScale), drawIn=logic.curCardCountDown;
    const card=pick(list,{free:logic.cardMaxCount-logic.cardCountForLimit,mergeStalled,
      refill:!Number.isFinite(drawIn) || drawIn<=near*2+1/32,preview:logic.cardDrawRuntime?.forceCardId?.[0]});
    if(!card)return;
    if(!ui.send(j,comp,{action:'card',uid:card.uid},list,[],modules,card.point)){
      // 施放没有被游戏接受：本场不再尝试这张，留给玩家处理。
      j.pending=null;
      j.skip.add(card.uid);
    }
    j.next=wall+300;
  }
  return {tick,confirm,close};
}
