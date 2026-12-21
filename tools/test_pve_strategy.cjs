// 只验证双模式单步决策，无游戏连接或操作。
const assert = require('node:assert/strict');
const plan = require('../package/plugin_manager/pve_strategy.js');
const point = {x:905,y:0};
const ten = {id:111100,element:1,cost:[10,10,10,10],point,used:0,ready:true};
const pool = {id:111500,element:2,cost:[0,20,10,10],point,used:0,ready:true};
const base = {type:4,stage:1,source:'world-boss',monster:4001,mode:'boss',
  localPve:true,running:true,targetable:true,capacity:8,occupied:6,drawIn:5,
  actionSeconds:0.4,remaining:300,energy:[20,40,30,30],books:[ten,pool],cards:[]};
const step = patch => plan({...base,...patch});
const gate = {type:6,mode:'gate'};
const card = {uid:1,id:21000,quality:1,element:1,mergeable:true,ready:true,triggersSurge:true,point};
const cards = [card,{...card,uid:2},{...card,id:31000,uid:3,element:2}];
for (const type of [1,2,10,11,14,17,24,26,29]) {
  for (const mode of ['gate','boss']) if (!(mode==='gate' && type===10)) assert.equal(step({mode,type}).reason,'范围外');
}
const dragon = {type:9,source:'world-boss-cross-server',activity:6005,monster:4005};
assert.equal(step(dragon).id,ten.id);
assert.equal(step({...dragon,activity:6094}).reason,'范围外');
assert.equal(step({...dragon,source:'activity'}).reason,'范围外');
assert.equal(step({type:12,stage:101,source:'legion-shipping',monster:4006}).id,ten.id);
assert.equal(step({stage:8,monster:4004}).id,ten.id);
assert.equal(step({pending:true}).action,'wait');
assert.equal(step({...gate,cutLine:[1,2],targetable:false}).action,'swipe');
assert.equal(step(gate).id,pool.id);
assert.equal(step({...gate,type:27,books:[ten,{...pool,used:1}]}).id,ten.id);
assert.equal(step({...gate,books:[{...pool,point:null}]}).action,'wait');
assert.equal(step({cards,occupied:8,preview:21000,drawIn:0.5}).uid,3);
const geng={ready:true,used:0,drawReduction:4,fastInterval:3};
assert.equal(step({cards,occupied:7,drawIn:3,geng}).action,'pet','第二抽还有3秒，不提前拆牌');
assert.equal(step({cards,occupied:7,drawIn:3,geng:{...geng,fastInterval:1}}).action,'card');
assert.equal(step({geng}).action,'pet');
assert.equal(step({remaining:0}).action,'wait');
assert.equal(step({...dragon,stage:2}).reason,'范围外');
assert.equal(step({...dragon,monster:14010}).reason,'范围外');
const cooling={...ten,ready:false,used:1};
assert.equal(step({books:[cooling],geng}).action,'pet');
assert.equal(step({books:[cooling],geng:{...geng,used:1},tenIn:5}).action,'wait');
assert.equal(step({books:[cooling,pool]}).id,pool.id);
assert.equal(step({books:[{...ten,used:1},{...pool,used:1}],coverageGap:true}).id,ten.id);
const combo={comboAvailable:true,books:[cooling,{...pool,used:1},
  {...ten,id:110100,cost:[20,0,0,0]}]};
assert.equal(step(combo).action,'wait');
assert.equal(step({...combo,energy:[30,10,10,10]}).id,110100);
const end={books:[cooling],cards,remaining:60,surge:{layers:0,left:0}};
assert.equal(step({...end,remaining:61}).action,'wait');
assert.equal(step(end).action,'card');
assert.equal(step({...end,surge:{layers:8,left:4}}).action,'wait');
assert.equal(step({...end,surge:{layers:8,left:0.6}}).reason,'续符咒涌动');
assert.equal(step({...end,remaining:0.3,surge:{layers:8,left:0.6}}).action,'wait');
const timing = require('../package/plugin_manager/boss_timing.js');
const hand=[21000,21000], queue=[21000], history=new Map();
const forecast=timing.forecastBossCards({queue,hand,history,capacity:3,
  deck:[card,{...card,id:22000,quality:2}],rates:[1],qualities:[1],bonus:[3250],
  pity:20,reset:20,orange:0,random:{randomIndexByWeight:()=>0},crit:0});
