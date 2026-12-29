// 只读取当前角色进入本阴司界面后可见的成员。
async function readLegionPerspective(g, id) {
  function pack(info) {
    if(!info || !Number.isSafeInteger(Number(info.id)) || Number(info.id)<=0)return null;
    const members=[];
    if(!info.members || typeof info.members.forEach!=='function')throw Error('阴司接口未返回成员列表');
    const keys=['name','level','sName','sId','fightPower','maxFightPower','job','contrib','contribDay','isOnline','lastOnlineTime','joinTime','passStageId'];
    info.members.forEach((m,key)=>{
      if(members.length>=500)return;
      const row={id:String(m.id||key)};
      for(const k of keys)if(['string','number','boolean'].includes(typeof m[k]))row[k]=typeof m[k]==='string'?m[k].slice(0,160):m[k];
      const personalInfluence=m.ascension?.initPower;
      if(Number.isFinite(personalInfluence) && personalInfluence>=0)row.personalInfluence=personalInfluence;
      members.push(row);
    });
    const out={id:String(info.id),members};
    for(const k of ['name','sName','serverId','level','leaderId','leaderName','memberNum','memberNumMax','fightPower','totalPower','notice'])if(['string','number','boolean'].includes(typeof info[k]))out[k]=typeof info[k]==='string'?info[k].slice(0,1000):info[k];
    return out;
  }
  if(id!=null && id!=='own')throw Error('仅支持读取本阴司');
  const own=Number(g.ROLE?.legion?.legionId), role=g.ROLE?.id;
  if(!own){if(id==='own')throw Error('当前角色未加入阴司');return null;}
  const ui=g.UIManager?.ins;
  const visible=()=>Object.values(ui?.viewParams||{}).some(p=>p?.showing &&
    ['LegionUI','LegionMainUI'].includes(p.cfgId || p.cfg?.id));
  if(id!=='own' && !visible() && !(g.CommonUICfgId?.LegionUI && ui?.findOpen?.(g.CommonUICfgId.LegionUI)) &&
      !(g.CommonUICfgId?.LegionMainUI && ui?.findOpen?.(g.CommonUICfgId.LegionMainUI)))return null;
  const [{GET_MODULE},{ModuleLocalType},{CommonUICfgId:c}]=await Promise.all(
    ['module-manager.ts','base-module.ts','ui-common-cfg.ts'].map(n=>g.System.import('chunks:///_virtual/'+n)));
  const opened=()=>ui?.findOpen?.(c.LegionMainUI) || ui?.findOpen?.(c.LegionUI) || visible();
  const module=GET_MODULE(ModuleLocalType.LEGION);
  // 每日贡献按游戏日记账：用服务器时间换算北京日期，不受电脑时钟影响。
  let serverDay;
  try{
    const now=Number((await g.System.import('chunks:///_virtual/date-util.ts')).default.serverTime);
    if(now>0)serverDay=new Date(now+8*3600000).toISOString().slice(0,10);
  }catch(e){}
  // 打开大厅会异步刷新 legionInfo，不能把上次打开时留下的对象当作本次结果。
  const opening=id==='own' && !opened();
  const previous=opening && typeof module?.refreshMyLegionInfo==='function' ? module.legionInfo : null;
  if(opening)await ui.openAwaitLoad(c.LegionUI);
  for(let attempt=0;attempt<(id==='own'?40:1);attempt++){
    if(g.ROLE?.id!==role || Number(g.ROLE?.legion?.legionId)!==own)return null;
    const info=module?.legionInfo;
    if(opened() && info!==previous && Number(info?.id)===own && info.members?.size &&
        (info.memberNum==null || Number(info.memberNum)===info.members.size)){
      return {...pack(info),own:true,...(serverDay?{serverDay}:{})};
    }
    if(id==='own')await new Promise(resolve=>setTimeout(resolve,100));
  }
  return null;
}

