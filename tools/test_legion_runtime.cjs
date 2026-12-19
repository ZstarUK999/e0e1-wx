const fs=require('fs'),vm=require('vm'),assert=require('assert');
const context={};vm.createContext(context);vm.runInContext(fs.readFileSync(__dirname+'/../package/plugin_manager/legion_runtime.js','utf8'),context);
(async()=>{
 let requests=0;const own={id:1,members:new Map()},foreign={id:2,name:'other',members:new Map([
  [77,{name:'member',fightPower:999,seasonModulePower:1234567,ascension:{initPower:17760000},job:9,isOnline:false}],
  [78,{ascension:{initPower:0}}],
  [79,{seasonModulePower:20020000}],
 ])};
 const module={legionInfo:own,async sendGetLegionPreview(id,toasts){requests++;assert.equal(id,2);assert.equal(toasts,false);return foreign;}};
 own.members=foreign.members;
 let opens=0;
 const g={ROLE:{id:7,legion:{legionId:1}},UIManager:{ins:{viewParams:{other:{showing:true,cfgId:'LegionInfoUI',ui:{legionInfo:foreign}}},
   async openAwaitLoad(){opens++;this.viewParams.main={showing:true,cfgId:'LegionUI'};}}},
   System:{import:async uri=>uri.includes('module-manager')?{GET_MODULE:()=>module}:uri.endsWith('/base-module.ts')?{ModuleLocalType:{LEGION:1}}:{CommonUICfgId:{LegionUI:1}}}};
 assert.equal(await context.readLegionPerspective(g,null),null);
 assert.equal(opens,0);
 assert.equal((await context.readLegionPerspective(g,'own')).id,'1');
 assert.equal(opens,1);
 const passive=await context.readLegionPerspective(g,null);assert.equal(passive.id,'1');assert.equal(passive.members[0].id,'77');assert.equal(requests,0);
 assert.deepStrictEqual(Array.from(passive.members,m=>m.personalInfluence),[17760000,0,undefined]);
 await assert.rejects(()=>context.readLegionPerspective(g,'2'),/本阴司/);
 module.legionInfo=foreign;
 assert.equal(await context.readLegionPerspective(g,null),null);
 assert.equal(requests,0);
 console.log('PASS own legion UI only');
})().catch(e=>{console.error(e);process.exitCode=1;});
