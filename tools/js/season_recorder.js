// ==UserScript==
// @name 血月整场录制（只读）
// @description 血月战场里原样记录游戏收到的战场数据：开录整帧 + 每个差量包 + 定时关键帧 + 地图几何，插件按游标增量取走。
// @match *
// @run-at document-start
// @e0e1-mode runtime_toggle
// ==/UserScript//

// 只负责"录"：不发任何请求、不改游戏数据，钩子里异常一律吞掉并照常调用原函数。
// 数据入口（抖音 0.1.82 核对）：
//   · season_gzipresp 解码后走 SEASON_MAP.setValue(warInfo)，按字段合并（差量）；
//     其它消息的 rawData 也会经 DelegateBase.doReceiveMsg 合并进 SERVER_DATA.warInfo（同一对象）。
//   · 所以在 SEASON_MAP 实例上包 setValue/overrideValue/reset 就拿到全部战场差量；
//     另在 DelegateBase.prototype.emit 上记录 season_* 通知与 gzip 原始字节（doReceiveMsg 被 mobx 绑到实例上，钩原型无效）。
// 用法：插件 e0e1SeasonRecorder.configure({enabled:true}) 后自动在进图时开录、离图时收尾；
//       pull({ack}) 取走 seq>ack 的事件并丢弃 seq<=ack 的已确认事件。

