// 血月历史数据：只读游戏界面已收到、被动截获的回包，不再自己请求（2026-12-14 起）。
// ── 被动截获（2026-12-14）──
// 为降低服务器负载，插件不再自己请求血月排名、战绩、战报、跨服战场等数据。
// 这里只在游戏统一的服务出口 Isolate.prototype.send 上挂一个只读钩子：玩家在游戏里打开对应界面时，
// 游戏自己发出的请求一回来，就把回包（游戏调用 getData 时拿到的同一份数据）复制一份记下来。
// 钩子不发请求、不改参数和回包，异常一律吞掉；读数据的各个 op 只查这里的缓存。
const E0E1_PASSIVE_VERSION='2026-12-21-passive-v5';
const E0E1_PASSIVE_CMDS=['legion_getlegionseasoninfo','legion_getseasonbflegionrank','legion_getseasonbfrolerank',
  'legion_getseasonbfroleresult','legion_getseasonbattlereportdetail','legion_getlegionpreview','legion_getlegioninfo',
  'goodfriend_getmembershow','legion_getbattlefieldinfo','battlefield_getbattlefieldrolebossdmgrank','battlefield_getbattlefieldrolerank',
  'battlefield_getlegionbattlelog','game_getrolepreviewinfo','goodfriend_search',
  // 砍一刀页：打开时游戏拉一次信息，砍价时收到新的砍价记录。只在砍一刀页开着时记录（见 record）。
  'legion_getgroupbuyinginfo','legion_groupbuyingbargaining'];
