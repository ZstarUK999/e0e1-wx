// 符咒自动管理：只管玩家手动对局里的普通符咒（火水土风 × 白蓝紫橙），不放天书、法器、鬼仆和彼岸花。
// 勾选保留的符咒不会被自动打出；其余的先留着等三合一，满手快抽牌时打最不值得留的一张，不能再合成的直接打出。
// 满手时新抽的牌会被游戏直接作废，所以快抽牌时即使射程内没有怪也要腾位：宁可空放一张最差的，也不丢新牌。
// 合成由游戏自己完成（三张同名自动合），这里只在卡住时催一次，保留的符咒凑齐三张同样会合成。
// 首领（4、9、12、14、17）不接管；自动堵门和首领日常占用的战场由调用方先行排除。
const TALISMAN_TYPES=[1,2,5,6,7,10,11,21,22,23,27];
const TALISMAN_NEAR=new Set([43000,43100,43200]); // 召唤物放在身前，与游戏自动用牌一致
const TALISMAN_RETRY=3; // 游戏没接受的牌隔几战斗秒再试
function createTalismanRuntime(g,modules,settings){
  const ui=createPveUi(), hand=createPveHand();
  const kept=(element,quality)=>!!settings()?.keep?.[element]?.includes(quality);
  const battles=()=>modules.manager.BattleManager.ins.getBattles();
  // 控制台消息在部分平台到不了插件日志，改存在游戏里由插件定时取走（talisman_log.py）。序号以时间起步，重新注入后也只增不减。
  function record(j,event,data){
    const log=g.__e0e1TalismanLog??={seq:Date.now(),items:[]};
    log.items.push({seq:++log.seq,event,wallTime:Date.now(),type:j.type,stageId:j.world.options.stageConfig?.id??null,
      time:Math.round(j.world.battleTime.battleTime*100)/100,...data});
    if(log.items.length>300)log.items.splice(0,log.items.length-300);
  }
  function lost(j,logic,source,id){
    j.lost[source]++;
    record(j,'lost',{source,cardId:id??null,hand:logic.cardList.map(c=>c.cardId),capacity:logic.cardMaxCount,why:j.why});
  }
  function open(b){
    const w=b.world, logic=b.logic, sig=w.battleSignal;
    const j={world:w,hero:b.heroIndex,logic,type:w.options.battleData.type,types:TALISMAN_TYPES,cards:0,retry:new Map(),failed:0,far:0,
      lost:{timed:0,drop:0},why:'刚接管',
      auto:modules.autoUse && w.systemManager.getSystem(modules.autoUse)};
    // 只听不改。游戏先处理掉落再轮到这里：没收到对应的入手通知就是满手作废。
    const kinds=modules.types.ECardAddType, reward=kinds?.reward??5, timed=kinds?.time??2;
    let gained=false;
    const added=(hero,card,source)=>{
      if(hero!==j.hero)return;
      if(source===reward)gained=true;
      if(source===timed)j.drawn=true;
    };
    const dropped=id=>{
      if(!gained && logic.cardCountForLimit>=logic.cardMaxCount)lost(j,logic,'drop',id);
      gained=false;
    };
    sig.cardAddSync?.on?.(added,j);
    sig.rewardCardSignal?.on?.(dropped,j);
    j.off=()=>{sig.cardAddSync?.off?.(added,j);sig.rewardCardSignal?.off?.(dropped,j);};
    return j;
  }
  // 抽牌倒计时只会在抽牌那一刻回升；回升了却没有定时入手的牌，就是满手作废。
  function watchDraw(j,logic){
    const left=logic.curCardCountDown;
    if(left>j.left+0.2 && !j.drawn)lost(j,logic,'timed',j.preview);
    if(left>j.left+0.2)j.drawn=false;
    j.left=left;
    j.preview=logic.cardDrawRuntime?.forceCardId?.[0];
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
    j.off();
    const comp=j.page?.view?.cardComp;
    // 对局中途关掉开关：把本场的自动用牌还原成玩家当前的设置。战斗已结束就不用管。
    if(j.muted && comp?.inAuto && comp.isValid!==false && battles().includes(j.world))
      j.world.battleSignal.autoUseSettingsChangedSignal.dispatch((comp.autoUseTypes||[]).slice(),
        (comp.autoUseQuality||[]).slice(),true,!!comp.autoUseArtifact);
    record(j,'summary',{cards:j.cards,merges:j.world.statistics?.get?.('CardMergeTotal',0)??null,
      lostTimed:j.lost.timed,lostDrop:j.lost.drop,rejected:j.failed,far:j.far});
  }
  function confirm(b,uid){
    const j=b.talisman;
    if(j?.pending && j.pending.uid===uid){j.pending=null;j.cards++;}
  }
  function read(j,comp,logic,target,time){
    const {helper,types,cfg}=modules, w=j.world;
    return comp.cardList.flatMap(item=>{
      const c=item?.cardData;
      if(!c || c.cardState!==types.CardItemState.Common || j.retry.get(c.uid)>time)return [];
      const x=cfg.SkillBookCfg.getById(c.cardId);
      if(x?.type!==1 || !(x.elementalType>=1 && x.elementalType<=4))return [];
      return [{item,skill:item.skillId,uid:c.uid,id:c.cardId,quality:x.quality,element:x.elementalType,ready:true,
        point:TALISMAN_NEAR.has(c.cardId)?{x:100,y:0}:target,
        mergeable:x.quality<4 && !!helper.getMergeTargetId(c.cardId,w,j.hero),
        extraDraws:x.quality===4?logic.orangeCardUseAddNumber||0:0}];
    });
  }
  // 返回要打出的符咒；没有就返回 undefined。
  function pick(list,{free,refill,far,preview,mergeStalled}){
    const {merging,cards}=rankPveHand({cards:list,preview,mergeStalled},
      {free,lookahead:true,tilt:()=>1,eligible:c=>!kept(c.element,c.quality)});
    if(free<=0 && refill && !merging && cards.length)return cards[0];
    if(far)return; // 射程内没有怪时只为接新牌腾位，其余的都留着等怪。
    // 不能再合成的留着没有收益；打出后会连抽的，等牌位放得下再打。
    return cards.find(c=>!c.mergeable && c.extraDraws<=free+1);
  }
  // 射程内没有怪时的落点：屏幕内最近的怪；一个都没有就放在射程边缘。游戏对普通符咒的落点没有射程限制。
  function farTarget(j){
    const edge=Number.isFinite(j.auto?.playerAtkl) && j.auto.playerAtkl>0?j.auto.playerAtkl:300;
    const width=modules.consts?.BattleConst?.SCREEN_WIDTH;
    let best=null;
    for(const e of j.world.sceneEntity?.battleContext?.pickupMonsters||[]){
      const at=e?.transform?.position;
      if(at && at.x<=(width||edge) && (!best || at.x<best.x))best=at;
    }
    return best?{x:best.x,y:best.y}:{x:edge,y:0};
  }
  function tick(b){
    const w=b.world;
    if(b.heroIndex===undefined || !TALISMAN_TYPES.includes(w.options.battleData.type) || w.isPaused)return;
    if(b.talisman && (b.talisman.hero!==b.heroIndex || b.talisman.logic!==b.logic))close(b);
    const j=b.talisman??=open(b);
    watchDraw(j,b.logic);
    const wall=Date.now(), time=w.battleTime.battleTime;
    if(wall<j.next || j.last===time)return;
    j.next=wall+130;
    j.last=time;
    hand.measure(j,time);
    const page=findPage(j,wall), comp=page?.view.cardComp, logic=comp?.cardLogic;
    if(!comp || logic!==b.logic){j.why='没找到战斗界面';return;}
    muteNative(j);
    if(page.magicWeaponCallPausing || comp.node_autoTips?.active || ui.blocked(comp,g.UIManager.ins,modules.types)){j.why='拖牌或弹窗';return;}
    const mergeStalled=hand.merge(j,comp,time,modules.types,modules.helper);
    // 「符咒封禁」期间不出牌。
    if(j.auto?.isSkillAutoUseBaned?.()){j.why='符咒封禁';return;}
    const near=hand.near(j,w.battleTime.timeScale), drawIn=logic.curCardCountDown;
    const refill=!Number.isFinite(drawIn) || drawIn<=near*2+1/32;
    const inRange=j.auto?.findValidTargetPosition?.();
    if(!inRange && !refill){j.why='射程内没有怪，还没到抽牌时间';return;}
    const at=inRange||farTarget(j);
    const list=read(j,comp,logic,{x:at.x,y:at.y},time);
    const card=pick(list,{free:logic.cardMaxCount-logic.cardCountForLimit,mergeStalled,
      refill,far:!inRange,preview:logic.cardDrawRuntime?.forceCardId?.[0]});
    if(!card){j.why=list.some(c=>!kept(c.element,c.quality))?(refill?'等合成或等牌位连抽':'还没到抽牌时间'):'手里都是保留的牌';return;}
    j.why='刚打出一张';
    if(!ui.send(j,comp,{action:'card',uid:card.uid},list,[],modules,card.point)){
      // 施放没有被游戏接受：先打别的，隔几秒再试这张。
      j.pending=null;
      j.failed++;
      j.why='打出未被游戏接受';
      if(!j.retry.has(card.uid))record(j,'rejected',{cardId:card.id});
      j.retry.set(card.uid,time+TALISMAN_RETRY);
    }else if(!inRange)j.far++;
    j.next=wall+300;
  }
  return {tick,confirm,close};
}
