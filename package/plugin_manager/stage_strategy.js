// 主线推关（type 1）的单步决策：只看单帧快照，不读取或操作游戏，时长均为战斗秒。战场读数由 stage_reader.js 提供。
// 天书放下后按固定间隔反复出手，所以控制链是“算清目标哪一刻会断控，再放一本让首次命中落在那一刻”。
// 数值来自微信 78 版配置的满级（8 级）数据，未实战核对。快照给了 book.control 时以快照为准。
// hits：能打到的目标；width：命中宽度；lead：施放到首次命中的估计延迟。
// 改规则时更新：写进每局记录，复盘时按版本对比胜率。
const STAGE_RULES = '20261230.13';
const EARTH = 2; // 符能和费用的顺序：火、水、土、风
const STAGE_CONTROL = {
  110600:{kind:'ice',time:6,every:18,width:250,lead:0.8,hits:'all'},     // 青女
  111400:{kind:'ice',time:6,every:20,width:250,lead:0.5,hits:'all'},     // 霜轮阵
  110200:{kind:'stun',time:4,every:16,width:280,lead:0.6,hits:'ground'}, // 断佛手
  110800:{kind:'stun',time:4,every:20,width:2000,lead:0.7,hits:'ground'},// 石敢当
  111200:{kind:'stun',time:4,every:12,width:2000,lead:1.8,hits:'all'},   // 风煞阵：最后一段地面也能晕
};
// 没满级的控制书时长短：[最高等级, 秒]，间隔不随等级变。按本场施法技能 id 认等级，觉醒后的 id 都算满级。
const LOW_TIME = {110200:[[5,1],[7,2]],110600:[[5,3]],111400:[[5,2]],110800:[[7,2]]};
const lowTime = (id,skill) => { const level = skill - id + 1; return level >= 1 && (LOW_TIME[id] || []).find(([top]) => level <= top)?.[1]; };
// 九九消寒图没有控制效果，只降减伤、上易伤。跟在控制后面，铺在被控住的怪脚下。画卷左右各约 120 内有效。
// 易伤只刷新不叠加，每轮盖约 10 秒、30 秒一轮：2 张错开半圈盖住约 65%，门口有火天书时 80% 以上，第 3 张不值。
const STAGE_SCROLL = 111800, SCROLL_REACH = 120, SCROLL_COUNT = 2, SCROLL_CYCLE = 30;
// 十绝和增伤：控制链立起来后最先放，并为它们留符能，不和其他伤害书轮流。
// 万尸瀑、傩戏铃的增伤不叠加，2 个错开半圈就基本全程盖住，不再多放；十绝阵伤害能叠，冷却好就放。
const TEN = 111100, POOL = 111500, BELL = 111600, TEN_BOOKS = [TEN,POOL,BELL], BOOST_CYCLE = 20;
// 傩戏铃要 30 风，跟风煞阵抢，排在后面，免得卡住便宜的两本。
const TEN_FIRST = [[POOL,1],[TEN,1],[BELL,1]], TEN_NEXT = [[POOL,2],[TEN,2],[BELL,2],[TEN,3]];
const CHAIN_READY = 5; // 门口已有这么多控制书，就先让十绝和增伤用符能
// 两个万尸瀑要正好差半圈。放下后要过一小会才开始走 20 秒一轮（实测 1.1～1.4 秒，随倍速变），第一个的倒计时剩 10 秒加这段延迟时放第二个；
// 延迟由 stage_reader.js 按第一个现场量，量不到用下面的默认值；错过就等下一圈。
const POOL_LAG = 1.3, POOL_EARLY = 0.03, POOL_SLIP = 0.1;
// 铜钱鬼剑、断佛手：自身不补符能，靠痴尸核心“放书随机返 8 点”把多余的一系换成别的系，一本净亏 12 点。
// 所以只用多出来的：放完本系至少还剩 FLOOR；第一本剩 10 就放，火、土开局闲着。
const REFUND = {110100:0,110200:EARTH}, REFUND_FLOOR = 30;
const STAGE_PUSH = [110400,110900]; // 风沙琵琶、业火幡：击退，用来打断提灯人
const DECOY = 111300;               // 遣将阵
const DECOY_EXTRA = 5;              // 土富余时最多叠到几个
const DECOY_CYCLE = 24, DECOY_LIFE = 8;
// 黄天令：放下后每 40 秒起一次 10 秒的龙卷，把左右各 125 内的怪拉向中心，不看控制抗性，只有霸体挡得住起手。
// 牛头将军越控抗性越高、吞生药炉抗性 60%，按用户实战经验只有黄天令控得住：4 个各差 10 秒，正好一直吸住。
const VORTEX = 111700, VORTEX_CYCLE = 40, VORTEX_TIME = 10, VORTEX_COUNT = 4, VORTEX_REACH = 125;
// 符能富余时黄天令和火焰山当输出书多放，各自的总数上限。
const OUTPUT = [111700,110500], OUTPUT_MAX = 8;
const VORTEX_ONLY = new Set(['牛头将军','吞生药炉']);
// 风煞阵每 12 秒把全屏的怪推回去，两仪起的风刃还会击飞约 200、不看抗击退。带了它就在门口集中控制。
// 按施法技能 id 分档（78 版配置）：1～7 级只推怪、减速，没有眩晕，不算控制，放下第一本控制书后再铺；8 级和悟道每 12 秒晕 4 秒，3 个才接得上；
// 两仪有风刃，放 2 个，还有怪走过门口再补第 3 个；三合起风刃命中后还会追击，2 个就够，3 个会把怪一直顶在 950 以右，多数天书够不到。
const GALE = 111200, GALE_CYCLE = 12, GALE_STUN = 111207, GALE_BLADE = 111220, GALE_CHASE = 111223;
// 门口落点，按各书允许的最右位置取，不超过控制中心 905。真身半宽 75，盖住 775～925，黄天令把怪吸到 905 就会撞上。
const DOOR_X = 905, DOOR = {111300:850,110200:880,110500:872,111600:850,111500:880}; // 万尸瀑左右各约 90，放 880 才够得到 745～1000
const doorX = id => DOOR[id] ?? DOOR_X;
// 天书放下后不会动，怪却会被挡回门口，所以一律优先放门口。没带风煞阵时，精英走过门口、门口的书够不着才在它那里补控制书，
// 并尽量靠右，让退回来的怪也还打得到；离主角还远时最多补 3 本。
// 稻草人出场就停在 540～760 不动，门口的书够不到：控制书直接放它脚下，不算补的本数。
const PLANTED = '稻草人';
const RESCUE_MARGIN = 50, RESCUE_MAX = 3;
// 近身怪撞上遣将阵的真身会自毁，不用打。其余精英和首领只能控住再打。
const STAGE_EATABLE = new Set(['牛头狱使','狸猫妖','玄伞魑','狱火马','刀锋蛛','冰甲蛛','血蕊树妖','赤晶石魈',
  '幽影蛇娘','幽影驹','画皮鬼','黄大仙','穿山甲']);