const E0E1_PASSIVE_LIMIT=600;
const E0E1_PASSIVE_BYTES=32*1024*1024;
function e0e1PassiveEncode(value){
  const isMap=x=>x && typeof x.get==='function' && typeof x.entries==='function' && typeof x.set==='function';
  return JSON.stringify(value===undefined?null:value,(k,v)=>{
    if(typeof v==='bigint')return String(v);
    if(isMap(v))return Object.fromEntries(v.entries());
    if(v instanceof Set)return [...v];
    return v;
  });
}
// Capture an immutable string now. Only parse replies a reader actually uses.
function e0e1PassiveEntry(cmd,params,account,encoded,bytes){
  return {cmd,params,account,bytes,at:Date.now(),get data(){
    const value=JSON.parse(encoded);
    Object.defineProperty(this,'data',{value,enumerable:true});
    return value;
  }};
}
function e0e1PassiveKind(cmd){
  if(cmd.startsWith('battlefield_') || cmd==='legion_getbattlefieldinfo')return 'boss';
  if(cmd==='legion_getseasonbattlereportdetail')return 'reports';
  if(cmd==='legion_getseasonbflegionrank' || cmd==='legion_getseasonbfrolerank')return 'ranks';
  if(cmd==='legion_getseasonbfroleresult' || cmd==='legion_getlegionseasoninfo')return 'activity';
  if(cmd==='legion_getlegioninfo' || cmd==='legion_getlegionpreview')return 'legion';
  if(cmd==='legion_getgroupbuyinginfo' || cmd==='legion_groupbuyingbargaining')return 'bargain';
  return 'player';
}
function e0e1PassiveInstall(g,defs){
  let store=g.__e0e1Passive;
  if(!store || store.version!==E0E1_PASSIVE_VERSION){
    store={version:E0E1_PASSIVE_VERSION,seq:0,replies:new Map(),kinds:{},bytes:0,evicted:0,errors:0,lastError:''};
    g.__e0e1Passive=store;
  }
  const proto=defs && defs.Isolate && defs.Isolate.prototype;
  if(!proto || typeof proto.send!=='function')return store;
  if(proto.send.__e0e1Passive===E0E1_PASSIVE_VERSION)return store;
  // 旧版本钩子先还原再挂，避免层层嵌套。
  let original=proto.send;
  while(original && original.__e0e1Passive && original.__e0e1Original)original=original.__e0e1Original;
  const watched=new Set(E0E1_PASSIVE_CMDS);
  // 游戏登录、跨天、通关时也会在后台自己刷新砍一刀信息；这些回包不算，只认玩家正看着砍一刀页时收到的。
  const bargainPageOpen=s=>{
    const ui=g.UIManager && g.UIManager.ins;
    const screen=s.canteenId!=null && ui && typeof ui.findOpen==='function' ? ui.findOpen(s.canteenId) : null;
    return !!(screen && screen.curSelectedIndex===3);
  };
  const record=(cmd,params,data)=>{
    const s=g.__e0e1Passive;if(!s)return;
    // 好友名单由 FriendModule 保存，只通知面板读取，忽略黑名单等其他分组。
    if(cmd==='goodfriend_getmembershow'){
      if(Number(params?.memberType)===0)s.kinds.friends=++s.seq;
      return;
    }
    if(e0e1PassiveKind(cmd)==='bargain' && !bargainPageOpen(s))return;
    const legion=Number(g.ROLE && g.ROLE.legion && g.ROLE.legion.legionId)||0;
    const args=e0e1PassiveEncode(params||{}),encoded=e0e1PassiveEncode(data);
    const account=String(g.ROLE && g.ROLE.id)+':'+String(legion);
    // 同一命令同一参数只留最新一份；总量有上限，最旧的先丢。
    const key=account+'|'+cmd+'|'+args;
    // Budget UTF-16 payload size, not the engine's object heap.
    const bytes=2*(key.length+encoded.length);
    const previous=s.replies.get(key);
    if(previous){s.bytes-=previous.bytes;s.replies.delete(key);}
    if(bytes>E0E1_PASSIVE_BYTES){s.evicted++;s.errors++;s.lastError='reply exceeds cache budget';return;}
    const entry=e0e1PassiveEntry(cmd,JSON.parse(args),account,encoded,bytes);
    entry.seq=++s.seq;s.bytes+=bytes;s.replies.set(key,entry);
    while(s.replies.size>E0E1_PASSIVE_LIMIT || s.bytes>E0E1_PASSIVE_BYTES){
      const oldest=s.replies.keys().next().value;
      s.bytes-=s.replies.get(oldest).bytes;s.replies.delete(oldest);s.evicted++;
    }
    s.kinds[e0e1PassiveKind(cmd)]=entry.seq;
  };
  const wrapper=function(cmd,params){
    const result=original.apply(this,arguments);
    try{
      const name=typeof cmd==='string'?cmd.toLowerCase():'';
      if(watched.has(name) && result && typeof result.then==='function'){
        // 先于游戏自己的 await 续体执行：只替换这一份回包的 getData，游戏调用时顺手复制，不额外解码。
        result.then(reply=>{
          try{
            if(!reply || reply.code!==0 || typeof reply.getData!=='function' || reply.__e0e1Passive)return;
            const getData=reply.getData;let copied=false;
            reply.__e0e1Passive=true;
            reply.getData=function(){
              const data=getData.apply(this,arguments);
              if(!copied){copied=true;try{
                if(g.e0e1Perf?.measure)g.e0e1Perf.measure('passive.copy.'+name,record,null,[name,params,data]);
                else record(name,params,data);
              }catch(e){const s=g.__e0e1Passive;if(s){s.errors++;s.lastError=String(e&&e.message||e);}}}
              return data;
            };
          }catch(e){}
        },()=>{});
      }
    }catch(e){}
    return result;
  };
  wrapper.__e0e1Passive=E0E1_PASSIVE_VERSION;wrapper.__e0e1Original=original;
  proto.send=wrapper;
  return store;
}
// 取最近一份截获的回包：cmd 全小写，where 里的字段必须与游戏请求参数一致（只比较给出的字段）。
function e0e1PassiveFind(g,cmd,where,account){
  const s=g.__e0e1Passive;
  if(!s)return null;
  const list=[...s.replies.values()].reverse();
  for(const entry of list){
    if(entry.cmd!==cmd || (account && entry.account!==account))continue;
    if(Object.entries(where||{}).every(([k,v])=>String(entry.params[k])===String(v)))return entry;
  }
  return null;
}
function e0e1PassiveAll(g,cmd,where,account){
  const s=g.__e0e1Passive;
  if(!s)return [];
  return [...s.replies.values()].filter(entry=>entry.cmd===cmd && (!account || entry.account===account) &&
    Object.entries(where||{}).every(([k,v])=>String(entry.params[k])===String(v)));
}

