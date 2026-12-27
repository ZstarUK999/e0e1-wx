const fs=require('node:fs'),vm=require('node:vm'),path=require('node:path'),assert=require('node:assert/strict');
const source=fs.readFileSync(path.join(__dirname,'../package/plugin_manager/pve_assist_overlay.js'),'utf8');
let paintCount=0,activationCount=0;
class Graphics{constructor(){this.colors=[];}clear(){paintCount++;this.colors=[];}rect(){}roundRect(){}circle(){}moveTo(){}lineTo(){}fill(){this.colors.push(this.fillColor);}stroke(){this.colors.push(this.strokeColor);}}
class Transform{setContentSize(w,h){this.width=w;this.height=h;}convertToNodeSpaceAR(p,out){out.x=p.x-500;out.y=p.y-400;return out;}}
class Label{static Overflow={CLAMP:1};}
class Node{static EventType={TOUCH_START:'start',TOUCH_MOVE:'move',TOUCH_END:'end',TOUCH_CANCEL:'cancel'};
 constructor(name){this.name=name;this.children=[];this.handlers={};this.isValid=true;this.layer=1;this.position={x:0,y:0};}
 set active(value){if(this._active!==value)activationCount++;this._active=value;}get active(){return this._active;}
 addChild(n){this.children.push(n);n.parent=this;}setPosition(x,y){this.position={x,y};}
 addComponent(C){if(C===Graphics || C===Label){assert(!this.renderer);this.renderer=C;}const c=new C();this[C.name]=c;return c;}
 getComponent(C){return this[C.name];}on(key,f){this.handlers[key]=f;}destroy(){this.isValid=false;for(const n of this.children)n.destroy();}}
class Color{constructor(...values){this.values=values;}}class Vec3{constructor(x=0,y=0,z=0){Object.assign(this,{x,y,z});}}
let now=0,animations=0;const cc={Node,Graphics,UITransform:Transform,Label,Color,Vec3,Camera:class{},BlockInputEvents:class{},HorizontalTextAlignment:{CENTER:1},view:{getVisibleSize:()=>({width:1000,height:800})},Tween:{stopAllByTarget(){}},tween(){return {to(){return this;},start(){animations++;}}}};
const host=new Node('host');host.addComponent(Transform);
const context={pickupMonsters:[]};let views=[];
class NativeUI{constructor(world){this.battleWorld=world;this.usedSpecialCardNum=0;this.node=new Node('native');this.speedUpNode=new Node('speed');this.speedUpNode.getComponentsInChildren=()=>[];}
 getSpeedUpConfig(){return [15,3];}isSpeedUpVisible(){return this.battleWorld.options.battleData.type===11 && this.usedSpecialCardNum>=15;}
 refreshSpeedUpButtonVisible(){this.speedUpNode.active=this.isSpeedUpVisible();}refreshSpeedNode(){} }
