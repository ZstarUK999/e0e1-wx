// 只验证推关单步决策，无游戏连接或操作。
const assert = require('node:assert/strict');
const plan = require('../package/plugin_manager/stage_strategy.js');
const {decoyWait} = plan;
const point = {x:905,y:120};
const book = (id,cost,x={}) => ({id,element:1,quality:4,cost,point,used:0,ready:true,...x});
const decoy = book(111300,[10,0,30,0]), qing = book(110600,[0,40,0,0]), shuang = book(111400,[0,30,0,10]);
const hand = book(110200,[0,0,20,0]), feng = book(111200,[0,10,0,30]), pipa = book(110400,[0,0,10,20]);
const damage = book(110300,[10,10,10,10]);
const base = {type:1,mode:'stage',localPve:true,running:true,now:100,remaining:900,capacity:10,occupied:4,drawIn:5,
  actionSeconds:0.4,energy:[60,60,60,60],books:[decoy,qing,shuang,hand,pipa,damage],cards:[],monsters:[],
  elites:['精英·提灯人','鬼将·狱火马'],decoyCasts:[76,84,92]};
const step = patch => plan({...base,...patch});
const mob = (name,x={}) => ({uid:name,name,elite:true,x:905,...x});
const lamp = mob('精英·提灯人'), horse = mob('精英·狱火马');

// 范围与让出控制。
for (const type of [4,6,10,11,27]) assert.equal(step({type}).reason,'范围外');
assert.equal(step({mode:'gate'}).reason,'范围外');
assert.equal(step({pending:true}).action,'wait');
assert.equal(step({books:[{...qing,cost:[NaN,0,0,0]}]}).reason,'费用未知');

// 错相：三个阵相隔 8 秒占满一圈；同相位时要等；冷却 30 秒时第二个只多等 2 秒。
assert.equal(decoyWait([],5),0);
assert.equal(decoyWait([0],8),0);
assert.equal(decoyWait([0],30),2);
assert.equal(decoyWait([0,32],62),2);
assert.equal(decoyWait([0,32,64],96),0);

// 叠阵数量：全能吃到 6，混合到 3，没有能吃的 1。
const all = {elites:['精英·狱火马','鬼将·穿山甲']};
assert.equal(step({decoyCasts:[],elites:['提灯人']}).id,111300);
assert.equal(step({...all,decoyCasts:[4,12,20]}).reason,'遣将阵加厚');
assert.notEqual(step({...all,decoyCasts:[4,12,20,28,36,44]}).id,111300);
assert.notEqual(step({decoyCasts:[4,12,20],energy:[60,60,50,60]}).id,111300);
assert.notEqual(step({elites:['提灯人'],decoyCasts:[4],energy:[60,60,50,60]}).id,111300);

// 起控落在目标身上；真身在场时能吃的怪不控，真身不在才控。
const start = step({monsters:[lamp]});
assert.equal(start.reason,'起控');assert.equal(start.target,'精英·提灯人');assert.equal(start.point.x,905);
assert.notEqual(step({monsters:[horse],decoyLeft:5}).reason,'起控');
assert.equal(step({monsters:[horse]}).reason,'起控');
// 首领不能吃，真身在场也要控。
assert.equal(step({monsters:[mob('守坟将军',{boss:true})],decoyLeft:5}).reason,'起控');

// 续控：剩余时间长不放，快断了才放；已放下的书接得上就不再放。
assert.notEqual(step({monsters:[{...lamp,iceLeft:4}]}).reason,'续控');
assert.equal(step({monsters:[{...lamp,iceLeft:1.5}]}).reason,'续控');
const relay = {id:110600,x:905,nextIn:1};
assert.notEqual(step({monsters:[{...lamp,iceLeft:1.5}],placed:[relay]}).reason,'续控');
assert.equal(step({monsters:[{...lamp,iceLeft:1.5}],placed:[{...relay,nextIn:9}]}).reason,'续控');
assert.equal(step({monsters:[{...lamp,iceLeft:1.5}],placed:[{...relay,x:100}]}).reason,'续控');