assert.deepEqual(forecast,Array(4).fill(21000));
assert.deepEqual(hand,[21000,21000]);
assert.deepEqual(queue,[21000]);
assert.equal(history.size,0);
const beam = start => ({start,length:10,period:20});
const opts = {beams:[beam(1.8)],poisonDelay:1,maxGap:2,horizon:60};
assert.equal(timing(opts).gap,0.8125);
assert.equal(timing({...opts,poisonDelay:0.2}).gap,1.59375);
assert.equal(timing({...opts,beams:[beam(0)],minGap:0.25}).gap,0.25);
assert.ok(Math.abs(timing({...opts,horizon:61.8,beams:[beam(1.8),beam(11.8)]}).share-0.5)<1e-9);
assert.ok(timing({...opts,beams:[beam(1.8),beam(11.8)]}).share>0.5);
assert.equal(timing({...opts,beams:[beam(1.8),beam(21.8)]}).gap,0.8125);
assert.equal(timing({...opts,beams:[]}),null);
assert.equal(timing({...opts,hits:[{at:1.2,damage:50}]}).gap,0.1875);
assert.equal(step({books:[cooling,pool],poolDueIn:0.8}).action,'wait');
const lead={id:410,ready:true,used:0};
assert.equal(step({lead}).id,ten.id);
assert.equal(step({lead,books:[cooling],tenActive:true}).id,410);
const mark={...end,lead:{...lead,ready:false},monsterUid:42,
  weave:{equipped:true,target:42,layers:2,left:4},
  cards:[{...card,target:42,hits:1,hitDelay:0.1},{...card,uid:2,target:42,hits:4,hitDelay:0.5}]};
assert.equal(step(mark).action,'wait','标记不拆对子');
const singles={...mark,occupied:7,cards:[mark.cards[0],{...mark.cards[1],id:31100}]};
assert.equal(step(singles).uid,2);
assert.equal(step({...singles,remaining:200}).action,'wait');
assert.equal(step({...singles,occupied:4}).action,'wait');
assert.equal(step({...mark,occupied:8,drawIn:0.1,cards:[...mark.cards,{...mark.cards[0],uid:3}]}).action,'wait');
assert.equal(step({...mark,occupied:8,drawIn:0.1,cards:[...mark.cards,{...mark.cards[0],uid:3,id:31100}]}).uid,3);
assert.equal(step({...mark,monsterUid:43}).action,'wait');
assert.equal(step({...mark,weave:{...mark.weave,layers:6}}).action,'wait');
assert.equal(step({...mark,weave:{...mark.weave,left:0.2}}).action,'wait');
assert.equal(step({...mark,weave:null,surge:{equipped:true,layers:8,left:0.4}}).reason,'续符咒涌动');
// 织魂节奏：按标记剩余时间倒推，最后几次动作才出；到 6 即停，来不及 6 保 3。
const loose=n=>Array.from({length:n},(_,i)=>({...card,uid:10+i,id:21000+i*100,target:42,hits:1,hitDelay:0.1}));
const fresh={...mark,occupied:4,weave:{equipped:true,target:42,layers:0,left:8}};
assert.equal(step({...fresh,cards:loose(6)}).action,'wait','标记刚挂上先蓄牌');
assert.equal(step({...fresh,cards:loose(6),weave:{...fresh.weave,left:3}}).reason,'织魂到点追6层');
assert.equal(step({...fresh,cards:loose(3)}).action,'wait');
assert.equal(step({...fresh,cards:loose(3),weave:{...fresh.weave,left:2}}).reason,'织魂到点追3层');
assert.equal(step({...fresh,cards:loose(6),weave:{...fresh.weave,left:2}}).reason,'织魂到点追3层','来不及 6 层就保 3 层');
assert.equal(step({...fresh,cards:loose(2),weave:{...fresh.weave,layers:3,left:1}}).action,'wait','过 3 层到不了 6 不再追');
assert.equal(step({...fresh,cards:loose(3),weave:{...fresh.weave,layers:3,left:1.5}}).reason,'织魂到点追6层');
assert.equal(step({...fresh,cards:loose(6),weave:{...fresh.weave,left:3},remaining:61}).action,'wait','60 秒前不主动追层');
const both=[{...loose(1)[0],target:7},{...loose(2)[1],triggersSurge:true}];
assert.equal(step({...fresh,cards:[{...both[0],triggersSurge:true},both[1]],surge:{equipped:true,layers:8,left:0.4},
  lead:{...lead,ready:false},weave:{...fresh.weave,layers:5}}).uid,11,'续涌动优先用能命中标记的牌');
