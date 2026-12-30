// Evaluated inside the game's module factory. All I/O uses the platform filesystem.
(function (g) {
  'use strict';
  const token = __BRIDGE_TOKEN__;
  const build = __BRIDGE_BUILD__;
  const staticScripts = __BRIDGE_STATIC_SCRIPTS__;
  if (g.__e0e1DouyinBridge) return;
  const fs = g.tt.getFileSystemManager();
  const prefix = g.tt.env.USER_DATA_PATH + '/e0e1-plugin-';
  const runtime = Date.now().toString(36) + '-' + Math.random().toString(36).slice(2);
  let lastSequence = 0;
  let busy = false, stopped = false, lastError = '';
  let lastAutomationAt = 0;
  let readingCommand=false,disposed=false;
  // Main-thread stalls: a 500ms pulse that fires much later means the game thread was blocked
  // (for example by a batch simulation), so commands and receipts could not be handled meanwhile.
  const stall = {count:0, last:0, max:0, maxAt:0, io_max:0};
  let lastPulse = Date.now(), lastTick = Date.now();
  // Every command arrives in its own file. Polling a name that does not exist yet holds no handle,
  // so the manager's rename can never collide with our own read of it.
  function readCommand(){
    const name='command-'+runtime+'-'+(lastSequence+1);
    if(typeof fs.readFile!=='function' || typeof setTimeout!=='function')return read(name);
    return new Promise(resolve=>{
      let done=false;
      const finish=value=>{
        if(done)return;
        done=true;clearTimeout(timeout);resolve(value);
      };
      const timeout=setTimeout(()=>finish(null),1000);
      try{
        fs.readFile({filePath:prefix+name+'.json',encoding:'utf8',
          success(result){
            if(done)return;
            try{finish(JSON.parse(result.data));}catch(_){finish(null);}
          },fail(){finish(null);}});
      }catch(_){finish(read(name));}
    });
  }
  // Longest single synchronous file call: tells a blocked host filesystem from a suspended page.
  function timed(call) {
    const started = Date.now();
    try { return call(); }
    finally { stall.io_max = Math.max(stall.io_max, Date.now() - started); }
  }
  function read(name) {
    try { return JSON.parse(timed(()=>fs.readFileSync(prefix + name + '.json', 'utf8'))); }
    catch (_) { return null; }
  }
  function write(name, value) {
    timed(()=>writeData(name, JSON.stringify(value)));
  }
  function writeData(name, data) {
    // Readers retry partial JSON. Use only the filesystem write API already
    // verified in the live game, without assuming overwrite semantics of rename.
    try { fs.writeFileSync(prefix + name + '.json', data, 'utf8'); }
    catch(e) {
      if (!String(e).includes('size limit exceeded') || stressFilling) throw e;
      if (releaseReserve()) {
        try { fs.writeFileSync(prefix + name + '.json', data, 'utf8'); return; }
        catch(retry) { if (!String(retry).includes('size limit exceeded')) throw retry; }
      }
      if (!reclaimStorage()) throw e;
      fs.writeFileSync(prefix + name + '.json', data, 'utf8');
    }
  }
  let storageCC = null, reclaiming = false, stressFilling = false;
  const storageCleanup = {files:0, bytes:0, last:[], error:''};
  const reservePath = prefix + 'reserve-' + runtime + '.bin';
  const storageReserve = {checked:false, bytes:0, target_bytes:32768, released:0, error:''};
  let reserveRetryAt = 0;
  function releaseReserve() {
    if(!storageReserve.bytes)return false;
    try {
      fs.unlinkSync(reservePath);storageReserve.bytes=0;storageReserve.released++;
      reserveRetryAt=Date.now()+30000;return true;
    }catch(e){storageReserve.error=errorText(e);return false;}
  }
  function allocateReserve(cleanup) {
    if(storageReserve.bytes || stopped)return;
    reserveRetryAt=Date.now()+30000;
    const data=(runtime+'|').padEnd(storageReserve.target_bytes,'r');
    try {
      try{fs.writeFileSync(reservePath,data,'utf8');}
      catch(e){
        if(!cleanup || !String(e).includes('size limit exceeded') || !reclaimStorage())throw e;
        fs.writeFileSync(reservePath,data,'utf8');
      }
      storageReserve.bytes=storageReserve.target_bytes;storageReserve.error='';
    }catch(e){storageReserve.error=errorText(e);}
  }
  async function checkStorage() {
    if(storageReserve.checked)return;
    try {
      storageCC=await g.System.import('cc');
      // A successful real allocation is the capacity check; no assumed quota.
      // Reclaim only our old reserve files left after abnormal termination.
      for(const name of fs.readdirSync(g.tt.env.USER_DATA_PATH)) {
        if(/^e0e1-plugin-reserve-[a-z0-9-]+\.bin$/.test(name))
          fs.unlinkSync(g.tt.env.USER_DATA_PATH+'/'+name);
      }
      storageReserve.checked=true;
      allocateReserve(true);
    }catch(e){storageReserve.error=errorText(e);}
  }
  function fileSize(path) {
    const result = fs.statSync(path);
    const stat = result.stats || result;
    return stat.isFile() ? stat.size : 0;
  }
  function reclaimStorage() {
    const manager = storageCC && storageCC.assetManager && storageCC.assetManager.cacheManager;
    if (reclaiming || !manager || !manager.cachedFiles || typeof manager.removeCache !== 'function') return false;
    reclaiming = true;
    let freed = 0;
    try {
      const root = g.tt.env.USER_DATA_PATH + '/gamecaches/';
      const indexed = new Set(), videos = [];
      manager.cachedFiles.forEach((entry,key)=>{
        if (!entry || typeof entry.url !== 'string') return;
        indexed.add(entry.url);
        if (/^https?:\/\//.test(key) && entry.url.startsWith(root) && !entry.url.includes('/../') &&
            /\.(mp4|webm|mov|avi|m4v)(?:[?#]|$)/i.test(entry.url))
          videos.push({key,path:entry.url,last:Number(entry.lastTime)||0});
      });
      videos.sort((a,b)=>a.last-b.last);
      // Delete bytes before the index rewrite: a completely full directory may
      // reject the index write itself. removeCache then updates the live index.
      for (const item of videos) {
        try {
          const size = fileSize(item.path); if (!size) continue;
          fs.unlinkSync(item.path); freed += size;
          storageCleanup.files++; storageCleanup.bytes += size;
          storageCleanup.last = [item.path];
          manager.removeCache(item.key);
          if (freed >= 32768) break;
        } catch(e) {storageCleanup.error=errorText(e);}
      }
      // Only unindexed regular files are eligible after videos, never the index,
      // configuration, or files still being written by the download queue.
      if (freed < 32768 && !Object.keys(manager.cacheQueue || {}).length) {
        const walk=(dir,depth)=>{
          if(depth>8 || freed>=32768)return;
          for(const name of fs.readdirSync(dir)) {
            if(typeof name!=='string'||name.includes('/')||name.includes('\\')||name==='.'||name==='..')continue;
            const path=dir+'/'+name;
            try {
              const result=fs.statSync(path), stat=result.stats||result;
              if(stat.isDirectory())walk(path,depth+1);
              else if(stat.isFile() && name!=='cacheList.json' && !indexed.has(path) &&
                      Date.now() - stat.lastModifiedTime > 60000) {
                fs.unlinkSync(path);freed+=stat.size;
                storageCleanup.files++;storageCleanup.bytes+=stat.size;storageCleanup.last=[path];
              }
            }catch(e){storageCleanup.error=errorText(e);}
            if(freed>=32768)break;
          }
        };
        walk(root.slice(0,-1),0);
      }
    } catch(e) {storageCleanup.error=errorText(e);}
    finally {reclaiming=false;}
    return freed>0;
  }
  // Only one bounded response file exists; acknowledgement releases it via the
  // platform API so its quota accounting stays consistent.
  let transfer = null;
  function clearResponse() {
    try { fs.unlinkSync(prefix + 'response.json'); } catch (_) {}
  }
  function sendPart() {
    const t = transfer;
    if (!t) return;
    let end = Math.min(t.offset + t.size, t.text.length);
    if (end < t.text.length && /[\uD800-\uDBFF]/.test(t.text[end - 1])) end--;
    const part = {token, runtime, id:t.id, chunked:true, index:t.index,
      final:end === t.text.length, data:t.text.slice(t.offset,end)};
    clearResponse();
    try { write('response', part); }
    catch (e) {
      if (String(e).includes('size limit exceeded') && t.size > 1024) {
        t.size = Math.max(1024, Math.floor(t.size / 2));
        return sendPart();
      }
      throw e;
    }
    t.end = end; t.at = Date.now();
  }
  function acknowledgeResponse() {
    const ack = read('response-ack');
    if (!ack || ack.token !== token || ack.runtime !== runtime) return;
    if (transfer && ack.id === transfer.id && ack.index === transfer.index) {
      if (transfer.end === transfer.text.length) { transfer = null; clearResponse(); }
      else { transfer.offset = transfer.end; transfer.index++; sendPart(); }
    } else if (!transfer) {
      const reply = read('response');
      if (reply && reply.id === ack.id && reply.runtime === runtime && reply.token === token) clearResponse();
    }
  }
  function publishResponse(response) {
    const text = JSON.stringify(response);
    clearResponse();
    if (text.length <= 16384) {
      try { write('response',response); return; }
      catch(e) { if (!String(e).includes('size limit exceeded')) throw e; }
    }
    transfer = {id:response.id, text, offset:0, index:0, size:65536, at:Date.now()};
    sendPart();
  }
  function errorText(e) { return String(e && (e.stack || e.message) || e).slice(0, 4000); }
  // Explicit, one-shot filesystem capability probe. Never changes transport.
  let storageProbe = null;
  const probeRequest = read('storage-probe-request');
  if (probeRequest && probeRequest.token === token && probeRequest.id &&
      Number.isFinite(probeRequest.at) && Date.now() - probeRequest.at >= 0 && Date.now() - probeRequest.at < 3600000) {
    const previous = read('storage-probe-result');
    if (!previous || previous.id !== probeRequest.id) {
      const path = 'ttfile://temp/e0e1-probe-' + runtime + '.txt';
      const content = 'e0e1 temporary storage probe';
      storageProbe = {id:probeRequest.id, runtime, path, write:false, read:false, removed:false};
      let created = false;
      try {
        fs.writeFileSync(path, content, 'utf8'); created = true; storageProbe.write = true;
        storageProbe.read = fs.readFileSync(path, 'utf8') === content;
      } catch(e) { storageProbe.error = errorText(e); }
      finally {
        if (created) {
          try { fs.unlinkSync(path); storageProbe.removed = true; }
          catch(e) { storageProbe.cleanup_error = errorText(e); }
        }
      }
      try { write('storage-probe-result', storageProbe); } catch(e) { storageProbe.result_error = errorText(e); }
    }
  }
  // Douyin-only background protection. A fresh manager lease is required;
  // no synthetic input, network flags, automatic login or business-command replay.
  const keepAlive = {active:false, background:false, resumes:0, error:''};
  let cocos = null, loadingCocos = false, nextCocosTry = 0, resumedInBackground = false;
  let keepScreenRequested = false, nativeKeepScreen = null;
  const screenOriginal = g.tt.setKeepScreenOn;
  let screenWrapper = null;
  if (typeof screenOriginal === 'function') {
    screenWrapper = function(options) {
      if (options && typeof options.keepScreenOn === 'boolean') nativeKeepScreen = options.keepScreenOn;
      return screenOriginal.apply(this, arguments);
    };
    try { g.tt.setKeepScreenOn = screenWrapper; } catch (_) { screenWrapper = null; }
  }
  function releaseKeepAlive() {
    if (resumedInBackground && keepAlive.background && cocos) {
      try { cocos.director.pause(); cocos.game.pause(); } catch (e) {keepAlive.error = errorText(e);}
    }
    resumedInBackground = false;
    if (keepScreenRequested && typeof nativeKeepScreen === 'boolean') {
      try {screenOriginal.call(g.tt,{keepScreenOn:nativeKeepScreen,fail:e=>{keepAlive.error=errorText(e);}});} catch(e){keepAlive.error=errorText(e);}
    }
    keepScreenRequested = false;keepAlive.active = false;
  }
  function maintainKeepAlive() {
    const lease = read('lease'), resident = g.__e0e1PluginRuntime;
    const age = lease ? Date.now() - lease.at : Infinity;
    const active = !stopped && lease && lease.token === token && lease.runtime === runtime && resident &&
      lease.resident === resident.id && age >= 0 && age < 15000;
    if (!active) {if (keepAlive.active) releaseKeepAlive();return;}
    keepAlive.active = true;
    if (!keepScreenRequested && typeof screenOriginal === 'function') {
      keepScreenRequested = true;
      try {screenOriginal.call(g.tt,{keepScreenOn:true,fail:e=>{keepAlive.error=errorText(e);}});} catch(e){keepAlive.error=errorText(e);}
    }
    if (!cocos && !loadingCocos && g.System && typeof g.System.import === 'function' && Date.now() >= nextCocosTry) {
      loadingCocos = true;nextCocosTry = Date.now() + 30000;
      Promise.resolve().then(()=>g.System.import('cc')).then(value=>{cocos=value;storageCC=value;},e=>{keepAlive.error=errorText(e);}).finally(()=>{loadingCocos=false;});
    }
    if (keepAlive.background && cocos) {
      try {
        let resumed = false;
        if (cocos.game && typeof cocos.game.isPaused === 'function' && cocos.game.isPaused()) {cocos.game.resume();resumed=true;}
        if (cocos.director && typeof cocos.director.isPaused === 'function' && cocos.director.isPaused()) {cocos.director.resume();resumed=true;}
        if(resumed){resumedInBackground=true;keepAlive.resumes++;}
      } catch(e) {keepAlive.error=errorText(e);}
    }
  }
  // A hidden window gets no animation frames and its page timers are limited to one run per second,
  // later per minute. The Cocos main loop, asset loading and every wait inside our own features stop,
  // so a kept connection alone leaves the game online but idle. While native frames are stopped and
  // the manager lease is fresh, run the callbacks the game already queued from our clock.
  // Nothing is invented: each queued callback runs once, and native scheduling resumes by itself.
  const LOOP_MS = 50;
  const loop = {hooked:false, driving:false, native_frames:0, driven_frames:0, driven_timers:0, last_driven_at:0, frame_max_ms:0, error:''};
  const loopFrames = new Map(), loopTimers = new Map(), loopHooks = [];
  let nativeFrameAt = Date.now(), driveStart = 0, driveEnd = 0, setClockRate = null;
  function loopCall(callback, args) {
    try {callback.apply(g, args);}
    catch (e) {loop.error = errorText(e);try {g.console.error('[plugin.loop]', e);} catch (_) {}}
  }
  function setDriving(value) {
    if (loop.driving === value) return;
    loop.driving = value;
    try {if (setClockRate) setClockRate(value ? LOOP_MS : 500);} catch (e) {loop.error = errorText(e);}
  }
  function hookLoop() {
    const native = {};
    for (const name of ['requestAnimationFrame','cancelAnimationFrame','setTimeout','clearTimeout','setInterval','clearInterval']) {
      if (typeof g[name] !== 'function') {
        if (name.endsWith('AnimationFrame')) loop.error = '页面没有画面回调接口';
        else return;
      }
      native[name] = g[name];
    }
    const replace = (name, wrapper)=>{
      if (typeof native[name] !== 'function') return;
      try {g[name] = wrapper;} catch (_) {}
      if (g[name] === wrapper) loopHooks.push({name, wrapper, original:native[name]});
      else loop.error = '无法接管 ' + name;
    };
    replace('requestAnimationFrame', function(callback) {
      const entry = {callback, done:false};
      let id;
      id = native.requestAnimationFrame.call(g, function() {
        if (entry.done) return;
        entry.done = true;loopFrames.delete(id);
        nativeFrameAt = Date.now();loop.native_frames++;setDriving(false);
        return callback.apply(this, arguments);
      });
      entry.cancel = ()=>{if (typeof native.cancelAnimationFrame === 'function') native.cancelAnimationFrame.call(g, id);};
      if (!entry.done) loopFrames.set(id, entry);
      return id;
    });
    replace('cancelAnimationFrame', function(id) {
      const entry = loopFrames.get(id);
      if (entry) {entry.done = true;loopFrames.delete(id);}
      return native.cancelAnimationFrame.call(g, id);
    });
    const schedule = (name, repeat)=>function(callback, delay, ...args) {
      if (typeof callback !== 'function') return native[name].apply(g, arguments);
      const ms = Math.max(0, Number(delay) || 0), entry = {callback, args, ms, repeat, done:false, due:Date.now() + ms};
      let id;
      id = native[name].call(g, function() {
        if (entry.done) return;
        // This run was already made by our clock.
        if (repeat && loop.driving && Date.now() < entry.due) return;
        if (repeat) entry.due = Date.now() + ms;
        else {entry.done = true;loopTimers.delete(id);}
        return callback.apply(this, args);
      }, delay);
      entry.cancel = ()=>native.clearTimeout.call(g, id);
      if (!entry.done) loopTimers.set(id, entry);
      return id;
    };
    replace('setTimeout', schedule('setTimeout', false));
    replace('setInterval', schedule('setInterval', true));
    for (const name of ['clearTimeout','clearInterval']) replace(name, function(id) {
      const entry = loopTimers.get(id);
      if (entry) {entry.done = true;loopTimers.delete(id);}
      return native[name].call(g, id);
    });
    loop.hooked = loopHooks.some(hook=>hook.name === 'requestAnimationFrame');
  }
  function releaseLoop() {
    setDriving(false);
    for (const {name, wrapper, original} of loopHooks.splice(0)) if (g[name] === wrapper) g[name] = original;
  }
  function driveLoop() {
    const now = Date.now();
    // Callbacks the game queued through another reference are not visible here; then only the
    // engine's own tick can be run, once the network client shows that frames really stopped.
    const pacer = !loop.native_frames && !loopFrames.size && network.frames_stopped && cocos && cocos.game &&
      cocos.game._pacer && typeof cocos.game._pacer._onTick === 'function' &&
      !(typeof cocos.game.isPaused === 'function' && cocos.game.isPaused()) ? cocos.game._pacer : null;
    if (disposed || stopped || !keepAlive.active || now - nativeFrameAt < 1000 || !loopFrames.size && !pacer) {
      setDriving(false);return;
    }
    setDriving(true);
    // Leave room for other work when a frame took longer than the clock interval.
    if (now - driveEnd < LOOP_MS / 2) return;
    driveStart = now;
    const due = [...loopTimers].filter(item=>item[1].due <= now).sort((a,b)=>a[1].due - b[1].due);
    for (const [id, entry] of due) {
      if (entry.done) continue;
      if (entry.repeat) entry.due = now + entry.ms;
      else {entry.done = true;loopTimers.delete(id);entry.cancel();}
      loop.driven_timers++;loopCall(entry.callback, entry.args);
    }
    const stamp = typeof performance === 'object' && performance ? performance.now() : now;
    for (const [id, entry] of [...loopFrames]) {
      if (entry.done) continue;
      entry.done = true;loopFrames.delete(id);entry.cancel();
      loopCall(entry.callback, [stamp]);
    }
    if (pacer) loopCall(()=>pacer._onTick(), []);
    loop.driven_frames++;loop.last_driven_at = driveEnd = Date.now();
    loop.frame_max_ms = Math.max(loop.frame_max_ms, driveEnd - driveStart);
  }
  // The game's WebSocket client (heartbeat, timeout and its own session recovery) advances only
  // from requestAnimationFrame, which stops for a hidden window. While frames are stopped and the
  // manager lease is fresh, run the same update step from our timer. client.update() is never
  // called: it would queue an extra animation-frame loop on every call.
  // No packet is forged, no dialog is confirmed and no login is started here.
  const NET_STATES = ['idle','connecting','running','reconnecting','error'], NET_RUNNING = 2, NET_ERROR = 4;
  const network = {state:'', frame_gap_ms:0, frames_stopped:false, check_gap_max_ms:0,
    pushes:0, last_push_at:0, push_error:'', error:'', clock:'timer', clock_ticks:0, clock_gap_max_ms:0, clock_lag_max_ms:0, clock_error:'', seq:0, events:[]};
  const netClients = new Map();
  let netCore = null, loadingNet = false, nextNetTry = 0, lastNetCheck = 0;
  // Connection URLs carry the role token, so never let addresses or long opaque strings through.
  function netText(value) {
    const text = value && typeof value === 'object' ? value.message || value.errMsg || value.error || value.reason || '' : value;
    return String(text == null ? '' : text).replace(/\b(?:wss?|https?):\/\/\S+/gi,'[url]')
      .replace(/[A-Za-z0-9+/_=%-]{32,}/g,'[...]').slice(0,200);
  }
  function netEvent(type, detail) {
    // The PC host does not report a minimized game through onHide; stopped frames mean the same.
    network.events.push({seq:++network.seq, at:Date.now(), type, background:keepAlive.background || network.frames_stopped,
      frame_gap_ms:network.frame_gap_ms, ...detail});
    if (network.events.length > 8) network.events.shift();
  }
  function watchSocket(client, seen) {
    const socket = client._ws;
    if (!socket) return;
    for (const name of ['onclose','onerror']) {
      const original = socket[name];
      if (typeof original !== 'function' || original.e0e1Original) continue;
      const wrapped = function(event) {
        try {
          if (client._ws === socket && (!seen.raw || name === 'onclose'))
            seen.raw = {cause:name === 'onclose' ? 'socket_close' : 'socket_error', lost_at:Date.now(),
              code:event && Number.isFinite(event.code) ? event.code : null, reason:netText(event)};
        } catch (_) {}
        return original.apply(this, arguments);
      };
      wrapped.e0e1Original = original;
      socket[name] = wrapped;
      seen.hooks = seen.hooks.filter(hook=>hook.socket === socket && hook.name !== name);
      seen.hooks.push({socket,name,wrapped,original});
    }
  }
  function releaseClient(client, seen) {
    for (const hook of seen.hooks) {
      try {if (hook.socket[hook.name] === hook.wrapped) hook.socket[hook.name] = hook.original;} catch (_) {}
    }
    if (seen.onClosed) {try {client.off(seen.closedEvent, seen.onClosed, seen);} catch (_) {}}
    netClients.delete(client);
  }
  function releaseNetwork() {
    for (const [client, seen] of [...netClients]) releaseClient(client, seen);
    network.frames_stopped = false;lastNetCheck = 0;
  }
  function observeClient(client, link, now) {
    let seen = netClients.get(client);
    if (!seen) {
      seen = {state:-1, connId:0, frameAt:client._frameTimer._last, pushedAt:0, raw:null, closed:false, hooks:[], onClosed:null};
      netClients.set(client, seen);
    }
    if (!seen.onClosed && netCore && netCore.EVENT_CLOSED !== undefined && typeof client.on === 'function') {
      seen.closedEvent = netCore.EVENT_CLOSED;
      seen.onClosed = function(event) {
        const reason = event && event.data;
        seen.closed = true;
        netEvent('closed', {link, code:reason && Number.isFinite(reason.code) ? reason.code : null, reason:netText(reason)});
      };
      client.on(seen.closedEvent, seen.onClosed, seen);
    }
    const last = client._frameTimer._last;
    // A frame run by driveLoop is ours, not a sign that the window is drawing again.
    if (last !== seen.frameAt && last >= driveStart && last <= driveEnd && driveEnd > nativeFrameAt) seen.pushedAt = last;
    if (last !== seen.pushedAt && last !== seen.frameAt) {
      const gap = last - seen.frameAt;
      seen.frameAt = last;
      if (link === 'main' && network.frames_stopped) {
        network.frames_stopped = false;network.frame_gap_ms = gap;
        netEvent('frames_resumed', {link});
      }
    }
    if (link === 'main') {
      network.frame_gap_ms = Math.max(0, now - seen.frameAt);
      if (network.frame_gap_ms >= 2000 && !network.frames_stopped) {
        network.frames_stopped = true;netEvent('frames_stopped', {link});
      }
    }
    watchSocket(client, seen);
    // changeStateNextFrame leaves the old state in place, so only curState counts as a transition.
    const state = client._sm.curState, param = client._connParam || {}, connId = param.connId;
    if (state !== seen.state || connId !== seen.connId) {
      if (seen.state === NET_RUNNING && !seen.closed) {
        const timedOut = client._frameTimer.now > client._connectionTimeout;
        netEvent('disconnected', {link, ...(seen.raw || {cause:timedOut ? 'heartbeat_timeout' : 'unknown', code:null, reason:''})});
      }
      if (state === NET_RUNNING) {
        seen.raw = null;seen.closed = false;
        netEvent('connected', {link, restored:param.isRestore === 1});
      } else if (state === NET_ERROR && !seen.closed) {
        seen.closed = true;netEvent('closed', {link, code:null, reason:''});
      }
      seen.state = state;seen.connId = connId;
    }
    if (link === 'main') network.state = NET_STATES[state] || '';
    if (keepAlive.active && now - last >= 900) {
      try {
        client._frameTimer.update();client._sm.update();
        network.pushes++;network.last_push_at = now;network.push_error = '';
      } catch (e) {network.push_error = netText(e);}
      seen.pushedAt = client._frameTimer._last;
    }
  }
  function maintainNetwork() {
    if (stopped) {if (netClients.size) releaseNetwork();return;}
    const now = Date.now();
    if (lastNetCheck) network.check_gap_max_ms = Math.max(network.check_gap_max_ms, now - lastNetCheck);
    lastNetCheck = now;
    // The module registry is filled by the game subpackage; do not import before it is running.
    if (!netCore && !loadingNet && now >= nextNetTry && g.UIManager && g.ROLE && g.System && typeof g.System.import === 'function') {
      loadingNet = true;nextNetTry = now + 30000;
      Promise.resolve().then(()=>g.System.import('chunks:///_virtual/o4e-core.mjs')).then(value=>{
        if (value && value.WebSocketDelegate) {netCore = value;network.error = '';} else network.error = '未找到游戏网络模块';
      }).catch(e=>{network.error = netText(e);}).finally(()=>{loadingNet = false;});
    }
    if (!netCore) return;
    try {
      const usable = client=>!!(client && !client._destroyed && client._sm && typeof client._sm.update === 'function' &&
        client._frameTimer && typeof client._frameTimer.update === 'function');
      const delegate = netCore.WebSocketDelegate.current, main = delegate && delegate.socket, links = new Map();
      if (usable(main)) links.set(main, 'main');
      // The latest client is the separate Blood Moon battle connection when one is open.
      if (usable(g.ws) && g.ws !== main) links.set(g.ws, 'battle');
      for (const [client, seen] of [...netClients]) if (!links.has(client)) releaseClient(client, seen);
      if (!links.has(main)) network.state = '';
      for (const [client, link] of links) observeClient(client, link, now);
    } catch (e) {network.error = netText(e);}
  }
  // A window hidden for about a minute gets its page timers limited to one run per minute, which is
  // slower than the game's 10s timeout. Worker timers are exempt, and so are audio-thread events.
  // The clock only runs our own pulse and command poll when the page timers are late.
  let clockStartedAt = 0, clockWaits = 0, clockSentAt = 0, stopClock = null, audioTried = false;
  function clockTick(kind, sentAt) {
    if (disposed) return;
    // Sent late: the whole process was suspended. Sent on time but received late: the page was blocked.
    if (sentAt) {
      if (clockSentAt) network.clock_gap_max_ms = Math.max(network.clock_gap_max_ms, sentAt - clockSentAt);
      network.clock_lag_max_ms = Math.max(network.clock_lag_max_ms, Date.now() - sentAt);
      clockSentAt = sentAt;
    }
    network.clock = kind;network.clock_ticks++;
    const now = Date.now();
    if (now - lastPulse >= 400) runPulse();
    if (now - lastTick >= 400) runTick();
    driveLoop();
  }
  function startWorkerClock() {
    clockStartedAt = Date.now();
    try {
      const WorkerClass = typeof Worker === 'function' ? Worker : g.Worker, BlobClass = typeof Blob === 'function' ? Blob : g.Blob;
      const urls = typeof URL === 'function' && URL.createObjectURL ? URL : g.URL;
      if (typeof WorkerClass !== 'function' || typeof BlobClass !== 'function' || !urls || !urls.createObjectURL) throw Error('Worker 不可用');
      const address = urls.createObjectURL(new BlobClass(['function f(){postMessage(Date.now());}let t=setInterval(f,500);onmessage=function(e){clearInterval(t);t=setInterval(f,e.data);};'], {type:'text/javascript'}));
      const worker = new WorkerClass(address);
      let ticking = false;
      stopClock = ()=>{worker.onmessage = worker.onerror = null;worker.terminate();setClockRate = null;if (!ticking) urls.revokeObjectURL(address);};
      setClockRate = ms=>worker.postMessage(ms);
      worker.onmessage = event=>{if (!ticking) {ticking = true;urls.revokeObjectURL(address);}clockTick('worker', event && event.data);};
      worker.onerror = event=>{startAudioClock('Worker 启动失败 ' + netText(event));};
    } catch (e) {startAudioClock(netText(e));}
  }
  function startAudioClock(reason) {
    if (audioTried || disposed) return;
    audioTried = true;network.clock_error = netText(reason);
    if (stopClock) {try {stopClock();} catch (_) {}stopClock = null;}
    try {
      const AudioClass = typeof AudioContext === 'function' ? AudioContext : g.AudioContext;
      const audio = typeof g.tt.createWebAudioContext === 'function' ? g.tt.createWebAudioContext() :
        typeof g.tt.getAudioContext === 'function' ? g.tt.getAudioContext() : typeof AudioClass === 'function' ? new AudioClass() : null;
      if (!audio) throw Error('音频时钟不可用');
      let running = true, tone = .5;
      setClockRate = ms=>{tone = ms / 1000;};
      stopClock = ()=>{running = false;setClockRate = null;if (typeof audio.close === 'function') audio.close();};
      if (audio.state === 'suspended' && typeof audio.resume === 'function') Promise.resolve(audio.resume()).catch(()=>{});
      const beat = ()=>{
        if (!running) return;
        const source = audio.createOscillator(), mute = audio.createGain();
        mute.gain.value = 0;source.connect(mute);mute.connect(audio.destination);
        source.onended = ()=>{
          try {source.disconnect();mute.disconnect();beat();} catch (e) {network.clock_error = netText(e);}
          clockTick('audio');
        };
        source.start();source.stop(audio.currentTime + tone);
      };
      beat();
    } catch (e) {network.clock_error = (network.clock_error + '；' + netText(e)).slice(0,200);}
  }
  function visibilityChanged(background) {
    if (keepAlive.background !== background) {
      keepAlive.background = background;network.check_gap_max_ms = network.clock_gap_max_ms = network.clock_lag_max_ms = 0;stall.io_max = loop.frame_max_ms = 0;
      netEvent(background ? 'background' : 'foreground', {});
    }
    // Persist at once: if the host freezes the page, the last state must show it was hidden.
    setTimeout(()=>{if (!disposed) heartbeat();}, 0);
  }
  const onHide = function(){keepScreenRequested=false;visibilityChanged(true);};
  const onShow = function(){resumedInBackground=false;keepScreenRequested=false;visibilityChanged(false);};
  try {if(typeof g.tt.onHide==='function')g.tt.onHide(onHide);if(typeof g.tt.onShow==='function')g.tt.onShow(onShow);} catch(e){keepAlive.error=errorText(e);}
  let shutdownHandled = false, cleanupPending = false, cleanupError = '';
  function residentPending() {
    const resident=g.__e0e1PluginRuntime,guard=g.__e0e1EnergyGuard;
    let season=null;
    try {if(g.e0e1Season && typeof g.e0e1Season.pendingState==='function')season=g.e0e1Season.pendingState();}
    catch(_){return true;}
    return !!(resident && resident.pending || guard && (guard.pending || guard.action_pending || guard.callback_count) ||
      season && (season.pending || season.uncertain || season.outstanding));
  }
  function reusableResident() {
    const resident=g.__e0e1PluginRuntime;
    return !!(resident && resident.stopped && !residentPending() && !busy && !transfer && !cleanupPending && !cleanupError);
  }
  function applyShutdown() {
    if(shutdownHandled)return;
    const request=read('shutdown'), resident=g.__e0e1PluginRuntime;
    if(!request || request.token!==token || request.runtime!==runtime || !resident || request.resident!==resident.id)return;
    shutdownHandled=true;stopped=true;resident.stopped=true;releaseReserve();
    resident.features?.friend_simulation?.stop();
    releaseKeepAlive();
    releaseNetwork();
    if(g.__e0e1BattleAssist)g.__e0e1BattleAssist.destroy();
    if(g.__e0e1AutomationOverlay)g.__e0e1AutomationOverlay.destroy();
    cleanupPending=true;
    Promise.resolve().then(async()=>{
      if(g.e0e1Season && typeof g.e0e1Season.stop==='function')await g.e0e1Season.stop();
      if(typeof g.treasureMapOverlayOff==='function')g.treasureMapOverlayOff();
      if(g.e0e1Perf)g.e0e1Perf.stop();
      await stopDamage();
    }).catch(e=>{cleanupError=lastError=errorText(e);}).finally(()=>{cleanupPending=false;heartbeat();});
  }
  function heartbeat() {
    const perf=g.e0e1Perf;
    return perf ? perf.measure('douyin.heartbeat.sync',heartbeatBody,null,[]) : heartbeatBody();
  }
  function heartbeatBody() {
    applyShutdown();
    const control=read('automation'),overlay=g.__e0e1AutomationOverlay,resident=g.__e0e1PluginRuntime;
    if(!stopped && resident && control && control.token===token && control.runtime===runtime && control.resident===resident.id &&
       Number.isFinite(control.at) && Date.now()-control.at>=0 && Date.now()-control.at<5000 && control.at!==lastAutomationAt) {
      lastAutomationAt=control.at;
      const getOverlay=overlay?Promise.resolve(overlay):control.payload && control.payload.active && resident.ensure?
        resident.ensure('automation_overlay'):Promise.resolve(null);
      getOverlay.then(api=>{if(api && !stopped && !resident.stopped)return api.update(control.payload);}).catch(e=>{lastError=errorText(e);});
    }
    maintainKeepAlive();
    maintainNetwork();
    if(storageReserve.checked && !busy && !transfer && !storageReserve.bytes && Date.now()>=reserveRetryAt)
      allocateReserve(false);
    let hall = false;
    let playerId = '';
    const game = !!(g.UIManager && g.ROLE && g.System);
    try {
      const role = g.ROLE || {};
      playerId = role.id != null ? String(role.id) : role.heroId != null ? String(role.heroId) : '';
    } catch (_) {}
    try { hall = !!(game && g.CommonUICfgId && g.UIManager.ins.findOpen(g.CommonUICfgId.MainUI)); } catch (_) {}
    try {
      write('state', {token, build, runtime, appid: 'tt310e47b3ae06acc002', at: Date.now(),
        game, hall, busy, lastSequence, resident: g.__e0e1PluginRuntime && g.__e0e1PluginRuntime.id || null,
        phase: stopped ? (cleanupPending || busy || residentPending() || transfer ? 'stopping' : 'stopped') : 'running',
        resident_stopped: !!(g.__e0e1PluginRuntime && g.__e0e1PluginRuntime.stopped),
        resident_pending: residentPending(), reusable: reusableResident(), cleanup_pending:cleanupPending, cleanup_error:cleanupError,
        protocol: 'static-v1', stall: {...stall}, storage_reserve: storageReserve, storage_cleanup: storageCleanup, storage_probe: storageProbe, automation: g.__e0e1AutomationOverlay ? g.__e0e1AutomationOverlay.snapshot() : null, player_id: playerId, error: lastError, keep_alive: {...keepAlive}, network, loop});
    } catch (e) { lastError = errorText(e); }
  }
  function receipt(value) { return typeof value === 'string' ? JSON.parse(value) : value; }
  function rememberDamage(enabled) { write('persistent', {token, damage: enabled}); }
  async function stopDamage() {
    const result = receipt(await staticScripts.damageStop());
    if (!result.ok) throw new Error(result.error || '停止采集未确认');
    rememberDamage(false);
    return result;
  }
  async function enableDamage() {
    await stopDamage();
    const result = receipt(await staticScripts.damageEnable());
    if (!result.ok || !result.enabled) throw new Error(result.error || result.message || '伤害脚本未启用');
    rememberDamage(true);
    return result;
  }
  async function dispatch(action, args) {
    args = args || {};
    const resident = g.__e0e1PluginRuntime;
    switch (action) {
      case 'ping': return 2;
      case 'install': {
        if(resident && resident.id!==args.id) {
          // poll owns the queue while dispatching; busy is expected here.
          if(!resident.stopped || residentPending() || transfer || cleanupPending || cleanupError)
            throw Error('旧插件实例尚未安全停止，请等待收尾或完全退出小游戏后重新进入');
          if(g.__e0e1AutomationOverlay)g.__e0e1AutomationOverlay.destroy();
          delete g.__e0e1PluginRuntime;
        }
        stopped=false;shutdownHandled=false;cleanupError='';lastAutomationAt=0;
        const installed=await staticScripts.resident(args.id);
        await checkStorage();
        return installed;
      }
      case 'call':
        return resident && resident.id === args.id ? resident.dispatch(args.op, args.payload || {})
          : {status: 'uncertain', message: '游戏会话身份已改变'};
      case 'idle': {
        const guard = g.__e0e1EnergyGuard;
        return !resident ? {gone:true} : {id:resident.id,pending:!!(resident.pending || guard && (guard.pending || guard.action_pending || guard.callback_count))};
      }
      case 'perf-start': return staticScripts.perf();
      case 'perf-status': return g.e0e1Perf ? g.e0e1Perf.snapshot() : null;
      case 'perf-stop': return g.e0e1Perf ? g.e0e1Perf.stop() : null;
      case 'damage-inject': return enableDamage();
      case 'damage-stop': return stopDamage();
      case 'battle-assist-timing': return g.__e0e1BattleAssist ? g.__e0e1BattleAssist.timingPreview() : [];
      case 'dismiss-startup': return staticScripts.dismissStartup();
      case 'auction-call': {
        if(typeof staticScripts.auctionCall!=='function')throw Error('拍卖脚本未加载');
        return staticScripts.auctionCall(args.op,args.keys || [],args.kind || 'war');
      }
      case 'season-capture': {
        const status = await staticScripts.seasonInsight('passive', {});
        let match = null, matchError;
        try { match = await staticScripts.seasonInsight('match_legions', {}); }
        catch (error) { matchError = String(error); }
        try { return {status, match, matchError, roster:await staticScripts.seasonInsight('live_roster', {})}; }
        catch (error) { return {status, match, matchError, error:String(error)}; }
      }
      case 'season-insight': {
        if(!['open_view','history','ranks','reports','replay','replay_status','statistics','legion_roster','guard_count','passive'].includes(args.op))throw Error('未知血月数据操作');
        return staticScripts.seasonInsight(args.op,args.args || {});
      }
      case 'friend-simulation':
        if (!resident || resident.stopped) throw Error('游戏会话未就绪');
        return (await resident.ensure('friend_simulation'))(args);
      case 'legion-read': return staticScripts.legionRead(args.id);
      case 'legion-boss-read': return staticScripts.legionBossRead();
      case 'legion-bargain-read': return staticScripts.legionBargainRead();
      case 'flag-upgrade-read': return staticScripts.flagUpgradeRead();
      case 'legion-scan': throw Error('已停用阴司扫描');
      case 'damage-status': return typeof g.damageCurveStatus === 'function' ? g.damageCurveStatus() : null;
      case 'damage-snapshot': return typeof g.damageCurveJson === 'function' ? g.damageCurveJson(args.cursor) : null;
      case 'damage-debug': return typeof g.damageCurveDebug === 'function' ? g.damageCurveDebug() : null;
      case 'damage-reset': return typeof g.damageCurveReset === 'function' ? String(g.damageCurveReset()) : '采集脚本尚未注入';
      case 'treasure-inject': return staticScripts.treasure();
      case 'treasure-dump': return typeof g.dumpTreasureMap === 'function' ? g.dumpTreasureMap() : null;
      case 'treasure-overlay': {
        if(args.on && typeof g.treasureMapOverlayOn!=='function')await staticScripts.treasureOverlay();
        const fn = args.on ? g.treasureMapOverlayOn : g.treasureMapOverlayOff;
        return typeof fn === 'function' ? String(fn()) : '摸金脚本尚未注入';
      }
      case 'treasure-status': return typeof g.treasureMapOverlayStatus === 'function' ? g.treasureMapOverlayStatus() : '摸金脚本尚未注入';
      case 'season-inject': return staticScripts.season();
      case 'season-record': {
        if (!['configure','status','pull','stop'].includes(args.op)) throw new Error('不支持的录制命令');
        if (!g.e0e1SeasonRecorder) await staticScripts.seasonRecorder();
        const recorder = g.e0e1SeasonRecorder;
        return recorder ? await recorder[args.op](args.payload || {}) : {ok:false,status:'unavailable',message:'录制脚本尚未注入'};
      }
      case 'season-call': {
        const allowed = ['reset','diagnose','stop','marks','hpForecast','flags','voiceSnapshot','voiceRoster','march','speedUp','candidates','attack','automationConfigure','automationEvents'];
        if (!allowed.includes(args.name)) throw new Error('不支持的血月命令');
        const api = g.e0e1Season;
        return api && typeof api[args.name] === 'function' ? api[args.name](args.payload || {})
          : {ok:false,status:'unavailable',message:'血月脚本尚未注入'};
      }
      default: throw new Error('不支持的抖音结构化命令');
    }
  }
  async function poll() {
    try {
      acknowledgeResponse();
      if (transfer && Date.now() - transfer.at > 120000) {
        const id = transfer.id; transfer = null; clearResponse();
        write('response',{token,runtime,id,ok:false,error:'回执分块传输等待超时，操作不会重发'});
      }
    } catch(e) {
      const id = transfer && transfer.id; transfer = null; clearResponse();
      lastError = errorText(e);
      try { write('response',{token,runtime,id,ok:false,error:'回执传输失败（用户目录空间不足或文件写入异常），操作不会重发: '+lastError}); } catch(_) {}
    }
    if (busy || transfer || readingCommand || disposed) return;
    readingCommand=true;
    let command;
    try{command=await readCommand();}finally{readingCommand=false;}
    if(disposed || busy || transfer)return;
    if (!command || command.token !== token || command.runtime !== runtime
        || typeof command.id !== 'string' || !Number.isSafeInteger(command.sequence)
        || command.sequence <= lastSequence) {
      // Persistent scripts replay only when a new game context starts.
      return;
    }
    lastSequence = command.sequence;
    busy = true;
    heartbeat();
    let response;
    try {
      if (Date.now() > command.deadline) throw new Error('命令已过期，未执行');
      if (typeof command.action !== 'string' || 'expression' in command) throw new Error('仅支持结构化命令');
      if(stopped && !['install','idle','damage-stop','perf-stop'].includes(command.action) &&
         !(command.action==='call' && ['stop','home','restore','inspect','capture'].includes((command.args || {}).op)))
        throw Error('插件已停止，拒绝新业务操作');
      response = {token, runtime, id: command.id, ok: true, value: await dispatch(command.action, command.args)};
    } catch (e) {
      response = {token, runtime, id: command.id, ok: false, error: errorText(e)};
    }
    try { publishResponse(response); }
    catch (e) {
      transfer = null; clearResponse();
      lastError = errorText(e);
      try { write('response', {token, runtime, id: command.id, ok: false, error: '回执序列化或写入失败: ' + lastError}); } catch (_) {}
    } finally { busy = false; heartbeat(); }
  }
  g.__e0e1DouyinBridge = {runtime, build, stop() { stopped = true;releaseReserve();transfer=null;clearResponse();releaseKeepAlive();releaseNetwork();releaseLoop();if(g.__e0e1BattleAssist)g.__e0e1BattleAssist.destroy();if(g.__e0e1AutomationOverlay)g.__e0e1AutomationOverlay.destroy();
    try {if(typeof g.tt.offHide==='function')g.tt.offHide(onHide);if(typeof g.tt.offShow==='function')g.tt.offShow(onShow);
      if(screenWrapper && g.tt.setKeepScreenOn===screenWrapper)g.tt.setKeepScreenOn=screenOriginal;} catch (_) {}
    g.__e0e1PluginRuntime?.features?.friend_simulation?.stop();
    disposed=true;if(stopClock){try{stopClock();}catch(_){}stopClock=null;}clearInterval(tick);clearInterval(transferPump);clearInterval(pulse);clearInterval(replay); }};
  function runPulse() {
    const now = Date.now(), gap = now - lastPulse - 500;
    lastPulse = now;
    if (gap >= 1000) {
      stall.count++; stall.last = gap;
      if (gap > stall.max) { stall.max = gap; stall.maxAt = now; }
    }
    // Constructed but silent (for example blocked by policy without an error event).
    // Count punctual pulses, not elapsed time: loading the game blocks the page for many seconds
    // while the worker's messages are still waiting in the queue.
    if (gap < 1000) clockWaits++;
    if (!network.clock_ticks && !audioTried && clockStartedAt && clockWaits >= 20 && now - clockStartedAt >= 5000) startAudioClock('Worker 没有响应');
    heartbeat();
    driveLoop();
  }
  function runTick() {
    lastTick = Date.now();
    if (!busy) poll().catch(e => {lastError = errorText(e); heartbeat();});
  }
  const pulse = setInterval(runPulse, 500);
  const tick = setInterval(runTick, 100);
  // Large reports use a fast acknowledgement pump only while transferring.
  // Idle command polling stays at 100ms; no extra filesystem I/O when idle.
  const transferPump = setInterval(function () {
    if (transfer && !busy) poll().catch(e=>{lastError=errorText(e);heartbeat();});
  }, 10);
  let stressStarted = false;
  async function storageStress() {
    const request=read('storage-stress-request');
    if(stressStarted || !request || request.token!==token || !Number.isFinite(request.at) ||
       Date.now()-request.at<0 || Date.now()-request.at>3600000){busy=false;return;}
    stressStarted=true;
    const paths=[], report={id:request.id,runtime,target_bytes:200*1024*1024,filled_bytes:0,
      quota_reached:false,recovered:false,cleaned_files:0,remaining_files:[]};
    let size=256*1024;
    try {
      storageCC=await g.System.import('cc');
      if(!storageCC.assetManager || !storageCC.assetManager.cacheManager)throw Error('缓存管理器未就绪');
      // First remove only our own abandoned stress files from an earlier crash.
      for(const name of fs.readdirSync(g.tt.env.USER_DATA_PATH)) {
        if(/^e0e1-storage-stress-[a-z0-9-]+-\d+\.tmp$/.test(name)) {
          try{fs.unlinkSync(g.tt.env.USER_DATA_PATH+'/'+name);}catch(_){}
        }
      }
      const usage=(dir,depth)=>{
        if(depth>12)throw Error('测试目录层级过深');
        let total=0;
        for(const name of fs.readdirSync(dir)) {
          if(typeof name!=='string'||name.includes('/')||name.includes('\\')||name==='.'||name==='..')continue;
          const result=fs.statSync(dir+'/'+name), stat=result.stats||result;
          total+=stat.isDirectory()?usage(dir+'/'+name,depth+1):stat.size;
        }
        return total;
      };
      report.initial_bytes=usage(g.tt.env.USER_DATA_PATH,0);
      stressFilling=true;
      while(report.initial_bytes+report.filled_bytes<report.target_bytes) {
        size=Math.min(size,report.target_bytes-report.initial_bytes-report.filled_bytes);
        const path=g.tt.env.USER_DATA_PATH+'/e0e1-storage-stress-'+runtime+'-'+paths.length+'.tmp';
        paths.push(path);
        try {
          fs.writeFileSync(path,'x'.repeat(size),'utf8');report.filled_bytes+=size;
          await new Promise(resolve=>setTimeout(resolve,0));
        } catch(e) {
          if(!String(e).includes('size limit exceeded'))throw e;
          report.quota_reached=true;report.boundary_error=errorText(e);
          if(size>1024){size=Math.max(1024,Math.floor(size/2));continue;}
          break;
        }
      }
      stressFilling=false;
      const before=storageCleanup.bytes;
      // At most 1023 bytes remain: this write must exercise quota recovery.
      write('storage-stress-check',{id:request.id,payload:'x'.repeat(8192)});
      report.recovered=storageCleanup.bytes>before;
      report.reclaimed_bytes=storageCleanup.bytes-before;
      report.check_written=true;
    }catch(e){report.error=errorText(e);}
    finally {
      stressFilling=false;
      for(const path of paths){try{fs.unlinkSync(path);report.cleaned_files++;}catch(_){try{if(fileSize(path)>0)report.remaining_files.push(path);}catch(_) {}}}
      try{fs.unlinkSync(prefix+'storage-stress-check.json');}catch(_){}
      try{write('storage-stress-result',report);}catch(e){lastError=errorText(e);}
      busy=false;heartbeat();
    }
  }
  const replay = setInterval(function () {
    if (g.UIManager && g.System && !busy) {
      clearInterval(replay);
      busy = true;
      const stress=read('storage-stress-request');
      if(stress && stress.token===token && stress.id && (!read('storage-stress-result') || read('storage-stress-result').id!==stress.id)) {
        storageStress().catch(e=>{lastError=errorText(e);busy=false;});return;
      }
      const config = read('persistent');
      const replayDamage = config && config.token === token && config.damage === true;
      Promise.resolve(replayDamage ? enableDamage() : null).catch(e => {lastError = errorText(e);}).finally(() => {busy = false; heartbeat();});
    }
  }, 250);
  startWorkerClock();
  // After our own pulses are registered and before any game module runs.
  hookLoop();
  heartbeat();
})(globalThis);
