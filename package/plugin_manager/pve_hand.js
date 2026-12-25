// 首领与堵门共用的手牌管理：抽牌预测与逐深度校验、三合一催合成、抽牌加速、鬼仆读数与回执。
// 状态全部挂在调用方的单场对象 j 上（world、hero 已绑定），换场或换本方即新建，不跨局沿用。
const BOSS_FORECAST_DEPTH=4;
// 定时抽牌推演。未来的主动出牌未知，满手时按同系库存、对子和已知预览模拟腾位。
function forecastBossCards({queue,hand,deck,rates,qualities,bonus,pity,reset,orange,history,random,crit,capacity=10}){
  const result=queue.slice(0,BOSS_FORECAST_DEPTH), counts=new Map(history);
  if(!result.length || result.length===BOSS_FORECAST_DEPTH)return result;
  const byId=new Map(deck.map(x=>[x.id,x]));
  const current=hand.slice();
  function merge(){
    for(let i=0;i<8;i++){
      const id=current.find(id=>current.filter(x=>x===id).length>=3 && byId.get(id)?.quality<4);
      if(id==null)break;
      const c=byId.get(id), next=q=>deck.find(x=>x.quality===q && x.element===c.element);
      let target=next(c.quality+1);
      if(!target)break;
      if(crit>0 && random.range(0,1)<crit)target=next(c.quality+2)||target;
      for(let n=0;n<3;n++)current.splice(current.indexOf(id),1);
      current.push(target.id);
    }
  }
  function makeRoom(next){
    const stock=new Map(), copies=new Map();
    for(const id of current){
      const c=byId.get(id);
      if(!c)continue;
      copies.set(id,(copies.get(id)||0)+1);
      stock.set(c.element,(stock.get(c.element)||0)+([0,1,3,9][c.quality]||0));
    }
    let best=-1,low=Infinity;
    current.forEach((id,i)=>{
      const c=byId.get(id);
      if(!c)return;
      const value=c.quality===4?0:stock.get(c.element)*3+c.quality+
        (copies.get(id)>=2?(id===next?1040:40):0);
      if(value<low){low=value;best=i;}
    });
    if(best>=0)current.splice(best,1);
  }
  for(let step=0;step<BOSS_FORECAST_DEPTH-1;step++){
    if(current.length>=capacity)makeRoom(result[step]);
    current.push(result[step]);
    if(result.length===step+1){
      let q=qualities[random.randomIndexByWeight(rates)];
      if(--pity===0 || q===3){pity=reset;q=3;}
      if(q===4 && (orange--<=0 || !deck.some(c=>c.quality===4)))q=3;
      const all=deck.filter(c=>c.quality===q);
      let choices=all.filter(c=>q!==4 || !(counts.get(c.id)>=2));
      if(!choices.length)choices=all;
      if(!choices.length)return result;
      const pairs=new Set(all.filter(c=>current.filter(id=>id===c.id).length>=2).map(c=>c.element));
      const boosted=bonus[q-1]??2500;
      const rest=Math.max(0,2500-(boosted-2500)*pairs.size/Math.max(1,choices.length-pairs.size));
      const weights=choices.map(c=>pairs.has(c.element)?boosted:rest);
      const id=choices[random.randomIndexByWeight(weights)].id;
      result.push(id);
      counts.set(id,(counts.get(id)||0)+1);
    }
    // 游戏在发牌后立即预览，再等入场动画完成进行合成。
    if(step<BOSS_FORECAST_DEPTH-2)merge();
  }
  return result;
}