// 控制的先后。没列出的吃不掉的怪按 2 算，能吃的怪按 1 算。
const STAGE_THREAT = {'钉骨荒傀':5,'提灯人':4,'赶尸人':4,'稻草人':3,'牛头将军':3,'飞尸':3};
// 配置里的名字带前缀：普通版“精英·提灯人”，强化版“鬼将·提灯人”。
// 堵在门口时，只有射程 1100 的还能出手，要先控；其余精英在门口够不到主角。
const DOOR_THREAT = {'钉骨荒傀':5,'稻草人':5,'舍偶戏师':5,'赶尸人':3};
const stageName = n => String(n || '').replace(/^(精英|鬼将)·/,'');
const stageEatable = m => !m.boss && (m.eatable ?? (!m.elite || STAGE_EATABLE.has(stageName(m.name))));

// 错相：把一个循环分成若干段，让各阵轮流占一段。遣将阵 24 秒分 3 段各 8 秒，3 个就始终有真身。
// 返回再等几秒施放，能落进占用最少的一段；0 表示现在就合适。
function phaseWait(casts, now, cycle, life) {
  const count = Math.round(cycle/life), phase = t => ((t % cycle) + cycle) % cycle;
  if (!casts.length) return 0;
  const slots = Array(count).fill(0);
  for (const t of casts) slots[Math.floor((phase(t - casts[0]) + life/2) / life) % count]++;
  const least = Math.min(...slots);
  let best = Infinity;
  for (let i = 0; i < count; i++) {
    if (slots[i] !== least) continue;
    const gap = phase(casts[0] + i*life - now);
    // 刚过这一段的起点不到 2 秒也算赶上，不再等下一圈。
    best = Math.min(best, gap > cycle - 2 ? 0 : gap);
  }
  return best;
}
const decoyWait = (casts, now) => phaseWait(casts,now,DECOY_CYCLE,DECOY_LIFE);

