// 仅估算单个首领身上的十绝主光束覆盖。全部使用战斗秒，输入为不同召唤实体的独立时间轴。
function estimatePoisonWindow({beams, poisonDelay, duration=10, period=20,
  minGap=0, maxGap=period, tick=1/32, horizon=period, hits=[]}) {
  if (![poisonDelay,duration,period,minGap,maxGap,tick,horizon].every(Number.isFinite) ||
      poisonDelay<0 || duration<=0 || period<duration || tick<=0 || horizon<=0 || minGap<0 ||
      minGap>maxGap || maxGap/tick>10000 || horizon/period>100 || !beams.length ||
      beams.some(b => !Number.isFinite(b.start) || !(b.length>0) || !Number.isFinite(b.length) ||
        !(b.period>0) || !Number.isFinite(b.period) || horizon/b.period>100 || b.start<0 ||
        !Number.isFinite(b.weight??1) || (b.weight??1)<0)) return null;
  // start 是相对首个十绝成功施放的首次有效光束时间。权重为未加尸毒时的每秒有效伤害。
  const windows=[];
  for (const b of beams) {
    for (let t=b.start;t<horizon;t+=b.period) {
      windows.push({from:t,to:Math.min(t+b.length,horizon),weight:b.weight??1});
    }
  }
  // 独立的前段攻击可按实际伤害传入 {at,damage}，避免把一次冲击算成十秒光束。
  const pulses=hits.filter(h=>h.at>=0 && h.at<horizon && h.damage>0);
  const total=windows.reduce((a,w)=>a+(w.to-w.from)*w.weight,0)+pulses.reduce((a,h)=>a+h.damage,0);
  if (!(total>0)) return null;
  let best=null;
  for (let i=Math.ceil(minGap/tick);i<=Math.floor(maxGap/tick);i++) {
    const gap=i*tick;
    const first=gap+poisonDelay;
    let covered=0;
    for (const w of windows) {
      const n=Math.max(0,Math.floor((w.from-first)/period));
      for (let t=first+n*period;t<w.to;t+=period) {
        covered+=Math.max(0,Math.min(w.to,t+duration)-Math.max(w.from,t))*w.weight;
      }
    }
    for (const h of pulses) if (h.at>=first && (h.at-first)%period<duration) covered+=h.damage;
    if (!best || covered>best.covered+1e-8) best={gap,covered,share:covered/total};
  }
  return best;
}
// 控制链的固定相位：首潭成功帧 + 10 + 20k，错过时不追放。
function secondPoolDue(first,threshold){
  return first+10+20*Math.max(0,Math.ceil((threshold-first-10-1e-7)/20));
}

// 定时抽牌推演。未来的主动出牌未知，满手时按同系库存、对子和已知预览模拟腾位。
const BOSS_FORECAST_DEPTH=4;
function forecastBossCards({queue,hand,deck,rates,qualities,bonus,pity,reset,orange,history,random,crit,capacity=10}){
  const result=queue.slice(0,BOSS_FORECAST_DEPTH), counts=new Map(history);
  if(!result.length || result.length===BOSS_FORECAST_DEPTH)return result;
  const byId=new Map(deck.map(x=>[x.id,x]));
  const current=hand.slice();
  function merge(){
    for(let i=0;i<8;i++){
      const id=current.find(id=>current.filter(x=>x===id).length>=3 && byId.get(id)?.quality<4);
      if(id==null)break;
      const c=byId.get(id), next=q=>deck.find(x=>x.quality===q && x.element===c.element);
      let target=next(c.quality+1);
      if(!target)break;
      if(crit>0 && random.range(0,1)<crit)target=next(c.quality+2)||target;
      for(let n=0;n<3;n++)current.splice(current.indexOf(id),1);
      current.push(target.id);
    }
  }
  function makeRoom(next){
    const stock=new Map(), copies=new Map();
    for(const id of current){
      const c=byId.get(id);
      if(!c)continue;
      copies.set(id,(copies.get(id)||0)+1);
      stock.set(c.element,(stock.get(c.element)||0)+([0,1,3,9][c.quality]||0));
    }
    let best=-1,low=Infinity;
    current.forEach((id,i)=>{
      const c=byId.get(id);
      if(!c)return;
      const value=c.quality===4?0:stock.get(c.element)*3+c.quality+
        (copies.get(id)>=2?(id===next?1040:40):0);
      if(value<low){low=value;best=i;}
    });
    if(best>=0)current.splice(best,1);
  }
  for(let step=0;step<BOSS_FORECAST_DEPTH-1;step++){
    if(current.length>=capacity)makeRoom(result[step]);
    current.push(result[step]);
    if(result.length===step+1){
      let q=qualities[random.randomIndexByWeight(rates)];
      if(--pity===0 || q===3){pity=reset;q=3;}
      if(q===4 && (orange--<=0 || !deck.some(c=>c.quality===4)))q=3;
      const all=deck.filter(c=>c.quality===q);
      let choices=all.filter(c=>q!==4 || !(counts.get(c.id)>=2));
      if(!choices.length)choices=all;
      if(!choices.length)return result;
      const pairs=new Set(all.filter(c=>current.filter(id=>id===c.id).length>=2).map(c=>c.element));
      const boosted=bonus[q-1]??2500;
      const rest=Math.max(0,2500-(boosted-2500)*pairs.size/Math.max(1,choices.length-pairs.size));
      const weights=choices.map(c=>pairs.has(c.element)?boosted:rest);
      const id=choices[random.randomIndexByWeight(weights)].id;
      result.push(id);
      counts.set(id,(counts.get(id)||0)+1);
    }
    // 游戏在发牌后立即预览，再等入场动画完成进行合成。
    if(step<BOSS_FORECAST_DEPTH-2)merge();
  }
  return result;
}
if (typeof module !== 'undefined') module.exports = Object.assign(estimatePoisonWindow,{secondPoolDue,forecastBossCards,BOSS_FORECAST_DEPTH});