// 免疫、霸体、空中。
const control = m => { const r = step({monsters:[m]}); return ['起控','续控'].includes(r.reason) ? r.id : null; };
assert.equal(control({...lamp,armorLeft:5}),null);
assert.equal(control({...lamp,immuneIce:true}),110200);
assert.ok([110600,111400].includes(control({...lamp,immuneStun:true})));
assert.ok([110600,111400].includes(control(mob('飞尸',{air:true}))));
assert.equal(control(mob('飞尸',{air:true,immuneIce:true})),null,'断佛手打不到空中');
assert.equal(control({...lamp,resistIce:0.99,resistStun:0.99}),null);

// 有牛头将军或药炉的关：先铺 4 个黄天令，各差 10 秒，铺满前不让其他书动它的符能；不用冰冻眩晕控它们。
const vortex = book(111700,[10,0,20,10]);
const hard = {elites:['精英·提灯人','鬼将·牛头将军'],decoyCasts:[],vortexCasts:[],books:[decoy,qing,vortex,damage]};
assert.equal(step(hard).id,111700);
assert.equal(step({...hard,elites:['精英·吞生药炉']}).id,111700);
assert.notEqual(step({...hard,elites:['精英·提灯人']}).id,111700);
const cool = {...hard,vortexCasts:[90],books:[decoy,qing,{...vortex,ready:false,cd:20},damage]};
assert.equal(step(cool).id,111300,'黄天令冷却时，土够两本的才放遣将阵');
assert.equal(step({...cool,energy:[60,60,45,60]}).action,'wait','土不够两本时留给黄天令');
assert.equal(step({...cool,energy:[60,60,45,60],monsters:[lamp]}).id,110600,'水系控制照常');
for (const at of [30,60,90]) assert.equal(step({...hard,now:at,vortexCasts:[0,30,60].filter(t => t < at)}).id,111700,'冷却 30 秒时到点就放');
assert.equal(plan.phaseWait([0,30],50,40,10),0);assert.equal(plan.phaseWait([0,30],42,40,10),8);
assert.notEqual(step({...hard,vortexCasts:[0,30,60,90]}).reason,'先铺黄天令');
for (const name of ['鬼将·牛头将军','精英·吞生药炉'])
  assert.equal(step({books:[qing,hand,vortex],vortexCasts:[0,30,60,90],vortexes:[500],elites:[name],monsters:[mob(name,{x:520})],energy:[60,60,60,60]}).target,undefined);
assert.equal(step({books:[vortex],vortexCasts:[0,30,60,90],vortexes:[500],monsters:[mob('鬼将·牛头将军',{x:300})]}).reason,'补黄天令');

// 没带黄天令时，牛头将军换控制类型；真身在场且旁边有能吃的怪时优先眩晕，不冻近身怪。
const two = {books:[shuang,{...hand,cost:[0,0,40,0],control:{kind:'stun',time:6,every:16,width:300,lead:1,hits:'ground'}}]};
const bull = mob('牛头将军');
assert.equal(step({...two,monsters:[{...bull,lastControl:'ice'}]}).id,110200);
assert.equal(step({...two,monsters:[{...bull,lastControl:'stun'}]}).id,111400);
assert.equal(step({...two,monsters:[lamp,{...horse,x:900}],decoyLeft:5}).id,110200);

// 提灯人放技能时击退打断；威胁高的先控。
assert.equal(step({monsters:[{...lamp,casting:true}]}).id,110400);
assert.equal(step({monsters:[{...bull,x:900},mob('钉骨荒傀',{air:true,x:300})]}).target,'钉骨荒傀');

// 消寒图没有控制效果：不当控制用；有怪被控住时铺在它脚下，同一处不重复铺，也不抢续控的符能。
const scroll = book(111800,[20,20,0,0]);
const chill = {books:[qing,scroll],monsters:[{...lamp,iceLeft:4}]};
assert.equal(step({...chill,monsters:[{...lamp,immuneIce:true}]}).action,'wait');
const under = step(chill);
assert.equal(under.reason,'消寒图接控制');assert.equal(under.point.x,905);
// 最多 2 张；同一处的第二张等第一张走到半圈再放。
assert.equal(step({...chill,scrolls:[{x:905,nextIn:28}]}).action,'wait');
assert.equal(step({...chill,scrolls:[{x:905,nextIn:15}]}).id,111800);
assert.equal(step({...chill,scrolls:[{x:300,nextIn:28}]}).id,111800);
assert.equal(step({...chill,scrolls:[{x:905,nextIn:15},{x:905,nextIn:1}]}).action,'wait');
assert.equal(step({...chill,energy:[60,50,60,60]}).action,'wait');
// 石敢当打不到空中。
assert.equal(step({books:[book(110800,[10,0,20,10])],monsters:[mob('飞尸',{air:true})]}).action,'wait');