// Execute the game's actual threshold method, rather than duplicating its condition in this test.
// 优先用美化过的 65 版，没有时用最新导出的版本（自动导出的源码是压缩的）。
const exported=path.join(__dirname,'../output/wx6d5e82c174635a48'),gameFile=v=>path.join(exported,v,'subpackages/game/game.js');
const version=['65',...(fs.existsSync(exported)?fs.readdirSync(exported).filter(v=>/^\d+$/.test(v)).sort((a,b)=>b-a):[])].find(v=>fs.existsSync(gameFile(v)));
const game=fs.readFileSync(process.env.PVE_GAME_SOURCE || gameFile(version || '65'),'utf8');
const gate=game.match(/r\.isSpeedUpVisible\s*=\s*(function\(\)\s*\{[\s\S]*?)\},\s*r\.refreshSpeedUpButtonVisible/);
assert(gate,'actual native Zhongkui speed gate');
const battleTypes=gate[1].match(/(\w+)\.advSubdue/)[1];
NativeUI.prototype.isSpeedUpVisible=new Function(battleTypes,'return ('+gate[1]+'});')({advSubdue:11});
const original=NativeUI.prototype.isSpeedUpVisible,originalConfig=NativeUI.prototype.getSpeedUpConfig;
let monsterScans=0,cameraReads=0;
const world={options:{battleData:{type:11},stageConfig:{phase:[7110201,7110202,7110203,7110204,7110205,7110206]}},battleTime:{timeScale:1,baseTimeScale:1},sceneEntity:{getComponent(){monsterScans++;return context;}},battleNode:{getComponentsInChildren(){cameraReads++;return [{camera:{worldToScreen(out,p){Object.assign(out,p);}},visibility:1}];}}};
const ui={system:host,root:{getComponentsInChildren:()=>views},camera:{camera:{screenToWorld(out,p){Object.assign(out,p);}}}};
const native=new NativeUI(world);views=[native];
const g={UIManager:{ins:ui}};
const mods={context:{CompBattleContext:class{}},subdue:{UISubdueBattle:NativeUI},cfg:{SkillCastCondType:{TARGET:1},SkillBookCfg:{getById:id=>({name:'测试天书'})}}};
const ctx={Date:{now:()=>now}};vm.createContext(ctx);vm.runInContext(source+';this.factory=createPveAssistOverlay',ctx);
const api=ctx.factory(g,cc,mods),b={world,chains:new Map(),shijue:false};
let config={enabled:true,shijue:true,zhongkui:{enabled:true,show_monsters:true,monster_count:5,unlock_speed:true}};
let lanternPet=false;
const helpers={now:()=>0,running:()=>true,blockedReason:()=>'',allowLanternAssist:true,lanternPetEnabled:()=>lanternPet,toggleLanternPet:(_b,on)=>{lanternPet=on;}};
function update(advance=true){if(advance)now+=250;api.update(b,config,helpers);}
function find(name){function walk(n){if(n.name===name && n.isValid)return n;for(const c of n.children){const r=walk(c);if(r)return r;}}return walk(host);}
function click(name){const n=find(name);assert(n && n.active,name);n.handlers.start({});n.handlers.end({});}
function monster(id,phase){return {uuid:id,name:'monster',compMonster:{phase:7110201+phase,config:{name:'妖物'+id}},compLife:{current:100,max:200},compCharacterNodeView:{node:{isValid:true,layer:1,worldPosition:{x:600+id,y:400}}}};}
context.pickupMonsters=[monster(1,3),...Array.from({length:7},(_,i)=>monster(i+2,1)),monster(20,5)];
update();assert(native.speedUpNode.active,'native icon must be visible before 15 casts');assert.deepEqual(Array.from(native.getSpeedUpConfig()),[0,3]);
assert.equal(world.battleTime.timeScale,1,'unlock must not auto-switch speed');
assert.equal(monsterScans,0);assert.equal(api.snapshot().monsters.length,0);
assert.equal(api.readStatus().monsters.length,5);assert(api.snapshot().monsters.every(m=>m.wave===2));
assert.equal(monsterScans,1);
click('pve.tab.zhongkui');
assert.match(find('pve.lantern.auto').children[0].Label.string,/关/);
click('pve.lantern.auto');assert(lanternPet);assert.match(find('pve.lantern.auto').children[0].Label.string,/开/);
click('pve.lantern.auto');assert(!lanternPet);
helpers.allowLanternAssist=false;update();assert(!find('pve.lantern.auto').active);
assert(find('pve.speed').active);helpers.allowLanternAssist=true;update();
const paints=paintCount,activations=activationCount,camerasBefore=cameraReads;
update();assert.equal(activationCount,activations,'stable refresh must not disable/re-enable Cocos nodes');
assert.equal(paintCount-paints,0,'stable arrow geometry needs no repaint');
assert.equal(cameraReads-camerasBefore,0,'reuse valid projection cameras across list updates');
assert(find('pve.monsters.title').active);
const stableActivation=activationCount;
for(let i=0;i<500;i++)update();
assert.equal(activationCount,stableActivation,'500 idle refreshes must not churn renderer activation');
const oldPanel=find('pve.panel');oldPanel.destroy();update();
assert.notEqual(find('pve.panel'),oldPanel,'externally destroyed scene nodes must be recreated, never reused');assert(find('pve.arrow.1').active);
assert(!find('pve.monsters'),'no independent sidebar window');
assert.equal(find('pve.monster.0').parent,find('pve.panel'),'monster list shares the helper panel');
assert(find('pve.monsters.title').children[0].Label.string.includes('第2波'));
const openHeight=find('pve.panel').Transform.height;
click('pve.tab.zhongkui');assert(!find('pve.monsters.title').active);assert(!find('pve.arrow.1').active);
assert(find('pve.panel').Transform.height<openHeight,'clicking selected submenu collapses its contents');
click('pve.tab.zhongkui');
ui.dialog={children:[{active:true,isValid:true}]};update();assert(!find('pve.panel').active && !find('pve.arrow.1').active);
ui.dialog.children=[];update();assert(find('pve.panel').active);
world.battleTime.timeScale=0;update();assert(!find('pve.panel').active);world.battleTime.timeScale=1;update();
const arrow=find('pve.arrow.1');assert(arrow.Graphics.colors.some(c=>c.values[0]===255 && c.values[1]===255));
assert.equal(arrow.position.x,102,'arrow uses camera/UI projection rather than raw battle X');
click('pve.speed');assert.equal(world.battleTime.timeScale,3);click('pve.speed');assert.equal(world.battleTime.timeScale,1);
click('pve.collapse');assert(!api.snapshot().expanded);assert(find('pve.ball').active);assert(!find('pve.monsters.title').active);
const scansBefore=monsterScans,ballPaints=paintCount;update();update();assert.equal(monsterScans,scansBefore);
assert.equal(paintCount,ballPaints,'breathing ring should not repaint the ball');
click('pve.ball');assert(api.snapshot().expanded);assert(animations>0);
click('pve.tab.chain');click('pve.shijue');assert(b.shijue);click('pve.tab.zhongkui');
const dead=context.pickupMonsters.find(m=>m.uuid===2);dead.compDead={};dead.compLife.current=0;context.pickupMonsters=context.pickupMonsters.filter(e=>e!==dead);update();
const deathUntil=now+2000;
assert(api.snapshot().monsters.some(m=>m.id==='2' && m.deadUntil===deathUntil));
now=deathUntil-250;update(false);assert(api.snapshot().monsters.some(m=>m.id==='2'));
now=deathUntil;update(false);assert(!api.snapshot().monsters.some(m=>m.id==='2'));assert.equal(api.snapshot().monsters.length,5);
config={...config,zhongkui:{...config.zhongkui,monster_count:2}};update();assert.equal(api.snapshot().monsters.length,2);
world.options.stageConfig.phase=[7110206,7110202,7110204];update();
assert.equal(api.snapshot().monsters.length,1);assert.equal(api.snapshot().monsters[0].id,'20');assert.equal(api.snapshot().monsters[0].wave,1,'wave ordering comes from stage config, not numeric ID');
config={...config,zhongkui:{...config.zhongkui,unlock_speed:false}};update();assert.equal(NativeUI.prototype.isSpeedUpVisible,original);assert.equal(NativeUI.prototype.getSpeedUpConfig,originalConfig);assert(!native.speedUpNode.active);
g.__e0e1GameOverlaysEnabled=false;update();assert(!find('pve.panel'),'isolation switch removes custom Cocos nodes');
assert(api.readStatus().active && api.readStatus().monsters.length,'GUI data survives disabled in-game overlays');
config={...config,zhongkui:{...config.zhongkui,show_monsters:false}};update();
assert(api.readStatus().monsters.length,'GUI scanning remains independent of in-game marker visibility');
assert.equal(api.snapshot().nodeCount,0);
g.__e0e1GameOverlaysEnabled=true;update();assert(find('pve.panel'));
// Lanterns are independent of the lowest-wave HP list and its count limit.
class SkillCondCD{static getCooldown(recipe){return recipe.period;}}
function lantern(id,phase,{elapsed=0,cd=14,target=true,tags={},executing=false}={}){
  const e=monster(id,phase);e.compMonster.config={name:'精英·提灯人',skill:[10006]};e.compBuffTags=tags;
  // 一半用 v78 起的静态方法，一半用旧版实例方法。
  const condition=id%2?new SkillCondCD():{getCooldown:()=>cd};
  const recipe={period:cd,cdTimer:elapsed,preCond:{cond:[condition]},getActiveSkillCfg:()=>({castType:1}),
    executing,skillContexts:new Map([[1,{shareData:{skillEmitted:false}}]])};
  e.compSkillAssistant={allSkills:new Map([[10006,recipe]]),activeExecuting:executing,getTakeAim(context,active){
    assert.equal(context.shareData.source,e);assert.equal(active.castType,1);return target?{isValid:true}:null;
  }};
  return {e,recipe};
}
world.options.stageConfig.phase=[7110206,7110204,7110202];
config={...config,zhongkui:{...config.zhongkui,show_monsters:true,monster_count:1}};
const l1=lantern(34,5,{elapsed:14,cd:14,target:false}),l2=lantern(31,3,{elapsed:11.5,cd:14});
const l3=lantern(30,1,{executing:true}),frozen=lantern(28,5,{tags:{isFrozen:true}}),stunned=lantern(27,3,{tags:{isStun:true}}),weak=lantern(26,1,{tags:{isWeak:true}});
const deadLantern=lantern(25,5);deadLantern.e.compDead={};
context.pickupMonsters=[l3.e,stunned.e,l2.e,weak.e,l1.e,deadLantern.e,frozen.e];update();click('pve.list.lanterns');
const label=name=>find(name).children[0].Label.string;
assert.deepEqual(Array.from(api.snapshot().lanterns,x=>x.wave),[1,2,3]);
assert.match(label('pve.monster.0'),/第1波\n50%  100\/200 · 冷却完毕 · 等待目标/);
assert.doesNotMatch(label('pve.monster.0'),/！/);
assert.match(label('pve.monster.1'),/第2波[\s\S]*出手 2\.5秒/);
assert.match(label('pve.monster.2'),/！.*第3波[\s\S]*蓄力中/);
assert.equal(label('pve.arrow.3'),'3！');
world.battleTime.timeScale=3;update();
assert.match(label('pve.monster.1'),/！.*第2波[\s\S]*出手 0\.8秒/,'warning uses playable seconds at 3x');
assert.equal(l2.recipe.cdTimer,11.5,'overlay must never advance a skill clock');
l3.recipe.skillContexts.get(1).shareData.skillEmitted=true;update();
assert.match(label('pve.monster.2'),/施放中/);assert.doesNotMatch(label('pve.monster.2'),/！/);
l2.e.compBuffTags.isStun=true;update();assert.deepEqual(Array.from(api.snapshot().lanterns,x=>x.wave),[1,3]);
world.battleTime.timeScale=1;
context.pickupMonsters=Array.from({length:20},(_,i)=>lantern(100+i,[5,3,1][i%3]).e);update();
assert.equal(api.snapshot().lanterns.length,20);assert(find('pve.next').active);click('pve.next');
assert.match(label('pve.monster.0'),/第2波/);
click('pve.list.monsters');assert.match(label('pve.monsters.title'),/最低存活波次/);
config={...config,zhongkui:{...config.zhongkui,show_monsters:false}};update();
assert.match(label('pve.monsters.title'),/未受控提灯/);
assert(!find('pve.list.monsters').active);
// The release capability gates the preview model as well as its controls.
helpers.allowLanternAssist=false;
for(const e of context.pickupMonsters)Object.defineProperty(e,'compSkillAssistant',{get(){throw Error('release must not read a lantern countdown');}});
update();assert.equal(api.snapshot().lanterns.length,0);
assert(!find('pve.monsters.title').active,'no replacement list when ordinary monsters are disabled');
config={...config,zhongkui:{...config.zhongkui,show_monsters:true}};update();
assert.match(label('pve.monsters.title'),/最低存活波次/);assert(find('pve.speed').active);
assert(!find('pve.list.lanterns').active);assert(!find('pve.lantern.auto').active);
world.options.battleData.type=26;update();assert(!find('pve.panel'));assert.equal(NativeUI.prototype.isSpeedUpVisible,original);
api.destroy();console.log('PASS PvE-only ball/menu/animation, native 3x unlock/restore, lowest-wave selection, HP, projected outlined arrows, death 2s retention, count, cleanup; no network/game actions');
