// Auction deadlines use the game server clock; request spacing uses the local clock.
async function createAuctionAssistant(g,kind='war') {
  if(!['war','theater'].includes(kind))throw Error('未知拍卖类型');
  const theater=kind==='theater',lead=100;
  const load=n=>g.System.import('chunks:///_virtual/'+n);
  const [base,mods,defs,configs,dates,services,ui,cfg,data]=await Promise.all(['base-module.ts','module-manager.ts','define-index.ts','configs.ts','date-util.ts','service-manager.ts','ui-manager.ts','ui-common-cfg.ts','server-data.ts'].map(load));
  const legion=()=>mods.GET_MODULE(base.ModuleLocalType.LEGION);
  const battle=()=>mods.GET_MODULE(base.ModuleLocalType.LEGIONBATTLE);
  const clock=()=>Number(dates.default.serverTime);
  const page=()=>ui.UIManager.ins.find(cfg.CommonUICfgId.LegionAuctionUI)?.ui;
  const isOpen=p=>p?.node && p.node.isValid!==false && p.node.activeInHierarchy!==false;
  const visible=()=>{const p=page();return !!(isOpen(p) && (theater?p._curSelect===1:p._curSelect==null || p._curSelect===0));};
  let jobs=new Map(),timer=null,lease=0,generation=0,event=null,lastList=-Infinity,fixed=null,refreshSeq=0,acceptedSeq=0;
  let waiting=false,opening=false;
  const starts=new Map(),audit=[];
  const traceId=Date.now().toString(36)+'-'+Math.random().toString(36).slice(2,8);let auditSeq=0;
  function record(kind,fields={}){
    const entry={traceId,seq:++auditSeq,generation,kind,auctionKind:theater?'theater':'war',wallTime:Date.now(),serverTime:clock(),...fields};
    audit.push(entry);if(audit.length>200)audit.shift();
    if(g.console && typeof g.console.info==='function')g.console.info('[plugin.ui]',(theater?'酆都拍卖 ':'拍卖助手 ')+JSON.stringify(entry));
  }
  function rows(source,preview){
    const l=legion();if(!l)return [];
    if(!source){source=theater?(l.theaterAuctionList || []):(l.warAuctionList || l.auctionList || []);preview=!theater && l._isRealAuctionData===false;}
    const ord=new Map();
    return [...source].sort((a,b)=>a.cfgId-b.cfgId || a.id-b.id).map(a=>{
      const c=configs.AuctionCfg.getById(a.cfgId);if(!c)return null;
      const i=ord.get(a.cfgId)||0;ord.set(a.cfgId,i+1);const key=String(a.cfgId)+':'+i;
      if(preview)starts.set(key,Number(a.finalTime));
      return {key,id:a.id,cfgId:a.cfgId,name:c.name || String(a.cfgId),price:c.finalPrize,
        start:preview?Number(a.finalTime):(Number(a.activeTime)||starts.get(key)||0),end:Number(a.finalTime),preview,result:a.result,ownerId:a.ownerId,
        limited:!!(l.isServerAuctionLimitReached && (theater || a.type===1) && l.isServerAuctionLimitReached(a.cfgId))};
    }).filter(Boolean);
  }
  function nextOpen(now){
    if(legion()?.hasLegion===false)return 0;
    if(!theater)return Number(battle()?.getLegionWarAuctionStartTime?.()?.[0]) || 0;
    const starts=(legion()?.theaterAuctionList || []).filter(a=>!(Number(a.result)>0) && Number(a.activeTime)>now)
      .map(a=>Number(a.activeTime));
    if(starts.length)return Math.min(...starts);
    const schedule=configs.TheaterConstantCfg?.config?.AuctionTime;
    const weekday=Number(schedule?.[0]);
    const match=String(schedule?.[1] || '').match(/^(\d{1,2})(?::(\d{2}))?(?::(\d{2}))?$/);
    if(!Number.isInteger(weekday) || weekday<1 || weekday>7 || !match || Number(match[1])>23 || Number(match[2] || 0)>59 || Number(match[3] || 0)>59)return 0;
    const offset=8*3600000, day=86400000;
    const china=new Date(now+offset);
    const days=(weekday%7-china.getUTCDay()+7)%7;
    const start=Math.floor((now+offset)/day)*day-offset+days*day+(Number(match[1])*3600+Number(match[2] || 0)*60+Number(match[3] || 0))*1000;
    return start>now?start:start+7*day;
  }
  function catalog(current,openTime){
    if(theater || current.length)return current;
    const list=[], l=legion();
    if(openTime>0 && l?.fillLegionWarFakeAuctions?.(list,openTime))return rows(list,true);
    const candidates=new Map();
    const rank=configs.LegionDanCfg?.getById(l?.legionInfo?.dan);
    const rewards=[rank?.AuctionLegionWinReward || [],rank?.AuctionLegionLoseReward || []];
    for(const battleCfg of configs.LegionBattleCfg?.list || []){
      for(const legionRewards of rewards){
        const counts=new Map();
        for(const [id,count] of [...(battleCfg.AuctionServerReward || []),...legionRewards]){
          counts.set(id,(counts.get(id) || 0)+count);
        }
        for(const [id,count] of counts)candidates.set(id,Math.max(candidates.get(id) || 0,count));
      }
    }
    for(const [cfgId,count] of candidates){
      for(let i=0;i<count;i++)list.push({id:i,cfgId});
    }
    return rows(list,false);
  }
  // 酆都拍品 = 战场段位的战场拍品 + 本阴司累计魂魄达到的各档阴司拍品（TheaterAuctionCfg 按 group/num 分档）。
  // 只读本地配置和已缓存的战场数据，不发请求；目录由面板按所选段位与档位拼出。
  function theaterPlan(){
    try{
      const ids=v=>(Array.isArray(v)?v:[v]).map(Number).filter(n=>Number.isSafeInteger(n) && n>0);
      const tiers=configs.TheaterAuctionCfg?.list || [];
      const levels=(configs.TheaterCfg?.list || []).map(t=>({id:Number(t.id),name:String(t.name || t.id),lots:ids(t.theaterAuction),
        tiers:tiers.filter(c=>c.group===t.auctionReward).map(c=>({num:Number(c.num) || 0,lots:ids(c.auctionId)})).sort((a,b)=>a.num-b.num)}))
        .filter(l=>Number.isSafeInteger(l.id) && l.id>0);
      const items={};
      for(const l of levels)for(const id of [...l.lots,...l.tiers.flatMap(t=>t.lots)]){
        const c=configs.AuctionCfg.getById(id);if(c)items[id]={name:String(c.name || id),price:Number(c.finalPrize) || 0};
      }
      // 与游戏拍卖奖励页一致：战场进行中读本地战场数据；结算清空后用上次查询到的结算段位与魂魄。
      const m=theaterModule(),level=Number(m?.battleField?.level) || 0,field=level>0?m?.getMyLegionField?.():null;
      return {levels,items,myLevel:level || settled.level || 0,
        myPoints:field?Math.max(0,Math.floor(Number(field.auctionPoints) || 0)):settled.points};
    }catch(e){return {error:String(e.message || e)};}
  }
  const theaterModule=()=>mods.GET_MODULE(base.ModuleLocalType.LEGION_THEATER);
  const settled={level:0,points:null};
  // 只在手动读取或进场时查询一次结算段位与累计魂魄（游戏奖励页同款请求），轮询不发请求。
  async function querySettled(){
    try{
      const m=theaterModule();if(!m || Number(m.battleField?.level)>0)return;
      if(!m.myBfId && typeof m.reqBattleFieldInfo==='function')await m.reqBattleFieldInfo();
      const bfId=m.myBfId;if(!bfId)return;
      const call=(api,args)=>services.ServiceManager.ins.service(api,args,false);
      const [info,rank]=await Promise.all([call(defs.BattlefieldService.getSimpleInfo,{bfId}),
        call(defs.BattlefieldService.getBattlefieldLegionRank,{bfId,type:defs.EMBattlefieldRankType.week})]);
      if(!info?.err && info?.resp)settled.points=Math.max(0,Math.floor(Number(info.resp.auctionPoints) || 0));
      if(!rank?.err && Number(rank?.resp?.level)>0)settled.level=Number(rank.resp.level);
      record('theater-settled',{level:settled.level,points:settled.points});
    }catch(e){record('theater-settled-error',{error:String(e.message || e)});}
  }
  async function prepare(expectedGeneration=generation){
    if(!legion()?.hasLegion)throw Error('加入阴司后才能打开拍卖行');
    if(theater)await querySettled();
    if(!isOpen(page())){
      const opened=await ui.OPEN_UI(cfg.CommonUICfgId.LegionAuctionUI);
      await opened?.waitAfterOpen;
    }
    if(expectedGeneration!==generation)return status();
    const p=page();
    if(!isOpen(p))throw Error('拍卖界面尚未打开');
    if(!visible())p.setCurSelect(theater?1:0,true);
    if(!visible())throw Error('当前拍卖页签尚未开放');
    // The initial list response must not switch away from the requested tab.
    if('defaultTabApplied' in p)p.defaultTabApplied=true;
    return status();
  }
  function stop(reason='已停止'){
    record('stop',{reason,heartbeatExpired:Date.now()>lease,visible:visible(),jobs:[...jobs.values()].map(j=>({key:j.key,id:j.id,sent:j.sent,status:j.status}))});
    waiting=false;opening=false;generation++;if(timer!==null)g.clearInterval(timer);timer=null;
    for(const j of jobs.values())if(!j.done){j.done=true;j.status=reason;}
  }
  function connected(){return Date.now()<=lease && Number(data.ROLE.id)===event.role && Number(data.ROLE.legion.legionId)===event.legion;}
  function valid(){return connected() && visible();}
  function finish(){if([...jobs.values()].every(j=>j.done)){if(timer!==null){record('complete',{jobs:[...jobs.values()].map(j=>({key:j.key,id:j.id,sent:j.sent,status:j.status}))});g.clearInterval(timer);}timer=null;}}
  function status(){
    const now=clock(),openTime=nextOpen(now),current=rows();
    return {...(theater?{plan:theaterPlan()}:{}),visible:visible(),now,nextOpen:openTime,catalog:catalog(current,openTime),rows:visible()?(fixed || current):[],jobs:[...jobs.values()].map(j=>({key:j.key,status:j.status,attempts:j.attempts,done:j.done,id:j.id || null,sent:j.sent || 0,lastError:j.lastError || null})),audit:audit.slice(),waiting,running:timer!==null && !waiting};
  }
  function bindReal(real){
    fixed=real;
    for(const j of jobs.values()){
      const a=real.find(a=>a.key===j.key && a.cfgId===j.cfgId);
      if(!a){j.done=true;j.status='真实列表无此拍品';record('unmatched',{key:j.key,cfgId:j.cfgId});continue;}
      if(j.expected && (!Number.isSafeInteger(a.id) || a.id<=0 || a.name!==j.expected.name ||
          Number(a.price)!==j.expected.price || !(a.end>clock()))){
        j.done=true;j.status='拍品、价格或有效期不符，已跳过';continue;
      }
      if(a.result>0){j.done=true;j.status=Number(a.ownerId)===Number(data.ROLE.id)?'已成交给我':'竞拍已结束';record('skip',{key:j.key,id:a.id,result:a.result,reason:j.status});continue;}
      if(a.limited){j.done=true;j.status='已达限购';record('skip',{key:j.key,id:a.id,reason:j.status});continue;}
      // activeTime is not the locally computed preview countdown. Preserve the
      // armed deadline; never reject a real auction ID just because times differ.
      // 酆都各拍品自带开拍/结束时间，按真实时间触发与停止。
      if(theater){if(a.start>0)j.start=a.start;j.end=a.end;}
      j.id=a.id;j.status='已取得真实ID';
      record('matched',{key:j.key,id:j.id,cfgId:j.cfgId,previewStart:j.start,activeTime:a.start});
    }
  }
  async function refresh(gen){
    const seq=++refreshSeq,sentAt=Date.now();
    record('list-send',{request:seq});
    try{
      const r=await services.ServiceManager.ins.service(theater?defs.AuctionService.getTheaterAuctionList:defs.AuctionService.getAuctionList,{},false);
      const ignored=gen!==generation || timer===null || !!fixed || seq<acceptedSeq || !valid();
      record('list-reply',{request:seq,elapsedMs:Date.now()-sentAt,count:r.resp && r.resp.itemList && r.resp.itemList.length,code:r.err && r.err.code,error:r.err && String(r.err.error || r.err.message || r.err),ignored});
      if(ignored)return;
      if(!r.err && r.resp && Array.isArray(r.resp.itemList) && r.resp.itemList.length){
        acceptedSeq=seq;
        const real=rows(r.resp.itemList,false);if(!real.length)return;
        const l=legion();if(theater)l._theaterAuctionList=r.resp.itemList;else {if('warAuctionList' in l)l._warAuctionList=r.resp.itemList;else l._auctionList=r.resp.itemList;l._isRealAuctionData=true;}
        bindReal(real);tick();
      }
    }catch(e){record('list-exception',{request:seq,elapsedMs:Date.now()-sentAt,error:String(e.message||e)});if(gen===generation)for(const j of jobs.values())if(!j.done && !j.id)j.status='列表查询失败，继续等待';}
  }
  function send(j,gen){
    j.attempts++;j.pending++;j.next=Date.now()+100;j.status='请求中（'+j.attempts+'/2）';
    const attempt=j.attempts,sentAt=Date.now();
    Promise.resolve().then(()=>{
      if(gen!==generation || j.done || !valid())return null;
      if(theater && (clock()>=j.end || (legion().isServerAuctionLimitReached && legion().isServerAuctionLimitReached(j.cfgId)))){j.done=true;j.status='已结束或已达限购';return null;}
      j.sent=(j.sent || 0)+1;record('buy-send',{key:j.key,id:j.id,cfgId:j.cfgId,attempt,actualSent:j.sent,relativeToOpenMs:clock()-j.start});
      return services.ServiceManager.ins.service(defs.AuctionService.finalPrice,{id:j.id,cfgId:j.cfgId},false);
    }).then(r=>{
      if(r)record('buy-reply',{attempt,elapsedMs:Date.now()-sentAt,ignored:gen!==generation || j.done,key:j.key,id:j.id,cfgId:j.cfgId,ok:!r.err,code:r.err && r.err.code,error:r.err && String(r.err.error || r.err.message || r.err)});
      if(gen!==generation || j.done)return;
      j.pending--;
      if(!r){j.done=true;j.status='已停止';return;}
      if(!r.err){j.done=true;j.status='购买成功';if(r.resp && r.resp.item)legion().updateAuctionList([r.resp.item]);}
      else{
        const message=String(r.err.error || r.err.message || r.err);
        j.lastError=message;
        if(/竞拍已结束|拍卖已结束/.test(message)){j.done=true;j.status='竞拍已结束，停止';}
        else if(j.attempts>=2 && !j.pending){j.done=true;j.status='已请求2次：'+message;}
        else j.status='返回：'+message;
      }
      finish();
    }).catch(e=>{
      record('buy-exception',{attempt,elapsedMs:Date.now()-sentAt,key:j.key,id:j.id,error:String(e.message||e)});
      if(gen!==generation || j.done)return;
      j.pending--;j.lastError=String(e.message||e);
      if(j.attempts>=2 && !j.pending){j.done=true;j.status='2次请求结束：'+j.lastError;finish();}
    });
  }
  // 目录预订只在本次连接、当前角色和阴司内有效。等游戏公布时间后再进场。
  async function enterSale(gen,start){
    opening=true;
    try{
      if(!visible())await prepare(gen);
      if(gen!==generation || !waiting)return;
      if(!valid())return stop('进场期间连接或角色已变化');
      if(clock()>=start+60000)return stop('已错过本场开拍');
      const preview=rows().filter(a=>a.preview && a.start===start);
      for(const j of jobs.values()){
        j.start=start;
        j.status=preview.some(a=>a.key===j.key)?'已匹配预览，等待真实ID':'等待本场真实列表';
      }
      waiting=false;opening=false;
      record('entered',{start});
      g.clearInterval(timer);
      timer=g.setInterval(safeTick,10);
      safeTick();
    }catch(e){
      if(gen!==generation)return;
      opening=false;
      if(++event.failures<3 && clock()+1000<start){
        event.retryAt=clock()+1000;
        for(const j of jobs.values())j.status='进场未成功，等待重试';
        return;
      }
      stop('自动进入拍卖行失败：'+String(e.message||e));
    }
  }
  function safeTick(){
    try{tick();}catch(e){record('timer-exception',{error:String(e.stack||e)});stop('定时器异常，已停止');}
  }
  function tick(){
    if(timer===null)return;
    if(waiting){
      if(!connected())return stop('连接中断或角色已切换');
      if(opening)return;
      const now=clock();
      if(now<event.retryAt)return;
      if(!event.start){
        const scheduled=nextOpen(now), l=legion();
        if(scheduled>now)event.start=scheduled;
        else if(l?._isRealAuctionData===false){
          const preview=(l.warAuctionList || l.auctionList || []).find(a=>Number(a.finalTime)>now);
          if(preview)event.start=Number(preview.finalTime);
        }
      }
      // 开拍前1分钟才进入拍卖页签（与日常“定时拍卖准备”一致），提前预约不会一直占住界面。
      if(event.start && now>=event.start-60000)void enterSale(generation,event.start);
      return;
    }
    if(!valid()){stop('界面关闭或连接中断，已停止');return;}
    const now=clock(),gen=generation;
    if(!fixed){
      if(event.reserved && now>event.start+60000)return stop('本场未取得真实拍品，已停止');
      const due=[...jobs.values()].some(j=>!j.done && now>=j.start-lead);
      if(!due)return;
      // 酆都列表总是真实ID；只认未结束的拍品，避免误绑上一场的缓存。
      const real=theater ? rows().filter(a=>a.id>0 && a.end>now)
        : legion()?._isRealAuctionData===true ? rows().filter(a=>!a.preview && a.id>0) : [];
      if(real.length)bindReal(real);
      else {
        // 只在未收到真实拍品时补查，最多每秒两次，上一轮未返回时不叠发。
        if(now-lastList>=500 && !event.refreshing){
          lastList=now;
          const sale=event;
          sale.refreshing=true;
          void refresh(gen).finally(()=>{sale.refreshing=false;});
        }
        return;
      }
    }
    for(const j of jobs.values())if(!j.done && j.id && now>=j.start-lead && j.attempts<2 && Date.now()>=j.next)send(j,gen);
    finish();
  }
  return {
    revision:8,
    prepare:()=>prepare(),
    status(){if(timer!==null && !connected())stop('连接中断或角色已切换');
      lease=Date.now()+5000;if(!waiting && !visible()){if(timer!==null)stop('已离开拍卖行');fixed=null;starts.clear();}return status();},
    arm(keys){
      if(keys.length && typeof keys[0]==='object'){
        if(timer!==null)throw Error('已有拍卖任务，请先停止');
        const role=Number(data.ROLE.id),legionId=Number(data.ROLE.legion.legionId);
        if(!(role>0 && legionId>0))throw Error('请先连接角色并加入阴司');
        const pending=new Map();
        for(const {key,name,price} of keys){
          if(!/^[1-9]\d*:\d+$/.test(key) || !name || !Number.isSafeInteger(Number(price)) || Number(price)<=0)
            throw Error('目录拍品或价格无效，请重新读取');
          pending.set(key,{key,cfgId:Number(key.split(':')[0]),expected:{name,price:Number(price)},
            next:0,attempts:0,sent:0,pending:0,done:false,status:'已预约，等待上架'});
        }
        generation++;fixed=null;jobs=pending;event={role,legion:legionId,reserved:true,failures:0,retryAt:0,start:0};
        lease=Date.now()+5000;lastList=-Infinity;acceptedSeq=0;waiting=true;
        record('reserve',{keys:[...jobs.keys()]});
        timer=g.setInterval(safeTick,100);
        safeTick();
        return status();
      }
      if(!visible())throw Error(theater?'请先在游戏中进入阴司→拍卖行→酆都战场':'请先在游戏中进入阴司→拍卖行');
      if(timer!==null)throw Error('已有拍卖任务，请先停止');
      const current=rows(),now=clock(),selected=[...new Set(keys)];
      if(!selected.length)throw Error('请先勾选拍品');
      const pending=[];
      for(const key of selected){
        const a=current.find(a=>a.key===key);
        if(!a || !Number.isFinite(a.start) || a.start<=0 || (!theater && now>=a.start) || (theater && (!(a.id>0) || !(a.end>now))) || a.result>0 || a.limited)throw Error('所选拍品不可购买或倒计时无效，请刷新选择');
        pending.push({key,cfgId:a.cfgId,start:a.start,end:a.end,next:0,attempts:0,sent:0,pending:0,done:false,status:'等待开拍前100ms'});
      }
      record('arm',{keys:selected,items:pending.map(j=>({key:j.key,cfgId:j.cfgId,openTime:j.start,triggerTime:j.start-lead}))});
      generation++;fixed=null;jobs=new Map(pending.map(j=>[j.key,j]));event={role:Number(data.ROLE.id),legion:Number(data.ROLE.legion.legionId)};
      lease=Date.now()+5000;lastList=-Infinity;acceptedSeq=0;
      if(theater || legion()._isRealAuctionData===true)bindReal(current);
      timer=g.setInterval(safeTick,10);return status();
    },
    stop(){stop('手动停止');return status();},destroy(){stop('助手已卸载');},tick
  };
}

async function auctionCommand(g,op,keys=[],kind='war'){
  if(!['war','theater'].includes(kind) || !['status','prepare','arm','stop'].includes(op))throw Error('未知拍卖操作');
  const key=kind==='theater'?'__e0e1FengduAuctionAssistant':'__e0e1AuctionAssistant';
  if(g[key] && g[key].revision!==8){g[key].destroy();g[key]=null;}
  if(!g[key])g[key]=await createAuctionAssistant(g,kind);
  return g[key][op](keys);
}
