import asyncio
import json
import subprocess
from types import SimpleNamespace

from package.plugin_manager.runtime import PluginRuntime
from package.plugin_manager.season_insight import _MetadataWriter
from package.plugin_manager.transport import PluginTransport


def test_late_activity_write_cannot_overwrite_newer_rating(tmp_path):
    path = tmp_path / 'season.json'
    writer = _MetadataWriter(path)
    writer.write(2, '{"rating":2}')
    writer.write(1, '{"rating":1}')
    assert json.loads(path.read_text()) == {'rating': 2}
    assert list(tmp_path.iterdir()) == [path]


def test_poll_snapshot_invalidates_on_revision_and_store_change():
    store = SimpleNamespace(revision=0, snapshot=lambda: {'daily': {}})
    runtime = SimpleNamespace(window=SimpleNamespace(store=store))
    original = PluginRuntime._poll_config(runtime)
    assert PluginRuntime._poll_config(runtime) is original
    store.revision += 1
    changed = PluginRuntime._poll_config(runtime)
    assert changed is not original
    runtime.window.store = SimpleNamespace(revision=1, snapshot=lambda: {'daily': {}})
    assert PluginRuntime._poll_config(runtime) is not changed


def test_wechat_readers_reuse_source_and_recover_after_context_reset():
    expressions = []
    async def evaluate(expression, context, timeout_ms):
        expressions.append(expression)
        return {'__readerMissing': True} if len(expressions) == 3 else {}
    async def run():
        transport = object.__new__(PluginTransport)
        transport.context_id = 5
        transport._evaluate = evaluate
        for _ in range(3):
            await transport.season_capture()
    asyncio.run(run())
    assert len(expressions) == 4
    assert len(expressions[1]) < 1000
    assert expressions[0] == expressions[3]
    script = """
    const assert=require('node:assert/strict'),vm=require('node:vm');
    const expressions=JSON.parse(require('fs').readFileSync(0,'utf8'));
    class Isolate { send() {} }
    const ctx=vm.createContext({System:{import:async()=>({Isolate})},seasonModule:{}});
    (async()=>{
      for(const [index,source] of expressions.entries()){
        if(index===2)vm.runInContext('delete globalThis.__e0e1InsightReader',ctx);
        const value=await vm.runInContext(source,ctx);
        if(index===2)assert.equal(value.__readerMissing,true);
        else {assert.equal(value.status.installed,true);assert.equal(value.roster,null);}
      }
    })().catch(e=>{console.error(e);process.exitCode=1;});
    """
    subprocess.run(['node', '-e', script], input=json.dumps(expressions), text=True, check=True)
