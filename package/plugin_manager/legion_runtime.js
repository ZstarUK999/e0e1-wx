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
  if(!opened() && id==='own')await ui.openAwaitLoad(c.LegionUI);
  const module=GET_MODULE(ModuleLocalType.LEGION);
  for(let attempt=0;attempt<(id==='own'?40:1);attempt++){
    if(g.ROLE?.id!==role || Number(g.ROLE?.legion?.legionId)!==own)return null;
    const info=module?.legionInfo;
    if(opened() && Number(info?.id)===own && info.members?.size){
      return {...pack(info),own:true};
    }
    if(id==='own')await new Promise(resolve=>setTimeout(resolve,100));
  }
  return null;
}