assert.equal(step({...gate,geng}).action,'book');
const xuan={id:412,ready:true,used:0,links:[{id:407,order:1,drawReduction:4,fastInterval:3}]};
assert.equal(step({lead:xuan,tenIn:0.25}).id,412);
assert.equal(step({lead:{...xuan,coldFeatherLeft:6},tenIn:0.25}).id,ten.id);
assert.equal(step({lead:xuan,tenIn:0.25,cards,occupied:7,drawIn:4}).action,'pet');
assert.equal(step({lead:{id:408,ready:true},tenIn:0.25}).id,ten.id);
assert.equal(step({lead:xuan,tenIn:9}).id,ten.id);
assert.equal(step({books:[cooling,pool],poolDueIn:12}).id,pool.id);
// 万尸瀑潭一直在场、尸毒不叠加：第二个潭在首潭毒结束后放，之后只有首领身上 3 秒以上没毒才补。
const frostX={id:111400,element:2,cost:[0,30,0,10],point,used:0,ready:true};
const usedPool={...pool,used:1}, cold={...ten,ready:false,used:1,cd:20};
assert.equal(step({books:[cold,usedPool],poolsOut:1,poisonLeft:0}).reason,'第二潭错开');
assert.equal(step({books:[cold,usedPool],poolsOut:1,poisonLeft:6}).action,'wait','毒还在不放第二潭');
assert.equal(step({books:[cold,usedPool,frostX],poolsOut:1,poisonLeft:6,energy:[10,50,20,40]}).action,'wait','毒还在时也给第二潭留水');
assert.equal(step({books:[cold,usedPool,frostX],poolsOut:2,poisonGap:0,energy:[10,50,20,40]}).id,111400,'两潭齐了水就能铺书');
assert.equal(step({books:[cold,usedPool],poolsOut:2,poisonLeft:0,poisonGap:1}).action,'wait','两个潭够了');
assert.equal(step({books:[cold,{...usedPool,used:2}],poolsOut:2,poisonLeft:0,poisonGap:6}).action,'wait','两潭相位空档不补');
assert.equal(step({books:[cold,{...usedPool,used:2}],poolsOut:2,poisonLeft:0,poisonGap:13}).reason,'补潭');
assert.equal(step({books:[cold,usedPool]}).action,'wait','没有在场数量只放首潭');
// 富余铺书：留够下一次十绝，同一本场上满 3 个不再放。
const fire={id:110100,element:1,cost:[20,0,0,0],point,used:0,ready:true};
const rich={books:[cold,usedPool,fire],poolsOut:2,poisonGap:0,energy:[60,40,30,30]};
assert.equal(step(rich).reason,'富余铺书');
assert.equal(step({...rich,books:[cold,usedPool,{...fire,live:3}]}).action,'wait');
assert.equal(step({...rich,castRefund:8,books:[cold,usedPool,{...fire,live:3}]}).id,110100,'满 3 个仍放书换返能');
assert.equal(step({...rich,energy:[30,40,30,30]}).action,'wait','不动下一次十绝的预算');
const frost={id:111400,element:2,cost:[0,30,0,10],point,used:0,ready:true};
assert.equal(step({...rich,books:[cold,usedPool,{...fire,live:2},{...frost,live:0}],energy:[60,80,30,30]}).id,111400,'场上少的先放');
assert.equal(step({...rich,castRefund:8,energy:[60,80,30,30],books:[cold,usedPool,{...fire,live:3},{...frost,live:1}]}).id,111400,'未满的书优先');
// 缺土时先放不耗紧缺符能的书换随机返能（铜钱鬼剑只花火），霜轮要花万尸瀑的水，不放。
const starve={books:[cold,pool,frost,fire],energy:[62,44,7,37]};
assert.equal(step({...starve,castRefund:8}).id,110100);
assert.equal(step({...starve,castRefund:8}).reason,'缺能先放书换返能');
assert.equal(step({...starve,castRefund:8,books:[cold,pool,frost]}).action,'wait','霜轮挤占万尸瀑的水');
assert.equal(step({...starve,castRefund:8,energy:[62,54,5,37],books:[cold,pool,frost]}).action,'wait','水刚够两潭时也不放霜轮（演练实况）');
assert.equal(step({...starve,books:[cold,pool,frost]}).action,'wait','没有返能来源时不乱放');
assert.equal(step({...starve,castRefund:8,books:[cold,pool,{...fire,cost:[20,0,10,0]}]}).action,'wait','不花紧缺的土');
// 满手等临近抽牌再腾位；原生合成卡住时不再等。
const singles2=[{...card,uid:31,id:21100,triggersSurge:false},{...card,uid:32,id:31100,element:2,triggersSurge:false}];
assert.equal(step({books:[cold],cards:singles2,occupied:8,drawIn:5}).action,'wait');
assert.equal(step({books:[cold],cards:singles2,occupied:8,drawIn:0.6}).action,'card');
assert.equal(step({books:[cold],cards:singles2,occupied:7,drawIn:0.1}).action,'wait');
assert.equal(timing.secondPoolDue(25.81,35.81),35.81);
assert.ok(Math.abs(timing.secondPoolDue(25.81,35.9)-55.81)<1e-7);
assert.equal(step({books:[cold,usedPool],poolsOut:1,secondIn:1,poisonLeft:0}).action,'wait');
assert.equal(step({books:[{...ten,used:1},usedPool],poolsOut:1,secondIn:0,poisonLeft:1}).id,111500);
const triple=[1,2,3].map(uid=>({...card,uid,triggersSurge:false})).concat(singles2[0]);
assert.equal(step({books:[cold],cards:triple,occupied:8,drawIn:0.5}).action,'wait');
assert.equal(step({books:[cold],cards:triple,occupied:8,drawIn:0.5,mergeStalled:true}).uid,31);
// 按系集中留牌：家底薄的一系先出，紫对子所在一系的白、蓝都留着往上喂。
const mk = (uid,element,quality) => ({uid,id:10000*(element+1)+1000*quality+100,element,quality,mergeable:true,ready:true,point,triggersSurge:false});
const crowded={books:[cold],occupied:10,drawIn:5};
const pairTest={...crowded,capacity:10,drawIn:0.1,cards:[mk(1,1,1),mk(2,2,1)]};
assert.equal(step({...pairTest,preview:21100}).uid,2,'保留下一抽可配对的单牌');
assert.equal(step({...pairTest,lookahead:[41100,51100,42100,21100]}).uid,2,'第四抽可配对');
assert.equal(step({...pairTest,preview:21100,lookahead:[21100,31100,31100,41100]}).uid,1,'优先留能三合一的单牌');
assert.equal(step({...pairTest,cards:[...pairTest.cards,mk(3,1,1)],preview:21100,
  lookahead:[21100,31100,31100,41100]}).uid,2,'不拆下一抽就能合成的对子');