// 风煞堵门：两仪或更高只放 2 个、错开 6 秒，更低放 3 个；控制书集中在门口，漏进来的才跟着放。
const gale = skill => ({...feng,skill});
const door = {books:[decoy,gale(111223),qing,vortex,damage],decoyCasts:[76,84,92],galeCasts:[],vortexCasts:[],elites:['精英·提灯人','精英·狱火马']};
assert.equal(step(door).reason,'风煞堵门');
assert.equal(step({...door,galeCasts:[70]}).id,111200,'30 秒后相位差 6 秒，直接放');
assert.notEqual(step({...door,galeCasts:[88]}).id,111200,'同相位先等');
assert.notEqual(step({...door,galeCasts:[60,90]}).id,111200,'三合最多 2 个');
assert.equal(step({...door,books:[gale(111207)],galeCasts:[56,60]}).id,111200,'没到两仪放 3 个');
assert.notEqual(step({...door,books:[gale(111207)],galeCasts:[60,64,68]}).id,111200);
const shut = {...door,galeCasts:[60,90],vortexCasts:[0,30,60,90],vortexes:[905]};
const near = step({...shut,monsters:[mob('精英·提灯人',{x:960})]});
assert.equal(near.id,110600);assert.equal(near.point.x,905);
assert.equal(step({...shut,monsters:[mob('精英·提灯人',{x:600})]}).point.x,600);
// 没有牛头、药炉的关，黄天令排在最后：风煞阵没放完不放，遣将阵先加厚，符能有富余、门口有怪才放。
assert.equal(step({...door,...all,galeCasts:[60,90]}).reason,'遣将阵加厚');
const rich = {books:[gale(111223),vortex],decoyCasts:[],elites:['精英·提灯人'],vortexCasts:[],monsters:[{...lamp,iceLeft:5}]};
assert.notEqual(step({...rich,galeCasts:[]}).id,111700);
assert.notEqual(step({...rich,galeCasts:[95],books:[{...gale(111223),ready:false,cd:20},vortex]}).id,111700,'风煞阵冷却时也不先放黄天令');
// 风煞阵按觉醒档位放：两仪先 2 个，还漏补第 3 个；三合 2 个；1～7 级没有眩晕，放下第一本控制书后再铺 3 个。
{
  const at = (skill,x) => step({books:[{...feng,skill},qing],elites:['提灯人'],decoyCasts:[],energy:[60,60,60,60],...x});
  const calm = {books:[{...feng,skill:111220},qing,book(111100,[10,10,10,10],{ready:false,cd:5})],monsters:[{...lamp,iceLeft:9}],galeCasts:[60]};
  assert.equal(at(111220,{galeCasts:[]}).id,111200);
  assert.equal(at(111220,{...calm,galeCasts:[58]}).id,111200,'两仪：第 2 个不等漏怪');
  assert.equal(at(111220,{galeCasts:[60,66],monsters:[{...lamp,x:700,iceLeft:9}]}).id,111200,'两仪：还漏就补第 3 个');
  assert.notEqual(at(111220,{galeCasts:[60,66],monsters:[{...lamp,uid:'d',name:'精英·稻草人',x:640,iceLeft:9}]}).id,111200);
  assert.notEqual(at(111223,{galeCasts:[60,66],monsters:[{...lamp,x:700,iceLeft:9}]}).id,111200,'三合最多 2 个');
  assert.equal(at(111206,{monsters:[lamp]}).id,110600,'没有眩晕时先放真能控的');
  const weak = {monsters:[{...lamp,iceLeft:9}],placed:[{id:110600,x:905,nextIn:5}]};
  assert.equal(at(111206,{...weak,galeCasts:[]}).id,111200);
  assert.notEqual(at(111206,{...weak,galeCasts:[60,64,68]}).id,111200,'最多 3 个');
  assert.equal(at(111206,{monsters:[lamp],placed:[{id:111200,x:905,nextIn:0.5}]}).id,110600,'没有眩晕的风煞阵不算接得上');
}
assert.equal(step({...rich,galeCasts:[60,90]}).reason,'富余输出');
assert.notEqual(step({...rich,galeCasts:[60,90],books:[gale(111223),vortex,{...qing,ready:false,cd:2}],monsters:[]}).id,111700);
assert.equal(step({...rich,elites:['精英·牛头将军'],galeCasts:[]}).reason,'先铺黄天令','牛头关黄天令仍最先');
// 怪控不住、第一个风煞阵还差符能时，冰冻书不抢它的水和风。
const loose1 = {books:[gale(111223),shuang],monsters:[lamp],elites:['精英·提灯人'],decoyCasts:[]};
assert.equal(step({...loose1,energy:[60,60,60,25]}).action,'wait');
assert.equal(step({...loose1,energy:[60,60,60,30]}).id,111200);
assert.equal(step({...shut,...all,decoyCasts:[4,12,20]}).reason,'遣将阵加厚');
assert.equal(step({...shut,books:[gale(111223),vortex],decoyCasts:[4,12,20]}).action,'wait','门口没怪不放黄天令');
// 富余输出：用户截图的符能（火46 水0 土50 风33），缺水的书卡着时，黄天令和火焰山照样放；十绝阵只差一点时仍先留给它。
{
  const fire = book(110500,[20,0,20,0]), late = {elites:['精英·提灯人'],decoyCasts:[4],galeCasts:[60,90],vortexCasts:[0,10,20,30],
    monsters:[{...lamp,iceLeft:5}],boostCasts:{111500:[50,60]}};
  const books = [{...gale(111223),used:2},{...vortex,used:4},{...fire,used:4},shuang,{...book(111100,[10,10,10,10]),used:5}];
  assert.equal(step({...late,books,energy:[46,0,50,33]}).reason,'富余输出');
  assert.equal(step({...late,books,energy:[46,0,50,33],vortexCasts:Array(8).fill(0)}).id,110500,'黄天令够 8 个后换火焰山');
  assert.equal(step({...late,books:[{...vortex,used:4},{...book(111100,[10,10,10,10]),used:5}],energy:[15,8,25,15]}).action,'wait');
  assert.notEqual(step({...late,galeCasts:[95],books:[{...gale(111223),ready:false,cd:20},fire],energy:[60,60,60,60]}).id,110500,'风煞阵没放完不放');
}
// 门口先控射程 1100 的。
assert.equal(step({...shut,monsters:[mob('精英·提灯人',{x:960}),mob('精英·稻草人',{x:700})]}).target,'精英·稻草人');

