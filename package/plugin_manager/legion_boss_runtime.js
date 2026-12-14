// 跨服战场 Boss：只整理游戏界面已收到的回包（被动截获，见 season_insight_runtime.js 的 e0e1PassiveInstall）。
// 2026-12-14 起插件不再自己请求排名、贡献、战报和成员列表：玩家在游戏里打开跨服战场的
// Boss 伤害排名、贡献排名、战场日志时，游戏收到的数据会被复制下来，这里只读这些副本。
// A missing rank is not proof of non-participation: the server retains a top list.
function e0e1BossCaptured(g,cmd,where,account){
  const s=g.__e0e1Passive;
  if(!s)return [];
  return [...s.replies.values()].filter(entry=>entry.cmd===cmd && (!account || entry.account===account) &&
    Object.entries(where||{}).every(([k,v])=>String(entry.params[k])===String(v)));
}
async function readLegionCrossBoss(g) {
  const chunk=name=>g.System.import('chunks:///_virtual/'+name);
  const [{GET_MODULE}, {ModuleLocalType}, , {ROLE}]=await Promise.all([
    chunk('module-manager.ts'),chunk('base-module.ts'),
    chunk('define-index.ts'),chunk('server-data.ts')]);
  const module=GET_MODULE(ModuleLocalType.LEGION);
  const roleId=String(ROLE.id),legionId=String(module.legionId);
  if(!Number.isSafeInteger(Number(legionId)) || Number(legionId)<=0)throw Error('当前角色未加入阴司');
  // Legion Theater is the cross-server battlefield. ActivityService's global
  // world boss is a different event, even though both UIs call the enemy Boss.
  const theater=GET_MODULE(ModuleLocalType.LEGION_THEATER);
  const checkAccount=()=>{
    if(String(ROLE.id)!==roleId || String(module.legionId)!==legionId)
      throw Error('查询期间角色或阴司发生变化，请重新刷新');
  };
  const store=g.__e0e1Passive;
  if(!store)throw Error('被动截获尚未就绪：连接游戏几秒后，在游戏里打开跨服战场的排名和日志界面，再读取');
  const account=roleId+':'+legionId;
  const latest=(cmd,where)=>{const list=e0e1BossCaptured(g,cmd,where,account);return list.length?list[list.length-1]:null;};
  const fieldEntry=latest('legion_getbattlefieldinfo',{legionId});
  const fieldInfo=fieldEntry && fieldEntry.data && fieldEntry.data.info || null;
  const bfId=fieldInfo && fieldInfo.bfId || theater && theater.myBfId;
  if(typeof bfId!=='string' || !bfId.trim())throw Error('游戏里还没打开过本阴司的跨服战场，请先在游戏里进入跨服战场界面（插件不再主动请求）');
  const initialBfId=theater && theater.myBfId;
  const check=()=>{
    checkAccount();
    if(theater && theater.myBfId && theater.myBfId!==initialBfId && theater.myBfId!==bfId)
      throw Error('查询期间战场发生变化，请重新刷新');
  };
  const notes=[];
  const packRank=row=>{
    const id=row && (row.roleId || row.info && row.info.id);
    if(!Number.isSafeInteger(Number(id)) || Number(id)<=0)throw Error('排名接口缺少有效玩家ID');
    if(!Number.isFinite(row.score) || row.score<0 || !Number.isInteger(row.rank) || row.rank<0)
      throw Error('排名接口返回无效排名或伤害');
    return {id:String(id),name:String(row.info && row.info.name || ''),
      sName:String(row.info && row.info.sName || ''),rank:row.rank,score:row.score};
  };
  const ranks=[],seen=new Set();let me=null,stop='limit';
  // 游戏排名界面按段拉取（1起始、含两端）；把看过的各段按名次拼起来，只用连续的部分。
  const rankPages=e0e1BossCaptured(g,'battlefield_getbattlefieldrolebossdmgrank',{bfId},account);
  const byRank=new Map();
  for(const entry of rankPages){
    const data=entry.data;
    if(!data || !Array.isArray(data.rankList))continue;
    if(data.me)me=packRank({...data.me,roleId});
    for(const row of data.rankList){
      const packed=packRank(row);
      if(packed.rank>0)byRank.set(packed.rank,packed);
    }
    if(data.rankList.length<Number(entry.params.end)-Number(entry.params.start)+1)stop='end';
  }
  if(!rankPages.length){notes.push('游戏里还没打开过 Boss 伤害排名，排名留空');stop='unavailable';}
  for(let rank=1;byRank.has(rank) && rank<=500;rank++){
    const packed=byRank.get(rank);
    if(seen.has(packed.id))continue;
    seen.add(packed.id);ranks.push(packed);
  }
  if(ranks.length<byRank.size)notes.push('Boss 排名只拼接了从第 1 名起连续翻过的部分');
  else if(rankPages.length && stop!=='end')notes.push('Boss 排名只含游戏里翻到的前 '+ranks.length+' 名');
  check();
  // 成员名单用游戏内存里的本阴司信息，或截获的成员列表回包。
  let info=module.legionInfo;
  if(!info || String(info.id)!==legionId || !info.members){
    const entry=latest('legion_getlegioninfo',{legionId});
    info=entry && entry.data && (entry.data.legion || entry.data);
  }
  if(!info || String(info.id)!==legionId || !info.members)
    throw Error('游戏里还没打开过本阴司成员列表，请先在游戏里打开阴司界面（插件不再主动请求）');
  const members=[],ids=new Set();
  const memberEntries=typeof info.members.entries==='function' && typeof info.members.get==='function'?
    [...info.members.entries()]:Object.entries(info.members);
  memberEntries.forEach(([key,m])=>{
    const id=String(m.id || key);
    if(!Number.isSafeInteger(Number(id)) || Number(id)<=0 || ids.has(id))throw Error('本阴司成员ID异常');
    ids.add(id);
    members.push({id,name:String(m.name || ''),sName:String(m.sName || ''),
      job:m.job,fightPower:m.fightPower});
  });
  if(!members.length || Number(info.memberNum)>members.length)throw Error('本阴司成员列表不完整，请重新刷新');
  // getMyRoleInfo() can return an empty default when the scene was never opened.
  // Only use an actual role from this battlefield, or the fresh server record.
  const own=theater && typeof theater.getRoleInfo==='function'?theater.getRoleInfo(bfId,Number(roleId)):null;
  const selfDamage=own && String(own.id)===roleId && Number.isFinite(own.bossDmgMax)?own.bossDmgMax:
    fieldInfo && Number.isFinite(fieldInfo.bossDmgMax)?fieldInfo.bossDmgMax:null;
  const cfg=await chunk('configs.ts');
  const contributionEntry=latest('battlefield_getbattlefieldrolerank',{bfId});
  const contributionReply=contributionEntry && contributionEntry.data;
  if(!contributionReply)notes.push('游戏里还没打开过贡献排名，贡献留空');
  const contributions=contributionReply && Array.isArray(contributionReply.rankList)?
    contributionReply.rankList.map(packRank):null;
  if(contributionReply && !contributions)notes.push('贡献榜返回结构异常');
  const logs=[];let logTotal=null,logComplete=false;
  // 战场日志：游戏界面按 1 起始、含两端的区间翻页。只拼与最新一页总数一致、从第 1 条起连续的部分。
  const logPages=e0e1BossCaptured(g,'battlefield_getlegionbattlelog',{bfId},account)
    .filter(entry=>entry.data && Array.isArray(entry.data.logList) && Number.isInteger(entry.data.totalCount));
  if(!logPages.length)notes.push('游戏里还没打开过战场日志，战报统计留空');
  else{
    logTotal=logPages[logPages.length-1].data.totalCount;
    const slots=new Map();
    for(const entry of logPages){
      if(entry.data.totalCount!==logTotal)continue;
      const first=Number(entry.params.start)||1;
      entry.data.logList.forEach((r,index)=>slots.set(first+index,r));
    }
    for(let index=1;index<=logTotal && slots.has(index);index++){
      const r=slots.get(index);
      const monster=cfg.TheaterMonsterCfg.getById(r.monsterId);
      logs.push({roleId:String(r.roleId),monsterId:r.monsterId,roundId:r.roundId,
        targetRoleId:String(r.targetRoleId||0),targetLegionId:String(r.targetLegionId||0),
        isWin:typeof r.isWin==='boolean'?r.isWin:null,wave:r.wave,point:r.point,timeAt:r.timeAt,
        kind:monster?monster.type===cfg.TheaterMonsterType.EIGHT?'player':
          monster.type===cfg.TheaterMonsterType.NINE?'boss':'monster':'unknown'});
    }
    logComplete=logs.length===logTotal;
    if(!logComplete)notes.push('战场日志只含游戏里翻到的 '+logs.length+'/'+logTotal+' 条');
  }
  if(!logComplete)notes.push('日志统计仅覆盖已读取记录，不能把缺失记录视为零次');
  const logResultsComplete=logs.every(r=>typeof r.isWin==='boolean' && Number.isSafeInteger(Number(r.roleId)) && Number(r.roleId)>0);
  if(!logResultsComplete)notes.push('部分战报缺少有效玩家ID或胜负，战败次数仅为已确认记录下限');
  const currentField=theater && typeof theater.getBattleField==='function'?theater.getBattleField(bfId):null;
  const memberBoss={};
  if(currentField && currentField.roles && typeof currentField.roles.forEach==='function')
    currentField.roles.forEach((r,id)=>{
      if(ids.has(String(id)) && Number.isFinite(r.bossDmgMax))
        memberBoss[String(id)]={damage:r.bossDmgMax,count:r.bossBattleCnt};
    });
  // isBossStage is a native calendar/config check and works before scene entry.
  const bossOngoing=!!(typeof theater.isBossStage==='function' && theater.isBossStage());
  let bossRewardRules=[];
  if(cfg.TheaterCfg && cfg.FinalDayCfg && cfg.RankRewardCfg){
    const theaterCfg=cfg.TheaterCfg.getById(currentField && currentField.level || info.bfLevel);
    const boss=theaterCfg && cfg.TheaterMonsterCfg.list.find(r=>r.group===theaterCfg.monster &&
      r.type===cfg.TheaterMonsterType.NINE);
    const final=boss && cfg.FinalDayCfg.getById(boss.stageId);
    if(final)bossRewardRules=cfg.RankRewardCfg.list.filter(r=>r.group===final.rankReward).map(r=>({
      from:r.num[0],to:r.num[1],points:r.reward.filter(x=>x.item===10035).reduce((n,x)=>n+x.num,0)}));
    else if(bossOngoing || ranks.length)notes.push('未找到当前战场Boss排名积分配置，预估贡献留空');
  }
  const unknownLogs=logs.filter(r=>r.kind==='unknown').length;
  if(unknownLogs)notes.push(unknownLogs+'条日志的怪物类型配置缺失，未纳入击败怪群／玩家次数');
  check();
  return {roleId,legionId,legionName:String(info.name || ''),bfId,source:'legion-theater',
    bossName:'跨服战场 Boss',members,ranks,me,selfDamage,
    rankLimit:500,stop,contributions,logs,logTotal,logComplete,logResultsComplete,memberBoss,bossOngoing,
    bossRewardRules,notes,passive:true,capturedSeq:store.seq,fetchedAt:new Date().toISOString()};
}