assert.equal(step({...crowded,cards:[mk(1,1,3),mk(2,1,3),mk(3,1,1),mk(4,2,1),mk(5,2,2),mk(6,3,1)]}).uid,6,'最弱一系的散牌先出');
assert.equal(step({...crowded,cards:[mk(1,1,3),mk(2,1,3),mk(3,1,1),mk(4,2,2),mk(5,2,1)]}).uid,5,'紫对子一系的白牌留着冲进阶');
assert.equal(step({...crowded,cards:[mk(1,1,3),mk(2,1,3),mk(3,2,1),mk(4,2,1),mk(5,3,2)]}).uid,5,'对子优先于散牌');
assert.equal(step({...crowded,books:[cold,pool],energy:[200,5,40,40],cards:[mk(1,1,2),mk(2,1,2),mk(3,2,2),mk(4,2,2),mk(5,3,1)]}).uid,5);
assert.ok([1,2].includes(step({...crowded,books:[cold,pool],energy:[200,5,40,40],cards:[mk(1,1,2),mk(2,1,2),mk(3,2,2),mk(4,2,2)]}).uid),'缺水时水系多留，火多先出火');
// 尾段：十绝转不回来就不再留能，有能就放书，没书可放时打空手牌（只打来得及命中的）。
const fireBook={id:110100,element:1,cost:[20,0,0,0],point,used:0,ready:true};
const tailBooks=[{...ten,ready:false,used:1,cd:20},usedPool,fireBook];
assert.equal(step({books:tailBooks,poolsOut:2,poisonGap:0,energy:[25,5,5,5],remaining:30}).action,'wait','中段留十绝的火');
assert.equal(step({books:tailBooks,poolsOut:2,poisonGap:0,energy:[25,5,5,5],remaining:8}).reason,'尾段清空符能');
assert.equal(step({books:[{...ten,ready:false,used:1,cd:3},usedPool,fireBook],poolsOut:2,poisonGap:0,energy:[25,5,5,5],remaining:8}).action,'wait','十绝赶得上就继续留');
const tailCards=[mk(1,1,1),mk(2,2,3)].map(c=>({...c,hitDelay:0.5}));
assert.equal(step({books:[{...ten,ready:false,used:1,cd:20}],cards:tailCards,remaining:5}).uid,2,'高阶先打');
assert.equal(step({books:[{...ten,ready:false,used:1,cd:20}],cards:tailCards,remaining:0.6}).action,'wait','来不及命中不打');
// 尸毒窗口：万尸瀑 5 秒内要放时铺书先等；毒上了再放。
const coolPool={...pool,used:1,ready:false,cd:4};
const poisonCase={books:[{...ten,ready:false,used:1,cd:20},coolPool,fireBook],poolsOut:1,energy:[80,40,30,30]};
assert.equal(step(poisonCase).reason,'等尸毒窗口');
assert.equal(step({...poisonCase,poisonLeft:3}).reason,'富余铺书','毒已上就放');
assert.equal(step({...poisonCase,books:[{...ten,ready:false,used:1,cd:20},{...coolPool,cd:12},fireBook]}).reason,'富余铺书','太久不等');
// 实测每点符能伤害高的书先铺。
const twoBooks=[cold,usedPool,{...fireBook,dpe:5},{...frost,dpe:9}];
assert.equal(step({books:twoBooks,poolsOut:2,poisonGap:0,energy:[80,80,40,40]}).id,111400);
assert.equal(step({books:[cold,usedPool,{...fireBook,dpe:9},{...frost,dpe:5}],poolsOut:2,poisonGap:0,energy:[80,80,40,40]}).id,110100);
// 两潭放完之前留牌偏向水；放完后水不再多留。
const handWF=[mk(1,1,2),mk(2,1,2),mk(3,2,2),mk(4,2,2)];
assert.ok([1,2].includes(step({...crowded,books:[cold,pool],energy:[40,25,40,40],cards:handWF}).uid),'没放潭时水够一潭也继续多留水');
assert.ok([3,4].includes(step({...crowded,books:[cold,{...pool,used:2}],poolsOut:2,poisonGap:0,energy:[10,25,40,40],cards:handWF}).uid),'两潭放完水不再优先');
// 开局两潭都没放：水先留够两个万尸瀑，霜轮不放；两潭放完才铺。
const opening={books:[{...ten,ready:false,used:1,cd:20},{...pool,ready:false,cd:10},frostX],energy:[60,70,40,40],poolsOut:0};
assert.equal(step(opening).action,'wait','开局不放霜轮');
assert.equal(step({...opening,energy:[60,90,40,60]}).id,111400,'两潭的水风留够了才放');
console.log('通过：双模式、三首领、牌位、独立周期、首瀑对齐、增伤续时、织魂命中、铺书、两潭万尸瀑、满手与留牌期望');

