"""Streaming framing, fallback, cancellation and state validation without speakers."""
import asyncio
import json
import struct
import threading
from unittest.mock import patch

import httpx
import pytest

from package.plugin_manager.voice_config import default_voice, validate_voice
from package.plugin_manager import voice_runtime as runtime


@pytest.mark.parametrize('url', ['https://127.0.0.1:8765', 'http://example.com', 'http://localhost:abc',
                                'http://user:pass@localhost:8765', 'http://localhost/other'])
def test_address_rejects_invalid_or_nonlocal_endpoints(url):
    with pytest.raises(ValueError): validate_voice({'server_url': url})


def test_defaults_and_legacy_settings_enable_local_qwen_and_windows_fallback():
    config = validate_voice({'voice':'zh-CN-XiaoyiNeural', 'pitch':55})
    assert config['engine']=='qwen' and config['windows_fallback']
    assert config['server_url']=='http://127.0.0.1:8765' and config['pitch']==55


def test_qwen_frame_parser_handles_network_boundaries_and_checks_completion():
    async def scenario():
        original = httpx.AsyncClient
        pcm = b'\x10\x00' * 100
        framed = struct.pack('!I',len(pcm)) + pcm + struct.pack('!I',0)
        class Body(httpx.AsyncByteStream):
            async def __aiter__(self):
                for index in range(0,len(framed),3): yield framed[index:index+3]
        def respond(request):
            assert request.url.path=='/v1/audio/speech'
            payload=json.loads(request.content)
            assert payload['temperature']==.6 and payload['top_p']==.85 and payload['do_sample'] is False
            return httpx.Response(200, headers={'X-Audio-Format':'pcm-s16le-24000-mono'}, stream=Body())
        def client(**kwargs): return original(transport=httpx.MockTransport(respond), **kwargs)
        with patch('httpx.AsyncClient',client):
            config=dict(default_voice(),qwen_temperature=.6,qwen_top_p=.85,qwen_do_sample=False)
            assert b''.join([x async for x in runtime.qwen_pcm('测试',config)])==pcm
            framed = framed[:-4]
            with pytest.raises(RuntimeError,match='中断'):
                _ = [x async for x in runtime.qwen_pcm('测试',config)]
    asyncio.run(scenario())


@pytest.mark.parametrize('key,value', [('qwen_temperature',0),('qwen_temperature',2.1),
    ('qwen_temperature',True),('qwen_temperature',float('nan')),('qwen_temperature',float('inf')),
    ('qwen_top_p',0),('qwen_top_p',1.1),('qwen_top_p','0.8'),('qwen_do_sample',1)])
def test_sampling_rejects_invalid_values(key,value):
    with pytest.raises(ValueError): validate_voice({key:value})


def test_sampling_defaults_preserve_previous_behavior():
    config=validate_voice({'qwen_speaker':'Vivian'})
    assert (config['qwen_temperature'],config['qwen_top_p'],config['qwen_do_sample'])==(.9,1.0,True)


class Output:
    active = 0
    closed = []
    data = []
    def __init__(self,*args):
        Output.active += 1
        assert Output.active == 1, 'fallback and previous stream must not overlap'
        self.finished = False
    async def put(self,pcm): Output.data.append(pcm)
    async def close(self,abort=False):
        if not self.finished:
            Output.active -= 1; Output.closed.append(abort); self.finished=True


@pytest.mark.parametrize('partial', [False, True])
def test_qwen_failure_falls_back_once_and_joins_previous_output(partial):
    async def bad(*args):
        if partial: yield b'qwen'
        raise ConnectionError('offline')
    async def windows(*args): yield b'windows'
    async def scenario():
        Output.closed=[];Output.data=[]
        with patch.object(runtime,'qwen_pcm',bad), patch.object(runtime,'windows_pcm',windows), patch.object(runtime,'PCMOutput',Output):
            assert await runtime.speak('测试', default_voice(), threading.Event())
        assert Output.data == ([b'qwen'] if partial else []) + [b'windows']
        assert Output.closed == ([True] if partial else []) + [False]
    asyncio.run(scenario())


def test_first_audio_timeout_triggers_fallback():
    async def slow(*args):
        await asyncio.sleep(10)
        yield b'late'
    async def windows(*args): yield b'fallback'
    async def scenario():
        with patch.object(runtime,'qwen_pcm',slow),patch.object(runtime,'windows_pcm',windows),patch.object(runtime,'PCMOutput',Output):
            assert await asyncio.wait_for(runtime.speak('测试',dict(default_voice(),first_audio_timeout=.02),threading.Event()),1)
    asyncio.run(scenario())


