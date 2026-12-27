// Hidden-window network protection: the fake client mirrors the game's o4e-core loop
// (100ms-capped frame timer, state machine, 5s heartbeat, 10s timeout).
const fs=require('node:fs'),path=require('node:path'),vm=require('node:vm'),assert=require('node:assert/strict');
const source=fs.readFileSync(path.join(__dirname,'../package/plugin_manager/douyin_bridge.js'),'utf8')
  .replace('__BRIDGE_TOKEN__','"fixture-token"').replace('__BRIDGE_BUILD__','"fixture-build"')
  .replace('__BRIDGE_STATIC_SCRIPTS__','{damageStop:async function(){return JSON.stringify({ok:true});}}');
const base='ttfile://user/e0e1-plugin-',files=new Map(),timers=new Map(),hides=new Set(),shows=new Set();
let now=1700000000000,next=0,modals=0;
class FakeDate extends Date{static now(){return now;}}
class Client{
  constructor(){
    this.listeners=[];this.heartbeats=0;this.loops=0;this.throws=false;this._destroyed=false;
    const timer=this._frameTimer={_last:now,_now:now,get now(){return this._now;},
      update(){this._now+=Math.min(now-this._last,100);this._last=now;}};
    this._connParam={connId:1,isRestore:0};this._connectionTimeout=timer._now+10000;this.nextHeartbeat=now+5000;
    this._sm={curState:2,nextState:undefined,update:()=>{
      if(this.throws)throw Error('boom wss://host/agent?p=role-token-secret');
      if(this._sm.nextState!==undefined){this._sm.curState=this._sm.nextState;this._sm.nextState=undefined;
        if(this._sm.curState===4)this.emit({code:-3,error:'connect timeout'});}
      if(this._sm.curState!==2)return;
      if(timer._now>this._connectionTimeout)this._sm.nextState=3;
      else if(now>this.nextHeartbeat){this.heartbeats++;this.nextHeartbeat=now+5000;this._connectionTimeout=timer._now+10000;}
    }};
    this.open();
  }
  open(){const socket=this._ws={calls:0};socket.onclose=socket.onerror=()=>{socket.calls++;this._sm.nextState=3;};}
  update(){this.loops++;} // the real one queues another animation frame
  on(type,listener,thisObj){this.listeners.push({type,listener,thisObj});}
  off(type,listener,thisObj){this.listeners=this.listeners.filter(x=>!(x.type===type&&x.listener===listener&&x.thisObj===thisObj));}
  emit(data){for(const x of [...this.listeners])x.listener.call(x.thisObj,{type:x.type,data});}
  frame(){this._frameTimer.update();this._sm.update();}
}
const delegate={socket:new Client()};
const context=vm.createContext({Date:FakeDate,eval:undefined,Function:undefined,setTimeout(fn){fn();return 0;},clearTimeout(){},
  setInterval(fn,ms){const id=++next;timers.set(id,{fn,ms});return id;},clearInterval(id){timers.delete(id);},
  UIManager:{ins:{findOpen(){return true;},showModal(){modals++;}}},ROLE:{id:1},CommonUICfgId:{MainUI:1},
  System:{async import(name){return name==='cc'?{}:{EVENT_CLOSED:'e_closed',WebSocketDelegate:{current:delegate}};}},
  __e0e1PluginRuntime:{id:'resident',pending:false},
  tt:{env:{USER_DATA_PATH:'ttfile://user'},onHide(fn){hides.add(fn);},onShow(fn){shows.add(fn);},offHide(fn){hides.delete(fn);},offShow(fn){shows.delete(fn);},
    getFileSystemManager(){return{readFileSync(p){if(!files.has(p))throw Error('missing');return files.get(p);},
      unlinkSync(p){files.delete(p);},writeFileSync(p,v){files.set(p,v);}};}}
});
const state=()=>JSON.parse(files.get(base+'state.json')),net=()=>state().network;
const settle=async()=>{for(let i=0;i<20;i++)await Promise.resolve();};
const lease=(age=0)=>files.set(base+'lease.json',JSON.stringify({token:'fixture-token',runtime:state().runtime,resident:'resident',at:now-age}));
const pulse=()=>{for(const timer of [...timers.values()])if(timer.ms===500)timer.fn();};
function hidden(seconds,renew=true){for(let i=0;i<seconds*2;i++){now+=500;if(renew)lease();pulse();}}
function visible(client,seconds){for(let i=0;i<seconds*2;i++){for(let j=0;j<5;j++){now+=100;client.frame();}lease();pulse();}}
const last=type=>net().events.filter(event=>event.type===type).at(-1);
(async()=>{
  const client=delegate.socket;
  vm.runInContext(source,context);lease();pulse();await settle();
  visible(client,20);
  assert.equal(net().pushes,0,'running frames are never pushed');
  assert.equal(net().state,'running');assert.ok(client.heartbeats>=3);

  // Hidden window: animation frames stop, our timer keeps the game loop alive.
  for(const fn of hides)fn();
  assert.equal(state().keep_alive.background,true,'hidden state is persisted at once');
  const before=client.heartbeats;
  hidden(60);
  assert.ok(net().pushes>=55&&net().pushes<=60,'about one push per second, got '+net().pushes);
  assert.ok(client.heartbeats-before>=9,'heartbeats continue while hidden');
  assert.equal(net().state,'running');assert.equal(client.loops,0,'never adds an animation-frame loop');
  assert.equal(last('frames_stopped').background,true);
  for(const fn of shows)fn();visible(client,2);
  assert.ok(last('frames_resumed').frame_gap_ms>=59000);assert.equal(net().frames_stopped,false);

  // Server close: code and reason are recorded, the original handler still runs, addresses are removed.
  hidden(3);
  const socket=client._ws;
  socket.onclose({code:4001,reason:'idle wss://host/agent?p=role-token-secret'});
  assert.equal(socket.calls,1);hidden(2);
  const lost=last('disconnected');
  assert.equal(lost.cause,'socket_close');assert.equal(lost.code,4001);assert.equal(lost.link,'main');
  assert.equal(lost.reason,'idle [url]');assert.equal(net().state,'reconnecting');
  client.open();client._connParam={connId:2,isRestore:1};client._sm.curState=2;client._connectionTimeout=client._frameTimer._now+10000;
  hidden(1);assert.equal(last('connected').restored,true);

  // No raw close event: the heartbeat deadline explains the loss.
  client._connectionTimeout=client._frameTimer._now-1;hidden(3);
  assert.equal(last('disconnected').cause,'heartbeat_timeout');
  // Final close is only recorded: no dialog is confirmed and no login is attempted.
  client._sm.nextState=4;hidden(2);
  assert.equal(last('closed').code,-3);assert.equal(last('closed').reason,'connect timeout');assert.equal(modals,0);

  // An expired manager lease stops pushing; a failing client is contained and redacted.
  delegate.socket=new Client();lease();pulse();
  let count=net().pushes;now+=20000;hidden(10,false);assert.equal(net().pushes,count);
  delegate.socket.throws=true;hidden(2);
  assert.equal(net().push_error,'boom [url]');assert.equal(state().phase,'running');
  assert.equal(JSON.stringify(state()).includes('role-token-secret'),false);
  delegate.socket.throws=false;

  // Separate battle connection is protected too, and dropped once destroyed.
  const battle=context.ws=new Client();hidden(12);
  assert.ok(battle.heartbeats>=1);assert.ok(net().events.some(event=>event.link==='battle'));
  battle._destroyed=true;hidden(1);assert.equal(battle.listeners.length,0);
  assert.ok(net().events.length<=8);

  const active=delegate.socket,handler=active._ws.onclose;assert.ok(handler.e0e1Original);
  context.__e0e1DouyinBridge.stop();
  assert.equal(active._ws.onclose,handler.e0e1Original,'socket handlers are restored');
  assert.equal(active.listeners.length,0);assert.equal(timers.size,0);

  // Page timers limited to one run per minute: the worker clock alone keeps heartbeats going.
  const workers=[],urls=new Set();let tones=0;
  context.Blob=class{constructor(parts){this.text=parts.join('');}};
  context.URL={createObjectURL(blob){assert.ok(blob.text.includes('postMessage'));urls.add('blob:1');return 'blob:1';},revokeObjectURL(url){urls.delete(url);}};
  context.Worker=class{constructor(){this.stopped=false;workers.push(this);}terminate(){this.stopped=true;}};
  delete context.__e0e1DouyinBridge;delegate.socket=new Client();vm.runInContext(source,context);lease();pulse();await settle();lease();pulse();
  const worker=workers[0],beats=delegate.socket.heartbeats;
  for(let i=0;i<120;i++){now+=500;lease();worker.onmessage({data:0});}
  assert.ok(delegate.socket.heartbeats-beats>=9,'worker clock keeps heartbeats without page timers');
  assert.equal(net().clock,'worker');assert.equal(net().clock_error,'');assert.ok(net().check_gap_max_ms<1000);assert.equal(urls.size,0);
  const ticks=net().pushes;pulse();worker.onmessage({data:0});assert.equal(net().pushes,ticks,'both clocks together do not push twice');
  context.__e0e1DouyinBridge.stop();assert.equal(worker.stopped,true);assert.equal(worker.onmessage,null);assert.equal(timers.size,0);

  // A worker that fails falls back to a silent audio clock.
  let source2=null,gain=null,closed=false;
  context.AudioContext=class{constructor(){this.state='running';this.currentTime=0;this.destination={};}
    createGain(){return gain={gain:{value:1},connect(){},disconnect(){}};}
    createOscillator(){tones++;return source2={connect(){},disconnect(){},start(){},stop(){}};}close(){closed=true;}};
  delete context.__e0e1DouyinBridge;delegate.socket=new Client();vm.runInContext(source,context);lease();pulse();await settle();lease();pulse();
  workers[1].onerror({message:'blocked'});assert.equal(workers[1].stopped,true);assert.equal(gain.gain.value,0,'audio clock is silent');
  const quiet=delegate.socket.heartbeats;
  for(let i=0;i<120;i++){now+=500;lease();source2.onended();}
  assert.ok(delegate.socket.heartbeats-quiet>=9);assert.equal(net().clock,'audio');assert.ok(net().clock_error.includes('blocked'));
  context.__e0e1DouyinBridge.stop();assert.equal(closed,true);const made=tones;source2.onended();assert.equal(tones,made,'no tone after stop');
  console.log('PASS: hidden Douyin window keeps the game network loop alive (also with throttled page timers), records redacted close reasons, and never reconnects or logs in.');
})().catch(error=>{console.error(error);process.exitCode=1;});