await (async function () {
  var g = globalThis, VERSION = '2026-12-16-season-recorder-v3';
  var carried = null;
  if (g.e0e1SeasonRecorder) {
    if (g.e0e1SeasonRecorder.version === VERSION) return;
    try { carried = g.e0e1SeasonRecorder.detach(); } catch (e) { carried = null; }
  }

  var KEYFRAME_MS = 300000;          // 定时关键帧：便于回放跳转与核对合并
  var MAX_EVENTS = 40000;            // 缓冲上限：插件长期不取时丢弃并在下一拍补关键帧
  var MAX_BYTES = 60 * 1024 * 1024;
  var PULL_BYTES = 2 * 1024 * 1024;  // 单次取回的大致字节上限（抖音邮箱/CDP 都吃得下）

  var state = carried || { enabled: false, seq: 0, events: [], bytes: 0, session: null,
    dropped: 0, needKeyframe: false, serial: 0, lastError: null,
    instance: Date.now().toString(36) + Math.random().toString(36).slice(2, 8) };
  var lib = { clock: null, cfg: null, base: null };
  var hooks = { map: null, mapOriginals: null, proto: null, protoOriginal: null };
  var timer = null;
  var head = 0, geometryJob = null;
  function compact() {
    if (head) { state.events = state.events.slice(head); head = 0; }
  }

  function num(v, d) { var n = Number(v); return isFinite(n) ? n : (d || 0); }
  function wallNow() { return Date.now(); }
  function serverNow() { var c = lib.clock; var t = c ? num(c.serverTime) : 0; return t > 0 ? t : 0; }
  function module_() { return g.seasonModule || null; }
  function noteError(where, e) { state.lastError = { at: wallNow(), where: where, message: String(e && (e.stack || e.message) || e) }; }

  var B64 = 'ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/';
  function base64(bytes) {
    var out = '', i = 0, n = bytes.length;
    for (; i + 2 < n; i += 3) {
      var v = (bytes[i] << 16) | (bytes[i + 1] << 8) | bytes[i + 2];
      out += B64[(v >> 18) & 63] + B64[(v >> 12) & 63] + B64[(v >> 6) & 63] + B64[v & 63];
    }
    if (i < n) {
      var a = bytes[i], b = i + 1 < n ? bytes[i + 1] : 0, w = (a << 16) | (b << 8);
      out += B64[(w >> 18) & 63] + B64[(w >> 12) & 63] + (i + 1 < n ? B64[(w >> 6) & 63] : '=') + '=';
    }
    return out;
  }
  // 把游戏对象冻结成 JSON 文本：Map→对象、Set/类型数组→数组、DataBase→toJSON。
  function freeze(value) {
    return JSON.stringify(value, function (key, v) {
      if (v === null || typeof v !== 'object') return typeof v === 'bigint' ? String(v) : v;
      if (typeof Map !== 'undefined' && v instanceof Map) { var o = {}; v.forEach(function (x, k) { o[String(k)] = x; }); return o; }
      if (typeof Set !== 'undefined' && v instanceof Set) return Array.from(v);
      if (ArrayBuffer.isView && ArrayBuffer.isView(v) && !(v instanceof DataView)) return { $b64: base64(new Uint8Array(v.buffer, v.byteOffset, v.byteLength)) };
      if (typeof Date === 'function' && v instanceof Date) return v.getTime();
      return v;
    });
  }

  function push(kind, fields) {
    var s = state.session;
    if (!s) return;
    if (state.events.length-head >= MAX_EVENTS || state.bytes >= MAX_BYTES) {
      state.dropped++; state.needKeyframe = true; return;
    }
    var ev = { seq: ++state.seq, sid: s.id, kind: kind, wall: wallNow(), st: serverNow() };
    for (var k in fields) ev[k] = fields[k];
    var size = 64 + (ev.data ? ev.data.length : 0) + (ev.raw ? ev.raw.length : 0);
    ev.size = size; state.bytes += size;
    state.events.push(ev);
    return true;
  }

  // ── 钩子 ──
  function hookMap() {
    var target = g.SEASON_MAP;
    if (!target || target === hooks.map) return;
    unhookMap();
    var originals = {};
    ['setValue', 'overrideValue', 'reset'].forEach(function (name) {
      var fn = target[name];
      if (typeof fn !== 'function') return;
      originals[name] = { own: Object.prototype.hasOwnProperty.call(target, name), fn: fn };
      var wrapper = function (patch) {
        var result = fn.apply(this, arguments);
        try {
          if (state.session && this === g.SEASON_MAP) {
            if (name === 'reset') push('reset', {});
            else push(name === 'setValue' ? 'patch' : 'override', { data: freeze(patch) });
          }
        } catch (e) { noteError('map.' + name, e); }
        return result;
      };
      wrapper.__e0e1Recorder = true;
      target[name] = wrapper;
    });
    hooks.map = target; hooks.mapOriginals = originals;
  }
  function unhookMap() {
    var target = hooks.map, originals = hooks.mapOriginals;
    if (target && originals) {
      Object.keys(originals).forEach(function (name) {
        if (!target[name] || !target[name].__e0e1Recorder) return;
        if (originals[name].own) target[name] = originals[name].fn; else delete target[name];
      });
    }
    hooks.map = null; hooks.mapOriginals = null;
  }
  // 消息钩在 DelegateBase.prototype.emit 上：doReceiveMsg 被 mobx 以 action.bound 绑到每个实例上（实测钩原型收不到），
  // 而它最后统一调 this.emit(cmd, msg)。血月战场走单独的直连 WebSocketDelegate，同样继承这个 emit。
  function hookProto() {
    var base = lib.base, proto = base && base.prototype;
    if (!proto || typeof proto.emit !== 'function' || proto.emit.__e0e1Recorder) return;
    var own = Object.prototype.hasOwnProperty.call(proto, 'emit');
    var original = proto.emit;
    var wrapper = function (cmd, msg) {
      try {
        if (state.session && typeof cmd === 'string' && cmd.indexOf('season_') === 0 && msg && msg.cmd === cmd) {
          var raw = msg.rawData, fields = { cmd: cmd, time: num(msg.time) };
          if (cmd === 'season_gzipresp' && raw && raw.data && ArrayBuffer.isView(raw.data)) {
            fields.raw = base64(new Uint8Array(raw.data.buffer, raw.data.byteOffset, raw.data.byteLength));
          } else if (raw !== undefined) fields.data = freeze(raw);
          push('msg', fields);
          if (cmd === 'season_notifyseasonbattlesettlement') state.session.settled = wallNow();
        }
      } catch (e) { noteError('emit', e); }
      return original.apply(this, arguments);
    };
    wrapper.__e0e1Recorder = true;
    proto.emit = wrapper;
    hooks.proto = proto; hooks.protoOriginal = original; hooks.protoOwn = own;
  }
  function unhookProto() {
    if (hooks.proto && hooks.proto.emit && hooks.proto.emit.__e0e1Recorder) {
      if (hooks.protoOwn) hooks.proto.emit = hooks.protoOriginal; else delete hooks.proto.emit;
    }
    hooks.proto = null; hooks.protoOriginal = null; hooks.protoOwn = false;
  }

  async function loadLibs() {
    if (!g.System) return false;
    try { if (!lib.clock) lib.clock = (await g.System.import('chunks:///_virtual/date-util.ts')).default; } catch (e) { noteError('lib.clock', e); }
    try { if (!lib.cfg) lib.cfg = await g.System.import('chunks:///_virtual/configs.ts'); } catch (e) { noteError('lib.cfg', e); }
    try { if (!lib.base) lib.base = (await g.System.import('chunks:///_virtual/o4e-core.mjs')).DelegateBase; } catch (e) { noteError('lib.o4e', e); }
    return true;
  }

  // ── 场次元数据与地图几何 ──
  function battleMeta(map) {
    var m = module_(), me = null, cfg = null, name = '';
    try { me = m && typeof m.getSeasonMapMyRole === 'function' ? m.getSeasonMapMyRole() : null; } catch (e) { me = null; }
    try { var table = lib.cfg && lib.cfg.SeasonBattleTimeCfg; cfg = table && table.getById ? table.getById(num(map.bTimeId)) : null; } catch (e) { cfg = null; }
    try { name = m && typeof m.getBloodMoonBattleName === 'function' && cfg ? String(m.getBloodMoonBattleName(cfg) || '') : ''; } catch (e) { name = ''; }
    return {
      warId: String(map.id || ''), seasonId: num(map.seasonId), bTimeId: num(map.bTimeId), bfId: num(map.bfId),
      groupId: num(map.groupId), startTime: num(map.startTime), endTime: num(map.endTime),
      battleType: num(map.battleType), secondary: !!map.secondary,
      cfg: cfg ? { battleType: num(cfg.battleType), group: num(cfg.group), mapResId: cfg.mapResId || '',
                   buildId: num(cfg.buildId), seasonBattleId: num(cfg.seasonBattleId), legionNum: num(cfg.legionNum) } : null,
      battleName: name,
      self: me ? { roleId: num(me.id), legionId: num(me.lId), name: String(me.name || '') } : null
    };
  }
  function* captureGeometry() {
    var m = module_(), scene = null;
    try { scene = m && typeof m.getSeasonMap === 'function' ? m.getSeasonMap() : null; } catch (e) { return null; }
    var src = scene && scene.sourceMap;
    var w = num(src && src.widthCnt), h = num(src && src.heightCnt);
    if (!src || w <= 0 || h <= 0 || !Array.isArray(src.dataMesh)) return null;
    var walk = [], nav = [], tiles = [];
    for (var x = 0; x < w; x++) {
      var a = '', b = '';
      for (var y = 0; y < h; y++) {
        a += src.dataMesh[x] && src.dataMesh[x][y] ? '1' : '0';
        b += src.navMesh && src.navMesh[x] && src.navMesh[x][y] ? '1' : '0';
        var type = 0;
        try { type = typeof src.getGidTypeByXY === 'function' ? num(src.getGidTypeByXY(x, y)) : 0; } catch (e) { type = 0; }
        if (type) tiles.push([x, y, type]);
      }
      walk.push(a); nav.push(b);
      if ((x+1)%8===0) yield;
    }
    var tileW = 0, tileH = 0;
    var links = [];
    try {
      (src.objects || []).forEach(function (o) {
        if (o && o.linkPoints) links.push({ name: String(o.name || ''), linkPoints: String(o.linkPoints) });
      });
    } catch (e) { links = []; }
    try { tileW = num(src.tileWidth); tileH = num(src.tileHeight); } catch (e) { tileW = tileH = 0; }
    var stagger = null;
    try { stagger = typeof src._detectOddStaggerDown === 'function' ? !!src._detectOddStaggerDown() : null; } catch (e) { stagger = null; }
    return { mapResId: String(src.mapResId || ''), width: w, height: h, dataMesh: walk, navMesh: nav,
             buildingTiles: tiles, oddStaggerDown: stagger, tileUiOffsetY: num(src.tileUiOffsetY),
             tileW: tileW, tileH: tileH, links: links };
  }

  function stepGeometry(job) {
    if (geometryJob!==job || state.session!==job.session) return;
    try {
      var start=wallNow(), part;
      do {
        part=job.iterator.next();
        if (part.done) {
          geometryJob=null;
          if (part.value && push('geometry',{data:JSON.stringify(part.value)})) job.session.geometry=true;
          return;
        }
      } while (wallNow()-start<2 || typeof setTimeout!=='function');
      setTimeout(function(){stepGeometry(job);},0);
    } catch(e) { geometryJob=null; noteError('geometry',e); }
  }
  function keyframe(reason) {
    var map = g.SEASON_MAP;
    if (!map || !state.session) return;
    try {
      var body = typeof map.toJSON === 'function' ? map.toJSON() : map;
      if(push('keyframe', { reason: reason, data: freeze(body) })){
        state.session.lastKeyframe = wallNow(); state.needKeyframe = false;
      }
    } catch (e) { noteError('keyframe', e); }
  }

  function begin(map) {
    var meta = battleMeta(map);
    state.session = { id: 'S' + wallNow().toString(36) + '-' + (++state.serial), warId: meta.warId,
      startedAt: wallNow(), lastKeyframe: 0, geometry: false, settled: 0, endReason: '' };
    push('session', { data: freeze(meta), version: VERSION });
    keyframe('start');
  }
  function finish(reason) {
    var s = state.session;
    if (!s) return;
    if (reason !== 'disabled' || g.SEASON_MAP) keyframe('end');
    push('end', { reason: reason, settled: s.settled || 0 });
    geometryJob=null;s.endReason = reason; state.session = null;
  }

  function tick() {
    try {
      hookMap(); hookProto();
      var m = module_(), map = g.SEASON_MAP, war = m && m.enteredMapId ? String(m.enteredMapId) : '';
      var s = state.session;
      if (s) {
        if (!state.enabled) finish('disabled');
        else if (!war || war !== s.warId) finish(war ? 'switched' : 'left');
        else if (map && String(map.id || '') !== s.warId) finish('map_replaced');
      }
      s = state.session;
      if (!s && state.enabled && war && map && String(map.id || '') === war &&
          ((map.roles && map.roles.size) || (map.buildings && map.buildings.size))) begin(map);
      s = state.session;
      if (!s) return;
      if (!s.geometry && !geometryJob && state.bytes<MAX_BYTES) {
        geometryJob={session:s,iterator:captureGeometry()};stepGeometry(geometryJob);
      }
      if (state.needKeyframe || wallNow() - s.lastKeyframe >= KEYFRAME_MS) keyframe(state.needKeyframe ? 'gap' : 'interval');
    } catch (e) { noteError('tick', e); }
  }

  function summary() {
    var s = state.session;
    return { ok: true, version: VERSION, instance: state.instance, enabled: state.enabled, recording: !!s,
      session: s ? { id: s.id, warId: s.warId, startedAt: s.startedAt, geometry: s.geometry, settled: s.settled } : null,
      buffered: state.events.length-head, bufferedBytes: state.bytes, seq: state.seq, dropped: state.dropped,
      hooks: { map: !!hooks.map, msg: !!hooks.proto }, lastError: state.lastError };
  }

  var api = {
    version: VERSION,
    configure: async function (args) {
      await loadLibs();
      state.enabled = !!(args && args.enabled);
      tick();
      return summary();
    },
    status: function () { return summary(); },
    pull: function (args) {
      // 游标只对同一个录制实例有效：脚本重建后旧游标不能误删新事件。
      var ack = args && args.instance === state.instance ? num(args.ack, 0) : 0;
      if (ack > 0) {
        while(head<state.events.length && state.events[head].seq<=ack){
          state.bytes-=state.events[head].size;
          state.events[head++]=null;
        }
        if(head>=1024 || head===state.events.length)compact();
      }
      var out = [], size = 0;
      for (var j = head; j < state.events.length; j++) {
        if (out.length && size + state.events[j].size > PULL_BYTES) break;
        out.push(state.events[j]); size += state.events[j].size;
      }
      var result = summary();
      result.events = out; result.more = out.length < state.events.length-head;
      return result;
    },
    stop: function () { finish('stopped'); return summary(); },
    detach: function () {
      geometryJob=null;compact();
      if (timer) { clearInterval(timer); timer = null; }
      unhookMap(); unhookProto();
      return state;
    }
  };

  await loadLibs();
  g.e0e1SeasonRecorder = api;
  timer = setInterval(tick, 1000);
  tick();
})();
