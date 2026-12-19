// 血月整场录制：假游戏环境下验证钩子、场次起止、差量与关键帧、几何、游标确认与卸载。
// 运行：node tools/test_season_recorder.cjs [输出events.jsonl路径]（给路径时写出供 Python 回放测试使用）
const fs = require('node:fs'), vm = require('node:vm'), assert = require('node:assert/strict');
const source = fs.readFileSync('tools/js/season_recorder.js', 'utf8');

class FakeData {
  constructor(v) { Object.assign(this, v); }
  setValue(patch) {
    for (const [k, v] of Object.entries(patch)) {
      if (this[k] instanceof Map && v && typeof v === 'object') {
        for (const [id, row] of Object.entries(v)) {
          if (row === null) this[k].delete(id); else this[k].set(id, Object.assign(this[k].get(id) || {}, row));
        }
      } else this[k] = v;
    }
  }
  toJSON() {
    const out = {};
    for (const [k, v] of Object.entries(this)) out[k] = v instanceof Map ? Object.fromEntries(v) : v;
    return out;
  }
}
const same = (a, b, m) => assert.deepEqual(JSON.parse(JSON.stringify(a)), b, m);
class Emitter { emit(cmd, msg) { this.got = (this.got || 0) + 1; return cmd; } }
// 游戏里 doReceiveMsg 被 mobx action.bound 绑到每个实例上，钩原型的 doReceiveMsg 收不到；它最后调 this.emit(cmd, msg)。
class DelegateBase extends Emitter {
  constructor() { super(); const own = DelegateBase.prototype.doReceiveMsg; this.doReceiveMsg = (msg) => own.call(this, msg); }
  doReceiveMsg(msg) { this.emit(msg.cmd, msg); return 'handled:' + msg.cmd; }
}