// 符能：断控前给控制书留费，不被伤害书花掉；场上没怪时正常放伤害书。
const held = {books:[{...qing,ready:false,cd:2},damage],energy:[60,45,60,60],monsters:[{...lamp,iceLeft:1}]};
assert.notEqual(step(held).action,'book');
assert.equal(step({...held,monsters:[]}).reason,'伤害轮放');
// 遣将阵 10 秒内要放时留土。
assert.notEqual(step({...all,books:[{...decoy,ready:false,cd:5},damage],energy:[60,60,35,60],decoyCasts:[76]}).action,'book');

// 十绝和增伤：控制链先立，再依次放傩戏铃、万尸瀑、十绝阵，铜钱鬼剑只用剩下的；万尸瀑、傩戏铃最多 2 个。
function gale0() { return book(111200,[0,10,0,30],{skill:111223}); }
const ten = book(111100,[10,10,10,10]), pool = book(111500,[0,20,10,10]), bell = book(111600,[0,10,0,30]), sword = book(110100,[20,0,0,0]);
const boost = {books:[decoy,qing,pool,bell,ten,sword],monsters:[]};
assert.equal(step(boost).id,111500);
assert.equal(step({...boost,books:[decoy,{...pool,used:1},bell,ten,sword]}).id,111100);
assert.equal(step({...boost,books:[decoy,{...pool,used:1},bell,{...ten,used:1},sword]}).id,111600);
assert.equal(step({...boost,books:[decoy,pool,{...bell,used:1},ten],energy:[60,60,35,60],decoyCasts:[]}).action,'book','第一个遣将阵最先');
assert.equal(step({...boost,monsters:[lamp]}).reason,'起控','控制优先');
const second = {...boost,books:[decoy,{...pool,used:1},{...bell,used:1},{...ten,used:1},sword]};
assert.equal(step({...second,boostCasts:{111500:[90],111600:[80]}}).id,111500,'错开半圈放第二个');
assert.notEqual(step({...second,boostCasts:{111500:[80],111600:[80]}}).id,111500);
const full = {...boost,books:[decoy,{...pool,used:2},{...bell,used:2},{...ten,used:3},sword]};
assert.equal(step(full).reason,'十绝阵复放');
assert.equal(step({...full,books:[decoy,{...pool,used:2},{...bell,used:2},{...ten,used:3,ready:false,cd:5},sword],energy:[25,60,60,60]}).action,'wait','火要留给十绝阵');
assert.equal(step({...full,books:[decoy,{...pool,used:2},{...bell,used:2},{...ten,used:3,ready:false,cd:5},sword],energy:[60,60,50,60]}).id,110100);
// 两个万尸瀑正好差 10 秒：第一个倒计时剩 11.1 秒时放第二个，早了等，错过等下一圈。
const align = left => step({...second,pools:[left]});
assert.equal(align(11.32).id,111500);assert.equal(align(11.25).id,111500);
assert.equal(align(11.5).reason,'等万尸瀑对准');assert.equal(align(11.5).fine,true);
const cooling = (cd,left) => step({...second,books:second.books.map(b => b.id === 111500 ? {...b,ready:false,cd} : b),pools:[left]}).fine;
assert.equal(cooling(0.5,11.8),true);assert.equal(cooling(0.5,13),undefined);assert.equal(cooling(5,16.1),undefined);
for (const left of [3,8.5,11.1,11.4,13,19]) assert.notEqual(align(left).id,111500,'剩 '+left+' 秒');
assert.equal(step({...second,pools:[11.1],poolLag:1.1}).id,111500,'延迟按现场量的算');
// 铜钱鬼剑、断佛手只换多余的符能：放完本系还剩 30；十绝阵冷却中也给它留火。
const trade = (used,fire) => step({books:[{...sword,used}],energy:[fire,60,60,60]}).id;
assert.equal(trade(0,31),110100);assert.equal(trade(1,45),undefined);assert.equal(trade(1,51),110100);
assert.equal(trade(9,45),undefined);assert.equal(trade(9,51),110100);
assert.equal(step({books:[{...hand,used:1}],energy:[60,60,45,60]}).action,'wait');
assert.equal(step({books:[{...hand,used:1}],energy:[60,60,55,60]}).id,110200);
// 十绝阵不等续控预留的水。
assert.equal(step({...full,books:[qing,{...ten,used:3}],energy:[60,25,60,60],monsters:[{...lamp,iceLeft:5}]}).id,111100);
// 风煞阵没放完前，不让别的书动它的风；怪漏了例外。
const wind = {books:[decoy,shuang,gale0()],decoyCasts:[97],energy:[60,60,60,35]};
assert.equal(step({...wind,monsters:[lamp]}).id,111200);
assert.equal(step({...wind,galeCasts:[95],books:[decoy,shuang,{...gale0(),ready:false,cd:5}],monsters:[{...lamp,x:905}]}).id,111400,'先放得起 1 本控制书');
assert.equal(step({...wind,galeCasts:[95],books:[decoy,shuang,{...gale0(),ready:false,cd:5}],monsters:[{...lamp,x:905}],placed:[{id:111400,x:905,nextIn:10}]}).action,'wait');
// 有两个风煞阵时控制书 2 本就够，水再多也不加；土富余时遣将阵多叠到 5 个，火留 20。
const twin = {books:[shuang,{...gale0(),used:2}],galeCasts:[60,90],energy:[60,200,60,60],monsters:[{...lamp,x:905}]};
assert.equal(step({...twin,placed:[{id:111400,x:905,nextIn:8}]}).id,111400);
assert.equal(step({...twin,placed:[{id:111400,x:905,nextIn:8},{id:111400,x:905,nextIn:15}]}).action,'wait');
const spare = (n,energy) => step({books:[decoy],elites:['提灯人'],decoyCasts:Array(n).fill(92),energy}).reason;
assert.equal(spare(1,[40,60,70,60]),'土富余');assert.equal(spare(4,[40,60,70,60]),'土富余');
assert.notEqual(spare(5,[40,60,70,60]),'土富余');assert.notEqual(spare(1,[25,60,70,60]),'土富余');assert.notEqual(spare(1,[40,60,50,60]),'土富余');
// 没带风煞阵：黄天令只放在吸得到怪的地方，同一处最多 4 个；没怪不放。
const pull = x => step({books:[vortex],elites:['提灯人'],decoyCasts:[],...x});
assert.equal(pull({}).action,'wait');
const lured = pull({monsters:[{...lamp,x:300},{...lamp,uid:'b',x:960}]});
assert.equal(lured.id,111700);assert.equal(lured.point.x,905);
assert.equal(pull({monsters:[{...lamp,x:300}]}).action,'wait');
assert.equal(pull({monsters:[{...lamp,x:960}],vortexCasts:Array(8).fill(0)}).action,'wait');
// 没带风煞阵也优先放门口；精英走过门口、够不着才补，尽量靠右，最多 3 本，走近主角例外。
const loose = (x,placed=[]) => step({books:[shuang],monsters:[{...lamp,x}],placed});
assert.equal(loose(960).point.x,905);assert.equal(loose(790).point.x,905);
assert.equal(loose(760).point.x,835);assert.equal(loose(600).point.x,675);
const mid = [{id:111400,x:700,nextIn:3},{id:111400,x:700,nextIn:9},{id:111400,x:700,nextIn:15}];
assert.equal(loose(600,mid).action,'wait');assert.equal(loose(450,mid).point.x,525);assert.equal(loose(905,mid).point.x,905);
const beside = x => step({books:[{...decoy,ready:false,cd:20},vortex],elites:['提灯人'],decoyCasts:[92],monsters:[{...lamp,x,iceLeft:5}]}).id;
assert.equal(beside(900),111700);assert.equal(beside(520),111700,'没带控制书：跟到精英最密处');assert.notEqual(beside(450),111700,'不追 500 以内');
// 稻草人停在门口里面：控制书放它脚下，不占补控名额；没带风煞阵时伤害书跟到精英最密处。带眩晕的风煞阵时伤害书仍放门口。
{
  const straw = {...mob('精英·稻草人'),x:640};
  assert.equal(step({books:[shuang],monsters:[straw],placed:mid.map(p => ({...p,x:790}))}).point.x,640);
  const hit = (books,monsters) => step({books,elites:['精英·稻草人'],decoyCasts:[],galeCasts:[60,90],energy:[60,60,60,60],monsters}).point.x;
  const ten = book(111100,[10,10,10,10]), cold = {...shuang,ready:false,cd:20};
  assert.equal(hit([ten,cold],[{...straw,iceLeft:9},{...straw,uid:'e',x:660,iceLeft:9}]),660);
  assert.equal(hit([ten,cold],[{...lamp,x:960,iceLeft:9}]),905);
  assert.equal(hit([ten,cold,gale(111223)],[{...straw,iceLeft:9}]),905);
}
// 十绝阵多留符能：带眩晕风煞阵时，冷却剩 10 秒内留 2 本、30 秒内留 1 本，富余输出不能动；没带风煞阵不多留。
{
  const fire = {...book(110500,[20,0,20,0]),used:1}, lag = cd => ({...book(111100,[10,10,10,10]),used:5,ready:false,cd});
  const bank = (cd,energy,extra=[{...gale(111223),used:2}]) => step({books:[fire,lag(cd),...extra],elites:['提灯人'],decoyCasts:[],galeCasts:[60,90],energy}).id;
  assert.notEqual(bank(5,[35,60,35,60]),110500);assert.equal(bank(5,[40,60,40,60]),110500);
  assert.equal(bank(20,[35,60,35,60]),110500);assert.notEqual(bank(20,[25,60,25,60]),110500);
  assert.equal(bank(5,[35,60,35,60],[]),110500);
}
// 没有眩晕的风煞阵：第一本控制书和风煞阵之后先铺黄天令，不等富余。
assert.equal(step({books:[{...feng,skill:111206},vortex,qing],elites:['提灯人'],decoyCasts:[],galeCasts:[60,64,68],vortexCasts:[],monsters:[{...lamp,iceLeft:9}],placed:[{id:110600,x:905,nextIn:5}]}).reason,'黄天令吸向真身');
// 没满级的控制书按真实时长算：8 级青女冻 6 秒，3 本就够一整圈；5 级只冻 3 秒，还要补。
{
  const at = skill => step({books:[{...qing,skill}],monsters:[{...lamp,iceLeft:0.5}],placed:Array(3).fill({id:110600,x:905,nextIn:9})}).action;
  assert.equal(at(110607),'wait');assert.equal(at(110604),'book');
}
// 控制书：同一处放够一整圈不再加；已有 4 本时先让第一轮十绝用符能，漏进来的怪例外。
const laid = n => Array(n).fill({id:110600,x:905,nextIn:15});
assert.equal(step({books:[qing],monsters:[lamp],placed:laid(2)}).id,110600);
assert.equal(step({books:[qing],monsters:[lamp],placed:laid(3)}).action,'wait');
const crowded = {books:[decoy,qing,pool],energy:[60,45,60,60],placed:Array(5).fill({id:111400,x:905,nextIn:15})};
assert.equal(step({...crowded,monsters:[lamp]}).id,111500);
assert.equal(step({...crowded,monsters:[{...lamp,x:400}]}).id,110600);

