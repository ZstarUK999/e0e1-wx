// 仅用离线开局的我方阵容。这里不调用玩法模块、匹配、挑战或结算服务。
function trainingSnapshot(w){
  const raw=w.options.battleData.toJSON();
  const {leftTeam,type,stageId,version,randomSeed,options,maxRound}=raw;
  if(!leftTeam?.roleId || !Object.keys(leftTeam.team||{}).length)return null;
  const {name,headImg,...team}=leftTeam;
  return {leftTeam:team,type,stageId,version,randomSeed,options,maxRound,
    serverOpenDay:w.options.serverOpenDay,boostAddition:w.options.boostAddition};
}

async function startBossTraining(j,snapshot,h,chunk,modules){
  const {defs,data,cfg}=h.configuration(), ui=h.ui();
  const [bm,bv,resource,defer]=await Promise.all(
    ['battle-manager','battle-world-view','resource-manager','defer'].map(chunk));
  const manager=bm.BattleManager.ins;
  if(manager.inBattle() || !ui.findOpen(cfg.MainUI))throw Error('请先回到大厅再演练');
  if(!snapshot?.leftTeam || String(snapshot.leftTeam.roleId)!==j.role)
    throw Error('缺少当前角色的本地阵容');
  const table={ship:data.LegionShippingBossCfg,spider:data.WorldBossPointCfg,dragon:data.ActivityBossCfg}[j.kind];
  const stageConfig=table.getById(j.stage);
  const battleData=new defs.BattleData();
  const {leftTeam,version,randomSeed}=snapshot;
  if(modules.version && version && modules.version!==version)throw Error('快照与当前战斗版本不同');
  battleData.setValue({leftTeam,type:j.type,stageId:j.stage,roleId:Number(j.role),version,randomSeed});
  const fighter=battleData.leftTeam?.team?.values().next().value;
  if(!fighter?.equipSkills?.has(111100))throw Error('本地快照缺少十绝阵');
  if(!stageConfig || (j.kind==='dragon' && stageConfig.activityId!==6005))throw Error('缺少本地首领配置');
  const node=await (j.kind==='ship'?modules.view.createLegionShipBattleWorld():modules.view.createBattleWorld());
  let world,closed=false,opened=false;
  const ready=()=>{if(!closed)world.startBattle();};
  const end=()=>{j.finished=true;};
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
  if(j.stopped){j.cleanup();return;}
  const loader=new defer.Defer();
  try{
    if(manager.inBattle() || !ui.findOpen(cfg.MainUI))throw Error('演练准备期间界面已变化');
    ui.close(cfg.MainUI);
    opened=true;
    world=manager.createBattle(j.type,{isNovice:false,stageConfig,battleData,battleNode:node,
      serverOpenDay:snapshot.serverOpenDay,boostAddition:snapshot.boostAddition??1,
      backRef:resource.resolveUIBaseBackRef(node)});
    world.addLoaderDefer(loader);
    world.battleSignal.battleReadySignal.on(ready,j);
    world.battleSignal.battleResultSignal.on(end,j);
    world.battleSignal.battleQuitSignal.on(quit,j);
    j.localWorld=world;
    await node.getComponent(bv.BattleWorldView).init(world);
    if(!closed)await ui.openAwaitLoad(j.battle,world);
  }finally{loader.resolve(true);}
}
