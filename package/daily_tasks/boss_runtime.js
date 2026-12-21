// 只操作三种首领的原生界面。每次进场绑定角色、日期、入口及战斗对象，失联不再出手。
function createBossDailyRuntime(g,h,{mod,bound,active,base}) {
  const specs={
    ship:['LegionShippingUI','LegionShipBattleUI','LegionShipBattleResultUI',12,'legion-shipping'],
    spider:['WorldBossUI','BossBattleUI','BossBattleResultUI',4,'world-boss'],
    dragon:['WorldBossCrossServerUI','BossBattleActivityUI','BossBattleActivityResultUI',9,'world-boss-cross-server']
  };
  const fail=message=>{throw Object.assign(new Error(message),{status:'uncertain'});};
  const open=c=>c && h.ui().findOpen(c);
  const chunk=k=>g.System.import('chunks:///_virtual/'+k+'.ts');
  let current=null, modules;
  async function load() {
    if(!modules) {
      const [battle,types,context,combo,activity,hero,vector,consts,view]=await Promise.all(
        ['battle-helper','types-battle','comp-battle-context','system-card-comb','activity-helper','comp-hero','vector2','battle-const','view-helper'].map(chunk));
      modules={vector,consts,version:g.env?.BATTLE_VERSION,energy:hero.CompSkillEnergy,helper:battle.battleHelper,types,context:context.CompBattleContext,view:view.viewHelper,
        combo:combo.SystemCardComb,activity:activity.activityHelper,
        card:(await chunk('system-card-logic').catch(()=>null))?.SystemCardLogic};
    }
    return modules;
  }
  function stop(reason='已停止') {
    if(!current)return;
    clearInterval(current.timer);
    current.unhook?.();
    current.unhook=null;
    current.stopped=true;
    current.reason=reason;
    if(current.onUse)current.world?.battleSignal?.battleUseSkill?.off(current.onUse,current);
    current.onUse=null;
    current.cleanup?.();
    current.cleanup=null;
    current.page=current.world=current.localWorld=null;
  }
  function matches(a){
    const t=Number(base.clock.serverTime);
    return t>0 && String(g.ROLE.id)===a.role &&
      new Date(t+28800000).toISOString().slice(0,10)===a.day;
  }
  function inspect(kind){
    const a=modules.activity, data=g.ROLE.activity;
    if(kind==='ship'){
      const m=mod('LEGION_SHIPPING');
      if(!m?.isUnlock() || m.getState()!==1 || !(m.legionShippingCfg?.challengeTimes>0))return null;
      return {limit:m.legionShippingCfg.challengeTimes,used:g.ROLE.legionShipping?.times,stage:m.infoGD?.bossId};
    }
    if(kind==='spider'){
      const m=mod('WORLDBOSS'), cfg=a.getRunningWorldBoss();
      if(!m?.isUnlock() || !cfg || !data?.worldBoss?.has(cfg.activityId) || !(cfg.dayTimes>0))return null;
      return {limit:cfg.dayTimes,used:a.getWorldBossActivityInfo(cfg.id)?.dayBattleNum,stage:m.worldBossInfo?.activity?.bossId};
    }
    if(kind==='dragon'){
      const cfg=a.getRunningWorldBossCrossServer();
      if(cfg?.activityId!==6005 || cfg.id!==1 || cfg.monster?.[0]!==4005 || !(cfg.chance>0) ||
        !data?.activityBoss?.has(6005) || mod('WORLDBOSS_CROSS_SERVER').isInCheckPoint())return null;
      return {limit:cfg.chance,used:a.getWorldBossCrossServerActivityInfo(cfg.id)?.dayBattleNum,stage:cfg.id};
    }
  }
  // 与客户端 SpecialSkillHelper.getCurrentEquipSkillPlanNotAsync 一致，0 代表方案一。
  function bookProblem(){
    const skill=g.ROLE.skill, id=skill?.equipPlanId || 1;
    const plans=skill?.equipSkillPlan;
    const current=plans?.get?.(id)?.skill;
    // 仅未迁移的旧角色使用 equipSkill。不能用其他方案或旧栏覆盖已选方案。
    const equipped=current ?? ((!plans || (plans.size===0 && id===1)) ? skill?.equipSkill : null);
    if(typeof equipped?.forEach!=='function')return '未读取到天书方案 '+id+'，请稍后重试';
    const ids=[];
    equipped.forEach(value=>{if(Number(value)>0)ids.push(Number(value));});
    if(!ids.length)return '天书方案 '+id+' 为空或尚未加载，请检查出战方案';
    return ids.includes(111100)?'':'天书方案 '+id+' 未装备十绝阵（已识别 '+ids.length+' 本天书）';
  }
  // 本人当前出战配置，只读 ROLE 与本地配置表，不打开界面、不发请求。
  // 鬼仆按种类（cfgId）比较，轮回阶数只作显示；方案按编号比较。
  const ZIJIN='紫金翎';
  function entries(map){
    if(!map || typeof map.forEach!=='function')return [];
    const out=[];map.forEach((v,k)=>out.push([k,v]));
    return out.sort((a,b)=>Number(a[0])-Number(b[0]));
  }
  function loadoutState(){
    const r=g.ROLE, data=h.configuration().data||{};
    const row=(table,id)=>{try{return data[table]?.getById?.(id)||null;}catch(e){return null;}};
    const bag=r.pet?.bag, form=r.pet?.formation, plan=form?.planOnUsed;
    const pet=uid=>{
      const p=bag?.get?.(uid);
      if(!p)return null;
      const stage=row('PetSamsaraCfg',p.mergerCount)?Number(p.mergerCount):0;
      return {cfg:Number(p.cfgId),name:String(row('PetCfg',p.cfgId)?.name||('鬼仆'+p.cfgId)),stage};
    };
    const pets=new Map();
    entries(bag).forEach(([uid])=>{
      const p=pet(uid);
      if(p && (!pets.has(p.cfg) || pets.get(p.cfg).stage<p.stage))pets.set(p.cfg,p);
    });
    const planName=(map,id)=>{
      const keys=entries(map).map(([k])=>Number(k));
      return '方案'+(Number(id)+(keys.includes(0)?1:0));
    };
    let module=null;
    try{module=mod('MAGIC_ARTIFACT');}catch(e){module=null;}
    const artifactName=id=>{
      const c=module?.getArtifactConfigs?.().find(x=>x.id===id);
      return String(c?.name||row('MagicWeaponCfg',id)?.name||('法器'+id));
    };
    let artifacts=[];
    try{
      artifacts=(module?.getArtifactConfigs?.()||[]).filter(c=>module.isArtifactActivated(c.id))
        .map(c=>({id:Number(c.id),name:artifactName(c.id)}));
    }catch(e){artifacts=[];}
    const temperName=id=>{
      try{const v=module?.getTemperPlanName?.(id);if(v)return String(v);}catch(e){}
      return String(r.magic?.plan?.get?.(id)?.name?.trim?.()||('方案'+id));
    };
    const fashionRows=data.FashionCfg?.list||[];
    const zijin=fashionRows.find(x=>String(x.name).trim()===ZIJIN);
    const worn=entries(r.fashion?.onUse).map(([part,id])=>({part:Number(part),id:Number(id),
      name:String(row('FashionCfg',id)?.name||('傀儡装'+id))}));
    const current={
      eye:pet(r.pet?.fightId),
      links:entries(form?.linkedSkill?.get?.(plan)).map(([,uid])=>pet(uid)).filter(Boolean),
      sanshi:Number.isInteger(r.desire?.planOnUsed)?r.desire.planOnUsed:null,
      artifact:Number(r.magic?.onUseMagic)>0?Number(r.magic.onUseMagic):null,
      temper:Number(r.magic?.onUsePlan)>0?Number(r.magic.onUsePlan):null,
      artifact_desire:Number.isInteger(r.artifactDesire?.planOnUsed)?r.artifactDesire.planOnUsed:null,
      fashion:worn,
      zijin:zijin?worn.some(x=>x.id===Number(zijin.id)):worn.some(x=>x.name===ZIJIN)};
    if(current.artifact && !artifacts.some(x=>x.id===current.artifact))
      artifacts.push({id:current.artifact,name:artifactName(current.artifact)});
    return {role:String(r.id),current,options:{
      pets:[...pets.values()].sort((a,b)=>a.cfg-b.cfg),
      sanshi:entries(r.desire?.plan).map(([k])=>({id:Number(k),name:planName(r.desire.plan,k)})),
      artifacts,
      tempers:entries(r.magic?.plan).map(([k])=>({id:Number(k),name:temperName(Number(k))})),
      artifact_desires:entries(r.artifactDesire?.plan).map(([k])=>({id:Number(k),name:planName(r.artifactDesire.plan,k)}))}};
  }
  // 返回与设置不符的项；未设置的项不检查。无法读取当前值也算不符。
  function loadoutProblems(expected){
    if(!expected || typeof expected!=='object')return [];
    const {current,options}=loadoutState();
    const wrong=[];
    const named=(list,id)=>list.find(x=>x.id===id)?.name||String(id);
    const petName=cfg=>options.pets.find(x=>x.cfg===cfg)?.name||('鬼仆'+cfg);
    if(expected.eye!=null && current.eye?.cfg!==expected.eye)
      wrong.push('阵眼应为'+petName(expected.eye)+'，当前'+(current.eye?.name||'未读取'));
    if(Array.isArray(expected.links)){
      expected.links.forEach((cfg,i)=>{
        if(cfg==null)return;
        const now=current.links[i];
        if(now?.cfg!==cfg)wrong.push('连携'+(i+1)+'应为'+petName(cfg)+'，当前'+(now?.name||'空'));
      });
    }
    const plans=[['sanshi','三尸',options.sanshi],['artifact','法器',options.artifacts],
      ['temper','法器淬炼',options.tempers],['artifact_desire','法器三尸',options.artifact_desires]];
    for(const [key,label,list] of plans){
      if(expected[key]==null || current[key]===expected[key])continue;
      wrong.push(label+'应为'+named(list,expected[key])+'，当前'+(current[key]==null?'未读取':named(list,current[key])));
    }
    if(expected.zijin && !current.zijin)wrong.push('傀儡装未穿戴'+ZIJIN);
    return wrong;
  }
  function unavailable(a,state){
    if(!Number.isInteger(state?.used) || state.used<0 || !Number.isInteger(state.limit) || state.limit<=0)
      return '未开放、结算中或次数未知';
    if(state.used>=state.limit)return '今日挑战次数已用完';
    // 三个首领都按最好成绩记分，免费次数打满只会更好，不因今天已打过而停。
    return '';
  }
  function eligible(a,page){
    const state=inspect(a.kind);
    if(!matches(a) || unavailable(a,state) || !active(page?.view?.button_fight))return false;
    if(a.kind==='ship')return state.stage===101;
    if(a.kind==='spider')return page.view.node_typeRunning?.active && state.stage>=1 && state.stage<=8 &&
      page.worldBossInfo?.activity?.bossId===state.stage;
    return a.kind==='dragon' && page.worldBossId===1;
  }
  function launch(j){
    j.heartbeat=Date.now();
    j.timer=setInterval(()=>{try{tick(j);}catch(e){stop('首领界面异常：'+e.message);}},100);
  }
  async function train(a){
    if(current?.started && !current.stopped)fail('上一局未结束');
    if(a.manual!==true || !matches(a) || !Object.prototype.hasOwnProperty.call(specs,a.kind))fail('本地演练参数错误');
    await load();
    const [,battle,,type,source]=specs[a.kind];
    const cfg=await h.battleCfg();
    if(!cfg[battle])fail('客户端缺少本地首领界面');
    const stage=a.kind==='ship'?101:a.kind==='spider'?(mod('WORLDBOSS')?.worldBossInfo?.activity?.bossId||1):1;
    const allowed=['MainUI','GuideUI','TipsUI','LegionUI','LegionShippingUI','WorldBossUI','WorldBossCrossServerUI'];
    const showing=()=>Object.values(h.ui().viewParams||{}).filter(p=>p.showing);
    if(showing().some(p=>!allowed.includes(p.cfg?.id)))
      return {state:'failed',message:'请回到大厅再开始本地演练'};
    for(const p of showing().reverse()){
      if(['LegionShippingUI','LegionUI','WorldBossUI','WorldBossCrossServerUI'].includes(p.cfg.id))
        await h.ui().closeUI(p);
    }
    const j=current={role:a.role,day:a.day,kind:a.kind,manual:true,battle:cfg[battle],type,source,
      stage,casts:[],used:new Map(),petUses:0,books:0,cards:0,started:Date.now(),speed:a.speed===undefined?3:a.speed};
    try{
      await startBossTraining(j,a.snapshot,h,chunk,modules);
      if(!j.stopped)launch(j);
      return {state:'running'};
    }catch(e){stop(e.message);return {state:'failed',message:'本地演练未启动：'+e.message};}
  }
  async function prepare(a){
    if(a.manual)fail('手动测试不能使用正式挑战入口');
    if(current && !current.stopped && current.started)fail('上一局未结束');
    await load();
    if(!matches(a) || !Object.prototype.hasOwnProperty.call(specs,a.kind))fail('角色、日期或首领不匹配');
    const state=inspect(a.kind);
    const reason=unavailable(a,state);
    if(reason)return {message:reason};
    const problem=bookProblem();
    if(problem)return {message:problem};
    const wrong=loadoutProblems(a.loadout);
    if(wrong.length)return {message:'出战配置与设置不符，未进场：'+wrong.join('；')};
    const [entry,battle,result,type,source]=specs[a.kind];
    const cfg=h.configuration().cfg, b=await h.battleCfg();
    if(!cfg[entry] || !b[battle] || !b[result])return {message:'客户端缺少首领界面'};
    await h.home();
    await h.bounded(h.ui().openAwaitLoad(cfg[entry]),'首领入口加载超时');
    const page=await h.waitPage(cfg[entry],'首领界面未就绪',p=>p.view.button_fight &&
      (a.kind!=='spider'||p.worldBossInfo?.activity) && (a.kind!=='ship'||mod('LEGION_SHIPPING').infoGD) && (a.kind!=='dragon'||p.worldBossId));
    await bound(page.view.button_fight,'挑战');
    if(!eligible(a,page)){
      await h.home();
      return {message:'次数变化、准备中或未到挑战时间'};
    }
    current={...a,page,entry:cfg[entry],battle:b[battle],result:b[result],type,source,
      attempts:inspect(a.kind).used,stage:inspect(a.kind).stage,casts:[],used:new Map(),petUses:0,books:0,cards:0};
    return {ready:true,attempt:state.used+1,limit:state.limit};
  }
  const ui=createPveUi();
  function forecast(j,logic,data){
    const r=logic.cardDrawRuntime, w=j.world, next=r?.forceCardId;
    if(!next?.length)return [];
    try{
      const rng=w._cardRandom || w.cardRandom;
      if(!Number.isFinite(rng?._seed) || typeof rng.randomIndexByWeight!=='function')return [next[0]];
      const hand=logic.cardList.map(c=>c.cardId);
      const key=[rng.times,...next,'/',...hand].join(',');
      if(key===j.forecastKey)return j.forecast;
      const draw=data.HandDrawCfg.getById(1), stage=data.DrawRateCfg.getById(j.stage);
      const deck=Array.from(modules.helper.getCanUseCommonCard(w,j.hero).keys(),id=>{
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
      if(!j.forecastError){j.forecastError=String(e);j.trace.push({kind:'forecast_error',error:j.forecastError});}
      return [next[0]];
    }
  }
  function bind(j,page){
    const w=page.battleWorld, st=w.options.stageConfig, type=w.options.battleData.type;
    const monster=Array.isArray(st.monster)?st.monster[0]:st.monster;
    if(w.options.isReplay || type!==j.type || st.id!==j.stage ||
        monster!==(j.kind==='ship'?4006:j.kind==='dragon'?4005:Math.min(4004,4000+st.id)) ||
        (j.kind==='dragon' && st.activityId!==6005))fail('非目标首领，已停止');
    j.events=[];j.trace=[];j.castTimes=new Map();
    if(j.manual && w!==j.localWorld)fail('演练战场不匹配');
    j.world=w;j.monster=monster;
    if(!j.manual && w.options.battleData.toJSON){
      try{j.snapshot=trainingSnapshot(w);}catch(e){console.warn('本地阵容未保存',e);}
    }
    j.hero=modules.helper.getLocalHeroIndex(w);
    j.onUse=(hi,skill,start,end,manual,id,uid)=>{
      if(hi!==j.hero)return;
      const book=base.configs.SkillBookCfg.getById(id);
      const t=w.battleTime.battleTime;
      j.events.push([t,id,skill]);
      if(book?.type===2){
        j.used.set(id,(j.used.get(id)||0)+1);
        j.castTimes.set(id,(j.castTimes.get(id)||0)+t);
        j.books++;
        if(id===111100)j.casts.push({t:w.battleTime.battleTime,skill});
        if(id===111500){
          (j.poolCasts||=[]).push(t);
          if(j.poolCasts.length===1)j.secondAt=secondPoolDue(t,t);
          if(j.poolCasts.length===2)j.trace.push({kind:'second_pool',t,target:j.secondAt,
            interval:t-j.poolCasts[0],error:t-j.secondAt});
        }
      }else j.cards++;
      if(j.pending && (j.pending.uid!=null?j.pending.uid===uid:j.pending.id===id))j.pending=null;
    };
    w.battleSignal.battleUseSkill.on(j.onUse,j);
    const sig=w.battleSignal.cardAddSync;
    j.accuracy=Array.from({length:BOSS_FORECAST_DEPTH},()=>({hits:0,n:0}));
    j.predictions=[];
    const added=(hi,c,source)=>{
      if(hi!==j.hero || !c)return;
      const entry={kind:'draw',t:w.battleTime.battleTime,id:c.cardId,uid:c.uid,source};
      if(source===(h.configuration().defs?.ECardAddType?.time??2)){
        entry.expected=j.predictions.map((p,i)=>p[i]??null);
        entry.expected.forEach((id,i)=>{
          if(id==null)return;
          j.accuracy[i].n++;
          if(id===c.cardId)j.accuracy[i].hits++;
        });
        j.predictions=[[],...j.predictions.slice(0,BOSS_FORECAST_DEPTH-1)];
      }
      j.trace.push(entry);
    };
    sig?.on?.(added,j);
    const system=modules.card && w.systemManager.getSystem(modules.card);
    const original=system?.onTick;
    // 只在第二潭目标帧唤醒决策，其余时间保留普通轮询，避免每帧遍历手牌。
    const wrapper=function(...args){
      const value=original.apply(this,args);
      if(j===current && !j.stopped && j.poolCasts?.length===1 && w.battleTime.battleTime+1e-7>=j.secondAt){
        try{tick(j,true);}catch(e){stop('首领控制链异常：'+e.message);}
      }
      return value;
    };
    j.fixedTick=typeof original==='function';
    if(j.fixedTick)system.onTick=wrapper;
    j.unhook=()=>{
      sig?.off?.(added,j);
      if(system?.onTick===wrapper)system.onTick=original;
    };
    j.trace.push({kind:'bind',fixedTick:j.fixedTick,stage:j.stage,seed:w.options.battleData.randomSeed,
      version:w.options.battleData.version});
  }
  const findBuff=(entity,first,last)=>entity?.compBuffAssistant?.buffs?.find(x=>
    !x.isFinish && x.cfg.id>=first && x.cfg.id<=last);
  // 每本天书在场的召唤数量。找不到召唤分组时返回 null，策略不做数量限制。
  function summonCounts(j,w,data){
    if(j.summonGroup===undefined){
      j.summonGroup=null;
      for(const v of Object.values(w.systemManager||{})){
        const list=v instanceof Map?[...v.values()]:Array.isArray(v)?v:[];
        const sys=list.find(x=>x?.groups?.summons?.entities);
        if(sys){j.summonGroup=sys.groups.summons;break;}
      }
    }
    const entities=j.summonGroup?.entities;
    if(!entities)return null;
    const counts=new Map();
    for(const e of entities){
      const c=e?.compSummon;
      if(!c || e.compDead || e.compWaitDead)continue;
      const row=data.SkillCfg?.getById?.(c.skillId);
      const book=row?.sourceBookId||row?.bookId;
      if(book)counts.set(book,(counts.get(book)||0)+1);
    }
    return counts;
  }
  function bossDamage(j,w,data){
    const st=w.statistics, map=st?.get?.('SkillDamage',0);
    const out={total:st?.get?.('BossDamage',0)||0,card:st?.get?.('CardDamageBoss',0)||0,pet:st?.get?.('PetDamage',0)||0,books:{}};
    if(map instanceof Map)for(const [skill,n] of map){
      const row=data.SkillCfg?.getById?.(skill);
      const book=row?.sourceBookId||row?.bookId;
      if(book>=110000 && book<112000)out.books[book]=(out.books[book]||0)+n;
    }
    return j.damage=out;
  }
  function decide(j,comp,now){
    const w=j.world, logic=comp.cardLogic, {helper,context}=modules;
    const {cc,data}=h.configuration();
    const hero=w.getHeroByHeroIndex(j.hero);
    const ctx=w.sceneEntity.getComponent(context);
    const enemy=ctx?.pickupMonsters?.find(e=>!e.compDead && !e.compWaitDead &&
      (e.compMonster?.config?.id===j.monster || e.compMonster?.id===j.monster));
    if(!enemy?.transform || !hero || !logic?.specialCardList?.length)return;
    const pos=enemy.transform.position;
    const point={x:Math.min(1000,Math.max(30,pos.x)),y:Math.min(380,Math.max(100,pos.y))};
    const battlePoint=skill=>helper.battleSkillViewIndicatorFixBattlePos(new cc.Vec2(point.x,point.y),skill);
    const combo=w.systemManager.getSystem(modules.combo)?.cardCombData?.find(x=>x.heroIndex===j.hero);
    const pet=w.getPetByHeroIndex?.(j.hero), petCfg=pet?.compPet;
    const attached=id=>[pet,hero].some(e=>e?.compSkillAssistant?.allSkills?.has(id) ||
      Array.from(e?.compPassiveAssistant?.passiveEffects?.values?.()||[]).some(effect=>
        effect.skillContext?.shareData?.skillCfg?.id===id || effect.cfg?.id===id));
    const {books,cards}=ui.read(j,comp,modules,data,point,battlePoint,enemy,attached);
    const ten=books.find(x=>x.id===111100);
    if(!ten)fail('当前出战方案缺少十绝阵，请手动接管');
    const recipe=pet?.compSkillAssistant?.typeSkills?.get(data.SkillType?.ENERGY)?.[0];
    const petId=petCfg?.config?.id;
    const energy=pet?.getComponent(modules.energy);
    // 出生动画中按钮已亮，但魂丝还没有可锁定目标。先铺十绝，再让鬼仆命中首轮光束。
    const petReady=now>=(j.kind==='spider'?4:2) && !j.petPending && !j.petDisabled && !energy?.active && !energy?.auto && energy?.checkCanUseEnergy() &&
      recipe && !recipe.executing && !(recipe.cd>0 && recipe.cdTimer<recipe.cd) &&
      !comp.petSkillButton?.isInComboFlow?.();
    const hasRange=id=>Array.from({length:10},(_,n)=>id+n).some(attached);
    const surge=findBuff(hero,3405200,3405209);
    const weave=findBuff(enemy,3409220,3409229);
    const layers=findBuff(enemy,3409230,3409239);
    const cold=findBuff(hero,342000,342000);
    const reduction=id=>2+Math.floor((id-340600)/2)*0.5;
    const links=(petCfg?.linkedEnergySkills||[]).map((id,i)=>({
      id:id>=340600&&id<=340609?407:0,order:i+1,drawReduction:reduction(id),
      fastInterval:Math.max(1,logic.cardCountDownFixed-reduction(id))}));
    const reduce=petId===407 && comp.petSkillId>=340600 && comp.petSkillId<=340609?reduction(comp.petSkillId):0;
    const lead={id:petId,ready:petReady && !(comp.inAuto && comp.autoUseTypes?.includes(5)),links,
      used:j.petUses,coldFeatherLeft:cold?cold.cfg.duration-cold.time:0,drawReduction:reduce,
      fastInterval:Math.max(1,logic.cardCountDownFixed-reduce)};
    const step=0.1*(w.battleTime.timeScale||1);
    const near=Math.max(step,j.period||step);
    const beams=j.casts.map(({t,skill})=>({start:t+(skill>=111120?1.8:0),length:skill<=111101?5:10,period:20}));
    j.tenCooldown=Math.max(j.tenCooldown||0,ten.cd);
    const phases=beams.map(b=>now-b.start);
    const tenActive=phases.some((dt,i)=>dt>=0 && dt%20<beams[i].length);
    const tenIn=phases.length?Math.min(...phases.map(x=>x<0?-x:20-x%20)):(ten.ready?0:Infinity);
    const pool=books.find(b=>b.id===111500);
    // 每次新十绝都重新推算万尸瀑的对齐时点，本轮十绝之后放过万尸瀑才算本轮已覆盖。
    const poolThisCycle=!!j.poolCasts?.length && !!j.casts.length && j.poolCasts.at(-1)>=j.casts.at(-1).t;
    if(beams.length && pool && j.poolAnchor!==beams.length){
      j.poolAnchor=beams.length;
      const b=beams.at(-1), anchor=j.casts.at(-1).t;
      const best=estimatePoisonWindow({beams:[{...b,start:b.start-anchor}],
        poisonDelay:1,duration:pool.skill<111505?5:10,maxGap:2});
      j.poolTime=anchor+(best?.gap||0);
    }
    const live=summonCounts(j,w,data);
    if(live)books.forEach(b=>{b.live=live.get(b.id)||0;});
    // 伤害统计：总伤害、符咒、鬼仆，各天书按 SkillCfg 归书。每本书的“每点符能伤害”给铺书排序。
    const damage=bossDamage(j,w,data);
    books.forEach(b=>{
      const casts=j.used.get(b.id)||0, cost=b.cost.reduce((x,y)=>x+y,0);
      if(casts)b.meanAge=now-j.castTimes.get(b.id)/casts;
      if(casts && cost && damage.books[b.id])b.dpe=damage.books[b.id]/casts/cost;
    });
    // 尸毒（111540–111550）：不叠加、不刷新。万尸瀑潭召唤后一直在场；单个潭上毒 10 秒后尸爆，
    // 之后 10 秒（111539）这个潭上不了毒，所以一个潭约一半时间有毒，两个潭交替就能一直有毒。
    const poison=findBuff(enemy,111540,111550);
    const poisonLeft=poison?Math.max(0,poison.cfg.duration-poison.time):0;
    if(poison)j.poisonSeen=now;
    const poisonGap=j.poisonSeen==null?Infinity:now-j.poisonSeen;
    // 原生三合一只在新牌入场动画结束后触发；三张已齐却没合成时调用原生合成，超过 2 秒仍未合成就不再等。
    const same=new Map();
    for(const item of comp.cardList||[]){
      const c=item?.cardData;
      if(c?.cardState===modules.types.CardItemState.Common)same.set(c.cardId,(same.get(c.cardId)||0)+1);
    }
    const triple=[...same].some(([id,n])=>n>=3 && helper.getMergeTargetId(id,w,j.hero));
    if(!triple)j.tripleSince=null;
    else{
      if(j.tripleSince==null)j.tripleSince=now;
      if(j.mergeKick==null || now-j.mergeKick>=1){j.mergeKick=now;comp.tryMergeCard?.();}
    }
    const mergeStalled=triple && now-j.tripleSince>2;
    const comboAvailable=combo?.combLevels?.get(110700)>0 &&
      [1,2,3,4].every(e=>books.filter(x=>x.element===e).length>=2);
    const comboGoals=[];
    if(combo && !combo.activeCombs.has(110700)){
      for(const [i,elements] of [[1],[2],[3],[4],[1,2],[3,4],[1,2,3,4],[0]].entries()){
        const id=110100+i*100, need=data.RareskillCombCfg?.getById(id)?.numb;
        if(need?.length===elements.length && combo.combLevels.get(id)>0 && !combo.activeCombs.has(id))
          comboGoals.push({elements,need});
      }
    }
    const prediction=forecast(j,logic,data);
    if(j.boost && now>j.boost.at+step)j.boost=null;
    j.predictions[0]=prediction;
    // 逐档核对，远期失准不影响已验证的近几张。
    let depth=1;
    while(depth<prediction.length){
      const a=j.accuracy[depth];
      if((!j.manual && a.n<12) || (a.n>=12 && a.hits/a.n<0.85))break;
      depth++;
    }
    const extended=depth>1;
    const snap={comboGoals,mode:'boss',localPve:true,running:true,targetable:true,source:j.source,type:j.type,
      lookahead:extended?prediction.slice(0,depth):undefined,
      pendingDrawBoost:j.boost && {...j.boost,delay:Math.max(0,j.boost.at-now)},
      secondIn:j.poolCasts?.length===1?j.secondAt-now:undefined,drawMargin:near*2+1/32,
      stage:j.stage,monster:j.monster,activity:w.options.stageConfig.activityId,monsterUid:enemy.uuid,
      energy:[1,2,3,4].map(e=>logic.cardScore.get(e)||0),books,cards:cards.filter(x=>!x.artifact),
      occupied:logic.cardCountForLimit,capacity:logic.cardMaxCount,preview:logic.cardDrawRuntime?.forceCardId?.[0],
      drawIn:logic.curCardCountDown,dropExpected:false,actionSeconds:near,remaining:w.battleTime.battleDuration-now,
      lead,tenActive,tenIn,tenCooldown:j.tenCooldown,castTick:0.1*(w.battleTime.timeScale||1),poolDueIn:j.poolTime-now,comboAvailable,comboActive:combo?.activeCombs?.has(110700),
      poolThisCycle,mergeStalled,castRefund:hasRange(402030)?8:0,poisonLeft,poisonGap,poolsOut:j.poolCasts?.length||0,
      surge:{equipped:!!surge || hasRange(3405200),layers:surge?.piles||0,left:surge?surge.cfg.duration-surge.time:0},
      weave:weave && {equipped:true,target:enemy.uuid,layers:layers?.piles||0,left:weave.cfg.duration-weave.time}};
    const action=planPveStep(snap);
    j.merges=w.statistics?.get?.('CardMergeTotal',0)||0;
    j.sample={hand:logic.cardCountForLimit,capacity:logic.cardMaxCount,merges:j.merges,time:now,duration:w.battleTime.battleDuration,energy:snap.energy,
      prediction,extended,depth,drawIn:snap.drawIn,drawMargin:snap.drawMargin,secondIn:snap.secondIn,scale:w.battleTime.timeScale,
      cards:cards.map(c=>[c.uid,c.id]),books:books.map(b=>[b.id,b.cd,b.ready,b.live,b.cost]),
      combo:snap.comboActive,surge:snap.surge,lead:petId,ten:ten.ready,reason:action.reason,
      weave:weave?{layers:layers?.piles||0,left:+(weave.cfg.duration-weave.time).toFixed(2)}:null,
      live:live?Object.fromEntries(live):null,poolThisCycle,mergeStalled,damage,poisonLeft,tenActive,
      combos:combo?[...combo.activeCombs.keys()]:null,
      petEnergy:energy?{elements:[...(energy.canEleType||[])],value:energy.energy,need:energy.onceSkillNeed,groups:energy.maxEnergyGroup}:null};
    if(action.action==='wait' && action.reason==='留牌或等冷却'){
      const artifact=cards.find(c=>c.artifact);
      if(artifact)Object.assign(action,{action:'card',uid:artifact.uid,reason:'法器'});
    }
    if(action.action!=='wait' || !j.lastSample || now-j.lastSample>=1 || j.lastPrediction!==prediction.join()){
      j.trace.push({kind:'decision',t:now,action:action.action,id:action.id,uid:action.uid,reason:action.reason,
        prediction,extended,depth,hand:snap.occupied,drawIn:snap.drawIn,energy:snap.energy,poisonLeft,tenActive,
        weave:j.sample.weave,damage:damage.total,secondIn:snap.secondIn});
      j.lastSample=now;j.lastPrediction=prediction.join();
    }
    if(action.action==='wait')return;
    if(action.action==='pet'){
      // 能量足够多次施放时，用实际扣能次数确认。
      const link=lead.links.find(x=>x.id===407);
      if(link)j.boost={...link,at:now+link.order};
      j.petPending={at:Date.now(),count:energy.petEnergySkillCastCount,energy:energy.energy};
      w.battleSignal.touchPetSkill.dispatch(j.hero);
      return;
    }
    ui.send(j,comp,action,cards,books,modules,point);
  }

  function tick(j,phaseTick=false){
    if(j!==current || j.stopped || j.resultPage)return;
    if(Date.now()-j.heartbeat>15000 || g.__e0e1AutomationOverlay?.shouldStop() ||
        String(g.ROLE?.id)!==j.role || g.__e0e1PluginRuntime?.stopped)return stop('任务停止、角色切换或连接超时');
    if(j.finished || j.cancelled)return;
    const result=open(j.result);
    if(result && j.world && active(result.view?.btn_back)){
      j.resultPage=result;
      clearInterval(j.timer);
      return;
    }
    const page=open(j.battle);
    if(!page?.battleWorld){
      if(!j.world && Date.now()-j.started>35000)stop('未确认进入目标首领');
      return;
    }
    if(!j.world)bind(j,page);
    const w=j.world, comp=page.view?.cardComp;
    if(w!==page.battleWorld || w.options.isReplay)return stop('战斗已切换');
    if(!comp || ui.blocked(comp,h.ui(),modules.types) || w.battleTime.isSkipping || w.battleState.curState!==modules.types.BattleState.Running ||
        w.battleTime.battleTime===j.lastTime || comp.inChanging || comp.node_autoTips?.active ||
        page.magicWeaponCallPausing)return;
    if(Object.values(h.ui().viewParams||{}).some(v=>v.showing && v.ui!==page && v.cfg!==j.battle &&
       !['Debug','MoveDebug','TipsUI','PowerUp','FightPowerUp','GuideUI'].includes(v.cfg?.id)))return;
    // 本地演练固定倍速（默认 3 倍），只改本地战场，不影响正式挑战。
    if(j.manual && j.speed>0 && w.battleTime.timeScale!==j.speed){
      w.battleTime.timeScale=j.speed;w.battleTime.baseTimeScale=j.speed;
    }
    const now=j.lastTime=w.battleTime.battleTime;
    if(!phaseTick){
      const dt=now-j.lastPoll;
      if(dt>0 && dt<1.5)j.period=Math.max(dt,(j.period||dt)*0.9);
      j.lastPoll=now;
    }
    if(j.poolCasts?.length===1 && now-j.secondAt>(j.fixedTick?1/32:0.1*(w.battleTime.timeScale||1))+1e-7){
      j.trace.push({kind:'missed_pool',t:now,target:j.secondAt,reason:'未进入可操作帧'});
      j.secondAt=secondPoolDue(j.poolCasts[0],now);
    }
    if(j.petPending){
      const p=j.petPending;
      const energy=w.getPetByHeroIndex(j.hero)?.getComponent(modules.energy);
      if(energy && (energy.petEnergySkillCastCount>p.count || energy.energy<p.energy ||
          comp.petSkillButton?.isInComboFlow?.())){
        j.petUses++;
        j.events.push([now,comp.petSkillId]);
        j.petPending=null;
      }else if(Date.now()-p.at>5000){
        // 鬼仆与卡牌相互独立。不对同一笔未知结果重试，不阻塞后续出牌。
        j.petDisabled=true;
        j.petWarning='鬼仆技能 '+comp.petSkillId+' 未确认，已停用本局鬼仆自动释放';
        j.petPending=null;
      }
    }
    if(j.pending){
      const p=j.pending;
      if(Date.now()-p.at>5000){
        const action=p.uid!=null?'使用手牌 UID '+p.uid:'释放天书 '+p.id;
        stop(action+' 5 秒未确认（'+j.books+' 本天书，'+j.cards+' 张手牌）'+(j.manual?'，本地演练已结束':'，请手动接管'));
      }
      return;
    }
    decide(j,comp,now);
    if(j.poolCasts?.length===1 && now+1e-7>=j.secondAt && j.pending?.id!==111500){
      j.trace.push({kind:'missed_pool',t:now,target:j.secondAt,reason:j.sample?.reason,
        pool:j.sample?.books.find(b=>b[0]===111500),energy:j.sample?.energy});
      j.secondAt=secondPoolDue(j.poolCasts[0],j.secondAt+20);
    }
  }
  async function dispatch(op,a){
    if(op==='routine_boss_train')return train(a);
    if(op==='routine_boss_prepare')return prepare(a);
    if(op==='routine_boss_loadout')return {...loadoutState(),problems:loadoutProblems(a.expected ?? a.loadouts?.[String(g.ROLE.id)])};
    const j=current;
    if(!j || j.role!==a.role || j.day!==a.day || j.kind!==a.kind || j.manual!==a.manual)fail('首领会话不匹配');
    const drain=()=>({books:j.books,cards:j.cards,petUses:j.petUses,warning:j.petWarning,
      sample:j.sample,events:j.events?.splice(0),trace:j.trace?.splice(0),pools:j.poolCasts?.slice(),damage:j.damage,
      accuracy:j.accuracy?.map(a=>({...a}))});
    if(op==='routine_boss_stop'){stop();return {state:'stopped',...drain()};}
    if(j.stopped)return {state:'failed',message:j.reason,...drain()};
    if(op==='routine_boss_start'){
      if(j.manual || j.started || inspect(j.kind)?.used!==j.attempts || bookProblem() || loadoutProblems(j.loadout).length || open(j.entry)!==j.page || !eligible(a,j.page) || open(j.result) ||
          g.__e0e1AutomationOverlay?.shouldStop())fail('进场前状态变化，未点击');
      j.started=j.heartbeat=Date.now();
      await h.click(j.page.view.button_fight,{waitCompletion:false});
      launch(j);
    }else if(op!=='routine_boss_poll' || !j.started)fail('未开始首领会话');
    j.heartbeat=Date.now();
    const dmg=j.damage?.total?'，首领伤害 '+(j.damage.total>=1e8?(j.damage.total/1e8).toFixed(2)+' 亿':Math.round(j.damage.total)):'';
    const scores=j.accuracy?.some(a=>a.n)?'，定时抽牌命中（第1至'+BOSS_FORECAST_DEPTH+'张）'+j.accuracy.map(a=>a.n?a.hits+'/'+a.n:'无样本').join('、'):'';
    const gap=j.poolCasts?.length>=2?'，双潭间隔 '+(j.poolCasts[1]-j.poolCasts[0]).toFixed(3)+' 秒':'';
    const summary='，天书 '+j.books+' 次，符咒及法器 '+j.cards+' 次，合成 '+(j.merges||0)+' 次，鬼仆 '+j.petUses+' 次'+dmg+gap+scores+(j.petWarning?'，'+j.petWarning:'');
    if(j.manual && (j.finished || j.cancelled)){
      stop('本地演练结束');
      return {state:'done',message:'本地演练'+(j.cancelled?'已退出':'已结束')+summary,...drain()};
    }
    if(j.resultPage){
      if(open(j.result)!==j.resultPage || j.returned)fail('结算页面已改变');
      j.returned=true;
      stop('已结算');
      const back=j.resultPage.view.btn_back;
      j.resultPage=null;
      await h.click(await bound(back,'结算返回'),{waitCompletion:false});
      await h.wait(()=>open(h.configuration().cfg.MainUI) && !open(j.result),'等待首领返回大厅');
      await h.home();
      return {state:'done',message:'已结算'+summary,...drain()};
    }
    const snapshot=j.snapshot;
    j.snapshot=null;
    return {state:'running',snapshot,...drain()};
  }
  return {owner:h,dispatch,stop,owns:w=>!!current?.started&&!current.stopped &&
    (current.world===w || (!current.world && w?.options?.battleData?.type===current.type))};
}
