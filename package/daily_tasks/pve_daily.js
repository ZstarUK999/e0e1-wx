// 日常里的鬼门关开战、诡道深渊、钟馗伏魔普通版（25 关）：只负责进场、结算返回和领奖，
// 战斗里的出牌、天书、鬼仆由自动堵门接管。只在日常自己进的这一局生效，不需要玩家打开
// 「PVE辅助 → 自动堵门」（那个开关只管手动进场的对局）。
// 每次只开一局；进场前按游戏实时数据复核，状态变了就不点。
function createPveDailyRuntime(g,h,{mod,bound,active,legionHall,legionBuild,closePage,settleRewards}){
  const KINDS={
    // landing：结算返回后游戏自己打开的页面；等它打开再回大厅，免得回完大厅它又冒出来。
    legion:{type:6,battle:'LegionWarBattleUI',result:'LegionWarResultUI',name:'鬼门关',landing:'LegionBattleUI'},
    abyss:{type:27,battle:'SStageBattleUI',result:'SStageBattleResultUI',name:'诡道深渊',landing:'SeasonStageUI'},
    zhongkui:{type:10,battle:'SubdueBattleUI',result:'SubdueBattleResultUI',name:'钟馗伏魔',landing:'HyakkiUI'}
  };
  const DAY=86400000, BJ=8*3600000;
  const fail=(message,status='uncertain')=>{throw Object.assign(new Error(message),{status});};
  const open=c=>c && h.ui().findOpen(c);
  const cfg=()=>h.configuration().cfg;
  const defs=()=>h.configuration().defs;
  let current=null, clockModule=null;
  async function serverNow(){
    if(!clockModule)clockModule=(await g.System.import('chunks:///_virtual/date-util.ts')).default;
    const t=Number(clockModule?.serverTime);
    return t>0?t:Date.now();
  }
  async function page(name){
    const b=await h.battleCfg();
    return b[name] || cfg()[name];
  }
  function assist(){return g.__e0e1BattleAssist;}
  // 先接管再点挑战：堵门模块加载失败时不进场，不白费次数。
  async function takeGate(){
    try{
      const runtime=await g.__e0e1PluginRuntime.ensure('battle_assist');
      await runtime.holdGate(true);
    }catch(e){releaseGate();fail('自动堵门加载失败，未进场：'+(e.message||e),'rejected');}
  }
  function releaseGate(){
    assist()?.holdGate?.(false)?.catch?.(e=>g.console?.error?.('[堵门日常] 归还自动堵门失败',e));
  }

  // ── 鬼门关 ──
  // 阶段时间以开放当天北京时间 0 点为基准加配置分钟数，与鬼门关页面上显示的时间一致。
  function legionTimes(m){
    const preview=m.legionWarPreview, c=m.getLegionWarCfg?.();
    const start=Number(preview?.startTime)||0;
    if(!start || !c)return null;
    const base=Math.floor((start+BJ)/DAY)*DAY-BJ;
    const at=minutes=>(base+60000*Number(minutes))/1000;
    return {battle_start:at(c.battleStartTime),battle_end:at(c.battleEndTime),show_end:at(c.endShowTime)};
  }
  function legionState(){
    const m=mod('LEGIONBATTLE'), S=defs().EActivityStateType, preview=m.legionWarPreview;
    if(!(Number(g.ROLE.legion?.legionId)>0) || !preview || !(Number(preview.id)>0))return {phase:'none'};
    const state=Number(m.getLegionWarState());
    const phase={[S.none]:'none',[S.prepare]:'prepare',[S.start]:'start',[S.reward]:'reward',[S.end]:'end'}[state] || 'none';
    const war=g.ROLE.legionWar||{};
    return {phase,war_id:Number(preview.id),bye:!!m.isBye?.(),fought:Number(war.battleNumDay)||0,
      result_claim:!!m.hasResultRed?.(),rank_claim:!!m.hasRankRewardRed?.(),...(legionTimes(m)||{})};
  }
  async function legionPage(){
    const c=cfg(), m=mod('LEGIONBATTLE');
    const existing=open(c.LegionBattleUI);
    if(existing)return existing;
    const hall=await legionHall();
    await legionBuild(hall,2);
    await h.wait(()=>open(c.LegionBattleUI) || (c.LegionConditionTipUI && open(c.LegionConditionTipUI)),'鬼门关页面未打开');
    if(c.LegionConditionTipUI && open(c.LegionConditionTipUI)){await closePage(c.LegionConditionTipUI);fail('鬼门关未满足参与条件','rejected');}
    const screen=await h.waitPage(c.LegionBattleUI,'鬼门关页面未打开',s=>!!s.view?.button_enter_battle);
    await h.wait(()=>m.getLegionWarDataSync(),'鬼门关战场数据未加载');
    return screen;
  }
  async function legionStart(a){
    const m=mod('LEGIONBATTLE'), S=defs().EActivityStateType, c=cfg();
    if(m.isBye?.())return {state:'skip',message:'鬼门关本轮轮空'};
    const screen=await legionPage();
    if(Number(m.getLegionWarState())!==S.start)return {state:'skip',message:'鬼门关不在开战阶段'};
    if(!(Number(m.getMyTowerId())>0))return {state:'skip',message:'未镇守任意分路，无法开战'};
    if((Number(g.ROLE.legionWar?.battleNumDay)||0)>0)return {state:'skip',message:'今天已打过鬼门关'};
    await bound(screen.view.button_enter_battle,'进入战场按钮');
    await h.click(screen.view.button_enter_battle);
    const start=await h.waitPage(c.LegionBattleStartUI,'鬼门关开战页未打开',p=>p.stageList?.length>0 && !!p.view?.btn_fight);
    // 最高难度：配置里最后一档（当前为 40105）。和玩家点难度列表一样只改选中项。
    const last=start.stageList.length-1;
    if(start.selectId!==last){start.selectId=last;start.view.list_diff.numItems=start.stageList.length;}
    const stage=start.stageList[last]?.stageId;
    if((Number(g.ROLE.legionWar?.battleNumDay)||0)>0 || Number(m.getLegionWarState())!==S.start)fail('开战前状态变化，未点击','rejected');
    await bound(start.view.btn_fight,'挑战按钮');
    await takeGate();
    begin('legion',{stage,label:'难度'+(last+1)+'（'+stage+'）'});
    await h.click(start.view.btn_fight,{waitCompletion:false});
    return {state:'running',stage};
  }
  async function legionReward(){
    const m=mod('LEGIONBATTLE'), d=defs(), c=cfg();
    const got=[];
    if(!m.hasResultRed?.() && !m.hasRankRewardRed?.())return {state:'done',message:'没有可领的鬼门关奖励',claimed:got};
    const screen=await legionPage();
    if(m.hasResultRed?.()){
      await bound(screen.view.button_reward,'鬼门关奖励按钮');
      await h.click(screen.view.button_reward);
      const reward=await h.waitPage(c.LegionBattleRewardUI,'鬼门关奖励页未打开',p=>!!p.view);
      const button=await h.wait(()=>[reward.view.node_rwd_win,reward.view.node_rwd_loose]
        .map(n=>n?.activeInHierarchy && n.getChildByName('btn_reward')).find(b=>b?.activeInHierarchy),'阴司奖励按钮未显示');
      const Button=h.configuration().Button;
      const control=button.getComponent?.(Button) || button;
      const response=await h.observe([d.LegionWarService.getResultReward],()=>h.click(control,{waitCompletion:false}),()=>!m.hasResultRed());
      await settleRewards(response);
      await closePage(c.LegionBattleRewardUI);
      got.push('阴司奖励');
    }
    if(m.hasRankRewardRed?.()){
      const again=await legionPage();
      await bound(again.view.button_rank,'鬼门关排行按钮');
      await h.click(again.view.button_rank);
      const rank=await h.waitPage(c.LegionBattleRankUI,'鬼门关排行页未打开',p=>active(p.view?.btn_getReward));
      await bound(rank.view.btn_getReward,'排名奖励按钮');
      const response=await h.observe([d.LegionWarService.getWarRankReward],()=>h.click(rank.view.btn_getReward,{waitCompletion:false}),()=>!m.hasRankRewardRed());
      await settleRewards(response);
      await closePage(c.LegionBattleRankUI);
      got.push('排名奖励');
    }
    await h.home();
    return {state:'done',message:got.length?'已领'+got.join('、'):'没有可领的鬼门关奖励',claimed:got};
  }

  // ── 诡道深渊 ──
  // 先把所有能打的关卡打到 1 星，再打 2 星、3 星；已通关的难度游戏不让再打。
  function abyssTarget(m){
    const areas=m.getSeasonStageAreaList();
    for(let index=0;index<3;index++)
      for(const area of areas){
        if(!area.unlock)continue;
        for(const stage of area.seasonStageInfoList){
          if(!stage.unlock)continue;
          const level=stage.seasonStageLevelInfoList[index];
          if(level && level.unlock && !level.pass)return {area,stage,level,index};
        }
      }
    return null;
  }
  function abyssState(){
    const m=mod('SEASON_STAGE');
    if(!m?.isOpen?.())return {open:false};
    const t=abyssTarget(m);
    return {open:true,ticket:Number(m.gdSeasonStage.ticket)||0,stars:m.getCurTotalStar(),total:m.getTotalStar(),sweep:sweepInfo(m),gold:Number(g.ROLE?.diamond)||0,
      target:t && {stage:t.level.stagePointId,season_stage:t.stage.seasonStageId,area:t.area.seasonStageAreaId,star:t.index+1}};
  }
  async function abyssStart(a){
    const m=mod('SEASON_STAGE'), c=cfg();
    if(!m?.isOpen?.())return {state:'skip',message:'诡道深渊未开放'};
    if(!(Number(m.gdSeasonStage.ticket)>=1))return {state:'skip',message:'挑战券已用完'};
    const t=abyssTarget(m);
    if(!t)return {state:'skip',message:'没有可挑战的关卡'};
    if(a.stage && t.level.stagePointId!==a.stage)fail('目标关卡已变化，未点击','rejected');
    // 主界面赛季入口 → 赛季主页（入口靠触点命中，游戏自己调 onBtnSeasonPveClick）→ 深渊地图 → 关卡详情。
    await h.home();
    const main=open(c.MainUI);
    if(!active(main?.view?.button_season))fail('赛季入口未显示','rejected');
    await h.click(await bound(main.view.button_season,'赛季入口'));
    const gather=await h.waitPage(c.SeasonMainGatherUI,'赛季主页未打开');
    gather.onBtnSeasonPveClick();
    await h.waitPage(c.SeasonStageUI,'诡道深渊页面未打开');
    // 地图关卡节点的点击回调就是用关卡信息打开详情页。
    h.ui().open(c.SeasonStagePreviewUI,t.stage);
    const preview=await h.waitPage(c.SeasonStagePreviewUI,'关卡详情未打开',p=>!!p.view?.btn_challenge && p.seasonStageInfo===t.stage);
    if(preview.selectIdx!==t.index || preview.pendingDifficulty)await preview.selectLevel(t.index);
    await h.wait(()=>preview.selectIdx===t.index && !preview.pendingDifficulty,'难度页签未切换');
    const level=t.stage.seasonStageLevelInfoList[preview.selectIdx];
    await takeGate();
    if(level!==t.level || !level.unlock || level.pass || !(Number(m.gdSeasonStage.ticket)>=1))fail('挑战前状态变化，未点击','rejected');
    await bound(preview.view.btn_challenge,'挑战按钮');
    begin('abyss',{stage:level.stagePointId,label:t.stage.seasonStageId+' '+(t.index+1)+'星（'+level.tabDesc+'）',ticket:Number(m.gdSeasonStage.ticket)});
    await h.click(preview.view.btn_challenge,{waitCompletion:false});
    return {state:'running',stage:level.stagePointId,star:t.index+1};
  }

  // 扫荡：先用完每天的免费次数，再按设置做金币扫荡（价格取游戏配置，当前 200/400/600 黄金），
  // 每次点之前确认余额扣掉价格后仍不低于保留黄金。
  function sweepInfo(m){
    const c=Object.values(h.configuration().data||{}).find(x=>x?.config && 'SeasonStageSweepCost' in x.config)?.config||{};
    const gd=m.gdSeasonStage, costs=c.SeasonStageSweepCost||[];
    return {free:Math.max(0,(Number(c.SeasonStageSweep)||0)-(Number(gd.sweepFree)||0)),bought:Number(gd.sweepBuy)||0,
      costs,next:costs[Number(gd.sweepBuy)||0],available:!!m.getNowSweepInfo()};
  }
  async function abyssSweep(a){
    const m=mod('SEASON_STAGE'), c=cfg(), d=defs();
    if(!m?.isOpen?.())return {state:'skip',message:'诡道深渊未开放'};
    const paid=Math.max(0,Number(a.paid)||0), reserve=Math.max(0,Number(a.gold_reserve)||0);
    const service=Object.values(d).find(x=>typeof x?.sweepStage==='function')?.sweepStage;
    if(!service)fail('扫荡请求入口未解析','rejected');
    let free=0, bought=0, stop='';
    let sweep=null;
    const gold=()=>Number(g.ROLE?.diamond)||0;
    for(let i=0;i<12;i++){
      const s=sweepInfo(m);
      if(!s.available){stop='当前没有可扫荡的关卡';break;}
      const useFree=s.free>0;
      if(!useFree){
        if(bought>=paid){stop=paid?'金币扫荡已达设定次数':'不做金币扫荡';break;}
        if(s.next==null){stop='金币扫荡次数已用完';break;}
        if(gold()-Number(s.next)<reserve){stop='黄金低于保留值，未扫荡';break;}
      }
      if(!sweep){
        await h.home();
        const main=open(c.MainUI);
        await h.click(await bound(main.view.button_season,'赛季入口'));
        const gather=await h.waitPage(c.SeasonMainGatherUI,'赛季主页未打开');
        gather.onBtnSeasonPveClick();
        const stage=await h.waitPage(c.SeasonStageUI,'诡道深渊页面未打开',p=>!!p.view?.btn_sweep);
        await h.click(await bound(stage.view.btn_sweep,'扫荡按钮'));
        sweep=await h.waitPage(c.SeasonStageSweepUI,'扫荡页未打开',p=>!!p.view?.item_now?.btn_sweep);
      }
      const item=sweep.view.item_now;
      if(!item.canSweep){stop='扫荡按钮不可用';break;}
      const before=useFree?Number(m.gdSeasonStage.sweepFree):Number(m.gdSeasonStage.sweepBuy);
      const response=await h.observe([service],()=>h.click(item.btn_sweep,{waitCompletion:false}),
        ()=>(useFree?Number(m.gdSeasonStage.sweepFree):Number(m.gdSeasonStage.sweepBuy))>before);
      await settleRewards(response);
      if(useFree)free++;else{bought++;h.log('诡道深渊：金币扫荡 1 次（'+s.next+' 黄金）');}
    }
    if(sweep)await closePage(c.SeasonStageSweepUI);
    if(free||bought)await h.home();
    return {state:'done',free,bought,message:'扫荡：免费 '+free+' 次，金币 '+bought+' 次'+(stop?'（'+stop+'）':'')};
  }

  // ── 钟馗伏魔普通版 ──
  // 三条词条树各选到当前能选的最高一级（与点最后一个已解锁词条相同），保存后游戏自己开普通版 25 关。
  function zhongkuiState(){
    const m=mod('HYAKKI'), hy=m?.hyakki;
    if(!m?.isUnlock?.() || !hy)return {open:false};
    return {open:true,state:Number(m.getHyakkiState()),boss:!!m.isBossStage(),can_open_boss:!!m.canOpenBoss(),
      cycle:String(hy.startTime),end:Number(hy.endTime)/1000,point:Number(hy.point)||0,claimable:!!m.isCanClaimRed()};
  }
  async function zhongkuiStart(a){
    const m=mod('HYAKKI'), c=cfg();
    const s=zhongkuiState();
    if(!s.open || s.state!==2)return {state:'skip',message:'钟馗伏魔不在挑战期'};
    if(s.boss || s.can_open_boss)return {state:'skip',message:'普通版积分已满，不解封进阶'};
    if(a.cycle && a.cycle!==s.cycle)fail('伏魔轮次已变化，未点击','rejected');
    const method=await h.open(c.GameMethod);
    await bound(method.view.btn_hyakki,'钟馗伏魔入口');
    await h.click(method.view.btn_hyakki);
    const screen=await h.waitPage(c.HyakkiUI,'钟馗伏魔页面未打开',p=>active(p.view?.button_fight));
    if(m.isBossStage() || m.canOpenBoss())fail('伏魔状态变化，未点击','rejected');
    await bound(screen.view.button_fight,'选择难度按钮');
    await h.click(screen.view.button_fight);
    const edit=await h.waitPage(c.HyakkiNewBuffUI,'难度选择页未打开',p=>p.canDoModify && active(p.view?.btn_save_and_go) && p.allBuffTypeCfgs?.length);
    const max=Number(m.hyakki.maxPoints)||0;
    const picked=edit.allBuffTypeCfgs.map((list,i)=>{
      const best=[...list].reverse().find(b=>m.isHyakkiEditUnlock(b.id,max));
      if(best && edit.currentMaxBuffIdx[i]!==best.id)edit.currentMaxBuffIdx[i]=best.id;
      return best?best.id:edit.currentMaxBuffIdx[i];
    });
    edit.refreshView();
    const score=edit.allSelectedBuffCfgs.reduce((n,b)=>n+b.num,0);
    if(!(score>0))fail('词条难度为 0，未开战','rejected');
    await bound(edit.view.btn_save_and_go,'保存并挑战按钮');
    await takeGate();
    begin('zhongkui',{stage:m.hyakkiCfg.stageId[0],label:'难度 '+score,score,picked,cycle:s.cycle});
    await h.click(edit.view.btn_save_and_go,{waitCompletion:false});
    return {state:'running',score,picked};
  }
  async function zhongkuiReward(){
    const m=mod('HYAKKI');
    if(!m?.isCanClaimRed?.())return {state:'done',message:'没有可领的伏魔积分奖励'};
    const d=defs();
    // 与伏魔页积分条上的领取按钮相同：一次领完已达标的各档。
    const response=await h.observe([d.SubdueService.claimPointReward],()=>m.clamHyakkiReward(),()=>!m.isCanClaimRed());
    await settleRewards(response);
    await h.home();
    return {state:'done',message:'已领伏魔积分奖励'};
  }

  // ── 对局 ──
  function begin(kind,info){
    current={kind,spec:KINDS[kind],...info,started:Date.now(),heartbeat:Date.now(),world:null,win:null,stopped:false};
  }
  function stop(reason='已停止'){
    releaseGate();
    if(!current)return;
    current.stopped=true;current.reason=reason;
  }
  async function poll(a){
    const j=current;
    if(!j || j.kind!==a.kind)fail('没有进行中的'+(KINDS[a.kind]?.name||'')+'对局');
    if(j.stopped)return {state:'failed',message:j.reason};
    j.heartbeat=Date.now();
    const battle=await page(j.spec.battle), result=await page(j.spec.result);
    const screen=open(battle);
    if(screen?.battleWorld && !j.world){
      j.world=screen.battleWorld;
      if(Number(j.world.options?.battleData?.type)!==j.spec.type){stop('进入的不是'+j.spec.name);fail('进入的不是'+j.spec.name);}
    }
    // 开打后切 3 倍速：钟馗与钟馗面板「3倍速」按钮相同（需开「解锁3倍速」）；
    // 诡道深渊、鬼门关与点已解锁的 3 倍速按钮相同（需开 PVE辅助「解锁3倍速按钮」）。
    if(j.world && !j.sped){
      const w=j.world, t=w.battleTime;
      const allowed=j.kind==='zhongkui'?!!assist()?.pveStatus?.()?.speedUnlocked:!!assist()?.speedAllowed?.(w);
      if(!allowed)j.sped='未解锁3倍速，保持原速';
      else if(t && t.battleTime>0 && !w.isPaused && !t.isSkipping){
        t.baseTimeScale=3;t.timeScale=3;
        try{screen?.refreshSpeedNode?.();}catch(e){}
        j.sped='3倍速';
      }
    }
    const status=j.world && assist()?.gateStatus?.(j.world);
    if(status)j.status=status;
    const done=open(result);
    if(!done){
      if(!j.world && Date.now()-j.started>45000){stop('未进入战斗');fail(j.spec.name+'：点击挑战后 45 秒未进入战斗');}
      return {state:'running',time:Number(j.world?.battleTime?.battleTime)||0,speed:Number(j.world?.battleTime?.timeScale)||null,note:j.sped||null,status:j.status||null};
    }
    if(j.world?.result)j.win=!!j.world.result.isWin;
    const back=await bound(done.view?.btn_back,'结算返回');
    await h.wait(()=>active(back),'结算返回按钮未显示');
    await h.click(back,{waitCompletion:false});
    await h.wait(()=>!open(result),'结算页未关闭');
    await h.wait(()=>!open(battle),'结算后战斗页面未关闭');
    const landing=cfg()[j.spec.landing];
    try{await h.waitPage(landing,'结算后未回到'+j.spec.landing);}
    catch(e){h.diagnostic?.('堵门日常：结算后未等到 '+j.spec.landing+'，直接回大厅');}
    await h.home();
    current=null;releaseGate();
    const message=j.spec.name+' '+(j.label||'')+(j.win===true?' 胜利':j.win===false?' 失败':' 结算');
    return {state:'done',win:j.win,message,stage:j.stage,status:j.status||null};
  }

  async function dispatch(op,a={}){
    if(op==='routine_pve_poll')return poll(a);
    if(op==='routine_pve_stop'){stop();const j=current;current=null;return {state:'stopped',status:j?.status||null};}
    if(op==='routine_pve_state'){
      if(a.kind==='legion')return {...legionState(),server_now:(await serverNow())/1000};
      if(a.kind==='abyss')return {...abyssState(),server_now:(await serverNow())/1000};
      if(a.kind==='zhongkui')return {...zhongkuiState(),server_now:(await serverNow())/1000};
      fail('未知玩法：'+a.kind,'rejected');
    }
    if(op==='routine_pve_reward'){
      if(a.kind==='legion')return legionReward();
      if(a.kind==='zhongkui')return zhongkuiReward();
      if(a.kind==='abyss')return abyssSweep(a);
      fail('该玩法没有领奖操作：'+a.kind,'rejected');
    }
    if(op==='routine_pve_start'){
      if(current && !current.stopped)fail('已有进行中的对局');
      if(String(g.ROLE.id)!==String(a.role))fail('角色已切换，未进场','rejected');
      if(g.__e0e1AutomationOverlay?.shouldStop())fail('已请求停止，未进场','rejected');
      const start={legion:legionStart,abyss:abyssStart,zhongkui:zhongkuiStart}[a.kind];
      if(!start)fail('未知玩法：'+a.kind,'rejected');
      current=null;
      try{return await start(a);}
      // 还没点挑战就中止：立即归还。点过之后结果未知，留给战场结束或超时归还。
      catch(e){if(!current)releaseGate();throw e;}
    }
    fail('未知堵门日常操作：'+op,'rejected');
  }
  return {owner:h,dispatch,stop};
}
