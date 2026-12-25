// 堵门本地演练：用实战时保存的我方阵容在本地战场开一局，出牌交给「PVE辅助 → 自动堵门」。
// 不打开鬼门关/深渊入口，不调用挑战、匹配或结算服务，不写正式次数与记录。没有本地阵容时明确拒绝，不回退实战。
function createGateDrillRuntime(g,h){
  const KINDS={
    gate:{type:6,battle:'LegionWarBattleUI',name:'鬼门关'},
    abyss:{type:27,battle:'SStageBattleUI',name:'诡道深渊'},
    zhongkui:{type:10,battle:'SubdueBattleUI',name:'钟馗伏魔普通版'}
  };
  // 没有本模式实战阵容时的默认关卡：鬼门关第一难度、诡道深渊第一区第一关、钟馗伏魔普通版（25 关）。
  function defaultStage(kind,data){
    if(kind==='gate'){const id=data.StageTypeCfg?.getById?.(6)?.stageList?.[0];return id&&{stage:id,hardLevel:0};}
    if(kind==='abyss'){const row=data.SeasonStageCfg?.list?.[0];return row?.stageIds?.length&&{stage:row.stageIds[0],seasonStageId:row.id};}
    const id=data.ActivityHyakkiCfg?.list?.[0]?.stageId?.[0];
    return id&&{stage:id};
  }
  const fail=message=>{throw Object.assign(new Error(message),{status:'uncertain'});};
  const chunk=k=>g.System.import('chunks:///_virtual/'+k+'.ts');
  let current=null;
  function stop(reason='已停止'){
    const j=current;
    if(!j || j.stopped)return;
    j.stopped=true;
    j.reason=reason;
    try{j.cleanup?.();}catch(e){console.warn('[堵门演练] 收尾异常',e);}
    j.cleanup=null;
    if(g.__e0e1GateDrill===j.marker)g.__e0e1GateDrill=null;
  }
  function usable(snap,role,type){
    return !!snap?.leftTeam && String(snap.leftTeam.roleId)===role && snap.type===type && snap.stage!=null;
  }
  async function train(a){
    if(current && !current.stopped)fail('上一局演练未结束');
    const spec=KINDS[a.kind], role=String(g.ROLE?.id||'');
    if(!spec || a.manual!==true || String(a.role)!==role)fail('本地演练参数错误');
    const assist=g.__e0e1BattleAssist;
    if(!assist?.gateConfigured?.())return {state:'failed',message:'请先勾选「启用PVE辅助」和「自动堵门」再演练'};
    // 优先用本次会话刚打过的实战阵容，其次用插件保存的快照。
    const {defs,data,cfg}=h.configuration(), ui=h.ui(), b=await h.battleCfg();
    // 阵容优先级：本次会话刚打过的本模式实战 → 插件保存的本模式阵容 → 本角色首领演练阵容（只取我方阵容，关卡用默认）。
    const fresh=g.__e0e1GateSnapshots?.[spec.type];
    let snapshot=usable(fresh,role,spec.type)?fresh:usable(a.snapshot,role,spec.type)?a.snapshot:null, source='本模式实战阵容';
    if(!snapshot && a.fallback?.leftTeam && String(a.fallback.leftTeam.roleId)===role){
      const stage=defaultStage(a.kind,data);
      if(stage){
        const {leftTeam,version,randomSeed,serverOpenDay}=a.fallback;
        snapshot={leftTeam,version,randomSeed,serverOpenDay,type:spec.type,...stage};
        source='首领演练阵容（默认关卡 '+stage.stage+'）';
      }
    }
    if(!snapshot)return {state:'failed',message:'没有本角色的'+spec.name+'本地阵容，也没有首领演练阵容：请先开着自动堵门手动打一场'+spec.name+'，再来演练（不会改打实战）'};
    if(!b[spec.battle])return {state:'failed',message:'客户端缺少'+spec.name+'战斗界面'};
    const [bm,bv,resource,defer,view]=await Promise.all(
      ['battle-manager','battle-world-view','resource-manager','defer','view-helper'].map(chunk));
    const manager=bm.BattleManager.ins;
    if(manager.inBattle() || !ui.findOpen(cfg.MainUI))return {state:'failed',message:'请先回到大厅再演练'};
    const version=g.env?.BATTLE_VERSION;
    if(version && snapshot.version && version!==snapshot.version)
      return {state:'failed',message:'本地阵容来自旧版本战斗，请重新手动打一场'+spec.name};
    const stageConfig=data.StagePointCfg?.getById?.(snapshot.stage);
    if(!stageConfig)return {state:'failed',message:'缺少本地关卡配置 '+snapshot.stage};
    const j=current={kind:a.kind,role,type:spec.type,battle:b[spec.battle],started:Date.now(),stopped:false,source};
    j.marker={world:null,speed:a.speed===undefined?3:Number(a.speed)||0};
    const battleData=new defs.BattleData();
    const {leftTeam,randomSeed,options,maxRound}=snapshot;
    battleData.setValue({leftTeam,type:spec.type,stageId:snapshot.stage,roleId:Number(role),version:snapshot.version,randomSeed,
      ...(options?{options}:{}),...(maxRound!=null?{maxRound}:{})});
    const node=await view.viewHelper.createBattleWorld();
    let world=null,closed=false,opened=false;
    const ready=()=>{if(!closed)world.startBattle();};
    const end=(w,result)=>{j.finished=true;j.win=!!result?.isWin;};
    const quit=()=>{j.cancelled=true;};
    j.cleanup=()=>{
      if(closed)return;
      closed=true;
      const sig=world?.battleSignal;
      sig?.battleReadySignal.off(ready,j);
      sig?.battleResultSignal.off(end,j);
      sig?.battleQuitSignal.off(quit,j);
      if(world && ui.findOpen(j.battle)?.battleWorld===world)ui.close(j.battle);
      if(world && !world.isQuitted)world.quitBattle();
      else if(!world && node.isValid)node.destroy();
      if(opened && !ui.findOpen(cfg.MainUI))ui.open(cfg.MainUI);
    };
    const loader=new defer.Defer();
    try{
      if(manager.inBattle() || !ui.findOpen(cfg.MainUI))throw Error('演练准备期间界面已变化');
      ui.close(cfg.MainUI);
      opened=true;
      const extra=spec.type===6?{hardLevel:snapshot.hardLevel??0}:spec.type===27?{seasonStageId:snapshot.seasonStageId}:{maxUseSpecialCardNum:0};
      world=manager.createBattle(spec.type,{isNovice:false,stageConfig,battleData,battleNode:node,
        serverOpenDay:snapshot.serverOpenDay,...(snapshot.boostAddition!=null?{boostAddition:snapshot.boostAddition}:{}),
        ...extra,backRef:resource.resolveUIBaseBackRef(node)});
      // 自动堵门据此认出演练战场：不保存它的阵容，信任本地预测，按演练倍速跑。
      j.marker.world=world;
      g.__e0e1GateDrill=j.marker;
      j.world=world;
      world.addLoaderDefer(loader);
      world.battleSignal.battleReadySignal.on(ready,j);
      world.battleSignal.battleResultSignal.on(end,j);
      world.battleSignal.battleQuitSignal.on(quit,j);
      await node.getComponent(bv.BattleWorldView).init(world);
      if(!closed)await ui.openAwaitLoad(j.battle,world);
    }catch(e){
      stop('本地演练未启动：'+e.message);
      return {state:'failed',message:j.reason};
    }finally{loader.resolve(true);}
    return {state:'running',source,snapshot:fresh===snapshot?snapshot:null};
  }
  function poll(){
    const j=current;
    if(!j)fail('没有进行中的堵门演练');
    const status=j.world && g.__e0e1BattleAssist?.gateStatus?.(j.world);
    if(j.stopped)return {state:'failed',message:j.reason,status};
    if(Date.now()-j.started>15*60000){stop('演练超过 15 分钟，已结束');return {state:'failed',message:j.reason,status};}
    if(j.finished || j.cancelled){
      const message=KINDS[j.kind].name+'本地演练'+(j.cancelled?'已退出':j.win?'胜利结算':'失败结算')+'（'+j.source+'）';
      stop(message);
      return {state:'done',message,status};
    }
    return {state:'running',status};
  }
  async function dispatch(op,a){
    if(op==='routine_gate_train')return train(a||{});
    if(op==='routine_gate_poll')return poll();
    if(op==='routine_gate_stop'){
      const status=current?.world && g.__e0e1BattleAssist?.gateStatus?.(current.world);
      stop('已停止本地演练');
      return {state:'stopped',status};
    }
    fail('未知堵门演练操作：'+op);
  }
  return {owner:h,dispatch,stop};
}