async function seasonInsight(g, op, args) {
  args=args||{};
  const chunk=n=>g.System.import('chunks:///_virtual/'+n);
  const defs=await chunk('define-index.ts');
  const isMap=x=>x && typeof x.get==='function' && typeof x.entries==='function';
  const plain=x=>JSON.parse(JSON.stringify(x,(k,v)=>isMap(v)?Object.fromEntries(v.entries()):v));
  const entries=x=>isMap(x)?[...x.entries()]:Object.entries(x||{});
  const passive=e0e1PassiveInstall(g,defs);
  // 钩子判断砍一刀页是否开着要用界面 ID；只是读配置，不发请求。
  if(passive.canteenId==null){
    try{passive.canteenId=(await chunk('ui-common-cfg.ts'))?.CommonUICfgId?.LegionCanteenUI ?? null;}catch(e){}
  }
  // 只有用户明确点击读取按钮才会走这里。轮询只检查回包缓存。
  if(op==='open_view'){
    const {CommonUICfgId:c}=await chunk('ui-common-cfg.ts');
    const ui=g.UIManager?.ins;
    const views={history:['SeasonMainUI'],activity:['SeasonMainUI'],boss:['LegionTheaterBossRankUI'],
      ranks:['SeasonWarRankUI',Number(args.bTimeId),0],statistics:['SeasonLegionRecordUI',Number(args.bTimeId)],
      legion:['LegionInfoUI',Number(args.legionId)]};
    const route=views[args.view];
    if(!Array.isArray(route) || !c[route[0]] || !ui?.openAwaitLoad)throw Error('游戏界面未就绪');
    const [name,...params]=route;
    if(params.length && !(Number.isSafeInteger(params[0]) && params[0]>0))throw Error('未选择有效的界面目标');
    if(ui.findOpen?.(c[name]))return {opened:false};
    const category={history:'activity',activity:'activity',statistics:'activity',ranks:'ranks',legion:'legion',boss:'boss'}[args.view];
    const before=passive.kinds[category],role=g.ROLE.id,legion=g.ROLE.legion?.legionId;
    await ui.openAwaitLoad(c[name],...params);
    for(let i=0;i<30 && before===passive.kinds[category];i++)await new Promise(resolve=>setTimeout(resolve,100));
    if(role!==g.ROLE.id || legion!==g.ROLE.legion?.legionId)throw Error('读取期间角色或阴司已切换');
    return {opened:true};
  }
  if(op==='passive'){
    // 只报告钩子状态和各类数据最近一次截获的序号，插件据此决定要不要重新读取。
    const proto=defs.Isolate && defs.Isolate.prototype;
    return {installed:!!(proto && proto.send && proto.send.__e0e1Passive===E0E1_PASSIVE_VERSION),
      version:E0E1_PASSIVE_VERSION,seq:passive.seq,kinds:{...passive.kinds},count:passive.replies.size,
      bytes:passive.bytes,evicted:passive.evicted,errors:passive.errors,lastError:passive.lastError};
  }
  const m=g.seasonModule || (await chunk('module-manager.ts')).GET_MODULE((await chunk('base-module.ts')).ModuleLocalType.SEASON);
  if(op==='live_roster' && !m?.isInSeasonScene?.())return null;
  const configs=await chunk('configs.ts');
  if(op==='match_legions'){
    // 读不到时返回 {why} 说明卡在哪一步，日志里能直接看出原因。
    const none=(why,detail)=>({why,...detail});
    // 玩家打开血月匹配结果页面后，游戏会把名单留在内存里；这里只读那份，不发请求。只认今天这一场。
    const myId=Number(g.ROLE?.legion?.legionId)||0;
    const now=Number((await chunk('date-util.ts'))?.default?.serverTime)||0;
    if(!m || myId<=0 || now<=0 || typeof m.getCurrentBattleTimeId!=='function' ||
      typeof m.getSeasonBattleTime!=='function')return none('游戏模块未就绪',{selfId:myId});
    const bTimeId=Number(m.getCurrentBattleTimeId())||0;
    const dayStart=bTimeId>0?Number(m.getSeasonBattleTime(m.getCurrentSeasonId?.(),bTimeId))||0:0;
    if(dayStart<=0 || now<dayStart || now>=dayStart+86400000)return none('今天没有血月',{bTimeId});
    const battleType=configs.SeasonBattleTimeCfg?.getById(bTimeId)?.battleType;
    if(defs.SeasonBattleFieldType && battleType===defs.SeasonBattleFieldType.MINHE)return none('今天是冥河，不按阴司设置',{bTimeId});
    const ownWar=String(m.getSeasonBattleWarId?.(bTimeId)||'').trim();
    const warOf=row=>String(row?.warId||'').trim();
    let found=null;
    // 段位赛页面：全部分组的名单，取本阴司所在的那一组。上一场留下的缓存靠战场编号或读取时间排除。
    const results=m._seasonMatchInfoCache?.resp?.result||[];
    const mine=results.filter(row=>(row?.infos||[]).some(info=>Number(info?.id)===myId));
    let match=null;
    if(ownWar)match=mine.find(row=>warOf(row)===ownWar);
    else{
      const opened=Number(m.getSeasonBattleMatchStartTime?.(bTimeId))||0;
      if(opened>0 && Number(m._seasonMatchInfoLastFetchAt)>=opened){
        const secondary=m.shouldFilterSeasonMatchAsSecondary?.(bTimeId);
        const rows=mine.length>1 && secondary!=null?mine.filter(row=>!!row.secondary===secondary):mine;
        if(rows.length===1)match=rows[0];
      }
    }
    if(match)found={warId:warOf(match),legions:match.infos};
    // 突围赛、冠军赛页面：赛程快照里的分组。
    if(!found){
      const snapshot=m.competition?.snapshot;
      const group=snapshot && (m.competition.groups?.(bTimeId)||[])
        .find(row=>(row?.legions||[]).some(item=>Number(item?.legionId)===myId));
      if(group && (!ownWar || !warOf(group) || warOf(group)===ownWar))
        found={warId:warOf(group)||ownWar,legions:group.legions.map(item=>{
          const info=snapshot.legions?.get?.(item.legionId);
          return {id:item.legionId,name:info?.name,memberNum:info?.memberNum};
        })};
    }
    if(!found)return none(results.length || m.competition?.snapshot?'名单里没有本场的本阴司分组':'还没打开过匹配结果页面',
      {bTimeId,selfId:myId,ownWar,groups:results.length,mine:mine.map(warOf),competition:!!m.competition?.snapshot});
    const rows=[];
    for(const info of found.legions){
      const id=Number(info?.id);
      if(!Number.isSafeInteger(id) || id<=0 || id===myId)continue;
      rows.push({id,name:String(info.name||''),members:Number(info.memberNum)||0});
    }
    if(!rows.length)return none('本场分组里没有对手',{bTimeId,warId:found.warId});
    return {day:new Date(dayStart+8*3600000).toISOString().slice(0,10),bTimeId,warId:found.warId,selfId:myId,rows};
  }
  if(op==='live_roster'){
    const map=m.getSeasonMapData?.();
    const warId=String(map?.id || '');
    if(!warId || warId!==String(m.enteredMapId) || !defs.ESeasonBattleState ||
      map.battleState!==defs.ESeasonBattleState.start)return null;
    const battleType=configs.SeasonBattleTimeCfg.getById(Number(map.bTimeId))?.battleType;
    if(defs.SeasonBattleFieldType && battleType===defs.SeasonBattleFieldType.MINHE)return null;
    const states=defs.ESeasonRoleState;
    const participating=new Set([states.idle,states.move,states.battle,states.death]);
    const rows=[];
    for(const [key,role] of entries(map.roles)){
      const id=Number(role?.id || key);
      if(!Number.isSafeInteger(id)||id<100000||!participating.has(role?.state))continue;
      const legionId=Number(role.lId);
      const legion=isMap(map.legions)?map.legions.get(legionId):map.legions?.[legionId];
      rows.push({id,name:String(role.name||''),sId:role.sId||null,sName:String(role.sName||''),
        legionId:Number.isSafeInteger(legionId)&&legionId>0?legionId:null,legionName:String(legion?.name||'')});
    }
    return {warId,rows};
  }
  const state=g.__e0e1SeasonInsight || (g.__e0e1SeasonInsight={wars:new Map(),reports:new Map(),replay:null});
  const legionId=Number(g.ROLE.legion && g.ROLE.legion.legionId)||0;
  const account=String(g.ROLE.id)+':'+String(legionId);
  if(state.account!==account){state.account=account;state.wars.clear();state.reports.clear();}
  // 游戏界面打开过才有数据；提示玩家去哪个界面看。
  const HINTS={
    getLegionSeasonInfo:'阴司的血月战绩/赛季界面',
    getSeasonBfLegionRank:'该场血月的阴司排名',
    getSeasonBfRoleRank:'该场血月的个人排名',
    getSeasonBfRoleResult:'该场血月的本阴司战绩',
    getLegionPreview:'该阴司的详情',
    getLegionInfo:'本阴司成员列表',
  };
  function captured(name,where,{optional=false}={}){
    const hit=e0e1PassiveFind(g,('legion_'+name).toLowerCase(),where,account);
    if(hit)return hit.data;
    if(optional)return null;
    throw Error('游戏里还没打开过'+(HINTS[name]||name)+'，请先在游戏里打开后再读取（插件不再主动请求）');
  }
  // bTimeId 接口只对应服务端当前保留的那一场：用截获的赛季信息或角色历史核对 warId。
  function seasonWarOf(bTimeId){
    const latest=captured('getLegionSeasonInfo',{},{optional:true});
    const info=entries(latest && latest.legionSeason && latest.legionSeason.bTimeInfos).find(([id])=>Number(id)===Number(bTimeId));
    if(info)return String(info[1].warId);
    // 截获过赛季信息就以它为准（不在里面说明这场已不是服务端当前保留的记录）。
    if(latest)return null;
    const own=entries(g.ROLE.season && g.ROLE.season.hisWarMap).find(([id])=>Number(id)===Number(bTimeId));
    return own?String(own[1].warId):null;
  }
  function battlefield(args){
    const war=state.wars.get(String(args.warId));
    if(!war)throw Error('请先刷新本阴司战场列表');
    return war;
  }
  if(op==='history'){
    if(!legionId)throw Error('当前角色未加入阴司');
    // 赛季信息只用游戏界面收到过的那份；没打开过时只有角色自带的历史战场。
    const response=captured('getLegionSeasonInfo',{},{optional:true}), season=response && response.legionSeason;
    const rows=new Map();
    function add(bTimeId,info,seasonId){
      if(!info || !info.warId || info.legionId && Number(info.legionId)!==legionId)return;
      const cfg=configs.SeasonBattleTimeCfg.getById(Number(bTimeId));
      if(!cfg)return;
      // MINHE is the separate Styx team battlefield.
      if(defs.SeasonBattleFieldType && cfg.battleType===defs.SeasonBattleFieldType.MINHE)return;
      const timeCfg=configs.SeasonTimeCfg && configs.SeasonTimeCfg.getByBattleType(cfg.battleType);
      const row={warId:String(info.warId),bTimeId:Number(bTimeId),seasonId:Number(seasonId)||0,
        name:timeCfg && (timeCfg.battleTypeName || timeCfg.name) || cfg.name || '血月战场 '+bTimeId,
        week:cfg.startWeekDay,weekDay:cfg.weekDay,rank:info.rank,score:info.score,
        signUpTime:info.signUpTime,legionId:legionId};
      rows.set(row.warId,row);state.wars.set(row.warId,row);
    }
    for(const [id,info] of entries(g.ROLE.season && g.ROLE.season.hisWarMap))
      add(id,info,g.ROLE.season.seasonId);
    for(const [id,info] of entries(season && season.bTimeInfos))add(id,info,season.seasonId);
    // Index only captured filters, without decoding every page or querying players.
    let reportKeys;
    if(args.includeReportKeys){
      const types=defs.EMSeasonBattleReportType;
      const scopes=new Map([[String(types.all),'all'],[String(types.role),'players'],[String(types.guard),'guards']]);
      const keys=new Set();
      for(const {params} of e0e1PassiveAll(g,'legion_getseasonbattlereportdetail',{},account)){
        const scope=scopes.get(String(params.filter));
        if(scope)keys.add([params.warId,params.roleId,scope].join(':'));
      }
      reportKeys=[...keys];
    }
    return plain({account,legionId,reportKeys,rows:[...rows.values()].sort((a,b)=>b.bTimeId-a.bTimeId),
      note:(season?'游戏当前保留的本阴司战场记录':'只有角色自带的历史战场；在游戏里打开阴司血月战绩界面后可补全')+
        '。插件只读游戏界面收到过的数据，在游戏里看过的排名、战绩和战报才会出现。'});
  }
  if(op==='legion_roster'){
    if(args.own===true){
      if(!legionId)throw Error('当前角色未加入阴司');
      // 先用游戏内存里的本阴司信息（打开过阴司界面就有），其次用截获的成员列表回包；不再主动请求。
      const [{GET_MODULE},{ModuleLocalType}]=await Promise.all([chunk('module-manager.ts'),chunk('base-module.ts')]);
      const module=GET_MODULE(ModuleLocalType.LEGION);
      let info=module && module.legionInfo;
      if(!info || Number(info.id)!==legionId || !info.members){
        const response=captured('getLegionInfo',{legionId},{optional:true});
        info=response && (response.legion || response);
      }
      if(!info || Number(info.id)!==legionId || !info.members)
        throw Error('游戏里还没打开过本阴司成员列表，请先在游戏里打开阴司成员界面（插件不再主动请求）');
      const ids=[],memberPowers={};
      entries(info.members).forEach(([key,member])=>{
        const id=Number(member.id || key),power=member.fightPower;
        ids.push(id);
        if((typeof power==='number' || typeof power==='string' && power.trim()) &&
           Number.isFinite(Number(power)) && Number(power)>=0)memberPowers[id]=Number(power);
      });
      if(ids.some(id=>!Number.isSafeInteger(id)||id<=0) || new Set(ids).size!==ids.length ||
         !ids.includes(Number(g.ROLE.id)) || (info.memberNum!=null && ids.length!==Number(info.memberNum)))
        throw Error('本阴司当前成员名单不完整');
      return {account,legionId,memberIds:ids.map(String),memberPowers};
    }
    battlefield(args);
    const id=Number(args.legionId);
    if(!Number.isSafeInteger(id)||id<=0)throw Error('阴司ID无效');
    const response=captured('getLegionPreview',{legionId:id});
    const info=response && response.legion;
    if(!info || Number(info.id)!==id)throw Error('阴司预览返回ID不匹配');
    const members=entries(info.members).map(([key,m])=>({
      id:String(m.id||key),name:m.name,sName:m.sName,legionId:id,legionName:info.name,
      fightPower:m.fightPower,membershipSource:'当前阴司预览'}));
    const leaderId=Number(info.leaderId);
    if(Number.isSafeInteger(leaderId)&&leaderId>=100000&&!members.some(member=>Number(member.id)===leaderId))
      members.push({id:String(leaderId),name:info.leaderName,legionId:id,legionName:info.name,
        membershipSource:'当前阴司预览'});
    return plain({legionId:String(id),memberNum:info.memberNum,members});
  }
  if(op==='statistics'){
    const war=battlefield(args);
    if(seasonWarOf(war.bTimeId)!==war.warId)
      throw Error('该战场已不在游戏当前战绩记录中，只能查看本地快照');
    const result=captured('getSeasonBfRoleResult',{bTimeId:war.bTimeId});
    if(!result || !Array.isArray(result.result))throw Error('血月战绩返回结构异常');
    const seen=new Set();
    const rows=result.result.map(row=>{
      const preview=row.rolePreview || {},id=Number(preview.id || row.id);
      if(!Number.isSafeInteger(id)||id<=0||seen.has(id))throw Error('血月战绩成员ID重复或无效');
      seen.add(id);
      const out={id:String(id),name:String(preview.name || row.name || ''),
        sName:String(preview.sName || row.sName || '' )};
      for(const key of ['killRoleNum','killGuardNum','score','dieNum']){
        const value=row[key];
        if(value===undefined || value===null){out[key]=null;continue;}
        if(!Number.isFinite(value)||value<0 || key!=='score'&&!Number.isInteger(value))
          throw Error('血月战绩字段无效：'+key);
        out[key]=value;
      }
      return out;
    });
    rows.sort((a,b)=>(b.score===null?-1:b.score)-(a.score===null?-1:a.score)||Number(a.id)-Number(b.id));
    return plain({account,legionId,warId:war.warId,bTimeId:war.bTimeId,name:war.name,
      rows,fetchedAt:new Date().toISOString(),note:'所选战场本阴司战绩名单；攻城次数对应游戏 killGuardNum，死亡次数直接使用服务端 dieNum，缺失字段显示 —。'});
  }
  if(op==='ranks'){
    const war=battlefield(args);
    // bTimeId endpoints are scoped by the server to the legion's current
    // retained record. Verify warId before using them for a historical row.
    if(seasonWarOf(war.bTimeId)!==war.warId)throw Error('该战场已不在游戏当前排名记录中，可查看本地快照');
    // 阴司排名、个人排名各自来自游戏排名界面的两个分页；看过哪个就用哪个。
    const legions=captured('getSeasonBfLegionRank',{bTimeId:war.bTimeId},{optional:true});
    const roles=captured('getSeasonBfRoleRank',{bTimeId:war.bTimeId},{optional:true});
    if(!legions && !roles)captured('getSeasonBfRoleRank',{bTimeId:war.bTimeId});
    const scorePer=configs.SeasonConstantCfg && configs.SeasonConstantCfg.config && configs.SeasonConstantCfg.config.ScorePer;
    const scoreRule=Array.isArray(scorePer) && scorePer.length===3 && scorePer.every(n=>Number.isFinite(n)&&n>=0)?scorePer:undefined;
    return plain({warId:war.warId,legions:legions && legions.rank||[],roles:roles && roles.rank||[],scoreRule,
      partial:!legions || !roles});
  }
  if(op==='guard_count'){
    const war=battlefield(args),roleId=Number(args.roleId);
    if(!Number.isSafeInteger(roleId)||roleId<=0)throw Error('玩家ID无效');
    const pages=e0e1PassiveAll(g,'legion_getseasonbattlereportdetail',
      {warId:war.warId,roleId,filter:defs.EMSeasonBattleReportType.guard},account);
    const result=pages.length?pages[pages.length-1].data:null;
    if(!result)throw Error('游戏里还没打开过该玩家的攻城战报（插件不再主动请求）');
    if(!result || !Number.isSafeInteger(result.total)||result.total<0)throw Error('攻城战报未返回有效总次数');
    return {warId:war.warId,roleId,total:result.total};
  }
  if(op==='reports'){
    const war=battlefield(args),roleId=Number(args.roleId),start=args.start??0,pageSize=args.pageSize??500;
    const reportFilter=args.reportFilter || 'all';
    const end=start+pageSize-1;
    if(!Number.isSafeInteger(roleId)||roleId<=0||!Number.isSafeInteger(start)||start<0||
      !Number.isSafeInteger(pageSize)||pageSize<1||pageSize>500||!Number.isSafeInteger(end))throw Error('玩家或分页参数无效');
    const filters=new Map([['all',defs.EMSeasonBattleReportType.all],
      ['players',defs.EMSeasonBattleReportType.role],['guards',defs.EMSeasonBattleReportType.guard]]);
    if(!filters.has(reportFilter))throw Error('战报筛选参数无效');
    // 把游戏战报界面翻过的各页按位置拼起来；只用与最新一页总数一致的分页（总数变了说明有新战报插到前面）。
    const pages=e0e1PassiveAll(g,'legion_getseasonbattlereportdetail',
      {warId:war.warId,roleId,filter:filters.get(reportFilter)},account)
      .filter(entry=>Array.isArray(entry.data && entry.data.battleReports) && Number.isSafeInteger(entry.data.total));
    if(!pages.length)throw Error('游戏里还没打开过该玩家的'+(reportFilter==='guards'?'攻城':reportFilter==='players'?'玩家对战':'全部')+
      '战报，请先在游戏里查看（插件不再主动请求）');
    const total=pages[pages.length-1].data.total,slots=new Map();
    for(const entry of pages){
      if(entry.data.total!==total)continue;
      const first=Number(entry.params.start)||0;
      entry.data.battleReports.forEach((report,index)=>slots.set(first+index,report));
    }
    const reports=[];
    for(let index=start;index<=end && index<total && slots.has(index);index++)reports.push(slots.get(index));
    if(!reports.length && start<total)
      throw Error('游戏里只翻到了该玩家战报的前 '+[...slots.keys()].filter(i=>i<start).length+' 条，后面的需在游戏里继续翻页');
    const result={total};
    if(reportFilter!=='guards'){
      for(const report of reports){
        if(Number(report.battleId)>0)state.reports.set(war.warId+':'+roleId+':'+report.battleId,report);
      }
    }
    return plain({rows:reports.map(report=>{
      const building=configs.SeasonBuildingCfg.getById(report.buildingId);
      return {...report,place:building && building.buildingName || String(report.buildingId||'—')};
    }),total:result.total});
  }
  if(op==='replay'){
    battlefield(args);
    const ui=g.UIManager && g.UIManager.ins;
    if(ui && Object.values(ui.viewParams||{}).some(v=>(v.showing||v.loading) && v.ui &&
        (v.ui.battleWorld || v.ui.battleWorldOther)))throw Error('当前正在战斗，请结束后再播放战报');
    if(state.replay && state.replay.status==='opening')throw Error('上一条回放请求仍在处理');
    const report=state.reports.get(String(args.warId)+':'+Number(args.roleId)+':'+args.battleId) || args.report;
    if(!report || !report.battleId || String(report.battleId)!==String(args.battleId) ||
      ![report.roleInfo && report.roleInfo.roleId,report.tarRoleInfo && report.tarRoleInfo.roleId].some(id=>String(id)===String(args.roleId)))
      throw Error('请重新读取该玩家战报后再播放');
    if((report.roleInfo && report.roleInfo.roleId<100000) || (report.tarRoleInfo && report.tarRoleInfo.roleId<100000))
      throw Error('守卫战报不支持PVP回放');
    const token=String(Date.now())+':'+String(report.battleId);
    const replay={token,battleId:report.battleId,status:'opening',error:''};state.replay=replay;
    // Native replay can outlive an RPC timeout; dispatch once and observe it.
    Promise.resolve().then(()=>m.replaySeasonBattleReport(report,Number(args.roleId))).then(
      ()=>{replay.status='returned';},e=>{replay.status='failed';replay.error=String(e && e.message || e);});
    return {token,battleId:report.battleId};
  }
  if(op==='replay_status')return state.replay?plain(state.replay):null;
  throw Error('未知血月数据操作：'+op);
}
