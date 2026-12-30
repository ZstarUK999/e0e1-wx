// 仅从单帧快照选出一个 UI 意图，不读取或操作游戏。所有时长均为战斗秒。
function planPveStep(s) {
  const wait = reason => ({action:'wait', reason});
  const {type, stage, monster, source} = s;
  // 钟馗伏魔只接普通版（subdue=10，25 关）；进阶无尽版 advSubdue=11 不接。
  const gate = s.mode === 'gate' && (type === 6 || type === 27 || type === 10);
  const boss = s.mode === 'boss' && (
    (type === 12 && source === 'legion-shipping' && stage === 101 && monster === 4006) ||
    (type === 4 && source === 'world-boss' && [4001,4002,4003,4004,4004,4004,4004,4004][stage-1] === monster && !!monster) ||
    (type === 17 && source === 'legion-theater' && stage === 101 && monster === 4005)
  );
  if (!gate && !boss) return wait('范围外');
  if (s.remaining <= 0 || !s.localPve || !s.running || s.blocked || s.pending) return wait('等待可操作');
  if (type === 6 && s.cutLine) return {action:'swipe', line:s.cutLine};
  if (!s.targetable) return wait('等待目标');

  const ten = 111100, water = 111500;
  const valid = v => Array.isArray(v) && v.length === 4 && v.every(n => Number.isFinite(n) && n >= 0);
  if (!valid(s.energy) || !s.books?.every(b => valid(b.cost))) return wait('费用未知');
  if (gate) return planGateStep(s, wait);
  const find = id => s.books.find(b => b.id === id);
  const main = find(ten), pool = find(water);
  if (boss && !main) return wait('未识别十绝阵');
  const free = s.capacity - s.occupied;
  const near = s.actionSeconds; // 估测下一次动作所需时间，含切页与反馈
  if (!(near > 0) || !Number.isFinite(free)) return wait('计时或牌位未知');
  // 仅点阵眼。连携时刻按实际技能顺序推算，轮回被动须以本场已挂载技能为准。
  const pet = boss && (s.lead ?? (s.geng && {...s.geng,id:407}));
  const geng = pet?.id === 407;
  const feng = pet?.id === 410;
  const xuan = pet?.id === 412;
  // 玄冥同种羽毛重新施放会替换已有状态。普通寒羽与十阶天羽分开看。
  const featherReady = xuan && !(pet.coldFeatherLeft > near);
  const align = s.tenActive || s.tenIn <= near || pet?.due;
  const usePet = pet?.ready && ((geng && (!pet.used || align)) ||
    (feng && (align || (!pet.used && s.tenIn == null))) || (featherReady && align));
  const petAction = () => ({action:'pet',id:pet.id,reason:xuan ? '寒羽覆盖光束' : feng ? '牵魂缚影' : pet.used ? '配合输出' : '开局加速'});
  const surge = boss && s.remaining != null && s.remaining >= 0 && s.remaining <= 60 &&
    (s.lead ? s.surge?.equipped : true) && s.surge;
  const weave = boss && s.weave?.equipped && s.weave.target === s.monsterUid &&
    s.monsterUid != null && s.weave.left>0 && s.weave.layers<6 && s.weave;
  const urgent = surge && surge.layers > 0 && surge.left <= near * 2 && s.remaining > surge.left;
  const usable = b => b?.ready && b.point && b.cost.every((n,i) => n <= s.energy[i]) &&
    !(boss && s.remaining <= (b.id===ten && b.skill>=111120 ? 1.8 : b.id===water ? 1 : 0));
  const cast = (b,reason) => ({action:'book', id:b.id, point:b.point, reason});
  // 万尸瀑潭召唤后一直在场，尸毒不叠加不刷新：一个潭约一半时间有毒，两个潭交替就能一直有毒，
  // 第三个起没用。首潭对齐十绝；第二个潭在首潭的毒结束后放，让两个潭错开；之后只有首领
  // 长时间身上没毒（走出了潭）才补。读不到在场数量时只放首潭。
  const pools = s.poolsOut ?? (pool?.used || 0);
  // poolDue：要不要为它留符能；第二潭一直留，只是放的时机等首潭的毒结束。
  // 两个潭相位没错开时也会有几秒空档（每个潭 20 秒一轮），超过 12 秒没毒才算首领离开了潭。
  const poolDue = !!pool && (pools === 0 || (s.poolsOut != null && (pools === 1 || s.poisonGap > 12)));
  const locked = pools===1 && Number.isFinite(s.secondIn);
  const poolNow = poolDue && (locked ? s.secondIn<=1e-7 : !(pools===1 && s.poisonLeft>0));
  if (boss && locked && poolNow && usable(pool)) return cast(pool,'第二潭锁相');
  // 尾段（最后 10 秒）：结束前转不好的十绝不再预留，万尸瀑跟着十绝走，剩下的符能和手牌全部打出。
  const tail = boss && s.remaining != null && s.remaining <= 10;
  const keepMain = !tail || (main.ready ? 0 : main.cd || 0) + near < s.remaining;
  // 两个潭放完之前，还差几个潭就留几份万尸瀑的水土风：霜轮这类耗水的书等两潭放完再铺。
  const poolsLeft = poolDue ? Math.max(1,2 - pools) : 0;
  const protect = boss ? [...(keepMain ? [main] : []), ...(keepMain ? Array(poolsLeft).fill(pool) : [])] : [];
  // 同一本天书场上最多 3 个召唤，满了再放不增加输出。读不到数量时不限制。
  const cap = b => b.live == null || b.live < (b.maxLive ?? 3);
  const need = s.energy.map((_,i) => protect.reduce((a,b) => a+b.cost[i],0));
  const spare = b => usable(b) && b.cost.every((n,i) => n <= Math.max(0,s.energy[i]-need[i]));
  const missing = need.some((n,i) => n > s.energy[i]);
  // 资源书只花本系余量。长局多留一轮十绝，随机返能按下一帧实际余额入账。
  const surplus = b => spare(b) && b.cost.every((n,i)=>!n ||
    n + need[i] + (s.remaining > (main.cd||0) + (s.tenCooldown||30) ? main.cost[i] : 0) <= s.energy[i]);

  // 本场万尸瀑潭放完之前，把还差几个潭的水土风都算进需求，留牌优先做出万尸瀑的符能；放完后只按十绝算。
  const demand = s.energy.map((_,i) => Math.max(5,(main?.cost[i] || 0) + poolsLeft*(pool?.cost[i] || 0)));
  const {copies,merging,pair,cards,value} = rankPveHand(s,{free,lookahead:true,
    tilt:e => Math.max(0.3,(2*demand[e-1] - s.energy[e-1])/demand[e-1]),
    eligible:c => !tail || (c.hitDelay || 0) + (s.castTick || 0) < s.remaining});
  // 本轮万尸瀑还没放、5 秒内转好（符能已在预留里），尸毒还没上：铺书和橙符等这个窗口。
  const poisonSoon = !tail && !(s.poisonLeft > 0) && poolNow && main.used &&
    !pool.ready && pool.cd > 0 && pool.cd <= 5;
  const play = (c,reason) => ({action:'card', uid:c.uid, point:c.point, reason});
  const fuel = cards.find(c => c.orangeReturn || c.extraDraws > 0);
  // 涌动与织魂同时装载时，尽量用同一张符咒兼顾续层与命中标记。
  const buff = (weave && cards.find(c => c.triggersSurge && !pair(c) && c.target === s.monsterUid && c.hits > 0)) ||
    cards.find(c => c.triggersSurge);
  const link = usePet && pet.links?.find(x => x.id === 407);
  const speed = usePet && geng ? pet : s.pendingDrawBoost ??
    (link && {...link,delay:link.order});
  // 只算来得及命中被标记首领的符咒，优先以少量手牌跨过 3/6 层阈值。
  const late = s.remaining <= 60;
  const weavePool = weave ? cards.filter(c => !pair(c) && c.target === s.monsterUid &&
    c.hitDelay >= 0 && c.hitDelay + near < weave.left && c.hits > 0)
    .sort((a,b) => Math.min(6-weave.layers,b.hits)-Math.min(6-weave.layers,a.hits) || value(a)-value(b)) : [];
  const weaveCard = weavePool[0];
  // 标记只在持续期内计层：到 6 即停，来不及到 6 就保 3，已过 3 又到不了 6 就不再追。
  // 按标记剩余时间倒推最后几次动作才出牌，之前照常抽牌、合成，不提前把手牌打空。
  const weaveGoal = (() => {
    for (const goal of [6,3]) {
      if (!weavePool.length || weave.layers >= goal) continue;
      let got = weave.layers, k = 0, delay = 0;
      for (const c of weavePool) {
        if (got >= goal) break;
        got += c.hits; k++; delay = Math.max(delay,c.hitDelay);
      }
      if (got >= goal && k*near + delay < weave.left) return {goal,k,delay};
    }
    return null;
  })();
  const weaveDue = !!weaveGoal && weave.left <= weaveGoal.k*near + weaveGoal.delay + near*2;
  const advance = speed ? speed.drawReduction : 0;
  const delay = speed?.delay ?? 0;
  const first = Math.min(s.drawIn,Math.max(delay,s.drawIn-advance));
  // 首领按实际轮询间隔留出两次检查机会。连抽第二张只在来不及再次腾位时才预留。
  const margin = s.drawMargin ?? near*2;
  const second = speed && first + speed.fastInterval < delay+5 && first + speed.fastInterval <= margin*2;
  const refill = !Number.isFinite(first) || first <= margin || s.dropExpected;
  if (!merging && cards.length && (free<0 || (free===0 && refill) || (free===1 && second))) {
    const c = urgent && buff ? buff : weaveCard || cards[0];
    return play(c,'抽牌前腾位');
  }
  if (urgent && buff) return play(buff,'续符咒涌动');
  if (usePet && !feng && !pet.used && !main.used) return petAction();
  if (boss && usable(main)) return cast(main,'十绝阵优先');
  if (boss && main.used && poolNow && usable(pool)) {
    const tolerance = s.castTick ? s.castTick/2 : near;
    const label = !pool.used ? '首瀑' : pools === 1 ? '第二潭错开' : '补潭';
    if (!pool.used && s.poolDueIn > tolerance && s.poolDueIn <= 2 && (s.remaining == null || s.remaining > s.poolDueIn+1)) return wait('等'+label+'对齐主光束');
    // 只看十绝加这一个潭够不够；第二潭的预留不挡第一潭。
    const tight = pool.cost.some((n,i) => n + main.cost[i] > s.energy[i]);
    if (main.cd > 0 && main.cd <= 2 && tight && s.remaining > main.cd+2)
      return wait('十绝即将就绪，保留符能');
    return cast(pool,pool.used ? label : label+'跟十绝');
  }
  // 缺某系符能时，先放不耗该系的书换随机返能（如三尸道法之路），不动十绝和万尸瀑潭的预留。
  if (boss && missing && s.castRefund > 0) {
    const short = need.map((n,i) => n > s.energy[i]);
    const total = b => b.cost.reduce((a,n) => a+n,0);
    const fish = s.books.filter(b => b !== main && b !== pool && usable(b) && cap(b) &&
      b.cost.every((n,i) => !n || (!short[i] && n + need[i] <= s.energy[i])))
      .sort((a,b) => total(a)-total(b));
    if (fish.length) return cast(fish[0],'缺能先放书换返能');
  }
  // 织魂标记不能把手牌打空。前期只借腾位出牌，尾段再用多出的散牌追层。
  if (weaveGoal && (late || (s.tenActive && weave.layers>=2 && free<=1)) && !merging && (weaveDue || free<=1 || s.remaining<=5))
    return play(weaveCard,weaveDue ? '织魂到点追'+weaveGoal.goal+'层' : '命中织魂标记');
  if (usePet) return petAction();
  if (surge && surge.layers < 8 && buff && (cards.length > 1 || surge.layers === 0 || s.drawIn < 4 || s.remaining <= 5)) return play(buff,'尾段叠增伤');
  if (boss && s.comboAvailable && !s.comboActive) {
    // 四象按不同天书计数。优先补能同时激活其他已解锁羁绊的一本。
    const used = [...new Map(s.books.filter(b => b.used > 0).map(b => [b.id,b])).values()];
    const count = e => used.filter(b => b.element === e).length;
    const options = s.books.filter(b => !used.some(x => x.id === b.id) && count(b.element)<2 && spare(b));
    const bonus = b => (s.comboGoals || []).filter(goal => {
      const missing = goal.elements.reduce((n,e,i) => n + Math.max(0,goal.need[i] -
        (e ? count(e) : used.filter(x => x.quality === 3).length)),0);
      return missing === 1 && goal.elements.some((e,i) => e ?
        e === b.element && count(e) < goal.need[i] : b.quality === 3);
    }).length;
    const cost = b => b.cost.reduce((a,n) => a+n,0);
    options.sort((a,b) => bonus(b)-bonus(a) || cost(a)-cost(b));
    if (options.length) return cast(options[0],'补四象齐鸣');
  }
  // 四象缺少某系第二本时，只补阵容实际能完成的已开启羁绊。
  if (boss && !s.comboAvailable && !s.comboActive && s.comboGoals?.length) {
    const distinct = [...new Map(s.books.map(b=>[b.id,b])).values()];
    const match = (b,e) => e ? b.element===e : b.quality===3;
    const goals = s.comboGoals.filter(g=>g.elements.every((e,i)=>
      distinct.filter(b=>match(b,e)).length>=g.need[i]));
    const score = b => goals.reduce((sum,g)=>{
      const left=g.elements.map((e,i)=>Math.max(0,g.need[i]-distinct.filter(x=>x.used && match(x,e)).length));
      if(!left.some((n,i)=>n && match(b,g.elements[i])))return sum;
      return sum+1/left.reduce((n,v)=>n+v,0);
    },0);
    const best=distinct.filter(b=>!b.used && surplus(b) && score(b)>0).sort((a,b)=>score(b)-score(a))[0];
    if(best)return cast(best,'补可达羁绊');
  }
  // 符能富余就把其他天书铺开：留够下一次十绝和本轮万尸瀑，场上召唤少的先放。
  // 有放书返能（三尸道法之路）时，场上已满 3 个的书照样放来换符能，只排在后面。
  // 在场数会把已结束的召唤也算进去，尾段不拿它挡。
  if (boss) {
    const extra = s.books.filter(b => b !== main && b !== pool && surplus(b) && (cap(b) || s.castRefund > 0 || tail));
    const excess = b => Math.min(...b.cost.map((n,i) => n ? s.energy[i]-need[i]-n : Infinity));
    // 本场已实测的“每点符能伤害”高的先放；还没数据的书排在有数据的书之间按在场数量。
    const rate = b => Number.isFinite(b.dpe) ? b.dpe*Math.min(1,s.remaining/Math.max(1,b.meanAge||1)) : null;
    extra.sort((a,b) => cap(b)-cap(a) || (rate(b) ?? 0)-(rate(a) ?? 0) || (a.live||0)-(b.live||0) || excess(b)-excess(a));
    // 万尸瀑 +30% 天书伤害：毒快上了（5 秒内）就等毒，尾段不等。
    if (extra.length && poisonSoon) return wait('等尸毒窗口');
    if (extra.length) return cast(extra[0],tail ? '尾段清空符能' : '富余铺书');
  }
  if (boss && pool?.used && s.coverageGap && spare(pool)) return cast(pool,'弥补尸毒空窗');
  // 尾段打空手牌：高阶先打，只打结束前来得及命中的。
  const landing = tail ? cards.filter(c => near + (c.hitDelay || 0) < s.remaining) : [];
  if (landing.length) {
    landing.sort((a,b) => (b.quality||0)-(a.quality||0));
    return play(landing[0],'尾段打空手牌');
  }
  if (!merging && fuel && !poisonSoon && (missing || (free >= 1 && !surge))) {
    if (fuel.extraDraws > free+1 && cards[0] !== fuel && !pair(cards[0])) return play(cards[0],'借势前腾位');
    return play(fuel,'橙符返能或借势');
  }
  return wait('留牌或等冷却');
}
// 共用候选牌评分，首领与堵门只在 tilt（各系缺口加权）和 eligible（模式自己的出牌时限）上不同。
// 三张同名已齐时整组让给原生合成，同一 UID 不会既等合成又被打出。返回的 cards 按保留价值从低到高。
function rankPveHand(s, {free, tilt, lookahead, rich = () => false, eligible = () => true}) {
  const copies = new Map();
  for (const c of s.cards) if (c.mergeable) copies.set(c.id,(copies.get(c.id)||0)+1);
  // 原生三合一有动画延迟。三张已齐时让合成先收尾，不抢其中任何一张。
  // 原生合成迟迟不触发（mergeStalled）时不再等，避免卡成满手。
  const merging = !s.mergeStalled && [...copies.values()].some(n=>n>=3);
  const pair = c => c.mergeable && copies.get(c.id)>=2;
  const cards = s.cards.filter(c => c.ready && c.point && !c.reserved && !(copies.get(c.id)>=3 && !s.mergeStalled)
    && eligible(c));
  // 合成：三张同名合成同系高一阶，有概率再进一阶；每系每阶只有一张牌，手里有对子时抽牌偏向该系该阶。
  // 符能 = 牌入手的符能 + 合成差额，进阶合成（白→紫 +15、蓝→橙 +45）是大头，所以按系集中留牌最赚。
  // 但集中会把符能都堆到一系，再按模式给的各系需求加权，缺的系多留，宽裕系的散牌先出。
  // 复刻抽牌/合成规则模拟（每场约 100 抽）：比“对子都留”完整轮次 +24%、橙符 +13%、合成 +33%。
  // 丢紫牌的留法（只留蓝、紫对子先拆）更差，紫牌本身就是三分之一张橙。
  const worth = [0,1,3,9];
  const stock = e => s.cards.reduce((n,c) => n + (c.mergeable && c.element === e ? worth[c.quality] || 0 : 0),0);
  // 富余系的牌不再为合成留着，只留接下来两抽就能凑齐三张的对子。
  const surplus = c => c.mergeable && rich(c.element) && !(pair(c) && (s.lookahead || [s.preview]).slice(0,2).includes(c.id));
  const value = c => {
    const keep = pair(c);
    if (surplus(c)) return (c.quality + (keep ? 5 : 0))/100;
    // 下一张就能配对的单牌也值得留。按凑齐所需的抽数折价，避免重复计入同一组。
    const upcoming = lookahead && c.mergeable ? (s.lookahead || [s.preview]) : [];
    const firstMatch = upcoming.indexOf(c.id);
    const tripleAt = keep ? firstMatch : upcoming.indexOf(c.id,firstMatch+1);
    const pairBonus = !keep && firstMatch>=0 ? ([120,65,35,18][firstMatch] ?? 0) : 0;
    const future = pairBonus + (tripleAt>0 ? 240/tripleAt : 0);
    return future + (keep && c.id === s.preview ? 1000 : 0) + (c.mergeable ? 10*stock(c.element)*tilt(c.element) + c.quality : 0)
      + (keep ? 40 : 0) + (c.extraDraws > free + 1 ? 10 : 0);
  };
  cards.sort((a,b) => value(a)-value(b));
  return {copies, merging, pair, cards, value, surplus};
}

