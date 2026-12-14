// ==UserScript==
// @name 血月战场·战旗探测／赶路／挑战／隐匿行军显示
// @description 读取已同步的旗帜、行军和队列数据；显示隐匿玩家头像及原生行军路线；赶路、UI触发挑战与撤离走游戏原生界面按钮；提前量循环挑战直接调用游戏接口。
// @match *
// @run-at document-start
// @e0e1-mode runtime_toggle
// ==/UserScript//

// 说明：本脚本以语句形式直接执行（e0e1 的注入包装是 async 函数，可直接使用 await）。
// 用法：GUI 血月战场页点「启用」；CLI 用
//   python tools/cdp_inject.py --port 62000 --toggle tools/js/season_bloodmoon.js
//
// 边界（与 血月调查与插件设计.md 一致）：
//   · 只读：不改写角色状态；赶路按配置间隔请求，剩余低于8秒停止。
//   · 攻击按实时资格持续发送，回包独立记录；超时或异常不阻塞后续攻击。
//   · 仅显示客户端已同步数据，不改角色状态；提前窗口允许请求，由服务端判定开战资格。

await (async function () {
  var g = globalThis, VERSION = '2026-12-14-bloodmoon-ui-trigger-v39', restored = null;
  if (g.e0e1Season) {
    if (g.e0e1Season.version === VERSION) return;
    var previous = await g.e0e1Season.diagnose();
    if (!previous.ok || previous.pending || previous.outstanding || previous.uncertain)
      throw new Error('旧血月脚本仍有在途操作或结果未知，暂不升级，请等待完成或核实后复位');
    var begin = (previous.trace || []).find(function (row) { return row.step === 'diagnose.begin'; });
    if (!begin || !begin.values) throw new Error('旧血月计数无法核实，不重置次数，请重新进入游戏后加载');
    restored = begin.values;
    await g.e0e1Season.stop();
    if (g.e0e1Season.detachBattleObserver) g.e0e1Season.detachBattleObserver();
  }

  var lib = {};
  var actionTrace = null, serial = 0;
  function trace(step, values) {
    var waitingForRole = step === 'branch.stop' && values.status === 'unavailable' &&
      (values.message === '当前没有自己的战场角色' || values.message === '当前没有自己的战场角色（可能还未入场）');
    if (waitingForRole && !actionTrace) return;
    // Freeze before awaiting: later map sync must not rewrite earlier evidence.
    var snapshot;
    try { snapshot = JSON.parse(JSON.stringify(values || {})); }
    catch (e) { snapshot = { serializationError: String(e), fields: Object.keys(values || {}) }; }
    var row = { step: step, at: Date.now(), values: snapshot };
    if (actionTrace) actionTrace.push(row);
    if (waitingForRole) return;
    if(/^(automationEvents|voiceSnapshot)\.(begin|end)$/.test(step))return;
    // Realtime detail is batched back to the file logger, never spammed through console events.
    if(automation && (automation.config || /^attack\.packet/.test(step))){
      automationEvent('debug_trace',{step:step,values:snapshot},/exception/.test(step)?'ERROR':'DEBUG');
      return;
    }
    if (!/^(candidates|march|flags|diagnose|automationEvents|voiceSnapshot)\.(begin|end)$/.test(step)) {
      try { g.console.info('[bloodmoon]', JSON.stringify(row)); } catch (e) { }
    }
  }
  function traceException(step, error, values) {
    trace(step, { error: String(error), stack: error && error.stack, context: values || {} });
  }
  function exportCall(name, fn) {
    return async function (args) {
      var mutating = name === 'speedUp' || name === 'attack';
      var ownTrace = [], id = ++serial;
      // A concurrent read must not replace the in-flight action's trace.
      if (!actionTrace) actionTrace = ownTrace;
      trace(name + '.begin', { id: id, args: args || {}, pending: state.pending,
        uncertain: state.uncertain, outstanding: state.outstanding,
        lastAttackAt: state.lastAttackAt, marchKey: state.marchKey, speedTimes: state.speedTimes, battles: state.battles,
        lastSpeedAt: state.lastSpeedAt, finalSpeedAttempted: state.finalSpeedAttempted,
        systemPresent: !!g.System, uiPresent: !!g.UIManager, rolePresent: !!g.ROLE,
        modulePresent: !!g.seasonModule, warId: g.seasonModule && g.seasonModule.enteredMapId });
      var result;
      try { result = await fn(args); }
      catch (e) {
        trace(name + '.exception', { message: String(e), stack: e && e.stack });
        result = bad(String(e), name === 'attack' ? 'unavailable' : (mutating ? 'uncertain' : 'unavailable'));
      }
      // Read results already cross the bridge once. Do not deep-copy the whole
      // queue/flag roster into its own trace on every high-frequency poll.
      trace(name + '.end', { id: id, result: mutating ? result : {
        ok: result.ok, status: result.status, message: result.message,
        attackCount: result.attack && result.attack.length,
        defenseCount: result.defense && result.defense.length,
        groupCount: result.groups && result.groups.length
      } });
      if (name === 'attack') result.request_sent = result.request_sent === true;
      else if (mutating) result.request_sent = !!state.dispatched;
      result.trace = ownTrace.slice();
      if (actionTrace === ownTrace) actionTrace = null;
      return result;
    };
  }
  var state = {
    lastSpeedAt: restored ? num(restored.lastSpeedAt) : 0,
    finalSpeedAttempted: restored ? !!restored.finalSpeedAttempted : false,
    lastAttackAt: restored ? num(restored.lastAttackAt) : 0,
    attackSeq: 0,
    attackWave: 0,
    attackScope: '',
    lastBattleIdentity: '',
    countedBattleKeys: {},
    attackRequests: [],
    attackLatencySamples: [],
    latestTargetRequest: {},
    lastAttackRejection: null,
    dispatched: false,
    markError: null,
    outstanding: 0,
    pending: false,        // 仅用于赶路动作；攻击在途请求不占用此锁。
    uncertain: false,      // 赶路结果未知标记；不阻止实时校验后的新攻击。
    marks: [],             // 已挂的「隐匿中」节点
    markTimer: null,
    speedTimes: restored ? num(restored.speedTimes) : 0,         // 本次行军已成功加速次数
    marchKey: restored ? String(restored.marchKey || '') : '',          // 当前行军标识，变了就重置计数
    battles: restored ? num(restored.battles) : 0             // 本轮自动攻击已发起场次
  };

  function log(m) { try { g.console.info('[plugin.ui]', String(m)); } catch (e) { } }
  function bad(message, status) { if (status === 'uncertain') state.uncertain = true; trace('branch.stop', {status: status || 'unavailable', message: String(message)}); return { ok: false, status: status || 'unavailable', message: String(message) }; }
  function done(payload) { var out = { ok: true, status: 'ok' }; for (var k in (payload || {})) out[k] = payload[k]; return out; }
  function chunk(name) { return g.System.import('chunks:///_virtual/' + name); }

  async function libs() {
    if (!g.System || !g.ROLE) throw new Error('游戏尚未就绪');
    if (!lib.cc) lib.cc = await g.System.import('cc');
    if (!lib.defs) lib.defs = await chunk('define-index.ts');
    if (!lib.data) lib.data = await chunk('configs.ts');
    if (!lib.helper) lib.helper = (await chunk('role-helper.ts')).roleHelper;
    if (!lib.uiConfig) lib.uiConfig = (await chunk('ui-common-cfg.ts')).CommonUICfgId;
    if (!lib.uiConfig || typeof lib.helper.getItemCount !== 'function') throw new Error('游戏UI配置或道具接口未就绪');
    if (!lib.manager) lib.manager = (await chunk('service-manager.ts')).ServiceManager.ins;
    if (!lib.signalMod) lib.signalMod = await chunk('season-map-signal.ts');
    bindBattleObserver();
    if (!lib.cellType) lib.cellType = (await chunk('season-queue-detail-role-cell.ts')).SeasonQueueDetailRoleCell;
    if (!lib.opCellType) lib.opCellType = (await chunk('season-op-queue-cell.ts')).SeasonOpQueueCell;
    return lib;
  }

  // Packet responses never control the scanner. Real role/map state does.
  function detachBattleObserver() {}
  function bindBattleObserver() {}

  function module_() { return g.seasonModule || null; }
  function mapData() {
    var m = module_();
    if (m && typeof m.getSeasonMapData === 'function') {
      try { var d = m.getSeasonMapData(); if (d) return d; } catch (e) { traceException('mapData.exception', e); }
    }
    return g.SEASON_MAP || null;
  }
  function myRole() {
    var m = module_();
    if (m && typeof m.getSeasonMapMyRole === 'function') {
      try { var r = m.getSeasonMapMyRole(); if (r) return r; } catch (e) { traceException('myRole.exception', e); }
    }
    return null;
  }
  function each(mapLike, fn) {
    if (!mapLike) return;
    if (typeof mapLike.forEach === 'function') { mapLike.forEach(fn); return; }
    for (var k in mapLike) { if (Object.prototype.hasOwnProperty.call(mapLike, k)) fn(mapLike[k], k); }
  }
  function num(v, d) { var n = Number(v); return isFinite(n) ? n : (d || 0); }

  async function serverNow(strict) {
    try {
      if (!lib.clock) lib.clock = (await chunk('date-util.ts')).default;
      var clock = lib.clock;
      if (clock && Number(clock.serverTime) > 0) return Number(clock.serverTime);
    } catch (e) { trace('clock.exception', { strict: !!strict, message: String(e), stack: e && e.stack }); }
    if (strict) return 0;
    return Date.now();
  }

  function flagConfig(id) {
    var m = module_();
    try {
      var data = m && m.seasonBattleFlagData;
      var cfg = data && typeof data.getFlagConfig === 'function' ? data.getFlagConfig(id) : null;
      return cfg || null;
    } catch (e) { traceException('flagConfig.exception', e, {flagId:id}); return null; }
  }
  function flagName(id) {
    var cfg = flagConfig(id);
    if (cfg && cfg.name) return String(cfg.name);
    if (!num(id)) return '';
    return '#' + id;
  }
  function flagNote(id) {
    var cfg = flagConfig(id);
    if (!cfg) return '';
    var bits = [];
    if (cfg.restraint) bits.push('克' + flagName(cfg.restraint));
    if (cfg.beRestraint) bits.push('弱' + flagName(cfg.beRestraint));
    return bits.join(' ');
  }
  function isStealth(role) {
    try {
      var ext = role && role.ext;
      var v = ext && typeof ext.get === 'function' ? ext.get(4) : (ext ? ext[4] : 0);
      return parseInt(v, 10) > 0;
    } catch (e) { traceException('stealth.exception', e, {roleId:role && role.id}); return false; }
  }
  function stateName(s) {
    return { 0: '未入场', 1: '待命', 2: '行军', 3: '战斗', 4: '阵亡', 5: '观战' }[num(s, 0)] || ('状态' + s);
  }
  function constants() {
    try { return (lib.data && lib.data.SeasonConstantCfg && lib.data.SeasonConstantCfg.config) || null; } catch (e) { traceException('constants.exception', e); return null; }
  }
  function openUI(id) {
    var cfg = lib.uiConfig && lib.uiConfig[id];
    return cfg && g.UIManager && g.UIManager.ins ? g.UIManager.ins.findOpen(cfg) : null;
  }
  function openSeasonMap() {
    var map=openUI('SeasonMapUI'), node=map?.node;
    return map && node?.isValid!==false && node?.active!==false && node?.activeInHierarchy!==false ? map : null;
  }
  function openBattlefield() {
    return module_()?.enteredMapId ? openSeasonMap() : null;
  }
  function activeBattleRole(role) {
    return role && [1,2,3].includes(num(role.state));
  }
  var battleWindow=null;
  function battlefieldPhase() {
    var m=module_();
    if(!openBattlefield() || m.isPureWatcher?.()){battleWindow=null;return 'closed';}
    if(typeof m.getSeasonBattleDisplayBattleStartTime!=='function' ||
       typeof m.getSeasonBattleFormalBattleStartTime!=='function')return 'battle';
    var now=num(lib.clock?.serverTime);
    if(!now)return 'closed';
    if(!battleWindow || battleWindow.module!==m || battleWindow.war!==m.enteredMapId){
      var data=mapData(), bTimeId=num(data?.bTimeId);
      if(!bTimeId || (data.id && String(data.id)!==String(m.enteredMapId)))return 'closed';
      var opens=num(m.getSeasonBattleDisplayBattleStartTime(bTimeId));
      var starts=num(m.getSeasonBattleFormalBattleStartTime(bTimeId));
      if(opens<=0 || starts<opens)return 'closed';
      battleWindow={module:m,war:m.enteredMapId,opens:opens,starts:starts,ends:num(data.endTime)};
    }
    if(now<battleWindow.opens || (battleWindow.ends>0 && now>=battleWindow.ends))return 'closed';
    return now<battleWindow.starts?'preentry':'battle';
  }

  async function directRequest(name, params) {
    var fn = lib.defs.SeasonService && lib.defs.SeasonService[name];
    if (typeof fn !== 'function' || !lib.manager || typeof lib.manager.service !== 'function')
      throw new Error('游戏请求接口尚未就绪：' + name);
    state.dispatched = true; state.outstanding++;
    trace('rpc.sent', {method:name, params:params});
    var pending;
    try { pending = Promise.resolve(lib.manager.service(fn, params)); }
    catch (e) { state.outstanding--; throw e; }
    var settled = pending.then(function(value){state.outstanding--;return value;},
      function(error){state.outstanding--;throw error;});
    var value = await new Promise(function(resolve,reject){
      var timer=setTimeout(function(){reject(new Error('请求超时，结果未知'));},8000);
      settled.then(function(value){clearTimeout(timer);resolve(value);},
        function(error){clearTimeout(timer);reject(error);});
    });
    trace('rpc.settled', {method:name, value:value});
    return {called:true,settled:true,count:1,error:'',value:value};
  }

  function checkReceipt(receipt, label) {
    if (!receipt.called || !receipt.settled || receipt.count !== 1 || receipt.error)
      return bad(label + '请求没有唯一明确回执：' + JSON.stringify(receipt), 'uncertain');
    var value = receipt.value;
    if (!value || !Object.prototype.hasOwnProperty.call(value, 'err'))
      return bad(label + '回执格式未核实', 'uncertain');
    if (value.err) return bad(label + '被拒绝：' + JSON.stringify(value.err), 'rejected');
    if (value.err !== null) return bad(label + '成功标志未核实', 'uncertain');
    return null;
  }

  function marchIdentity(m, me, move) {
    if (!me || num(me.state) !== 2) return '';
    if (!move) return state.marchKey;
    // arrive changes after speed-up; start may also be supplied by a later sync.
    // Retain the budget until an idle state or a different route is observed.
    return [m.enteredMapId, me.id, move.to && move.to.x, move.to && move.to.y].join(':');
  }
  function syncMarch(m, me, move) {
    var key = marchIdentity(m, me, move);
    if (key !== state.marchKey) {
      trace('march.budget', { previous: state.marchKey, next: key, previousTimes: state.speedTimes,
        start: move && move.start, arrive: move && move.arrive });
      state.marchKey = key; state.speedTimes = 0; state.finalSpeedAttempted = false;
    }
    return key;
  }

  // ── 只读：战旗探测 ──

  function groupsFromMap(data) {
    var roles = data && data.roles, legions = data && data.legions, byLegion = new Map();
    each(roles, function (role) {
      if (!role) return;
      var key = num(role.lId, 0);
      if (!byLegion.has(key)) byLegion.set(key, []);
      byLegion.get(key).push(role);
    });
    var groups = [];
    byLegion.forEach(function (list, lid) {
      var legion = legions && typeof legions.get === 'function' ? legions.get(lid) : null;
      list.sort(function (a, b) { return num(b && b.planPower && b.planPower[0]) - num(a && a.planPower && a.planPower[0]); });
      var total = 0;
      var members = list.map(function (r) {
        total += num(r.power);
        return {
          roleId: num(r.id), name: r.name || '',
          sName: r.sName || '',
          power: Array.isArray(r.planPower) && r.planPower.length ? num(r.planPower[0]) : null,
          season_power: Array.isArray(r.planPower) && r.planPower.length > 1 ? num(r.planPower[1]) : null,
          total_power: num(r.power),
          flagId: num(r.flagId), flag: flagName(r.flagId), flagLv: num(r.flagLv),
          skillLv: num(r.flagSkillLv), state: num(r.state), stateName: stateName(r.state),
          stealth: isStealth(r), note: flagNote(r.flagId)
        };
      });
      groups.push({
        legionId: lid,
        title: (legion && (legion.name || legion.img)) || (lid > 0 ? '阴司#' + lid : '未分配'),
        power: num(legion && legion.power) || total,
        members: members
      });
    });
    groups.sort(function (a, b) { return b.power - a.power; });
    return groups;
  }

  function groupsFromPreview(m) {
    // 入场前只有报名名单（成员 roleId），没有战旗字段：如实标成「战旗未下发」。
    var preview = m && m.season_preview;
    var infos = preview && preview.legionSeason ? preview.legionSeason.bTimeInfos : null;
    if (!infos || !infos.size) return null;
    var groups = [];
    each(infos, function (info, bTimeId) {
      var ids = (info && info.members) || [];
      var members = ids.map(function (id) {
        return { roleId: num(id), name: '#' + id, power: 0, flagId: 0, flag: '未下发',
                 flagLv: 0, skillLv: 0, state: 0, stateName: '', stealth: false, note: '战旗未下发' };
      });
      groups.push({ legionId: num(bTimeId), title: '本阴司报名（bTime ' + bTimeId + '）', power: 0, members: members });
    });
    return groups;
  }

  async function playerPower(args) {
    var id = Number(args && args.roleId);
    if (!Number.isSafeInteger(id) || id <= 0) return bad('玩家ID无效');
    if (!lib.defs) lib.defs = await chunk('define-index.ts');
    var service = lib.defs.GameService;
    if (!service || typeof service.getRolePreviewInfo !== 'function') return bad('玩家资料接口尚未就绪');
    // Read-only, bounded separately from attack/speed request state.
    var reply = await new Promise(function(resolve, reject) {
      var timer = setTimeout(function() { reject(new Error('玩家战力查询超时')); }, 8000);
      Promise.resolve().then(function() { return service.getRolePreviewInfo({targetId:id}); })
        .then(function(value) { clearTimeout(timer); resolve(value); },
          function(error) { clearTimeout(timer); reject(error); });
    });
    if (!reply || reply.code !== 0 || typeof reply.getData !== 'function')
      return bad('玩家战力查询失败：' + String(reply && (reply.error || reply.code)));
    var preview = reply.getData().preview;
    if (!preview || Number(preview.id) !== id) return bad('玩家资料ID不匹配');
    var power = Number(preview.fightPower);
    if (preview.fightPower == null || !Number.isFinite(power) || power < 0)
      return bad('玩家资料未下发战力');
    return done({roleId:id, power:power});
  }

  async function flags() {
    await libs();
    var m = module_();
    if (!m) return bad('血月模块尚未初始化（未进入赛季界面）');
    var data = mapData();
    var now = await serverNow();
    var source = 'none', groups = [];
    if (data && data.roles && data.roles.size) { source = 'season_map'; groups = groupsFromMap(data); }
    else {
      var preview = groupsFromPreview(m);
      if (preview) { source = 'preview_signup'; groups = preview; }
    }
    var me = myRole();
    return done({
      source: source, server_now: now, war_id: (m && m.enteredMapId) || '',
      self: me ? { roleId: num(me.id), name: me.name || '', power: num(me.power),
                   flagId: num(me.flagId), flag: flagName(me.flagId), state: num(me.state),
                   stateName: stateName(me.state), stealth: isStealth(me) } : null,
      groups: groups
    });
  }

  // Read-only speech snapshot. March identity deliberately excludes arrive/start:
  // acceleration updates those timestamps without creating a new threat.
  var voiceRoutes = new Map(), voiceScope = '', voiceSerial = 0;
  async function voiceSnapshot() {
    if (!lib.uiConfig && g.System) lib.uiConfig=(await chunk('ui-common-cfg.ts')).CommonUICfgId;
    var inMap=!!openSeasonMap();
    if (inMap) {await libs();inMap=!!openSeasonMap();}
    var diagnostics={script_version:VERSION,map_ui:inMap,total_moves:0,active_marches:0,
      enemy_marches:0,water_marches:0,stealth_water:0,friendly_garrison:0,matched:0,skipped:{},samples:[]};
    if (!inMap) {
      voiceRoutes.clear();voiceScope='';
      diagnostics.reason='map_closed';
      return done({map_ui:false,scope:'',events:[],march_keys:[],server_now:0,diagnostics:diagnostics});
    }
    var now=await serverNow(true), phase=battlefieldPhase(), m=module_(), me=phase==='battle' && myRole();
    function skip(reason,detail){
      diagnostics.skipped[reason]=(diagnostics.skipped[reason]||0)+1;
      if(detail && diagnostics.samples.length<5)diagnostics.samples.push(Object.assign({reason:reason},detail));
    }
    inMap=!!openSeasonMap();
    if(!inMap || phase!=='battle' || !now || !activeBattleRole(me)) {
      voiceRoutes.clear();voiceScope='';
      diagnostics.map_ui=inMap;
      diagnostics.reason=!inMap?'map_closed':phase==='preentry'?'waiting_for_battle':phase!=='battle'?'war_missing':!me?'self_missing':!now?'clock_missing':'self_inactive';
      return done({map_ui:false,scope:'',events:[],march_keys:[],server_now:now,diagnostics:diagnostics});
    }
    var data=mapData();
    if(!data){
      voiceRoutes.clear();voiceScope='';
      diagnostics.reason='map_data_missing';
      return done({map_ui:false,scope:'',events:[],march_keys:[],server_now:now,diagnostics:diagnostics});
    }
    var side=typeof m.getSeasonMapMySideId==='function'?num(m.getSeasonMapMySideId()):num(me.lId);
    var scope=String(m.enteredMapId)+':'+num(me.id)+':'+side;
    if(scope!==voiceScope){voiceRoutes.clear();voiceScope=scope;}
    diagnostics.self_id=num(me.id);diagnostics.side=side;
    if(side<=0){diagnostics.reason='side_missing';return done({map_ui:true,scope:scope,events:[],march_keys:[],server_now:now,diagnostics:diagnostics});}
    var present=new Set(), events=[];
    each(data.moveInfos,function(move,key){
      diagnostics.total_moves++;
      var id=num(key)||num(move && move.id), role=data.roles && data.roles.get(id);
      if(!move || !move.to || !role || num(role.state)!==2 || num(move.arrive)<=now){skip('inactive_or_missing');return;}
      diagnostics.active_marches++;
      var signature=[move.to.x,move.to.y].join(':');
      var prior=voiceRoutes.get(id);
      if(!prior || prior.route!==signature){prior={route:signature,key:scope+':'+id+':'+(++voiceSerial)};voiceRoutes.set(id,prior);}
      present.add(id);
      // Fail closed on absent flag data: stealth alone does not imply a water flag.
      if(num(role.lId)<=0){skip('side_unknown');return;}
      if(num(role.lId)===side){skip('friendly');return;}
      diagnostics.enemy_marches++;
      if(!/水/.test(flagName(role.flagId))){skip('not_water');return;}
      diagnostics.water_marches++;
      if(!isStealth(role)){skip('water_not_stealth');return;}
      diagnostics.stealth_water++;
      var x=num(move.to.x), y=num(move.to.y);
      var building=typeof m.getBuildingDataByPos==='function'?m.getBuildingDataByPos(x,y):
        data.buildings && data.buildings.get(x+'_'+y);
      var targetDetail={enemy_id:id,enemy_name:String(role.name||id),flag_id:num(role.flagId),flag:flagName(role.flagId),target:x+'_'+y};
      if(!building || !building.members){skip('target_missing',targetDetail);return;}
      var friends=[];
      each(building.members,function(value,memberKey){
        var memberId=num(memberKey)||num(value && value.id)||num(value);
        var friend=data.roles && data.roles.get(memberId);
        if(friend && num(friend.lId)===side && (num(friend.state)===1 || num(friend.state)===3))friends.push(friend);
      });
      if(!friends.length){skip('no_friendly_garrison',targetDetail);return;}
      diagnostics.friendly_garrison++;
      function basePower(r){return r && Array.isArray(r.planPower) && r.planPower.length &&
        Number.isFinite(Number(r.planPower[0])) && Number(r.planPower[0])>=0?Number(r.planPower[0]):null;}
      var members=friends.map(function(r){return {id:num(r.id),name:String(r.name||r.id),power:basePower(r)};});
      var pos=building.position || move.to, pair=m.buildingNameMap && m.buildingNameMap.get(pos.x+'_'+pos.y);
      var display=typeof m.getBuildingDisplayNameAt==='function'?m.getBuildingDisplayNameAt(pos.x,pos.y):'';
      var match=String(display).match(/^(.*?)\s+(\d+)$/);
      var name=pair && pair[0] || match && match[1], number=pair && pair[1] || match && Number(match[2]);
      if(!name || !number || name==='目标建筑'){skip('place_name_missing',targetDetail);return;}
      diagnostics.matched++;
      events.push({key:prior.key,enemy_id:id,power:basePower(role),arrive_at:num(move.arrive),
        place_name:String(name),place_number:num(number),members:members});
    });
    voiceRoutes.forEach(function(_,id){if(!present.has(id))voiceRoutes.delete(id);});
    return done({map_ui:true,scope:scope,server_now:now,events:events,diagnostics:diagnostics,
      march_keys:Array.from(voiceRoutes.values()).map(function(row){return row.key;})});
  }

  async function voiceRoster() {
    await libs();
    var id=num(g.ROLE && g.ROLE.id), legionId=num(g.ROLE && g.ROLE.legion && g.ROLE.legion.legionId);
    if(!id || !legionId)return bad('当前角色未加入阴司或身份数据尚未就绪');
    var modules=await chunk('module-manager.ts'), base=await chunk('base-module.ts');
    var legion=modules.GET_MODULE(base.ModuleLocalType.LEGION);
    if(!legion || typeof legion.sendGetLegionInfo!=='function')return bad('本阴司完整成员接口尚未就绪');
    var info=await legion.sendGetLegionInfo(legionId);
    if(num(g.ROLE && g.ROLE.id)!==id || num(g.ROLE && g.ROLE.legion && g.ROLE.legion.legionId)!==legionId)
      return bad('查询期间角色或阴司发生变化，请重试');
    if(!info || num(info.id)!==legionId || !info.members)return bad('本阴司成员列表未返回或ID不匹配');
    var members=[];
    each(info.members,function(member,key){
      if(member && num(member.id||key)>0 && member.name)members.push({id:String(member.id||key),name:String(member.name)});
    });
    if(!members.length || num(info.memberNum)>members.length)return bad('本阴司成员列表不完整，请稍后重试');
    var places=[];
    each(lib.data && lib.data.SeasonBuildingCfg && lib.data.SeasonBuildingCfg.list,function(cfg){
      if(cfg && cfg.buildingName && places.indexOf(String(cfg.buildingName))<0)places.push(String(cfg.buildingName));
    });
    if(!places.length)return bad('建筑名称配置尚未就绪');
    return done({account:String(id)+':'+legionId,legion_id:String(legionId),members:members,places:places});
  }

  // ── 只读：行军与加速可用性 ──

  async function march(args) {
    args = args || {};
    await libs();
    var m=module_(), me=myRole(), data=mapData();
    if (!m || !me) return bad('当前没有自己的战场角色（可能还未入场）');
    var move=data && data.moveInfos && data.moveInfos.get(me.id);
    var now=await serverNow(true), conf=constants() || {};
    syncMarch(m,me,move);
    var configured=num(args.interval_seconds), cd=Number(conf.MarchSpeedUpCD);
    var interval=configured>0?configured:cd;
    var remainMs=move?num(move.arrive)-now:0;
    var finalWindow=remainMs>=8000 && remainMs<=10000;
    var cooldownUntil=state.lastSpeedAt ? state.lastSpeedAt+interval*1000 : 0;
    var item=conf.MarchSpeedUpItem, itemReady=false, itemNeed='';
    if(Array.isArray(item) && item.length>=2){
      try {itemReady=num(lib.helper.getItemCount(item[0]),-1)>=num(item[1]);}catch(e){traceException('item.exception',e);}
      itemNeed=item[0]+'×'+item[1];
    }
    var reasons=[];
    if(!now)reasons.push('服务器时钟未就绪');
    if(!isFinite(interval) || interval<0)reasons.push('加速间隔配置未就绪');
    if(num(me.state)!==2 || !move || !move.to)reasons.push('当前没有正在进行的行军');
    if(remainMs<8000)reasons.push('剩余不足8秒，不再赶路');
    if(cooldownUntil>now)reasons.push('等待赶路间隔（剩余'+Math.ceil((cooldownUntil-now)/1000)+'秒）');
    if(!itemReady)reasons.push('赶路道具不足（'+itemNeed+'）');
    if(finalWindow && state.finalSpeedAttempted)reasons.push('本次行军已尝试最后一次赶路');
    return done({war_id:m.enteredMapId,march_key:state.marchKey,server_now:now,
      self:{roleId:num(me.id),name:me.name||'',state:num(me.state),stateName:stateName(me.state)},
      move:move?{from:move.from,to:move.to,start:num(move.start),arrive:num(move.arrive),remain_ms:remainMs}:null,
      speed_up:{available:reasons.length===0,reasons:reasons,times:state.speedTimes,
        cool_down_until:cooldownUntil,interval_seconds:interval,min_remain_seconds:8,
        final_window:finalWindow,final_attempted:state.finalSpeedAttempted,item_ready:itemReady,item_need:itemNeed},
      constants:{MarchSpeedUpCD:cd,MarchSpeedUpMinTime:num(conf.MarchSpeedUpMinTime)}});
  }

  // Direct native service request; UI selection and UI's 10-second cutoff are not used.
  async function speedUp(args) {
    args=args || {};
    if(state.pending)return bad('上一条命令尚未结束','waiting');
    if(state.uncertain)return bad('前次操作结果未知，已停止自动操作','uncertain');
    state.pending=true;state.dispatched=false;
    try {
      var fresh=await march(args);
      if(args._automation_epoch!==undefined && args._automation_epoch!==automation.epoch)return {ok:false,status:'waiting',request_sent:false,message:'已停止旧的自动加速循环'};
      if(args._automation_epoch!==undefined && battlefieldPhase()!=='battle')return {ok:false,status:'waiting',request_sent:false,message:'等待血月正式开战'};
      if(!fresh.ok)return fresh;
      if(!fresh.speed_up.available)return Object.assign(bad(fresh.speed_up.reasons.join('；'),'waiting'),
        {wait_ms:Math.max(0,num(fresh.speed_up.cool_down_until)-num(fresh.server_now))});
      var limit=num(args.max_times);
      if(limit>0 && state.speedTimes>=limit)return bad('本次行军赶路已达上限','waiting');
      var fn=lib.defs.SeasonService && lib.defs.SeasonService.moveSpeedUp;
      if(typeof fn!=='function' || !lib.manager || typeof lib.manager.service!=='function')
        return bad('赶路请求接口未就绪','unavailable');
      // No await between the final state check and dispatch.
      var me=myRole(),data=mapData(),move=data && data.moveInfos && me && data.moveInfos.get(me.id);
      var now=Number(lib.clock.serverTime),remaining=move?num(move.arrive)-now:0;
      if(!me || num(me.state)!==2 || !move || !move.to || !isFinite(now) || now<=0 || remaining<8000 ||
          String(module_().enteredMapId)!==String(fresh.war_id) ||
          marchIdentity(module_(),me,move)!==fresh.march_key)return bad('发送前行军状态已变化','waiting');
      var finalAttempt=remaining<=10000;
      if(finalAttempt && state.finalSpeedAttempted)return bad('本次行军已尝试最后一次赶路','waiting');
      if(finalAttempt)state.finalSpeedAttempted=true;
      state.lastSpeedAt=now;
      trace('speed.preflight',{warId:fresh.war_id,remaining:remaining,finalAttempt:finalAttempt,
        intervalSeconds:fresh.speed_up.interval_seconds,times:state.speedTimes,limit:limit});
      if(args._automation_epoch!==undefined)automationEvent('speed_sent',{message:'发起赶路',request_seq:++automation.speedSeq,
        march_key:state.marchKey,war_id:fresh.war_id,remaining_ms:remaining,interval_seconds:fresh.speed_up.interval_seconds});
      var receipt=await directRequest('moveSpeedUp',{warId:fresh.war_id});
      var failure=checkReceipt(receipt,'赶路');
      if(failure){
        // A definite rejection consumed no successful speed-up. Recheck after
        // the configured interval; the final-window attempt is never repeated.
        if(failure.status==='rejected')return {ok:false,status:'retry_later',message:failure.message};
        return failure;
      }
      state.speedTimes++;
      return done({confirmed:true,times:state.speedTimes,mode:'direct',final_attempt:finalAttempt});
    }catch(e){return bad((e && e.message)||e,state.dispatched?'uncertain':'unavailable');}
    finally{state.pending=false;}
  }

  // ── 只读：当前节点候选 ──

  function battleTimerFor(m, me) {
    try { return num(me.state) === 3 && typeof m.getTimerByRole === 'function' ? m.getTimerByRole(me, null) : null; }
    catch (e) { traceException('battle.timer.exception', e); return null; }
  }
  function battleKey(m, me) {
    var timer = battleTimerFor(m, me);
    try {
      var battle=typeof m.seasonMapFindBattleByRoleId==='function' && m.seasonMapFindBattleByRoleId(me.id);
      if(battle && num(battle.startTime)>0)return num(battle.startTime)+':'+num(battle.tId);
    } catch(error){traceException('battle.identity.exception',error);}
    return timer && num(timer.startTime)>0 ? String(num(timer.startTime)) :
      (timer && num(timer.endTime)>0 ? 'end:'+num(timer.endTime) : '');
  }
  function latencyNow() {
    return g.performance && typeof g.performance.now==='function' ? g.performance.now() : Date.now();
  }
  function attackLatencyStats() {
    var now=latencyNow();
    state.attackLatencySamples=state.attackLatencySamples.filter(function(sample){return now-sample.at<10000;});
    var count=state.attackLatencySamples.length;
    var sum=state.attackLatencySamples.reduce(function(total,sample){return total+sample.rtt;},0);
    return {window_ms:10000,sample_count:count,mean_rtt_ms:count?sum/count:null,
      mean_one_way_ms:count?sum/count/2:null};
  }
  function effectiveAttackLead(args) {
    if(args && args.mode==='event')return 0;
    var configured=Math.max(0,Math.min(10000,num(args && args.lead_ms)));
    if(configured===0 || !args || args.dynamic_lead!==true)return configured;
    var stats=attackLatencyStats();
    return stats.sample_count ? Math.min(10000,Math.ceil(stats.mean_one_way_ms)) : configured;
  }
  function attackContext(m, me, args, now) {
    var lead = effectiveAttackLead(args), data = mapData();
    var phase = num(me.state), timer = battleTimerFor(m, me);
    var move = phase === 2 && data && data.moveInfos && data.moveInfos.get(me.id);
    var end = phase === 2 ? num(move && move.arrive) : num(timer && timer.endTime);
    var early = lead > 0 && now > 0 && end > 0 && end - now <= lead && (phase === 2 || phase === 3);
    var position = early && phase === 2 && move && move.to ? move.to : me.position;
    return {x:num(position && position.x), y:num(position && position.y), early:early, lead_ms:lead,
      kind:early ? (phase === 2 ? 'arrival' : 'battle') : '', end:end,
      battle_key:battleKey(m,me)};
  }

  async function candidates(args) {
    await libs();await serverNow(true);
    return candidateSnapshot(args || {});
  }
  function candidateSnapshot(args, currentRole) {
    var m = module_();
    if (!m) return bad('血月模块尚未初始化');
    var me = currentRole || myRole();
    if (!me) return bad('当前没有自己的战场角色');
    var clock = num(lib.clock && lib.clock.serverTime), context = attackContext(m, me, args, clock);
    var x = context.x, y = context.y;
    var snap = null;
    // Outside the lead window busy scans only need timing. Inside it build a
    // fresh queue at the destination/current node for every attempt.
    try { snap = args.compact && num(me.state) !== 1 && !context.early
      ? {attackQueue:[], defenseQueue:[]} : m.getBuildingOpSnapshot(x, y);
    } catch (e) { traceException('queue.snapshot.exception', e, {x:x,y:y}); snap = null; }
    if (!snap) return bad('当前节点没有可用的队列快照');
    var data = mapData();
    var building = null;
    try { building = data && data.buildings ? data.buildings.get(x + '_' + y) : null; } catch (e) { traceException('building.read.exception', e, {x:x,y:y}); building = null; }
    var inMembers = false;
    try { inMembers = !!(building && building.members && building.members.has && building.members.has(me.id)); } catch (e) { traceException('membership.self.exception', e, {roleId:me.id}); inMembers = false; }
    var mySide = typeof m.getSeasonMapMySideId==='function' ? num(m.getSeasonMapMySideId()) : num(me.lId);
    if (mySide<=0) mySide=num(me.lId);
    function rows(list) {
      var out = [];
      (list || []).forEach(function (item) {
        var role = item && item.role;
        if (!role) return;
        var targetMove = data && data.moveInfos && data.moveInfos.get(role.id);
        var targetLead = context.lead_ms;
        var approaching=clock>0 && num(role.state)===2 && targetMove && targetMove.to &&
          num(targetMove.to.x)===x && num(targetMove.to.y)===y && num(targetMove.arrive)>0;
        var incoming=targetLead>0 && approaching && num(targetMove.arrive)-clock<=targetLead;
        var arrivalWindow=targetLead>0 && approaching && num(role.id)!==num(me.id) &&
          !(mySide>0 && num(role.lId)===mySide)?Math.max(0,num(targetMove.arrive)-clock-targetLead):0;
        var reasons = [];
        if (num(role.id)<=0) reasons.push('无效玩家ID');
        if (num(role.id) === num(me.id)) reasons.push('自己');
        if (mySide > 0 && num(role.lId, 0) === mySide) reasons.push('同阵营');
        if (num(me.state) !== 1 && !context.early) reasons.push('自己不是待命状态');
        if (!inMembers && context.kind !== 'arrival') reasons.push('自己不在此节点驻留');
        var inBuilding = false;
        try { inBuilding = !!(building && building.members && building.members.has && building.members.has(role.id)); } catch (e) { traceException('membership.target.exception', e, {roleId:role.id}); inBuilding = false; }
        if (!inBuilding && !incoming) reasons.push('目标不在此节点驻留');
        if (!incoming && (num(role.state) === 2 || num(item.arriveAt) > clock)) reasons.push('目标正在行军');
        if (args.mode==='event' && num(role.state)!==1) reasons.push('目标不是待命状态');
        // 隐匿只作为展示信息：可见队列里的目标能不能打，仍按上面的公开资格判断。
        out.push({
          roleId: num(role.id), name: role.name || '', power: num(role.power),
          planPower: Array.isArray(role.planPower) ? num(role.planPower[0]) : 0,
          legionId: num(role.lId), flagId: num(role.flagId), flag: flagName(role.flagId),
          state: num(role.state), stateName: stateName(role.state), stealth: isStealth(role),
          arriveAt: num(item.arriveAt), attackable: reasons.length === 0, reasons: reasons,
          arrival_window_ms:arrivalWindow,incoming:!!incoming, retry_deferred:!!state.lastAttackRejection && state.lastAttackRejection.roleId===num(role.id)
        });
      });
      return out;
    }
    var battleTimer = battleTimerFor(m, me);
    var enteredBattle = observeAttackPhase(m, me, context);
    return done({
      server_now: clock, battle_end_time: battleTimer ? num(battleTimer.endTime) : 0,
      march_end_time:num(me.state)===2 ? context.end : 0, battle_key:context.battle_key,
      early_attack:context.early, early_kind:context.kind,
      effective_lead_ms:context.lead_ms, attack_latency:attackLatencyStats(),
      node: { x: x, y: y }, in_members: inMembers, self_state: num(me.state),
      self_state_name: stateName(me.state), self_power: num(me.power),
      self_plan_power: Array.isArray(me.planPower) ? num(me.planPower[0]) : 0,
      attack: rows(snap.attackQueue), defense: rows(snap.defenseQueue),
      battles: state.battles, entered_battle: enteredBattle, attack_wave: state.attackWave,
      latest_request_seq: state.attackSeq, attack_last_rejection: state.lastAttackRejection,
      attack_requests: state.attackRequests.slice(-16).map(function(row){return Object.assign({},row);})
    });
  }

  // ── 动作：正常挑战 ──

  function observeAttackPhase(m, me, context) {
    var identity = String(m.enteredMapId)+':'+num(me.id)+':'+context.x+'_'+context.y;
    var phase = num(me.state), scope = identity+':'+phase;
    if (phase===3) scope+=':'+context.battle_key;
    if (scope!==state.attackScope) {
      state.attackScope=scope;state.attackWave++;
      state.lastAttackRejection=null;
    }
    var key=phase===3 ? identity+':'+(context.battle_key || 'phase-'+state.attackWave) : '';
    var entered=!!key && key!==state.lastBattleIdentity;
    if (entered && !state.countedBattleKeys[key] && state.attackRequests.some(function(row){
      return row.warId===String(m.enteredMapId) && row.selfId===num(me.id);
    })) { state.countedBattleKeys[key]=true;state.battles++; }
    state.lastBattleIdentity=key;
    return entered;
  }

  function dispatchAttack(m, me, fresh, roleId) {
    var sentTick=latencyNow();
    var sequence=++state.attackSeq, wave=state.attackWave;
    state.lastAttackRejection=null;
    var record={request_id:String(m.enteredMapId)+':'+num(me.id)+':'+sequence,
      seq:sequence,wave:wave,warId:String(m.enteredMapId),selfId:num(me.id),roleId:roleId,
      node:fresh.node.x+'_'+fresh.node.y,sent_at:Date.now(),status:'sent',finished:false};
    state.attackRequests.push(record);
    if(state.attackRequests.length>128)state.attackRequests.shift();
    state.latestTargetRequest[roleId]=sequence;
    state.lastAttackAt=record.sent_at;
    state.outstanding++;
    var timer=setTimeout(function(){
      if(!record.finished){record.status='timeout';trace('attack.packetTimeout',record);
        if(automation && automation.config)automationEvent('challenge_timeout',{request_seq:record.seq,roleId:record.roleId,stopped:false},'WARNING');}
    },8000);
    function settle(value, error) {
      if(record.finished)return;
      record.finished=true;clearTimeout(timer);state.outstanding--;
      var late=record.status==='timeout';record.settled_at=Date.now();
      if(!error && value && Object.prototype.hasOwnProperty.call(value,'err') &&
          (value.err===null || value.err)){
        var receivedTick=latencyNow();
        record.rtt_ms=Math.max(0,receivedTick-sentTick);
        state.attackLatencySamples.push({at:receivedTick,rtt:record.rtt_ms});
        attackLatencyStats();
      }
      if(error){record.status='network_error';record.message=String(error);}
      else if(!value || !Object.prototype.hasOwnProperty.call(value,'err') || value.err===undefined){
        record.status='malformed';
      } else if(value.err){
        record.status=late?'late_rejected':'rejected';record.message=String(value.err.error || value.err.code || value.err);
        // A reply from an earlier wave/request cannot rewrite newer selection.
        if(wave===state.attackWave && sequence===state.attackSeq && state.latestTargetRequest[roleId]===sequence){
          if(sequence===state.attackSeq)state.lastAttackRejection={seq:sequence,wave:wave,roleId:roleId};
        }
      } else if(value.err===null)record.status=late?'late_accepted':'accepted';
      else record.status='malformed';
      trace('attack.packetReceipt',record);
      if(automation && automation.config && (record.status==='network_error' || record.status==='malformed'))
        automationEvent('challenge_error',{request_seq:record.seq,roleId:record.roleId,status:record.status,message:record.message,stopped:false},'ERROR');
    }
    try {
      Promise.resolve(m.startPVPBattle({targetId:roleId,warId:m.enteredMapId})).then(
        function(value){settle(value,null);},function(error){settle(null,error);});
    } catch(error){settle(null,error);}
    // This acknowledges dispatch only. It never awaits the game's response.
    return done({dispatched:true,request_sent:true,request_id:record.request_id,
      request_seq:sequence,attack_wave:wave,roleId:roleId,battles:state.battles});
  }

  async function attack(args) {
    args = args || {};
    var roleId = num(args.roleId, 0);
    if (roleId<=0) return bad('缺少有效目标 roleId', 'waiting');
    try {
      // The bridge may have taken time since Python selected the role. Read
      // one current local snapshot here; validation and dispatch below are synchronous.
      var fresh = await candidates({lead_ms:num(args.lead_ms),dynamic_lead:args.dynamic_lead===true});
      if (!fresh.ok) return fresh;
      if (fresh.entered_battle) return bad('已进入新战斗，结束本轮发送','battle_started');
      var m = module_(), me = myRole();
      if (!m || !me) return bad('当前没有可用的战场角色','waiting');
      if (typeof m.canAttack !== 'function' || typeof m.startPVPBattle !== 'function')
        return bad('原生挑战接口或资格函数不可用，未发送','unavailable');
      var x = fresh.node.x, y = fresh.node.y;
      var current = (fresh.attack || []).concat(fresh.defense || []).find(function (r) { return r.roleId === roleId; });
      var mine = num(fresh.self_plan_power) || num(fresh.self_power);
      var power = current && (num(current.planPower) || num(current.power));
      var ceiling = num(args.power_limit) > 0 ? Math.min(mine, num(args.power_limit)) : mine;
      var data = mapData(), role = data && data.roles && data.roles.get(roleId);
      if (!current || !current.attackable ||
          mine <= 0 || power <= 0 || power >= ceiling || !role || roleId===num(me.id) ||
          (fresh.early_kind !== 'arrival' && !current.incoming && !m.canAttack(x, y, role)))
        return bad('当前节点、目标资格或战力已变化，未发送', 'waiting');
      if (current.incoming && (fresh.attack || []).concat(fresh.defense || []).some(function(row){
        var p=num(row.planPower)||num(row.power);
        return !row.incoming && row.attackable && p>0 && p<ceiling;
      })) return bad('已有当前可攻击玩家，重新选敌，不锁定即将到达者', 'waiting');
      if (current.retry_deferred && (fresh.attack || []).concat(fresh.defense || []).some(function(row){
        var p=num(row.planPower)||num(row.power);
        return !row.retry_deferred && (!row.incoming || current.incoming) && row.attackable && p>0 && p<ceiling;
      })) return bad('优先尝试其他合格玩家，重新选敌', 'waiting');
      return dispatchAttack(m,me,fresh,roleId);
    } catch(error) {
      traceException('attack.preflightException',error,{roleId:roleId});
      return {ok:false,status:'unavailable',request_sent:false,message:String(error)};
    }
  }

  // Timers, selection and dispatch live entirely in the game context.
  var automation = {stream:VERSION+':'+Date.now()+':'+Math.random().toString(36).slice(2),enabled:false,epoch:0, revision:-1, controller:null, controllers:{}, config:null, attackTimer:null, speedTimer:null,
    lastAttack:-Infinity, wave:null, target:null, attackStatus:'未启用', speedStatus:'未启用',
    speedBusy:false, speedSeq:0, speedStopped:'', eventSeq:0, events:[], keys:{}, lastDebug:-Infinity};
  var controls={seq:0,ack:0,patch:{}};
  var retreat={active:false,epoch:0,timer:null,war:null,self:null,target:null,status:'未撤离',seq:0,cache:null,busy:false,attempts:0};
  function stopRetreat(reason) {
    retreat.epoch++;retreat.active=false;
    if(retreat.timer!==null)clearTimeout(retreat.timer);
    retreat.timer=null;retreat.cache=null;retreat.status=reason || '已停止撤离';
    detachRetreatSignals();
    if(eventAttackMode())queueEventAttack(true);
  }
  function mergeControls(args) {
    if(num(args.control_ack)>=controls.seq){controls.ack=controls.seq;controls.patch={};}
    var next=Object.assign({},args,{attack:Object.assign({},args.attack),speed_up:Object.assign({},args.speed_up)});
    ['attack','speed_up'].forEach(function(key){Object.assign(next[key],controls.patch[key] || {});});
    return next;
  }
  async function overlayControl(args) {
    args=args || {};
    if(!automation.enabled || !automation.config)return {ok:false,status:'unavailable',message:'血月总开关未开启'};
    var section=args.control==='speed'?'speed_up':'attack', field=args.control==='mode'?'lowest_power_first':'enabled';
    if(!['speed','attack','mode'].includes(args.control) || typeof args.value!=='boolean')
      return {ok:false,status:'unavailable',message:'悬浮窗控制参数无效'};
    if(args.control==='attack' && args.value) {
      if(!retreat.active)retreat.target=null;
    }
    controls.seq++;controls.patch[section]=Object.assign({},controls.patch[section]);
    controls.patch[section][field]=args.value;
    automationEvent('overlay_control',{seq:controls.seq,control:args.control,value:args.value});
    return await automationConfigure(Object.assign({},automation.config,{enabled:true,controller:automation.controller,
      revision:automation.revision,control_ack:controls.ack}));
  }
  function retreatRoute(m,me) {
    var data=mapData(), moving=num(me.state)===2 && data && data.moveInfos && data.moveInfos.get(me.id);
    var origin=moving && moving.to || me.position, side=typeof m.getSeasonMapMySideId==='function'?num(m.getSeasonMapMySideId()):num(me.lId);
    var scene=currentMarchScene(), source=scene && scene.sourceMap;
    if(!origin || !side || !source || typeof source.navPath!=='function')return null;
    var friendly=[],ownership=[];
    each(data && data.buildings,function(building,key){
      if(!building)return;
      ownership.push([String(building.id || key),num(building.ownerId)]);
      if(num(building.ownerId)!==side)return;
      var parts=String(key).match(/^(-?\d+)_(-?\d+)$/) || String(building.id || '').match(/^(-?\d+)_(-?\d+)$/);
      var p=building.position || (parts && {x:Number(parts[1]),y:Number(parts[2])});
      if(p && Number.isFinite(Number(p.x)) && Number.isFinite(Number(p.y)))friendly.push({x:Number(p.x),y:Number(p.y)});
    });
    var signature=JSON.stringify([origin.x,origin.y,num(me.state)===3,ownership]);
    if(retreat.cache && retreat.cache.signature===signature && retreat.cache.source===source &&
      latencyNow()-retreat.cache.at<1000)return retreat.cache.route;
    var best=null;
    friendly.forEach(function(to){
      try {
      var same=Number(origin.x)===to.x && Number(origin.y)===to.y;
      if(same && num(me.state)===3)return; // Being attacked at a friendly node still requires leaving that node.
      var path=same?[to]:source.navPath(origin.x,origin.y,to.x,to.y);
      if((!Array.isArray(path) || path.length<2) && !same && typeof source.searchProbabilityPath==='function')
        path=source.searchProbabilityPath(origin.x,origin.y,to.x,to.y);
      if(!Array.isArray(path) || !path.length || !same && path.length<2)return;
      path=path.map(function(p){return {x:Number(p.x),y:Number(p.y)};});
      if(path.some(function(p){return !Number.isFinite(p.x)||!Number.isFinite(p.y);}) ||
        path[0].x!==Number(origin.x) || path[0].y!==Number(origin.y) || path[path.length-1].x!==to.x || path[path.length-1].y!==to.y)return;
      var steps=path.length-1;
      if(!best || steps<best.steps || steps===best.steps && (to.x<best.to.x || to.x===best.to.x && to.y<best.to.y))
        best={from:{x:Number(origin.x),y:Number(origin.y)},to:to,path:path,steps:steps};
      } catch(error){automationEvent('retreat_route_error',{to:to,message:String(error)},'WARNING');}
    });
    retreat.cache={signature:signature,source:source,route:best,at:latencyNow()};
    return best;
  }
  // 撤离（UI）：待命时打开目标己方节点的建筑面板并点「行军」；行军或战斗中等到达、战斗结束信号再点。
  var retreatHooks=[];
  function detachRetreatSignals() {
    retreatHooks.forEach(function(binding){binding.signal.off(binding.fn,retreat);});
    retreatHooks=[];
  }
  function bindRetreatSignals(epoch) {
    detachRetreatSignals();
    var signals=lib.signalMod && lib.signalMod.SeasonMapInnerSignal;
    ['mySeasonRoleStateChanged','mySeasonRoleExitedBattle','marchUpdated'].forEach(function(name){
      var signal=signals && signals[name];
      if(!signal || typeof signal.on!=='function' || typeof signal.off!=='function')return;
      var fn=function(){
        if(epoch!==retreat.epoch || !retreat.active || retreat.busy)return;
        if(retreat.timer!==null){clearTimeout(retreat.timer);retreat.timer=null;}
        Promise.resolve().then(function(){retreatTick(epoch);});
      };
      signal.on(fn,retreat);retreatHooks.push({signal:signal,fn:fn});
    });
  }
  function retreatTick(epoch) {
    if(epoch!==retreat.epoch || !retreat.active || !automation.config || retreat.busy)return;
    retreat.timer=null;
    var delay=500;
    retreat.busy=true;
    uiRetreatOnce(epoch).then(function(next){if(next>0)delay=next;},function(error){
      retreat.status='撤离检查异常，继续重试';automationEvent('retreat_error',{message:String(error),stopped:false},'WARNING');
    }).then(function(){
      retreat.busy=false;
      // Local re-check only; nothing is sent until the role is idle and the native button allows marching.
      if(epoch===retreat.epoch && retreat.active)retreat.timer=setTimeout(function(){retreatTick(epoch);},delay);
    });
  }
  async function uiRetreatOnce(epoch) {
    if(battlefieldPhase()!=='battle'){stopRetreat('当前无法撤离，等待血月正式开战');return 0;}
    var m=module_(),me=myRole();
    if(!m || !me || String(m.enteredMapId)!==retreat.war || num(me.id)!==retreat.self || ![1,2,3].includes(num(me.state))) {
      stopRetreat('已离开战场、阵亡或角色状态变化，停止撤离');return 0;
    }
    var route=retreatRoute(m,me);
    if(!route){retreat.target=null;retreat.status='未找到可达的己方节点，持续查找';return 1000;}
    retreat.target=route.to;
    if(route.steps===0){
      if(num(me.state)===1){stopRetreat('已到达己方节点，撤离完成');automationEvent('retreat_arrived',{to:route.to});return 0;}
      stopRetreat('已向己方节点行军，撤离完成');
      automationEvent('retreat_marching',{to:route.to});return 0;
    }
    if(num(me.state)!==1){retreat.status='等待'+stateName(me.state)+'结束后点击行军（目标 '+route.to.x+','+route.to.y+'）';return 1000;}
    var op=selectBuilding(route.to.x,route.to.y);
    if(!op || typeof op.onStartMarch!=='function'){retreat.status='建筑面板未就绪，稍后重试';return 500;}
    if(typeof op.refresh==='function')op.refresh();
    if(op._marchDisabledReason){retreat.status='行军按钮不可用：'+op._marchDisabledReason;return 1000;}
    var scene=op._seasonMap || currentMarchScene();
    if(!scene || typeof scene.requestMarchTo!=='function'){retreat.status='行军接口未就绪，稍后重试';return 500;}
    if(retreat.attempts>=5){stopRetreat('连续5次点击行军未成功，已停止撤离');automationEvent('retreat_failed',{to:route.to},'WARNING');return 0;}
    retreat.attempts++;
    var seq=++retreat.seq, accepted=false, proxyScene=Object.create(scene), view=Object.create(op);
    proxyScene.requestMarchTo=function(x,y){
      return Promise.resolve(scene.requestMarchTo(x,y)).then(function(value){accepted=value===true;return value;});
    };
    view._seasonMap=proxyScene;
    automationEvent('retreat_sent',{seq:seq,to:route.to,steps:route.steps,mode:'ui'});
    retreat.status='点击行军撤往 '+route.to.x+','+route.to.y;
    await op.onStartMarch.call(view);
    if(epoch!==retreat.epoch || !retreat.active)return 0;
    automationEvent('retreat_receipt',{seq:seq,to:route.to,accepted:accepted},accepted?'DEBUG':'WARNING');
    if(accepted){stopRetreat('已点击行军撤往 '+route.to.x+','+route.to.y+'，撤离完成');automationEvent('retreat_marching',{to:route.to});return 0;}
    retreat.status='行军未成功（第'+retreat.attempts+'次），稍后重试';
    return 1000;
  }
  async function emergencyRetreat(args) {
    if(args && args.on===false){stopRetreat('已手动停止撤离');return automationEvents({});}
    if(!automation.enabled || !automation.config)return {ok:false,status:'unavailable',message:'请先开启血月功能'};
    if(battlefieldPhase()!=='battle')return {ok:false,status:'waiting',message:'等待血月正式开战'};
    stopRetreat();retreat.active=true;retreat.target=null;retreat.status='正在准备撤离';
    var epoch=retreat.epoch;
    try {await libs();await serverNow(true);}
    catch(error){if(epoch===retreat.epoch)stopRetreat('撤离初始化失败：'+String(error));throw error;}
    if(!retreat.active || epoch!==retreat.epoch)return automationEvents({});
    var m=module_(),me=myRole();
    if(!m || !me){stopRetreat('战场角色尚未就绪');return automationEvents({});}
    retreat.war=String(m.enteredMapId);retreat.self=num(me.id);retreat.attempts=0;retreat.busy=false;
    bindRetreatSignals(epoch);
    retreatTick(epoch);
    return automationEvents({});
  }
  var bloodmoonOverlay={timer:null,panel:null,host:null,position:null,widgets:[],minimized:false,mountedMode:null};
  function unmountBloodmoonOverlay() {
    if(bloodmoonOverlay.panel && bloodmoonOverlay.panel.isValid!==false)bloodmoonOverlay.panel.destroy();
    bloodmoonOverlay.panel=null;bloodmoonOverlay.host=null;bloodmoonOverlay.widgets=[];bloodmoonOverlay.detail=null;
    bloodmoonOverlay.mountedMode=null;
  }
  function removeBloodmoonOverlay() {
    if(bloodmoonOverlay.timer!==null)clearInterval(bloodmoonOverlay.timer);
    bloodmoonOverlay.timer=null;unmountBloodmoonOverlay();
    clearDingPower();
  }
  function renderBloodmoonOverlay() {
    var cc=lib.cc,me=myRole(),host=g.UIManager && g.UIManager.ins && g.UIManager.ins.system;
    if(!automation.enabled || g.__e0e1GameOverlaysEnabled===false || !me || ![1,2,3].includes(num(me.state)) ||
      !module_() || !module_().enteredMapId || !host || host.isValid===false ||
      !cc || !cc.Node || !cc.Graphics || !cc.Label || !cc.UITransform || !cc.view) {
      unmountBloodmoonOverlay();return;
    }
    var visible=cc.view.getVisibleSize(), transform=host.getComponent(cc.UITransform);
    var size={width:transform && transform.width || visible.width,height:transform && transform.height || visible.height};
    var minimized=bloodmoonOverlay.minimized;
    var width=minimized?72:Math.min(310,size.width-16),height=minimized?72:250;
    function place() {
      var p=bloodmoonOverlay.position;
      p.x=Math.max(-size.width/2+width/2,Math.min(size.width/2-width/2,p.x));
      p.y=Math.max(-size.height/2+height/2,Math.min(size.height/2-height/2,p.y));
      bloodmoonOverlay.panel.setPosition(p.x,p.y,0);
    }
    if(!bloodmoonOverlay.panel || bloodmoonOverlay.panel.isValid===false || bloodmoonOverlay.host!==host ||
      bloodmoonOverlay.mountedMode!==minimized) {
      unmountBloodmoonOverlay();bloodmoonOverlay.host=host;
      bloodmoonOverlay.mountedMode=minimized;
      function node(name,parent,w,h,x,y) {
        var n=new cc.Node(name);n.layer=host.layer;n.addComponent(cc.UITransform).setContentSize(w,h);
        parent.addChild(n);n.setPosition(x,y,0);return n;
      }
      function paint(n,w,h,color) {
        var graph=n.getComponent(cc.Graphics) || n.addComponent(cc.Graphics);
        graph.clear();graph.fillColor=new cc.Color(color[0],color[1],color[2],235);
        graph.roundRect(-w/2,-h/2,w,h,8);graph.fill();
      }
      function label(parent,name,w,h,y,font) {
        var n=node(name,parent,w,h,0,y),l=n.addComponent(cc.Label);
        l.fontSize=font;l.lineHeight=font+4;l.enableWrapText=true;
        l.color=new cc.Color(245,247,250,255);l.horizontalAlign=cc.HorizontalTextAlignment.CENTER;
        l.overflow=cc.Label.Overflow.CLAMP;
        if(cc.Label.CacheMode && cc.Label.CacheMode.CHAR!==undefined)l.cacheMode=cc.Label.CacheMode.CHAR;
        n.getComponent(cc.UITransform).setContentSize(w,h);return l;
      }
      var panel=bloodmoonOverlay.panel=node('e0e1_bloodmoon_overlay',host,width,height,0,0);
      if(cc.BlockInputEvents)panel.addComponent(cc.BlockInputEvents);
      if(!bloodmoonOverlay.position)bloodmoonOverlay.position={x:size.width/2-width/2-12,y:size.height/2-310};
      if(minimized) {
        var ball=node('bloodmoon_ball',panel,width,height,0,0),circle=ball.addComponent(cc.Graphics);
        circle.fillColor=new cc.Color(45,88,135,235);circle.circle(0,0,width/2);circle.fill();
        label(ball,'血月展开',width-8,52,0,16).string='血月\n展开';
        var travel=0;
        ball.on(cc.Node.EventType.TOUCH_START,function(event){travel=0;if(event)event.propagationStopped=true;});
        ball.on(cc.Node.EventType.TOUCH_MOVE,function(event){
          var delta=event.getUIDelta();travel+=Math.abs(delta.x)+Math.abs(delta.y);
          bloodmoonOverlay.position.x+=delta.x;bloodmoonOverlay.position.y+=delta.y;
          place();event.propagationStopped=true;
        });
        ball.on(cc.Node.EventType.TOUCH_END,function(event){
          if(event)event.propagationStopped=true;
          if(travel>6){travel=0;return;}
          bloodmoonOverlay.minimized=false;refreshBloodmoonOverlay();
        });
        place();return;
      }
      paint(panel,width,height,[24,30,42]);
      var title=label(panel,'血月控制（拖动）',width-92,30,102,19);title.string='血月控制（拖动）';
      title.node.setPosition(-34,102,0);
      title.node.on(cc.Node.EventType.TOUCH_MOVE,function(event){
        var delta=event.getUIDelta();bloodmoonOverlay.position.x+=delta.x;bloodmoonOverlay.position.y+=delta.y;
        place();event.propagationStopped=true;
      });
      var collapse=node('bloodmoon_collapse',panel,64,28,width/2-42,102);
      paint(collapse,64,28,[58,68,86]);label(collapse,'收起',60,26,0,16).string='收起';
      collapse.on(cc.Node.EventType.TOUCH_END,function(event){
        if(event)event.propagationStopped=true;
        bloodmoonOverlay.minimized=true;refreshBloodmoonOverlay();
      });
      ['speed','attack','mode','retreat'].forEach(function(kind,index){
        var button=node('bloodmoon_'+kind,panel,width-24,32,0,65-index*38);
        var text=label(button,'文字',width-32,30,0,17);
        button.on(cc.Node.EventType.TOUCH_END,function(event){
          if(event)event.propagationStopped=true;
          var config=automation.config;if(!config)return;
          var job=kind==='retreat'?emergencyRetreat({on:!retreat.active}):overlayControl({control:kind,
            value:kind==='speed'?!config.speed_up.enabled:kind==='attack'?!config.attack.enabled:!config.attack.lowest_power_first});
          Promise.resolve(job).then(refreshBloodmoonOverlay,function(error){
            retreat.status='操作失败：'+String(error);automationEvent('overlay_error',{message:String(error)},'WARNING');refreshBloodmoonOverlay();
          });
        });
        bloodmoonOverlay.widgets.push({node:button,label:text,paint:function(color){paint(button,width-24,32,color);},signature:''});
      });
      bloodmoonOverlay.detail=label(panel,'状态',width-24,42,-98,14);
    }
    if(minimized){place();return;}
    var config=automation.config;if(!config)return;
    var texts=['行军加速：'+(config.speed_up.enabled?'开':'关'),'自动攻击：'+(config.attack.enabled?'开':'关'),
      '攻击模式：'+(config.attack.lowest_power_first?'最低战力优先':'最高战力优先'),retreat.active?'停止撤离':'紧急撤离'];
    bloodmoonOverlay.widgets.forEach(function(widget,index){
      if(widget.label.string!==texts[index])widget.label.string=texts[index];
      var signature=index===3?'retreat':String(index===0?config.speed_up.enabled:index===1?config.attack.enabled:config.attack.lowest_power_first);
      if(widget.signature!==signature){widget.signature=signature;widget.paint(index===3?[166,57,57]:signature==='true'?[39,101,86]:[58,68,86]);}
    });
    var detail=retreat.active || retreat.target?retreat.status:automation.attackStatus;
    if(bloodmoonOverlay.detail.string!==detail)bloodmoonOverlay.detail.string=detail;
    place();
  }
  function refreshBloodmoonOverlay() {
    if(battlefieldPhase()!=='battle'){unmountBloodmoonOverlay();clearDingPower();return;}
    try {renderBloodmoonOverlay();}
    catch(error){unmountBloodmoonOverlay();automationEvent('overlay_render_error',{message:String(error)},'WARNING');}
    try {refreshDingPower();dingPower.error=null;}
    catch(error){
      clearDingPower();
      if(dingPower.error!==String(error))traceException('dingPower.refresh.exception',error);
      dingPower.error=String(error);
    }
  }
  function startBloodmoonOverlay() {
    refreshBloodmoonOverlay();
    if(automation.enabled && bloodmoonOverlay.timer===null)bloodmoonOverlay.timer=setInterval(refreshBloodmoonOverlay,300);
  }

  function automationEvent(kind, detail, level) {
    var key=JSON.stringify(detail || {});
    if(automation.keys[kind]===key)return;
    automation.keys[kind]=key;
    automation.events.push({seq:++automation.eventSeq,at:Date.now(),kind:kind,level:level || 'INFO',detail:detail || {}});
    if(automation.events.length>4096)automation.events.shift();
  }
  function automationStatus(channel, status) {
    automation[channel+'Status']=status;
    automationEvent(channel+'_state',{status:status},/等待|剩余|道具不足/.test(status)?'DEBUG':'INFO');
  }
  function stopAutomation(reason, keepRetreat) {
    if(automation.config)automationEvent('automation_stopped',{reason:reason || '配置变更',attack:automation.config.attack.enabled,speed:automation.config.speed_up.enabled});
    automation.epoch++;
    detachEventAttack();detachSpeedSignals();
    if(automation.attackTimer!==null)clearTimeout(automation.attackTimer);
    if(automation.speedTimer!==null)clearTimeout(automation.speedTimer);
    automation.attackTimer=automation.speedTimer=null;
    automation.config=null;
    automation.target=null;
    automationStatus('attack','未启用');automationStatus('speed','未启用');
    if(!keepRetreat)stopRetreat(reason || '血月自动化已停止');
  }
  function automationEvents(args) {
    var after=args && args.stream_id && args.stream_id!==automation.stream?0:num(args && args.after_seq), config=automation.config;
    var batch=automation.events.filter(function(e){return e.seq>after;}).slice(0,512);
    var phase=battlefieldPhase();
    if(phase==='battle' && eventAttack.waitingForBattle)queueEventAttack(true,'battle_started');
    if(phase==='battle' && uiSpeed.waitingForBattle && config && config.speed_up.enabled){uiSpeed.waitingForBattle=false;speedTick(automation.epoch);}
    return done({stream_id:automation.stream,revision:automation.revision, battle_live:phase==='battle',
      scan_ready:phase==='preentry' || (phase==='battle' && !!activeBattleRole(myRole())),
      running:!!(retreat.active || config && (config.attack.enabled || config.speed_up.enabled)),
      events:batch, cursor:batch.length?batch[batch.length-1].seq:automation.eventSeq,
      dropped:automation.events.length?Math.max(0,automation.events[0].seq-after-1):0,
      attack_status:automation.attackStatus,speed_status:automation.speedStatus,
      battles:state.battles, speed_times:state.speedTimes,
      attack_latency:attackLatencyStats(),effective_lead_ms:config?effectiveAttackLead(config.attack):0,
      overlay_controls:{seq:controls.seq,patch:JSON.parse(JSON.stringify(controls.patch))},
      retreat:{active:retreat.active,status:retreat.status,target:retreat.target}});
  }
  function pickAttackTarget(snapshot, args) {
    var mine=num(snapshot.self_plan_power)||num(snapshot.self_power), limit=num(args.power_limit);
    var ceiling=limit>0?Math.min(mine,limit):mine;
    if(mine<=0)return null;
    var m=module_(), data=mapData(), best=null, bestRank=null;
    if(!m || typeof m.canAttack!=='function' || typeof m.startPVPBattle!=='function')return null;
    (snapshot.attack || []).concat(snapshot.defense || []).forEach(function(row){
      var power=num(row.planPower)||num(row.power),role=data && data.roles && data.roles.get(row.roleId);
      if(!row.attackable || power<=0 || power>=ceiling || !role)return;
      try {if(snapshot.early_kind!=='arrival' && !row.incoming && !m.canAttack(snapshot.node.x,snapshot.node.y,role))return;}
      catch(error){automationEvent('eligibility_error',{roleId:row.roleId,message:String(error)},'ERROR');return;}
      var rank=[row.incoming?1:0,row.retry_deferred?1:0,args.lowest_power_first?power:-power];
      if(!bestRank || rank[0]<bestRank[0] || (rank[0]===bestRank[0] &&
          (rank[1]<bestRank[1] || (rank[1]===bestRank[1] && rank[2]<bestRank[2])))){
        best=row;bestRank=rank;
      }
    });
    return best;
  }
  // Events are emitted after map patches are applied. Coalesce signals from the
  // same patch, then read the current node rather than retaining a target/UI row.
  var eventAttack = {bindings:[],queued:false,epoch:-1,fingerprint:'',causes:{},waitingForBattle:false};
  function eventAttackMode() {
    return !!(automation.config && automation.config.attack.enabled && automation.config.attack.mode==='event');
  }
  function detachEventAttack() {
    eventAttack.bindings.forEach(function(binding){binding.signal.off(binding.fn,eventAttack);});
    eventAttack.bindings=[];eventAttack.epoch=-1;eventAttack.queued=false;
    eventAttack.fingerprint='';eventAttack.causes={};
    eventAttack.waitingForBattle=false;
  }
  function eventAttackFingerprint() {
    var m=module_(),me=myRole(),data=mapData(),pos=me && me.position;
    if(!m || !me || !pos)return '';
    var building=data && data.buildings && data.buildings.get(num(pos.x)+'_'+num(pos.y)),members=[];
    function moveKey(id) {
      var move=data && data.moveInfos && data.moveInfos.get(id),to=move && move.to;
      return move?[num(to && to.x),num(to && to.y),num(move.arrive)]:null;
    }
    each(building && building.members,function(value,key){
      var id=num(key)||num(value && value.id)||num(value),role=data.roles && data.roles.get(id),eligible=false;
      if(role && typeof m.canAttack==='function')eligible=!!m.canAttack(num(pos.x),num(pos.y),role);
      members.push([id,num(value && value.enTime),role && num(role.state),role && num(role.lId),
        role && num(role.power),role && num(role.planPower && role.planPower[0]),eligible,moveKey(id)]);
    });
    members.sort(function(a,b){return a[0]-b[0];});
    return JSON.stringify([String(m.enteredMapId),num(me.id),num(me.state),num(pos.x),num(pos.y),
      num(me.power),num(me.planPower && me.planPower[0]),num(me.lId),battleKey(m,me),
      !!openUI('SeasonMapUI'),moveKey(me.id),members]);
  }
  function observeEventAttackPhase() {
    var m=module_(),me=myRole();
    if(!m || !me)return;
    // Preserve intermediate battle/march phases before same-turn signals are
    // coalesced. A quick battle must still open a new challenge wave on return.
    var context=attackContext(m,me,{mode:'event'},num(lib.clock && lib.clock.serverTime));
    if(observeAttackPhase(m,me,context)){
      uiAttack.pending=null;uiAttack.deferred={};
      automationEvent('battle_entered',{battles:state.battles,battle_key:context.battle_key});
    }
  }
  function queueEventAttack(force, cause) {
    if(!eventAttackMode() || eventAttack.epoch!==automation.epoch)return;
    var phase=battlefieldPhase();
    eventAttack.waitingForBattle=phase!=='battle';
    if(phase!=='battle'){
      eventAttack.fingerprint='';
      automationStatus('attack',phase==='preentry'?'等待血月正式开战':'等待血月地图');return;
    }
    var fingerprint;
    try {
      observeEventAttackPhase();
      if(!activeBattleRole(myRole())) {
        eventAttack.fingerprint='';
        automationStatus('attack','等待战场角色入场');return;
      }
      fingerprint=eventAttackFingerprint();
    }
    catch(error){
      automationStatus('attack','检查异常，等待下一次状态刷新');
      automationEvent('attack_error',{message:String(error),stopped:false},'ERROR');
      return;
    }
    if(!force && fingerprint===eventAttack.fingerprint)return;
    eventAttack.fingerprint=fingerprint;
    eventAttack.causes[cause || 'state_refresh']=true;
    if(eventAttack.queued)return;
    var epoch=automation.epoch;
    eventAttack.queued=true;
    Promise.resolve().then(function(){
      if(epoch!==automation.epoch || eventAttack.epoch!==epoch)return;
      eventAttack.queued=false;
      var causes=Object.keys(eventAttack.causes);eventAttack.causes={};
      automationEvent('attack_triggered',{mode:'event',causes:causes},'DEBUG');
      attackTick(epoch);
    }).catch(function(error){
      if(epoch===automation.epoch)automationEvent('attack_error',{message:String(error),stopped:false},'ERROR');
    });
  }
  function bindEventAttack(epoch) {
    detachEventAttack();
    var signals=lib.signalMod && lib.signalMod.SeasonMapInnerSignal;
    var names=['buildingUpdated','roleUpdated','marchUpdated','mySeasonRoleStateChanged',
      'mySeasonRoleEnteredBattle','mySeasonRoleExitedBattle'];
    if(!signals || names.some(function(name){return !signals[name] ||
      typeof signals[name].on!=='function' || typeof signals[name].off!=='function';})){
      automationStatus('attack','事件监听不可用，未发起攻击');
      automationEvent('attack_hooks_unavailable',{mode:'event',stopped:true},'ERROR');
      return false;
    }
    eventAttack.epoch=epoch;
    names.forEach(function(name){
      var fn=function(){
        if(epoch!==automation.epoch)return;
        var ended=name==='mySeasonRoleExitedBattle';
        // An end notice can precede the idle patch or arrive late. It wakes
        // selection but cannot release an unobserved/accepted challenge by itself.
        queueEventAttack(ended,name);
      };
      signals[name].on(fn,eventAttack);
      eventAttack.bindings.push({signal:signals[name],fn:fn});
    });
    automationEvent('attack_hooks_bound',{mode:'event',signals:names});
    // Enabling while already resident must not wait for a new arrival.
    queueEventAttack(true,'enabled_or_settings');
    return true;
  }

  // ── UI触发：通过游戏原生界面的按钮处理函数操作，不自己拼包 ──
  // 挑战 = 队列详情「攻击」(UISeasonQueueDetail.tryStartBattle)
  // 赶路 = 建筑面板「加速行军」(UISeasonOp.performSpeedUp)
  // 撤离 = 建筑面板「行军」(UISeasonOp.onStartMarch → requestMarchTo)
  // 面板没开时像玩家点地图一样打开（buildingInteracted / UIManager.open），由到达、战斗进出等游戏信号驱动。
  function uiWait(test, ms) {
    return new Promise(function (resolve) {
      var waited=0;
      (function poll() {
        var value=null;
        try {value=test();} catch(error){value=null;}
        if(value || waited>=ms)return resolve(value || null);
        waited+=50;setTimeout(poll,50);
      })();
    });
  }
  function mapOpPanel() {
    var map=openSeasonMap();
    return map && map.view && map.view.op || null;
  }
  // Same entry as tapping a building on the map: UISeasonMap opens its op panel synchronously.
  function selectBuilding(x, y) {
    var op=mapOpPanel();
    if(!op)return null;
    var shown=!op.node || op.node.activeInHierarchy!==false;
    if(num(op._bx)===x && num(op._by)===y && shown)return op;
    var signals=lib.signalMod && lib.signalMod.SeasonMapInnerSignal, sig=signals && signals.buildingInteracted;
    if(!sig || typeof sig.emit!=='function')return null;
    sig.emit({buildingId:x+'_'+y,x:x,y:y});
    op=mapOpPanel();
    return op && num(op._bx)===x && num(op._by)===y ? op : null;
  }
  async function queueDetailFor(x, y) {
    var q=openUI('SeasonQueueDetailUI');
    if(!q){
      var cfg=lib.uiConfig && lib.uiConfig.SeasonQueueDetailUI, mgr=g.UIManager && g.UIManager.ins, m=module_();
      if(!cfg || !mgr || typeof mgr.open!=='function' || !m)return null;
      var building=mapData() && mapData().buildings && mapData().buildings.get(x+'_'+y);
      var side=typeof m.getSeasonMapMySideId==='function'?num(m.getSeasonMapMySideId()):0, owner=num(building && building.ownerId);
      // Same default tab as UISeasonOp.openQueueUIDefault.
      mgr.open(cfg,{tab:owner>0 && owner!==side?1:0,buildingX:x,buildingY:y});
      q=openUI('SeasonQueueDetailUI') || await uiWait(function(){return openUI('SeasonQueueDetailUI');},3000);
      if(!q)return null;
    }
    if(num(q.buildingX)!==x || num(q.buildingY)!==y){q.buildingX=x;q.buildingY=y;}
    if(typeof q.refresh==='function')q.refresh();
    return q;
  }

  var uiAttack={busy:false,again:false,pending:null,deferred:{},seq:0};
  function uiRoleKey(role) {
    var data=mapData(), move=data && data.moveInfos && data.moveInfos.get(role.id);
    return [num(role.state),num(role.lId),num(role.power),num(role.planPower && role.planPower[0]),
      move?num(move.arrive):0].join(':');
  }
  function uiReleaseAttack(seq, roleId, role, status, cause) {
    if(!uiAttack.pending || uiAttack.pending.seq!==seq)return;
    uiAttack.pending=null;
    // The same target is retried only after its own state changes; others are tried right away.
    if(role)uiAttack.deferred[roleId]=uiRoleKey(role);
    automationEvent('challenge_released',{request_seq:seq,roleId:roleId,status:status},'DEBUG');
    if(eventAttackMode())queueEventAttack(true,cause);
  }
  function uiPickTarget(rows, me, args, canAttack) {
    var mine=num(me.planPower && me.planPower[0])||num(me.power), limit=num(args.power_limit);
    var ceiling=limit>0?Math.min(mine,limit):mine, best=null, bestPower=0, clock=num(lib.clock && lib.clock.serverTime);
    var data=mapData();
    if(mine<=0)return null;
    (rows || []).forEach(function (row) {
      var role=row && row.role;
      if(!role)return;
      var power=num(role.planPower && role.planPower[0])||num(role.power);
      var move=data && data.moveInfos && data.moveInfos.get(role.id);
      if(num(role.id)<=0 || num(role.id)===num(me.id) || num(role.state)!==1 || power<=0 || power>=ceiling)return;
      if(move && num(move.arrive)>clock)return;  // 行军记录尚未结算，服务器大概率拒绝
      if(uiAttack.deferred[role.id]===uiRoleKey(role))return;
      try {if(!canAttack(role))return;}
      catch(error){automationEvent('eligibility_error',{roleId:num(role.id),message:String(error)},'ERROR');return;}
      if(!best || (args.lowest_power_first?power<bestPower:power>bestPower)){best=role;bestPower=power;}
    });
    return best?{role:best,power:bestPower}:null;
  }
  async function uiAttackRun(epoch) {
    if(uiAttack.busy){uiAttack.again=true;return;}
    uiAttack.busy=true;
    try {
      do {uiAttack.again=false;await uiAttackOnce(epoch);}
      while(uiAttack.again && epoch===automation.epoch && eventAttackMode());
    } catch(error){
      automationStatus('attack','检查异常，等待下一次状态刷新');
      automationEvent('attack_error',{message:String(error),stack:error && error.stack,stopped:false},'ERROR');
    } finally {uiAttack.busy=false;}
  }
  async function uiAttackOnce(epoch) {
    if(epoch!==automation.epoch || !eventAttackMode())return;
    if(retreat.active){automationStatus('attack','紧急撤离中，暂停挑战');return;}
    var phase=battlefieldPhase();
    if(phase!=='battle'){automationStatus('attack',phase==='preentry'?'等待血月正式开战':'等待血月地图');return;}
    var m=module_(), me=myRole();
    if(!m || !activeBattleRole(me)){automationStatus('attack','等待战场角色入场');return;}
    if(uiAttack.pending && uiAttack.pending.wave!==state.attackWave)uiAttack.pending=null;
    if(uiAttack.pending){automationStatus('attack','已点击攻击，等待战场确认');return;}
    if(num(me.state)!==1){automationStatus('attack','等待'+stateName(me.state)+'结束');return;}
    var x=num(me.position && me.position.x), y=num(me.position && me.position.y);
    var data=mapData(), building=data && data.buildings && data.buildings.get(x+'_'+y);
    if(!building || !building.members || !building.members.has(me.id)){automationStatus('attack','等待到达建筑');return;}
    var args=automation.config.attack;
    // Read the synchronized queue first, so the queue window is opened only when someone can be attacked.
    var snap=null;
    try {snap=typeof m.getBuildingOpSnapshot==='function'?m.getBuildingOpSnapshot(x,y):null;}
    catch(error){traceException('queue.snapshot.exception',error,{x:x,y:y});}
    var moduleCheck=function(role){return typeof m.canAttack!=='function' || !!m.canAttack(x,y,role);};
    if(!snap || !uiPickTarget((snap.attackQueue || []).concat(snap.defenseQueue || []),me,args,moduleCheck)){
      automationStatus('attack','当前没有合法目标，等待节点刷新');return;
    }
    var q=await queueDetailFor(x,y);
    if(epoch!==automation.epoch || !eventAttackMode() || retreat.active)return;
    if(!q || typeof q.tryStartBattle!=='function' || typeof q.canAttack!=='function'){
      automationStatus('attack','队列详情界面未就绪，等待下一次刷新');
      automationEvent('attack_ui_unavailable',{x:x,y:y,opened:!!q},'WARNING');return;
    }
    me=myRole();
    if(!me || num(me.state)!==1 || uiAttack.pending)return;
    var target=uiPickTarget((q.attackEntries || []).concat(q.defenseEntries || []),me,args,function(role){
      return !!q.canAttack(role) && moduleCheck(role);
    });
    if(!target){automationStatus('attack','当前没有合法目标，等待节点刷新');return;}
    var role=target.role, roleId=num(role.id), seq=++uiAttack.seq;
    var record={request_id:String(m.enteredMapId)+':'+num(me.id)+':ui'+seq,seq:++state.attackSeq,wave:state.attackWave,
      warId:String(m.enteredMapId),selfId:num(me.id),roleId:roleId,node:x+'_'+y,sent_at:Date.now(),status:'sent',finished:false,mode:'ui'};
    state.attackRequests.push(record);
    if(state.attackRequests.length>128)state.attackRequests.shift();
    state.lastAttackAt=record.sent_at;
    uiAttack.pending={seq:seq,roleId:roleId,wave:state.attackWave};
    if(automation.target!==roleId){automation.target=roleId;automationEvent('target_changed',{roleId:roleId,name:role.name || '',incoming:false});}
    var sentTick=latencyNow(), settled=false;
    var timeout=setTimeout(function(){
      if(settled)return;
      record.status='timeout';
      automationEvent('challenge_timeout',{request_seq:seq,roleId:roleId,stopped:false},'WARNING');
      uiReleaseAttack(seq,roleId,role,'timeout','challenge_timeout');
    },8000);
    function settle(value, error) {
      if(settled)return;
      settled=true;clearTimeout(timeout);record.finished=true;record.settled_at=Date.now();
      var ok=!error && value && Object.prototype.hasOwnProperty.call(value,'err');
      if(ok && (value.err===null || value.err)){
        var tick=latencyNow();record.rtt_ms=Math.max(0,tick-sentTick);
        state.attackLatencySamples.push({at:tick,rtt:record.rtt_ms});
      }
      if(error){record.status='network_error';record.message=String(error);}
      else if(!ok || value.err===undefined)record.status='malformed';
      else if(value.err){record.status='rejected';record.message=String(value.err.error || value.err.code || value.err);}
      else record.status='accepted';
      trace('attack.packetReceipt',record);
      if(record.status==='accepted'){
        // Accepted but no battle observed: release this target after a short grace period.
        setTimeout(function(){uiReleaseAttack(seq,roleId,role,'no_battle','challenge_no_battle');},3000);
      } else {
        if(record.status!=='rejected')automationEvent('challenge_error',{request_seq:seq,roleId:roleId,status:record.status,message:record.message,stopped:false},'ERROR');
        uiReleaseAttack(seq,roleId,role,record.status,'challenge_'+record.status);
      }
    }
    // Run the window's own handler (same as tapping its 攻击 button, including its toast),
    // with a delegating module that only observes the reply.
    var nativeModule=q.module || m, proxyModule=Object.create(nativeModule), view=Object.create(q);
    proxyModule.startPVPBattle=function(params){
      var reply;
      try {reply=Promise.resolve(nativeModule.startPVPBattle(params));}
      catch(error){settle(null,error);throw error;}
      reply.then(function(value){settle(value,null);},function(error){settle(null,error);});
      return reply;
    };
    view.module=proxyModule;
    automationEvent('challenge_sent',{message:'UI点击攻击',request_seq:record.seq,roleId:roleId,name:role.name || '',
      power:target.power,node:{x:x,y:y},mode:'ui'});
    automationStatus('attack','UI触发挑战 '+roleId+'，等待战场确认');
    try {Promise.resolve(q.tryStartBattle.call(view,role)).catch(function(error){settle(null,error);});}
    catch(error){settle(null,error);}
  }

  // ── 赶路（UI）：开始行军、行军刷新时点目的地面板的「加速行军」，冷却按游戏 MarchSpeedUpCD 只挂一个定时器 ──
  var uiSpeed={busy:false,again:false,timer:null,bindings:[],fingerprint:'',waitingForBattle:false};
  function scheduleSpeed(epoch, ms) {
    if(uiSpeed.timer!==null)clearTimeout(uiSpeed.timer);
    uiSpeed.timer=setTimeout(function(){uiSpeed.timer=null;speedTick(epoch);},Math.max(1,Math.ceil(ms)));
  }
  function detachSpeedSignals() {
    uiSpeed.bindings.forEach(function(binding){binding.signal.off(binding.fn,uiSpeed);});
    uiSpeed.bindings=[];uiSpeed.fingerprint='';uiSpeed.waitingForBattle=false;
    if(uiSpeed.timer!==null)clearTimeout(uiSpeed.timer);
    uiSpeed.timer=null;
  }
  function speedFingerprint() {
    var m=module_(), me=myRole(), data=mapData(), move=me && data && data.moveInfos && data.moveInfos.get(me.id);
    return JSON.stringify([m && String(m.enteredMapId),me && num(me.id),me && num(me.state),
      move?[num(move.to && move.to.x),num(move.to && move.to.y),num(move.start),num(move.arrive)]:null]);
  }
  function bindSpeedSignals(epoch) {
    detachSpeedSignals();
    var signals=lib.signalMod && lib.signalMod.SeasonMapInnerSignal;
    ['marchUpdated','mySeasonRoleStateChanged','mySeasonRoleNewState'].forEach(function(name){
      var signal=signals && signals[name];
      if(!signal || typeof signal.on!=='function' || typeof signal.off!=='function')return;
      var fn=function(){
        if(epoch!==automation.epoch)return;
        try {
          var print=speedFingerprint();
          if(print===uiSpeed.fingerprint)return;
          uiSpeed.fingerprint=print;
        } catch(error){return;}
        Promise.resolve().then(function(){speedTick(epoch);});
      };
      signal.on(fn,uiSpeed);uiSpeed.bindings.push({signal:signal,fn:fn});
    });
    automationEvent('speed_hooks_bound',{signals:uiSpeed.bindings.length});
  }
  async function speedTick(epoch) {
    if(epoch!==automation.epoch || !automation.config || !automation.config.speed_up.enabled)return;
    if(uiSpeed.busy){uiSpeed.again=true;return;}
    uiSpeed.busy=true;
    try {
      do {uiSpeed.again=false;await uiSpeedOnce(epoch);}
      while(uiSpeed.again && epoch===automation.epoch);
    } catch(error){automationEvent('speed_error',{message:String(error),stack:error && error.stack},'ERROR');}
    finally {uiSpeed.busy=false;}
  }
  async function uiSpeedOnce(epoch) {
    var phase=battlefieldPhase();
    uiSpeed.waitingForBattle=phase!=='battle';
    if(phase!=='battle'){automationStatus('speed',phase==='preentry'?'等待血月正式开战':'等待血月地图');return;}
    if(!activeBattleRole(myRole())){automationStatus('speed','等待战场角色入场');return;}
    var args=automation.config.speed_up, fresh=await march({interval_seconds:0});
    if(epoch!==automation.epoch || !automation.config || !automation.config.speed_up.enabled)return;
    if(!fresh.ok){automationStatus('speed',fresh.message || '等待战场数据');return;}
    if(!fresh.move || fresh.self.state!==2){automationStatus('speed','等待开始行军');return;}
    var limit=num(args.max_times);
    if(limit>0 && state.speedTimes>=limit){automationStatus('speed','本次行军赶路已达上限（'+limit+'次）');return;}
    var conf=constants() || {}, minMs=num(conf.MarchSpeedUpMinTime)*1000, cdMs=num(conf.MarchSpeedUpCD)*1000;
    if(fresh.move.remain_ms<minMs){automationStatus('speed','剩余不足'+num(conf.MarchSpeedUpMinTime)+'秒，本次行军不再赶路');return;}
    var to=fresh.move.to, op=selectBuilding(num(to.x),num(to.y));
    if(!op || typeof op.performSpeedUp!=='function' || typeof op.getSpeedUpDisabledReason!=='function'){
      automationStatus('speed','建筑面板未就绪，稍后重试');scheduleSpeed(epoch,1000);return;
    }
    var now=num(lib.clock && lib.clock.serverTime), reason=op.getSpeedUpDisabledReason(true);
    if(reason){
      var wait=num(op._speedCooldownUntil)-now;
      if(wait>0)scheduleSpeed(epoch,wait+50);
      automationStatus('speed','加速按钮不可用：'+reason);return;
    }
    automationEvent('speed_sent',{message:'UI点击加速行军',request_seq:++automation.speedSeq,march_key:state.marchKey,
      war_id:fresh.war_id,remaining_ms:fresh.move.remain_ms,mode:'ui'});
    var result=await op.performSpeedUp(true);
    if(epoch!==automation.epoch)return;
    if(result && result.ok){
      state.speedTimes++;state.lastSpeedAt=num(lib.clock && lib.clock.serverTime);
      automationEvent('speed_succeeded',{times:state.speedTimes,march_key:state.marchKey});
      automationStatus('speed','已加速 '+state.speedTimes+' 次');
      scheduleSpeed(epoch,cdMs+50);
    } else {
      var message=result && result.errMsg || '加速失败';
      automationEvent('speed_rejected',{message:message,march_key:state.marchKey},'WARNING');
      automationStatus('speed','加速未成功：'+message);
      if(!/不足|小于|没有/.test(message))scheduleSpeed(epoch,Math.max(1000,cdMs));
    }
  }

  function attackTick(epoch) {
    if(epoch!==automation.epoch || !automation.config || !automation.config.attack.enabled)return;
    automation.attackTimer=null;
    var args=automation.config.attack, isEvent=args.mode==='event', delay=Math.min(100,args.interval_ms);
    if(isEvent){uiAttackRun(epoch);return;}
    try {
      // Retreat temporarily takes priority. Keep the configured switch and timer alive so normal
      // attacks resume after marching is confirmed, without a second user action or config write.
      if(retreat.active){automationStatus('attack','紧急撤离中，暂停挑战');return;}
      var phase=battlefieldPhase();
      if(phase!=='battle') {
        delay=1000;
        automationStatus('attack',phase==='preentry'?'等待血月正式开战':'等待血月地图');return;
      }
      var me=myRole();
      if(!activeBattleRole(me)) {
        delay=1000;
        if(me)observeAttackPhase(module_(),me,{x:num(me.position?.x),y:num(me.position?.y)});
        automationStatus('attack','等待战场角色入场');return;
      }
      // One synchronous local snapshot, selection and dispatch: no bridge or await.
      var snapshot=candidateSnapshot(Object.assign({compact:true},args),me);
      if(!snapshot.ok){automationStatus('attack','等待战场数据');return;}
      if(latencyNow()-automation.lastDebug>=1000){
        automation.lastDebug=latencyNow();
        var rows=(snapshot.attack || []).concat(snapshot.defense || []);
        automationEvent('attack_scan',{node:snapshot.node,self_state:snapshot.self_state,lead_ms:snapshot.effective_lead_ms,
          self_power:num(snapshot.self_plan_power)||num(snapshot.self_power),count:rows.length,
          sample:rows.slice(0,32).map(function(r){return {roleId:r.roleId,power:r.planPower||r.power,
            incoming:r.incoming,attackable:r.attackable,reasons:r.reasons};})},'DEBUG');
      }
      if(automation.wave!==snapshot.attack_wave){
        automation.wave=snapshot.attack_wave;automation.lastAttack=-Infinity;automation.target=null;
      }
      if(snapshot.entered_battle){
        automationEvent('battle_entered',{battles:state.battles,battle_key:snapshot.battle_key});
        automationStatus('attack','已进入战斗');return;
      }
      if(snapshot.self_state!==1 && !snapshot.early_attack){
        var end=num(snapshot.battle_end_time)||num(snapshot.march_end_time);
        var remaining=end-num(snapshot.server_now)-snapshot.effective_lead_ms;
        if(remaining>0)delay=Math.min(delay,remaining);
        automationStatus('attack',isEvent?'等待实际状态更新后攻击':'等待'+(snapshot.self_state_name || '状态变化')+'的提前窗口');return;
      }
      // Keep deduplication in the request journal, which survives configuration
      // changes. Only an actual phase/node change or a definite rejection releases
      // this wave; accepted/unknown receipts and late end notices cannot do so.
      if(isEvent && state.attackRequests.some(function(row){
        return row.wave===state.attackWave && row.warId===String(module_().enteredMapId) &&
          row.selfId===num(myRole().id) && row.node===snapshot.node.x+'_'+snapshot.node.y &&
          row.status!=='rejected' && row.status!=='late_rejected';
      })){automationStatus('attack','已发起挑战，等待战场确认');return;}
      var now=latencyNow(), due=isEvent?0:automation.lastAttack+args.interval_ms-now;
      if(due>0){delay=Math.min(delay,due);return;}
      var target=pickAttackTarget(snapshot,args);
      if(!target && !isEvent){
        var mine=num(snapshot.self_plan_power)||num(snapshot.self_power);
        var cap=args.power_limit>0?Math.min(mine,args.power_limit):mine;
        (snapshot.attack || []).concat(snapshot.defense || []).forEach(function(r){
          var power=num(r.planPower)||num(r.power);
          if(r.arrival_window_ms>0 && power>0 && power<cap)delay=Math.min(delay,r.arrival_window_ms);
        });
      }
      if(!target){automation.target=null;automationStatus('attack',isEvent?'当前没有合法目标，等待节点刷新':'当前没有合法目标，持续扫描');return;}
      if(automation.target!==target.roleId){
        automation.target=target.roleId;
        automationEvent('target_changed',{roleId:target.roleId,name:target.name,incoming:target.incoming});
      }
      var receipt=dispatchAttack(module_(),myRole(),snapshot,target.roleId);
      automation.lastAttack=now;
      automationEvent('challenge_sent',{message:'发起挑战',request_seq:receipt.request_seq,roleId:target.roleId,
        name:target.name,power:target.planPower||target.power,node:snapshot.node,incoming:target.incoming,
        early_kind:snapshot.early_kind,lead_ms:snapshot.effective_lead_ms,interval_ms:isEvent?0:args.interval_ms,mode:args.mode});
      automationStatus('attack',isEvent?'事件触发挑战 '+target.roleId+'，等待战场确认':'持续挑战 '+target.roleId+'；间隔 '+args.interval_ms+'ms');
      delay=Math.min(100,args.interval_ms);
    } catch(error){automationStatus('attack',isEvent?'检查异常，等待下一次状态刷新':'扫描异常，继续重试');automationEvent('attack_error',{message:String(error),stack:error && error.stack,stopped:false},'ERROR');}
    finally {
      if(epoch===automation.epoch && automation.config && automation.config.attack.enabled && !isEvent)
        automation.attackTimer=setTimeout(function(){attackTick(epoch);},Math.max(1,Math.ceil(delay)));
    }
  }
  async function automationConfigure(args) {
    args=args || {};
    var controller=String(args.controller || 'local');
    if(controller!==automation.controller){
      if(automation.controllers[controller])return automationEvents(args);
      automation.controllers[controller]=true;automation.controller=controller;automation.revision=-1;
    }
    if(num(args.revision)<automation.revision)return automationEvents(args);
    args=mergeControls(args);
    var a=args.attack || {},s=args.speed_up || {};
    var config={attack:{enabled:!!args.enabled && !!a.enabled,mode:a.mode==='predictive'?'predictive':'event',lead_ms:num(a.lead_ms,200),
      dynamic_lead:a.dynamic_lead===true,interval_ms:Math.max(1,Math.min(10000,num(a.interval_ms,200))),
      power_limit:num(a.power_limit),max_battles:0,lowest_power_first:a.lowest_power_first===true},
      speed_up:{enabled:!!args.enabled && !!s.enabled,max_times:num(s.max_times),interval_seconds:num(s.interval_seconds)}};
    automation.revision=num(args.revision);
    var masterChanged=automation.enabled!==!!args.enabled;
    automation.enabled=!!args.enabled;
    if(JSON.stringify(config)===JSON.stringify(automation.config) && !masterChanged)return automationEvents(args);
    var previousLast=automation.lastAttack;
    stopAutomation('配置变更',!!args.enabled);
    var epoch=automation.epoch;
    automation.config=config;automation.lastAttack=previousLast;
    automationEvent('configured',{attack:config.attack,speed_up:config.speed_up});
    if(!args.enabled){removeBloodmoonOverlay();return automationEvents(args);}
    try {await libs();await serverNow(true);}
    catch(error){if(epoch===automation.epoch){automationEvent('initialization_error',{message:String(error),stopped:true},'ERROR');stopAutomation('初始化异常');}throw error;}
    if(epoch!==automation.epoch)return automationEvents(args);
    startBloodmoonOverlay();
    if(config.attack.enabled && !retreat.active)retreat.target=null;
    if(config.attack.enabled){if(config.attack.mode==='event')bindEventAttack(epoch);else attackTick(epoch);}
    if(config.speed_up.enabled){bindSpeedSignals(epoch);speedTick(epoch);}
    return automationEvents(args);
  }


  // ── 隐匿显示：原生队列头像、行军路线及状态标注 ──

  var revealHelper = null, originalHideMarch = null, revealHideMarch = null, revealedScene = null;
  function currentMarchScene() {
    // The native getter dereferences Canvas/season_map and throws in the hall.
    try {
      var m = module_(), scene = m && typeof m.getSeasonMap === 'function' ? m.getSeasonMap() : null;
      return scene && (!scene.node || scene.node.isValid !== false) ? scene : null;
    } catch (e) { return null; }
  }

  // Independent, read-only labels on the native gold cauldron name nodes.
  var dingPower = { source: null, war: null, labels: new Map(), error: null };
  function destroyDingLabel(entry) {
    if (entry.node.isValid !== false) {
      try { entry.node.destroy(); } catch (error) { /* map teardown may already own the node */ }
    }
  }
  function clearDingPower() {
    dingPower.labels.forEach(destroyDingLabel);
    dingPower.labels.clear();
    dingPower.source = dingPower.war = null;
  }
  function unflaggedPower(role) {
    var power = Number(role?.planPower?.[0]);
    return Number.isFinite(power) && power > 0 ? power : 0;
  }
  function refreshDingPower() {
    if (!automation.enabled || g.__e0e1GameOverlaysEnabled===false || !openSeasonMap()) {
      if (dingPower.source) clearDingPower();
      return;
    }
    var m=module_();
    if (!m?.enteredMapId) {clearDingPower();return;}
    var me=myRole(), now=num(lib.clock?.serverTime);
    var data=activeBattleRole(me) && mapData();
    if(!data){
      clearDingPower();
      return;
    }
    var scene=currentMarchScene(), source=scene?.sourceMap;
    var side=num(m.getSeasonMapMySideId?.() ?? me?.lId), mine=unflaggedPower(me);
    if (!source?.BuildingTileMap || !data?.roles || !data?.buildings || side<=0 || mine<=0) {
      clearDingPower();return;
    }
    if (dingPower.source!==source || dingPower.war!==m.enteredMapId) {
      clearDingPower();
      dingPower.source=source;
      dingPower.war=m.enteredMapId;
    }
    var gold=new Map();
    function consider(entry,role,incoming) {
      if (!role || num(role.id)===num(me.id) || num(role.lId)<=0 || num(role.lId)===side) return;
      var power=unflaggedPower(role);
      if (power>entry.power) {entry.power=power;entry.incoming=incoming;}
    }
    source.BuildingTileMap.forEach(function(tile,key) {
      var building=data.buildings.get(key), name=tile?.buildingCfg?.buildingName ?? m.buildingNameMap?.get(key)?.[0];
      if (!building || name!=='金鼎') return;
      var pos=building.position;
      if (pos && typeof source.isVecVisible==='function' && !source.isVecVisible(pos.x,pos.y)) return;
      var top=tile.getTopUI?.(), host=top?.buildingNameLabel?.node || top?.node;
      if (!host || host.isValid===false || host.activeInHierarchy===false) return;
      var entry={host:host,power:mine,incoming:false};
      gold.set(key,entry);
      each(building.members,function(_,id) {
        var role=data.roles.get(id);
        if ([1,3].includes(num(role?.state))) consider(entry,role,false);
      });
    });
    var rendered=scene?._flyFishManager?._flyFishMap;
    if (gold.size && now>0) each(data.moveInfos,function(move,id) {
      var target=move?.to;
      if (!target || num(move.arrive)<=now) return;
      var entry=gold.get(target.x+'_'+target.y), role=data.roles.get(id);
      if (!entry || num(role?.state)!==2) return;
      // Respect the existing native march display and its independently configured visibility.
      if (isStealth(role) && !rendered?.has(id)) return;
      consider(entry,role,true);
    });
    dingPower.labels.forEach(function(label,key) {
      var entry=gold.get(key);
      if (entry && entry.power>mine && label.node.parent===entry.host && label.node.isValid!==false) return;
      destroyDingLabel(label);
      dingPower.labels.delete(key);
    });
    var cc=lib.cc;
    gold.forEach(function(entry,key) {
      if (entry.power<=mine) return;
      var mark=dingPower.labels.get(key);
      if (!mark) {
        var node=new cc.Node('e0e1_gold_ding_power');
        node.layer=entry.host.layer;
        node.addComponent(cc.UITransform).setContentSize(144,26);
        var text=node.addComponent(cc.Label);
        text.fontSize=18;
        text.lineHeight=22;
        text.color=new cc.Color(255,255,255,255);
        text.enableOutline=true;
        text.outlineColor=new cc.Color(0,0,0,255);
        text.outlineWidth=2;
        entry.host.addChild(node);
        node.setPosition(0,24,0);
        mark={node:node,text:text};
        dingPower.labels.set(key,mark);
      }
      var display=Math.floor(entry.power/10000)+'万'+(entry.incoming?'在途':'');
      if (mark.text.string!==display) mark.text.string=display;
    });
  }
  function refreshMarchDisplay(force) {
    var scene = currentMarchScene();
    if (scene && scene.sourceMap && (force || scene !== revealedScene)) {
      // Native lateUpdate rebuilds the fly-fish and dashed route layers together.
      scene._dirtyMarch = true;
      revealedScene = scene;
      force = true;
    }
    if (!scene) revealedScene = null;
    if (!force) return;
    var map = openUI('SeasonMapUI'), op = map && map.view && map.view.op;
    var queue = openUI('SeasonQueueDetailUI');
    [op, queue].forEach(function(view){
      if (view && typeof view._markDirty === 'function') view._markDirty();
    });
  }
  function enableMarchReveal(helper) {
    if (revealHelper) return;
    if (!helper || typeof helper.shouldHideStealthMarch !== 'function')
      throw new Error('隐匿行军显示接口未就绪');
    originalHideMarch = helper.shouldHideStealthMarch;
    var original = originalHideMarch;
    revealHideMarch = function(role) {
      // Only the display filter changes. isStealth, moveInfos and role state stay intact.
      return revealHelper === helper && role && isStealth(role) ? false : original.apply(this, arguments);
    };
    revealHelper = helper;
    helper.shouldHideStealthMarch = revealHideMarch;
    refreshMarchDisplay(true);
  }
  function disableMarchReveal() {
    if (revealHelper && revealHelper.shouldHideStealthMarch === revealHideMarch)
      revealHelper.shouldHideStealthMarch = originalHideMarch;
    var wasEnabled = !!revealHelper;
    revealHelper = originalHideMarch = revealHideMarch = null;
    revealedScene = null;
    if (wasEnabled) refreshMarchDisplay(true);
  }

  function clearMarks() {
    state.marks.forEach(function (node) { try { if (node && node.isValid) node.destroy(); } catch (e) { traceException('marks.destroy.exception', e); } });
    state.marks = [];
  }

  function attachMark(node, text) {
    if (!node || !node.isValid) return false;
    for (var i = 0; i < state.marks.length; i++) {
      if (state.marks[i] && state.marks[i].parent === node) return false;
    }
    var cc = lib.cc;
    var child = new cc.Node('e0e1_stealth_mark');
    var label = child.addComponent(cc.Label);
    label.string = text;
    label.fontSize = 20;
    label.lineHeight = 22;
    label.color = new cc.Color(120, 220, 255, 255);
    child.setPosition(0, 26, 0);
    node.addChild(child);
    state.marks.push(child);
    return true;
  }

  function syncMarks(needed) {
    // 先摘掉不再需要的（列表复用行会让目标换人），再补上新的。
    state.marks = state.marks.filter(function (node) {
      var keep = node && node.isValid && needed.indexOf(node.parent) >= 0;
      if (!keep) { try { if (node && node.isValid) node.destroy(); } catch (e) { traceException('marks.destroy.exception', e); } }
      return keep;
    });
    var marked = 0;
    needed.forEach(function (node) { if (attachMark(node, '隐匿中')) marked++; });
    return marked;
  }

  function markVisibleLists() {
    if(battlefieldPhase()!=='battle') {clearMarks();return 0;}
    refreshMarchDisplay(false);
    var pairs = [];
    var queue = openUI('SeasonQueueDetailUI');
    if (queue && queue.view) {
      pairs.push([queue.view.list_attack, queue.attackEntries, lib.cellType]);
      pairs.push([queue.view.list_defense, queue.defenseEntries, lib.cellType]);
    }
    var map = openUI('SeasonMapUI');
    var op = map && map.view ? map.view.op : null;
    if (op) {
      pairs.push([op.list_attack, op._attackEntries, lib.opCellType]);
      pairs.push([op.list_defense, op._defenseEntries, lib.opCellType]);
    }
    var needed = [];
    pairs.forEach(function (pair) {
      var list = pair[0], entries = pair[1] || [];
      if (!list || typeof list.getItemByListId !== 'function') return;
      for (var i = 0; i < entries.length; i++) {
        var entry = entries[i];
        if (!entry || !entry.role || !isStealth(entry.role)) continue;
        var node = list.getItemByListId(i);
        if (!node || node.activeInHierarchy === false || node.isValid === false) continue;
        var cell = pair[2] && node.getComponent ? node.getComponent(pair[2]) : null;
        if (!cell) continue;
        if (pair[2] === lib.opCellType) {
          // 地图侧栏没有姓名标签，以原生已渲染的隐匿标识核实，避免列表回收时误标。
          var head = cell.head && cell.head.node;
          var nativeMark = head && head.getChildByName && head.getChildByName('nd_sneath');
          if (!nativeMark || !nativeMark.active) continue;
        } else if (!cell.lab_name || cell.lab_name.string !== String(entry.role.name || '')) continue;
        if (needed.indexOf(node) < 0) needed.push(node);
      }
    });
    return syncMarks(needed);
  }

  var marksEpoch = 0;
  async function marks(args) {
    var epoch = ++marksEpoch;
    args = args || {};
    await libs();
    if (epoch !== marksEpoch) return done({ marked: 0 });
    var on = args.on !== false;
    if (state.markTimer) { clearInterval(state.markTimer); state.markTimer = null; }
    clearMarks();
    if (!on) { disableMarchReveal(); return done({ marked: 0, routes_enabled: false }); }
    var helper = (await chunk('season-helper.ts')).seasonHelper;
    if (epoch !== marksEpoch) return done({ marked: 0, routes_enabled: !!revealHelper });
    enableMarchReveal(helper);
    state.markError = null;
    state.markTimer = setInterval(function () {
      try { var perf=g.e0e1Perf;if(perf)perf.measure('season.marks.sync',markVisibleLists,null,[]);else markVisibleLists(); }
      catch (e) {
        state.markError = { at: Date.now(), message: String(e), stack: e && e.stack };
        trace('marks.tick.exception', state.markError);
      }
    }, 1000);
    return done({ marked: markVisibleLists(), routes_enabled: true });
  }

  async function diagnose() {
    try { await libs(); } catch (e) { return bad('游戏尚未就绪：' + ((e && e.message) || e)); }
    var m = module_(), data = mapData(), me = myRole();
    var marchScene = currentMarchScene();
    var conf = constants() || {};
    var preview = m && m.season_preview;
    var bTimes = preview && preview.legionSeason && preview.legionSeason.bTimeInfos ? preview.legionSeason.bTimeInfos.size : 0;
    return done({
      module: !!m, map_ui: !!openUI('SeasonMapUI'), queue_ui: !!openUI('SeasonQueueDetailUI'),
      war_id: (m && m.enteredMapId) || '',
      roles: data && data.roles ? data.roles.size : 0,
      legions: data && data.legions ? data.legions.size : 0,
      buildings: data && data.buildings ? data.buildings.size : 0,
      move_infos: data && data.moveInfos ? data.moveInfos.size : 0,
      preview_btime_count: bTimes,
      self: me ? { roleId: num(me.id), name: me.name || '', state: num(me.state), stateName: stateName(me.state),
                   flagId: num(me.flagId), flag: flagName(me.flagId), stealth: isStealth(me),
                   position: me.position ? { x: num(me.position.x), y: num(me.position.y) } : null } : null,
      constants: { MarchSpeed: num(conf.MarchSpeed, 0), MarchSpeedUpCD: num(conf.MarchSpeedUpCD, 0),
                   MarchSpeedUpMinTime: num(conf.MarchSpeedUpMinTime, 0),
                   MarchSpeedUpItem: conf.MarchSpeedUpItem || null, PreEnterMinutes: num(conf.PreEnterMinutes, 0) },
      pending: state.pending, uncertain: state.uncertain, outstanding: state.outstanding,
      attack_latency:attackLatencyStats(),
      marks_enabled: !!state.markTimer, mark_count: state.marks.length,
      ding_power_labels: dingPower.labels.size,
      routes_enabled: !!revealHelper && revealHelper.shouldHideStealthMarch === revealHideMarch,
      rendered_marches: marchScene && marchScene._flyFishManager && marchScene._flyFishManager._flyFishMap
        ? marchScene._flyFishManager._flyFishMap.size : 0,
      mark_error: state.markError, script_version: VERSION
    });
  }

  function stop() {
    stopAutomation('用户停用或会话关闭');
    automation.enabled=false;removeBloodmoonOverlay();
    state.attackWave++;state.attackScope='';state.lastAttackRejection=null;
    ++marksEpoch;
    if (state.markTimer) { clearInterval(state.markTimer); state.markTimer = null; }
    clearMarks();
    disableMarchReveal();
    return done({ stopped: true });
  }

  function reset() {
    if (state.pending || state.outstanding) return bad('仍有操作或请求在途，不能复位', 'uncertain');
    state.uncertain = false; state.speedTimes = 0; state.marchKey = ''; state.battles = 0; state.finalSpeedAttempted = false;
    state.attackWave++;state.attackScope='';state.lastBattleIdentity='';
    state.countedBattleKeys={};state.lastAttackRejection=null;
    automation.speedStopped='';automation.lastAttack=-Infinity;
    detachBattleObserver();
    return done({ reset: true });
  }

  g.e0e1Season = { ready: true, version: VERSION, detachBattleObserver: detachBattleObserver, pendingState: function(){return {pending:state.pending,uncertain:state.uncertain,outstanding:state.outstanding};} };
  var methods = { flags: flags, playerPower: playerPower, voiceSnapshot:voiceSnapshot, voiceRoster:voiceRoster,
    march: march, speedUp: speedUp, candidates: candidates,
    automationConfigure:automationConfigure, automationEvents:automationEvents,
    overlayControl:overlayControl, emergencyRetreat:emergencyRetreat,
    attack: attack, marks: marks, diagnose: diagnose, stop: stop, reset: reset };
  Object.keys(methods).forEach(function (name) { g.e0e1Season[name] = exportCall(name, methods[name]); });
  log('血月战场脚本已就绪：战旗探测/加速/挑战/隐匿状态标注');
})();