function createPveHand(){
  const findBuff=(entity,first,last)=>entity?.compBuffAssistant?.buffs?.find(x=>
    !x.isFinish && x.cfg.id>=first && x.cfg.id<=last);
  // 实测相邻两次检查的战斗秒间隔（含倍速），用作“下一次还能动手”的时间余量。
  function measure(j,now){
    const dt=now-j.lastPoll;
    if(dt>0 && dt<1.5)j.period=Math.max(dt,(j.period||dt)*0.9);
    j.lastPoll=now;
  }
  const near=(j,scale)=>{const step=0.1*(scale||1);return Math.max(step,j.period||step);};
  // 每次定时入手的牌与此前各深度的预测比对，命中率只在本场累计。
  function track(j,w,timeType){
    j.accuracy=Array.from({length:BOSS_FORECAST_DEPTH},()=>({hits:0,n:0}));
    j.predictions=[];
    j.timedDraws=0;
    const sig=w.battleSignal.cardAddSync;
    const added=(hi,c,source)=>{
      if(hi!==j.hero || !c)return;
      const t=w.battleTime.battleTime;
      const entry={kind:'draw',t,id:c.cardId,uid:c.uid,source};
      if(source===timeType){
        j.timedDraws++;
        j.timedAt=t;
        entry.expected=j.predictions.map((p,i)=>p[i]??null);
        entry.expected.forEach((id,i)=>{
          if(id==null)return;
          j.accuracy[i].n++;
          if(id===c.cardId)j.accuracy[i].hits++;
        });
        j.predictions=[[],...j.predictions.slice(0,BOSS_FORECAST_DEPTH-1)];
      }
      j.trace?.push(entry);
    };
    sig?.on?.(added,j);
    return ()=>sig?.off?.(added,j);
  }
  // 只在副本随机数上推演，不推进游戏自身的随机状态。拿不到可靠数据时只给下一张预览。
  function forecast(j,logic,data,helper){
    const r=logic.cardDrawRuntime, w=j.world, next=r?.forceCardId;
    if(!next?.length)return [];
    try{
      const rng=w._cardRandom || w.cardRandom;
      if(!Number.isFinite(rng?._seed) || typeof rng.randomIndexByWeight!=='function')return [next[0]];
      const hand=logic.cardList.map(c=>c.cardId);
      const key=[rng.times,...next,'/',...hand].join(',');
      if(key===j.forecastKey)return j.forecast;
      // 与客户端 getRandomCard 一致：抽牌表按关卡 stageConfig.id 取，角色等级不够时用默认表。
      const draw=data.HandDrawCfg.getById(1), stage=data.DrawRateCfg.getById(w.options.stageConfig?.id);
      const deck=Array.from(helper.getCanUseCommonCard(w,j.hero).keys(),id=>{
        const row=data.SkillBookCfg.getById(id);
        return {id,quality:row.quality,element:row.elementalType};
      });
      const random=new rng.constructor(rng._seed);
      if(random===rng || random._seed!==rng._seed)return [next[0]];
      j.forecast=forecastBossCards({queue:next,hand,deck,random,crit:logic.mergeCardCirt,capacity:logic.cardMaxCount,
        rates:stage && r.roleLevel>=stage.level?stage.Rates:draw.Rates,qualities:draw.quality,
        bonus:r.cardSameRateAdd,pity:r.guarantTime??draw.guarantTime[0],reset:draw.guarantTime[0],
        orange:r.orangeCardMax,history:deck.map(c=>[c.id,r.drawCardLog.get(c.id)||0])});
      j.forecastKey=key;
      return j.forecast;
    }catch(e){
      if(!j.forecastError){j.forecastError=String(e);j.trace?.push({kind:'forecast_error',error:j.forecastError});}
      return [next[0]];
    }
  }
  // 逐档核对：本场第 n 张预测有 12 个样本且命中 85% 以上才往后看。trusted 时（本地演练）先信任。
  function depth(j,prediction,trusted){
    j.predictions[0]=prediction;
    let n=1;
    while(n<prediction.length){
      const a=j.accuracy[n];
      if((!trusted && a.n<12) || (a.n>=12 && a.hits/a.n<0.85))break;
      n++;
    }
    return n;
  }
  // 原生三合一只在新牌入场动画结束后触发；三张已齐却没合成时每战斗秒催一次，
  // 同一组 UID 超过 2 秒仍未合成算停滞。换牌或合成成功即复位。
  function merge(j,comp,now,types,helper){
    const groups=new Map();
    for(const item of comp.cardList||[]){
      const c=item?.cardData;
      if(c?.cardState!==types.CardItemState.Common)continue;
      if(!groups.has(c.cardId))groups.set(c.cardId,[]);
      groups.get(c.cardId).push(c.uid);
    }
    const ready=[...groups].filter(([id,uids])=>uids.length>=3 && helper.getMergeTargetId(id,j.world,j.hero));
    const key=ready.length?ready.map(([id,uids])=>id+':'+uids.slice(0,3).join('/')).join(','):null;
    if(key==null){j.tripleSince=null;j.tripleKey=null;return false;}
    if(key!==j.tripleKey){j.tripleKey=key;j.tripleSince=now;}
    if(j.mergeKick==null || now-j.mergeKick>=1){j.mergeKick=now;comp.tryMergeCard?.();}
    return now-j.tripleSince>2;
  }
  // 阵眼鬼仆读数。按钮亮不代表可放：核对能量、冷却、执行中、连携流程与原生自动。
  function pet(j,{w,comp,logic,data,energyType,hero,now,minTime=0}){
    const entity=w.getPetByHeroIndex?.(j.hero), cfg=entity?.compPet;
    const recipe=entity?.compSkillAssistant?.typeSkills?.get(data.SkillType?.ENERGY)?.[0];
    const id=cfg?.config?.id;
    const energy=entity?.getComponent(energyType);
    const ready=now>=minTime && !j.petPending && !j.petDisabled && !energy?.active && !energy?.auto && energy?.checkCanUseEnergy() &&
      recipe && !recipe.executing && !(recipe.cd>0 && recipe.cdTimer<recipe.cd) &&
      !comp.petSkillButton?.isInComboFlow?.();
    const cold=findBuff(hero,342000,342000);
    const reduction=id=>2+Math.floor((id-340600)/2)*0.5;
    const links=(cfg?.linkedEnergySkills||[]).map((id,i)=>({
      id:id>=340600&&id<=340609?407:0,order:i+1,drawReduction:reduction(id),
      fastInterval:Math.max(1,logic.cardCountDownFixed-reduction(id))}));
    const reduce=id===407 && comp.petSkillId>=340600 && comp.petSkillId<=340609?reduction(comp.petSkillId):0;
    const lead={id,ready:ready && !(comp.inAuto && comp.autoUseTypes?.includes(5)),links,
      used:j.petUses||0,coldFeatherLeft:cold?cold.cfg.duration-cold.time:0,drawReduction:reduce,
      fastInterval:Math.max(1,logic.cardCountDownFixed-reduce)};
    return {lead,energy,id};
  }
  // 更鬼连携的抽牌加速在施放后按连携顺序生效；过时作废。
  function boost(j,now,step){
    if(j.boost && now>j.boost.at+step)j.boost=null;
    return j.boost && {...j.boost,delay:Math.max(0,j.boost.at-now)};
  }
  function castPet(j,w,lead,energy,now){
    const link=lead.links.find(x=>x.id===407);
    if(link)j.boost={...link,at:now+link.order};
    j.petPending={at:Date.now(),count:energy.petEnergySkillCastCount,energy:energy.energy};
    w.battleSignal.touchPetSkill.dispatch(j.hero);
  }
  // 以实际施放计数、扣能或进入连携流程确认。5 秒无回执就停用本局鬼仆，不重试、不阻塞出牌。
  function petReceipt(j,comp,w,energyType,now){
    const p=j.petPending;
    if(!p)return;
    const energy=w.getPetByHeroIndex(j.hero)?.getComponent(energyType);
    if(energy && (energy.petEnergySkillCastCount>p.count || energy.energy<p.energy ||
        comp.petSkillButton?.isInComboFlow?.())){
      j.petUses=(j.petUses||0)+1;
      j.events?.push([now,comp.petSkillId]);
      j.petPending=null;
    }else if(Date.now()-p.at>5000){
      j.petDisabled=true;
      j.petWarning='鬼仆技能 '+comp.petSkillId+' 未确认，已停用本局鬼仆自动释放';
      j.petPending=null;
    }
  }
  return {findBuff,measure,near,track,forecast,depth,merge,pet,boost,castPet,petReceipt};
}
if (typeof module !== 'undefined') module.exports = {forecastBossCards,BOSS_FORECAST_DEPTH,createPveHand};
