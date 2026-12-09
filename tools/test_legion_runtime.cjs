const fs=require('fs'),vm=require('vm'),assert=require('assert');
const context={};vm.createContext(context);vm.runInContext(fs.readFileSync(__dirname+'/../package/plugin_manager/legion_runtime.js','utf8'),context);
(async()=>{
 let requests=0;const own={id:1,members:new Map()},foreign={id:2,name:'other',members:new Map([
  [77,{name:'member',fightPower:999,seasonModulePower:1234567,ascension:{initPower:17760000},job:9,isOnline:false}],
  [78,{ascension:{initPower:0}}],
  [79,{seasonModulePower:20020000}],
 ])};
 const module={legionInfo:own,async sendGetLegionPreview(id,toasts){requests++;assert.equal(id,2);assert.equal(toasts,false);return foreign;}};
 const g={UIManager:{ins:{viewParams:{one:{showing:true,cfgId:'LegionInfoUI',ui:{legionInfo:foreign}}}}},System:{import:async uri=>uri.includes('module-manager')?{GET_MODULE:()=>module}:uri.endsWith('/base-module.ts')?{ModuleLocalType:{LEGION:1}}:{}}};
 g.UIManager.ins.viewParams.main={showing:true,cfgId:'LegionMainUI',ui:{module}};
 const passive=await context.readLegionPerspective(g,null);assert.equal(passive.id,'2');assert.equal(passive.members[0].id,'77');assert.equal(requests,0);
 assert.deepStrictEqual(Array.from(passive.members,m=>m.personalInfluence),[17760000,0,undefined]);
 const queried=await context.readLegionPerspective(g,'2');assert.equal(queried.members[0].fightPower,999);assert.equal(module.legionInfo,own);assert.equal(requests,1);
 await assert.rejects(()=>context.readLegionPerspective(g,'0'),/ID/);assert.equal(requests,1);
 g.UIManager.ins.viewParams.one.ui.legionInfo=null;assert.equal(await context.readLegionPerspective(g,null),null,'loading detail must not fall back to own legion');
 g.UIManager.ins.viewParams.one.showing=false;g.UIManager.ins.viewParams.main.showing=false;assert.equal(await context.readLegionPerspective(g,null),null);
 module.sendGetLegionPreview=async()=>null;await assert.rejects(()=>context.readLegionPerspective(g,2),/无法查看/);
 module.sendGetLegionPreview=async()=>({id:2});await assert.rejects(()=>context.readLegionPerspective(g,2),/成员列表/);
 let checks=0;
 module.sendGetLegionPreview=async()=>++checks===1?{id:3}:foreign;
 assert.equal((await context.readLegionPerspective(g,2)).id,'2');assert.equal(checks,2);
 checks=0;module.sendGetLegionPreview=async()=>{checks++;return {id:3,members:new Map()};};
 await assert.rejects(()=>context.readLegionPerspective(g,2),/请求ID=2，返回ID=3，已复核2次/);
 assert.equal(checks,2);
 module.sendGetLegionPreview=async()=>({legion:foreign,seasonScore:100});
 const wrapped=await context.readLegionPerspective(g,2);
 assert.equal(wrapped.id,'2');assert.equal(wrapped.members[0].personalInfluence,17760000);
 module.sendGetLegionPreview=async()=>({legion:{id:3,members:new Map()},seasonScore:100});
 await assert.rejects(()=>context.readLegionPerspective(g,2),/请求ID=2，返回ID=3/);
 module.sendGetLegionPreview=async()=>({legion:null,seasonScore:0});
 await assert.rejects(()=>context.readLegionPerspective(g,2),/不存在或当前账号无法查看/);
 module.sendGetLegionPreview=async()=>({unknown:1});
 await assert.rejects(()=>context.readLegionPerspective(g,2),/返回结构异常.*unknown/);
 console.log('PASS legion preview, passive capture, validation, denied/missing data and own-legion isolation');
})().catch(e=>{console.error(e);process.exitCode=1;});
