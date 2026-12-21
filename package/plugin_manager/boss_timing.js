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

// 抽牌预测已移入 pve_hand.js（首领与堵门共用），这里保留 CommonJS 兼容导出。
if (typeof module !== 'undefined') {
  const {forecastBossCards,BOSS_FORECAST_DEPTH}=require('./pve_hand.js');
  module.exports = Object.assign(estimatePoisonWindow,{secondPoolDue,forecastBossCards,BOSS_FORECAST_DEPTH});
}
