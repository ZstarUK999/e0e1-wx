// 堵门只接管手动进入的本地战斗。复用首领的卡牌读取和拖放，不负责进退场。
function createGateRuntime(g,modules,cc,lineType){
  const active=x=>!!x && (x.node||x).activeInHierarchy!==false;
  const ui=createPveUi();
  function confirm(b,id,uid){
    const j=b.gate;
    if(!j)return;
    j.used.set(id,(j.used.get(id)||0)+1);
    if(j.pending && (j.pending.uid!=null?j.pending.uid===uid:j.pending.id===id))j.pending=null;
  }
  function tick(b){
    const w=b.world,type=w.options.battleData.type;
    if(![6,27].includes(type)||w.options.isReplay||w.battleTime.isSkipping)return;
    const j=b.gate??={world:w,type,hero:b.heroIndex,used:new Map()};
    const wall=Date.now();
    if(j.stopped || wall<j.next || j.last===w.battleTime.battleTime)return;
    j.next=wall+130;
    j.last=w.battleTime.battleTime;
    const pages=Object.values(g.UIManager?.ins?.viewParams||{});
    const page=pages.find(v=>v.showing && v.ui?.battleWorld===w && v.ui.view?.cardComp)?.ui;
    if(!page || page.magicWeaponCallPausing || pages.some(v=>v.loading || (v.showing &&
       v.ui!==page && !['Debug','MoveDebug','TipsUI','PowerUp','FightPowerUp','GuideUI'].includes(v.cfg?.id))))return;
    const root=w.getLayerRoot(),comp=page.view.cardComp,logic=comp.cardLogic;
    if(!root || logic!==b.logic || ui.blocked(comp,g.UIManager.ins,modules.types) || comp.inChanging || comp.node_autoTips?.active)return;
    if(type===6){
      const line=j.line??=page.battleWorldView?.bossLineCut || root.getComponentInChildren?.(lineType);
      if(line?.isShowLine && line.world===w){
        if(!j.cut && !line.isAutoCut && !line.finishCut && active(line.node_guide)){
          if(line.bossEntity && !line.bossEntity.compDead){
            j.cut=true;
            w.battleSignal.cutBossLine.dispatch(line.bossEntity);
          }
        }
        return;
      }
      if(j.cut || b.ghostGate?.waitDie)return;
    }
    if(j.pending){
      const p=j.pending;
      if(wall-p.at>5000){
        j.stopped=true;
        console.warn('[自动堵门] 未收到操作确认，已停止本场出牌');
      }
      return;
    }
    const spawn=modules.helper.getBattleDefaultMonsterPos(type);
    if(!Number.isFinite(spawn))return;
    const point={x:Math.max(30,Math.min(1000,spawn-45)),y:120};
    const fix=skill=>modules.helper.battleSkillViewIndicatorFixBattlePos(new cc.Vec2(point.x,point.y),skill);
    const hero=w.getHeroByHeroIndex(j.hero),pet=w.getPetByHeroIndex?.(j.hero);
    const attached=id=>hero?.compSkillAssistant?.allSkills?.has(id)||pet?.compSkillAssistant?.allSkills?.has(id);
    const {books,cards}=ui.read(j,comp,modules,modules.cfg,point,fix,null,attached);
    const action=planPveStep({type,mode:'gate',localPve:true,running:true,targetable:true,
      books,cards:cards.filter(c=>!c.artifact),energy:[1,2,3,4].map(e=>logic.cardScore.get(e)||0),
      occupied:logic.cardCountForLimit,capacity:logic.cardMaxCount,drawIn:logic.curCardCountDown,
      preview:logic.cardDrawRuntime?.forceCardId?.[0],actionSeconds:0.32*(w.battleTime.timeScale||1)});
    if(action.action==='wait'){
      const artifact=cards.find(c=>c.artifact);
      if(!artifact || action.reason!=='留牌或等冷却')return;
      Object.assign(action,{action:'card',uid:artifact.uid});
    }
    if(!ui.send(j,comp,action,cards,books,modules,point))j.next=wall+500;
  }
  return {tick,confirm};
}