const tie = {comboAvailable:true,comboGoals:[{elements:[0],need:[3]}],
  energy:[80,80,80,80],books:[{...ten,used:6,ready:false},{...pool,used:1},
    {...ten,id:110200,quality:3,element:3,used:1},{...pool,id:110300,quality:3,used:1},
    {...ten,id:110400,element:4,cost:[1,1,1,1]},{...ten,id:110100,quality:3}]};
assert.equal(step(tie).id,110100);
assert.equal(step({...tie,comboGoals:[]}).id,110400);

// 货舫实测，首瀑刚够时下一次十绝只剩 0.3 秒，先保十绝。
assert.equal(step({books:[{...cooling,cd:0.3},pool],energy:[10,20,10,10]}).action,'wait');
assert.equal(step({books:[{...cooling,cd:0.3},pool]}).id,pool.id);
assert.equal(step({books:[cooling,pool],poolDueIn:0.3,castTick:0.16}).action,'wait');
assert.equal(step({books:[cooling,{...pool,used:1},{...ten,id:110100}],
  energy:[40,40,40,40],comboAvailable:false,comboGoals:[{elements:[1],need:[2]}]}).id,110100);

const sword={...ten,id:110100,used:3,cost:[20,0,0,0]};
const palm={...ten,id:110200,used:2,element:3,cost:[0,0,20,0]};
const cycleBooks=[cooling,{...pool,used:1},sword,palm];
assert.equal(step({books:cycleBooks,energy:[100,0,30,0]}).id,110100);
assert.equal(step({books:cycleBooks,energy:[40,0,80,0]}).id,110200);
assert.equal(step({books:cycleBooks,energy:[39,0,39,0]}).action,'wait');
assert.equal(step({books:[cooling,pool,palm],energy:[0,0,49,0]}).action,'wait');

