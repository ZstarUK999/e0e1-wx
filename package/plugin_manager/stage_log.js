// 主线推关的复盘记录：每局开局、每次施放的理由、精英出场与断控、漏怪、主角掉血、阵亡和结算。只读，不影响决策。
// 记录先存在游戏里（g.__e0e1StageLog），由插件按序号取走写成每局一个文件；微信 Mac 端收不到控制台消息，不能走日志。
// 时间都是战斗秒；n 是本局精英编号。任何异常只停掉记录，不影响出牌。
const STAGE_LOG_KEEP=3000, STAGE_LOG_EVERY=5;
const LEAK_DOOR=700, LEAK_OPEN=300; // 越过这条线算漏：堵门时在真身左侧，没带风煞时离主角约 260
const HERO_NEAR=200;                // 在这以内自爆算撞到主角
function createStageLog(g,modules){
  const store=g.__e0e1StageLog??={seq:0,items:[]};
  const round=(n,d=1)=>Number.isFinite(n)?+n.toFixed(d):n===Infinity?99:null;
  const name=e=>String(e.compMonster?.config?.name||'');
  const strong=e=>[1,2].includes(e.compMonster?.config?.type);
  function push(L,e,data){
    store.seq=Math.max(Date.now(),store.seq+1);
    store.items.push({seq:store.seq,m:L.id,e,t:round(L.world.battleTime?.battleTime),...data});
    if(store.items.length>STAGE_LOG_KEEP)store.items.splice(0,store.items.length-STAGE_LOG_KEEP);
  }
  // 出错就停掉本局记录并留一行原因，战斗照常。
  function guard(L,run){
    if(!L || L.broken)return;
    try{run();}
    catch(e){L.broken=true;try{push(L,'broken',{message:String(e?.message||e).slice(0,200)});}catch(_){}}
  }
  function open(j){
    const w=j.world, o=w.options, stage=o.stageConfig;
    const L=j.log={id:Date.now()+'-'+(Number(stage?.id)||0),world:w,units:new Map(),count:0,small:{},leaks:{},hits:{},killer:new Map(),
      dead:[],casts:{},hp:null,hpSaid:null,taken:{},takenAll:{},lastSample:-Infinity,off:[]};
    guard(L,()=>{
      const on=(key,fn,first)=>{const s=w.battleSignal?.[key];if(s?.on){const h=(...a)=>guard(L,()=>fn(...a));s.on(h,L,first);L.off.push(()=>s.off?.(h,L));}};
      // 小鬼自爆后马上销毁，名字和编号要当场存下。
      on('$dead',(e,_,why)=>{if(e?.compMonster && !L.dead.some(d=>d.uid===e.uuid))L.dead.push({uid:e.uuid,name:name(e),elite:strong(e),x:e.transform?.position?.x,strike:why===2 || e.compDead?.strike===true});});
      on('$killBySkill',(a,b,skill,ctx,at,target)=>{if(target?.compMonster)L.killer.set(target.uuid,skill);});
      // 游戏自己的退出处理会当场发结算，要排在它前面。
      on('battleQuitSignal',()=>{L.quit=true;},1);
      push(L,'open',{wall:Date.now(),rules:STAGE_RULES,stage:stage?.id,name:stage?.stageName,waves:stage?.phase?.length,hard:o.hardLevel});
    });
  }
  // 每本书现在能不能放、卡在哪。断控和漏怪时附上，用来判断是没书、没符能还是规则没选它。
  function books(L){
    return (L.snap?.books||[]).map(b=>{
      const lack=b.cost.map((n,i)=>n>L.snap.energy[i]?'火水土风'[i]+Math.ceil(n-L.snap.energy[i]):'').join('');
      return [b.id,(b.cd??0)>0?'冷却'+Math.ceil(b.cd):lack?'缺'+lack:b.ready?'可放':'不可放'];
    });
  }
  function wave(w){return (w.statistics?.get?.('PassedPhaseIndex',0)||0)+1;}
  // 阵亡和掉血。结算前也要补一次，否则撞死主角的最后一击记不到。
  function settle(L,hero,monsters){
    for(const d of L.dead.splice(0)){
      const u=L.units.get(d.uid)||{}, how=!d.strike?'打死':d.x<=HERO_NEAR?'撞主角':'撞真身';
      if(d.elite)push(L,'dead',{n:u.n,name:d.name,x:round(d.x,0),how,skill:d.strike?undefined:L.killer.get(d.uid),min:round(u.min,0)});
      else{L.small[how]=(L.small[how]||0)+1;if(how==='撞主角')L.hits[d.name]=(L.hits[d.name]||0)+1;}
      L.units.delete(d.uid);L.killer.delete(d.uid);
    }
    const hp=hero?.compLife?.current, max=hero?.compLife?.max;
    if(!Number.isFinite(hp) || !(max>0))return;
    L.hp=hp/max;
    if(L.hpSaid==null || L.hp>L.hpSaid)L.hpSaid=L.hp;
    // 每掉 2% 记一次，附最靠前的几只怪。
    if(L.hpSaid-L.hp>=0.02 || hp<=0 && L.hpSaid>0){
      push(L,'hurt',{hp:round(L.hp*100),loss:round((L.hpSaid-L.hp)*100),from:shares(L.taken),front:front(monsters)});L.hpSaid=L.hp;L.taken={};
    }
  }
  // 主角每次掉血的来源。怪物技能打中时，掉血信号后面紧跟 $SkillDamageBear；鬼仆燃血这类自损没有。
  function bindHero(L,hero){
    const sig=hero?.compCharacterSignal;
    if(!sig || L.hero===hero)return;
    L.hero=hero;
    let last=null;
    const add=(from,n)=>{for(const box of [L.taken,L.takenAll])box[from]=(box[from]||0)+n;};
    const on=(key,fn)=>{const s=sig[key];if(s?.on){const h=(...a)=>guard(L,()=>fn(...a));s.on(h,L);L.off.push(()=>s.off?.(h,L));}};
    on('$charHpChange',(delta,now,max)=>{last=null;if(delta<0 && max>0){last=-delta/max*100;add('自损或其他',last);}});
    on('$SkillDamageBear',id=>{if(last!=null){add('自损或其他',-last);add('怪物'+id,last);last=null;}});
  }
  const shares=box=>Object.fromEntries(Object.entries(box).map(([k,n])=>[k,round(n)]).filter(([,n])=>n>0));
  // 游戏自己按书累计的实际扣血，不含溢出和护盾；增伤书给别人加的伤害算在别的书上。
  function damage(L){
    const st=L.world.statistics, get=k=>Number(st?.get?.(k,0))||0, out={};
    for(const b of L.snap?.books||[])out[b.id]=Math.round(get('SpecialCardDamage'+b.id));
    for(const [k,name] of [['TotalDamage','总'],['CardDamage','符咒'],['PetDamage','鬼仆'],['AttackDamage','普攻'],['CardDamageEpic','法器'],['BaseDamage','基地'],['FashionDamage','时装'],['DesireDamage','三尸'],['FlagDamage','战旗'],['StoreDamage','蓄伤']])out[name]=Math.round(get(k));
    return out;
  }
  // 主角属性和鬼仆，用来确认两局实力是否一样。
  function profile(L,j){
    const w=L.world, hero=w.getHeroByHeroIndex?.(j.hero), key=modules?.cfg?.BattleAttributeKey||{}, pet=w.getPetByHeroIndex?.(j.hero)?.compPet;
    const attrs={};
    for(const k of ['ATK_V','DMG_ALL','SKILL_CRIT','SKILL_CRIT_PWR','DMG_ELITE','DMG_RARESKILL','RARESKILL_CD']){
      const v=key[k]==null?null:hero?.compAttributes?.get?.(key[k]);
      if(v!=null)attrs[k]=round(Number(v?.toNumber?v.toNumber():v),3);
    }
    return {attrs,maxHp:round(hero?.compLife?.max,0),pet:pet?.config?.id,links:pet?.linkedEnergySkills?[...pet.linkedEnergySkills].map(x=>x?.id??x).filter(Number.isFinite):undefined};
  }
  // 每次轮询：精英出场、控制接续、漏怪、掉血、阵亡。
  function watch(j,now,ctx,hero,read){
    const L=j.log;
    if(L.ended)return;
    guard(L,()=>{
      bindHero(L,hero);
      const monsters=L.lastMonsters=read();
      const door=!!L.snap?.door, line=door?LEAK_DOOR:LEAK_OPEN;
      const life=new Map((ctx?.pickupMonsters||[]).map(e=>[e.uuid,e.compLife]));
      const pulled=m=>/(牛头将军|吞生药炉)$/.test(m.name) && L.snap?.vortexes?.some(x=>Math.abs(x-m.x)<=VORTEX_REACH);
      for(const m of monsters){
        let u=L.units.get(m.uid);
        if(!u){
          u={n:m.elite?++L.count:0,name:m.name,min:m.x,since:now};L.units.set(m.uid,u);
          if(m.elite)push(L,'spawn',{n:u.n,name:m.name,boss:m.boss||undefined,x:round(m.x,0),wave:wave(L.world),hp:round(life.get(m.uid)?.max,0)});
        }
        u.min=Math.min(u.min,m.x);
        if(m.x<line && !u.out){
          u.out=true;
          if(m.elite)push(L,'leak',{n:u.n,name:m.name,x:round(m.x,0),held:u.held||false,step:L.step,books:books(L)});
          else L.leaks[m.name]=(L.leaks[m.name]||0)+1;
        }else if(m.x>line+100)u.out=false;
        if(!m.elite || !m.inRange)continue;
        const held=Math.max(m.iceLeft,m.stunLeft)>0 || !!pulled(m);
        if(held){
          if(!u.held)push(L,'held',{n:u.n,x:round(m.x,0),by:pulled(m)?'黄天令':m.iceLeft>=m.stunLeft?'冰冻':'眩晕',gap:round(now-u.since)});
          u.held=true;u.since=now;u.said=false;
        }else{
          if(u.held){u.held=false;u.since=now;}
          // 断控超过 1.5 秒才记，正常交接的空隙不算。
          if(!u.said && now-u.since>1.5){
            u.said=true;
            push(L,'free',{n:u.n,name:m.name,x:round(m.x,0),armor:m.armorLeft>0||undefined,immune:m.immuneIce&&m.immuneStun||undefined,
              body:round(L.snap?.decoyLeft)||undefined,step:L.step,books:books(L)});
          }
        }
      }
      settle(L,hero,monsters);
      if(L.snap && now-L.lastSample>=STAGE_LOG_EVERY){
        L.lastSample=now;
        const s=L.snap;
        push(L,'state',{wave:wave(L.world),hp:round(L.hp*100),hand:[s.occupied,s.capacity],energy:s.energy.map(n=>round(n,0)),monsters:monsters.length,
          front:front(monsters.filter(m=>!m.elite)).slice(0,2),
          elites:monsters.filter(m=>m.elite).map(m=>[L.units.get(m.uid)?.n,round(m.x,0),round(m.iceLeft),round(m.stunLeft),round(life.get(m.uid)?.current/life.get(m.uid)?.max*100,0)]),
          body:round(s.decoyLeft),decoys:s.decoyCasts.length,vortexes:s.vortexes.map(x=>round(x,0)),gales:s.galeCasts.length,scrolls:s.scrolls.length,pools:s.pools?.map(x=>round(x)),
          placed:s.placed.map(p=>[p.id,round(p.x,0),round(p.nextIn)]),books:books(L),step:L.step,
          held:L.action?.held,scale:round(L.world.battleTime?.timeScale),damage:damage(L)});
      }
    });
  }
  const front=list=>list.slice().sort((a,b)=>a.x-b.x).slice(0,5).map(m=>[m.name,Math.round(m.x)]);
  // 决策之后、施放之前调用。
  function decide(j,snap,action){
    const L=j.log;
    guard(L,()=>{
      if(!L.snap)push(L,'deck',{elites:snap.elites,door:snap.door,books:snap.books.map(b=>[b.id,b.skill?.id??b.skill,b.cost]),...profile(L,j)});
      L.snap=snap;L.step=action.reason;L.action=action;
    });
  }
  // 游戏确认施放后调用；没有对应决策的是玩家手动放的。
  function confirm(j,id,book,ours){
    const L=j.log;
    guard(L,()=>{
      const a=ours?L.action:null, m=a?.target!=null && L.snap?.monsters?.find(x=>x.uid===a.target);
      if(book)L.casts[id]=(L.casts[id]||0)+1;
      push(L,book?'cast':'card',{id,why:a?a.reason:'手动',x:book?round(a?.point?.x,0)??undefined:undefined,
        n:m?L.units.get(m.uid)?.n:undefined,target:m?m.name:undefined,left:m?round(Math.max(m.iceLeft,m.stunLeft)):undefined,
        energy:L.snap?.energy.map(n=>round(n,0)),hand:L.snap?.occupied,
        // 出牌前手里的牌（含打出的这张；还在入场或合成动画里的不算），用来复盘留牌。
        cards:book?undefined:L.snap?.cards?.map(c=>c.id)});
    });
  }
  const note=(j,e,data)=>guard(j.log,()=>push(j.log,e,data));
  function end(j,win,why){
    const L=j.log;
    if(!L || L.ended)return;
    guard(L,()=>{
      const w=L.world, hero=w.getHeroByHeroIndex?.(j.hero);
      settle(L,hero,L.lastMonsters||[]);
      const phase=w.options.stageConfig?.phase||[], cleared=phase.indexOf(w.statistics?.get?.('MaxWave',0))+1;
      push(L,'end',{win,quit:L.quit||undefined,why,wave:wave(w),cleared,waves:phase.length,hp:round(L.hp*100),casts:L.casts,small:L.small,
        smallLeaks:L.leaks,smallHits:L.hits,taken:shares(L.takenAll),damage:damage(L),fullLoss:j.stats?.fullLoss,
        // 抽牌预测：第 1～4 张各 [命中, 样本]；draws 比第 1 张样本多出来的，是当时没有预览的抽牌。
        forecast:j.accuracy?.map(a=>[a.hits,a.n]),draws:j.timedDraws,stopped:j.stopReason||undefined,
        alive:front([...(L.lastMonsters||[])])});
    });
    L.ended=true;
  }
  function close(j,why){
    end(j,null,why);
    for(const off of j.log?.off.splice(0)||[])try{off();}catch(_){}
  }
  return {open,watch,decide,confirm,note,end,close};
}