// 彼岸花：推关里也是到手就放，不等满手；怪在主角附近先留着。
{
  const flower={uid:9,id:61000,quality:4,element:0,ready:true,flower:true,point:{x:0,y:0},mergeable:false,extraDraws:0};
  const s={...base,books:[],monsters:[],cards:[flower],occupied:1,capacity:10,drawIn:5,nearest:900};
  assert.equal(plan(s).uid,9);
  assert.equal(plan({...s,nearest:150}).action,'wait');
}

// 小模拟：青女和霜轮阵按间隔重复出手，看策略补放是否在缩短断控，且不会重复浪费。
let now=0, frozen=0, free=0, casts=0; const placed=[], cd={};
for (; now<120; now+=0.5) {
  for (const p of placed) if (p.next<=now) { frozen=Math.max(frozen,now+6); p.next+=p.every; }
  const books=[qing,shuang].map(b=>({...b,cd:Math.max(0,(cd[b.id]||0)-now),ready:(cd[b.id]||0)<=now}));
  const r=plan({...base,now,books,elites:['提灯人'],energy:[99,99,99,99],
    monsters:[{...lamp,iceLeft:Math.max(0,frozen-now)}],placed:placed.map(p=>({id:p.id,x:905,nextIn:p.next-now}))});
  if (r.action==='book') { casts++; cd[r.id]=now+30; placed.push({id:r.id,next:now+1,every:plan.STAGE_CONTROL[r.id].every}); }
  if (now>=60 && frozen<=now) free+=0.5;
}
assert.ok(free<=6,'放满后 60 秒内断控不超过 6 秒，实际 '+free);
assert.ok(casts<=8,'两本书 120 秒最多放 8 次，实际 '+casts);
console.log('通过：范围、错相、叠阵数量、起控续控、免疫霸体、换控、打断、留费；模拟后 60 秒断控 '+free+' 秒，施放 '+casts+' 次');

