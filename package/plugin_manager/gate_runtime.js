// 堵门只接管玩家手动进入的本地战斗（鬼门关 6、诡道深渊 27），不进退场、不换装、不追残怪。
// 手牌读取与施放走 pve_ui.js，预测、合成、鬼仆读数与回执走 pve_hand.js；每场按 world 与本方 heroIndex 新建状态。
// 鬼门关 6、诡道深渊 27、钟馗伏魔普通版（subdue=10，25 关）。进阶无尽版 advSubdue=11 不接管。
const GATE_TYPES=[6,27,10];
// 主线推关（1）共用这里的手牌、施放和回执，只换决策和战场读数。由调用方按开关决定是否接管。
const STAGE_GATE_TYPES=[1];
// 本地演练用的我方阵容。只取离线开局需要的字段，不含名字头像。
function gateSnapshot(w){
  const raw=w.options.battleData?.toJSON?.();
  if(!raw)return null;
  const {leftTeam,type,stageId,version,randomSeed,options,maxRound}=raw;
  if(!leftTeam?.roleId || !Object.keys(leftTeam.team||{}).length)return null;
  const {name,headImg,...team}=leftTeam;
  const o=w.options;
  return {leftTeam:team,type,stageId,version,randomSeed,options,maxRound,serverOpenDay:o.serverOpenDay,
    boostAddition:o.boostAddition,stage:o.stageConfig?.id,hardLevel:o.hardLevel,seasonStageId:o.seasonStageId,
    savedAt:Date.now()};
}
// 彼岸花：放在主角身前。游戏会把落点收到允许的最左位置（约 80）。
const FLOWERS=new Set([61000,61100,61200]), FLOWER_POINT={x:0,y:0};
function createGateRuntime(g,modules,cc,lineType){
  const active=x=>!!x && (x.node||x).activeInHierarchy!==false;
  const ui=createPveUi(), hand=createPveHand();
  const stage=typeof createStageReader==='function'?createStageReader(modules):null;
  const log=stage && typeof createStageLog==='function'?createStageLog(g,modules):null;
  const ignored=['Debug','MoveDebug','TipsUI','PowerUp','FightPowerUp','GuideUI'];
  const alive=e=>!!e && e.isValid!==false && !e.compDead && !e.compDestroy;
  const round=(n,d=2)=>Number.isFinite(n)?+n.toFixed(d):n;
  function report(stage,data){
    if(!g.console || typeof g.console.info!=='function')return;
    try{g.console.info('[plugin.diagnostic]',JSON.stringify({version:1,stage,wallTime:Date.now(),...data}));}
    catch(e){console.error('[自动堵门] 日志失败',e);}
  }
  function open(b){
    const w=b.world, type=w.options.battleData.type;
    const drill=g.__e0e1GateDrill?.world===w;
    const j={world:w,type,hero:b.heroIndex,logic:b.logic,used:new Map(),trace:[],events:[],drill,
      cuts:new WeakSet(),cutCount:0,books:0,cards:0,petUses:0,waitSince:new Map(),
      stats:{samples:0,occupied:0,fullLoss:0,idleLongest:0,idleReason:null,lastSample:-Infinity}};
    if(STAGE_GATE_TYPES.includes(type)){j.types=STAGE_GATE_TYPES;stage.start(j);log?.open(j);}
    j.offDraw=hand.track(j,w,modules.types?.ECardAddType?.time??2);
    j.onResult=(world,result)=>{if(world===w || world==null){j.result={win:!!result?.isWin,t:w.battleTime.battleTime};log?.end(j,j.result.win,'结算');}};
    w.battleSignal.battleResultSignal?.on?.(j.onResult,j);
    if(!drill){
      try{
        const snap=gateSnapshot(w);
        if(snap)(g.__e0e1GateSnapshots??={})[type]=snap;
      }catch(e){console.warn('[自动堵门] 本地阵容未保存',e);}
    }
    report('gate-bind',{type,drill,stageId:w.options.stageConfig?.id,hero:j.hero});
    return j;
  }
  function summary(j){
    const w=j.world, st=j.stats, logic=j.logic;
    const books={};
    for(const [id,n] of j.used)books[id]=n;
    return {type:j.type,drill:j.drill,stageId:w.options.stageConfig?.id,time:round(w.battleTime?.battleTime),
      hand:logic?.cardCountForLimit,capacity:logic?.cardMaxCount,avgHand:st.samples?round(st.occupied/st.samples):null,
      merges:w.statistics?.get?.('CardMergeTotal',0)??null,fullLoss:st.fullLoss,timedDraws:j.timedDraws,
      energy:logic?[1,2,3,4].map(e=>logic.cardScore?.get(e)||0):null,books,bookCasts:j.books,cardCasts:j.cards,
      petUses:j.petUses,petWarning:j.petWarning||null,idleLongest:round(st.idleLongest),idleReason:st.idleReason,
      cuts:j.cutCount,result:j.result||null,stopped:j.stopReason||null,
      accuracy:j.accuracy?.map(a=>a.n?a.hits+'/'+a.n:'无样本'),maxWave:w.statistics?.get?.('MaxWave',0)??null};
  }
  // 关开关、换世界、换本方或解绑时调用：撤监听、写本场摘要，状态整块丢弃。
  function close(b,reason='解绑'){
    const j=b.gate;
    if(!j)return;
    b.gate=null;
    j.offDraw?.();
    log?.close(j,reason);
    try{j.world.battleSignal.battleResultSignal?.off?.(j.onResult,j);}catch(_){}
    report('gate-summary',{reason,...summary(j)});
  }
  function confirm(b,id,uid){
    const j=b.gate;
    if(!j)return;
    const book=modules.cfg.SkillBookCfg?.getById?.(id);
    if(book?.type===2){j.used.set(id,(j.used.get(id)||0)+1);j.books++;}
    else j.cards++;
    log?.confirm(j,id,book?.type===2,!!j.pending && (j.pending.uid!=null?j.pending.uid===uid:j.pending.id===id));
    if(j.stage)stage.confirm(j,id,j.world.battleTime.battleTime,j.pending?.id===id?j.stage.aim:undefined);
    j.events.push([j.world.battleTime.battleTime,id,uid]);
    if(j.pending && (j.pending.uid!=null?j.pending.uid===uid:j.pending.id===id))j.pending=null;
  }
  function stop(j,reason){
    j.stopped=true;
    j.stopReason=reason;
    console.warn('[自动堵门] '+reason);
    log?.note(j,'stop',{reason});
    report('gate-stop',{reason,...summary(j)});
  }
  // 鬼门关：只处理当前世界真实出现的斩杀线。原生自动斩杀时不接管；每个目标最多斩杀一次。
  // 返回 true 表示本帧停止一般输出。深渊不进入此分支。
  function finishLine(j,b,page,root){
    const w=j.world;
    const line=(j.line && j.line.world===w)?j.line:(j.line=page.battleWorldView?.bossLineCut || root.getComponentInChildren?.(lineType));
    if(line?.isShowLine && line.world===w){
      const boss=line.bossEntity;
      if(alive(boss) && !j.cuts.has(boss) && !line.isAutoCut && !line.finishCut && active(line.node_guide)){
        j.cuts.add(boss);
        j.cutCount++;
        j.trace.push({kind:'cut',t:w.battleTime.battleTime});
        w.battleSignal.cutBossLine.dispatch(boss);
        report('gate-cut',{type:j.type,time:round(w.battleTime.battleTime),count:j.cutCount});
      }
      return true;
    }
    // 斩杀后的目标还没死透就等自然结算；目标消失、换目标后恢复一般输出。
    const pending=b.ghostGate?.waitDie;
    return alive(pending) && j.cuts.has(pending);
  }
  function tick(b){
    const w=b.world,type=w.options.battleData.type;
    if(!(GATE_TYPES.includes(type) || stage && STAGE_GATE_TYPES.includes(type))||w.options.isReplay||w.battleTime.isSkipping)return;
    let j=b.gate;
    if(j && (j.world!==w || j.hero!==b.heroIndex || j.logic!==b.logic)){close(b,'战场或本方变化');j=null;}
    j=b.gate??=open(b);
    const wall=Date.now();
    if(j.log && !(wall<j.logNext)){
      j.logNext=wall+130;
      const at=w.battleTime.battleTime, hero=w.getHeroByHeroIndex(j.hero);
      const ctx=modules.context && w.sceneEntity?.getComponent?.(modules.context.CompBattleContext);
      log.watch(j,at,ctx,hero,()=>stage.monsters(j,ctx,hero));
    }
    if(j.stopped || wall<j.next || j.last===w.battleTime.battleTime)return;
    j.next=wall+130;
    const now=j.last=w.battleTime.battleTime;
    hand.measure(j,now);
    const pages=Object.values(g.UIManager?.ins?.viewParams||{});
    const page=pages.find(v=>v.showing && v.ui?.battleWorld===w && v.ui.view?.cardComp)?.ui;
    // 常驻引导页可能与战斗同时存在，不因它停机；真正的弹窗、加载和手动拖牌时让出控制。
    if(!page || page.magicWeaponCallPausing || pages.some(v=>v.loading || (v.showing &&
       v.ui!==page && !ignored.includes(v.cfg?.id))))return;
    const root=w.getLayerRoot(),comp=page.view.cardComp,logic=comp.cardLogic;
    if(root && logic===b.logic && ui.manual(w,comp))j.trace.push({kind:'auto_off',t:now});
    if(!root || logic!==b.logic || ui.blocked(comp,g.UIManager.ins,modules.types) || comp.inChanging || comp.node_autoTips?.active)return;
    if(j.drill && g.__e0e1GateDrill.speed>0 && w.battleTime.timeScale!==g.__e0e1GateDrill.speed){
      w.battleTime.timeScale=g.__e0e1GateDrill.speed;w.battleTime.baseTimeScale=g.__e0e1GateDrill.speed;
    }
    // 满手错过定时抽牌：倒计时重置时本场没有对应的定时入手。
    const drawIn=logic.curCardCountDown;
    if(Number.isFinite(j.lastDrawIn) && drawIn>j.lastDrawIn+0.5 && j.lastOccupied>=j.lastCapacity &&
       !(j.timedAt>j.lastPollAt-1e-6)){
      j.stats.fullLoss++;
      j.trace.push({kind:'full_loss',t:now});
    }
    j.lastDrawIn=drawIn;j.lastOccupied=logic.cardCountForLimit;j.lastCapacity=logic.cardMaxCount;j.lastPollAt=now;
    hand.petReceipt(j,comp,w,modules.energy,now);
    if(type===6 && finishLine(j,b,page,root))return;
    if(j.pending){
      const p=j.pending;
      if(wall-p.at>5000)stop(j,(p.uid!=null?'手牌 UID '+p.uid:'天书 '+p.id)+' 5 秒未确认，已停止本场出牌（当前手牌 '+
        logic.cardList?.map(c=>c.cardId).join('/')+'）');
      return;
    }
    decide(j,comp,logic,now);
  }
  // 推关落点：控制书跟目标；遣将阵和黄天令放同一处，被吸住的近身怪才撞得到真身；
  // 伤害书先对准吞生药炉（会给别的怪回血），再放在最靠前的怪身上。
  function stagePoint(action,snap){
    const clamp=x=>({x:Math.max(30,Math.min(1000,x)),y:120});
    if(action.target!=null)return clamp(action.point.x);
    if(action.id===STAGE_DECOY || action.id===VORTEX)return clamp(snap.door?doorX(action.id):OPEN_X);
    // 带了风煞阵时怪都堵在门口，常驻的伤害书也集中放门口。
    if(snap.door)return clamp(doorX(action.id));
    // 没带风煞阵时怪后期也大多被控在门口。万尸瀑常驻又最吃位置，不跟着某一只怪放。
    if(action.id===POOL)return clamp(doorX(POOL));
    const front=snap.monsters.filter(m=>m.inRange).sort((a,b)=>/吞生药炉$/.test(b.name)-/吞生药炉$/.test(a.name) || (b.elite-a.elite) || a.x-b.x)[0];
    return front?clamp(front.x):null;
  }
  function decide(j,comp,logic,now){
    const w=j.world, type=j.type, {helper}=modules, data=modules.cfg;
    const spawn=helper.getBattleDefaultMonsterPos(type);
    if(!Number.isFinite(spawn))return;
    const sx=Math.max(30,Math.min(1000,spawn-45));
    const point={x:sx,y:120};
    const fix=(skill,p=point)=>helper.battleSkillViewIndicatorFixBattlePos(new cc.Vec2(p.x,p.y),skill);
    const hero=w.getHeroByHeroIndex(j.hero),pet=w.getPetByHeroIndex?.(j.hero);
    const attached=id=>[pet,hero].some(e=>e?.compSkillAssistant?.allSkills?.has(id) ||
      Array.from(e?.compPassiveAssistant?.passiveEffects?.values?.()||[]).some(effect=>
        effect.skillContext?.shareData?.skillCfg?.id===id || effect.cfg?.id===id));
    const {books,cards}=ui.read(j,comp,modules,data,point,fix,null,attached);
    for(const c of cards)if(FLOWERS.has(c.id)){c.flower=true;c.point=FLOWER_POINT;}
    const energy=[1,2,3,4].map(e=>logic.cardScore.get(e)||0);
    const affordable=b=>b.cost.every((n,i)=>n<=energy[i]);
    // 出怪口落点不合法时只在入口附近换几个候选点，不跟漏怪满场移动。
    const limited=logic.checkSpecialCardUseMax?.();
    for(const b of books){
      if(b.ready || limited || (b.cd??0)>0 || b.item?.blockTime>0 || !affordable(b) || !b.skill)continue;
      for(const p of [{x:sx,y:180},{x:Math.max(30,sx-80),y:120},{x:Math.max(30,sx-80),y:180}]){
        if(logic.canUseSpecialCard(b.id,b.skill,fix(b.skill,p))){b.point=p;b.ready=true;break;}
      }
    }
    for(const b of books){
      const blocked=!(b.ready && affordable(b)) && ((b.cd??0)>0?b.cd<=3:!affordable(b));
      if(!blocked)j.waitSince.delete(b.id);
      else if(!j.waitSince.has(b.id))j.waitSince.set(b.id,now);
      b.waiting=j.waitSince.has(b.id)?now-j.waitSince.get(b.id):0;
    }
    const ctx=modules.context && w.sceneEntity?.getComponent?.(modules.context.CompBattleContext);
    const living=ctx?.pickupMonsters?.filter(e=>!e.compDead && !e.compWaitDead);
    const monsters=living?.length;
    const nearest=Math.min(...(living||[]).map(e=>e.transform?.position?.x).filter(Number.isFinite));
    const {lead,energy:petEnergy}=hand.pet(j,{w,comp,logic,data,energyType:modules.energy,hero,now,minTime:2});
    const mergeStalled=hand.merge(j,comp,now,modules.types,helper);
    const prediction=hand.forecast(j,logic,data,helper);
    const depth=hand.depth(j,prediction,j.drill);
    const near=hand.near(j,w.battleTime.timeScale);
    const step=0.1*(w.battleTime.timeScale||1);
    const snap={type,mode:'gate',localPve:true,running:true,targetable:true,monsters,nearest,
      books,cards:cards.filter(c=>!c.artifact),energy,occupied:logic.cardCountForLimit,capacity:logic.cardMaxCount,
      drawIn:logic.curCardCountDown,preview:logic.cardDrawRuntime?.forceCardId?.[0],
      lookahead:depth>1?prediction.slice(0,depth):undefined,mergeStalled,
      pendingDrawBoost:hand.boost(j,now,step),lead:lead.id?lead:undefined,
      actionSeconds:near,drawMargin:near*2+1/32};
    if(j.stage)Object.assign(snap,{mode:'stage',now,door:books.some(b=>b.id===GALE)},stage.read(j,{w,ctx,hero,now}));
    const action=j.stage?planStageStep(snap):planPveStep(snap);
    if(j.stage && action.action==='book'){
      const b=books.find(x=>x.id===action.id), p=stagePoint(action,snap);
      // 目标脚下放不了就用出怪口的默认落点，不空等。
      if(p && logic.canUseSpecialCard(b.id,b.skill,fix(b.skill,p)))b.point=p;
      action.point=b.point;
      j.stage.aim=b.point?.x;
    }
    if(j.stage)log?.decide(j,snap,action);
    if(action.action==='wait' && action.reason==='留牌或等冷却'){
      const artifact=cards.find(c=>c.artifact);
      if(artifact)Object.assign(action,{action:'card',uid:artifact.uid,reason:'法器'});
    }
    // 统计：手牌占用、最长“有书可放却没放”的时间与原因。
    const st=j.stats;
    st.samples++;st.occupied+=snap.occupied;
    if(books.some(b=>b.ready && b.point && affordable(b)) && action.action!=='book'){
      if(st.idleSince==null)st.idleSince=now;
      if(now-st.idleSince>st.idleLongest){st.idleLongest=now-st.idleSince;st.idleReason=action.reason;}
    }else st.idleSince=null;
    if(action.action!=='wait' || now-st.lastSample>=1){
      j.trace.push({kind:'decision',t:round(now),action:action.action,id:action.id,uid:action.uid,reason:action.reason,target:action.target,
        hand:snap.occupied,capacity:snap.capacity,drawIn:round(snap.drawIn),energy,depth,prediction});
      if(j.trace.length>400)j.trace.splice(0,j.trace.length-400);
      st.lastSample=now;
    }
    if(now-(j.lastReport??-Infinity)>=15){
      j.lastReport=now;
      report('gate-sample',{...summary(j),reason:action.reason,...(j.stage && {push:{elites:snap.elites,
        decoys:snap.decoyCasts.length,vortexes:snap.vortexCasts.length,gales:snap.galeCasts.length,scrolls:snap.scrolls.length,decoyLeft:round(snap.decoyLeft),placed:snap.placed.map(p=>[p.id,round(p.nextIn)]),
        targets:snap.monsters.filter(m=>m.elite).slice(0,8).map(m=>[m.name,round(m.x,0),round(m.iceLeft),round(m.stunLeft)])}}),
        cards:cards.map(c=>c.id),ready:books.filter(b=>b.ready).map(b=>b.id),waiting:books.filter(b=>b.waiting>0).map(b=>[b.id,round(b.waiting,1)])});
    }
    if(action.fine)j.next=0;
    if(action.action==='wait')return;
    if(action.action==='pet'){
      if(!petEnergy)return;
      hand.castPet(j,w,lead,petEnergy,now);
      return;
    }
    if(!ui.send(j,comp,action,cards,books,modules,point)){
      if(!j.pending)log?.note(j,'refused',{id:action.id,uid:action.uid,why:action.reason});
      j.next=Date.now()+500;
    }
  }
  function status(b){
    const j=b?.gate;
    return j?summary(j):null;
  }
  return {tick,confirm,close,status};
}
