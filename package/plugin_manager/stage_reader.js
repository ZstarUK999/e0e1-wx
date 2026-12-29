// 主线推关的战场读数：把怪物、剩余控制、遣将阵真身和已放下的控制书整理成 planStageStep 的快照。只读，不改游戏状态。
// 字段来自微信 78 版代码，未实战核对。读不到的字段留空，由策略按“没有”处理。
const STAGE_TYPE=1, STAGE_DECOY=111300, STAGE_LANTERN_SHOT=10006;
// 遣将阵放下后约 12.3 秒出现第一只真身，之后每 24 秒一只。
const DECOY_FIRST=12.3, DECOY_EVERY=24;
// 真身没有统一的组件：两仪、三合是普通召唤，只能按召唤物 id 认。
const DECOY_BODIES=new Set([111340,111341,111342,111343,111344,111345,1113904,1113924,1113944,1113964,1113984]);
const DECOY_END=111388; // 真身的到时自毁技能；飞升真身常驻，没有这个技能
// 关卡 → 波次 → 出怪轮 → 怪物。group 为 0 的轮次实际不出怪。
function stageElites(stage,data){
  const names=new Set();
  for(const phase of stage?.phase||[])for(const wave of data.StagePhaseCfg?.getById(phase)?.waves||[]){
      const round=data.StageRoundCfg?.getById(wave);
      if(!(round?.group>0))continue;
      for(const id of [round.enemyId].flat(2)){
        const m=data.MonsterCfg.getById(Number(id));
        if(m?.type===1)names.add(m.name);
      }
    }
  return [...names];
}
function createStageReader(modules){
  const alive=e=>!!e && e.isValid!==false && !e.compDead && !e.compWaitDead && !e.compDestroy;
  const num=x=>Number(x?.toNumber?x.toNumber():x)||0;
  function start(j){
    j.stage={decoyCasts:[],vortexCasts:[],galeCasts:[],boostCasts:{},recent:[],control:new WeakMap(),seen:new Set()};
  }
  // x 是本插件刚发出的落点；玩家手动放的读不到，等召唤物出现后再计入。
  function confirm(j,id,time,x){
    if(STAGE_CONTROL[id] && Number.isFinite(x))j.stage?.recent.push({id,x,at:time});
    if(id===POOL || id===BELL)(j.stage.boostCasts[id]??=[]).push(time);
    if(id===GALE)j.stage?.galeCasts.push(time);
    if(id===VORTEX)j.stage?.vortexCasts.push(time);
    if(id===STAGE_DECOY)j.stage?.decoyCasts.push(time);
  }
  // 某类标签的 Buff 还剩几秒。没有时间条件的按一直有效。
  function tagLeft(e,tags){
    let left=0;
    for(const b of e.compBuffAssistant?.buffs||[]){
      if(b.isFinish || b.tagSetSuccess===false || !tags.includes(b.cfg?.tag))continue;
      const ends=(b.endCond||[]).filter(c=>Number.isFinite(c?.time)).map(c=>c.time-b.time);
      left=Math.max(left,ends.length?Math.min(...ends):Infinity);
    }
    return left;
  }
  // 整关会出现的精英名字；关卡表读不到时用本场已见过的精英。
  function elites(j,w){
    const data=modules.cfg;
    if(j.stage.elites===undefined){
      j.stage.elites=null;
      try{j.stage.elites=stageElites(w.options.stageConfig,data);}
      catch(e){console.warn('[自动推关] 读取关卡精英失败，改用场上所见',e);}
    }
    return j.stage.elites?.length?j.stage.elites:[...j.stage.seen];
  }
  function monsters(j,ctx,hero){
    const data=modules.cfg, tag=data.BuffTag, key=data.BattleAttributeKey, st=j.stage;
    const attr=(e,k)=>num(e?.compAttributes?.get?.(k));
    return (ctx?.pickupMonsters||[]).filter(alive).map(e=>{
      const tags=e.compBuffTags, cfg=e.compMonster?.config, name=String(cfg?.name||'');
      const boss=cfg?.type===2, elite=boss || cfg?.type===1;
      if(elite && !boss)st.seen.add(name);
      const iceLeft=tags?.isFrozen?tagLeft(e,[tag.FROZEN]):0;
      const stunLeft=tags?.isStun?tagLeft(e,[tag.STUN,tag.SP_STUN,tag.STRONG_STUN]):0;
      if(iceLeft || stunLeft)st.control.set(e,iceLeft>=stunLeft?'ice':'stun');
      return {uid:e.uuid,name,elite,boss,x:e.transform?.position?.x,air:cfg?.high?.[1]>0,
        inRange:e.transform?.position?.x<=1000,iceLeft,stunLeft,lastControl:st.control.get(e),
        armorLeft:tags?.hasSuperArmor?tagLeft(e,[tag.SUPER_ARMOR,tag.SUPER_ARMOR_PLUS])||Infinity:0,
        immuneIce:!!tags?.has?.(tag.IMMUNE_FROZEN),immuneStun:!!tags?.has?.(tag.IMMUNE_STUN),
        // 时长公式是 1 − 怪物抗性 + 我方强化，合成一个数给策略。
        resistIce:attr(e,key.RESIST_ICE)-attr(hero,key.ENHANCE_ICE),
        resistStun:attr(e,key.RESIST_VERTIGO)-attr(hero,key.ENHANCE_VERTIGO),
        casting:!!e.compSkillAssistant?.allSkills?.get?.(STAGE_LANTERN_SHOT)?.executing};
    });
  }
  function summons(j,ctx,now){
    const data=modules.cfg, placed=[], scrolls=[], vortexes=[], pools=[];
    let decoyLeft=0;
    for(const e of ctx?.pickupSummons||[]){
      const c=e.compSummon;
      if(!c || !alive(e))continue;
      if(DECOY_BODIES.has(c.summonId)){
        const end=e.compSkillAssistant?.allSkills?.get(DECOY_END);
        decoyLeft=Math.max(decoyLeft,end?end.cd-end.cdTimer:Infinity);
        continue;
      }
      const row=data.SkillCfg.getById(c.skillId), id=row?.sourceBookId||row?.bookId, x=e.transform?.position?.x;
      if(id===VORTEX)vortexes.push(x);
      const recipe=e.compSkillAssistant?.typeSkills?.get(data.SkillType.ACTIVE)?.[0];
      if(id===STAGE_SCROLL)scrolls.push({x,nextIn:recipe?recipe.cd-recipe.cdTimer:undefined});
      if(id===POOL && Number.isFinite(recipe?.cd-recipe?.cdTimer))pools.push(recipe.cd-recipe.cdTimer);
      if(!STAGE_CONTROL[id])continue;
      if(!Number.isFinite(recipe?.cd) || !Number.isFinite(recipe.cdTimer))continue;
      // 刚出手、还没落到怪身上的那一段，算作马上命中；否则会对同一只怪再补一本。
      const lead=STAGE_CONTROL[id].lead, flying=recipe.executing || recipe.cd>0 && recipe.cdTimer<lead+0.5;
      placed.push({id,x,nextIn:flying?0:Math.max(0,recipe.cd-recipe.cdTimer)+lead});
    }
    // 第一个万尸瀑放下后多久开始走 20 秒一轮：第二个要按这个延迟对准。
    const pool=j.stage.boostCasts[POOL];
    if(j.stage.poolLag===undefined && pool?.length===1 && pools.length===1 && now-pool[0]>3 && now-pool[0]<20){
      const lag=(now-pool[0]+pools[0])%20;
      j.stage.poolLag=lag<=3?lag:null;
    }
    j.stage.recent=j.stage.recent.filter(r=>now-r.at<=STAGE_CONTROL[r.id].lead+0.5);
    for(const r of j.stage.recent)placed.push({id:r.id,x:r.x,nextIn:0});
    const decoyIn=Math.min(Infinity,...j.stage.decoyCasts.map(t=>{
      const dt=now-t-DECOY_FIRST;
      return dt<=0?-dt:(DECOY_EVERY-dt%DECOY_EVERY)%DECOY_EVERY;
    }));
    return {placed,scrolls,vortexes,pools,poolLag:j.stage.poolLag??undefined,decoyLeft:Math.max(0,decoyLeft),decoyIn};
  }
  function read(j,{w,ctx,hero,now}){
    const found=monsters(j,ctx,hero);
    return {monsters:found,elites:elites(j,w),decoyCasts:j.stage.decoyCasts,vortexCasts:j.stage.vortexCasts,galeCasts:j.stage.galeCasts,boostCasts:j.stage.boostCasts,...summons(j,ctx,now)};
  }
  return {start,confirm,read,monsters};
}