// 堵门（鬼门关 6、诡道深渊 27、钟馗伏魔普通版 10）。不预留首领专书，不带入尾段甩牌或清手。
// 顺序：腾位/等合成 → 天书轮放（含资源书复放）→ 鬼仆 → 法器（由运行时补）、返能橙符或借势。
const GATE_ORDER = [111300,111700,110500,110300,111500,110100,111000,111100,
  111600,111200,110600,111400,110200,110800,110400,110900,111800];
// 已知可持续占住出怪口的书在前；不在表里的新书排在表后，同样会轮到。
const gateRank = id => { const i = GATE_ORDER.indexOf(id); return i < 0 ? GATE_ORDER.length : i; };
const RICH_TIMES = 2.5; // 符能够用几份需求才算富余
const FLOWER_CLEAR = 300; // 最近的怪进到这条线以内，彼岸花先不放
function planGateStep(s, wait) {
  const free = s.capacity - s.occupied;
  const near = s.actionSeconds;
  if (!(near > 0) || !Number.isFinite(free)) return wait('计时或牌位未知');
  const usable = b => b?.ready && b.point && b.cost.every((n,i) => n <= s.energy[i]);
  const cast = (b,reason) => ({action:'book', id:b.id, point:b.point, reason});
  const play = (c,reason) => ({action:'card', uid:c.uid, point:c.point, reason});
  // 彼岸花只有 1 点生命，活着才一直产符能：到手就放，不等满手。怪已漏到主角附近时先留着，
  // 只有满手要腾位时才会按下面的规则打出。
  const flower = s.cards.find(c => c.flower && c.ready && c.point);
  if (flower && !(s.nearest < FLOWER_CLEAR)) return play(flower,'彼岸花到手就放');
  // 轮放优先级：确认施放少的先放；同次数按出怪口覆盖顺序；再按书号稳定排序。
  const priority = (a,b) => a.used-b.used || gateRank(a.id)-gateRank(b.id) || a.id-b.id;
  const books = [...new Map(s.books.map(b => [b.id,b])).values()].sort(priority);
  // 即将轮到的书：施放次数少、只差符能或冷却 3 秒内。等了 15 秒以上仍放不出的不再预留，免得一本贵书卡住全场。
  // 冷却中看剩余时间；不在冷却却放不出，只有符能不够才预留（落点、上限等原因不占符能）。
  const short = b => b.cost.some((n,i) => n > s.energy[i]);
  const waiting = books.filter(b => b.point && !usable(b) && !((b.waiting || 0) > 15) &&
    ((b.cd || 0) > 0 ? b.cd <= 3 : short(b)));
  // 下一批书的符能缺口给留牌加权：缺的系多留，宽裕系的散牌先打。
  const minUsed = books.length ? books[0].used : 0;
  const batch = books.filter(b => b.used === minUsed);
  // need：推关额外预留的符能，已从 energy 里扣掉；算缺口时两边都加回。
  const demand = s.energy.map((_,i) => Math.max(5,batch.reduce((n,b) => n + b.cost[i],0) + (s.need?.[i] || 0)));
  const owned = s.owned || s.energy;
  // rota：推关整套天书放一遍的耗能。某系够用 2.5 份需求、同时有别的系不够时，这一系算富余。只有推关会传。
  const want = s.rota && demand.map((n,i) => Math.max(n,s.rota[i]/3));
  const lacking = want?.some((n,i) => owned[i] < n);
  const {merging,pair,cards,surplus} = rankPveHand(s,{free,lookahead:true,
    rich:e => !!lacking && owned[e-1] >= want[e-1]*RICH_TIMES,
    tilt:e => Math.max(0.3,(2*(want || demand)[e-1] - owned[e-1])/(want || demand)[e-1])});
  // 鬼仆：更鬼（阵眼或连携）会加速抽牌，放之前按连抽留格。玄冥寒羽同种羽毛会替换，未结束不重放。
  const pet = s.lead;
  const featherBusy = pet?.id === 412 && pet.coldFeatherLeft > near;
  const usePet = !!pet?.ready && s.targetable !== false && (s.monsters ?? 1) > 0 && !featherBusy;
  const link = usePet && pet.links?.find(x => x.id === 407);
  const speed = usePet && pet.id === 407 ? pet : s.pendingDrawBoost ?? (link && {...link,delay:link.order});
  const advance = speed ? speed.drawReduction : 0;
  const delay = speed?.delay ?? 0;
  const first = Math.min(s.drawIn,Math.max(delay,s.drawIn-advance));
  // 只在下一抽落在两次检查之内才腾位；计时未知时保守留一格。连抽第二张来不及再腾位才多留一格。
  const margin = s.drawMargin ?? near*2;
  const refill = !Number.isFinite(first) || first <= margin || s.dropExpected;
  const second = !!speed && first + speed.fastInterval < delay+5 && first + speed.fastInterval <= margin*2;
  if (!merging && cards.length && (free<0 || (free===0 && refill) || (free===1 && second)))
    return play(cards[0],'抽牌前腾位');
  // 天书：按优先级找第一本合法可付的书。排在“即将轮到的书”之后的，花费不能动用它们的符能。
  for (const b of books) {
    if (!usable(b)) continue;
    const ahead = waiting.filter(x => x !== b && priority(x,b) < 0);
    const reserve = s.energy.map((_,i) => ahead.reduce((n,x) => n + x.cost[i],0));
    if (b.cost.every((n,i) => !n || s.energy[i] - n >= reserve[i]))
      return cast(b,b.used > minUsed ? (b.id === 110100 || b.id === 110200 ? '资源书复放' : '富余复放') : '堵门轮放');
  }
  // 富余系的单张等不到有用的合成，手牌只剩两格就先打，不等满手。
  const spare = want && !merging && free <= 2 && cards.find(c => surplus(c) && !pair(c));
  if (spare) return play(spare,'富余系先打');
  if (usePet && !(pet.id === 407 && free < 1 && cards.length && !merging))
    return {action:'pet', id:pet.id, reason:pet.id === 407 ? '更鬼加速抽牌' : '鬼仆就绪'};
  if (usePet && pet.id === 407 && !merging && cards.length) return play(cards[0],'加速抽牌前腾位');
  const fuel = cards.find(c => c.orangeReturn || c.extraDraws > 0);
  if (!merging && fuel) {
    if (fuel.extraDraws > free+1 && cards[0] !== fuel && !pair(cards[0])) return play(cards[0],'借势前腾位');
    return play(fuel,'橙符返能或借势');
  }
  return wait('留牌或等冷却');
}
if (typeof module !== 'undefined') module.exports = Object.assign(planPveStep,{rankPveHand,planGateStep,GATE_ORDER});