function planStageStep(s) {
  const wait = reason => ({action:'wait', reason});
  if (s.mode !== 'stage' || s.type !== 1) return wait('范围外');
  if (s.remaining <= 0 || !s.localPve || !s.running || s.blocked || s.pending) return wait('等待可操作');
  const valid = v => Array.isArray(v) && v.length === 4 && v.every(n => Number.isFinite(n) && n >= 0);
  if (!valid(s.energy) || !s.books?.every(b => valid(b.cost))) return wait('费用未知');
  const near = s.actionSeconds, now = s.now;
  if (!(near > 0) || !Number.isFinite(now)) return wait('计时或牌位未知');

  const gale = s.books.find(b => b.id === GALE), galeSkill = Number(gale?.skill) || GALE_CHASE;
  const stunning = !!gale && galeSkill >= GALE_STUN;
  const galeCycle = galeSkill < 111205 ? 20 : GALE_CYCLE; // 5 级及以下 20 秒一轮
  const usable = (b,keep) => !!b?.ready && !!b.point && b.cost.every((n,i) => !n || n + (keep?.[i] || 0) <= s.energy[i]);
  // 都放在门口；只有目标漏到门口范围外才跟着目标放。
  const aim = (b,m) => {
    const reach = (b.control || STAGE_CONTROL[b.id])?.width/2 || SCROLL_REACH;
    if (Math.abs(m.x - doorX(b.id)) <= reach) return doorX(b.id);
    return gale || stageName(m.name) === PLANTED || m.x > doorX(b.id) ? m.x : Math.min(doorX(b.id), m.x + Math.max(0,reach - RESCUE_MARGIN));
  };
  // 伤害书和黄天令也放门口。只有门口留不住怪时才放到精英最密处：没有带眩晕的风煞阵，而且没带控制书或有稻草人停在里面。
  // 不超过门口，也不追 500 以内的怪；遣将阵和风煞阵始终在门口。
  const spot = b => {
    const door = doorX(b.id);
    if (stunning || b.id === DECOY || b.id === GALE) return door;
    const elites = (s.monsters || []).filter(m => (m.elite || m.boss) && m.inRange !== false && m.x >= 500);
    if (s.books.some(x => STAGE_CONTROL[x.id] && x.id !== GALE) && !elites.some(m => stageName(m.name) === PLANTED && m.x < 800)) return door;
    const count = x => elites.filter(m => Math.abs(m.x - x) <= 100).length;
    return elites.map(m => Math.min(door,m.x)).reduce((best,x) => count(x) > count(best) || count(x) === count(best) && x > best ? x : best, elites.length ? 500 : door);
  };
  const cast = (b,reason,target) => ({action:'book', id:b.id, reason,
    point:target ? {x:aim(b,target), y:b.point.y} : {x:spot(b), y:b.point.y}, ...(target && {target:target.uid})});
  const decoy = s.books.find(b => b.id === DECOY);
  const casts = s.decoyCasts || [];
  const monsters = s.monsters || [];
  // 整关的精英名单决定打法；没有名单时看场上的怪。
  const elites = s.elites?.length ? s.elites.map(name => ({name,elite:true})) : monsters.filter(m => m.elite && !m.boss);
  const eatAll = elites.length > 0 && elites.every(stageEatable);
  // 全能吃：先 3 个错开，出怪高峰前补到 6 个。混合关只要 3 个错开。没有能吃的精英时放 1 个挡小鬼。
  const goal = !decoy ? 0 : eatAll ? 6 : elites.some(stageEatable) ? 3 : 1;
  const missing = casts.length < goal;
  const phaseIn = missing ? decoyWait(casts,now) : Infinity;

  // 有牛头将军或吞生药炉的关，先把 4 个黄天令铺满。它们约第 358 秒出场，开局就铺来得及。
  const vortex = s.books.find(b => b.id === VORTEX), spins = s.vortexCasts || [];
  const stubborn = m => !!vortex && VORTEX_ONLY.has(stageName(m.name));
  const spinning = !!vortex && spins.length < VORTEX_COUNT && elites.some(stubborn);
  const first = spinning ? vortex.cost : null; // 铺满之前，其他书都不能动用下一个黄天令的符能

  // 真身挡得住时，能吃的怪放它过来撞；真身不在或快没了，才需要控。
  const covered = (s.decoyLeft || 0) > near || (s.decoyIn ?? Infinity) <= near;
  const threats = monsters.filter(m => (m.elite || m.boss) && Number.isFinite(m.x) && m.inRange !== false &&
    !(covered && stageEatable(m)));
  const gales = s.galeCasts || [];
  const specs = Object.fromEntries(s.books.filter(b => STAGE_CONTROL[b.id]).map(b => {
    const time = lowTime(b.id,Number(b.skill));
    return [b.id,b.id === GALE && !stunning ? undefined : time ? {...STAGE_CONTROL[b.id],time} : STAGE_CONTROL[b.id]];
  }));
  const spec = b => b.control || (b.id in specs ? specs[b.id] : STAGE_CONTROL[b.id]);
  // 接下来要放的十绝和增伤书，按先后排。全能吃的关先叠够遣将阵，第二轮往后排。
  const thick = casts.length >= Math.min(goal,3);
  const plan = steps => steps.map(([id,n]) => s.books.find(b => b.id === id && (b.used || 0) < n)).filter((b,i,all) => b && all.indexOf(b) === i);
  const round1 = plan(TEN_FIRST), round2 = round1.length ? [] : plan(TEN_NEXT);
  // 第一个万尸瀑离下次出手还有几秒；读不到就按施放时间推。
  const poolLag = s.poolLag ?? POOL_LAG, POOL_AT = BOOST_CYCLE/2 + poolLag;
  const poolCasts = (s.boostCasts || {})[POOL] || [];
  const poolLeft = Number.isFinite(s.pools?.[0]) ? s.pools[0] :
    poolCasts.length ? BOOST_CYCLE - ((now - poolCasts[0] - poolLag) % BOOST_CYCLE + BOOST_CYCLE) % BOOST_CYCLE : null;
  // 离对准还有几秒；晚一点点也算赶上。
  const poolWait = () => {
    if (poolLeft == null) return 0;
    const gap = poolLeft - POOL_AT;
    return gap >= -POOL_SLIP ? Math.max(0,gap) : gap + BOOST_CYCLE;
  };
  const boostWait = b => b.id === TEN ? 0 : b.id === POOL ? (b.used ? poolWait() : 0) : phaseWait((s.boostCasts || {})[b.id] || [],now,BOOST_CYCLE,BOOST_CYCLE/2);
  const soon = b => (b.cd || 0) <= 10 && (b.id === POOL || boostWait(b) <= 10);
  const reaches = (c,m) => c.hits === 'all' || (c.hits === 'air') === !!m.air;
  // 实际控制时长；免疫和霸体返回 0。时长抗性按游戏公式缩短，不低于 0.1 秒。
  const holds = (c,m) => {
    if (stubborn(m) || !reaches(c,m) || (m.armorLeft || 0) > c.lead || (c.kind === 'ice' ? m.immuneIce : m.immuneStun)) return 0;
    return Math.max(0.1, c.time * (1 - ((c.kind === 'ice' ? m.resistIce : m.resistStun) || 0)));
  };
  const left = m => Math.max(m.iceLeft || 0, m.stunLeft || 0);
  // 已放下的天书下一次命中（nextIn 含弹道时间，正在飞的也算）：能接在断控之前就不用再放一本。
  const relayed = (m,by) => (s.placed || []).some(p => {
    const c = spec(p);
    return c && p.nextIn <= by && Math.abs(p.x - m.x) <= c.width/2 && holds(c,m) >= 1;
  });
  const threat = m => (gale ? DOOR_THREAT : STAGE_THREAT)[stageName(m.name)] || (m.boss ? 3 : stageEatable(m) ? 1 : 2);
  const eating = covered ? monsters.filter(m => m.elite && stageEatable(m)) : [];
  // 风煞阵由下面单独铺，不拿来临时补控。
  const controls = s.books.filter(b => spec(b) && b.id !== GALE);
  // 放几个风煞阵。两仪：先 2 个，满一轮还有精英走过门口，再补第 3 个（稻草人出场就在门口里面，不算）。
  const passed = threats.some(m => m.x < DOOR_X - 125 && stageName(m.name) !== PLANTED);
  const galeGoal = !gale ? 0 : galeSkill >= GALE_CHASE ? 2 : galeSkill < GALE_BLADE ? 3 :
    gales.length > 2 || gales.length === 2 && passed && now - gales[1] >= GALE_CYCLE ? 3 : 2;
  const blowing = gales.length < galeGoal;
  const pulling = !!vortex && !!gale && !spinning && spins.length < VORTEX_COUNT && !stunning; // 没有眩晕的风煞阵，靠黄天令吸住怪
  // 十绝阵多留符能：冷却剩 30 秒内留 1 本，10 秒内留 2 本，只约束后排的书。没带眩晕风煞阵时要靠黄天令挡怪，留多了反而漏怪，不留。
  const tenBook = s.books.find(b => b.id === TEN);
  const bankN = !tenBook || !stunning ? 0 : (tenBook.cd || 0) <= 10 ? 2 : (tenBook.cd || 0) <= 30 ? 1 : 0;

  // 提灯人放技能时用击退打断，否则它会回血。
  const caster = threats.find(m => m.casting && stageName(m.name) === '提灯人' && left(m) <= 0);
  const push = caster && s.books.find(b => STAGE_PUSH.includes(b.id) && usable(b,first));
  if (push) return cast(push,'击退打断提灯人');

  const sum = (...costs) => [0,1,2,3].map(i => costs.reduce((n,c) => n + (c?.[i] || 0),0));
  // 第二个万尸瀑：对准的那一刻最优先，前 1.2 秒不做别的动作，免得错过。
  const second = !round1.length && round2.find(b => b.id === POOL);
  // 它冷却 30 秒，最早一次对准正好也是放下后 30 秒：冷却的最后 1.2 秒就开始逐帧等，否则常常错过、多等一圈。
  if (second && second.cd > 0 && second.cd <= 1.2 && second.cost.every((n,i) => n + (blowing ? gale.cost[i] : 0) <= s.energy[i]) &&
      Math.abs((poolLeft ?? Infinity) - POOL_AT - second.cd) <= POOL_SLIP) return {...wait('等万尸瀑对准'),fine:true};
  if (second && usable(second,sum(blowing && gale.cost)) && !(second.cd > 0)) {
    if (poolWait() <= POOL_EARLY) return cast(second,'万尸瀑错开半圈');
    // fine：这段时间每个逻辑帧都判断，不受 130 毫秒间隔限制。
    if (poolWait() <= 1.2) return {...wait('等万尸瀑对准'),fine:true};
  }

  if (spinning && usable(vortex) && phaseWait(spins,now,VORTEX_CYCLE,VORTEX_TIME) <= near) return cast(vortex,'先铺黄天令');
  // 已经越过龙卷中心、吸不到的，在它脚下补一个。
  const stray = monsters.find(m => stubborn(m) && m.inRange !== false && !(m.armorLeft > 0) && s.vortexes?.length &&
    s.vortexes.every(x => m.x < x - VORTEX_REACH));
  if (stray && spins.length < VORTEX_COUNT + 2 && usable(vortex)) return cast(vortex,'补黄天令',stray);

  // 前 3 个遣将阵（牛头、药炉关还有 4 个黄天令）是堵门的底子，都吃土。没铺好之前，断佛手、石敢当这类耗土的书不能动用下一个的符能。
  const base = spinning ? vortex : missing && casts.length < Math.min(goal,3) ? decoy : pulling ? vortex : null;
  // 控制链立起来之后，再补控制书也不能挤掉第一轮十绝和增伤；怪漏了或还能在门口出手时例外。
  const laidControls = (s.placed || []).filter(p => p.id !== GALE).length;
  const urgent = m => m.x < (gale ? 700 : 500) || threat(m) >= 5;
  // 有了第一个遣将阵和两个风煞阵就能站住，第一轮十绝和增伤排在其余遣将阵之前。
  const early = !spinning && !blowing && (!goal || casts.length > 0) ? round1.find(b => (b.cd || 0) <= 10) : null;
  // 控不住时先放风煞阵：第一个没放之前，别的书都不动它的符能；第二个没放之前，最多先放 1 本控制书。
  // 第一局实战：第二个风煞阵放下后就不再漏怪。
  // 没有眩晕的风煞阵让第一本控制书先放。
  const galeTurn = stunning || laidControls > 0 || !controls.length;
  const wind = blowing && (stunning && !gales.length || laidControls > 0) ? gale.cost : null;
  const reserve = (b,m) => sum(b.cost[EARTH] > 0 && base ? base.cost : first, !(gales.length && urgent(m)) && wind, laidControls >= CHAIN_READY && !urgent(m) && early?.cost);
  // 同一处的控制书合起来够盖一整圈就不再加（按目标实际被控的时长算，没抗性时青女 3 本、霜轮阵 4 本）；
  // 有两个风煞阵帮着晕，放 2 本就够：省下的水给十绝阵和万尸瀑，实战两局 2 本时断控都在 1% 左右。
  const full = (b,m) => {
    const near = (s.placed || []).filter(p => p.id !== GALE && Math.abs(p.x - aim(b,m)) <= spec(b).width/2 && holds(spec(p),m) >= 1);
    if (stunning && gales.length > 1) return near.length >= 2;
    const held = near.reduce((n,p) => n + holds(spec(p),m)/spec(p).every,0);
    // 青女 18 秒一轮、霜轮阵 20 秒一轮，混着放会越走越叠，要多留一本的余量。
    const mixed = new Set([b,...near].map(p => spec(p).every)).size > 1 ? 0.3 : 0;
    return held >= mixed + 0.99;
  };
  // 同一本要错开放：离已放下的某本出手太近就等一等，马上会被那本控到；怪漏了例外。
  const crowded = (b,m) => !urgent(m) && (s.placed || []).some(p => {
    if (p.id !== b.id || Math.abs(p.x - aim(b,m)) > spec(b).width/2) return false;
    const every = spec(b).every, gap = (((p.nextIn - spec(b).lead) % every) + every) % every;
    return Math.min(gap,every - gap) < every/5;
  });
  // 没带风煞阵：门口够不着的怪最多补 RESCUE_MAX 本，走近主角了例外。
  const strays = (s.placed || []).filter(p => STAGE_CONTROL[p.id] && Math.abs(p.x - doorX(p.id)) > 1 && p.x < DOOR_X - 80 &&
    !monsters.some(m => stageName(m.name) === PLANTED && Math.abs(m.x - p.x) <= STAGE_CONTROL[p.id].width/2)).length;
  const spent = (b,m) => !gale && stageName(m.name) !== PLANTED && m.x >= 500 && aim(b,m) < doorX(b.id) && strays >= RESCUE_MAX;
  let best = null, saving = null;
  for (const m of threats) {
    for (const b of controls) {
      const c = spec(b), gap = left(m) - c.lead - near;
      // 太早放会和现有控制重叠，浪费时长。允许 0.5 秒重叠换稳定接上；断控不到 1 秒就能接上时也不补。
      if (gap > 0.5 || full(b,m) || spent(b,m) || crowded(b,m) || relayed(m,Math.max(left(m),c.lead + near) + 1)) continue;
      const time = holds(c,m);
      if (time < 1) continue;
      // 同一次出手能顺带控住的其他目标也计入收益。
      let score = threats.reduce((n,o) => n + (o === m ? threat(m)*2*time :
        Math.abs(o.x - m.x) <= c.width/2 && left(o) <= c.lead + near + 0.5 ? threat(o)*holds(c,o) : 0),0);
      // 同一种书周期相同，错开后一直接得上，优先接着放同一种。
      if ((s.placed || []).some(p => p.id === b.id && Math.abs(p.x - aim(b,m)) <= c.width/2)) score *= 1.5;
      // 牛头将军越控抗性越高，冰冻和眩晕换着用。
      if (stageName(m.name) === '牛头将军' && m.lastControl === c.kind) score *= 0.5;
      // 没有黄天令吸着时，冻住的近身怪走不到真身跟前；眩晕不影响撞击。
      if (c.kind === 'ice' && !s.vortexes?.length && eating.some(o => Math.abs(o.x - m.x) <= c.width/2)) score *= 0.5;
      score /= Math.sqrt(b.cost.reduce((n,v) => n + v,0) || 1);
      if (usable(b,reserve(b,m))) { if (!best || score > best.score) best = {b,m,score}; }
      else if ((b.cd || 0) <= 3 && !(b.cost[EARTH] > 0 && base) && (!saving || score > saving.score)) saving = {b,score};
    }
  }
  // 第一个阵最先放：开局到第一只真身出现要 12 秒左右，晚一秒就多漏一秒。
  if (missing && !casts.length && usable(decoy,first)) return cast(decoy,'第一个遣将阵');
  if (blowing && galeTurn && usable(gale,first) && phaseWait(gales,now,galeCycle,galeCycle/galeGoal) <= near) return cast(gale,'风煞堵门');
  if (best) return cast(best.b,left(best.m) > 0 ? '续控' : '起控',best.m);
  if (pulling && thick && usable(vortex,sum(early?.cost, wind)) && phaseWait(spins,now,VORTEX_CYCLE,VORTEX_TIME) <= near) return cast(vortex,'黄天令吸向真身');
  // 十绝和增伤：不动用控制链底子的符能；排在前面、马上能放的，后面的也不能抢它的。
  // 正缺控制时先把符能让给控制书；控制书已经够多时反过来。
  const rescue = saving && laidControls < CHAIN_READY && saving.b.cost;
  const bones = sum(!early && base?.cost, first, blowing && galeTurn && gale.cost, rescue);
  const queue = [...round1, ...(eatAll && missing ? [] : round2)];
  let ahead = bones;
  for (const b of queue) {
    if (usable(b,ahead) && boostWait(b) <= (b.id === POOL ? POOL_EARLY : near))
      return cast(b,b.id === TEN ? '十绝阵' : (b.used ? '增伤错相' : '增伤天书'));
    if (soon(b)) ahead = sum(ahead,b.cost);
  }
  const due = missing && phaseIn <= near && !(thick && pulling);
  if (due && usable(decoy,sum(first,(early || thick) && queue.find(soon)?.cost))) return cast(decoy,casts.length < 3 ? '遣将阵错相' : '遣将阵加厚');

  // 给马上要用的书留符能：缺的控制书，和 10 秒内要放的遣将阵。其余符能交给伤害书。
  const keep = [0,0,0,0], held = [], heldCosts = [];
  const hold = b => { held.push(b.id); heldCosts.push(b.cost); b.cost.forEach((n,i) => { keep[i] += n; }); };
  if (spinning || pulling && thick) hold(vortex);
  if (blowing && galeTurn) hold(gale);
  queue.filter(soon).slice(0,2).forEach(hold);
  if (rescue) hold(saving.b);
  if (missing && !(thick && pulling) && Math.max(decoy.cd || 0,phaseIn) <= 10) hold(decoy);
  // 三本都到位后，十绝阵冷却好就继续放，不等下面给续控留的符能。
  const ten = tenBook;
  if (ten && !queue.includes(ten)) {
    if (usable(ten,keep)) return cast(ten,'十绝阵复放');
    if ((ten.cd || 0) <= 10) hold(ten);
  }
  if (ten) {
    const n = Math.max(0,bankN - held.filter(id => id === TEN).length);
    ten.cost.forEach((c,i) => { keep[i] += c*n; });
  }
  if (saving && !rescue) hold(saving.b);
  else if (!saving && threats.length) {
    // 场上有要控的怪时，始终留得起一本最便宜的可用控制书续控。
    const total = b => b.cost.reduce((n,v) => n + v,0);
    const next = controls.filter(b => !(b.cost[EARTH] > 0 && base) && (b.cd || 0) <= 5 && threats.some(m => !full(b,m) && !spent(b,m) && holds(spec(b),m) >= 1))
      .sort((a,b) => total(a) - total(b))[0];
    if (next) hold(next);
  }
  // 消寒图：有怪被控住时铺在它脚下，最多 2 张。首轮约 5.4 秒后落花，画卷一直在场，后续轮次都能打到。
  const scroll = s.books.find(b => b.id === STAGE_SCROLL);
  if (usable(scroll,keep)) {
    const laid = s.scrolls || [];
    // 第二张等第一张走到半圈再放，两轮易伤正好接上。
    const apart = p => !(p.nextIn >= 0) || Math.abs(p.nextIn - SCROLL_CYCLE/2) <= 4;
    // 不追走远的怪，只等被控在门口的。
    const under = laid.length < SCROLL_COUNT && threats.filter(m => left(m) > 0 && Math.abs(m.x - DOOR_X) <= SCROLL_REACH &&
      laid.every(p => Math.abs(p.x - m.x) > SCROLL_REACH || apart(p))).sort((a,b) => threat(b) - threat(a))[0];
    if (under) return cast(scroll,'消寒图接控制',under);
  }
  // 水和风一直用不完时，再放傩戏铃打伤害；它的增伤不叠加，不抢别的书。
  const bell = s.books.find(b => b.id === BELL);
  if (bell && !queue.includes(bell) && usable(bell,keep.map((n,i) => Math.max(n,[0,50,0,50][i])))) return cast(bell,'水风富余');
  // 土用不完时多放遣将阵，它每点符能的伤害在普通书里最高。火最紧，放完要留得下 20。
  if (decoy && casts.length >= goal && casts.length < DECOY_EXTRA && s.energy[EARTH] >= 60 && decoyWait(casts,now) <= near &&
      usable(decoy,keep.map((n,i) => i === 0 ? Math.max(n,20) : n))) return cast(decoy,'土富余');
  // 黄天令、火焰山当输出书，只用富余的符能，风煞阵放完才放。留着符能的书如果卡在某一系（多半是水），
  // 等那一系攒够时别的系也会涨差不多的量，所以按缺口少留一些（打七折），不让火土风干等着。
  if (!spinning && !blowing) {
    const idle = [0,0,0,0];
    for (const cost of heldCosts) {
      if (cost === ten?.cost && bankN) continue; // 十绝阵留的不打折
      const short = Math.max(0,...cost.map((n,i) => n - s.energy[i])) * 0.7;
      cost.forEach((n,i) => { idle[i] += Math.max(0,n - short); });
    }
    if (bankN) ten.cost.forEach((n,i) => { idle[i] += n*bankN; });
    const count = b => b === vortex ? Math.max(spins.length,b.used || 0) : b.used || 0;
    // 黄天令只有吸得到怪时才有伤害；前 4 个各差 10 秒，之后不再等。
    const works = b => b !== vortex || (spins.length >= VORTEX_COUNT || phaseWait(spins,now,VORTEX_CYCLE,VORTEX_TIME) <= near) &&
      monsters.some(m => m.inRange !== false && Math.abs(m.x - spot(b)) <= VORTEX_REACH);
    const out = s.books.filter(b => OUTPUT.includes(b.id) && count(b) < OUTPUT_MAX && usable(b,idle) && works(b))
      .sort((a,b) => count(a) - count(b))[0];
    if (out) return cast(out,'富余输出');
  }
  // 铜钱鬼剑、断佛手换符能。
  for (const b of s.books) {
    const e = REFUND[b.id];
    if (e === undefined) continue;
    const floor = b.used ? REFUND_FLOOR : 10;
    if (usable(b,keep.map((n,i) => i === e ? Math.max(n,floor) : n))) return cast(b,'换符能');
  }
  // 控制书和遣将阵只由上面的规则施放。击退会把怪推离真身，也不进轮放。
  const fill = s.books.filter(b => b.id !== DECOY && !TEN_BOOKS.includes(b.id) && !(b.id in REFUND) && !OUTPUT.includes(b.id) && !(b.id === STAGE_SCROLL && controls.length) && b.id !== GALE && !spec(b) && !STAGE_PUSH.includes(b.id));
  // 留牌、合成、鬼仆沿用堵门规则：按扣掉预留后的符能算，缺的系自然会多留牌。
  const gateStep = typeof planGateStep === 'function' ? planGateStep : require('./pve_strategy.js').planGateStep;
  // need：留牌时按这些书缺的符能挑，否则只会照着铜钱鬼剑一类的书留火牌。
  const step = gateStep({...s,books:fill,monsters:monsters.length,need:keep,owned:s.energy,
    rota:[0,1,2,3].map(i => s.books.reduce((n,b) => n + (b.cost[i] || 0),0)),
    energy:s.energy.map((n,i) => Math.max(0,n - keep[i]))},wait);
  if (step.action === 'book') { const b = s.books.find(x => x.id === step.id); step.point = {x:spot(b),y:b.point?.y ?? 120}; }
  // held：正在为哪些书留符能，只供复盘记录。
  return {...step,held,reason:step.reason === '堵门轮放' ? '伤害轮放' : step.reason};
}
if (typeof module !== 'undefined') module.exports = Object.assign(planStageStep,{decoyWait,phaseWait,stageEatable,STAGE_CONTROL,STAGE_EATABLE,STAGE_SCROLL,doorX});