// 砍一刀盘点：只分析被动钩子截获的回包（season_insight_runtime.js 的 e0e1PassiveInstall），不发请求、不读游戏模型。
// 砍价记录：玩家在游戏里打开砍一刀页时游戏自己拉的 legion_getgroupbuyinginfo，或在该页砍价的回包；
// 钩子只记录砍一刀页开着时收到的这两种回包，游戏后台自己刷新的不算。
// 成员名单：玩家打开阴司大厅时游戏自己拉的 legion_getlegioninfo；没有时返回空，由插件用本地快照补。
async function readLegionBargain(g) {
  const own=Number(g.ROLE?.legion?.legionId), role=g.ROLE?.id;
  if(!own)throw Error('当前角色未加入阴司');
  const out={legionId:String(own),roleId:String(role),ready:false};
  const store=g.__e0e1Passive;
  if(!store || !store.replies)return {...out,reason:'被动截获尚未就绪：连接游戏几秒后，在游戏里打开阴司的砍一刀页'};
  const account=String(role)+':'+String(own);
  const latest=(cmds,where)=>{
    let found=null;
    for(const entry of store.replies.values()){
      if(entry.account!==account || !cmds.includes(entry.cmd))continue;
      if(!Object.entries(where||{}).every(([k,v])=>String(entry.params?.[k])===String(v)))continue;
      if(!found || entry.seq>found.seq)found=entry;
    }
    return found;
  };
  const entry=latest(['legion_getgroupbuyinginfo','legion_groupbuyingbargaining']);
  const buying=entry && entry.data && entry.data.groupBuying;
  if(!buying || !Array.isArray(buying.joinRoles))return {...out,reason:'还没截获到砍一刀数据：请在游戏里打开阴司的砍一刀页'};
  // 每天 0 点（服务器时间）砍价记录清零：昨天截获的不能当今天用。只读时间工具，不发请求。
  let dayStart=null,offset=0;
  try{
    const clock=(await g.System.import('chunks:///_virtual/date-util.ts')).default;
    const now=Number(clock.serverTime);
    if(now>0){offset=now-Date.now();dayStart=Number(clock.getServerDayTime(now));}
  }catch(e){}
  if(dayStart>0 && entry.at+offset<dayStart)return {...out,reason:'截获的砍一刀数据是昨天的：请在游戏里重新打开砍一刀页'};
  const id=v=>String(v==null?'':v);
  // 游戏界面按时间倒序显示（最新的在前），这里保持一致。
  const records=buying.joinRoles.slice(0,500).reverse().map(r=>({
    roleId:id(r.roleId),name:String(r.name||'').slice(0,160),amount:Number(r.price)||0}));
  const legion=g.ROLE.legion;
  Object.assign(out,{ready:true,goodsId:buying.goodsId,price:Number(buying.price),capturedAt:entry.at,
    bargained:Number(legion.groupBuyingBargainNum)>0,purchased:Number(legion.groupBuyingBuyNum)>0,records,
    dayStart:dayStart>0?dayStart:null});
  const infoEntry=latest(['legion_getlegioninfo'],{legionId:own});
  const info=infoEntry && infoEntry.data && (infoEntry.data.legion || infoEntry.data);
  if(info && Number(info.id)===own && info.members && typeof info.members==='object'){
    const list=typeof info.members.entries==='function' && typeof info.members.get==='function'?
      [...info.members.entries()]:Object.entries(info.members);
    if(list.length && (info.memberNum==null || Number(info.memberNum)===list.length)){
      const keys=['name','level','sName','fightPower','job','isOnline','lastOnlineTime','joinTime'];
      out.members=list.slice(0,500).map(([key,m])=>{
        const row={id:id(m.id||key)};
        for(const k of keys)if(['string','number','boolean'].includes(typeof m[k]))row[k]=typeof m[k]==='string'?m[k].slice(0,160):m[k];
        return row;
      });
      out.membersAt=infoEntry.at;
      if(typeof info.name==='string')out.legionName=info.name.slice(0,160);
    }
  }
  return out;
}
