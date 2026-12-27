// 单人本地战场的原生自动出牌信号。施放成功后才通知界面更新动画。
function createPveUi(){
  function read(j,comp,modules,data,point,battlePoint,enemy,attached){
    const {helper}=modules, w=j.world, logic=comp.cardLogic;
    const limited=logic.checkSpecialCardUseMax?.();
    const books=logic.specialCardList.map(card=>{
      const id=card.cardId, cfg=data.SkillBookCfg.getById(id);
      const skill=helper.getEvolutionSkillId(id,card.cardLevel,w,j.hero);
      const item=comp.specialCardList.find(x=>x.cardId===id);
      const cost=logic.getModifiedSpecialCardCost(id);
      return {id,skill,item,cd:card.cd??0,element:cfg.elementalType,quality:cfg.quality,point,
        used:j.used.get(id)||0,cost:[1,2,3,4].map(e=>cost.get(e)??0),
        ready:!limited && (card.cd??0)<=0 && !(item?.blockTime>0) &&
          logic.canUseSpecialCard(id,skill,battlePoint(skill))};
    });
    const cards=comp.cardList.flatMap(item=>{
      const c=item?.cardData;
      if(!c || c.cardState!==modules.types.CardItemState.Common)return [];
      const x=data.SkillBookCfg.getById(c.cardId);
      const artifact=x.type===6;
      if(comp.inAuto && (artifact?comp.autoUseArtifact:
        comp.autoUseTypes?.includes(x.elementalType)&&comp.autoUseQuality?.includes(x.quality)))return [];
      const normal=x.type===1;
      return [{item,point,skill:item.skillId,uid:c.uid,id:c.cardId,quality:x.quality,element:x.elementalType,ready:true,
        artifact,mergeable:normal && x.quality<4 && !!helper.getMergeTargetId(c.cardId,w,j.hero),
        orangeReturn:normal && x.quality===4 && attached(340620),
        extraDraws:normal && x.quality===4?logic.orangeCardUseAddNumber:0,
        triggersSurge:normal && data.SkillCfg.getById(item.skillId)?.skillFunctionType===3,
        target:enemy?.uuid,hits:normal && c.cardId<60000?1:0,hitDelay:0.5}];
    });
    return {cards,books};
  }
  function send(j,comp,action,cards,books,modules,point){
    const normal=action.action==='card', w=j.world;
    const c=normal?cards.find(x=>x.uid===action.uid):books.find(x=>x.id===action.id);
    if(!c?.ready || !c.skill || w.options.isReplay || !(j.types||[4,6,10,12,17,27]).includes(j.type) ||
       modules.helper.isFrameSyncType?.(j.type) || modules.helper.isServerResultPvpType?.(j.type))return false;
    const logic=comp.cardLogic, sig=w.battleSignal, uid=normal?c.uid:0;
    // 每张牌按读取时选定的落点施放（堵门换过候选点的书用自己的点）。
    const at=c.point||point;
    const end=modules.helper.battleSkillViewIndicatorFixBattlePos(new modules.vector.Vector2(at.x,at.y),c.skill);
    if(!Number.isFinite(end?.x)||!Number.isFinite(end?.y))return false;
    if(normal){
      if(!logic.cardList.some(x=>x.uid===uid && x.cardId===c.id))return false;
    }else if(!logic.canUseSpecialCard(c.id,c.skill,end))return false;
    const pending=j.pending={at:Date.now(),id:c.id,uid:c.uid};
    sig.useSkill.emit(j.hero,c.skill,modules.consts.BattleConst.HERO_INIT_POS.clone(),end,false,c.id,uid);
    if(j.pending!==pending){
      sig.playerAutoUseCard.dispatch(j.hero,c.id,uid,normal?undefined:end);
      return true;
    }
    return false;
  }
  // 插件接管时关掉游戏自带的自动用牌（符咒、法器、鬼仆），否则两边抢牌，且自动用牌选中的牌插件不能用。
  // 只通知本场战斗并更新按钮，不走 refreshAuto：那会把玩家保存的自动设置一起改掉。
  function manual(w,comp){
    if(!comp?.inAuto)return false;
    comp.inAuto=false;
    if(comp.node_ziDong)comp.node_ziDong.active=false;
    if(comp.node_shouDong)comp.node_shouDong.active=true;
    w.battleSignal.autoUseSettingsChangedSignal?.dispatch((comp.autoUseTypes||[]).slice(),
      (comp.autoUseQuality||[]).slice(),false,!!comp.autoUseArtifact);
    return true;
  }
  function blocked(comp,manager,types){
    return comp.specialCardList?.some(x=>x?.isDragging) ||
      (types.CardItemState?.Draging!=null && comp.cardList?.some(x=>x?.cardData?.cardState===types.CardItemState.Draging)) ||
      ['dialog','popup'].some(k=>manager?.[k]?.children?.some(n=>n.active!==false && n.activeInHierarchy!==false));
  }
  return {read,send,blocked,manual};
}