// ── 堵门（鬼门关 6、诡道深渊 27）：共用留牌评分，模式只给各系需求 ──
{
  const g = patch => plan({type:6,mode:'gate',localPve:true,running:true,targetable:true,capacity:10,occupied:4,drawIn:5,
    actionSeconds:0.13,drawMargin:0.3,energy:[40,40,40,40],books:[],cards:[],...patch});
  const book = (id,element,cost,extra={}) => ({id,element,cost,point,used:0,ready:true,cd:0,...extra});
  const fireB=book(110100,1,[20,0,0,0]), earthB=book(110200,3,[0,0,20,0]), waterB=book(110300,2,[0,25,0,0]);
  const windB=book(111200,4,[0,0,0,25]), newB=book(119900,4,[0,0,0,10]);
  // 8/10 手牌，下一张能成三，暂无爆手风险：不拆对子、不清手，天书照放。
  const pairs=[mk(1,1,1),mk(2,1,1),mk(3,2,1),mk(4,2,1),mk(5,3,2),mk(6,3,2),mk(7,4,1),mk(8,4,1)];
  assert.equal(g({occupied:8,cards:pairs,preview:21100,books:[fireB]}).id,110100,'8/10 有书就放');
  assert.equal(g({occupied:8,cards:pairs,preview:21100,books:[]}).action,'wait','8/10 不主动清手');
  assert.equal(g({occupied:10,cards:pairs,drawIn:5,books:[]}).action,'wait','满手但下一抽还远，不提前拆');
  // 10/10 有对子和散牌，下一抽临近：只打一张散牌，保住预览可合成的组。
  const full=[...pairs,mk(9,2,2),mk(10,4,3)];
  const r10=g({occupied:10,cards:full,drawIn:0.2,preview:21100});
  assert.equal(r10.reason,'抽牌前腾位');
  assert.ok([9,10].includes(r10.uid),'只打散牌');
  assert.ok(![1,2].includes(g({occupied:10,cards:pairs.concat(mk(11,2,1)),drawIn:0.2,preview:21100}).uid),'全是对子时保护下一张能合成的组');
  // 宽裕系的散牌先出：火已足够、水是缺口时，留水打火。
  const tiltCase={occupied:10,drawIn:0.2,books:[{...waterB,ready:false}],energy:[90,5,40,40],cards:[mk(1,1,2),mk(2,2,2)]};
  assert.equal(g(tiltCase).uid,1,'缺水时先打火');
  // 三张可合成：等原生合成，不动三张里任何一张；停滞后恢复腾位且不重复用三张的 UID 以外的牌。
  const tri=[mk(1,1,1),{...mk(2,1,1)},{...mk(3,1,1)},mk(4,2,1)].map((c,i)=>({...c,id:i<3?21100:31100}));
  assert.equal(g({occupied:10,cards:tri,drawIn:0.1}).action,'wait','合成动画期间不拆牌');
  assert.equal(g({occupied:10,cards:tri,drawIn:0.1,mergeStalled:true}).uid,4,'合成停滞才腾位，打三张以外的牌');
  assert.equal(g({occupied:10,cards:tri,drawIn:0.1,books:[fireB]}).id,110100,'等合成不是全场停机：书照放');
  // 更鬼连携、双抽：只提前留所需格数；倍速只改检查间隔。
  const geng={id:407,ready:true,used:0,links:[],drawReduction:4,fastInterval:3};
  const loose=[mk(1,1,1),mk(2,2,1),mk(3,3,1)];
  assert.equal(g({occupied:9,cards:loose,drawIn:6,lead:geng}).action,'pet','还空一格，更鬼直接放');
  assert.equal(g({occupied:10,cards:loose,drawIn:6,lead:geng}).reason,'加速抽牌前腾位','满手先腾一格再加速');
  assert.equal(g({occupied:9,cards:loose,drawIn:6,pendingDrawBoost:{drawReduction:4,fastInterval:0.1,delay:0}}).action,'wait','双抽间隔够再动手不多留');
  assert.equal(g({occupied:9,cards:loose,drawIn:0.1,pendingDrawBoost:{drawReduction:4,fastInterval:0.1,delay:0}}).reason,'抽牌前腾位','连抽来不及再腾位时空两格');
  assert.equal(g({occupied:9,cards:loose,drawIn:0.1,actionSeconds:0.39,drawMargin:0.8,pendingDrawBoost:{drawReduction:4,fastInterval:1.2,delay:0}}).reason,'抽牌前腾位','3 倍速检查间隔变长，按实测间隔留格');
  assert.equal(g({occupied:9,cards:loose,drawIn:0.1,pendingDrawBoost:{drawReduction:4,fastInterval:1.2,delay:0}}).action,'wait','1 倍速来得及再腾');
  assert.equal(g({occupied:10,cards:loose,drawIn:NaN}).reason,'抽牌前腾位','计时未知保守留一格');
  // 玄冥寒羽未结束不重放；牵魂缚影、其他阵眼就绪就放；场上没怪不放。
  assert.equal(g({lead:{id:412,ready:true,coldFeatherLeft:5,links:[]}}).action,'wait');
  assert.equal(g({lead:{id:412,ready:true,coldFeatherLeft:0,links:[]}}).action,'pet');
  assert.equal(g({lead:{id:410,ready:true,links:[]}}).id,410);
  assert.equal(g({lead:{id:410,ready:true,links:[]},monsters:0}).action,'wait','场上没怪不放鬼仆');
  // 无十绝、单系、未知新书、部分书被禁放：所有合法可付的书都会轮到，未知书排在表内书之后。
  assert.equal(g({books:[newB,windB]}).id,111200,'表内书先放');
  assert.equal(g({books:[newB,{...windB,used:1}]}).id,119900,'没放过的新书也轮到');
  assert.equal(g({books:[{...windB,point:null},newB]}).id,119900,'禁放的书跳过，不阻塞');
  assert.equal(g({books:[{...windB,ready:false,cd:12},newB]}).id,119900,'冷却中的书不阻塞');
  assert.equal(g({books:[book(110100,1,[30,0,0,0]),book(110500,1,[30,0,0,0],{used:1})],energy:[40,0,0,0]}).id,110100,'单系阵容按次数轮放');
  // 火土溢出：两本资源书可以复放；花费不动即将轮到、次数更少的书的符能。
  assert.equal(g({books:[{...fireB,used:3},{...waterB,used:1}],energy:[80,40,0,0]}).id,110300,'次数少的先放');
  assert.equal(g({books:[{...fireB,used:3},{...waterB,used:1,ready:false,cd:9}],energy:[80,40,0,0]}).reason,'资源书复放','火多可复放铜钱鬼剑');
  assert.equal(g({books:[{...earthB,used:2},{...waterB,used:0,ready:false}],energy:[0,10,80,0]}).reason,'资源书复放','土多复放断佛手，不碰缺口的水');
  const tenB=book(111100,1,[30,10,10,10],{ready:false});
  assert.equal(g({books:[{...fireB,used:2},tenB],energy:[40,5,20,20]}).action,'wait','复放会吃掉即将轮到的十绝的火');
  assert.equal(g({books:[{...fireB,used:2},tenB],energy:[60,5,20,20]}).id,110100,'火足够两本时复放');
  assert.equal(g({books:[{...fireB,used:2},{...tenB,waiting:20}],energy:[40,5,20,20]}).id,110100,'等太久的书不再挡路');
  assert.equal(g({books:[{...fireB,used:2},{...tenB,ready:false,cd:2,cost:[30,0,0,0]}],energy:[40,0,0,0]}).action,'wait','冷却 3 秒内的书也预留');
  // 落点不合法（不缺能）的书不预留符能。
  assert.equal(g({books:[{...fireB,used:2},{...tenB,cost:[10,0,0,0]}],energy:[40,20,20,20]}).id,110100);
  // 没书时：返能橙符、借势；普通牌继续蓄。
  const orange={...mk(1,1,4),mergeable:false,orangeReturn:true};
  assert.equal(g({cards:[orange,mk(2,2,1)]}).uid,1,'返能橙符');
  assert.equal(g({cards:[{...orange,orangeReturn:false,extraDraws:3},mk(2,2,1)],occupied:9}).reason,'借势前腾位');
  // 鬼门关待斩杀：swipe 优先；深渊同样只走一般输出。
  assert.equal(g({cutLine:[1,2]}).action,'swipe');
  assert.equal(g({type:27,books:[fireB]}).id,110100);
  assert.equal(g({type:10,books:[fireB]}).id,110100,'钟馗普通版接管');
  assert.equal(g({type:11,books:[fireB]}).reason,'范围外','钟馗无尽版不接');
  console.log('通过：堵门留牌、合成让位、连抽留格、鬼仆、轮放、资源书复放与预留');
}
