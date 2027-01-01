// ==UserScript==
// @name 血月战场·战旗探测／赶路／挑战／隐匿行军显示
// @description 血月半自动与刨地模式。按全局设置使用游戏界面事件或提前量循环，支持边界鼎标注与自动撤离。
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
  var g = globalThis, VERSION = '2027-01-01-bloodmoon-legion-order-v62', restored = null;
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

  // 仅读取本账号已收到的资料，不遍历请求玩家详情。
  function applyCapturedPower(groups) {
    var replies=g.__e0e1Passive?.replies;
    if(!replies || !g.ROLE)return;
    var account=String(g.ROLE.id)+':'+String(Number(g.ROLE.legion?.legionId)||0);
    var byId=new Map();
    for(var entry of replies.values()){
      if(entry.cmd==='game_getrolepreviewinfo' && entry.account===account)
        byId.set(Number(entry.params.targetId),entry);
    }
    for(var group of groups)for(var member of group.members){
      var hit=byId.get(member.roleId);
      if(!hit)continue;
      var preview=hit.data?.preview;
      if(Number(preview?.id)===member.roleId && Number.isFinite(preview.fightPower) && preview.fightPower>=0){
        member.profile_power=preview.fightPower;
      }
    }
  }

  async function flags() {
    await libs();
    var m = module_();
    if (!m) return bad('血月模块尚未初始化（未进入赛季界面）');
    var data = mapData();
    var now = await serverNow();
    var source = 'none', groups = [];
    if (data && data.roles && data.roles.size) { source = 'season_map'; groups = groupsFromMap(data); applyCapturedPower(groups); }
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
    var info=legion && legion.legionInfo;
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
      try {itemReady=num(lib.helper.getItemCount(item[0]),-1)>=num(item[1])+autoGoldReserve();}catch(e){traceException('item.exception',e);}
      itemNeed=item[0]+'×'+item[1];
    }
    var reasons=[];
    if(!now)reasons.push('服务器时钟未就绪');
    if(!isFinite(interval) || interval<0)reasons.push('加速间隔配置未就绪');
    if(num(me.state)!==2 || !move || !move.to)reasons.push('当前没有正在进行的行军');
    if(remainMs<8000)reasons.push('剩余不足8秒，不再赶路');
    if(cooldownUntil>now+(args._automation_epoch!==undefined?num(args.lead_ms):0))reasons.push('等待赶路间隔（剩余'+Math.ceil((cooldownUntil-now)/1000)+'秒）');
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
    if(state.uncertain && args._automation_epoch===undefined)return bad('前次操作结果未知，已停止自动操作','uncertain');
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
      if(args._automation_epoch!==undefined && remaining<num(constants()?.MarchSpeedUpMinTime)*1000)
        return bad('低于游戏加速时间下限','unavailable');
      if(!me || num(me.state)!==2 || !move || !move.to || !isFinite(now) || now<=0 || remaining<8000 ||
          String(module_().enteredMapId)!==String(fresh.war_id) ||
          marchIdentity(module_(),me,move)!==fresh.march_key)return bad('发送前行军状态已变化','waiting');
      var finalAttempt=remaining<=10000;
      if(finalAttempt && state.finalSpeedAttempted)return bad('本次行军已尝试最后一次赶路','waiting');
      if(finalAttempt)state.finalSpeedAttempted=true;
      var previousSpeed=state.lastSpeedAt;
      state.lastSpeedAt=now;
      trace('speed.preflight',{warId:fresh.war_id,remaining:remaining,finalAttempt:finalAttempt,
        intervalSeconds:fresh.speed_up.interval_seconds,times:state.speedTimes,limit:limit});
      if(args._automation_epoch!==undefined)automationEvent('speed_sent',{message:'发起赶路',request_seq:++automation.speedSeq,
        march_key:state.marchKey,war_id:fresh.war_id,remaining_ms:remaining,interval_seconds:fresh.speed_up.interval_seconds});
      noteSpeedSent(move);
      var arriveBefore=num(move.arrive);
      var receipt=await directRequest('moveSpeedUp',{warId:fresh.war_id});
      try{collectMoveSamples();}catch(error){traceException('timing.sample.exception',error);}
      var failure=checkReceipt(receipt,'赶路');
      if(failure && failure.status==='uncertain' && args._automation_epoch!==undefined)
        return speedOutcomeUnknown(arriveBefore,previousSpeed,failure.message);
      if(failure){
        // A definite rejection consumed no successful speed-up. Recheck after
        // the configured interval; the final-window attempt is never repeated.
        if(failure.status==='rejected'){
          if(args._automation_epoch!==undefined)state.lastSpeedAt=previousSpeed;
          return {ok:false,status:'retry_later',message:failure.message};
        }
        return failure;
      }
      state.speedTimes++;
      return done({confirmed:true,times:state.speedTimes,mode:'direct',final_attempt:finalAttempt});
    }catch(e){
      if(state.dispatched && args._automation_epoch!==undefined)return speedOutcomeUnknown(arriveBefore,previousSpeed,(e && e.message)||String(e));
      return bad((e && e.message)||e,state.dispatched?'uncertain':'unavailable');
    }
    finally{state.pending=false;}
  }
  // 自动加速的回执超时或丢失（小概率）：不锁死整场，看到达时刻是否已经提前来判断是否生效；没生效就稍后重试。
  function speedOutcomeUnknown(arriveBefore, previousSpeed, message) {
    state.uncertain=false;
    var me=myRole(), data=mapData(), move=me && data && data.moveInfos && data.moveInfos.get(me.id);
    if(arriveBefore>0 && move && num(move.arrive)>0 && num(move.arrive)<arriveBefore-500){
      state.speedTimes++;
      automationEvent('speed_unknown_applied',{message:String(message),arrive_before:arriveBefore,arrive:num(move.arrive)},'WARNING');
      return done({confirmed:true,times:state.speedTimes,mode:'direct',verified_by_arrive:true});
    }
    state.lastSpeedAt=previousSpeed;
    automationEvent('speed_unknown_retry',{message:String(message)},'WARNING');
    return {ok:false,status:'retry_later',wait_ms:2000,message:'赶路回执未知，未见生效，稍后重试'};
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
  // ── 胜率模型（3334 场实战拟合，见 docs/bloodmoon-auto-plan.md）──
  // 等效战力 = 本体战力 × 赛季伤害倍率^β × 耐力系数；P(攻方胜) = logistic(c + α·ln(攻方等效/守方等效))。
  // 我方主动出手不计攻方优势（c=0）；判断"会不会被打"时对方是攻方（c=0.819）。
  var WIN={c:0.8186,alpha:13.2478,beta:0.41217,knots:[1,10,20,30,40,50,60,70,80,90,100],
    u:[-0.9956,-0.8473,-0.4919,-0.4010,-0.3372,-0.1949,-0.1949,-0.1318,-0.0717,-0.0545,0]};
  var seasonMultCache={source:null,levels:null};
  function seasonLevelRows() {
    var cfg=lib.data && lib.data.SeasonWarRestraintLevelUpCfg;
    if(!cfg)return null;
    if(seasonMultCache.source===cfg)return seasonMultCache.levels;
    // The game reads `SeasonWarRestraintLevelUpCfg.list` filtered by globalSeason.id; we take the newest season present.
    var src=cfg.list || cfg.config || cfg, rows=[], bySeason={};
    if(Array.isArray(src))rows=src; else each(src,function(row){if(row && typeof row==='object')rows.push(row);});
    rows.forEach(function(row){
      if(row.level===undefined)return;
      var season=num(row.seasonId), attrs={};
      (row.attr || []).forEach(function(a){each(a,function(v,k){attrs[k]=num(v)/1e4;});});
      (bySeason[season]=bySeason[season] || {})[num(row.level)]=attrs;
    });
    var seasons=Object.keys(bySeason).map(Number).sort(function(a,b){return a-b;});
    var wanted=num(module_() && (module_().seasonId || module_().globalSeason && module_().globalSeason.id));
    seasonMultCache.source=cfg;
    seasonMultCache.levels=bySeason[wanted] || bySeason[seasons[seasons.length-1]] || null;
    return seasonMultCache.levels;
  }
  function seasonMultiplier(level) {
    var rows=seasonLevelRows(), a=rows && rows[Math.max(0,Math.round(num(level)))];
    if(!a)return 1;
    var dmg=num(a['200103']), rate=num(a['200105']), crit=num(a['200107']);
    return (1+dmg)*(1+Math.max(0.05,rate)*crit);
  }
  function energyFactor(energy) {
    var e=Math.max(1,Math.min(100,num(energy,100))), k=WIN.knots, u=WIN.u;
    for(var i=1;i<k.length;i++)if(e<=k[i]){
      var t=(e-k[i-1])/(k[i]-k[i-1]);return Math.exp(u[i-1]+t*(u[i]-u[i-1]));
    }
    return 1;
  }
  function effectivePower(role) {
    var base=num(role && role.planPower && role.planPower[0]) || num(role && role.power);
    if(base<=0)return 0;
    return base*Math.pow(seasonMultiplier(role.flagLv),WIN.beta)*energyFactor(role.energy);
  }
  // Probability that `attacker` beats `defender` when attacker starts the fight.
  function attackWinProbability(attacker,defender,attackerBonus) {
    var a=effectivePower(attacker), d=effectivePower(defender);
    if(a<=0 || d<=0)return 0;
    var z=(attackerBonus?WIN.c:0)+WIN.alpha*Math.log(a/d);
    return 1/(1+Math.exp(-z));
  }
  // Win probability when *I* challenge `target` (no attacker bonus, as decided).
  function myAttackWin(me,target) { return attackWinProbability(me,target,false); }
  // Probability that I survive when `enemy` challenges me (enemy keeps the attacker bonus).
  function mySurvival(me,enemy) { return 1-attackWinProbability(enemy,me,true); }

  // Diagnostics: win probability, survival and relation verdict for one role (used by tests and the panel).
  function winCheck(args) {
    var data=mapData(), me=myRole(), role=data && data.roles && data.roles.get(num(args && args.roleId)), m=module_();
    if(!me || !role)return done({ok:false});
    var side=num(m && m.getSeasonMapMySideId && m.getSeasonMapMySideId()) || num(me.lId);
    var attack=Object.assign({},automation.config && automation.config.attack || {},args && args.win_rate!==undefined?{win_rate:args.win_rate}:{});
    return done({ok:true,win:myAttackWin(me,role),survive:mySurvival(me,role),relation:relationOf(role.lId,side),
      allowed:targetEligible(me,role,attack,side),my_effective:effectivePower(me),effective:effectivePower(role)});
  }
  // ── 阴司关系：敌对 / 中立 / 友方（插件管理器里设置）──
  var relationState={war:null,diggers:{}};
  function relationConfig() { return automation && automation.config && automation.config.relations || null; }
  function relationOf(lId, side) {
    var cfg=relationConfig(), id=num(lId);
    if(id>0 && id===num(side))return 'self';
    if(!cfg)return 'enemy';
    var value=cfg.legions && cfg.legions[String(id)];
    return value==='ally' || value==='neutral' || value==='enemy' ? value : (cfg.default==='neutral'?'neutral':'enemy');
  }
  // Remember ally roles seen fighting guards on buildings owned by my side ("刨我方鼎").
  function observeAllyDiggers(data, side, now) {
    var m=module_();
    if(!data || !data.buildings || side<=0)return;
    if(relationState.war!==(m && m.enteredMapId)){relationState.war=m && m.enteredMapId;relationState.diggers={};}
    relationState.observedAt=now || clockNow();
    data.buildings.forEach(function(building){
      if(num(building && building.ownerId)!==side || !building.battleInfo || !building.battleInfo.forEach)return;
      building.battleInfo.forEach(function(battle,rid){
        var role=data.roles && data.roles.get(rid), tId=num(battle && battle.tId);
        if(role && tId>0 && tId<100000 && relationOf(role.lId,side)==='ally')relationState.diggers[rid]=now || clockNow();
      });
    });
  }
  // May I attack this role at all (relations only; win probability is checked separately)?
  function relationAllows(role, side, now) {
    var rel=relationOf(role && role.lId, side), cfg=relationConfig();
    if(rel==='self')return false;
    if(rel!=='ally')return true;
    var line=num(cfg && cfg.ally_farm_line_wan)*10000;
    if(line<=0 || unflaggedPower(role)>=line)return false;
    var clock=num(now) || clockNow();
    if(!relationState.observedAt || Math.abs(clock-relationState.observedAt)>500){
      relationState.observedAt=clock;observeAllyDiggers(mapData(), side, clock);
    }
    var seen=relationState.diggers[role.id];
    if(!seen)return false;
    return cfg.ally_farm_rule==='grudge' || num(now)-seen<=8000;
  }
  // 先打谁：玩家在面板拖出来的顺序优先；没排到的接在后面，敌对先于中立。数字小的先打。
  function legionRank(lId, side) {
    var cfg=relationConfig(), order=cfg && cfg.order || [], at=order.indexOf(String(num(lId)));
    return at>=0?at:order.length+(relationOf(lId, side)==='neutral'?1:0);
  }
  function relationRank(role, side) { return legionRank(role && role.lId, side); }
  // Shared eligibility for every target picker: relations, win rate (when configured) and the power cap.
  function targetEligible(me, role, args, side) { return !ineligibleReason(me, role, args, side); }
  // 空串 = 可以打；否则是不打的原因，和选人用同一套判断，日志不会与实际行为不一致。
  function ineligibleReason(me, role, args, side) {
    if(!me || !role)return 'missing';
    var mine=unflaggedPower(me) || num(me.power), power=unflaggedPower(role) || num(role.power), limit=num(args && args.power_limit);
    var rate=num(args && args.win_rate)/100;
    if(mine<=0 || power<=0)return 'power_unknown';
    if(rate>0){
      if(!relationAllows(role, side, clockNow()))return 'relation_'+relationOf(role.lId, side);
      if(limit>0 && power>=limit)return 'power_limit';
      return myAttackWin(me,role)>=rate?'':'win_rate';
    }
    var ceiling=limit>0?Math.min(mine,limit):mine;
    return power<ceiling?'':'power_limit';
  }

  // ── 复盘日志：只读，写进事件缓冲；任何异常都不影响战斗逻辑 ──
  var recap={phase:null,war:null,self:null,legions:'',battles:0,unhook:null,error:''};
  function recapSafe(job) {
    try {return job();}
    catch(error){
      if(recap.error!==String(error)){recap.error=String(error);traceException('recap.exception',error);}
      return null;
    }
  }
  function mySide(m, me) { return num(m && m.getSeasonMapMySideId && m.getSeasonMapMySideId()) || num(me && me.lId); }
  function percentOf(value) { return Math.round(value*1000)/10; }
  function roleBrief(role, me, side) {
    return recapSafe(function(){
      if(!role)return null;
      return {id:num(role.id),name:role.name || '',lId:num(role.lId),relation:relationOf(role.lId,side),state:num(role.state),
        power:unflaggedPower(role) || num(role.power),flagLv:num(role.flagLv),energy:num(role.energy),
        win:percentOf(myAttackWin(me,role)),survive:percentOf(mySurvival(me,role))};
    });
  }
  function selfBrief(me) {
    return recapSafe(function(){
      if(!me)return null;
      return {state:num(me.state),node:me.position?num(me.position.x)+'_'+num(me.position.y):'',power:unflaggedPower(me) || num(me.power),
        energy:num(me.energy),hp:num(me.curHP),flagLv:num(me.flagLv),die:num(me.dieNum),revives:num(me.reTimes),free_revive:!!me.allowRevive};
    });
  }
  // 没有合法目标时，逐个写明附近的人为什么不打。
  function logSkipped(rows, me, args, node, check) {
    recapSafe(function(){
      var side=mySide(module_(),me), data=mapData(), clock=num(lib.clock && lib.clock.serverTime), out=[];
      (rows || []).forEach(function(row){
        var role=row && row.role;
        if(!role || num(role.id)===num(me.id) || num(role.lId)===side || out.length>=16)return;
        var move=data && data.moveInfos && data.moveInfos.get(role.id), why=ineligibleReason(me,role,args,side);
        if(!why && num(role.state)!==1)why='state_'+num(role.state);
        if(!why && move && num(move.arrive)>clock)why='arriving';
        if(!why && uiAttack.deferred[role.id]===uiRoleKey(role))why='waiting_change_after_reply';
        if(!why && !check(role))why='game_denied';
        out.push(Object.assign({why:why || 'ok'},roleBrief(role,me,side)));
      });
      if(out.length)automationEvent('attack_skipped',{node:node,win_rate:num(args.win_rate),power_limit:num(args.power_limit),rows:out},'DEBUG');
    });
  }
  function bindRecap() {
    if(recap.unhook)return;
    recapSafe(function(){
      var signals=lib.signalMod && lib.signalMod.SeasonMapInnerSignal, signal=signals && signals.mySeasonRoleExitedBattle;
      if(!signal || typeof signal.on!=='function' || typeof signal.off!=='function')return;
      var ended=function(info){
        recapSafe(function(){
          var m=module_(), me=myRole(), data=mapData(), side=mySide(m,me);
          info=info || {};
          automationEvent('battle_result',{n:++recap.battles,result:info.isWin===true?'胜':info.isWin===false?'负':'未知',
            guard:info.isRobot===true,me_attack:info.isMeAtk===true,node:String(info.buildingId || ''),server_time:clockNow(),
            other:info.isRobot?null:roleBrief(data && data.roles && data.roles.get(info.other),me,side) || {id:num(info.other)},self:selfBrief(me)});
        });
      };
      signal.on(ended,recap);recap.unhook=function(){signal.off(ended,recap);};
    });
  }
  function unbindRecap() { var undo=recap.unhook;recap.unhook=null;if(undo)recapSafe(undo); }
  // 随悬浮窗每 300ms 看一次，只在变化时记：战场阶段、本场阴司与关系、自己的状态。
  function recapTick() {
    recapSafe(function(){
      var m=module_(), phase=battlefieldPhase(), war=String(m && m.enteredMapId || '');
      if(phase!==recap.phase || war!==recap.war){
        automationEvent('battle_phase',{phase:phase,from:recap.phase,war:war,server_time:clockNow()});
        recap.phase=phase;recap.war=war;recap.self=null;recap.legions='';
      }
      var me=phase==='battle'?myRole():null, side=mySide(m,me);
      if(!me)return;
      var legions=mapLegions().map(function(row){
        return {id:row.id,name:row.name,members:row.members,relation:relationOf(row.id,side)};
      });
      var key=JSON.stringify(legions.map(function(row){return [row.id,row.name,row.relation];}));
      if(legions.length && key!==recap.legions){recap.legions=key;automationEvent('battle_legions',{war:war,side:side,legions:legions});}
      var now=selfBrief(me);
      key=[now.state,now.node,now.die,now.revives].join(':');
      if(recap.self && recap.self.key===key)return;
      var data=mapData(), move=now.state===2 && data && data.moveInfos && data.moveInfos.get(me.id);
      automationEvent('self_state',Object.assign({from:recap.self?stateName(recap.self.state):'',to:stateName(now.state),server_time:clockNow()},now,
        now.state===3?{battle:battleKey(m,me),kind:battleKindFor(m,me)}:{},
        move && move.to?{to_node:num(move.to.x)+'_'+num(move.to.y),arrive:num(move.arrive)}:{}));
      recap.self={key:key,state:now.state};
    });
  }

  // ── 落地延迟校准：发出时刻（游戏时钟）→ 服务器处理时刻 ──
  // 实测：请求到达即处理（时间戳不对齐任何帧），下发约每 75ms 攒批。RTT/2 混入了攒批等待和游戏时钟偏差，
  // 所以直接用带服务器时间戳的回执测量：挑战（我方开战时刻）、加速（2×新到达−旧到达）、行军（出发时刻）。
  var timing={samples:{challenge:[],speed:[],march:[]},pendingSpeed:null,pendingMarch:null,
    bursts:{},shotStats:{},hook:{map:null,originals:null},patchQueued:false};
  var KIND_OFFSET={challenge:0,speed:10,march:0};
  function clockNow() { return num(lib.clock && lib.clock.serverTime); }
  function percentile(sorted,p) {
    if(!sorted.length)return 0;
    return sorted[Math.min(sorted.length-1,Math.max(0,Math.round(p*(sorted.length-1))))];
  }
  function addLandingSample(kind,value,meta) {
    if(!(value>5 && value<3000) || !timing.samples[kind])return false;
    var list=timing.samples[kind];list.push(Math.round(value));
    if(list.length>20)list.shift();
    automationEvent('landing_sample',Object.assign({kind:kind,value:Math.round(value),count:list.length},meta||{}),'DEBUG');
    return true;
  }
  function landingEstimate(kind,fallback) {
    var own=timing.samples[kind] || [], values=own.slice(), source=kind;
    if(values.length<5){
      // Borrow other request kinds, shifted by their measured (or default) systematic offset.
      var ownMedian=own.length>=3?percentile(own.slice().sort(function(a,b){return a-b;}),.5):null;
      Object.keys(timing.samples).forEach(function(other){
        var list=timing.samples[other];
        if(other===kind || !list.length)return;
        var shift=KIND_OFFSET[kind]-KIND_OFFSET[other];
        if(ownMedian!==null && list.length>=3)shift=ownMedian-percentile(list.slice().sort(function(a,b){return a-b;}),.5);
        list.forEach(function(v){values.push(v+shift);});
      });
      source='pooled';
    }
    if(values.length<5){
      var base=Math.max(0,Math.min(10000,num(fallback,150)));
      return {low:base,high:base+15,median:base,count:own.length,source:'fallback'};
    }
    values.sort(function(a,b){return a-b;});
    return {low:percentile(values,.1),high:percentile(values,.9),median:percentile(values,.5),count:own.length,source:source};
  }
  function barrierFor(args,kind) {
    var tuned=args && args.auto_tune?tuneOffset(kind || 'arrival'):0;
    if(kind==='guard')return num(args && args.barrier_guard_ms,10)+tuned;
    if(kind==='battle')return num(args && args.barrier_battle_ms,0)+tuned;
    return num(args && args.barrier_arrival_ms,0)+tuned;
  }
  function shotGap(args) {
    var configured=num(args && args.shot_gap_ms);
    if(configured>0)return configured;
    var e=landingEstimate('challenge',args && args.lead_ms);
    return Math.max(10,e.high-e.low+5);
  }
  // Lead for an event of the given kind: send at event + barrier - low landing delay.
  function calibratedLead(args,kind,requestKind) {
    return landingEstimate(requestKind || 'challenge',args && args.lead_ms).low-barrierFor(args,kind);
  }
  function battleKindFor(m,role) {
    try {
      var battle=m && typeof m.seasonMapFindBattleByRoleId==='function' && m.seasonMapFindBattleByRoleId(role.id);
      // Same rule as the game's getBuildingOpSnapshot: 0 < tId < 100000 is a guard (robot) defender.
      return battle && num(battle.tId)>0 && num(battle.tId)<100000 ? 'guard' : 'battle';
    } catch(error){return 'battle';}
  }
  // Busy-wait the last few milliseconds: timers in the game thread can fire a frame late.
  function spinUntil(target,maxMs) {
    var stop=latencyNow()+Math.max(0,maxMs||20), guard=0, start=clockNow();
    // Give up quickly when the clock does not advance inside one task (it never will then).
    while(clockNow()<target && latencyNow()<stop && ++guard<5000000){
      if(guard===20000 && clockNow()===start)break;
    }
    return clockNow();
  }
  function collectChallengeSamples() {
    var m=module_(), me=myRole();
    if(!m || !me || typeof m.seasonMapFindBattleByRoleId!=='function')return;
    var battle;
    try {battle=m.seasonMapFindBattleByRoleId(me.id);} catch(error){return;}
    var start=num(battle && battle.startTime);
    if(!start || num(battle.tId)===num(me.id))return;
    for(var i=state.attackRequests.length-1;i>=0;i--){
      var row=state.attackRequests[i];
      if(row.sampled || !row.sent_clock || row.roleId!==num(battle.tId) || row.selfId!==num(me.id))continue;
      if(row.status!=='accepted' && row.status!=='late_accepted')continue;
      if(start<row.sent_clock || start>row.sent_clock+3000)continue;
      row.sampled=true;row.start_time=start;
      if(row.event_at)row.landing_offset=start-row.event_at;
      addLandingSample('challenge',start-row.sent_clock,{request_seq:row.seq,shot:row.shot});
      automationEvent('shot_landed',{request_seq:row.seq,shot:row.shot,roleId:row.roleId,event:row.event_kind,
        event_at:row.event_at,start_time:start,landing_offset:row.landing_offset,sent_clock:row.sent_clock,
        planned_send:row.planned_send,low:row.low,high:row.high});
      break;
    }
  }
  function noteSpeedSent(move) {
    timing.pendingSpeed=move?{sent:clockNow(),old:num(move.arrive),at:latencyNow()}:null;
  }
  function noteMarchSent(move) {
    timing.pendingMarch={sent:clockNow(),prevStart:num(move && move.start),at:latencyNow()};
  }
  function collectMoveSamples() {
    var me=myRole(), data=mapData(), move=me && data && data.moveInfos && data.moveInfos.get(me.id);
    var p=timing.pendingSpeed;
    if(p && latencyNow()-p.at>5000)p=timing.pendingSpeed=null;
    if(p && move && num(move.arrive)>0 && num(move.arrive)<p.old){
      timing.pendingSpeed=null;
      addLandingSample('speed',2*num(move.arrive)-p.old-p.sent,{old:p.old,arrive:num(move.arrive)});
    }
    var q=timing.pendingMarch;
    if(q && latencyNow()-q.at>5000)q=timing.pendingMarch=null;
    if(q && move && num(move.start)>0 && num(move.start)!==q.prevStart && num(move.start)>=q.sent-50){
      timing.pendingMarch=null;
      addLandingSample('march',num(move.start)-q.sent,{start:num(move.start)});
    }
  }
  // ── 第五期：进场节点与敌方反应学习、复活进场连发（默认关闭）、门槛自动校准（默认关闭）──
  function freshLearn(war) { return {war:war,states:{},arrive:{},battleEnd:{},available:{},reaction:{},spawns:{},battles:{},tune:{}}; }
  var learn=freshLearn(null);
  function observeRoles() {
    var data=mapData(), m=module_();
    if(!data || !data.roles || !m)return;
    if(learn.war!==m.enteredMapId)learn=freshLearn(m.enteredMapId);
    var now=num(lib.clock && lib.clock.serverTime) || clockNow();
    data.roles.forEach(function(role,id){
      var st=num(role && role.state), prev=learn.states[id];
      if(st===2){var mv=data.moveInfos && data.moveInfos.get(id);if(mv)learn.arrive[id]=num(mv.arrive);}
      if(st===3){var end=num(m.getTimerByRole && m.getTimerByRole(role,null)?.endTime);if(end>0)learn.battleEnd[id]=end;}
      if(prev!==undefined && prev!==st && st===1){
        // When did this role become challengeable? Use the server event time, not when we noticed.
        learn.available[id]=prev===2 && learn.arrive[id]?learn.arrive[id]:prev===3 && learn.battleEnd[id]?learn.battleEnd[id]:now;
        var p=role.position;
        if(prev===0 && p){
          var lid=String(num(role.lId)), key=p.x+'_'+p.y, spawns=learn.spawns[lid]=learn.spawns[lid] || {};
          spawns[key]=(spawns[key] || 0)+1;
          automationEvent('spawn_seen',{lId:num(role.lId),node:key,count:spawns[key]},'DEBUG');
        }
      }
      learn.states[id]=st;
    });
    each(data.buildings,function(building){
      if(!building || !building.battleInfo || !building.battleInfo.forEach)return;
      building.battleInfo.forEach(function(battle,attackerId){
        var start=num(battle && battle.startTime), key=attackerId+':'+start, def=num(battle && battle.tId);
        if(!start || learn.battles[key])return;
        learn.battles[key]=start;
        var since=learn.available[def];
        if(def<100000 || !since || start<since-500 || start-since>30000)return;
        var rows=learn.reaction[attackerId]=learn.reaction[attackerId] || [];
        rows.push(Math.max(0,start-since));
        if(rows.length>20)rows.shift();
      });
    });
    for(var k in learn.battles)if(now-learn.battles[k]>120000)delete learn.battles[k];
  }
  // Fastest typical reaction (10th percentile, ms) of a role when a target becomes available; null if never seen.
  function reactionOf(roleId) {
    var rows=learn.reaction[roleId];
    return rows && rows.length>=3?percentile(rows,0.1):null;
  }
  function reactionSummary() {
    var ids=Object.keys(learn.reaction), out=[];
    if(!ids.length)return out;
    var data=battlefieldPhase()==='battle'?mapData():null;
    ids.forEach(function(id){
      var rows=learn.reaction[id], role=data && data.roles && data.roles.get(Number(id));
      if(rows.length>=3)out.push({roleId:Number(id),name:String(role && role.name || ''),count:rows.length,
        p10:Math.round(percentile(rows,0.1)),median:Math.round(percentile(rows,0.5))});
    });
    return out.sort(function(a,b){return a.p10-b.p10;}).slice(0,20);
  }
  // 门槛自动校准：同一事件第一发被拒而第二发被受理，说明第一发落地早于门槛 → 该类门槛 +5ms；
  // 第一发连续 10 次中 9 次以上被受理 → −2ms。只调整加在配置值之上的偏移，范围 0～50ms。
  function tuneOffset(kind) { return num(learn.tune[kind] && learn.tune[kind].offset); }
  function noteShotOutcome(record) {
    var args=automation.config && automation.config.attack;
    if(!args || !args.auto_tune || !record.burst || !record.event_kind || !(record.shot===1 || record.shot===2))return;
    var t=learn.tune[record.event_kind]=learn.tune[record.event_kind] || {offset:0,bursts:{},history:[]};
    var b=t.bursts[record.burst]=t.bursts[record.burst] || {};
    b[record.shot]=/accepted/.test(record.status)?'ok':record.status==='rejected'?'no':'unknown';
    if(!b[1] || (b[1]==='no' && !b[2]) || b.done)return;
    b.done=true;
    t.history.push(b[1]==='ok'?'first':b[2]==='ok'?'second':'none');
    if(t.history.length>10)t.history.shift();
    var before=t.offset;
    if(b[1]==='no' && b[2]==='ok')t.offset=Math.min(50,t.offset+5);
    else if(t.history.length>=10 && t.history.filter(function(h){return h==='first';}).length>=9)t.offset=Math.max(0,t.offset-2);
    if(t.offset!==before)automationEvent('barrier_tuned',{kind:record.event_kind,offset_ms:t.offset,history:t.history.slice()});
    var keys=Object.keys(t.bursts);
    if(keys.length>64)delete t.bursts[keys[0]];
  }

  // 双发试验后改单发（attack.adaptive_shots）：每类事件（到达 / 对战结束 / 守卫结束）先双发 12 次，
  // 只统计至少一发被受理的那几次（两发都被拒多半是目标被别人抢了，不是时机问题）：
  // 第一发受理 ≥90% → 只发早的那一发；≤30% → 只发晚的那一发（第一发时刻 + 间隔）；其余继续双发。
  // 单发期间连续 3 次被拒，或已用单发 5 分钟，就回到双发重新试验（网络抖动会变）。
  var SHOT_TRIAL=12, SHOT_RETEST_MS=300000, SHOT_MISSES=3;
  function shotState(kind) {
    var all=learn.shots=learn.shots || {};
    return all[kind]=all[kind] || {mode:'double',trial:[],misses:0,since:latencyNow(),bursts:{}};
  }
  function shotMode(args, kind) {
    // 到达固定双发：单发早几毫秒就会被拒，补一发要 200ms，人往往已被别人抢走（12-26 实战）。
    if(!args || !args.adaptive_shots || kind==='arrival')return 'double';
    var st=shotState(kind);
    if(st.mode!=='double' && latencyNow()-st.since>SHOT_RETEST_MS)setShotMode(kind,'double','定时重新试验');
    return st.mode;
  }
  function setShotMode(kind, mode, why) {
    var st=shotState(kind), before=st.mode;
    st.mode=mode;st.since=latencyNow();st.misses=0;
    if(mode==='double')st.trial=[];
    if(before!==mode)automationEvent('shot_mode',{kind:kind,mode:mode,from:before,reason:why,trial:st.trial.slice()});
  }
  function noteAdaptiveShot(record) {
    var args=automation.config && automation.config.attack;
    if(!args || !args.adaptive_shots || !record.burst || !record.event_kind || !(record.shot===1 || record.shot===2) || record.event_kind==='arrival')return;
    var st=shotState(record.event_kind), b=st.bursts[record.burst]=st.bursts[record.burst] || {mode:record.burst_mode || 'double'};
    var ok=/accepted/.test(record.status), no=record.status==='rejected';
    if(!ok && !no)return;
    b[record.shot]=ok?'ok':'no';
    var keys=Object.keys(st.bursts);
    if(keys.length>64)delete st.bursts[keys[0]];
    if(b.done)return;
    if(b.mode!=='double'){
      b.done=true;
      if(st.mode!==b.mode)return;
      if(ok){st.misses=0;return;}
      if(++st.misses>=SHOT_MISSES)setShotMode(record.event_kind,'double','单发连续 '+SHOT_MISSES+' 次被拒');
      return;
    }
    var outcome=b[1]==='ok'?'first':b[1]==='no' && b[2]==='ok'?'second':b[1]==='no' && b[2]==='no'?'none':null;
    if(!outcome)return;
    b.done=true;
    if(outcome==='none' || st.mode!=='double')return;
    st.trial.push(outcome);
    if(st.trial.length<SHOT_TRIAL)return;
    var first=st.trial.filter(function(o){return o==='first';}).length/st.trial.length;
    if(first>=0.9)setShotMode(record.event_kind,'early','第一发受理 '+Math.round(first*100)+'%');
    else if(first<=0.3)setShotMode(record.event_kind,'late','第一发受理 '+Math.round(first*100)+'%');
    else st.trial.shift();   // 继续双发，按最近 12 次滚动评估
  }
  function shotModes() {
    var out={};
    Object.keys(learn.shots || {}).forEach(function(kind){if(kind!=='arrival')out[kind]=learn.shots[kind].mode;});
    return out;
  }

  function onMapPatched() {
    timing.patchQueued=false;
    try {observeRoles();} catch(error){traceException('learn.exception',error);}
    try {collectChallengeSamples();collectMoveSamples();}
    catch(error){traceException('timing.sample.exception',error);}
    // Re-plan immediately on every server delta instead of waiting for the next poll.
    if(automation.config && automation.config.attack.enabled && automation.config.attack.mode==='predictive' &&
        automation.config.attack.calibrate && !retreat.active){
      if(automation.attackTimer!==null){clearTimeout(automation.attackTimer);automation.attackTimer=null;}
      attackTick(automation.epoch);
    }
  }
  function hookTimingMap() {
    var target=g.SEASON_MAP;
    if(!target || target===timing.hook.map)return;
    unhookTimingMap();
    var originals={};
    ['setValue','overrideValue'].forEach(function(name){
      var fn=target[name];
      if(typeof fn!=='function')return;
      originals[name]={own:Object.prototype.hasOwnProperty.call(target,name),fn:fn};
      var wrapper=function(){
        var result=fn.apply(this,arguments);
        if(this===g.SEASON_MAP && !timing.patchQueued){
          timing.patchQueued=true;
          Promise.resolve().then(onMapPatched);
        }
        return result;
      };
      wrapper.__e0e1Timing=true;
      target[name]=wrapper;
    });
    timing.hook.map=target;timing.hook.originals=originals;
  }
  function unhookTimingMap() {
    var target=timing.hook.map, originals=timing.hook.originals;
    if(target && originals)Object.keys(originals).forEach(function(name){
      // Another wrapper (the recorder) may sit above ours; leave the chain intact then.
      if(!target[name] || !target[name].__e0e1Timing)return;
      if(originals[name].own)target[name]=originals[name].fn; else delete target[name];
    });
    timing.hook.map=null;timing.hook.originals=null;
  }
  function timingSummary(args) {
    var out={};
    ['challenge','speed','march'].forEach(function(kind){out[kind]=landingEstimate(kind,args && args.lead_ms);});
    var rows=state.attackRequests.filter(function(row){return row.shot;}), shots={};
    [1,2].forEach(function(n){
      var list=rows.filter(function(row){return row.shot===n && row.finished;});
      shots[n]={sent:list.length,accepted:list.filter(function(row){return /accepted/.test(row.status);}).length};
    });
    var offsets=rows.filter(function(row){return row.landing_offset!==undefined;}).map(function(row){return row.landing_offset;}).sort(function(a,b){return a-b;});
    out.shots=shots;out.landing_offset_median=offsets.length?percentile(offsets,.5):null;
    out.gap_ms=shotGap(args);
    out.shot_modes=args && args.adaptive_shots?shotModes():{};
    return out;
  }
  function effectiveAttackLead(args, kind) {
    if(args && args.mode==='event')return 0;
    var configured=Math.max(0,Math.min(10000,num(args && args.lead_ms)));
    if(configured===0)return 0;
    if(args && args.calibrate===true)return Math.max(0,calibratedLead(args,kind || 'arrival'));
    if(!args || args.dynamic_lead!==true)return configured;
    var stats=attackLatencyStats();
    return stats.sample_count ? Math.min(10000,Math.ceil(stats.mean_one_way_ms)) : configured;
  }
  function attackContext(m, me, args, now) {
    var phase = num(me.state), timer = battleTimerFor(m, me), data = mapData();
    var eventKind = phase === 3 ? battleKindFor(m, me) : 'arrival';
    var lead = effectiveAttackLead(args, eventKind);
    var move = phase === 2 && data && data.moveInfos && data.moveInfos.get(me.id);
    var end = phase === 2 ? num(move && move.arrive) : num(timer && timer.endTime);
    var early = lead > 0 && now > 0 && end > 0 && end - now <= lead && (phase === 2 || phase === 3);
    var position = early && phase === 2 && move && move.to ? move.to : me.position;
    return {x:num(position && position.x), y:num(position && position.y), early:early, lead_ms:lead,
      kind:early ? (phase === 2 ? 'arrival' : 'battle') : '', end:end, event_kind:eventKind,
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
        var targetLead = args.calibrate===true ? effectiveAttackLead(args,'arrival') : context.lead_ms;
        // Calibrated mode predicts the end of the target's own battle/guard from server timestamps.
        var targetBattle = null;
        if (args.calibrate===true && args.mode!=='event' && num(role.state)===3 && clock>0 && typeof m.getTimerByRole==='function') {
          try {
            var kind = battleKindFor(m, role), timer = m.getTimerByRole(role, null), end = num(timer && timer.endTime);
            if (end>0) targetBattle = {kind:kind, end:end, lead:effectiveAttackLead(args,kind)};
          } catch (e) { traceException('target.timer.exception', e, {roleId:role.id}); }
        }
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
        var battleWindow = 0, battleEnding = false;
        if (targetBattle) {
          battleWindow = Math.max(0, targetBattle.end - clock - targetBattle.lead);
          battleEnding = battleWindow===0;
          if (!battleEnding) reasons.push('目标战斗中');
        }
        // 隐匿只作为展示信息：可见队列里的目标能不能打，仍按上面的公开资格判断。
        out.push({
          roleId: num(role.id), name: role.name || '', power: num(role.power),
          planPower: Array.isArray(role.planPower) ? num(role.planPower[0]) : 0,
          legionId: num(role.lId), flagId: num(role.flagId), flag: flagName(role.flagId),
          state: num(role.state), stateName: stateName(role.state), stealth: isStealth(role),
          arriveAt: num(item.arriveAt), attackable: reasons.length === 0, reasons: reasons,
          arrival_window_ms:arrivalWindow,incoming:!!incoming,
          battle_window_ms:battleWindow,battle_ending:battleEnding,
          event_kind:incoming?'arrival':(battleEnding?targetBattle.kind:''),
          event_at:incoming?num(targetMove.arrive):(battleEnding?targetBattle.end:0), retry_deferred:!!state.lastAttackRejection && state.lastAttackRejection.roleId===num(role.id)
        });
      });
      return out;
    }
    // The game's attack/defense queues omit roles that are fighting. Calibrated mode adds them back
    // so the end of their battle (server start + duration) can be targeted.
    function battlingEntries(source) {
      if (args.calibrate!==true || args.mode==='event' || !source || !Array.isArray(source.battleQueue)) return [];
      var seen = {}, out = [];
      source.battleQueue.forEach(function (b) {
        [b && b.attacker, b && !b.robotDefender ? b.defender : null].forEach(function (role) {
          if (!role || seen[role.id] || num(role.id)===num(me.id) || (mySide>0 && num(role.lId)===mySide)) return;
          seen[role.id] = true; out.push({role:role, arriveAt:0});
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
      self_event_kind:context.event_kind, self_event_at:context.end,
      effective_lead_ms:context.lead_ms, attack_latency:attackLatencyStats(),
      node: { x: x, y: y }, in_members: inMembers, self_state: num(me.state),
      self_state_name: stateName(me.state), self_power: num(me.power),
      self_plan_power: Array.isArray(me.planPower) ? num(me.planPower[0]) : 0,
      attack: rows((snap.attackQueue || []).concat(battlingEntries(snap))), defense: rows(snap.defenseQueue),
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

  function dispatchAttack(m, me, fresh, roleId, meta) {
    var sentTick=latencyNow();
    var sequence=++state.attackSeq, wave=state.attackWave;
    state.lastAttackRejection=null;
    var record={request_id:String(m.enteredMapId)+':'+num(me.id)+':'+sequence,
      seq:sequence,wave:wave,warId:String(m.enteredMapId),selfId:num(me.id),roleId:roleId,
      node:fresh.node.x+'_'+fresh.node.y,sent_at:Date.now(),status:'sent',finished:false,
      sent_clock:clockNow()};
    if(meta)['shot','event_kind','event_at','barrier','low','high','planned_send','burst','burst_mode'].forEach(function(key){
      if(meta[key]!==undefined)record[key]=meta[key];
    });
    state.attackRequests.push(record);
    if(state.attackRequests.length>128)state.attackRequests.shift();
    state.latestTargetRequest[roleId]=sequence;
    state.lastAttackAt=record.sent_at;
    state.outstanding++;
    var timer=setTimeout(function(){
      if(!record.finished){record.status='timeout';trace('attack.packetTimeout',record);
        if(!record.released){record.released=true;state.outstanding--;}
        if(automation && automation.config)automationEvent('challenge_timeout',{request_seq:record.seq,roleId:record.roleId,stopped:false},'WARNING');}
    },8000);
    function settle(value, error) {
      if(record.finished)return;
      record.finished=true;clearTimeout(timer);if(!record.released){record.released=true;state.outstanding--;}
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
      if(record.shot)try{noteShotOutcome(record);noteAdaptiveShot(record);}catch(error){traceException('tune.exception',error);}
      if(record.shot)automationEvent('shot_result',{request_seq:record.seq,shot:record.shot,roleId:record.roleId,
        status:record.status,message:record.message,event:record.event_kind,event_at:record.event_at,
        sent_clock:record.sent_clock,planned_send:record.planned_send,low:record.low,high:record.high,rtt_ms:record.rtt_ms},
        /accepted/.test(record.status)?'INFO':'DEBUG');
      if(/accepted/.test(record.status)){try{collectChallengeSamples();}catch(error){traceException('timing.sample.exception',error);}}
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
    speedBusy:false, speedSeq:0, speedStopped:'', eventSeq:0, events:[], keys:{}, repeats:{}, lastDebug:-Infinity};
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
    var next=Object.assign({},args);
    for(const key of ['attack','speed_up','farm','auto'])next[key]=Object.assign({},args[key],controls.patch[key]);
    return next;
  }
  async function overlayControl(args) {
    args=args || {};
    if(!automation.enabled || !automation.config)return {ok:false,status:'unavailable',message:'血月总开关未开启'};
    var section=args.control==='speed'?'speed_up':'attack', field=args.control==='mode'?'lowest_power_first':'enabled';
    var farming=automation.config.profile==='farm', autoMode=automation.config.profile==='auto';
    if(autoMode && ['seek','avoid','revive','speed','storm','pill_plus','energy_up','energy_down','low_energy'].includes(args.control)){
      var au=automation.config.auto, value=args.value;
      if(args.control==='pill_plus'){field='pill_limit';value=au.pill_limit+10;autoPilot.manual=false;}
      else if(args.control==='energy_up' || args.control==='energy_down'){field='min_energy';value=Math.max(0,Math.min(100,au.min_energy+(args.control==='energy_up'?5:-5)));}
      else if(args.control==='low_energy'){field='low_energy';value=au.low_energy==='crash'?'rebirth':'crash';}
      else {field=args.control;if(typeof value!=='boolean')return {ok:false,status:'unavailable',message:'悬浮窗控制参数无效'};}
      section='auto';
      controls.seq++;controls.patch.auto=Object.assign({},controls.patch.auto);controls.patch.auto[field]=value;
      automationEvent('overlay_control',{seq:controls.seq,control:args.control,value:value});
      return await automationConfigure(Object.assign({},automation.config,{enabled:true,controller:automation.controller,
        revision:automation.revision,control_ack:controls.ack}));
    }
    if(farming){section='farm';field={speed:'march',dig:'enabled',escape:'escape'}[args.control];}
    if(!(farming?['speed','dig','escape']:['speed','attack','mode']).includes(args.control) || typeof args.value!=='boolean')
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
  // Use the same odd-column hex neighbours as the season map, excluding its
  // special-case reachable salt pans. Only labels depend on the viewport.
  function borderDing(source,x,y,side) {
    var grid=source.forceMap;
    if(!grid)return !!source.isPointReachable?.(x,y);
    if(num(grid[x]?.[y])===side)return false;
    var dy=(x&1)?1:-1;
    return [[0,-1],[0,1],[-1,0],[1,0],[-1,dy],[1,dy]].some(
      ([dx,offset])=>num(grid[x+dx]?.[y+offset])===side);
  }
  function incomingByNode(data,side) {
    var result=new Map();
    each(data.moveInfos,function(move,id){
      var role=data.roles?.get(id), to=move?.to;
      if(!to || num(role?.lId)===side || (role && num(role.state)!==2))return;
      var key=to.x+'_'+to.y, rows=result.get(key) || [];
      rows.push({role:role,arrive:num(move.arrive)});
      result.set(key,rows);
    });
    return result;
  }
  function nodeRisk(data,building,side,mine,incoming) {
    var danger=false, occupied=false, unknown=false, first=Infinity;
    function inspect(role,resident) {
      if(!role || !num(role.lId)){unknown=true;return;}
      if(num(role.lId)===side)return;
      if(resident)occupied=true;
      var power=unflaggedPower(role) || num(role.power);
      if(!power || !mine)unknown=true;
      if(power>mine)danger=true;
    }
    each(building.members,function(_,id){
      var role=data.roles?.get(id);
      if(!role || [1,3].includes(num(role.state)))inspect(role,true);
    });
    for(const row of incoming || []){
      inspect(row.role,false);
      first=Math.min(first,row.arrive);
    }
    return {danger,occupied,unknown,first};
  }

  var farmState={bindings:[],timer:null,queued:null,waiting:false,native:null,
    target:null,accepted:false,last:-Infinity,pending:false,leaving:null,scope:null};
  function restoreGuard() {
    var saved=farmState.native;
    farmState.native=null;
    if(saved && saved.m===module_() && saved.war===saved.m.enteredMapId &&
        saved.id===myRole()?.id && !saved.m.isAutoAttackGuardEnabled?.()){
      saved.m.setAutoAttackGuardEnabled(true,saved.x,saved.y);
    }
  }
  function suspendGuard(m,me) {
    if(!m.isAutoAttackGuardEnabled?.())return;
    farmState.native={m,war:m.enteredMapId,id:me.id,x:m._autoAttackGuardBx,y:m._autoAttackGuardBy};
    m.setAutoAttackGuardEnabled(false);
  }
  function detachFarm() {
    for(const {signal,fn} of farmState.bindings)signal.off(fn,farmState);
    farmState.bindings=[];
    clearTimeout(farmState.timer);
    farmState.timer=farmState.queued=null;
    farmState.waiting=false;
  }
  function wakeFarm(epoch) {
    if(epoch!==automation.epoch || farmState.queued===epoch)return;
    farmState.queued=epoch;
    Promise.resolve().then(function(){
      if(epoch!==automation.epoch)return;
      farmState.queued=null;
      farmTick(epoch);
    });
  }
  function bindFarm(epoch) {
    var signals=lib.signalMod?.SeasonMapInnerSignal;
    for(const name of ['buildingUpdated','roleUpdated','marchUpdated','mySeasonRoleStateChanged',
                       'mySeasonRoleEnteredBattle','mySeasonRoleExitedBattle']){
      var signal=signals?.[name];
      if(!signal?.on || !signal.off)continue;
      var fn=()=>wakeFarm(epoch);
      signal.on(fn,farmState);
      farmState.bindings.push({signal,fn});
    }
    wakeFarm(epoch);
  }
  function farmTick(epoch) {
    var cfg=automation.config;
    if(epoch!==automation.epoch || !cfg || !(cfg.farm.enabled || cfg.farm.escape))return;
    clearTimeout(farmState.timer);
    var direct=cfg.execution==='predictive';
    var delay=direct?Math.min(250,cfg.attack.interval_ms):0;
    try {
      var m=module_(), me=myRole(), data=mapData(), now=num(lib.clock?.serverTime);
      farmState.waiting=battlefieldPhase()!=='battle' || !activeBattleRole(me) || !data || !now;
      if(farmState.waiting){
        farmState.target=farmState.leaving=null;
        automationStatus('attack','等待入场');return;
      }
      var scope=m.enteredMapId+':'+me.id;
      if(farmState.scope!==scope){
        farmState.scope=scope;farmState.target=farmState.leaving=null;farmState.last=-Infinity;
      }
      suspendGuard(m,me);
      if(state.uncertain){automationStatus('attack','操作结果未知，等待复位');return;}
      var phase=num(me.state), moving=phase===2, fighting=phase===3;
      var move=moving && data.moveInfos?.get(me.id), pos=moving?move?.to:me.position;
      var side=num(m.getSeasonMapMySideId?.() ?? me.lId);
      if(!pos || !side)return;
      var key=pos.x+'_'+pos.y, building=data.buildings?.get(key);
      if(!building)return;
      if(retreat.active)return;
      if(farmState.leaving===key){automationStatus('attack','已请求撤离，等待行军');return;}
      farmState.leaving=null;
      if(num(building.ownerId)===side){
        farmState.target=null;automationStatus('attack','己方建筑，等待选择目标');return;
      }
      var end=moving?num(move.arrive):fighting?num(battleTimerFor(m,me)?.endTime):now;
      var target=key+':'+phase+':'+(fighting?battleKey(m,me):moving?num(move.start):0);
      // An accepted early challenge still owns the idle frame between arrival
      // (or previous battle exit) and the next battle entry.
      if(target!==farmState.target){
        var carry=phase===1 && farmState.target?.startsWith(key+':');
        if(!carry){farmState.accepted=false;farmState.last=-Infinity;}
        farmState.target=target;
      }
      var risk=nodeRisk(data,building,side,unflaggedPower(me),incomingByNode(data,side).get(key));
      var snapshot=m.getBuildingOpSnapshot(pos.x,pos.y);
      var blocker=risk.occupied || snapshot?.atkType==='Other';
      var incoming=Number.isFinite(risk.first);
      var duration=incoming?lib.seasonHelper?.getSeasonBattleTimeInMs?.(0,me,m.getCurrentSeasonBattleType?.()):0;
      var noTime=incoming && (!Number.isFinite(duration) || !end ||
        risk.first-Math.max(now,end)<=duration+cfg.farm.reserve_ms);
      var lead=direct?effectiveAttackLead(cfg.attack):0;
      if(direct && end-now>lead)delay=Math.min(delay,end-now-lead);
      if(blocker || noTime || risk.unknown || (!cfg.farm.escape && risk.danger)){
        var reason=blocker?'敌人驻守':risk.unknown?'数据不全':'时间不足';
        automationStatus('attack',reason+(cfg.farm.escape?'，准备撤离':'，暂停刨地'));
        if(!cfg.farm.escape)return;
        // While still moving, another speed-up may buy time for a guard battle.
        if(moving && (!end || end-now>lead))return;
        if(fighting && !blocker && (!end || end-now>lead))return;
        farmState.leaving=key;
        automationEvent('farm_leave',{server_time:now,node:key,reason:reason,phase:phase,end_in:end?Math.round(end-now):null,
          enemy_in:incoming?Math.round(risk.first-now):null,battle_ms:incoming?num(duration):null,reserve_ms:cfg.farm.reserve_ms,
          danger:risk.danger,occupied:risk.occupied,unknown:risk.unknown,self:selfBrief(me)});
        emergencyRetreat({on:true,automatic:true}).catch(function(error){
          automationEvent('farm_retreat_error',{message:String(error)},'ERROR');
        });
        return;
      }
      if(!cfg.farm.enabled){automationStatus('attack','监测撤离时机');return;}
      if((moving || fighting) && (!direct || !end || end-now>lead)){
        automationStatus('attack',moving?'等待抵达':'等待战斗结束');return;
      }
      if(!moving && !building.members?.has(me.id))return;
      if(snapshot?.atkType!=='Robot'){automationStatus('attack','等待可攻击的守卫');return;}
      if(farmState.pending || farmState.accepted)return;
      if(direct && now-farmState.last<cfg.attack.interval_ms){
        delay=Math.min(delay,cfg.attack.interval_ms-(now-farmState.last));return;
      }
      var op;
      if(!direct){
        op=selectBuilding(num(pos.x),num(pos.y));
        if(!op || !op.onAttackGuardClick || !op.getAttackGuardDisabledReason)return;
        op.refresh?.();
        if(op.getAttackGuardDisabledReason(snapshot,me,true) || op._attackGuardDisabledReason ||
           op.btn_attack_guard?.node?.active===false)return;
      }
      if(epoch!==automation.epoch || retreat.active)return;
      farmState.pending=true;farmState.last=now;
      automationStatus('attack','正在挑战守卫');
      sendGuard(epoch,target,direct,m,op);
    } catch(error){
      automationEvent('farm_error',{message:String(error)},'ERROR');
      automationStatus('attack','刨地检查异常');
    } finally {
      if(epoch===automation.epoch && delay>0 && !farmState.waiting)
        farmState.timer=setTimeout(()=>farmTick(epoch),Math.max(delay,10));
    }
  }
  async function sendGuard(epoch,target,direct,m,op) {
    var started=latencyNow(), seq=farmState.seq=num(farmState.seq)+1, phase=target.split(':')[1];
    state.outstanding++;
    try {
      var ok=direct?await m.startAttackBuilding():await op.onAttackGuardClick();
      var tick=latencyNow();
      automationEvent('farm_guard',{seq:seq,node:target.split(':')[0],sent_phase:num(phase),direct:direct,ok:ok===true || ok===1,
        rtt_ms:Math.round(tick-started),server_time:clockNow()},ok===true || ok===1?'INFO':'DEBUG');
      var sameWindow=farmState.target===target || farmState.target===target.split(':')[0]+':1:0';
      if(epoch!==automation.epoch || !sameWindow)return;
      state.attackLatencySamples.push({at:tick,rtt:tick-started});
      farmState.accepted=ok===true || ok===1;
      automationStatus('attack',farmState.accepted?'已请求刨地，等待开战':'守卫暂不可攻击');
    } catch(error){
      bad(String(error),'uncertain');
      automationEvent('farm_guard_unknown',{seq:seq,node:target.split(':')[0],message:String(error),rtt_ms:Math.round(latencyNow()-started)},'ERROR');
      automationStatus('attack','刨地结果未知，等待复位');
    } finally {
      state.outstanding--;farmState.pending=false;
      if(farmState.target!==target && automation.config?.farm.enabled && !farmState.accepted)
        wakeFarm(automation.epoch);
    }
  }

  function retreatRoute(m,me) {
    var data=mapData(), moving=num(me.state)===2 && data && data.moveInfos && data.moveInfos.get(me.id);
    var origin=moving && moving.to || me.position, side=typeof m.getSeasonMapMySideId==='function'?num(m.getSeasonMapMySideId()):num(me.lId);
    var scene=currentMarchScene(), source=scene && scene.sourceMap;
    if(!origin || !side || !source || typeof source.navPath!=='function')return null;
    var friendly=[],ownership=[], farming=automation.config?.profile==='farm';
    var incoming=farming?incomingByNode(data,side):null;
    each(data && data.buildings,function(building,key){
      if(!building)return;
      ownership.push([String(building.id || key),num(building.ownerId)]);
      if(num(building.ownerId)!==side)return;
      var parts=String(key).match(/^(-?\d+)_(-?\d+)$/) || String(building.id || '').match(/^(-?\d+)_(-?\d+)$/);
      var p=building.position || (parts && {x:Number(parts[1]),y:Number(parts[2])});
      if(p && Number.isFinite(Number(p.x)) && Number.isFinite(Number(p.y))){
        var priority=0;
        if(farming){
          var risk=nodeRisk(data,building,side,unflaggedPower(me),incoming.get(key));
          var name=source.BuildingTileMap?.get(key)?.buildingCfg?.buildingName ?? m.buildingNameMap?.get(key)?.[0];
          priority=risk.danger || risk.unknown?2:/鼎$/.test(name)?0:1;
          ownership.push([key,priority]);
        }
        friendly.push({x:Number(p.x),y:Number(p.y),priority:priority});
      }
    });
    var signature=JSON.stringify([origin.x,origin.y,num(me.state)===3,ownership]);
    if(retreat.cache && retreat.cache.signature===signature && retreat.cache.source===source &&
      latencyNow()-retreat.cache.at<1000)return retreat.cache.route;
    var best=null;
    friendly.forEach(function(candidate){
      var to={x:candidate.x,y:candidate.y}, priority=candidate.priority;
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
      if(!best || priority<best.priority || priority===best.priority &&
          (steps<best.steps || steps===best.steps && (to.x<best.to.x || to.x===best.to.x && to.y<best.to.y)))
        best={from:{x:Number(origin.x),y:Number(origin.y)},to:to,path:path,steps:steps,priority:priority};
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
  async function predictiveRetreat(epoch,m,me,route) {
    var timing=automation.config.attack, now=num(lib.clock?.serverTime);
    if(num(me.state)!==1){
      var end=me.state===2?num(mapData()?.moveInfos?.get(me.id)?.arrive):num(battleTimerFor(m,me)?.endTime);
      var lead=timing.calibrate===true && num(timing.lead_ms)>0 ?
        Math.max(0,landingEstimate('march',timing.lead_ms).low-barrierFor(timing,me.state===2?'arrival':battleKindFor(m,me))) :
        effectiveAttackLead(timing);
      var wait=end-now-lead;
      if(wait>0 && wait<=15 && timing.calibrate===true){spinUntil(end-lead,20);wait=0;}
      retreat.status='等待撤离窗口';
      if(!now || !end || wait>0)return Math.max(1,Math.min(wait || 200,500));
    }
    if(typeof m.startMove!=='function'){stopRetreat('行军接口不可用');return 0;}
    if(retreat.attempts>=5 && num(me.state)===1){stopRetreat('连续5次行军未成功，停止撤离');return 0;}
    if(num(me.state)===1)retreat.attempts++;
    retreat.status='撤往 '+route.to.x+','+route.to.y;
    state.outstanding++;
    try {
      noteMarchSent(mapData()?.moveInfos?.get(me.id));
      noteOwnMarch(route.to);
      var result=await withTimeout(m.startMove({warId:m.enteredMapId,path:route.path,to:route.to}),AUTO_TIMEOUT_MS,'撤离行军回执超时');
      try{collectMoveSamples();}catch(error){traceException('timing.sample.exception',error);}
      if(epoch!==retreat.epoch)return 0;
      if(!result || result.err===undefined)throw Error('行军回执缺失');
      if(result.err===null){
        stopRetreat('已向己方节点行军，撤离完成');
        automationEvent('retreat_marching',{server_time:clockNow(),to:route.to});
        return 0;
      }
      return timing.interval_ms;
    } catch(error){
      // 回执超时或丢失（小概率）：已经在行军就算撤离成功，否则按间隔重试。
      if(epoch!==retreat.epoch)return 0;
      var after=myRole();
      if(after && num(after.state)===2){stopRetreat('撤离回执未知，但已在行军');automationEvent('retreat_marching',{server_time:clockNow(),to:route.to,unknown:true});return 0;}
      retreat.status='撤离回执未知，重试';
      automationEvent('retreat_unknown_retry',{message:String(error)},'WARNING');
      return Math.max(300,num(timing.interval_ms));
    } finally {state.outstanding--;}
  }

  var SPEED_MARGIN_MS=90, speedRejects=0;
  async function predictiveSpeed(epoch,args) {
    var timing=automation.config.attack;
    var interval=Math.max(args.interval_seconds,num(constants()?.MarchSpeedUpCD));
    var fresh=await march({interval_seconds:interval});
    if(epoch!==automation.epoch || !fresh.ok || !fresh.move || fresh.self.state!==2)return;
    var remain=fresh.move.remain_ms;
    if(fresh.speed_up.final_attempted || remain<Math.max(8000,num(fresh.constants.MarchSpeedUpMinTime)*1000) || !fresh.speed_up.item_ready){
      automationStatus('speed','剩余时间或道具不足');return;
    }
    // A confirmed rejection can be retried; never overlap consumable requests.
    var speedLead=timing.calibrate===true && num(timing.lead_ms)>0 ? landingEstimate('speed',timing.lead_ms).low : effectiveAttackLead(timing);
    // 冷却从上一次发出算起，两次在路上的耗时差不多，所以不能再提前发；留 90ms 余量（12-26 实战：满 2052ms 都成功，提前发的 305 次全被拒）。
    var wait=state.lastSpeedAt>0?fresh.speed_up.cool_down_until+SPEED_MARGIN_MS-fresh.server_now:0;
    if(wait>0){scheduleSpeed(epoch,wait);return;}
    if(watchMarch(module_(),myRole(),mapData())){automationStatus('speed','目的地有强敌，暂缓加速');scheduleSpeed(epoch,300);return;}
    var hold=strikeSpeedHold(fresh.server_now,speedLead);
    if(hold<0){automationStatus('speed','强攻：已能按时到达，暂不加速');scheduleSpeed(epoch,1000);return;}
    if(hold>0){automationStatus('speed','强攻：推迟 '+Math.round(hold)+'ms 加速以对准到达');scheduleSpeed(epoch,Math.min(hold,5000));return;}
    var result=await speedUp({_automation_epoch:epoch,interval_seconds:interval,lead_ms:speedLead});
    if(epoch!==automation.epoch)return;
    speedRejects=result.status==='retry_later'?speedRejects+1:0;   // 连续被拒：0.3、0.6、1.2 … 最多 3 秒
    automationStatus('speed',result.ok?'已加速 '+state.speedTimes+' 次':result.message);
    if(result.ok || result.status==='retry_later' || result.status==='waiting')
      scheduleSpeed(epoch,Math.max(timing.interval_ms,result.wait_ms || 0,result.status==='retry_later'?Math.min(3000,300*Math.pow(2,speedRejects-1)):0));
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
      if(num(me.state)===1){stopRetreat('已到达己方节点，撤离完成');automationEvent('retreat_arrived',{server_time:clockNow(),to:route.to});return 0;}
      stopRetreat('已向己方节点行军，撤离完成');
      automationEvent('retreat_marching',{server_time:clockNow(),to:route.to});return 0;
    }
    if(automation.config.execution==='predictive')return predictiveRetreat(epoch,m,me,route);
    if(num(me.state)!==1){retreat.status='等待'+stateName(me.state)+'结束后点击行军（目标 '+route.to.x+','+route.to.y+'）';return 1000;}
    var op=selectBuilding(route.to.x,route.to.y);
    if(!op || typeof op.onStartMarch!=='function'){retreat.status='建筑面板未就绪，稍后重试';return 500;}
    if(typeof op.refresh==='function')op.refresh();
    if(op._marchDisabledReason){retreat.status='行军按钮不可用：'+op._marchDisabledReason;return 1000;}
    var scene=op._seasonMap || currentMarchScene();
    if(!scene || typeof scene.requestMarchTo!=='function'){retreat.status='行军接口未就绪，稍后重试';return 500;}
    if(retreat.attempts>=5){stopRetreat('连续5次点击行军未成功，已停止撤离');automationEvent('retreat_failed',{server_time:clockNow(),to:route.to},'WARNING');return 0;}
    retreat.attempts++;
    var seq=++retreat.seq, accepted=false, proxyScene=Object.create(scene), view=Object.create(op);
    proxyScene.requestMarchTo=function(x,y){
      noteMarchSent(mapData()?.moveInfos?.get(me.id));noteOwnMarch({x:x,y:y});
      return Promise.resolve(scene.requestMarchTo(x,y)).then(function(value){accepted=value===true;return value;});
    };
    view._seasonMap=proxyScene;
    automationEvent('retreat_sent',{seq:seq,to:route.to,steps:route.steps,mode:'ui'});
    retreat.status='点击行军撤往 '+route.to.x+','+route.to.y;
    await op.onStartMarch.call(view);
    if(epoch!==retreat.epoch || !retreat.active)return 0;
    automationEvent('retreat_receipt',{seq:seq,to:route.to,accepted:accepted},accepted?'DEBUG':'WARNING');
    if(accepted){stopRetreat('已点击行军撤往 '+route.to.x+','+route.to.y+'，撤离完成');automationEvent('retreat_marching',{server_time:clockNow(),to:route.to});return 0;}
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
    bloodmoonOverlay.hp=bloodmoonOverlay.swap=bloodmoonOverlay.ball=null;
    bloodmoonOverlay.mountedMode=null;
  }
  function removeBloodmoonOverlay() {
    if(bloodmoonOverlay.timer!==null)clearInterval(bloodmoonOverlay.timer);
    bloodmoonOverlay.timer=null;unmountBloodmoonOverlay();
    clearDingPower();
  }
  function renderBloodmoonOverlay() {
    var cc=lib.cc,me=myRole(),host=g.UIManager && g.UIManager.ins && g.UIManager.ins.system;
    var shown=automation.config?.profile==='auto'?[0,1,2,3,4]:[1,2,3];
    if(!automation.enabled || g.__e0e1GameOverlaysEnabled===false || !me || !shown.includes(num(me.state)) ||
      !module_() || !module_().enteredMapId || !host || host.isValid===false ||
      !cc || !cc.Node || !cc.Graphics || !cc.Label || !cc.UITransform || !cc.view) {
      unmountBloodmoonOverlay();return;
    }
    var visible=cc.view.getVisibleSize(), transform=host.getComponent(cc.UITransform);
    var size={width:transform && transform.width || visible.width,height:transform && transform.height || visible.height};
    var minimized=bloodmoonOverlay.minimized;
    var farming=automation.config?.profile==='farm', autoMode=automation.config?.profile==='auto';
    var testing=hpWatch.on, layoutKey=minimized+':'+farming+':'+autoMode+':'+testing;
    var width=minimized?72:Math.min(farming?208:autoMode?312:252,size.width-16),height=minimized?72:autoMode?186:150, lift=18;
    function paintBall() {
      var text=(farming?'刨地':autoMode?'全自动':'血月')+'\n'+(hpView().short || '展开');
      if(bloodmoonOverlay.ball.string!==text)bloodmoonOverlay.ball.string=text;
    }
    function paintHp() {
      var view=hpView(), notice=hpWatch.notice;
      if(notice && latencyNow()>=notice.until)notice=hpWatch.notice=null;
      var text=hpWatch.swapping?'正在换鬼仆…':notice?notice.text:view.text, tone=hpWatch.swapping || notice?'none':view.tone;
      if(bloodmoonOverlay.hp.string!==text)bloodmoonOverlay.hp.string=text;
      if(bloodmoonOverlay.hpTone!==tone){
        bloodmoonOverlay.hpTone=tone;
        bloodmoonOverlay.hp.color=tone==='low'?new cc.Color(255,82,82,255):tone==='near'?new cc.Color(255,196,0,255):
          tone==='ok'?new cc.Color(73,237,128,255):new cc.Color(245,247,250,255);
      }
      if(!bloodmoonOverlay.swap)return;
      var caption=hpWatch.swapping?'更换中':petSwapTarget().text;
      if(bloodmoonOverlay.swap.string!==caption)bloodmoonOverlay.swap.string=caption;
    }
    function place() {
      var p=bloodmoonOverlay.position;
      p.x=Math.max(-size.width/2+width/2,Math.min(size.width/2-width/2,p.x));
      p.y=Math.max(-size.height/2+height/2,Math.min(size.height/2-height/2,p.y));
      bloodmoonOverlay.panel.setPosition(p.x,p.y,0);
    }
    if(!bloodmoonOverlay.panel || bloodmoonOverlay.panel.isValid===false || bloodmoonOverlay.host!==host ||
      bloodmoonOverlay.mountedMode!==layoutKey) {
      unmountBloodmoonOverlay();bloodmoonOverlay.host=host;
      bloodmoonOverlay.mountedMode=layoutKey;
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
        circle.fillColor=farming?new cc.Color(32,106,85,235):autoMode?new cc.Color(112,58,150,235):new cc.Color(45,88,135,235);
        circle.circle(0,0,width/2);circle.fill();
        bloodmoonOverlay.ball=label(ball,'血月展开',width-8,52,0,16);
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
        paintBall();place();return;
      }
      paint(panel,width,height,[24,30,42]);
      var top=height/2-20;
      var title=label(panel,'血月控制（拖动）',width-80,26,top,16);title.string=farming?'刨地模式':autoMode?'全自动模式':'半自动模式';
      title.node.setPosition(-34,top,0);
      title.node.on(cc.Node.EventType.TOUCH_MOVE,function(event){
        var delta=event.getUIDelta();bloodmoonOverlay.position.x+=delta.x;bloodmoonOverlay.position.y+=delta.y;
        place();event.propagationStopped=true;
      });
      var collapse=node('bloodmoon_collapse',panel,64,28,width/2-42,top);
      paint(collapse,64,28,[58,68,86]);label(collapse,'收起',60,26,0,16).string='收起';
      collapse.on(cc.Node.EventType.TOUCH_END,function(event){
        if(event)event.propagationStopped=true;
        bloodmoonOverlay.minimized=true;refreshBloodmoonOverlay();
      });
      var rows=farming?[['speed','dig','escape']]:autoMode?[['seek','avoid','revive','speed','strike'],['storm','energy_down','energy_up','low_energy','pill_plus']]:
        [['speed','attack','mode','retreat','strike']];
      var kinds=[].concat.apply([],rows);
      kinds.forEach(function(kind,index){
        var row=rows.findIndex(function(r){return r.includes(kind);}), list=rows[row], col=list.indexOf(kind);
        var bw=(width-12)/list.length;
        var button=node('bloodmoon_'+kind,panel,bw-4,32,(col+.5)*bw-(width-12)/2,(autoMode?(row?-20:16):1)+lift);
        var text=label(button,'文字',bw-6,30,0,16);
        button.on(cc.Node.EventType.TOUCH_END,function(event){
          if(event)event.propagationStopped=true;
          var config=automation.config;if(!config)return;
          if(kind==='strike'){
            if(!pressTargetButton('悬浮窗'))hpWatch.notice={text:'先双击一个鼎',until:latencyNow()+3000};
            refreshBloodmoonOverlay();return;
          }
          var au=config.auto;
          var job=kind==='retreat'?emergencyRetreat({on:!retreat.active}):au?overlayControl({control:kind,
            value:['seek','avoid','revive','speed','storm'].includes(kind)?!au[kind]:true}):overlayControl({control:kind,
            value:kind==='dig'?!config.farm.enabled:kind==='escape'?!config.farm.escape:kind==='speed'?!config.speed_up.enabled:kind==='attack'?!config.attack.enabled:!config.attack.lowest_power_first});
          Promise.resolve(job).then(refreshBloodmoonOverlay,function(error){
            retreat.status='操作失败：'+String(error);automationEvent('overlay_error',{message:String(error)},'WARNING');refreshBloodmoonOverlay();
          });
        });
        bloodmoonOverlay.widgets.push({kind:kind,node:button,label:text,paint:function(color){paint(button,bw-4,32,color);},signature:''});
      });
      bloodmoonOverlay.detail=label(panel,'状态',width-12,34,(autoMode?-54:-36)+lift,13);
      // 底部一行：左边当前血量，右边（仅测试开启时）换鬼仆按钮。
      var low=-height/2+20, side=testing?92:0;
      bloodmoonOverlay.hp=label(panel,'当前血量',width-16-side,34,low,14);
      bloodmoonOverlay.hp.node.setPosition(-side/2,low,0);bloodmoonOverlay.hpTone='';
      if(testing){
        var swap=node('bloodmoon_swap_pet',panel,side-4,32,width/2-side/2-4,low);
        paint(swap,side-4,32,[112,58,150]);
        bloodmoonOverlay.swap=label(swap,'文字',side-6,30,0,15);
        swap.on(cc.Node.EventType.TOUCH_END,function(event){if(event)event.propagationStopped=true;swapPet();});
      }
    }
    if(minimized){paintBall();place();return;}
    paintHp();
    var config=automation.config;if(!config)return;
    var plain=bloodmoonOverlay.widgets.filter(function(widget){return widget.kind!=='strike';});
    bloodmoonOverlay.widgets.forEach(function(widget){
      if(widget.kind!=='strike')return;
      var main=mainInfo(), on=!!(main && automation.strike && automation.strike.key===main.key), look=on?'on':main?'ready':'none';
      var caption=on?'停攻':'强攻';
      if(widget.label.string!==caption)widget.label.string=caption;
      if(widget.signature!==look){widget.signature=look;widget.paint(on?[150,110,30]:main?[166,57,57]:[58,68,86]);}
    });
    if(autoMode && config.auto){
      var au=config.auto, flags=[au.seek,au.avoid,au.revive,au.speed,au.storm];
      var autoTexts=['寻敌','避战','复活','加速','自强攻','耐力−','耐力'+au.min_energy+'+',au.low_energy==='crash'?'撞死':'自复活','+10丹'];
      plain.forEach(function(widget,index){
        if(widget.label.string!==autoTexts[index])widget.label.string=autoTexts[index];
        if(index===8)widget.node.active=!!autoPilot.manual;
        var signature=index<5?String(flags[index]):index===8?'pill':'neutral';
        if(widget.signature!==signature){widget.signature=signature;
          widget.paint(signature==='true'?[39,101,86]:signature==='pill'?[150,110,30]:[58,68,86]);}
      });
      var ledger=g.__e0e1PillLedger, autoDetail=(automation.strike?'★'+automation.strike.x+','+automation.strike.y+' ':'')+autoPilot.status+'\n丹 '+num(ledger && ledger.used)+'/'+au.pill_limit+' · '+automation.attackStatus;
      if(bloodmoonOverlay.detail.string!==autoDetail)bloodmoonOverlay.detail.string=autoDetail;
      place();return;
    }
    var texts=farming?['行军','刨地','自撤']:['行军','挑战',config.attack.lowest_power_first?'低战':'高战',retreat.active?'停止':'撤离'];
    var switches=[config.speed_up.enabled,farming?config.farm.enabled:config.attack.enabled,
      farming?config.farm.escape:config.attack.lowest_power_first];
    plain.forEach(function(widget,index){
      if(widget.label.string!==texts[index])widget.label.string=texts[index];
      var signature=index===3?'retreat':String(switches[index]);
      if(widget.signature!==signature){widget.signature=signature;widget.paint(index===3?[166,57,57]:signature==='true'?[39,101,86]:[58,68,86]);}
    });
    var detail=retreat.active || (!farming && retreat.target)?retreat.status:automation.attackStatus;
    if(automation.strike && !retreat.active)detail='★强攻 '+automation.strike.x+','+automation.strike.y+' · '+(autoPilot.status || detail);
    else if(automation.mainTarget && !automation.marchTarget && !retreat.active)detail='主攻 '+automation.mainTarget.x+','+automation.mainTarget.y+' · '+(autoPilot.status || detail);
    else if(automation.marchTarget && !retreat.active)detail='→目标 '+automation.marchTarget.x+','+automation.marchTarget.y+' · '+(autoPilot.status || detail);
    if(bloodmoonOverlay.detail.string!==detail)bloodmoonOverlay.detail.string=detail;
    place();
  }
  function refreshBloodmoonOverlay() {
    if(automation.enabled){hpTick();recapTick();}
    if(battlefieldPhase()!=='battle'){unmountBloodmoonOverlay();clearDingPower();destroyTargetButton();return;}
    try {renderBloodmoonOverlay();}
    catch(error){unmountBloodmoonOverlay();automationEvent('overlay_render_error',{message:String(error)},'WARNING');}
    try {refreshTargetButton();} catch(error){destroyTargetButton();traceException('target_button.exception',error);}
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
    var key=JSON.stringify(detail || {}), last=automation.repeats[kind];
    if(automation.keys[kind]===key){
      // 同一条警告一直在发生时，每 30 秒补记一次和省略次数，复盘时能看出持续了多久。
      if(!last || level!=='WARNING' && level!=='ERROR')return;
      last.skipped++;
      if(latencyNow()-last.at<30000)return;
      detail=Object.assign({},detail,{repeated:last.skipped});
    }
    automation.keys[kind]=key;automation.repeats[kind]={at:latencyNow(),skipped:0};
    automation.events.push({seq:++automation.eventSeq,at:Date.now(),kind:kind,level:level || 'INFO',detail:detail || {}});
    if(automation.events.length>4096)automation.events.shift();
  }
  function automationStatus(channel, status) {
    automation[channel+'Status']=status;
    automationEvent(channel+'_state',{status:status},/等待|剩余|道具不足/.test(status)?'DEBUG':'INFO');
  }
  function stopAutomation(reason, keepRetreat) {
    if(automation.config)automationEvent('automation_stopped',{epoch:automation.epoch,reason:reason || '配置变更',attack:automation.config.attack.enabled,speed:automation.config.speed_up.enabled});
    automation.epoch++;
    detachEventAttack();detachSpeedSignals();detachFarm();
    if(!automation.enabled){restoreGuard();farmState.scope=null;}
    if(automation.attackTimer!==null)clearTimeout(automation.attackTimer);
    if(automation.speedTimer!==null)clearTimeout(automation.speedTimer);
    automation.attackTimer=automation.speedTimer=null;
    stopAutoPilot();
    automation.config=null;
    automation.target=null;
    automationStatus('attack','未启用');automationStatus('speed','未启用');
    if(!keepRetreat)stopRetreat(reason || '血月自动化已停止');
  }
  function automationEvents(args) {
    var after=args && args.stream_id && args.stream_id!==automation.stream?0:num(args && args.after_seq), config=automation.config;
    var batch=automation.events.filter(function(e){return e.seq>after;}).slice(0,512);
    var phase=battlefieldPhase();
    if(phase==='battle' && farmState.waiting)wakeFarm(automation.epoch);
    if(phase==='battle' && eventAttack.waitingForBattle)queueEventAttack(true,'battle_started');
    if(phase==='battle' && uiSpeed.waitingForBattle && config && config.speed_up.enabled){uiSpeed.waitingForBattle=false;speedTick(automation.epoch);}
    var me=phase==='battle' && myRole();
    return done({self_id:num(me?.id),self_power:unflaggedPower(me),stream_id:automation.stream,revision:automation.revision, battle_live:phase==='battle',
      scan_ready:phase==='preentry' || (phase==='battle' && !!activeBattleRole(myRole())),
      running:!!(retreat.active || config && (config.attack.enabled || config.speed_up.enabled || config.farm.enabled || config.farm.escape)),
      events:batch, cursor:batch.length?batch[batch.length-1].seq:automation.eventSeq,
      dropped:automation.events.length?Math.max(0,automation.events[0].seq-after-1):0,
      attack_status:retreat.active?retreat.status:automation.attackStatus,speed_status:automation.speedStatus,
      battles:state.battles, speed_times:state.speedTimes,
      attack_latency:attackLatencyStats(),effective_lead_ms:config?effectiveAttackLead(config.attack):0,
      timing:timingSummary(config && config.attack),calibrate:!!(config && config.attack.calibrate),
      legions:phase==='battle'?mapLegions():[],
      auto:config && config.profile==='auto'?{status:autoPilot.status,manual:autoPilot.manual,
        pills_used:num(g.__e0e1PillLedger && g.__e0e1PillLedger.used),pill_limit:config.auto.pill_limit,
        target:automation.autoTarget && automation.autoTarget.to || null,
        storm:automation.strike && automation.strike.auto?{x:automation.strike.x,y:automation.strike.y,legion:automation.strike.name}:null,
        rank:autoPilot.rank.map(function(row){return {name:row.name,relation:row.relation,kills:row.kills};})}:null,
      strike:targetInfo(automation.strike && !automation.strike.auto?automation.strike:null),march_target:targetInfo(mainInfo()),
      learned:{reaction:reactionSummary(),spawns:learn.spawns,
        tune:Object.keys(learn.tune).reduce(function(o,k){o[k]=learn.tune[k].offset;return o;},{})},
      overlay_controls:{seq:controls.seq,patch:JSON.parse(JSON.stringify(controls.patch))},
      retreat:{active:retreat.active,status:retreat.status,target:retreat.target}});
  }
  function rowBrief(row) {
    return recapSafe(function(){
      var data=mapData(), me=myRole();
      return roleBrief(data && data.roles && data.roles.get(row.roleId),me,mySide(module_(),me));
    });
  }
  function rowReason(row, args) {
    return recapSafe(function(){
      var data=mapData(), me=myRole();
      return ineligibleReason(me,data && data.roles && data.roles.get(row.roleId),args,mySide(module_(),me));
    });
  }
  function rowEligible(row, args) {
    var data=mapData(), m=module_(), me=myRole(), role=data && data.roles && data.roles.get(row.roleId);
    var side=num(m && m.getSeasonMapMySideId && m.getSeasonMapMySideId()) || num(me && me.lId);
    return targetEligible(me, role, args, side);
  }
  var legionCache={at:0,rows:[]};
  function mapLegions() {
    var data=mapData(), out={}, now=latencyNow();
    if(now-legionCache.at<5000)return legionCache.rows;
    try {
      each(data && data.roles,function(role){
        var id=num(role && role.lId);
        if(id<=0)return;
        if(!out[id]){
          var legion=data.legions && typeof data.legions.get==='function'?data.legions.get(id):null;
          out[id]={id:id,name:String((legion && (legion.name || legion.img)) || ''),members:0};
        }
        out[id].members++;
      });
    } catch(error){traceException('legions.exception',error);}
    legionCache={at:now,rows:Object.keys(out).map(function(k){return out[k];})};
    return legionCache.rows;
  }
  function pickAttackTarget(snapshot, args) {
    var mine=num(snapshot.self_plan_power)||num(snapshot.self_power);
    if(mine<=0)return null;
    var m=module_(), data=mapData(), best=null, bestRank=null, me=myRole();
    var side=num(m && m.getSeasonMapMySideId && m.getSeasonMapMySideId()) || num(me && me.lId);
    if(!m || typeof m.canAttack!=='function' || typeof m.startPVPBattle!=='function')return null;
    observeAllyDiggers(data, side, num(snapshot.server_now));
    (snapshot.attack || []).concat(snapshot.defense || []).forEach(function(row){
      var power=num(row.planPower)||num(row.power),role=data && data.roles && data.roles.get(row.roleId);
      if(!row.attackable || !role || !targetEligible(me, role, args, side))return;
      try {if(snapshot.early_kind!=='arrival' && !row.incoming && !m.canAttack(snapshot.node.x,snapshot.node.y,role))return;}
      catch(error){automationEvent('eligibility_error',{roleId:row.roleId,message:String(error)},'ERROR');return;}
      var rank=[relationRank(role, side),row.incoming?1:0,row.retry_deferred?1:0,args.lowest_power_first?power:-power];
      var better=!bestRank;
      for(var i=0;!better && i<rank.length;i++){if(rank[i]!==bestRank[i]){better=rank[i]<bestRank[i];break;}}
      if(better){best=row;bestRank=rank;}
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
      var side=num(module_() && module_().getSeasonMapMySideId && module_().getSeasonMapMySideId()) || num(me.lId);
      if(num(role.id)<=0 || num(role.id)===num(me.id) || num(role.state)!==1 || !targetEligible(me, role, args, side))return;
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
    if(automation.config.power_role && automation.config.power_role!==String(me.id))return;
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
      logSkipped(snap && (snap.attackQueue || []).concat(snap.defenseQueue || []),me,args,x+'_'+y,moduleCheck);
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
    if(!target){
      logSkipped((q.attackEntries || []).concat(q.defenseEntries || []),me,args,x+'_'+y,function(role){return !!q.canAttack(role) && moduleCheck(role);});
      automationStatus('attack','当前没有合法目标，等待节点刷新');return;
    }
    var role=target.role, roleId=num(role.id), seq=++uiAttack.seq;
    var record={request_id:String(m.enteredMapId)+':'+num(me.id)+':ui'+seq,seq:++state.attackSeq,wave:state.attackWave,
      warId:String(m.enteredMapId),selfId:num(me.id),roleId:roleId,node:x+'_'+y,sent_at:Date.now(),status:'sent',finished:false,mode:'ui',
      sent_clock:clockNow()};
    state.attackRequests.push(record);
    if(state.attackRequests.length>128)state.attackRequests.shift();
    state.lastAttackAt=record.sent_at;
    uiAttack.pending={seq:seq,roleId:roleId,wave:state.attackWave};
    if(automation.target!==roleId){automation.target=roleId;automationEvent('target_changed',{roleId:roleId,name:role.name || '',incoming:false,target:roleBrief(role,me,mySide(m,me))});}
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
        try{collectChallengeSamples();}catch(error){traceException('timing.sample.exception',error);}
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
      power:target.power,node:{x:x,y:y},mode:'ui',self:selfBrief(me),target:roleBrief(role,me,mySide(m,me))});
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
    finally {
      uiSpeed.busy=false;
      if(uiSpeed.again && epoch!==automation.epoch && automation.config?.speed_up.enabled)
        speedTick(automation.epoch);
    }
  }
  async function uiSpeedOnce(epoch) {
    var phase=battlefieldPhase();
    uiSpeed.waitingForBattle=phase!=='battle';
    if(phase!=='battle'){automationStatus('speed',phase==='preentry'?'等待血月正式开战':'等待血月地图');return;}
    if(!activeBattleRole(myRole())){automationStatus('speed','等待战场角色入场');return;}
    var args=automation.config.speed_up;
    if(automation.config.execution==='predictive')return predictiveSpeed(epoch,args);
    var fresh=await march(args);
    if(epoch!==automation.epoch || !automation.config || !automation.config.speed_up.enabled)return;
    if(!fresh.ok){automationStatus('speed',fresh.message || '等待战场数据');return;}
    if(!fresh.move || fresh.self.state!==2){automationStatus('speed','等待开始行军');return;}
    var limit=num(args.max_times);
    if(limit>0 && state.speedTimes>=limit){automationStatus('speed','本次行军赶路已达上限（'+limit+'次）');return;}
    var conf=constants() || {}, minMs=num(conf.MarchSpeedUpMinTime)*1000, cdMs=num(conf.MarchSpeedUpCD)*1000;
    if(fresh.move.remain_ms<minMs){automationStatus('speed','剩余不足'+num(conf.MarchSpeedUpMinTime)+'秒，本次行军不再赶路');return;}
    cdMs=Math.max(cdMs,args.interval_seconds*1000);
    var waitMs=state.lastSpeedAt+cdMs-fresh.server_now;
    if(state.lastSpeedAt && waitMs>0){scheduleSpeed(epoch,waitMs+1);return;}
    if(watchMarch(module_(),myRole(),mapData())){automationStatus('speed','目的地有强敌，暂缓加速');scheduleSpeed(epoch,300);return;}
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
    noteSpeedSent((function(){var d=mapData(),r=myRole();return d && d.moveInfos && r ? d.moveInfos.get(r.id) : null;})());
    var result=await op.performSpeedUp(true);
    try{collectMoveSamples();}catch(error){traceException('timing.sample.exception',error);}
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
      if(automation.config.power_role && automation.config.power_role!==String(me.id))return;
      // One synchronous local snapshot, selection and dispatch: no bridge or await.
      var snapshot=candidateSnapshot(Object.assign({compact:true},args),me);
      if(!snapshot.ok){automationStatus('attack','等待战场数据');return;}
      if(latencyNow()-automation.lastDebug>=1000){
        automation.lastDebug=latencyNow();
        var rows=(snapshot.attack || []).concat(snapshot.defense || []);
        automationEvent('attack_scan',{node:snapshot.node,self_state:snapshot.self_state,lead_ms:snapshot.effective_lead_ms,
          self_power:num(snapshot.self_plan_power)||num(snapshot.self_power),count:rows.length,
          sample:rows.slice(0,32).map(function(r){return {roleId:r.roleId,power:r.planPower||r.power,
            incoming:r.incoming,attackable:r.attackable,reasons:r.reasons,why:rowReason(r,args),target:rowBrief(r)};})},'DEBUG');
      }
      if(automation.wave!==snapshot.attack_wave){
        automation.wave=snapshot.attack_wave;automation.lastAttack=-Infinity;automation.target=null;
      }
      if(snapshot.entered_battle){
        automationEvent('battle_entered',{battles:state.battles,battle_key:snapshot.battle_key});
        automationStatus('attack','已进入战斗');return;
      }
      if(!isEvent && args.calibrate===true){delay=calibratedAttack(snapshot,args,delay,me,false);return;}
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
          if(r.arrival_window_ms>0 && rowEligible(r,args))delay=Math.min(delay,r.arrival_window_ms);
        });
      }
      if(!target){automation.target=null;automationStatus('attack',isEvent?'当前没有合法目标，等待节点刷新':'当前没有合法目标，持续扫描');return;}
      if(automation.target!==target.roleId){
        automation.target=target.roleId;
        automationEvent('target_changed',{roleId:target.roleId,name:target.name,incoming:target.incoming,target:rowBrief(target)});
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
  // Two shots per predictable event: the first lands at event+barrier using the low landing delay,
  // the second one gap later covers uplink jitter. Targets that are simply idle use the interval train.
  function calibratedAttack(snapshot,args,delay,me,respun) {
    hookTimingMap();  // SEASON_MAP may be replaced when a new war is entered.
    var now=num(snapshot.server_now)||clockNow(), est=landingEstimate('challenge',args.lead_ms), gap=shotGap(args);
    var mine=num(snapshot.self_plan_power)||num(snapshot.self_power);
    var cap=args.power_limit>0?Math.min(mine,args.power_limit):mine;
    var rows=(snapshot.attack || []).concat(snapshot.defense || []);
    Object.keys(timing.bursts).forEach(function(key){if(timing.bursts[key].at<now-60000)delete timing.bursts[key];});
    var next=Infinity;
    if(snapshot.self_state!==1 && !snapshot.early_attack){
      var end=num(snapshot.battle_end_time)||num(snapshot.march_end_time);
      if(end>0)next=end-now-snapshot.effective_lead_ms;
    }
    rows.forEach(function(r){
      if(!rowEligible(r,args))return;
      if(r.arrival_window_ms>0)next=Math.min(next,r.arrival_window_ms);
      if(r.battle_window_ms>0)next=Math.min(next,r.battle_window_ms);
    });
    // Timers can fire a frame late: spin the last few milliseconds, then re-read the map once.
    if(!respun && next>0 && next<=15){
      spinUntil(now+next,20);
      var fresh=candidateSnapshot(Object.assign({compact:true},args),myRole() || me);
      if(fresh.ok && !fresh.entered_battle)return calibratedAttack(fresh,args,delay,me,true);
      return 1;
    }
    if(next>0 && next<Infinity)delay=Math.min(delay,Math.max(1,next-8));
    if(snapshot.self_state!==1 && !snapshot.early_attack){
      automationStatus('attack','等待'+(snapshot.self_state_name || '状态变化')+'的提前窗口');return delay;
    }
    var target=pickAttackTarget(snapshot,args);
    if(!target){automation.target=null;automationStatus('attack','当前没有合法目标，持续扫描');return delay;}
    if(automation.target!==target.roleId){
      automation.target=target.roleId;
      automationEvent('target_changed',{roleId:target.roleId,name:target.name,incoming:target.incoming,target:rowBrief(target)});
    }
    var ev=null;
    if(snapshot.early_attack)ev={who:'self',kind:snapshot.self_event_kind || 'arrival',at:num(snapshot.self_event_at)};
    if(num(target.event_at)>0 && (!ev || num(target.event_at)>ev.at))ev={who:'target',kind:target.event_kind || 'arrival',at:num(target.event_at)};
    var m=module_(), self=myRole();
    if(ev && ev.at>0){
      var key=ev.who==='self'?'self:'+ev.kind+':'+ev.at:'target:'+target.roleId+':'+ev.kind+':'+ev.at;
      var burst=timing.bursts[key] || (timing.bursts[key]={shots:0,first:0,at:ev.at,mode:shotMode(args,ev.kind)});
      var maxShots=burst.mode==='double'?2:1;
      if(burst.shots>=maxShots){automationStatus('attack',maxShots===2?'两发已发出，等待结果':'单发已发出，等待结果');return Math.min(delay,args.interval_ms);}
      var barrier=barrierFor(args,ev.kind), early=ev.at+barrier-est.low;
      // 单发"晚"= 双发里第二发的时刻；记录里仍标为第 2 发，便于和双发统计对照。
      var planned=burst.shots===0?(burst.mode==='late'?early+gap:early):burst.first+gap;
      var shotNo=burst.mode==='late'?2:burst.shots+1;
      var wait=planned-clockNow();
      if(wait>15){automationStatus('attack','第'+shotNo+'发待发 '+target.roleId);return Math.min(delay,Math.max(1,wait-8));}
      if(wait>0)spinUntil(planned,20);
      burst.shots++;if(burst.shots===1)burst.first=early;
      var receipt=dispatchAttack(m,self,snapshot,target.roleId,{shot:shotNo,event_kind:ev.kind,event_at:ev.at,
        barrier:barrier,low:est.low,high:est.high,planned_send:Math.round(planned),burst:key,burst_mode:burst.mode});
      automation.lastAttack=latencyNow();
      automationEvent('challenge_sent',{message:'发起挑战（第'+shotNo+'发'+(maxShots===1?'，单发':'')+'）',shot_mode:burst.mode,request_seq:receipt.request_seq,roleId:target.roleId,
        name:target.name,power:target.planPower||target.power,node:snapshot.node,event:ev.kind,event_at:ev.at,
        planned_send:Math.round(planned),low:est.low,high:est.high,source:est.source,gap_ms:gap,mode:args.mode,target:rowBrief(target)});
      automationStatus('attack','第'+shotNo+'发已发出 '+target.roleId);
      return burst.shots<maxShots?Math.max(1,gap-8):Math.min(delay,args.interval_ms);
    }
    var due=automation.lastAttack+args.interval_ms-latencyNow();
    if(due>0)return Math.min(delay,due);
    var plain=dispatchAttack(m,self,snapshot,target.roleId,{shot:0,low:est.low,high:est.high});
    automation.lastAttack=latencyNow();
    automationEvent('challenge_sent',{message:'发起挑战',request_seq:plain.request_seq,roleId:target.roleId,
      name:target.name,power:target.planPower||target.power,node:snapshot.node,interval_ms:args.interval_ms,mode:args.mode});
    automationStatus('attack','持续挑战 '+target.roleId+'；间隔 '+args.interval_ms+'ms');
    return Math.min(delay,args.interval_ms);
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
    var a=args.attack, farming=args.profile==='farm', auto=args.profile==='auto', f=args.farm;
    // 全自动只按胜率挑人（不看战力上限），加速用自己的开关，和半自动的「自动行军」互不影响。
    if(auto){a=Object.assign({},a,{enabled:true,win_rate:num(a.win_rate) || 95,power_limit:0});}
    var s=farming?{enabled:f.march,interval_seconds:f.interval_seconds}:auto?{enabled:!args.auto || args.auto.speed!==false}:args.speed_up;
    var execution=args.execution==='predictive'?'predictive':'event';
    if(args.execution)a.mode=execution;
    if(farming)a.enabled=false;
    var config={attack:{enabled:!!args.enabled && !!a.enabled,mode:a.mode==='predictive'?'predictive':'event',lead_ms:num(a.lead_ms,200),
      dynamic_lead:a.dynamic_lead===true,interval_ms:Math.max(1,Math.min(10000,num(a.interval_ms,200))),
      power_limit:num(a.power_limit),max_battles:0,lowest_power_first:a.lowest_power_first===true,
      win_rate:Math.max(0,Math.min(99,num(a.win_rate))),
      auto_tune:a.auto_tune===true,adaptive_shots:a.adaptive_shots===true,
      calibrate:a.calibrate===true,shot_gap_ms:Math.max(0,Math.min(1000,num(a.shot_gap_ms))),
      barrier_arrival_ms:Math.max(0,Math.min(1000,num(a.barrier_arrival_ms))),
      barrier_battle_ms:Math.max(0,Math.min(1000,num(a.barrier_battle_ms))),
      barrier_guard_ms:Math.max(0,Math.min(1000,num(a.barrier_guard_ms,10)))},
      speed_up:{enabled:!!args.enabled && !!s.enabled,max_times:num(s.max_times),interval_seconds:num(s.interval_seconds)}};
    config.execution=args.execution?execution:null;
    config.profile=farming?'farm':auto?'auto':'semi';
    config.power_role=args.power_role || '';
    var r=args.relations || {};
    // Same keys as the stored settings, so overlay controls can feed this config back in unchanged.
    config.relations={legions:Object.assign({},r.legions || {}),order:(Array.isArray(r.order)?r.order:[]).map(String),default:r.default==='neutral'?'neutral':'enemy',
      priority:r.priority==='strict'?'strict':'weighted',neutral_weight:Math.max(0,Math.min(100,num(r.neutral_weight,50))),
      ally_threat:r.ally_threat===true,ally_farm_line_wan:Math.max(0,num(r.ally_farm_line_wan)),
      ally_farm_rule:r.ally_farm_rule==='grudge'?'grudge':'digging',ally_cover:r.ally_cover!==false};
    var au=args.auto || {};
    config.auto=auto?{seek:au.seek!==false,avoid:au.avoid!==false,revive:au.revive!==false,speed:au.speed!==false,
      pill_limit:Math.max(0,Math.min(999,num(au.pill_limit,10))),min_energy:Math.max(0,Math.min(100,num(au.min_energy))),
      low_energy:au.low_energy==='crash'?'crash':'rebirth',
      storm:au.storm!==false,storm_threats:Math.max(1,Math.min(10,num(au.storm_threats,2))),storm_kills:Math.max(2,Math.min(50,num(au.storm_kills,4))),gold_reserve:Math.max(0,num(au.gold_reserve))}:null;
    config.farm={enabled:farming && !!args.enabled && !!f.enabled,escape:farming && !!args.enabled && !!f.escape,
      mark:farming && f.mark!==false,march:!!f.march,interval_seconds:num(f.interval_seconds),reserve_ms:num(f.reserve_ms,1000)};
    automation.revision=num(args.revision);
    var masterChanged=automation.enabled!==!!args.enabled;
    automation.enabled=!!args.enabled;
    if(JSON.stringify(config)===JSON.stringify(automation.config) && !masterChanged)return automationEvents(args);
    var previousLast=automation.lastAttack;
    var old=automation.config;
    // 切换模式或执行方式时，正在进行的撤离继续完成（撤离是保命动作）。
    var keep=!!args.enabled && !!old && (!farming || config.farm.escape);
    stopAutomation('配置变更',keep);
    var epoch=automation.epoch;
    if(!config.farm.enabled && !config.farm.escape){restoreGuard();farmState.scope=null;}
    if(!keep)farmState.leaving=null;
    automation.config=config;automation.lastAttack=previousLast;
    automationEvent('configured',{version:VERSION,epoch:epoch,enabled:!!args.enabled,profile:config.profile,execution:config.execution,
      power_role:config.power_role,farm:config.farm,attack:config.attack,speed_up:config.speed_up,auto:config.auto,relations:config.relations});
    if(!args.enabled){unbindRecap();removeBloodmoonOverlay();return automationEvents(args);}
    try {
      await libs();await serverNow(true);
      if(farming && !lib.seasonHelper)lib.seasonHelper=(await chunk('season-helper.ts')).seasonHelper;
    }
    catch(error){if(epoch===automation.epoch){automationEvent('initialization_error',{message:String(error),stopped:true},'ERROR');stopAutomation('初始化异常');}throw error;}
    if(epoch!==automation.epoch)return automationEvents(args);
    bindRecap();
    startBloodmoonOverlay();
    if(config.farm.enabled || config.farm.escape)bindFarm(epoch);
    if(config.attack.enabled && !retreat.active)retreat.target=null;
    hookTimingMap();
    if(config.attack.enabled){if(config.attack.mode==='event')bindEventAttack(epoch);else attackTick(epoch);}
    if(config.speed_up.enabled){bindSpeedSignals(epoch);speedTick(epoch);}
    hookStrikeDoubleTap();
    if(config.profile==='auto' || automation.strike || automation.marchTarget)autoTick(epoch);
    return automationEvents(args);
  }


  // ── 全自动：复活、低耐力、避战、寻敌（攻击仍由 attackTick 负责）──
  var autoPilot={timer:null,epoch:-1,status:'未启用',lastSend:{},manual:false,busy:false,rejected:{},noKillSince:0,noKillNotified:false,sent:0,seek:null,lastLook:-Infinity,farSince:0,watch:null,cut:{},trapSince:0,risk:'',marchFails:0,marchAfter:0,storms:[],stormSkip:{},rank:[]};
  var AUTO_REJECT_MS=30000, AUTO_STARVE_ENERGY=50, AUTO_STARVE_MS=20000, AUTO_SHORT_WAIT=5, MAIN_NEAR=6, MAIN_MIDDLE=12, MAIN_FAR_MS=10000, SINGLE_TARGET=0.5, GUARD_FIGHT=6, HOLD_FROM_MS=130000, HOLD_MAX_MS=60000, FALL_SECONDS=20, TRAP_MS=10000, CUT_MS=15000;
  // 自动强攻：营地里的人 1 分钟后大多还在，不按驻留时间打折；每多一个强敌收益打八折；赶到时预计至少还剩 1 人才去。
  var CAMP_STAY=0.9, STORM_RISK=0.8, STORM_LEFT=1, STORM_MISSES=2;
  // 本脚本发出的行军目的地；不在这里的行军就是玩家在游戏里手动点的。
  var ownMarches={};
  function noteOwnMarch(to) { if(to)ownMarches[to.x+'_'+to.y]=latencyNow(); }
  // 全自动下玩家手动行军：把目的地当作指定目标，到达后照常打。
  function adoptManualMarch(data, me) {
    var move=data.moveInfos && data.moveInfos.get(me.id), to=move && move.to;
    if(!to)return;
    var key=to.x+'_'+to.y, sent=ownMarches[key];
    // 还在飞就一直算自己发的（缓着不加速时一趟会超过 60 秒）。
    if(sent!==undefined && latencyNow()-sent<60000){ownMarches[key]=latencyNow();return;}
    if(autoPilot.manualMove===key+':'+num(move.start))return;
    autoPilot.manualMove=key+':'+num(move.start);
    if(automation.marchTarget && automation.marchTarget.key===key)return;
    automationEvent('manual_march',{start:num(move.start),to:{x:num(to.x),y:num(to.y)}});
    setTarget({x:num(to.x),y:num(to.y),manual:true});
  }
  // 行军被服务器拒绝的目的地暂时不再选（30 秒），下一轮直接换一个重新规划。
  function marchRejected(key) {
    var until=autoPilot.rejected[key];
    if(!until)return false;
    if(latencyNow()>=until){delete autoPilot.rejected[key];return false;}
    return true;
  }
  // 驻留存活率：敌人在节点上再停留 t 秒的概率（12-19 实战统计）。
  var STAY=[[0,1],[10,.63],[15,.53],[20,.43],[30,.29],[60,.14]];
  function stayProbability(sec) {
    sec=Math.max(0,num(sec));
    for(var i=1;i<STAY.length;i++)if(sec<=STAY[i][0]){
      var a=STAY[i-1],b=STAY[i];return a[1]+(b[1]-a[1])*(sec-a[0])/(b[0]-a[0]);
    }
    return STAY[STAY.length-1][1]*Math.pow(0.5,(sec-60)/60);
  }
  function autoGoldReserve() {
    var au=automation.config && automation.config.profile==='auto' && automation.config.auto;
    return au?num(au.gold_reserve):0;
  }
  function autoStatus(text) {
    if(autoPilot.status===text)return;
    autoPilot.status=text;automationEvent('auto_state',{status:text});
  }
  function autoOnce(key, ms) {
    var now=latencyNow();
    if(now-(autoPilot.lastSend[key] || -1e12)<ms)return false;
    autoPilot.lastSend[key]=now;return true;
  }
  // 复活丹账本：按道具数量的减少计数（手动吃的也算），按战场保存在页面全局上。
  function pillLedger(m) {
    var war=String(m && m.enteredMapId), ledger=g.__e0e1PillLedger;
    if(!ledger || ledger.war!==war)ledger=g.__e0e1PillLedger={war:war,used:0,last:null};
    var item=(constants() || {}).ReviveCostItem || [0,1], count=-1;
    try {count=num(lib.helper.getItemCount(item[0]),-1);} catch(error){traceException('pill.exception',error);}
    ledger.cost=Math.max(1,num(item[1],1));ledger.count=count;
    if(count>=0){
      if(ledger.last!==null && count<ledger.last){
        ledger.used+=Math.max(1,Math.round((ledger.last-count)/ledger.cost));
        automationEvent('pill_used',{used:ledger.used,count:count});
      }
      ledger.last=count;
    }
    return ledger;
  }
  var AUTO_TIMEOUT_MS=10000;
  function withTimeout(job, ms, message) {
    var timer=null;
    return Promise.race([Promise.resolve(job),new Promise(function(resolve,reject){
      timer=setTimeout(function(){reject(new Error(message || '请求超时'));},ms);
    })]).finally(function(){clearTimeout(timer);});
  }
  // 全自动请求：10 秒没回执按失败处理，下一轮重新判断状态后重试，不会卡住循环。
  // info 写进回执日志；n 每次递增，连续两次同样的成功也各记一条。
  function autoSend(kind, job, info) {
    var n=++autoPilot.sent, sentAt=latencyNow();
    function receipt(ok, error) { return Object.assign({n:n,ok:ok,error:error,ms:Math.round(latencyNow()-sentAt)},info); }
    state.outstanding++;
    return withTimeout(job,AUTO_TIMEOUT_MS,'请求超时').then(function(result){
      var ok=result===true || (result && result.err===null);
      automationEvent('auto_'+kind,receipt(ok,result && result.err ? String(result.err.error || result.err.code || result.err) : ''),ok?'INFO':'WARNING');
      return ok;
    },function(error){automationEvent('auto_'+kind,receipt(false,String(error)),'WARNING');return false;})
      .finally(function(){state.outstanding--;});
  }
  function speedPlan() {
    var conf=constants() || {}, item=conf.MarchSpeedUpItem, cfg=automation.config;
    if(!cfg || !cfg.speed_up.enabled || !Array.isArray(item))return null;
    var count=-1;
    try {count=num(lib.helper.getItemCount(item[0]),-1);} catch(error){return null;}
    if(count<num(item[1])+autoGoldReserve())return null;
    return {cd:Math.max(1,num(conf.MarchSpeedUpCD,30)),min:Math.max(1,num(conf.MarchSpeedUpMinTime,10))};
  }
  // Seconds to arrive, assuming each speed-up halves the remaining time (CD and minimum-time rules apply).
  function travelSeconds(m, me, steps, speed) {
    var base=typeof m.getSeasonMapMarchTimeByLength==='function'?num(m.getSeasonMapMarchTimeByLength(steps,me)):
      steps*num((constants() || {}).MarchSpeed,10);
    return speed?hurriedSeconds(base,speed):base;
  }
  // 剩余 base 秒的行军一路加速，最快还要多少秒。
  function hurriedSeconds(base, speed) {
    var t=0, rem=base;
    for(var i=0;i<12 && rem>=speed.min;i++){
      rem=rem/2;
      if(rem<=speed.cd){t+=rem;rem=0;break;}
      t+=speed.cd;rem-=speed.cd;
    }
    return t+rem;
  }
  function pathTo(source, from, to) {
    try {
      var path=source.navPath(from.x,from.y,to.x,to.y);
      if(!Array.isArray(path) || path.length<2)return null;
      path=path.map(function(p){return {x:Number(p.x),y:Number(p.y)};});
      var last=path[path.length-1];
      return path[0].x===Number(from.x) && path[0].y===Number(from.y) && last.x===Number(to.x) && last.y===Number(to.y)?path:null;
    } catch(error){return null;}
  }
  function nodePos(building, key) {
    var parts=String(key).match(/^(-?\d+)_(-?\d+)$/);
    var p=building && building.position || (parts && {x:Number(parts[1]),y:Number(parts[2])});
    return p && Number.isFinite(Number(p.x)) && Number.isFinite(Number(p.y))?{x:Number(p.x),y:Number(p.y)}:null;
  }
  function isMarchVisible(role, id) {
    return !isStealth(role) || !!currentMarchScene()?._flyFishManager?._flyFishMap?.has(id);
  }
  // 单位时间收益：按能动手的时刻排好，取"等到第几个人为止"最划算的那个；慢慢飞来的人不会白白抬高分数。
  function killRate(chances) {
    var sum=0, best=0;
    chances.slice().sort(function(a,b){return a.at-b.at;}).forEach(function(row){sum+=row.value;best=Math.max(best,sum/(row.at+5));});
    return best;
  }
  // 我方已在场（或比我先到）、而且打得过的人会先动手：在我赶到之前每人每 6 秒算抢走一个，剩下的才归我。
  function takenByGuards(chances, guards, travel) {
    guards.forEach(function(guard){guard.left=1+Math.floor(Math.max(0,travel-guard.at)/GUARD_FIGHT);});
    return chances.slice().sort(function(a,b){return a.at-b.at;}).filter(function(row){
      var guard=guards.find(function(g){return g.left>0 && attackWinProbability(g.role,row.role,false)>=0.5;});
      if(guard)guard.left--;
      return !!guard;
    });
  }
  function isCamp(building) { return num(building && building.bType)===1; }
  // 大本营开战后有 20 分钟护盾（pTime = 护盾结束时刻），期间别家进不去、也打不了。
  function isShielded(building) { return isCamp(building) && num(building.pTime)>num(lib.clock && lib.clock.serverTime); }
  // Threats and kills at one node, relative to the time I would arrive there (server ms).
  // `seeking`: I am choosing where to go, so enemies our own side will finish first do not count.
  function assessNode(key, building, data, me, side, args, arriveAt, seeking) {
    var rate=num(args.win_rate)/100 || 0.95, cfg=relationConfig() || {}, out={value:0,threat:false,by:null,kills:0,allies:0,rate:0,wait:0,taken:0,threats:0,left:0,legion:0}, chances=[], guards=[];
    var now=num(lib.clock && lib.clock.serverTime), travel=Math.max(0,(arriveAt-now)/1000), m=module_();
    var stay=seeking && isCamp(building) && num(building.ownerId)!==side?CAMP_STAY:stayProbability(travel);
    each(building.members,function(_,id){
      var role=data.roles.get(id);
      if(!role || num(role.id)===num(me.id) || ![1,3].includes(num(role.state)))return;
      var rel=relationOf(role.lId,side);
      if(rel==='self' || rel==='ally'){if(rel==='self'){guards.push({role:role,at:0});if(unflaggedPower(role)>=unflaggedPower(me))out.allies++;}}
      if(dingThreat(me,role,side,rate)){out.threat=true;out.threats++;out.by=out.by || role;return;}
      if(rel==='self' || !targetEligible(me,role,args,side))return;
      var weight=rel==='neutral'?(cfg.priority==='strict'?0.01:num(cfg.neutral_weight,50)/100):1;
      // 正在打别人的，要等那一局结束才能动手。
      var busy=num(role.state)===3?(num(m && m.getTimerByRole && m.getTimerByRole(role,null)?.endTime)-now)/1000:0;
      var gain=weight*stay;
      out.kills++;out.value+=gain;chances.push({at:Math.max(travel,busy),value:gain,stay:stay,role:role});
    });
    each(data.moveInfos,function(move,id){
      var role=data.roles.get(id), to=move && move.to;
      if(!to || to.x+'_'+to.y!==key || num(role && role.state)!==2 || num(role.id)===num(me.id) || !isMarchVisible(role,id))return;
      var arrive=num(move.arrive), rel=relationOf(role.lId,side);
      if(rel==='self'){if(arrive<=arriveAt){guards.push({role:role,at:Math.max(0,(arrive-now)/1000)});if(unflaggedPower(role)>=unflaggedPower(me))out.allies++;}return;}
      if(dingThreat(me,role,side,rate)){if(arrive<=arriveAt+10000){out.threat=true;out.threats++;out.by=out.by || role;}return;}
      if(!targetEligible(me,role,args,side) || arrive>arriveAt+25000)return;
      var weight=rel==='neutral'?(cfg.priority==='strict'?0.01:num(cfg.neutral_weight,50)/100):1;
      out.kills++;out.value+=0.8*weight;chances.push({at:Math.max(travel,(arrive-now)/1000),value:0.8*weight,stay:0.8,role:role});
    });
    // 寻敌时按“自己人抢得完几个”精确扣，不再叠加减半；待在本节点、避战仍用原来的减半。
    var cover=out.allies && !seeking && cfg.ally_cover!==false?0.5:1;
    if(seeking && cfg.ally_cover!==false && guards.length){
      takenByGuards(chances,guards,travel).forEach(function(row){
        chances.splice(chances.indexOf(row),1);out.kills--;out.value-=row.value;out.taken++;
      });
      if(!chances.length)out.value=0;
    }
    out.value*=cover;out.rate=killRate(chances)*cover;
    // 这个节点算哪个阴司的：能打的人里谁家最多就算谁家。left = 赶到时预计还剩几个。
    var byLegion={};
    chances.forEach(function(row){
      var id=num(row.role.lId);out.left+=row.stay;byLegion[id]=(byLegion[id] || 0)+1;
      if(!out.legion || byLegion[id]>byLegion[out.legion])out.legion=id;
    });
    // 到了之后还要等多少秒才有第一个能打的人。
    if(chances.length)out.wait=Math.max(0,Math.min.apply(null,chances.map(function(row){return row.at;}))-travel);
    return out;
  }
  // 己方节点的血量走势：正在掉、按最近的速度 20 秒内会掉光，或已经见底且有敌人在场，就算快失守。
  var nodeHealth={war:null,rows:{}};
  function noteNodeHealth(m, data, side) {
    var war=String(m && m.enteredMapId), now=latencyNow();
    if(nodeHealth.war!==war)nodeHealth={war:war,rows:{}};
    each(data.buildings,function(b,key){
      if(!b || num(b.ownerId)!==side || !(num(b.maxHP)>0)){delete nodeHealth.rows[key];return;}
      var hp=num(b.curHP), row=nodeHealth.rows[key];
      if(!row){nodeHealth.rows[key]={hp:hp,seen:now,drops:[]};return;}
      if(hp<row.hp)row.drops.push({from:row.seen,at:now,lost:row.hp-hp});
      else if(hp>row.hp)row.drops=[];
      row.drops=row.drops.filter(function(d){return now-d.at<=15000;});
      row.hp=hp;row.seen=now;
    });
  }
  function fallSeconds(key) {
    var row=nodeHealth.rows[key];
    if(!row || !row.drops.length)return Infinity;
    var lost=row.drops.reduce(function(sum,d){return sum+d.lost;},0), span=Math.max(5,(latencyNow()-row.drops[0].from)/1000);
    return row.hp/(lost/span);
  }
  function isFalling(key, data, side) {
    var b=data.buildings.get(key), row=nodeHealth.rows[key];
    if(!b || !row || num(b.ownerId)!==side)return false;
    if(fallSeconds(key)<=FALL_SECONDS)return true;
    if(row.hp>0)return false;
    var raided=false;
    each(b.members,function(_,id){
      var role=data.roles.get(id);
      if(role && [1,3].includes(num(role.state)) && !['self','ally'].includes(relationOf(role.lId,side)))raided=true;
    });
    return raided;
  }
  function underAttack(key, data, side) {
    var b=data.buildings.get(key), row=nodeHealth.rows[key], raided=false;
    if(!b || !row || !row.drops.length)return false;
    each(b.members,function(_,id){
      var role=data.roles.get(id);
      if(role && [1,3].includes(num(role.state)) && !['self','ally'].includes(relationOf(role.lId,side)))raided=true;
    });
    return raided;
  }
  // 出口 = 从 at 往外走碰到的第一个己方节点。站在非己方节点（或脚下快失守）时：
  // 一个出口都没有就是被困；出口全都快失守、或只剩一个出口且正在被打，就是退路快断。
  function exitState(data, side, at) {
    var source=currentMarchScene()?.sourceMap, here=at && at.x+'_'+at.y, building=here && data.buildings.get(here);
    if(!source || typeof source.navPath!=='function' || !building)return null;
    var own=num(building.ownerId)===side, out={doors:[],falling:[],trapped:false,cut:false};
    if(own && !isFalling(here,data,side))return out;
    data.buildings.forEach(function(b,key){
      var to=b && key!==here && num(b.ownerId)===side && nodePos(b,key), path=to && pathTo(source,at,to);
      if(!path)return;
      var door=path.slice(1).map(function(p){return p.x+'_'+p.y;}).find(function(k){return num(data.buildings.get(k)?.ownerId)===side;}) || key;
      if(!out.doors.includes(door))out.doors.push(door);
    });
    out.falling=out.doors.filter(function(key){return isFalling(key,data,side);});
    if(out.doors.length===1 && !out.falling.length && underAttack(out.doors[0],data,side))out.falling=out.doors.slice();
    out.trapped=!own && !out.doors.length;
    out.cut=out.doors.length>0 && out.falling.length===out.doors.length;
    return out;
  }
  // 寻敌：退路快断的鼎 15 秒内不去，免得刚撤出来又飞回去被困。
  function pickSeek(m, me, data, side, args) {
    for(var i=0;i<4;i++){
      var plan=planSeek(m,me,data,side,args,false);
      if(!plan)return null;
      var exits=exitState(data,side,plan.to);
      if(!exits || !exits.cut)return plan;
      autoPilot.cut[plan.key]=latencyNow()+CUT_MS;
    }
    return null;
  }
  function noteExitRisk(m, me, data, side, here, exits) {
    var risk=!exits?'':exits.trapped?'trapped':exits.cut?'cut':'';
    if(risk===autoPilot.risk)return;
    autoPilot.risk=risk;
    recapSafe(function(){automationEvent('exit_risk',{risk:risk || 'ok',here:here,doors:exits?exits.doors.length:null,falling:(exits && exits.falling || []).map(function(key){
      var b=data.buildings.get(key);return {key:key,hp:num(b.curHP),max:num(b.maxHP),seconds:Math.round(Math.min(999,fallSeconds(key)))};}),
      free_left:freeRevives(me),self:selfBrief(me)},risk?'WARNING':'INFO');});
  }
  // 主攻 = 玩家双击的鼎，到达后仍保留，再双击它取消、双击别的鼎换掉；要不要强攻只看鼎上的按钮。
  function mainInfo() { return automation.mainTarget || automation.marchTarget; }
  // 六角格直线距离：奇数列比偶数列低半格，与 borderDing 的相邻规则一致。
  function hexDistance(a, b) {
    var row=function(p){return p.y-(p.x-(p.x&1))/2;}, dx=a.x-b.x, dr=row(a)-row(b);
    return Math.max(Math.abs(dx),Math.abs(dr),Math.abs(dx+dr));
  }
  // 0 = 主攻附近（相邻一两圈鼎），1 = 稍远，2 = 跨图。
  function mainTier(anchor, to) {
    if(!anchor)return 0;
    var far=hexDistance(anchor,to);
    return far<=MAIN_NEAR?0:far<=MAIN_MIDDLE?1:2;
  }
  // Rank every reachable ding by expected kills per second; enemy-held origin means "home first".
  function planSeek(m, me, data, side, args, ownOnly) {
    var source=currentMarchScene()?.sourceMap, origin=me.position;
    if(!source || typeof source.navPath!=='function' || !origin)return null;
    var now=num(lib.clock && lib.clock.serverTime), speed=speedPlan(), here=origin.x+'_'+origin.y;
    var hereBuilding=data.buildings.get(here), onEnemy=hereBuilding && num(hereBuilding.ownerId)!==side;
    var anchor=automation.mainTarget, best=null, homes=[], look={main:anchor && anchor.key,nodes:0,rejected:0,no_path:0,too_far:0,threat:0,nobody:0,guarded:[],ok:[],threats:[],storms:[]};
    var au=automation.config && automation.config.auto, storming=!ownOnly && !!au && au.storm;
    if(!ownOnly){autoPilot.seek=look;autoPilot.storms=[];}
    data.buildings.forEach(function(building,key){
      var p=nodePos(building,key);
      if(p && num(building.ownerId)===side && key!==here)homes.push({key:key,pos:p,building:building});
    });
    data.buildings.forEach(function(building,key){
      if(key===here || !building)return;
      if(marchRejected(key) || !ownOnly && autoPilot.cut[key]>latencyNow()){look.rejected++;return;}
      if(ownOnly && (isFalling(key,data,side) || ownOnly==='exit' && underAttack(key,data,side)))return;
      var name=source.BuildingTileMap?.get(key)?.buildingCfg?.buildingName ?? m.buildingNameMap?.get(key)?.[0];
      var own=num(building.ownerId)===side;
      if(ownOnly && !own)return;
      // 别家营地只作为强攻目标，普通寻敌仍然只去鼎。
      var camp=storming && !own && isCamp(building) && !isShielded(building);
      if(!/鼎$/.test(String(name || '')) && !own && !camp)return;
      var to=nodePos(building,key);if(!to)return;
      look.nodes++;
      var path=pathTo(source,origin,to), first=path, steps=path?path.length-1:0;
      if(!path && onEnemy && !own){
        // Two legs: back to one of our nodes, then out. Only the first leg is sent now.
        homes.forEach(function(home){
          var a=pathTo(source,origin,home.pos);if(!a)return;
          var b=pathTo(source,home.pos,to);if(!b)return;
          var total=a.length-1+b.length-1;
          if(!first || total<steps){first=a;steps=total;}
        });
      }
      if(!first){look.no_path++;return;}
      if(!speed && steps>2){look.too_far++;return;}
      var seconds=travelSeconds(m,me,steps,speed), arriveAt=now+seconds*1000;
      var node=assessNode(key,building,data,me,side,args,arriveAt,!ownOnly);
      if(storming && (node.threat || camp) && node.threats<=au.storm_threats && node.kills>=au.storm_kills && node.left>=STORM_LEFT){
        var storm={key:key,to:to,legion:node.legion,threats:node.threats,kills:node.kills,left:Math.round(node.left*10)/10,camp:camp,
          seconds:Math.round(seconds),tier:mainTier(anchor,to),score:Math.round(node.rate*Math.pow(STORM_RISK,node.threats)*10000)/10000};
        autoPilot.storms.push(storm);look.storms.push(Object.assign({},storm,{to:undefined}));
      }
      if(camp)return;
      if(node.threat){look.threat++;if(look.threats.length<3)look.threats.push({key:key,by:node.by});return;}
      if(!ownOnly && node.value<=0){if(node.taken)look.guarded.push(key);else look.nobody++;return;}
      var score=ownOnly?(node.value+0.01)/(seconds+5):node.rate*(node.kills===1?SINGLE_TARGET:1), tier=mainTier(anchor,to);
      look.ok.push({key:key,score:Math.round(score*10000)/10000,kills:node.kills,taken:node.taken,seconds:Math.round(seconds),tier:tier,wait:Math.round(node.wait),steps:steps});
      // 先比离主攻的远近，同一档里再比收益；避战撤离也一样，不会一口气退到地图另一头。
      if(!best || tier<best.tier || tier===best.tier && score>best.score)best={tier:tier,key:key,to:to,path:first,steps:steps,seconds:seconds,score:score,kills:node.kills,
        leg:first!==path?'home':'direct',dest:first[first.length-1]};
    });
    return best;
  }
  // 寻敌这一轮看过的鼎：每种原因排除了几个，前三个候选，以及挡路的强敌。
  function seekBrief(me, side) {
    return recapSafe(function(){
      var look=autoPilot.seek;
      if(!look)return null;
      return Object.assign({},look,{ok:look.ok.length,best:look.ok.slice().sort(function(a,b){return a.tier-b.tier || b.score-a.score;}).slice(0,3),
        storms:look.storms.slice().sort(function(a,b){return b.score-a.score;}).slice(0,3),
        threats:look.threats.map(function(row){return {key:row.key,by:roleBrief(row.by,me,side)};})});
    });
  }
  // 全自动每 5 秒留一份现场：身边局势、寻敌结果、玩家指定的目标。
  function logAutoLook(me, side, here, spot, plan, idle) {
    if(latencyNow()-autoPilot.lastLook<5000)return;
    autoPilot.lastLook=latencyNow();
    recapSafe(function(){
      automationEvent('auto_look',{server_time:clockNow(),self:selfBrief(me),here:here,kills:spot.kills,wait:Math.round(spot.wait),rate:Math.round(spot.rate*10000)/10000,threat:roleBrief(spot.by,me,side),
        plan:plan?{key:plan.key,tier:plan.tier,kills:plan.kills,score:Math.round(plan.score*10000)/10000,seconds:Math.round(plan.seconds),leg:plan.leg}:null,seek:seekBrief(me,side),
        main:targetInfo(automation.mainTarget),target:targetInfo(automation.marchTarget),strike:targetInfo(automation.strike),idle_ms:Math.round(idle)},'DEBUG');
    });
  }
  async function autoMarch(m, me, plan, why) {
    if(latencyNow()<autoPilot.marchAfter || !autoOnce('march',1500) || typeof m.startMove!=='function')return;
    recapSafe(function(){
      var side=mySide(m,me);
      automationEvent('auto_plan',{n:autoPilot.sent+1,why:why,key:plan.key,dest:plan.dest,leg:plan.leg,steps:plan.path && plan.path.length-1,
        seconds:Math.round(plan.seconds),kills:plan.kills,score:plan.score,tier:plan.tier,self:selfBrief(me),
        threat:roleBrief(plan.threat,me,side),stay:plan.stay,seek:/寻敌/.test(why)?seekBrief(me,side):null});
    });
    automation.autoTarget={key:plan.key,to:plan.to,at:latencyNow()};
    autoStatus(why+' → '+plan.to.x+','+plan.to.y+(plan.leg==='home'?'（先回己方）':'')+'，约'+Math.round(plan.seconds)+'秒');
    noteMarchSent(mapData()?.moveInfos?.get(me.id));
    noteOwnMarch(plan.dest);
    var ok=await autoSend('march',m.startMove({warId:m.enteredMapId,path:plan.path,to:plan.dest}),{key:plan.key,why:why});
    try{collectMoveSamples();}catch(error){traceException('timing.sample.exception',error);}
    if(ok)autoPilot.marchFails=autoPilot.marchAfter=0;
    if(!ok){
      automation.autoTarget=null;
      var after=myRole();
      // 已经在走（回执丢了）就不算被拒；否则暂时拉黑这个目的地，下一轮重新规划。
      if(!after || num(after.state)!==2){
        autoPilot.rejected[plan.key]=latencyNow()+AUTO_REJECT_MS;
        // 第一次被拒马上换个目的地；连续被拒就 1.5、3、6 … 最多 15 秒再试，绝不连发。
        autoPilot.marchFails++;
        if(autoPilot.marchFails===1)autoPilot.lastSend.march=-Infinity;
        else autoPilot.marchAfter=latencyNow()+Math.min(15000,1500*Math.pow(2,autoPilot.marchFails-2));
        automationEvent('auto_replan',{n:autoPilot.sent,key:plan.key,why:why},'WARNING');
      }
    }
  }
  async function autoStep(m, me, data, side, cfg) {
    var au=cfg.auto || {}, now=num(lib.clock && lib.clock.serverTime), st=num(me.state);
    if(cfg.profile!=='auto' && (st===4 || st===0)){reviewStorm(m,me,data,side,cfg);return;}
    pillLedger(m);
    if(cfg.profile==='auto')noteNodeHealth(m,data,side);
    if(st===2 && cfg.profile==='auto')adoptManualMarch(data,me);
    reviewStorm(m,me,data,side,cfg);
    // 强攻中打完一局，重新给一次出手时间，能接着打下一个就不撤。
    if(st===3 && automation.strike && me.position && me.position.x+'_'+me.position.y===automation.strike.key)autoPilot.strikeArrived=null;
    if(st===4 || st===5 && me.allowRevive){
      automation.autoTarget=null;autoPilot.noKillSince=0;autoPilot.noKillNotified=false;
      if(!au.revive){autoStatus('阵亡，自动复活已关闭');return;}
      // 有免费次数时状态是阵亡并倒计时；免费次数用完后直接变成观战，只能吃丹。
      if(st===4 && me.allowRevive){
        var left=Math.ceil((num(me.reTime)-now)/1000);
        autoStatus(left>0?'等待免费复活 '+left+' 秒':'等待复活生效');return;
      }
      var ledger=pillLedger(m);
      if(ledger.used>=au.pill_limit){autoPilot.manual=true;autoStatus('复活丹已用 '+ledger.used+'/'+au.pill_limit+'，请手动复活');return;}
      if(ledger.count>=0 && ledger.count<ledger.cost){autoStatus('复活丹不足，请手动处理');return;}
      if(typeof m.resurrection!=='function' || !autoOnce('resurrection',3000))return;
      autoStatus('吃复活丹（已用 '+ledger.used+'/'+au.pill_limit+'）');
      await autoSend('resurrection',m.resurrection({warId:m.enteredMapId}));
      return;
    }
    if(st===0){
      // 主动复活不算阵亡（dieNum 仍为 0），所以也要看复活次数。
      if((num(me.dieNum)>0 || num(me.reTimes)>0) && au.revive && typeof m.confirmEnter==='function' && autoOnce('enter',2000)){
        autoStatus('复活完成，确认进场');await autoSend('enter',m.confirmEnter());
      }
      return;
    }
    autoPilot.manual=false;
    watchMarch(m,me,data);
    if(st!==1 || retreat.active)return;
    var args=cfg.attack, here=me.position && me.position.x+'_'+me.position.y, building=data.buildings.get(here);
    var spot=building?assessNode(here,building,data,me,side,args,now):{value:0,threat:false,kills:0,rate:0,wait:0};
    // 半自动：只执行玩家指定的目标与强攻（同样自动行军），其余由玩家决定。
    if(cfg.profile!=='auto'){
      if(automation.strike)await strikeStep(m,me,data,side,cfg,spot);
      else if(automation.marchTarget)await targetStep(m,me,data,side,cfg);
      return;
    }
    if(automation.strike && await strikeStep(m,me,data,side,cfg,spot))return;
    if(automation.marchTarget && !automation.strike && await targetStep(m,me,data,side,cfg))return;
    // 退路：身边的己方鼎快失守就先撤；已经被困又打不过来的人，就主动复活，比被打死少等约 40 秒。
    var exits=exitState(data,side,me.position);
    noteExitRisk(m,me,data,side,here,exits);
    autoPilot.trapSince=exits && exits.trapped?autoPilot.trapSince || latencyNow():0;
    if(exits && exits.trapped){
      var idleTrap=!spot.kills && au.seek && latencyNow()-autoPilot.trapSince>=TRAP_MS;
      if((spot.threat && au.avoid || idleTrap) && freeRevives(me)>0){
        if(typeof m.rebirth==='function' && autoOnce('rebirth',5000)){
          autoStatus(spot.threat?'被困且有强敌，主动复活脱身':'被困 '+TRAP_MS/1000+' 秒没人可打，主动复活脱身');
          await autoSend('rebirth',m.rebirth());
        }
        return;
      }
      if(!spot.kills){automation.autoTarget=null;autoStatus('四周都不是己方领地，走不了，等己方打通');return;}
    }
    if(exits && exits.cut && au.avoid){
      var away=planSeek(m,me,data,side,args,'exit');
      if(away){await autoMarch(m,me,away,'退路快断，先撤');return;}
    }
    // 有没有可杀的人：本节点能杀，或者寻敌找得到。
    autoPilot.seek=null;autoPilot.storms=[];
    // 身边的人马上能打就留下；要等他慢慢飞过来，就和去别处的单位时间收益比，别处更划算就走。
    var waiting=spot.kills>0 && spot.wait>AUTO_SHORT_WAIT;
    var plan=exits && exits.trapped || (spot.kills>0 && !waiting) || !au.seek?null:pickSeek(m,me,data,side,args);
    var spotTier=waiting && plan?mainTier(automation.mainTarget,me.position):0;
    var leave=!!plan && waiting && (plan.tier<spotTier || plan.tier===spotTier && plan.score>spot.rate);
    var base=Math.max(plan?plan.score:0,spot.kills?spot.rate:0), storm=autoPilot.storms.length?pickStorm(me,data,side,args,plan,base):null;
    var energy=num(me.energy,100), clock=latencyNow();
    if(spot.kills>0 || plan || storm){autoPilot.noKillSince=0;autoPilot.noKillNotified=false;}
    else if(!autoPilot.noKillSince)autoPilot.noKillSince=clock;
    var idle=autoPilot.noKillSince?clock-autoPilot.noKillSince:0;
    logAutoLook(me,side,here,spot,plan,idle);
    // 主动复活：低于最低耐力且本节点没人可打（或等人太慢本来就要走），还有免费次数就直接复活，不再低耐力飞去别处。
    // 免费次数用完后按下面的老规则：全图都没人可杀才复活，省复活丹。
    if(au.low_energy!=='crash' && au.min_energy>0 && energy<au.min_energy && (!spot.kills || leave || storm) && freeRevives(me)>0){
      await lowEnergyFallback(m,me,data,side,args,au,energy);return;
    }
    // 兜底：低于最低耐力且没人可杀立即执行；开着寻敌时，低于 50 耐力且连续 20 秒没人可杀也执行
    // （关寻敌说明玩家在人工介入，不用这条）。
    // 只是被自己人占着、并非全图没人时，不为此吃复活丹。
    var guarded=autoPilot.seek?autoPilot.seek.guarded.length:0;
    if(autoPilot.noKillSince && !(guarded && freeRevives(me)<=0) && ((au.min_energy>0 && energy<au.min_energy) ||
        (au.seek && energy<AUTO_STARVE_ENERGY && idle>=AUTO_STARVE_MS))){
      await lowEnergyFallback(m,me,data,side,args,au,energy);return;
    }
    if(au.avoid && spot.threat){
      var safe=planSeek(m,me,data,side,args,true) || retreatRoute(m,me);
      // 兜底路线也要真走得通、没被服务器拒过，否则会一直重发同一条。
      if(safe && !safe.key && (marchRejected(safe.to.x+'_'+safe.to.y) || !pathTo(currentMarchScene()?.sourceMap,me.position,safe.to)))safe=null;
      if(safe){await autoMarch(m,me,{key:safe.key || safe.to.x+'_'+safe.to.y,to:safe.to,dest:safe.dest || safe.to,path:safe.path,
        seconds:safe.seconds || 0,leg:'direct',threat:spot.by},'避战撤离');return;}
      autoStatus('有威胁但没有可撤节点');return;
    }
    if(storm && energy>=au.min_energy){
      startStorm(m,storm,base);
      if(await strikeStep(m,me,data,side,cfg,spot))return;
    }
    if(spot.kills>0 && !leave){automation.autoTarget=null;autoPilot.farSince=0;autoStatus((autoPilot.targetBlocked && automation.marchTarget?'指定目标暂不可行军；':'')+'本节点可杀 '+spot.kills+' 人'+(waiting?'，等人飞来（约 '+Math.ceil(spot.wait/5)*5+' 秒内）':''));return;}
    if(!au.seek){autoStatus('待命（寻敌已关闭）');return;}
    if(plan && plan.tier===2){
      // 主攻附近暂时没人可打：先等 10 秒看有没有新目标，仍没有才跨图。
      if(!autoPilot.farSince)autoPilot.farSince=clock;
      var hold=MAIN_FAR_MS-(clock-autoPilot.farSince);
      if(hold>0){autoStatus('主攻附近没有可杀的人，'+Math.ceil(hold/5000)*5+' 秒内仍没有再去远处');return;}
    }
    autoPilot.farSince=0;
    if(plan){await autoMarch(m,me,leave?Object.assign({},plan,{stay:{wait:Math.round(spot.wait),rate:Math.round(spot.rate*10000)/10000}}):plan,leave?'等人太慢，改去寻敌':'寻敌');return;}
    if(!autoPilot.noKillNotified){
      autoPilot.noKillNotified=true;
      automationEvent('auto_no_target',{server_time:clockNow(),energy:energy,here:here,threat:roleBrief(spot.by,me,side),seek:seekBrief(me,side)},'WARNING');
    }
    var countdown=energy<AUTO_STARVE_ENERGY && !(guarded && freeRevives(me)<=0)?'，'+Math.max(0,Math.ceil((AUTO_STARVE_MS-idle)/1000))+' 秒后执行兜底':'';
    autoStatus((autoPilot.targetBlocked && automation.marchTarget?'指定目标暂不可行军；':'')+(guarded?'剩下 '+guarded+' 个鼎有自己人能打，等新目标':'找不到可杀的人')+'（耐力 '+energy+'）'+countdown);
  }
  function freeRevives(me) { return num((constants() || {}).ReviveCountFree)-num(me.reTimes); }
  // 低耐力兜底：按配置去撞强敌，或主动复活（复活后耐力补满）。丹到上限时不处理，由玩家手动决定。
  async function lowEnergyFallback(m, me, data, side, args, au, energy) {
    if(au.low_energy==='crash'){
      var crash=planCrash(m,me,data,side,args);
      if(crash && crash.stay){autoStatus('耐力 '+energy+'，留在强敌所在节点等待被击杀');return;}
      if(crash){await autoMarch(m,me,crash,'耐力 '+energy+'，去撞强敌');return;}
    }
    var free=freeRevives(me)>0, ledger=pillLedger(m);
    if(!free && ledger.used>=au.pill_limit){autoPilot.manual=true;autoStatus('耐力 '+energy+'，复活丹已达上限，请手动处理');return;}
    if(typeof m.rebirth==='function' && autoOnce('rebirth',5000)){
      autoStatus('耐力 '+energy+'，本节点没人可打，主动复活');await autoSend('rebirth',m.rebirth());
    }
  }
  // ── 自动强攻：给敌对、中立阴司排序，从第一家开始找“一两个强敌 + 一群能打过的人”的节点 ──
  // 玩家拖过顺序就严格按那个顺序；没拖过时敌对排在中立前面，同类里场上能打过的人多的排前面。
  function rankLegions(me, data, side, args) {
    var rows={};
    each(data.roles,function(role){
      var rel=relationOf(role && role.lId,side), id=num(role && role.lId);
      if(id<=0 || rel==='self' || rel==='ally')return;
      var row=rows[id]=rows[id] || {id:id,name:String(data.legions && data.legions.get && data.legions.get(id)?.name || id),relation:rel,kills:0};
      if([1,2,3].includes(num(role.state)) && targetEligible(me,role,args,side))row.kills++;
    });
    return Object.keys(rows).map(function(id){return rows[id];}).sort(function(a,b){
      return legionRank(a.id,side)-legionRank(b.id,side) || b.kills-a.kills || a.id-b.id;
    });
  }
  // base = 不强攻时最好的选择（去安全的鼎，或原地等人）的收益，强攻要比它划算才去。
  function pickStorm(me, data, side, args, plan, base) {
    var list=autoPilot.storms.filter(function(row){
      return !(autoPilot.stormSkip[row.key]>latencyNow()) && row.score>base && row.tier<2 && !(plan && row.tier>plan.tier);
    });
    if(!list.length)return null;
    var rank=autoPilot.rank=rankLegions(me,data,side,args), checks=0;
    for(var legion of rank){
      var rows=list.filter(function(row){return row.legion===legion.id;}).sort(function(a,b){return a.tier-b.tier || b.score-a.score;});
      for(var row of rows){
        if(++checks>4)return null;
        // 打完要能撤：没有出口或出口快失守的不去。
        var exits=exitState(data,side,row.to);
        if(exits && !exits.trapped && !exits.cut)return Object.assign({},row,{name:legion.name,relation:legion.relation});
      }
    }
    return null;
  }
  function startStorm(m, storm, base) {
    automation.strike={key:storm.key,x:storm.to.x,y:storm.to.y,at:latencyNow(),war:String(m.enteredMapId),auto:true,name:storm.name,misses:0,fought:false,battles:0};
    autoPilot.strikeArrived=null;autoPilot.farSince=0;
    recapSafe(function(){automationEvent('storm_start',{at:latencyNow(),key:storm.key,legion:storm.name,relation:storm.relation,threats:storm.threats,kills:storm.kills,left:storm.left,
      camp:storm.camp,seconds:storm.seconds,score:storm.score,base:Math.round(base*10000)/10000,rank:autoPilot.rank.map(function(row){return {name:row.name,relation:row.relation,kills:row.kills};})});});
  }
  // skipMs：这个节点多久之内不再自动强攻。
  function endStorm(reason, skipMs) {
    var s=automation.strike;
    if(!s || !s.auto)return;
    automation.strike=null;autoPilot.strikeArrived=null;
    if(skipMs)autoPilot.stormSkip[s.key]=latencyNow()+skipMs;
    automationEvent('storm_end',{key:s.key,legion:s.name,reason:reason,battles:s.battles,ms:Math.round(latencyNow()-s.at)});
  }
  // 每一轮重新看值不值得继续；不值得就结束，交还给普通的避战和寻敌。
  function reviewStorm(m, me, data, side, cfg) {
    var s=automation.strike, au=cfg.auto, st=num(me.state), args=cfg.attack, here=me.position && me.position.x+'_'+me.position.y;
    if(!s || !s.auto)return;
    if(cfg.profile!=='auto' || !au || !au.storm || !au.seek)return endStorm('自动强攻已关闭');
    if(st===4 || st===0 || st===5)return endStorm('阵亡',s.battles?30000:120000);
    if(automation.marchTarget && automation.marchTarget.key!==s.key)return endStorm('玩家指定了目标');
    if(st===3){
      if(here===s.key && !s.fighting){s.fighting=s.fought=true;s.battles++;}
      return;
    }
    s.fighting=false;
    var building=data.buildings.get(s.key), move=st===2 && data.moveInfos && data.moveInfos.get(me.id), to=move && move.to;
    if(!building)return endStorm('节点不存在',60000);
    var now=num(lib.clock && lib.clock.serverTime), direct=to && to.x+'_'+to.y===s.key;
    var node=assessNode(s.key,building,data,me,side,args,direct?Math.max(now,num(move.arrive)):now);
    if(node.threats>au.storm_threats)return endStorm('强敌增加到 '+node.threats+' 个',30000);
    if(here===s.key && st===1){
      if(!node.kills)return endStorm('能打的人打完了',node.threat?30000:0);
      var exits=exitState(data,side,me.position);
      if(exits && (exits.trapped || exits.cut))return endStorm('退路快断',30000);
      return;
    }
    if(node.kills<Math.ceil(au.storm_kills/2))return endStorm('人走了，只剩 '+node.kills+' 个能打的',15000);
    if(st===1 && num(me.energy,100)<au.min_energy)return endStorm('耐力不足');
    if(st===1 && marchRejected(s.key))return endStorm('行军被拒',30000);
  }
  // Route to a node: direct, or (standing on an enemy node) back to one of our nodes first.
  function routeTo(m, me, data, side, to) {
    var source=currentMarchScene()?.sourceMap, origin=me.position;
    if(!source || typeof source.navPath!=='function' || !origin)return null;
    var path=pathTo(source,origin,to);
    if(path)return {path:path,dest:to,steps:path.length-1,leg:'direct'};
    var best=null;
    data.buildings.forEach(function(building,key){
      var home=nodePos(building,key);
      if(!home || num(building && building.ownerId)!==side || key===origin.x+'_'+origin.y)return;
      var a=pathTo(source,origin,home), b=a && pathTo(source,home,to);
      if(!b)return;
      var steps=a.length-1+b.length-1;
      if(!best || steps<best.steps)best={path:a,dest:home,steps:steps,leg:'home'};
    });
    return best;
  }
  // 指定目标：行军可用时立即前往（不看危险）；到达即完成；暂时不可行军就照常杀敌、寻敌。
  async function targetStep(m, me, data, side, cfg) {
    var t=automation.marchTarget, here=me.position && me.position.x+'_'+me.position.y;
    if(here===t.key){
      automation.marchTarget=null;
      automationEvent('march_target',{target:null,reached:{x:t.x,y:t.y},main:targetInfo(automation.mainTarget)});
      autoStatus('已到达指定目标');
      return false;
    }
    var route=marchRejected(t.key)?null:routeTo(m,me,data,side,{x:t.x,y:t.y});
    if(!route){autoPilot.targetBlocked=true;return false;}
    autoPilot.targetBlocked=false;
    await autoMarch(m,me,{key:t.key,to:{x:t.x,y:t.y},dest:route.dest,path:route.path,
      seconds:travelSeconds(m,me,route.steps,speedPlan()),leg:route.leg},'前往指定目标');
    return true;
  }
  // 撞死：找一个能稳赢我的敌人所在节点（2 步内），没有就返回 null（改为主动复活）。
  function planCrash(m, me, data, side, args) {
    var source=currentMarchScene()?.sourceMap, origin=me.position, best=null;
    if(!source || !origin)return null;
    data.buildings.forEach(function(building,key){
      var to=nodePos(building,key);if(!to || marchRejected(key))return;
      var strong=false;
      each(building.members,function(_,id){
        var role=data.roles.get(id);
        if(role && num(role.state)===1 && relationOf(role.lId,side)!=='self' && mySurvival(me,role)<0.2)strong=true;
      });
      if(!strong)return;
      if(key===origin.x+'_'+origin.y){best={key:key,to:to,stay:true,path:[origin],seconds:0,leg:'stay'};return;}
      if(best && best.stay)return;
      var path=pathTo(source,origin,to);
      if(!path || path.length-1>2)return;
      if(!best || path.length<best.path.length)best={key:key,to:to,dest:to,path:path,seconds:travelSeconds(m,me,path.length-1,null),leg:'direct'};
    });
    return best;
  }
  function autoTick(epoch) {
    if(epoch!==automation.epoch || !automation.config || automation.config.profile==='farm')return;
    if(automation.config.profile!=='auto' && !automation.strike && !automation.marchTarget){autoPilot.timer=null;return;}
    hookStrikeDoubleTap();
    autoPilot.timer=setTimeout(function(){autoTick(epoch);},300);
    if(autoPilot.busy)return;
    var m=module_(), me=myRole(), data=mapData();
    if(m && m.enteredMapId)dropStaleTargets(m);
    if(!m || !me || !data || !data.buildings || battlefieldPhase()!=='battle'){autoStatus(pauseReason(m));return;}
    var side=num(m.getSeasonMapMySideId && m.getSeasonMapMySideId()) || num(me.lId);
    autoPilot.busy=true;
    Promise.resolve().then(function(){return autoStep(m,me,data,side,automation.config);})
      .catch(function(error){automationEvent('auto_error',{message:String(error),stack:String(error && error.stack || '')},'ERROR');})
      .finally(function(){autoPilot.busy=false;});
  }
  // 暂停原因：让玩家知道为什么没在动。
  function pauseReason(m) {
    if(!m || !m.enteredMapId)return '等待进入血月战场';
    if(m.isPureWatcher?.())return '观战中，已暂停';
    if(!openSeasonMap())return '血月地图界面未打开，已暂停（回到地图后继续）';
    return '等待血月开战';
  }
  // 目标与强攻只属于设置它们的那一场血月；换了战场就清掉。
  function dropStaleTargets(m) {
    var war=String(m.enteredMapId);
    if(automation.mainTarget && automation.mainTarget.war && automation.mainTarget.war!==war)automation.mainTarget=null;
    if(automation.marchTarget && automation.marchTarget.war && automation.marchTarget.war!==war){
      automation.marchTarget=null;automationEvent('march_target',{target:null,reason:'换了战场'});
    }
    if(automation.strike && automation.strike.war && automation.strike.war!==war){
      automation.strike=null;automationEvent('strike',{target:null,reason:'换了战场'});
    }
    if(autoPilot.war!==war){autoPilot.war=war;autoPilot.rejected={};autoPilot.stormSkip={};autoPilot.rank=[];ownMarches={};autoPilot.noKillSince=0;}
  }
  function currentWar() { var m=module_();return m && m.enteredMapId?String(m.enteredMapId):''; }
  function stopAutoPilot() {
    unhookStrikeDoubleTap();destroyTargetButton();
    if(autoPilot.timer!==null)clearTimeout(autoPilot.timer);
    autoPilot.timer=null;automation.autoTarget=null;
  }

  // ── 强攻：双击鼎设目标；全自动下持续向目标行军，挑战落空且有威胁就撤，撤完再回 ──
  var strikeTap=null, strikeHook=null;
  function targetInfo(t) { return t?{x:t.x,y:t.y}:null; }
  function ensureAutoTick() {
    if(automation.config && autoPilot.timer===null && (automation.config.profile==='auto' || automation.strike || automation.marchTarget))autoTick(automation.epoch);
  }
  // 双击建筑：设为下一个进攻目标（全自动下行军可用时立即前往）；再双击同一建筑取消。
  // 换目标时，原来的强攻随之取消（强攻只能挂在当前目标上）。
  function setTarget(args) {
    args=args || {};
    var before=automation.marchTarget, main=automation.mainTarget;
    if(args.clear || !Number.isFinite(Number(args.x)) || !Number.isFinite(Number(args.y))){
      automation.marchTarget=automation.mainTarget=null;
      if(automation.strike)setStrike({clear:true});
    } else {
      automation.marchTarget={key:Number(args.x)+'_'+Number(args.y),x:Number(args.x),y:Number(args.y),at:latencyNow(),war:currentWar()};
      // 游戏里手动飞一趟只是临时去一下，不改主攻。
      if(!args.manual)automation.mainTarget=automation.marchTarget;
      if(automation.strike && automation.strike.key!==automation.marchTarget.key)setStrike({clear:true});
    }
    if(JSON.stringify([targetInfo(before),targetInfo(main)])!==JSON.stringify([targetInfo(automation.marchTarget),targetInfo(automation.mainTarget)]))
      automationEvent('march_target',{target:targetInfo(automation.marchTarget),main:targetInfo(automation.mainTarget),manual:!!args.manual});
    ensureAutoTick();
    try {refreshTargetButton();} catch(error){traceException('target_button.exception',error);}
    return done({target:targetInfo(mainInfo()),strike:targetInfo(automation.strike)});
  }
  // 强攻：挂在当前目标上（鼎上的「设为强攻」按钮）；直接给坐标时同时设为目标。
  function setStrike(args) {
    args=args || {};
    var before=automation.strike;
    // 玩家亲手取消自动强攻：这个节点 1 分钟内不再自动去。
    if(before && before.auto)endStorm('玩家取消或改了目标',60000);
    if(args.clear || !Number.isFinite(Number(args.x)) || !Number.isFinite(Number(args.y)))automation.strike=null;
    else {
      var key=Number(args.x)+'_'+Number(args.y);
      if(!automation.marchTarget || automation.marchTarget.key!==key)
        automation.marchTarget={key:key,x:Number(args.x),y:Number(args.y),at:latencyNow(),war:currentWar()};
      automation.mainTarget=automation.marchTarget;
      automation.strike={key:key,x:Number(args.x),y:Number(args.y),at:latencyNow(),war:currentWar()};
    }
    autoPilot.strikeArrived=null;
    if(JSON.stringify(before && before.key)!==JSON.stringify(automation.strike && automation.strike.key))
      automationEvent('strike',{target:automation.strike?{x:automation.strike.x,y:automation.strike.y}:null});
    ensureAutoTick();
    return done({target:targetInfo(mainInfo()),strike:targetInfo(automation.strike)});
  }
  // Double tap on the same building (the map opens its op panel on every tap) toggles the next target.
  function hookStrikeDoubleTap() {
    var op=mapOpPanel(), proto=op && Object.getPrototypeOf(op);
    if(!proto || typeof proto.openBuilding!=='function' || proto.openBuilding.__e0e1Strike)return;
    var original=proto.openBuilding;
    var wrapped=function(x,y){
      try {
        var now=latencyNow(), last=strikeTap;strikeTap={x:x,y:y,at:now};
        if(automation.enabled && automation.config && last && last.x===x && last.y===y && now-last.at<450){
          strikeTap=null;
          var same=automation.mainTarget && automation.mainTarget.x===Number(x) && automation.mainTarget.y===Number(y);
          setTarget(same?{clear:true}:{x:x,y:y});
        }
      } catch(error){traceException('strike.exception',error);}
      return original.apply(this,arguments);
    };
    wrapped.__e0e1Strike=true;proto.openBuilding=wrapped;strikeHook={proto:proto,original:original,wrapped:wrapped};
  }
  function unhookStrikeDoubleTap() {
    if(strikeHook && strikeHook.proto.openBuilding===strikeHook.wrapped)strikeHook.proto.openBuilding=strikeHook.original;
    strikeHook=null;strikeTap=null;
  }
  // 目标鼎上的按钮：「设为强攻」/「取消强攻」。只在有目标时出现，挂在建筑名称节点上。
  // 按钮在地图相机上，而地图的触摸层（mapTouch）在优先级更高的界面相机上并铺满全屏，按钮自己收不到触摸；
  // 所以在触摸层的捕获阶段判断有没有点中按钮，点中就拦下，不传给地图。
  var mapTap={node:null,scene:null,armed:false};
  function onTargetButton(event, pad) {
    var node=targetButton.node, scene=mapTap.scene, cc=lib.cc;
    if(!node || node.isValid===false || node.activeInHierarchy===false || !scene || typeof scene._mapScreenToWorld!=='function' || !event || !event.getLocation)return false;
    var at=event.getLocation(), screen=new cc.Vec3(at.x,at.y,0), world=new cc.Vec3(), local=new cc.Vec3();
    scene._mapScreenToWorld(screen,world);world.z=0;
    var box=node.getComponent(cc.UITransform);box.convertToNodeSpaceAR(world,local);
    return Math.abs(local.x)<=BUTTON_W/2+pad && Math.abs(local.y)<=BUTTON_H/2+pad;
  }
  function takeTap(event) { event.propagationStopped=true;event.propagationImmediateStopped=true; }
  function mapTapStart(event) {
    try {
      mapTap.armed=!(event.getAllTouches && event.getAllTouches().length>1) && onTargetButton(event,8);
      if(mapTap.armed)takeTap(event);
    } catch(error){mapTap.armed=false;traceException('target_button.exception',error);}
  }
  function mapTapMove(event) { if(mapTap.armed)takeTap(event); }
  function mapTapEnd(event) {
    if(!mapTap.armed)return;
    mapTap.armed=false;takeTap(event);
    try {if(onTargetButton(event,24))pressTargetButton('鼎上按钮');} catch(error){traceException('target_button.exception',error);}
  }
  function hookMapTap() {
    var scene=currentMarchScene(), node=scene && scene._touchNode, types=lib.cc && lib.cc.Node && lib.cc.Node.EventType;
    if(mapTap.node===node && mapTap.scene===scene)return;
    unhookMapTap();
    if(!node || node.isValid===false || typeof node.on!=='function' || !types || !lib.cc.Vec3)return;
    node.on(types.TOUCH_START,mapTapStart,mapTap,true);node.on(types.TOUCH_MOVE,mapTapMove,mapTap,true);
    node.on(types.TOUCH_END,mapTapEnd,mapTap,true);node.on(types.TOUCH_CANCEL,mapTapEnd,mapTap,true);
    mapTap.node=node;mapTap.scene=scene;
  }
  function unhookMapTap() {
    var node=mapTap.node, types=lib.cc && lib.cc.Node && lib.cc.Node.EventType;
    if(node && node.isValid!==false && types && typeof node.off==='function'){
      try {
        node.off(types.TOUCH_START,mapTapStart,mapTap,true);node.off(types.TOUCH_MOVE,mapTapMove,mapTap,true);
        node.off(types.TOUCH_END,mapTapEnd,mapTap,true);node.off(types.TOUCH_CANCEL,mapTapEnd,mapTap,true);
      } catch(error){/* map teardown may already own the node */}
    }
    mapTap.node=mapTap.scene=null;mapTap.armed=false;
  }
  var BUTTON_W=120, BUTTON_H=42;
  var targetButton={node:null,host:null,text:null,graph:null,striking:null,key:null};
  function destroyTargetButton() {
    unhookMapTap();
    if(targetButton.node && targetButton.node.isValid!==false){
      try {targetButton.node.destroy();} catch(error){/* map teardown may already own the node */}
    }
    targetButton={node:null,host:null,text:null,graph:null,striking:null,key:null};
  }
  function pressTargetButton(from) {
    var t=mainInfo();
    if(from)automationEvent('strike_button',{from:from,target:targetInfo(t),on:!!(t && !(automation.strike && automation.strike.key===t.key))});
    if(!t)return null;
    var result=automation.strike && automation.strike.key===t.key?setStrike({clear:true}):setStrike({x:t.x,y:t.y});
    refreshTargetButton();
    return result;
  }
  function refreshTargetButton() {
    var t=mainInfo(), cc=lib.cc, source=currentMarchScene()?.sourceMap;
    // 刨地模式不执行强攻，不放按钮。
    if(!automation.enabled || !automation.config || automation.config.profile==='farm' || g.__e0e1GameOverlaysEnabled===false || !t || !source || !source.BuildingTileMap || !cc || !cc.Node){
      destroyTargetButton();return;
    }
    var tile=source.BuildingTileMap.get(t.key), top=tile && tile.getTopUI && tile.getTopUI();
    var host=top && (top.buildingNameLabel && top.buildingNameLabel.node || top.node);
    if(!host || host.isValid===false){destroyTargetButton();return;}
    var striking=!!(automation.strike && automation.strike.key===t.key);
    if(targetButton.host!==host || targetButton.key!==t.key || !targetButton.node || targetButton.node.isValid===false){
      destroyTargetButton();
      var node=new cc.Node('e0e1_strike_button');node.layer=host.layer;
      node.addComponent(cc.UITransform).setContentSize(BUTTON_W,BUTTON_H);
      var graph=cc.Graphics?node.addComponent(cc.Graphics):null;
      var textNode=new cc.Node('e0e1_strike_text');textNode.layer=host.layer;
      textNode.addComponent(cc.UITransform).setContentSize(BUTTON_W,BUTTON_H);
      var text=textNode.addComponent(cc.Label);
      text.fontSize=20;text.lineHeight=26;text.color=new cc.Color(255,255,255,255);
      node.addChild(textNode);host.addChild(node);node.setPosition(0,62,0);
      targetButton={node:node,host:host,text:text,graph:graph,striking:null,key:t.key};
    }
    hookMapTap();
    if(targetButton.striking!==striking){
      targetButton.striking=striking;
      targetButton.text.string=striking?'取消强攻':'设为强攻';
      if(targetButton.graph){
        var gph=targetButton.graph;gph.clear();
        gph.fillColor=striking?new cc.Color(150,110,30,235):new cc.Color(166,57,57,235);
        gph.roundRect(-BUTTON_W/2,-BUTTON_H/2,BUTTON_W,BUTTON_H,8);gph.fill();
      }
    }
  }
  // When should I land on the strike node? Now if a beatable enemy is idle there; otherwise just before the
  // earliest beatable farmer's guard battle ends (−100ms) or when a beatable enemy arrives.
  function strikeDesiredArrival(me, data, side, args) {
    var s=automation.strike, b=s && data && data.buildings && data.buildings.get(s.key), m=module_();
    var now=num(lib.clock && lib.clock.serverTime), best=null;
    if(!b)return null;
    each(b.members,function(_,id){
      var role=data.roles.get(id);
      if(!role || num(role.id)===num(me.id) || relationOf(role.lId,side)==='self' || !targetEligible(me,role,args,side))return;
      var at=num(role.state)===1?now:num(role.state)===3?num(m.getTimerByRole && m.getTimerByRole(role,null)?.endTime)-100:0;
      if(at>0 && (best===null || at<best))best=at;
    });
    each(data.moveInfos,function(move,id){
      var role=data.roles.get(id), to=move && move.to;
      if(!to || to.x+'_'+to.y!==s.key || num(role && role.state)!==2 || relationOf(role.lId,side)==='self' || !targetEligible(me,role,args,side))return;
      var at=num(move.arrive);
      if(at>now && (best===null || at<best))best=at;
    });
    return best;
  }
  // >0: hold the speed-up this many ms (speeding at time s lands at s + (arrive−s)/2); −1: do not speed at all.
  // 途中盯着目的地：打不过的人在那里、或会赶在我落地前后到，就先不加速。
  // 飞过来的人显示的到达时间没算加速，见过他加速就按他最快能到的时间算。
  // 剩余还长（>130 秒）时照常加速，不耽误时间；单次行军最多缓 60 秒。指定目标、强攻和手动行军是玩家自己定的，不拦。
  function watchMarch(m, me, data) {
    var cfg=automation.config, move=data && data.moveInfos && data.moveInfos.get(me.id), to=move && move.to;
    if(!cfg || cfg.profile!=='auto' || !cfg.auto || !cfg.auto.avoid || !cfg.speed_up.enabled || automation.strike || num(me.state)!==2 || !to){autoPilot.watch=null;return false;}
    var key=to.x+'_'+to.y, now=num(lib.clock && lib.clock.serverTime);
    if(automation.marchTarget && automation.marchTarget.key===key){autoPilot.watch=null;return false;}
    var w=autoPilot.watch;
    if(!w || w.key!==key || w.sent!==autoPilot.sent)w=autoPilot.watch={key:key,sent:autoPilot.sent,seen:{},since:0,spent:0,by:null};
    var side=num(m && m.getSeasonMapMySideId && m.getSeasonMapMySideId()) || num(me.lId), rate=num(cfg.attack.win_rate)/100 || 0.95;
    var conf=constants() || {}, speed={cd:Math.max(1,num(conf.MarchSpeedUpCD,30)),min:Math.max(1,num(conf.MarchSpeedUpMinTime,10))};
    var remain=num(move.arrive)-now, land=now+hurriedSeconds(remain/1000,speed)*1000, by=null, how='';
    each(data.buildings.get(key)?.members,function(_,id){
      var role=data.roles.get(id);
      if(!by && role && num(role.id)!==num(me.id) && [1,3].includes(num(role.state)) && dingThreat(me,role,side,rate)){by=role;how='在场';}
    });
    each(data.moveInfos,function(other,id){
      var role=data.roles.get(id), dest=other && other.to;
      if(!dest || dest.x+'_'+dest.y!==key || num(role && role.state)!==2 || num(role.id)===num(me.id) || !isMarchVisible(role,id))return;
      var arrive=num(other.arrive), seen=w.seen[id];
      if(!seen)seen=w.seen[id]={arrive:arrive,fast:false};
      if(arrive<seen.arrive-500)seen.fast=true;
      seen.arrive=arrive;
      if(by || arrive<=now || !dingThreat(me,role,side,rate))return;
      if((seen.fast?now+hurriedSeconds((arrive-now)/1000,speed)*1000:arrive)<=land+10000){by=role;how='正飞过去';}
    });
    var hold=!!by && remain<=HOLD_FROM_MS && w.spent+(w.since?now-w.since:0)<HOLD_MAX_MS;
    if(hold!==!!w.since){
      if(!hold)w.spent+=now-w.since;
      w.since=hold?now:0;
      recapSafe(function(){automationEvent('march_hold',{hold:hold,key:key,by:roleBrief(by || w.by,me,side),how:how,remain_ms:Math.round(remain),
        reason:hold?'目的地有打不过的人':by?'已缓满 60 秒':'威胁已离开',held_ms:Math.round(w.spent)});});
      autoStatus(hold?'目的地 '+key.replace('_',',')+' 有强敌 '+(by.name || by.id)+'，先不加速':'继续前往 '+key.replace('_',','));
    }
    w.by=by;
    return hold;
  }
  function strikeSpeedHold(now, lead) {
    var s=automation.strike, me=myRole(), data=mapData(), move=me && data && data.moveInfos && data.moveInfos.get(me.id);
    if(!s || !move || !move.to || move.to.x+'_'+move.to.y!==s.key || !automation.config)return 0;
    var m=module_(), side=num(m && m.getSeasonMapMySideId && m.getSeasonMapMySideId()) || num(me.lId);
    var want=strikeDesiredArrival(me,data,side,automation.config.attack);
    if(!want || want<=now)return 0;
    var arrive=num(move.arrive);
    if(arrive<=want+50)return -1;
    var hold=2*want-arrive-now-num(lead);
    return hold>20?hold:0;
  }
  function nearestSafeOwn(m, me, data, side, args, around) {
    var source=currentMarchScene()?.sourceMap, origin=me.position, best=null, now=num(lib.clock && lib.clock.serverTime);
    if(!source || !origin)return null;
    data.buildings.forEach(function(building,key){
      if(num(building && building.ownerId)!==side || key===origin.x+'_'+origin.y)return;
      var to=nodePos(building,key), path=to && pathTo(source,origin,to);
      if(!path)return;
      var steps=path.length-1, seconds=travelSeconds(m,me,steps,speedPlan());
      if(assessNode(key,building,data,me,side,args,now+seconds*1000).threat)return;
      var near=around?Math.abs(to.x-around.x)+Math.abs(to.y-around.y):0;
      if(!best || near<best.near || near===best.near && steps<best.steps)
        best={key:key,to:to,dest:to,path:path,steps:steps,seconds:seconds,near:near,leg:'direct'};
    });
    return best;
  }
  // Returns true when the strike logic handled this tick.
  async function strikeStep(m, me, data, side, cfg, spot) {
    var s=automation.strike, args=cfg.attack, now=num(lib.clock && lib.clock.serverTime);
    var b=data.buildings.get(s.key), here=me.position && me.position.x+'_'+me.position.y;
    if(!b){autoStatus('强攻目标不存在');return true;}
    var target=assessNode(s.key,b,data,me,side,args,now);
    if(here===s.key){
      if(autoPilot.strikeArrived===null)autoPilot.strikeArrived=latencyNow();
      var waited=latencyNow()-autoPilot.strikeArrived, grace=landingEstimate('challenge',num(args.lead_ms,150)).high*2+200;
      // Threats we have watched react slowly leave more time; never-seen threats count as fast.
      var slowest=Infinity;
      each(b.members,function(_,id){
        var role=data.roles.get(id);
        if(role && num(role.state)===1 && dingThreat(me,role,side,num(args.win_rate)/100 || 0.95)){
          var r=reactionOf(id);slowest=Math.min(slowest,r===null?0:r);
        }
      });
      if(slowest!==Infinity)grace=Math.max(grace,Math.min(3000,slowest-300));
      if(spot.threat && (target.kills===0 || waited>grace)){
        var away=nearestSafeOwn(m,me,data,side,args,s);
        if(away){
          var sent=autoPilot.sent;
          await autoMarch(m,me,Object.assign({},away,{threat:spot.by}),'强攻落空，撤离');autoPilot.strikeArrived=null;
          // 自动强攻连续两次一局都没打上就换别处。
          if(s.auto && autoPilot.sent!==sent){
            s.misses=s.fought?0:s.misses+1;s.fought=false;
            if(s.misses>=STORM_MISSES && automation.strike===s)endStorm('连续 '+s.misses+' 次没打上',60000);
          }
          return true;
        }
        if(s.auto){endStorm('无处可撤',30000);return false;}
        autoStatus('强攻落空且无处可撤');return true;
      }
      autoStatus(target.kills?'强攻：目标鼎可杀 '+target.kills+' 人':'强攻：目标鼎暂无能打过的人，原地待命');
      return true;
    }
    autoPilot.strikeArrived=null;
    if(target.kills===0){
      autoStatus('强攻目标没有能打过的人，附近待命');
      if(spot.threat){var wait=nearestSafeOwn(m,me,data,side,args,s);if(wait)await autoMarch(m,me,Object.assign({},wait,{threat:spot.by}),'强攻待命避险');}
      return true;
    }
    var source=currentMarchScene()?.sourceMap, path=source && me.position && pathTo(source,me.position,{x:s.x,y:s.y}), plan=null;
    if(path)plan={key:s.key,to:{x:s.x,y:s.y},dest:{x:s.x,y:s.y},path:path,seconds:travelSeconds(m,me,path.length-1,speedPlan()),leg:'direct'};
    else {
      var home=nearestSafeOwn(m,me,data,side,args,s);
      if(home)plan=Object.assign({},home,{key:s.key,to:{x:s.x,y:s.y},leg:'home'});
    }
    if(plan){await autoMarch(m,me,plan,s.auto?'自动强攻 '+s.name:'强攻');return true;}
    if(s.auto){endStorm('暂时无法行军',30000);return false;}
    autoStatus('强攻目标暂时无法行军');return true;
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
  // 鼎标注（半自动/全自动）：★强攻 / 主攻 / →目标 / 危险 / 可杀N / 友方刨地，可组合。
  function dingThreat(me, role, side, rate) {
    var rel=relationOf(role && role.lId, side), cfg=relationConfig();
    if(rel==='self' || (rel==='ally' && !(cfg && cfg.ally_threat)))return false;
    return mySurvival(me, role)<rate;
  }
  function dingLabel(key, building, data, me, side, args, now) {
    var rate=num(args.win_rate)/100, kill=0, danger=false, allyDig=false, parts=[];
    each(building.members,function(_,id){
      var role=data.roles.get(id);
      if(!role || num(role.id)===num(me.id) || ![1,3].includes(num(role.state)))return;
      if(dingThreat(me,role,side,rate))danger=true;
      else if(relationAllows(role,side,now) && targetEligible(me,role,args,side))kill++;
      if(relationOf(role.lId,side)==='ally' && relationState.diggers[role.id] && now-relationState.diggers[role.id]<=8000)allyDig=true;
    });
    // Threats already marching here count as danger too.
    each(data.moveInfos,function(move,id){
      var role=data.roles.get(id), to=move && move.to;
      if(!to || to.x+'_'+to.y!==key || num(move.arrive)<=now || num(role && role.state)!==2)return;
      if(isStealth(role) && !(currentMarchScene()?._flyFishManager?._flyFishMap?.has(id)))return;
      if(dingThreat(me,role,side,rate))danger=true;
    });
    var strike=automation.strike && automation.strike.key;
    var march=automation.marchTarget && automation.marchTarget.key || automation.autoTarget && automation.autoTarget.key;
    if(strike===key)parts.push('★强攻');
    else if(automation.mainTarget && automation.mainTarget.key===key)parts.push(march===key?'→主攻':'主攻');
    else if(march===key)parts.push('→目标');
    if(danger)parts.push('危险');
    if(kill)parts.push('可杀'+kill);
    if(allyDig)parts.push('友方刨地');
    return parts.join(' ');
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
    var farming=automation.config?.profile==='farm';
    if(farming && !automation.config.farm.mark){clearDingPower();return;}
    var incoming=farming?incomingByNode(data,side):null;
    var attackArgs=automation.config && automation.config.attack || {};
    var modeled=!farming && num(attackArgs.win_rate)>0;
    if(modeled)observeAllyDiggers(data, side, now);
    var gold=new Map();
    function consider(entry,role,incoming) {
      if (!role || num(role.id)===num(me.id) || num(role.lId)<=0 || num(role.lId)===side) return;
      var power=unflaggedPower(role);
      if (power>entry.power) {entry.power=power;entry.incoming=incoming;}
    }
    source.BuildingTileMap.forEach(function(tile,key) {
      var building=data.buildings.get(key), name=tile?.buildingCfg?.buildingName ?? m.buildingNameMap?.get(key)?.[0];
      if(!building || (farming || modeled?!/鼎$/.test(name):name!=='金鼎'))return;
      var [x,y]=String(key).split('_').map(Number);
      var pos=building.position || {x,y};
      if(farming && (num(building.ownerId)===side || !borderDing(source,pos.x,pos.y,side)))return;
      if (pos && typeof source.isVecVisible==='function' && !source.isVecVisible(pos.x,pos.y)) return;
      var top=tile.getTopUI?.(), host=top?.buildingNameLabel?.node || top?.node;
      if (!host || host.isValid===false || host.activeInHierarchy===false) return;
      var entry={host:host,power:mine,incoming:false};
      gold.set(key,entry);
      if(farming){
        var risk=nodeRisk(data,building,side,mine,incoming.get(key));
        entry.label=risk.danger?'危险':risk.unknown?'未知':'安全';
        return;
      }
      if(modeled){
        entry.label=dingLabel(key,building,data,me,side,attackArgs,now);
        return;
      }
      each(building.members,function(_,id) {
        var role=data.roles.get(id);
        if ([1,3].includes(num(role?.state))) consider(entry,role,false);
      });
    });
    var rendered=scene?._flyFishManager?._flyFishMap;
    if (!farming && !modeled && gold.size && now>0) each(data.moveInfos,function(move,id) {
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
      if (entry && (entry.label || (!modeled && entry.power>mine)) && label.farming===farming && label.node.parent===entry.host && label.node.isValid!==false) return;
      destroyDingLabel(label);
      dingPower.labels.delete(key);
    });
    var cc=lib.cc;
    gold.forEach(function(entry,key) {
      if (!entry.label && (modeled || entry.power<=mine)) return;
      var mark=dingPower.labels.get(key);
      if (!mark) {
        var node=new cc.Node(farming?'e0e1_border_ding':'e0e1_gold_ding_power');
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
        mark={node:node,text:text,farming:farming};
        dingPower.labels.set(key,mark);
      }
      if(entry.label && mark.text.string!==entry.label){
        mark.text.color=/危险/.test(entry.label)?new cc.Color(255,82,82,255):/^★/.test(entry.label)?new cc.Color(255,196,0,255):
          /可杀/.test(entry.label)?new cc.Color(73,237,128,255):/友方刨地/.test(entry.label)?new cc.Color(110,190,255,255):
          entry.label==='安全'?new cc.Color(73,237,128,255):new cc.Color(220,220,220,255);
      }
      var display=entry.label || Math.floor(entry.power/10000)+'万'+(entry.incoming?'在途':'');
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

  // ── 自己当前血量（= 下一场开局血量）与每局记录（只读，不发请求）──
  // 采样随悬浮窗刷新；记录、回放钩子和换鬼仆按钮只在「换鬼仆测试」开启时工作。
  // 游戏规则（season-team-stamina.ts / system-create-character.ts）：
  //   本局上限 = 满耐力上限 × 耐力系数；开局血量 = min(本局上限, 上一局留下的 curHP)。curHP 是绝对值，不是百分比。
  // 满耐力上限只认两种来源：满耐力待命时的 curHP，或玩家自己点开的本场回放。都没有时只有下界，显示为"≤"。
  var HP_SETTLE_MS=1200, HP_MATCH_MS=120000, HP_KEEP=64;
  // 玄冥【霜羽】在释放那一刻判定生命 > 50%。首次天雷约扣双方开局血量之和的 8%，双方血量相近时约为自己的 16%。
  var HP_LINE=0.5, HP_FIRST_THUNDER=0.16;
  var hpWatch={epoch:0,on:false,now:null,key:'',atFull:0,fromReplay:0,seen:0,last:null,fight:null,exit:null,
    pet:null,count:0,fights:[],swapping:false,notice:null,unhook:[],report:null,helper:null,error:null};

  function hpFactor(energy) {
    var conf=constants() || {}, e=num(energy);
    if(!e)return 1; // 游戏对耐力 0 不做衰减
    var weak=num(conf.StaminaWeakness && conf.StaminaWeakness[1],1);
    return 1-Math.min(Math.max((num(conf.InitialStamina,100)-e)*weak/100,0),1);
  }
  function hpFull() {
    if(hpWatch.atFull>0)return {value:hpWatch.atFull,exact:true};
    if(hpWatch.fromReplay>0)return {value:Math.max(hpWatch.fromReplay,hpWatch.seen),exact:true};
    return {value:hpWatch.seen,exact:false};
  }
  // percent 为 null 表示无法预估，原因写在 text 里。
  function hpEstimate(me) {
    var phase=num(me.state), energy=num(me.energy), hp=num(me.curHP);
    var out={hp:hp,energy:energy,percent:null,exact:false,full:0,text:''};
    if(phase===3){out.text='战斗中';return out;}
    if(phase===4){out.text='已阵亡';return out;}
    if(phase!==1 && phase!==2)return null;
    if(hp<=0){
      if(energy>=num((constants() || {}).InitialStamina,100)){out.percent=1;out.exact=true;out.text='100%';}
      else out.text='未知（服务器未下发）';
      return out;
    }
    var full=hpFull(), max=full.value*hpFactor(energy);
    out.full=Math.floor(full.value);
    if(!(max>0)){out.text='未校准';return out;}
    var percent=Math.min(1,hp/max);
    // 只有下界且算出来是满血时没有信息量，不显示一个看似确定的 100%。
    if(!full.exact && percent>=1){out.text='未校准';return out;}
    out.percent=percent;out.exact=full.exact;
    out.text=(full.exact?'':'≤')+Math.floor(percent*1000+1e-6)/10+'%';
    return out;
  }
  function hpPetName(id) {
    var row=id && lib.data && lib.data.PetCfg && lib.data.PetCfg.getById ? lib.data.PetCfg.getById(id) : null;
    return row && row.name || (id?'#'+id:'无');
  }
  function hpEquippedPet() {
    var pet=g.ROLE && g.ROLE.pet, own=pet && pet.bag && pet.bag.get && pet.bag.get(pet.fightId);
    return num(own && own.cfgId);
  }
  function hpTrackPet(me) {
    var id=hpEquippedPet(), old=hpWatch.pet;
    if(!id)return;
    if(!old){hpWatch.pet={id:id,previous:0,revived:true,deaths:num(me.dieNum)};return;}
    if(old.id!==id){
      hpWatch.pet={id:id,previous:old.id,revived:false,deaths:num(me.dieNum)};
      if(hpWatch.on)automationEvent('hp_pet_changed',{from:hpPetName(old.id),to:hpPetName(id),server_time:clockNow(),energy:num(me.energy)});
      return;
    }
    // 阵亡或重新进场期间状态为 4 / 0：之后的对局不能再算"没有复活"。
    if(num(me.state)===4 || num(me.state)===0 || num(me.dieNum)>old.deaths)old.revived=true;
  }
  function hpFinishFight(me, settled) {
    var fight=hpWatch.fight, exit=hpWatch.exit || {};
    hpWatch.fight=null;hpWatch.exit=null;
    if(!fight)return;
    var hp=num(me.curHP), died=fight.died || num(me.state)===4;
    // 胜者留下的血量不会超过这一局的上限，用开局前的耐力换算才是可靠下界。
    if(settled && !died && hp>0)hpWatch.seen=Math.max(hpWatch.seen,hp/hpFactor(fight.energy || 100));
    var next=!died && settled?hpEstimate(me):null;
    var row={n:++hpWatch.count,key:hpWatch.key,server_time:fight.at,other:num(exit.other),robot:exit.isRobot===true,
      me_attack:exit.isMeAtk===true,result:died?'阵亡':exit.isWin===true?'胜':exit.isWin===false?'负':'未知',
      pet:fight.pet,pet_name:hpPetName(fight.pet),pet_previous:fight.previous,pet_previous_name:hpPetName(fight.previous),
      revived_since_change:fight.revived,energy_before:fight.energy,energy_after:num(me.energy),
      hp_before:fight.hp,hp_after:hp,start_text:fight.text,next_text:next?next.text:died?'已阵亡':'未知',
      next_percent:next?next.percent:null,full:Math.floor(hpFull().value),full_exact:hpFull().exact,settled:!!settled};
    hpWatch.fights.push(row);if(hpWatch.fights.length>HP_KEEP)hpWatch.fights.shift();
    if(hpWatch.on)automationEvent('hp_battle',row);
  }
  function hpSample(me) {
    var phase=num(me.state), now=latencyNow(), power=num(me.planPower && me.planPower[0]) || num(me.power);
    var key=num(me.id)+':'+power;
    if(power>0 && key!==hpWatch.key){
      // 换角色或换方案后满血上限不同，旧样本作废。
      hpWatch.key=key;hpWatch.atFull=hpWatch.fromReplay=hpWatch.seen=0;
    }
    hpTrackPet(me);
    if(phase===3){
      var battle=battleKey(module_(),me), next=hpWatch.fight && battle && hpWatch.fight.battle && battle!==hpWatch.fight.battle;
      if(next || hpWatch.fight && hpWatch.fight.ended!==null){
        // 连着被挑战，中间没采到待命：按切换当时的血量当作下一局的开局预估。
        hpFinishFight(me,false);
        hpWatch.last=hpEstimate({state:1,energy:me.energy,curHP:me.curHP});
      }
      if(!hpWatch.fight){
        var last=hpWatch.last || {}, pet=hpWatch.pet || {id:0,previous:0,revived:true};
        hpWatch.fight={at:clockNow(),battle:battle,energy:num(last.energy),hp:num(last.hp),text:last.text || '未知',
          pet:pet.id,previous:pet.previous,revived:pet.revived,ended:null,died:false};
      }
      return;
    }
    if(hpWatch.fight){
      if(phase===4)hpWatch.fight.died=true;
      if(hpWatch.fight.ended===null)hpWatch.fight.ended=now;
      // 胜负通知和血量差量可能晚于状态变化，稍等再记。
      if(now-hpWatch.fight.ended>=HP_SETTLE_MS)hpFinishFight(me,true);
      else return;
    }
    if(phase!==1 && phase!==2)return;
    if(num(me.curHP)>0){
      hpWatch.seen=Math.max(hpWatch.seen,num(me.curHP));
      if(num(me.energy)>=num((constants() || {}).InitialStamina,100))hpWatch.atFull=Math.max(hpWatch.atFull,num(me.curHP));
    }
    hpWatch.last=hpEstimate(me);
  }
  function hpShort(value) {
    return value>=1e8?Math.floor(value/1e6)/100+'亿':value>=1e4?Math.floor(value/1e3)/10+'万':String(Math.floor(value));
  }
  // 悬浮窗里的一行：当前血量百分比 + 绝对值。颜色按玄冥的 50% 线。
  function hpView() {
    var row=hpWatch.now;
    if(!row)return {text:'血量 —',short:'',tone:'none'};
    var p=row.percent, tone=p===null?'none':p<=HP_LINE?'low':p-HP_FIRST_THUNDER<HP_LINE?'near':'ok';
    return {text:'血量 '+row.text+(row.hp>0 && row.shown?'（'+hpShort(row.hp)+'）':''),short:p===null?'':row.text,tone:tone};
  }
  function hpTick() {
    try {
      var me=battlefieldPhase()==='battle'?myRole():null;
      if(!me){hpWatch.last=hpWatch.now=hpWatch.fight=hpWatch.exit=null;return;}
      hpSample(me);hpWatch.now=hpEstimate(me);
      if(hpWatch.now)hpWatch.now.shown=[1,2].includes(num(me.state));
      hpWatch.error=null;
    } catch(error) {
      hpWatch.now=null;
      if(hpWatch.error!==String(error)){hpWatch.error=String(error);traceException('hp.tick.exception',error);}
    }
  }
  // 玩家点开自己的血月回放时，读出这一局实际上场的鬼仆、耐力和开局血量。
  function hpReadReplay(report, id, battle) {
    var self=num(g.ROLE && g.ROLE.id), left=battle && battle.leftTeam, right=battle && battle.rightTeam;
    var mine=left && num(left.roleId)===self?left:right && num(right.roleId)===self?right:null;
    if(!mine || num(battle.type)!==num(lib.defs.EBattleType && lib.defs.EBattleType.season))return;
    var foe=mine===left?right:left, ops=lib.defs.EBattleTeamOpType, fighter=Array.from(mine.team.values()).pop();
    if(!fighter)return;
    var energy=num(mine.options.get(ops.seasonEnergy)), inherited=num(mine.options.get(ops.seasonHp));
    var full=num(hpWatch.helper.getAttributeValue(mine.team,battle.type,lib.data.BattleAttributeKey.HP_V,null));
    var max=Math.floor(full*hpFactor(energy)), start=inherited>0?Math.min(max,inherited):max;
    var at=num(report && report.time);if(at>0 && at<1e11)at*=1000;
    var other=num(foe && foe.roleId), fight=null, gap=HP_MATCH_MS;
    hpWatch.fights.forEach(function(row){
      if(row.robot || row.other!==other)return;
      var distance=at>0?Math.abs(row.server_time-at):0;
      if(distance<=gap){gap=distance;fight=row;}
    });
    if(fight && fight.key===hpWatch.key && full>0)hpWatch.fromReplay=full;
    var pet=num(fighter.pet && fighter.pet.cfgId), verdict='';
    if(fight && fight.pet_previous && fight.pet_previous!==fight.pet && !fight.revived_since_change)
      verdict=pet===fight.pet?'换鬼仆后未复活即生效':pet===fight.pet_previous?'换鬼仆后未复活不生效':'实际鬼仆与新旧都不同';
    automationEvent('hp_replay',{battle_id:String(id),server_time:at,other:other,matched:fight?fight.n:0,
      pet:pet,pet_name:hpPetName(pet),equipped_name:fight?fight.pet_name:'',energy:energy,inherited_hp:inherited,
      start_hp:start,max_hp:max,full_hp:full,start_percent:max>0?Math.floor(start/max*1000)/10:null,
      predicted_text:fight?fight.start_text:'',winner_hp:num(report && report.statistic && report.statistic.get && report.statistic.get(2)),
      won:num(report && report.winRoleId)===self,verdict:verdict});
  }
  function hpWrap(target, name, make) {
    if(!target || typeof target[name]!=='function')return;
    var own=Object.prototype.hasOwnProperty.call(target,name), original=target[name], wrapper=make(original);
    target[name]=wrapper;
    hpWatch.unhook.push(function(){
      if(target[name]!==wrapper)return;
      if(own)target[name]=original;else delete target[name];
    });
  }
  function hpHook(arena) {
    hpWrap(module_(),'replaySeasonBattleReport',function(original){return function(report){
      hpWatch.report=report;return original.apply(this,arguments);
    };});
    hpWrap(arena,'loadReplayData',function(original){return function(entry){
      var result=original.apply(this,arguments), report=hpWatch.report;
      // 先于游戏自己的续体执行：此时属性还没按耐力衰减。失败只记日志，不影响回放。
      Promise.resolve(result).then(function(loaded){
        try{
          var id=entry && entry.id;
          if(loaded)hpReadReplay(report && String(report.battleId)===String(id)?report:null,id,loaded.battleData);
        }catch(error){traceException('hp.replay.exception',error);}
      },function(){});
      return result;
    };});
    var signal=lib.signalMod && lib.signalMod.SeasonMapInnerSignal && lib.signalMod.SeasonMapInnerSignal.mySeasonRoleExitedBattle;
    if(signal && typeof signal.on==='function'){
      var exited=function(info){hpWatch.exit=info || null;};
      signal.on(exited);hpWatch.unhook.push(function(){signal.off(exited);});
    }
  }
  // ── 换鬼仆测试按钮：只在玩家点按钮时执行一次，走鬼仆页的原生「选中 → 出战」，不自动重试 ──
  var XUANMING=412;
  function petSwapTarget() {
    var pet=g.ROLE && g.ROLE.pet, bag=pet && pet.bag, current=bag && bag.get && bag.get(pet.fightId);
    if(!current)return {text:'鬼仆未就绪'};
    if(num(current.cfgId)===XUANMING){
      var back=g.__e0e1PetBack, old=back && back.role===num(g.ROLE.id) && bag.get(back.id);
      return old?{id:old.id,name:hpPetName(old.cfgId),text:'换回'+hpPetName(old.cfgId)}:{text:'已是玄冥'};
    }
    var best=null;
    bag.forEach(function(row){
      if(num(row.cfgId)===XUANMING && (!best || num(row.quality)>num(best.quality) ||
        num(row.quality)===num(best.quality) && num(row.level)>num(best.level)))best=row;
    });
    return best?{id:best.id,name:hpPetName(XUANMING),text:'换玄冥'}:{text:'没有玄冥'};
  }
  function petFormationKey() {
    var f=g.ROLE.pet.formation, rows=[], slots=f && f.plan && f.plan.get && f.plan.get(f.planOnUsed);
    if(slots && slots.forEach)slots.forEach(function(id,slot){rows.push(slot+':'+id);});
    return rows.sort().join(',');
  }
  function tapButton(button) {
    var node=button && button.node, cc=lib.cc;
    if(!node || typeof node.emit!=='function' || node.activeInHierarchy===false || button.interactable===false ||
      button.enabledInHierarchy===false)return false;
    [cc.Node.EventType.TOUCH_START,cc.Node.EventType.TOUCH_END].forEach(function(type){
      var event=cc.EventTouch?new cc.EventTouch([],true,type):{type:type};
      event.target=node;node.emit(type,event);
    });
    return true;
  }
  async function petSwapOnce(target) {
    var cfg=lib.uiConfig.PetUI, manager=g.UIManager.ins, pet=g.ROLE.pet, from=pet.fightId, before=petFormationKey();
    var opened=!manager.findOpen(cfg);
    if(opened)manager.open(cfg);
    try {
      var ready=await uiWait(function(){
        var screen=manager.findOpen(cfg);
        return !!(screen && screen.view && screen.view.list_pet && screen.view.btn_inParty &&
          Array.isArray(screen.petList) && screen.petList.length && screen.curSelectId);
      },8000);
      var ui=manager.findOpen(cfg);
      if(!ready || !ui)return {ok:false,message:'鬼仆页没有打开，未更换'};
      var index=ui.petList.findIndex(function(row){return row.id===target.id;});
      if(index<0)return {ok:false,message:'鬼仆页列表里没有目标，未更换'};
      if(ui.curSelectId!==target.id)ui.view.list_pet.selectedId=index;
      if(!await uiWait(function(){return ui.curSelectId===target.id && ui.view.btn_inParty.node.activeInHierarchy!==false;},3000))
        return {ok:false,message:'没有选中目标鬼仆，未更换'};
      // 打开页面要花时间：点出战前再确认一次没有进入战斗。
      if(![1,2].includes(num((myRole() || {}).state)))return {ok:false,message:'已进入战斗，未更换'};
      if(!tapButton(ui.view.btn_inParty))return {ok:false,message:'出战按钮不可点击，未更换'};
      if(!await uiWait(function(){return g.ROLE.pet.fightId===target.id;},6000))
        return {ok:false,uncertain:true,message:'已点击出战，但没有确认结果，请在鬼仆页核对'};
      if(num((pet.bag.get(target.id) || {}).cfgId)===XUANMING)g.__e0e1PetBack={role:num(g.ROLE.id),id:from};
      return {ok:true,message:'已换成'+target.name+(before===petFormationKey()?'':'，阵位有变化，请核对')};
    } finally {
      var left=opened && manager.findOpen(cfg);
      if(left && typeof left.close==='function')left.close();
    }
  }
  async function swapPet() {
    if(hpWatch.swapping)return done({swapped:false,message:'正在更换'});
    var me=battlefieldPhase()==='battle'?myRole():null, target=petSwapTarget(), result;
    if(!hpWatch.on)result={ok:false,message:'请先开启换鬼仆测试'};
    else if(!me)result={ok:false,message:'不在血月战场'};
    else if(![1,2].includes(num(me.state)))result={ok:false,message:'战斗或阵亡中不能换'};
    else if(!target.id)result={ok:false,message:target.text};
    else {
      hpWatch.swapping=true;hpWatch.notice=null;refreshBloodmoonOverlay();
      try{result=await petSwapOnce(target);}
      catch(error){traceException('pet.swap.exception',error);result={ok:false,uncertain:true,message:'更换出错，请在鬼仆页核对'};}
      finally{hpWatch.swapping=false;}
    }
    hpWatch.notice={text:result.message,until:latencyNow()+4000};
    automationEvent('hp_pet_swap',{ok:result.ok,message:result.message,server_time:clockNow()},result.ok?'INFO':'WARNING');
    refreshBloodmoonOverlay();
    return done({swapped:result.ok,uncertain:!!result.uncertain,message:result.message});
  }
  function hpStop() {
    hpWatch.epoch++;hpWatch.on=false;
    hpWatch.unhook.splice(0).forEach(function(undo){try{undo();}catch(error){traceException('hp.unhook.exception',error);}});
    hpWatch.last=hpWatch.now=hpWatch.fight=hpWatch.exit=hpWatch.report=null;
  }
  async function hpForecast(args) {
    hpStop();
    if(args && args.on===false){refreshBloodmoonOverlay();return done({on:false});}
    var epoch=hpWatch.epoch;
    await libs();await serverNow(true);
    var parts=await Promise.all([chunk('battle-helper.ts'),chunk('module-manager.ts'),chunk('base-module.ts')]);
    if(epoch!==hpWatch.epoch)return done({on:hpWatch.on});
    hpWatch.helper=parts[0].battleHelper;
    hpWatch.on=true;
    hpHook(parts[1].GET_MODULE(parts[2].ModuleLocalType.ARENA));
    refreshBloodmoonOverlay();
    return done({on:true});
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
      hp_forecast: {on:hpWatch.on,text:hpView().text,fights:hpWatch.fights.length,error:hpWatch.error},
      routes_enabled: !!revealHelper && revealHelper.shouldHideStealthMarch === revealHideMarch,
      rendered_marches: marchScene && marchScene._flyFishManager && marchScene._flyFishManager._flyFishMap
        ? marchScene._flyFishManager._flyFishMap.size : 0,
      mark_error: state.markError, script_version: VERSION
    });
  }

  function stop() {
    automation.enabled=false;
    stopAutomation('用户停用或会话关闭');unbindRecap();
    unhookTimingMap();
    removeBloodmoonOverlay();
    state.attackWave++;state.attackScope='';state.lastAttackRejection=null;
    hpStop();
    ++marksEpoch;
    if (state.markTimer) { clearInterval(state.markTimer); state.markTimer = null; }
    clearMarks();
    disableMarchReveal();
    return done({ stopped: true });
  }

  function reset() {
    if (state.pending || state.outstanding) return bad('仍有操作或请求在途，不能复位', 'uncertain');
    farmState.leaving=farmState.target=null;
    if(automation.config?.farm.enabled || automation.config?.farm.escape)wakeFarm(automation.epoch);
    state.uncertain = false; state.speedTimes = 0; state.marchKey = ''; state.battles = 0; state.finalSpeedAttempted = false;
    state.attackWave++;state.attackScope='';state.lastBattleIdentity='';
    state.countedBattleKeys={};state.lastAttackRejection=null;
    automation.speedStopped='';automation.lastAttack=-Infinity;
    detachBattleObserver();
    return done({ reset: true });
  }

  g.e0e1Season = { ready: true, version: VERSION, detachBattleObserver: detachBattleObserver, pendingState: function(){return {pending:state.pending,uncertain:state.uncertain,outstanding:state.outstanding};} };
  var methods = { flags: flags, voiceSnapshot:voiceSnapshot, voiceRoster:voiceRoster,
    march: march, speedUp: speedUp, candidates: candidates,
    automationConfigure:automationConfigure, automationEvents:automationEvents, winCheck:winCheck, strike:setStrike, target:setTarget, pressTargetButton:function(){return pressTargetButton();},
    overlayControl:overlayControl, emergencyRetreat:emergencyRetreat,
    attack: attack, marks: marks, hpForecast: hpForecast, swapPet: swapPet, diagnose: diagnose, stop: stop, reset: reset };
  Object.keys(methods).forEach(function (name) { g.e0e1Season[name] = exportCall(name, methods[name]); });
  log('血月战场脚本已就绪：战旗探测/加速/挑战/隐匿状态标注');
})();