def test_stale_alert_is_dropped_before_first_audio_and_before_fallback():
    async def pcm(*args): yield b'pcm0'
    async def invalid(): return False
    async def scenario():
        with patch.object(runtime,'qwen_pcm',pcm),patch.object(runtime,'PCMOutput',side_effect=AssertionError('stale playback')):
            assert not await runtime.speak('过期',default_voice(),threading.Event(),before_play=invalid)
    asyncio.run(scenario())


def test_cancellation_never_starts_windows_fallback():
    entered=asyncio.Event()
    async def slow(*args):
        entered.set(); await asyncio.sleep(10); yield b'late'
    async def forbidden(*args):
        raise AssertionError('cancelled requests must not fallback')
        yield
    async def scenario():
        with patch.object(runtime,'qwen_pcm',slow), patch.object(runtime,'windows_pcm',forbidden):
            job=asyncio.create_task(runtime.speak('取消',default_voice(),threading.Event()))
            await entered.wait();job.cancel()
            with pytest.raises(asyncio.CancelledError): await job
    asyncio.run(scenario())


def test_fallback_disabled_propagates_service_error():
    async def bad(*args):
        raise ConnectionError('offline')
        yield
    async def scenario():
        with patch.object(runtime,'qwen_pcm',bad):
            with pytest.raises(ConnectionError):
                await runtime.speak('测试',dict(default_voice(),windows_fallback=False),threading.Event())
    asyncio.run(scenario())


def test_scope_stop_returns_without_cancelling_queue_or_falling_back():
    async def pcm(*args): yield b'pcm0'
    async def scenario():
        stop=threading.Event();stop.set()
        with patch.object(runtime,'qwen_pcm',pcm),patch.object(runtime,'PCMOutput',side_effect=AssertionError('stopped output')):
            assert not await runtime.speak('已过期',default_voice(),stop)
    asyncio.run(scenario())


def test_output_keeps_one_device_stream_and_joins_on_stop():
    writes=[];opens=[]
    class Stream:
        def __init__(self,**kw): opens.append(kw)
        def __enter__(self): return self
        def __exit__(self,*args): pass
        def write(self,pcm): writes.append(bytes(pcm))
        def abort(self): pass
    async def scenario():
        with patch.object(runtime,'resolve_output',return_value=13), patch('sounddevice.query_devices',return_value={'default_samplerate':48000,'max_output_channels':2}),patch('sounddevice.RawOutputStream',Stream):
            stop=threading.Event();output=runtime.PCMOutput('CABLE Input',stop)
            for _ in range(3): await output.put(b'\x10\x00'*2400)
            await output.close()
            assert not output.thread.is_alive()
            assert len(opens)==1 and opens[0]['device']==13 and sum(map(len,writes))==57600
    asyncio.run(scenario())


def test_edge_decoder_accepts_arbitrary_mp3_fragments():
    from pathlib import Path
    import miniaudio
    sample=Path(__file__).resolve().parents[2]/'meeting-speaker/reference/style-preview.mp3'
    if not sample.exists(): pytest.skip('demo sample unavailable')
    data=sample.read_bytes();decoder=runtime.EdgeDecoder();chunks=[];first=None
    for offset in range(0,len(data),137):
        pcm=decoder.decode(data[offset:offset+137])
        if pcm and first is None: first=offset
        chunks.append(pcm)
    chunks.append(decoder.decode(b'',final=True))
    decoded=b''.join(chunks)
    assert first<len(data)//2 and len(decoded)>24000 and len(decoded)%2==0


@pytest.mark.parametrize('finish', ['complete', 'stale', 'timeout', 'cancel'])
def test_stream_iteration_and_cleanup_stay_in_the_owning_task(finish):
    async def scenario():
        owner=asyncio.current_task();closed=[];entered=asyncio.Event()
        async def source(*args):
            # HTTP/AnyIO context managers can be suspended across yields.
            assert asyncio.current_task() is owner
            try:
                entered.set()
                if finish in ('timeout','cancel'):
                    await asyncio.sleep(10)
                yield b'first0'
                assert asyncio.current_task() is owner
                await asyncio.sleep(.001)
                yield b'second'
            finally:
                assert asyncio.current_task() is owner
                closed.append(True)
        async def windows(*args): yield b'fallback'
        async def before(): return finish!='stale'
        async def run():
            nonlocal owner
            owner=asyncio.current_task()
            return await runtime.speak('测试',dict(default_voice(),first_audio_timeout=.02),
                threading.Event(),before_play=before)
        with patch.object(runtime,'qwen_pcm',source),patch.object(runtime,'windows_pcm',windows),patch.object(runtime,'PCMOutput',Output):
            if finish=='cancel':
                job=asyncio.create_task(run());await entered.wait();job.cancel()
                with pytest.raises(asyncio.CancelledError): await job
            else:
                assert await run() == (finish!='stale')
        assert closed==[True]
    asyncio.run(scenario())