// 富余系的牌：水够用 2.5 份、火不够时，水的单张在手牌只剩两格时先打，不等满手；马上能凑齐三张的对子留着。
{
  const card=(uid,id,element,quality)=>({uid,id,element,quality,ready:true,point,mergeable:true,extraDraws:0});
  const cards=[card(1,22100,1,2),card(2,22100,1,2),card(3,32100,2,2),card(4,21200,1,1)];
  const s={...base,books:[book(110100,[20,0,0,0],{ready:false,used:1}),book(111400,[0,30,0,10],{cd:20,ready:false,used:2})],
    decoyCasts:[],cards,energy:[5,249,61,64],occupied:8,preview:0};
  assert.equal(plan(s).uid,3);assert.equal(plan(s).reason,'富余系先打');
  assert.equal(plan({...s,occupied:7}).action,'wait');
  // 按“上限减 2”算，不写死 8 张。
  for(const capacity of [8,12]){
    assert.equal(plan({...s,capacity,occupied:capacity-2}).reason,'富余系先打');
    assert.equal(plan({...s,capacity,occupied:capacity-3}).action,'wait');
  }
  // 堵门不传整套耗能，行为不变。
  assert.equal(require('../package/plugin_manager/pve_strategy.js')({...s,mode:'gate',type:27,books:[]}).action,'wait');
  assert.equal(plan({...s,energy:[60,249,61,64],books:[]}).action,'wait'); // 没有缺的系，照旧留着
  const twin=[...cards,card(5,32100,2,2)];
  assert.equal(plan({...s,cards:twin}).action,'wait');
  assert.equal(plan({...s,cards:twin,occupied:10,drawIn:0.1}).uid,3); // 满手时富余系的对子先拆
  assert.notEqual(plan({...s,cards:twin,occupied:10,drawIn:0.1,preview:32100}).uid,3);
}