(async () => {
  let now = 1_700_000_000_000, ticks = [];
  const clock = { get serverTime() { return now + 500; } };  // 游戏的 serverTime 随本机时钟走
  const war = new FakeData({ id: 'W1', seasonId: 3, bTimeId: 71, bfId: 9, groupId: 2, startTime: now, endTime: now + 3600e3,
    battleType: 7, moveInfos: new Map(),
    buildings: new Map([['B1', { id: 'B1', bType: 4, position: { x: 3, y: 2 }, ownerId: 0, curHP: 100, maxHP: 100, members: {} }]]),
    legions: new Map([['L1', { id: 'L1', name: '甲', score: 0 }], ['L2', { id: 'L2', name: '乙', score: 0 }]]),
    roles: new Map([['R1', { id: 'R1', lId: 'L1', name: '我', state: 1, position: { x: 1, y: 1 }, score: 0, killRoleNum: 0, dieNum: 0, killGuardNum: 0 }],
                    ['R2', { id: 'R2', lId: 'L2', name: '敌', state: 1, position: { x: 5, y: 5 }, score: 0, killRoleNum: 0, dieNum: 0, killGuardNum: 0 }]]) });
  const sourceMap = { widthCnt: 3, heightCnt: 2, mapResId: 'map02/map02c', dataMesh: [[1, 1], [0, 1], [1, 0]],
    navMesh: [[1, 1], [0, 1], [1, 0]], getGidTypeByXY: (x, y) => (x === 2 && y === 0 ? 4 : 0) };
  const seasonModule = { enteredMapId: '', getSeasonMap: () => ({ sourceMap }),
    getSeasonMapMyRole: () => war.roles.get('R1'), getBloodMoonBattleName: () => '突围赛' };
  const modules = {
    'chunks:///_virtual/date-util.ts': { default: clock },
    'chunks:///_virtual/configs.ts': { SeasonBattleTimeCfg: { getById: id => id === 71 ? { battleType: 7, group: 1, mapResId: 'map02/map02c', buildId: 5, seasonBattleId: 0, legionNum: 8 } : null } },
    'chunks:///_virtual/o4e-core.mjs': { DelegateBase },
  };
  const ctx = { console, Map, Set, Date: class extends Date { static now() { return now; } }, Math, JSON, Promise, ArrayBuffer, Uint8Array, DataView, Object, Array, String, Number,
    isFinite, setInterval: fn => { ticks.push(fn); return ticks.length; }, clearInterval() {},
    System: { import: async name => modules[name] }, seasonModule, SEASON_MAP: war };
  ctx.globalThis = ctx;
  const originalSet = FakeData.prototype.setValue, originalEmit = Emitter.prototype.emit;
  await vm.runInNewContext('(async()=>{' + source + '})()', ctx);
  const rec = ctx.e0e1SeasonRecorder;
  assert.ok(rec, 'recorder exported');
  assert.equal(rec.status().recording, false);
  assert.equal(DelegateBase.prototype.emit.__e0e1Recorder, true, 'message hook installed');

  // 未开录制：进图也不录
  seasonModule.enteredMapId = 'W1';
  ticks[0]();
  assert.equal(rec.status().recording, false);

  let status = await rec.configure({ enabled: true });
  assert.equal(status.recording, true, JSON.stringify(status.lastError));
  assert.equal(status.session.geometry, true);
  const delegate = new DelegateBase();

  // 差量：行军、击杀、占领
  now += 1000;
  war.setValue({ moveInfos: { R1: { id: 'R1', from: { x: 1, y: 1 }, to: { x: 3, y: 2 }, start: (now) / 1000, arrive: (now + 4000) / 1000 } },
                 roles: { R1: { state: 2 } } });
  assert.equal(delegate.doReceiveMsg({ cmd: 'season_gzipresp', time: now, rawData: { data: new Uint8Array([1, 2, 3, 250]) } }), 'handled:season_gzipresp');
  now += 4000;
  war.setValue({ roles: { R1: { state: 3, position: { x: 3, y: 2 }, killRoleNum: 1, score: 30 }, R2: { state: 4, dieNum: 1 } },
                 moveInfos: { R1: null } });
  delegate.doReceiveMsg({ cmd: 'season_notifybattleend', time: now, rawData: { winner: 'R1', loser: 'R2' } });
  delegate.doReceiveMsg({ cmd: 'login_resp', time: now, rawData: { x: 1 } });  // 非血月消息不录
  now += 2000;
  war.setValue({ buildings: { B1: { ownerId: 'L1', curHP: 60 } }, legions: { L1: { score: 120 } } });

  let pulled = rec.pull({});
  const kinds = pulled.events.map(e => e.kind);
  same(kinds.slice(0, 3), ['session', 'keyframe', 'geometry']);
  assert.equal(kinds.filter(k => k === 'patch').length, 3);
  assert.equal(pulled.events.filter(e => e.kind === 'msg').length, 2, 'only season_* messages');
  const gz = pulled.events.find(e => e.cmd === 'season_gzipresp');
  assert.equal(gz.raw, 'AQID+g==', 'gzip bytes kept as base64');
  const meta = JSON.parse(pulled.events[0].data);
  assert.equal(meta.warId, 'W1'); assert.equal(meta.cfg.mapResId, 'map02/map02c'); assert.equal(meta.battleName, '突围赛');
  assert.equal(meta.self.roleId, 0, 'role id is numeric-coerced'); // FakeData id 'R1' is not numeric
  const geo = JSON.parse(pulled.events[2].data);
  same(geo.dataMesh, ['11', '01', '10']); same(geo.buildingTiles, [[2, 0, 4]]);
  assert.ok(pulled.events.every(e => e.st > 0), 'server time stamped');
  const all = pulled.events.slice();

  // 确认游标：只有同实例的 ack 生效
  rec.pull({ ack: pulled.seq, instance: 'other' });
  assert.equal(rec.status().buffered, all.length, 'foreign ack ignored');
  const partial=rec.pull({ack:all[1].seq,instance:pulled.instance});
  assert.equal(partial.events[0].seq,all[2].seq);
  assert.equal(partial.bufferedBytes,all.slice(2).reduce((n,e)=>n+e.size,0));
  assert.equal(rec.pull({ack:all[1].seq,instance:pulled.instance}).buffered,all.length-2);
  pulled = rec.pull({ ack: pulled.seq, instance: pulled.instance });
  assert.equal(pulled.events.length, 0); assert.equal(rec.status().buffered, 0);

  // 定时关键帧
  now += 300001; ticks[0]();
  pulled = rec.pull({});
  assert.equal(pulled.events.at(-1).kind, 'keyframe'); assert.equal(pulled.events.at(-1).reason, 'interval');
  all.push(...pulled.events);

  // 离图收尾：结束关键帧 + end
  seasonModule.enteredMapId = ''; now += 1000; ticks[0]();
  pulled = rec.pull({ ack: all.at(-1).seq, instance: pulled.instance });
  same(pulled.events.map(e => e.kind), ['keyframe', 'end']);
  assert.equal(pulled.events[1].reason, 'left');
  all.push(...pulled.events);
  assert.equal(rec.status().recording, false);

  // 钩子异常不影响游戏：游戏对象无法序列化时原函数照常执行
  seasonModule.enteredMapId = 'W1'; ticks[0]();
  const cyclic = {}; cyclic.self = cyclic;
  war.setValue({ odd: cyclic });
  assert.equal(war.odd, cyclic);
  assert.ok(rec.status().lastError, 'error noted');

  // 卸载还原
  rec.detach();
  assert.equal(DelegateBase.prototype.emit, originalEmit);
  assert.equal(Object.prototype.hasOwnProperty.call(DelegateBase.prototype, 'emit'), false);
  assert.equal(war.setValue, originalSet);
  assert.equal(Object.prototype.hasOwnProperty.call(war, 'setValue'), false);

  if (process.argv[2]) fs.writeFileSync(process.argv[2], all.map(e => JSON.stringify(e)).join('\n') + '\n');
  console.log('season recorder ok', all.length, 'events');
})().catch(e => { console.error(e); process.exit(1); });
