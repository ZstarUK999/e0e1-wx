// 主线推关（type 1）的单步决策：只看单帧快照，不读取或操作游戏，时长均为战斗秒。战场读数由 stage_reader.js 提供。
// 天书放下后按固定间隔反复出手，所以控制链是“算清目标哪一刻会断控，再放一本让首次命中落在那一刻”。
// 数值来自微信 78 版配置的满级（8 级）数据，未实战核对。快照给了 book.control 时以快照为准。
// hits：能打到的目标；width：命中宽度；lead：施放到首次命中的估计延迟。
// 改规则时更新：写进每局记录，复盘时按版本对比胜率。
const STAGE_RULES = '20261229.2';
const STAGE_CONTROL = {
  110600:{kind:'ice',time:6,every:18,width:250,lead:0.8,hits:'all'},     // 青女
  111400:{kind:'ice',time:6,every:20,width:250,lead:0.5,hits:'all'},     // 霜轮阵
  110200:{kind:'stun',time:4,every:16,width:280,lead:0.6,hits:'ground'}, // 断佛手
  110800:{kind:'stun',time:4,every:20,width:2000,lead:0.7,hits:'ground'},// 石敢当
  111200:{kind:'stun',time:4,every:12,width:2000,lead:1.8,hits:'all'},   // 风煞阵：最后一段地面也能晕
};
// 九九消寒图没有控制效果，只降减伤、上易伤。跟在控制后面，铺在被控住的怪脚下。画卷左右各约 120 内有效。
// 易伤只刷新不叠加，每轮盖约 10 秒、30 秒一轮：2 张错开半圈盖住约 65%，门口有火天书时 80% 以上，第 3 张不值。
const STAGE_SCROLL = 111800, SCROLL_REACH = 120, SCROLL_COUNT = 2, SCROLL_CYCLE = 30;
const STAGE_PUSH = [110400,110900]; // 风沙琵琶、业火幡：击退，用来打断提灯人
const DECOY = 111300;               // 遣将阵
const DECOY_CYCLE = 24, DECOY_LIFE = 8;
// 黄天令：放下后每 40 秒起一次 10 秒的龙卷，把左右各 125 内的怪拉向中心，不看控制抗性，只有霸体挡得住起手。
// 牛头将军越控抗性越高、吞生药炉抗性 60%，按用户实战经验只有黄天令控得住：4 个各差 10 秒，正好一直吸住。
const VORTEX = 111700, VORTEX_CYCLE = 40, VORTEX_TIME = 10, VORTEX_COUNT = 4, VORTEX_REACH = 125;
const VORTEX_ONLY = new Set(['牛头将军','吞生药炉']);
// 风煞阵每 12 秒把全屏的怪推回去，两仪起的风刃还会击飞约 200、不看抗击退。带了它就在门口集中控制。
// 两仪或更高最多放 2 个：3 个会把怪一直顶在 950 以右，真身和多数天书够不到。
const GALE = 111200, GALE_CYCLE = 12, GALE_AWAKENED = 111220;
// 门口落点，按各书允许的最右位置取，不超过控制中心 905。真身半宽 75，盖住 775～925，黄天令把怪吸到 905 就会撞上。
const DOOR_X = 905, DOOR = {111300:850,110200:880,110500:872};
const doorX = id => DOOR[id] ?? DOOR_X;
const OPEN_X = 500; // 没带风煞阵时，遣将阵和黄天令放半场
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

  const gale = s.books.find(b => b.id === GALE); // 带了风煞阵就堵门
  const usable = (b,keep) => !!b?.ready && !!b.point && b.cost.every((n,i) => !n || n + (keep?.[i] || 0) <= s.energy[i]);
  // 堵门时控制书都放在门口；只有目标漏到门口范围外才跟着目标放。
  const aim = (b,m) => {
    const reach = (b.control || STAGE_CONTROL[b.id])?.width/2 || SCROLL_REACH;
    return gale && Math.abs(m.x - doorX(b.id)) <= reach ? doorX(b.id) : m.x;
  };
  const cast = (b,reason,target) => ({action:'book', id:b.id, reason,
    point:target ? {x:aim(b,target), y:b.point.y} : gale ? {x:doorX(b.id), y:b.point.y} : b.point, ...(target && {target:target.uid})});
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
  // 两仪或更高放 2 个错开 6 秒，更低放 3 个错开 4 秒。
  const gales = s.galeCasts || [];
  const galeGoal = !gale ? 0 : gale.skill >= GALE_AWAKENED ? 2 : 3;
  const blowing = gales.length < galeGoal;
  const vortexGoal = !vortex ? 0 : gale || elites.some(stubborn) ? VORTEX_COUNT : 0;
  const pulling = spins.length < vortexGoal;
  const spec = b => b.control || STAGE_CONTROL[b.id];
  const reaches = (c,m) => c.hits === 'all' || (c.hits === 'air') === !!m.air;
  // 实际控制时长；免疫和霸体返回 0。时长抗性按游戏公式缩短，不低于 0.1 秒。
  const holds = (c,m) => {
    if (stubborn(m) || !reaches(c,m) || (m.armorLeft || 0) > c.lead || (c.kind === 'ice' ? m.immuneIce : m.immuneStun)) return 0;
    return Math.max(0.1, c.time * (1 - ((c.kind === 'ice' ? m.resistIce : m.resistStun) || 0)));
  };
  const left = m => Math.max(m.iceLeft || 0, m.stunLeft || 0);
  // 已放下的天书下一次命中（nextIn 含弹道时间，正在飞的也算）：能接在断控之前就不用再放一本。
  const relayed = (m,by) => (s.placed || []).some(p => {
    const c = p.control || STAGE_CONTROL[p.id];
    return c && p.nextIn <= by && Math.abs(p.x - m.x) <= c.width/2 && holds(c,m) >= 1;
  });
  const threat = m => (gale ? DOOR_THREAT : STAGE_THREAT)[stageName(m.name)] || (m.boss ? 3 : stageEatable(m) ? 1 : 2);
  const eating = covered ? monsters.filter(m => m.elite && stageEatable(m)) : [];
  // 风煞阵数量固定，由下面单独铺，不拿来临时补控。
  const controls = s.books.filter(b => spec(b) && b.id !== GALE);

  // 提灯人放技能时用击退打断，否则它会回血。
  const caster = threats.find(m => m.casting && stageName(m.name) === '提灯人' && left(m) <= 0);
  const push = caster && s.books.find(b => STAGE_PUSH.includes(b.id) && usable(b,first));
  if (push) return cast(push,'击退打断提灯人');

  if (spinning && usable(vortex) && phaseWait(spins,now,VORTEX_CYCLE,VORTEX_TIME) <= near) return cast(vortex,'先铺黄天令');
  // 已经越过龙卷中心、吸不到的，在它脚下补一个。
  const stray = monsters.find(m => stubborn(m) && m.inRange !== false && !(m.armorLeft > 0) && s.vortexes?.length &&
    s.vortexes.every(x => m.x < x - VORTEX_REACH));
  if (stray && usable(vortex)) return cast(vortex,'补黄天令',stray);

  // 前 3 个遣将阵和 4 个黄天令是堵门的底子，都吃土。没铺好之前，断佛手、石敢当这类耗土的书不能动用下一个的符能。
  const base = spinning ? vortex : missing && casts.length < Math.min(goal,3) ? decoy : pulling ? vortex : null;
  const reserve = b => b.cost[3] > 0 && base ? base.cost : first;
  let best = null, saving = null;
  for (const m of threats) {
    for (const b of controls) {
      const c = spec(b), gap = left(m) - c.lead - near;
      // 太早放会和现有控制重叠，浪费时长。允许 0.5 秒重叠换稳定接上；断控不到 1 秒就能接上时也不补。
      if (gap > 0.5 || relayed(m,Math.max(left(m),c.lead + near) + 1)) continue;
      const time = holds(c,m);
      if (time < 1) continue;
      // 同一次出手能顺带控住的其他目标也计入收益。
      let score = threats.reduce((n,o) => n + (o === m ? threat(m)*2*time :
        Math.abs(o.x - m.x) <= c.width/2 && left(o) <= c.lead + near + 0.5 ? threat(o)*holds(c,o) : 0),0);
      // 牛头将军越控抗性越高，冰冻和眩晕换着用。
      if (stageName(m.name) === '牛头将军' && m.lastControl === c.kind) score *= 0.5;
      // 没有黄天令吸着时，冻住的近身怪走不到真身跟前；眩晕不影响撞击。
      if (c.kind === 'ice' && !s.vortexes?.length && eating.some(o => Math.abs(o.x - m.x) <= c.width/2)) score *= 0.5;
      score /= Math.sqrt(b.cost.reduce((n,v) => n + v,0) || 1);
      if (usable(b,reserve(b))) { if (!best || score > best.score) best = {b,m,score}; }
      else if ((b.cd || 0) <= 3 && !(b.cost[3] > 0 && base) && (!saving || score > saving.score)) saving = {b,score};
    }
  }
  // 第一个阵最先放：开局到第一只真身出现要 12 秒左右，晚一秒就多漏一秒。
  if (missing && !casts.length && usable(decoy,first)) return cast(decoy,'第一个遣将阵');
  if (blowing && usable(gale,first) && phaseWait(gales,now,GALE_CYCLE,GALE_CYCLE/galeGoal) <= near) return cast(gale,'风煞堵门');
  if (best) return cast(best.b,left(best.m) > 0 ? '续控' : '起控',best.m);
  // 真身能接上之后先补满黄天令，把怪吸到真身上；遣将阵再往 6 个加。
  const thick = casts.length >= Math.min(goal,3);
  if (pulling && !spinning && thick && usable(vortex) && phaseWait(spins,now,VORTEX_CYCLE,VORTEX_TIME) <= near)
    return cast(vortex,'黄天令吸向真身');
  const due = missing && phaseIn <= near && !(thick && pulling);
  if (due && usable(decoy,first)) return cast(decoy,casts.length < 3 ? '遣将阵错相' : '遣将阵加厚');

  // 给马上要用的书留符能：缺的控制书，和 10 秒内要放的遣将阵。其余符能交给伤害书。
  const keep = [0,0,0,0];
  const hold = b => b.cost.forEach((n,i) => { keep[i] += n; });
  if (spinning || pulling && thick) hold(vortex);
  if (blowing) hold(gale);
  if (saving) hold(saving.b);
  else if (threats.length) {
    // 场上有要控的怪时，始终留得起一本最便宜的可用控制书续控。
    const total = b => b.cost.reduce((n,v) => n + v,0);
    const next = controls.filter(b => !(b.cost[3] > 0 && base) && (b.cd || 0) <= 5 && threats.some(m => holds(spec(b),m) >= 1))
      .sort((a,b) => total(a) - total(b))[0];
    if (next) hold(next);
  }
  if (missing && !(thick && pulling) && Math.max(decoy.cd || 0,phaseIn) <= 10) hold(decoy);
  // 消寒图：有怪被控住时铺在它脚下，最多 2 张。首轮约 5.4 秒后落花，画卷一直在场，后续轮次都能打到。
  const scroll = s.books.find(b => b.id === STAGE_SCROLL);
  if (usable(scroll,keep)) {
    const laid = s.scrolls || [];
    // 第二张等第一张走到半圈再放，两轮易伤正好接上。
    const apart = p => !(p.nextIn >= 0) || Math.abs(p.nextIn - SCROLL_CYCLE/2) <= 4;
    const held = laid.length < SCROLL_COUNT && threats.filter(m => left(m) > 0 &&
      laid.every(p => Math.abs(p.x - m.x) > SCROLL_REACH || apart(p))).sort((a,b) => threat(b) - threat(a))[0];
    if (held) return cast(scroll,'消寒图接控制',held);
  }
  // 控制书和遣将阵只由上面的规则施放。击退会把怪推离真身，也不进轮放。
  // 黄天令铺满 4 个就一直吸得住，再放只会抢遣将阵的土。
  const fill = s.books.filter(b => b.id !== DECOY && !(vortexGoal && b === vortex) && !(b.id === STAGE_SCROLL && controls.length) && !spec(b) && !STAGE_PUSH.includes(b.id));
  // 留牌、合成、鬼仆沿用堵门规则：按扣掉预留后的符能算，缺的系自然会多留牌。
  const gateStep = typeof planGateStep === 'function' ? planGateStep : require('./pve_strategy.js').planGateStep;
  const step = gateStep({...s,books:fill,monsters:monsters.length,
    energy:s.energy.map((n,i) => Math.max(0,n - keep[i]))},wait);
  return step.reason === '堵门轮放' ? {...step,reason:'伤害轮放'} : step;
}
if (typeof module !== 'undefined') module.exports = Object.assign(planStageStep,{decoyWait,phaseWait,stageEatable,STAGE_CONTROL,STAGE_EATABLE,STAGE_SCROLL,doorX});