@pytest.mark.parametrize('finish', ['complete', 'stale', 'timeout', 'cancel', 'truncated'])
def test_real_http_stream_cleanup_has_no_abandoned_generators(finish,monkeypatch):
    import gc
    import sys
    unraisable=[]
    monkeypatch.setattr(sys,'unraisablehook',unraisable.append)
    async def scenario():
        loop=asyncio.get_running_loop();errors=[];handlers=set();entered=asyncio.Event()
        loop.set_exception_handler(lambda loop,context:errors.append(context))
        async def handler(reader,writer):
            handlers.add(asyncio.current_task())
            try:
                headers=await reader.readuntil(b'\r\n\r\n')
                length=next(int(line.split(b':',1)[1]) for line in headers.split(b'\r\n') if line.lower().startswith(b'content-length:'))
                await reader.readexactly(length)
                entered.set()
                if finish in ('timeout','cancel'):
                    await asyncio.sleep(10)
                writer.write(b'HTTP/1.0 200 OK\r\nX-Audio-Format: pcm-s16le-24000-mono\r\n\r\n')
                for _ in range(2):
                    writer.write(struct.pack('!I',200)+b'\x10\x00'*100)
                    await writer.drain();await asyncio.sleep(.01)
                if finish!='truncated': writer.write(struct.pack('!I',0))
                await writer.drain()
            except (ConnectionError,asyncio.IncompleteReadError):
                pass
            finally:
                writer.close()
                try: await writer.wait_closed()
                except ConnectionError: pass
                handlers.discard(asyncio.current_task())
        async def windows(*args): yield b'windows'
        async def before(): return finish!='stale'
        server=await asyncio.start_server(handler,'127.0.0.1',0)
        port=server.sockets[0].getsockname()[1]
        config=dict(default_voice(),server_url=f'http://127.0.0.1:{port}',first_audio_timeout=.05 if finish=='timeout' else 3)
        try:
            with patch.object(runtime,'windows_pcm',windows),patch.object(runtime,'PCMOutput',Output):
                job=asyncio.create_task(runtime.speak('测试',config,threading.Event(),before_play=before))
                if finish=='cancel':
                    await entered.wait();job.cancel()
                    with pytest.raises(asyncio.CancelledError): await job
                else:
                    assert await asyncio.wait_for(job,2)==(finish!='stale')
        finally:
            server.close();await server.wait_closed()
            remaining=list(handlers)
            for task in remaining: task.cancel()
            await asyncio.gather(*remaining,return_exceptions=True)
        for _ in range(3):
            gc.collect();await asyncio.sleep(.02)
        assert not errors,errors
        assert not unraisable,[str(item.exc_value) for item in unraisable]
    asyncio.run(scenario())


def test_silent_qwen_after_name_is_aborted_and_windows_replays_full_sentence():
    from package.plugin_manager.voice_pcm_guard import SpeechStreamError
    async def silent(*args):
        yield b'\xe8\x03'*15360  # 0.64s of audible "name"
        for _ in range(100):
            yield b'\x18\x00'*15360  # Continuous low noise seen with 渡湫.
    words=[]
    async def windows(text,config):
        words.append(text);yield b'windows'
    async def scenario():
        Output.closed=[];Output.data=[]
        text='渡湫，渡湫，有一亿两千三百万战力向你潜行'
        with patch.object(runtime,'qwen_pcm',silent),patch.object(runtime,'windows_pcm',windows),patch.object(runtime,'PCMOutput',Output):
            assert await runtime.speak(text,default_voice(),threading.Event())
        assert words==[text] and Output.closed==[True,False]
        assert len(Output.data)<10  # Stop before all 100 silent chunks.
    asyncio.run(scenario())


def test_qwen_explicit_error_frame_reports_reason():
    async def scenario():
        original=httpx.AsyncClient
        message=json.dumps({'error':'连续静音超限'},ensure_ascii=False).encode()
        body=struct.pack('!II',0xFFFFFFFF,len(message))+message
        def respond(request):
            return httpx.Response(200,headers={'X-Audio-Format':'pcm-s16le-24000-mono'},content=body)
        def client(**kwargs):return original(transport=httpx.MockTransport(respond),**kwargs)
        with patch('httpx.AsyncClient',client),pytest.raises(RuntimeError,match='连续静音超限'):
            _=[x async for x in runtime.qwen_pcm('测试',default_voice())]
    asyncio.run(scenario())
