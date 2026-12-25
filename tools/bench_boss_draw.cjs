// 离线抽牌对照。参数为本机微信 77 版 game.js、首领演练快照、输出 JSON、配对轮数。
// 只提取抽卡函数，使用模拟战场和配置；不启动客户端。仅用于可信的本机游戏文件。
const fs=require('node:fs'),vm=require('node:vm'),assert=require('node:assert/strict');
const {forecastBossCards,BOSS_FORECAST_DEPTH}=require('../package/plugin_manager/boss_timing.js');
const offsets=Array.from({length:BOSS_FORECAST_DEPTH},(_,i)=>i);
const plan=require('../package/plugin_manager/pve_strategy.js');
const [game,snapshot,out,n='200']=process.argv.slice(2);
const source=fs.readFileSync(game,'utf8'), snap=JSON.parse(fs.readFileSync(snapshot,'utf8'));
const ids=Object.keys(Object.values(snap.leftTeam.team)[0].skillLevel).map(Number).filter(x=>x>=21000&&x<60000);
const deck=ids.map(id=>({id,quality:Math.floor(id/1000)%10,element:Math.floor(id/10000)-1}));
assert.equal(deck.length,16);
const byId=new Map(deck.map(c=>[c.id,{...c,elementalType:c.element}]));
const cfg={quality:[1,2,3,4],Rates:[80,15,4,1],guarantTime:[20]};
const start=source.indexOf('getRandomDrawCard=function'), end=source.indexOf(',i.getMergeTargetId=',start);
assert.ok(start>=0&&end>start&&end-start<5000);
const fn=source.slice(start,end).split(',i.getRandomCard=')[1];
const draw=vm.runInNewContext('('+fn+')',{b:{getById:()=>cfg},y:{getById:()=>null},
  _:{getById:id=>byId.get(id)},r:{print(){}},o:{}},{timeout:500});
class Random{
  constructor(seed){this._seed=seed;}
  range(a,b){this._seed=(9301*this._seed+49297)%233280;return a+(b-a)*this._seed/233280;}
  randomIndexByWeight(weights){
    let x=this.range(0,weights.reduce((a,b)=>a+b,0));
    for(let i=0;i<weights.length;i++){if(x<weights[i])return i;x-=weights[i];}
    return 0;
  }
}
const bonus=[3250,3000,2875,2500],crit=.24,points=[0,1,5,18,60];
const all=new Map(ids.map(id=>[id,1]));
function round(seed,extended){
  const history=new Map();
  history.inc=(id,n)=>history.set(id,(history.get(id)||0)+n);
  const runtime={cardSameRateAdd:bonus,drawCardLog:history,orangeCardMax:4};
  const world={options:{stageConfig:{id:101}},battleTime:{},cardRandom:new Random(seed)};
  const helper={getCardDrawRuntime:()=>runtime,getCanUseCommonCard:()=>all};
  const hand=[],rows=[],energy=[0,0,0,0];
  let merges=0,lost=0,newPairs=0;
  function preview(){
    const pairs=new Map();
    for(const c of deck)if(hand.filter(x=>x===c.id).length>=2){
      if(!pairs.has(c.quality))pairs.set(c.quality,new Set());
      pairs.get(c.quality).add(c.element);
    }
    return draw.call(helper,world,[],false,pairs,0);
  }
  let next=preview();
  for(let i=0;i<100;i++){
    const predict=()=>forecastBossCards({queue:[next],deck,hand,history,bonus,crit,
      pity:runtime.guarantTime,orange:runtime.orangeCardMax,reset:cfg.guarantTime[0],
      rates:cfg.Rates,qualities:cfg.quality,random:new Random(world.cardRandom._seed)});
    const beforePlay=predict();
    if(hand.length===10){
      const action=plan({mode:'boss',source:'legion-shipping',type:12,stage:101,monster:4006,
        localPve:true,running:true,targetable:true,capacity:10,occupied:10,drawIn:.1,actionSeconds:.3,
        remaining:300,energy,books:[{id:111100,used:1,ready:false,cost:[10,10,10,10]}],
        preview:next,lookahead:extended?beforePlay:beforePlay.slice(0,3),
        cards:hand.map((id,uid)=>({...byId.get(id),uid,point:{},ready:true,mergeable:byId.get(id).quality<4}))});
      if(action.action==='card')hand.splice(action.uid,1);
    }
    const prediction=hand.length===9?predict():beforePlay;
    rows.push({index:i+1,hand:hand.slice(),beforePlay,prediction,actual:next});
    if(hand.length>=10){lost++;next=preview();continue;}
    const added=byId.get(next);
    if(added.quality<4 && hand.filter(id=>id===next).length===1)newPairs++;
    hand.push(next);energy[added.element-1]+=2*points[added.quality];
    next=preview();
    for(;;){
      const c=deck.find(c=>c.quality<4&&hand.filter(x=>x===c.id).length>=3);
      if(!c)break;
      const q=Math.min(4,c.quality+1+Number(world.cardRandom.range(0,1)<crit));
      for(let j=0;j<3;j++)hand.splice(hand.indexOf(c.id),1);
      hand.push(deck.find(x=>x.element===c.element&&x.quality===q).id);
      energy[c.element-1]+=2*(points[q]-3*points[c.quality]);merges++;
    }
  }
  const hits=offsets.map(k=>rows.filter((r,i)=>i+k<rows.length && r.prediction[k]===rows[i+k].actual).length);
  const beforeHits=offsets.map(k=>rows.filter((r,i)=>i+k<rows.length && r.beforePlay[k]===rows[i+k].actual).length);
  return {hits,beforeHits,newPairs,merges,lost,total:energy.reduce((a,b)=>a+b),min:Math.min(...energy),energy,rows};
}
const pairs=[];
for(let i=0;i<Number(n);i++){
  const seed=Number(snap.randomSeed)+10000+i;
  pairs.push([round(seed,false),round(seed,true)]);
}
const stats={};
for(const key of ['newPairs','merges','lost','total','min']){
  const avg=a=>a.reduce((v,x)=>v+x,0)/a.length;
  const diffs=pairs.map(([a,b])=>b[key]-a[key]),delta=avg(diffs);
  const se=Math.sqrt(avg(diffs.map(x=>(x-delta)**2))/Math.max(1,pairs.length-1));
  stats[key]={base:avg(pairs.map(p=>p[0][key])),extended:avg(pairs.map(p=>p[1][key])),delta,ci95:[delta-1.96*se,delta+1.96*se]};
}
const hits=pairs[0].map(r=>r.hits);
const accuracy=offsets.map(k=>{
  const n=(100-k)*pairs.length;
  const count=key=>pairs.reduce((sum,p)=>sum+p[1][key][k],0);
  return {position:k+1,n,before:count('beforeHits')/n,after:count('hits')/n};
});
const report={rounds:pairs.length,accuracy,baseDepth:3,extendedDepth:BOSS_FORECAST_DEPTH,assumptions:{cfg,bonus,crit,orangeLimit:4,handLimit:10,draws:100},
  beforeHits:pairs[0].map(r=>r.beforeHits),
  hits,denominators:offsets.map(k=>100-k),stats,firstPair:pairs[0]};
fs.writeFileSync(out,JSON.stringify(report,null,2));
console.log(JSON.stringify({accuracy,stats}));
