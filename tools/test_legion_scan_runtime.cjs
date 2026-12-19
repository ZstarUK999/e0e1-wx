const fs=require('fs'),vm=require('vm'),assert=require('assert/strict');
const ctx=vm.createContext({});vm.runInContext(fs.readFileSync(__dirname+'/../package/plugin_manager/legion_runtime.js','utf8'),ctx);
// 旧桥接和扫描器均不能再用运行时导出发起搜索或批量请求。
for(const method of ['scanLegionPlayer','scanLegionPlayers','searchScanLegion','readLegionPlayerDetails','readLegionPlayerDetailsBatch']){
  assert.equal(ctx[method],undefined,method);
}
assert.equal(typeof ctx.readLegionPerspective,'function');
console.log('PASS retired scan endpoints');
