import asyncio
import json
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
import websockets

from package.devtools.constants import MINIAPP_LOCATION_PROBE
from package.devtools.engine import DebugEngine
from package.devtools.protocol_codec import unwrap_debug_message_data
from package.devtools.third_party import wmpf_debug_pb2 as proto


def test_wechat_proxy_routes_only_the_verified_miniapp():
    target = 'wx6d5e82c174635a48'
    foreign = 'wx0000000000000001'

    def result(packet):
        reply = proto.WARemoteDebug_ChromeDevtoolsResult(payload=json.dumps(packet))
        return proto.WARemoteDebug_DebugMessage(
            category='chromeDevtoolsResult', data=reply.SerializeToString()).SerializeToString()

    async def receive_command(socket):
        raw = await asyncio.wait_for(socket.recv(), timeout=2)
        packet = proto.WARemoteDebug_DebugMessage.FromString(raw)
        return json.loads(unwrap_debug_message_data(packet)['data']['payload'])

    async def identify(socket, appid):
        command = await receive_command(socket)
        assert command['params']['expression'] == MINIAPP_LOCATION_PROBE
        address = f'https://servicewechat.com/{appid}/65/page-frame.html'
        await socket.send(result({'id': command['id'], 'result': {'result': {'value': address}}}))

    async def run():
        options = SimpleNamespace(debug_port=0, cdp_port=0, target_miniapp=target,
                                  miniapp_disconnect_grace_seconds=0)
        engine = DebugEngine(options, Mock())
        target_ready = asyncio.Event()
        offline = asyncio.Event()

        def update(state):
            if state['miniapp']:
                target_ready.set()
            else:
                offline.set()

        engine.on_status_change(update)
        engine.debug_srv = await engine._start_debug_server()
        engine.proxy_srv = await engine._start_proxy_server()
        debug_url = f'ws://127.0.0.1:{engine.debug_srv.sockets[0].getsockname()[1]}'
        proxy_url = f'ws://127.0.0.1:{engine.proxy_srv.sockets[0].getsockname()[1]}'
        try:
            async with websockets.connect(debug_url) as other, websockets.connect(debug_url) as game:
                await identify(other, foreign)
                assert not target_ready.is_set()
                await identify(game, target)
                await asyncio.wait_for(target_ready.wait(), timeout=2)
                offline.clear()
                epoch = engine.status['miniapp_epoch']
                async with websockets.connect(proxy_url) as client:
                    async with websockets.connect(debug_url) as newcomer:
                        request = {'id': 15, 'method': 'Runtime.enable'}
                        await client.send(json.dumps(request))
                        assert await receive_command(game) == request
                        with pytest.raises(TimeoutError):
                            await asyncio.wait_for(other.recv(), timeout=0.05)
                        await other.send(result({'id': 15, 'result': {'wrong': True}}))
                        await newcomer.send(result({'method': 'Runtime.executionContextsCleared'}))
                        correct = {'id': 15, 'result': {'ok': True}}
                        await game.send(result(correct))
                        assert json.loads(await asyncio.wait_for(client.recv(), timeout=2)) == correct
                        assert engine.status['miniapp_epoch'] == epoch
                        assert not offline.is_set()
                        await game.close()
                        await asyncio.wait_for(client.wait_closed(), timeout=2)
                        await asyncio.wait_for(offline.wait(), timeout=2)
                target_ready.clear()
                async with websockets.connect(debug_url) as replacement:
                    await identify(replacement, target)
                    await asyncio.wait_for(target_ready.wait(), timeout=2)
                    assert engine.status['miniapp_epoch'] == epoch + 1
        finally:
            await engine.stop()

    asyncio.run(run())
