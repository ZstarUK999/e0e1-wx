"""Lightweight TTS clients. Qwen weights and torch live only in the demo server."""
from __future__ import annotations

import asyncio
import json
import logging
import os
import queue
import struct
import subprocess
import tempfile
import threading
import time
import wave
from pathlib import Path

from .voice_audio import resolve_output
from .voice_pcm_guard import PCMGuard

LOG = logging.getLogger('plugin_manager')


class PlaybackStopped(Exception):
    """A battlefield scope ended; the queue itself should remain alive."""


async def qwen_pcm(text, config):
    import httpx
    from .voice_connection_cleanup import install_connection_cleanup
    install_connection_cleanup(asyncio.get_running_loop())
    timeout = config['first_audio_timeout']
    async with httpx.AsyncClient(trust_env=False, timeout=httpx.Timeout(timeout, connect=min(timeout, 1))) as client:
        async with client.stream('POST', config['server_url'] + '/v1/audio/speech', json=dict(
                text=text, speaker=config['qwen_speaker'], instruction=config['qwen_instruction'],
                temperature=config['qwen_temperature'], top_p=config['qwen_top_p'],
                do_sample=config['qwen_do_sample'])) as response:
            response.raise_for_status()
            if response.headers.get('X-Audio-Format') != 'pcm-s16le-24000-mono':
                raise ValueError('Qwen 服务音频协议不兼容')
            pending = bytearray()
            completed = False
            byte_stream = response.aiter_bytes()
            try:
                async for data in byte_stream:
                    if completed:
                        raise ValueError('Qwen 结束帧后存在多余数据')
                    pending.extend(data)
                    while len(pending) >= 4:
                        size = struct.unpack('!I', pending[:4])[0]
                        if size == 0xFFFFFFFF:
                            if len(pending) < 8:
                                break
                            error_size = struct.unpack('!I', pending[4:8])[0]
                            if error_size > 8192:
                                raise ValueError('Qwen 错误帧长度无效')
                            if len(pending) < 8 + error_size:
                                break
                            detail = json.loads(pending[8:8+error_size])
                            raise RuntimeError('Qwen 生成异常：' + str(detail.get('error', '未完成')))
                        if size == 0:
                            if len(pending) != 4:
                                raise ValueError('Qwen 结束帧后存在多余数据')
                            pending.clear()
                            completed = True
                            break
                        if size > 2_000_000 or size % 2:
                            raise ValueError('Qwen 音频帧长度无效')
                        if len(pending) < size + 4:
                            break
                        pcm = bytes(pending[4:size+4])
                        del pending[:size+4]
                        yield pcm
                if not completed:
                    raise RuntimeError('Qwen 音频流意外中断，未收到结束帧')
            finally:
                # Close the transport before unwinding nested iterators, while
                # their owning task is still running, rather than leaving GC
                # to finalize HTTPX/httpcore in another task after loop shutdown.
                try:
                    await response.aclose()
                finally:
                    await byte_stream.aclose()


class EdgeDecoder:
    def __init__(self):
        import av
        self.codec = av.CodecContext.create('mp3', 'r')
        self.resampler = av.AudioResampler(format='s16', layout='mono', rate=24000)

    def decode(self, data, final=False):
        frames = []
        for packet in self.codec.parse(data):
            frames.extend(self.codec.decode(packet))
        if final:
            frames.extend(self.codec.decode(None))
        pcm = []
        for frame in frames:
            for result in self.resampler.resample(frame):
                pcm.append(bytes(result.planes[0])[:result.samples*2])
        if final:
            for result in self.resampler.resample(None):
                pcm.append(bytes(result.planes[0])[:result.samples*2])
        return b''.join(pcm)


async def edge_pcm(text, config):
    import edge_tts
    from .voice_connection_cleanup import install_connection_cleanup
    install_connection_cleanup(asyncio.get_running_loop())
    decoder = EdgeDecoder()
    request = edge_tts.Communicate(text, config['voice'], rate=f"{config['rate']:+d}%",
        pitch=f"{config['pitch']:+d}Hz")
    byte_stream = request.stream()
    try:
        async for chunk in byte_stream:
            if chunk['type'] == 'audio':
                pcm = decoder.decode(chunk['data'])
                if pcm:
                    yield pcm
    finally:
        await byte_stream.aclose()
    pcm = decoder.decode(b'', final=True)
    if pcm:
        yield pcm


async def windows_pcm(text, config):
    if os.name != 'nt':
        raise RuntimeError('Windows 语音仅支持 Windows')
    with tempfile.TemporaryDirectory(prefix='windows-tts-') as folder:
        folder = Path(folder)
        request = folder / 'request.json'
        destination = folder / 'speech.wav'
        request.write_text(json.dumps(dict(text=text, voice=config['windows_voice'],
            rate=config['windows_rate'], output=str(destination)), ensure_ascii=False), encoding='utf-8')
        # Data stays in JSON; user text is never interpolated into shell code.
        process = await asyncio.create_subprocess_exec('powershell.exe', '-NoProfile', '-NonInteractive',
            '-ExecutionPolicy', 'Bypass', '-File', str(Path(__file__).with_name('voice_windows.ps1')),
            '-RequestPath', str(request), stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
            creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
        try:
            output, error = await asyncio.wait_for(process.communicate(), 15)
            if process.returncode:
                raise RuntimeError('Windows 本地语音失败：' + error.decode('utf-8', errors='replace')[-800:])
            import miniaudio
            decoded = miniaudio.decode_file(str(destination), output_format=miniaudio.SampleFormat.SIGNED16,
                nchannels=1, sample_rate=24000)
            yield decoded.samples.tobytes()
        finally:
            if process.returncode is None:
                process.kill()
                await process.wait()


class PCMOutput:
    """One device stream per utterance, with a bounded producer/consumer queue."""
    def __init__(self, selection, stop):
        self.selection, self.stop = selection, stop
        self.queue = queue.Queue(maxsize=8)
        self.abort = threading.Event()
        self.error = None
        self.thread = threading.Thread(target=self._run, daemon=True)
        self.thread.start()

    def _run(self):
        written = 0
        try:
            import miniaudio
            import sounddevice as sd
            device = resolve_output(self.selection)
            info = sd.query_devices(device, 'output')
            rate, channels = int(info['default_samplerate']), min(2, info['max_output_channels'])
            LOG.info('语音播放[设备] requested=%s index=%s name=%s sample_rate=%s channels=%s',
                     self.selection,device,info.get('name','unknown'),rate,channels)
            with sd.RawOutputStream(device=device, samplerate=rate, channels=channels,
                    dtype='int16', latency='low') as stream:
                while not self.stop.is_set() and not self.abort.is_set():
                    try:
                        pcm = self.queue.get(timeout=.05)
                    except queue.Empty:
                        continue
                    if pcm is None:
                        return
                    decoded = miniaudio.convert_frames(miniaudio.SampleFormat.SIGNED16, 1, 24000,
                        pcm, miniaudio.SampleFormat.SIGNED16, channels, rate)
                    step = max(1, rate // 50) * channels * 2
                    for offset in range(0, len(decoded), step):
                        if self.stop.is_set() or self.abort.is_set():
                            stream.abort()
                            return
                        stream.write(decoded[offset:offset+step])
                        written += len(decoded[offset:offset+step])
                stream.abort()
        except Exception as exc:
            self.error = exc
            LOG.exception('语音播放[失败] output=%s written_bytes=%s',self.selection,written)
        finally:
            LOG.info('语音播放[线程结束] output=%s written_bytes=%s stopped=%s aborted=%s error=%s',
                     self.selection,written,self.stop.is_set(),self.abort.is_set(),self.error)

    async def put(self, pcm):
        while True:
            if self.error:
                raise self.error
            if self.stop.is_set() or self.abort.is_set():
                raise PlaybackStopped()
            try:
                self.queue.put_nowait(pcm)
                return
            except queue.Full:
                await asyncio.sleep(.01)

    async def close(self, abort=False):
        if abort:
            self.abort.set()
        elif self.thread.is_alive():
            await self.put(None)
        await asyncio.to_thread(self.thread.join)
        if self.error:
            raise self.error


async def speak(text, config, stop, *, before_play=None, status=None):
    """Stream primary speech; on failure fully stop it before Windows replays."""
    engine = config['engine']
    sources = {'qwen': qwen_pcm, 'windows': windows_pcm, 'edge_stream': edge_pcm}
    async def attempt(source, label):
        output = None
        iterator = source(text, config).__aiter__()
        started = time.monotonic()
        deadline = started + (15 if label == 'windows' else config['first_audio_timeout'])
        emitted = False
        chunk_count = pcm_bytes = 0
        LOG.info('语音合成[开始] engine=%s output=%s server=%s speaker=%s text=%s',
                 label,config['output_device'],config.get('server_url') if label=='qwen' else '-',
                 config.get('qwen_speaker') if label=='qwen' else config.get('windows_voice') if label=='windows' else config.get('voice'),text)
        guard = PCMGuard(text) if label == 'qwen' else None
        utterance_deadline = started + (max(15, guard.max_seconds) if guard else 120)
        try:
            while True:
                try:
                    limit = max(.001, deadline-time.monotonic()) if not emitted else 5
                    limit = min(limit, max(.001, utterance_deadline-time.monotonic()))
                    # wait_for(coroutine) creates a fresh task on every chunk.
                    # Stateful HTTP/AnyIO contexts must enter, resume and close
                    # in the same task. Python 3.11 timeout cancels this task.
                    async with asyncio.timeout(limit):
                        pcm = await anext(iterator)
                except StopAsyncIteration:
                    break
                if stop.is_set():
                    raise PlaybackStopped()
                if not pcm:
                    continue
                if guard:
                    guard.feed(pcm)
                if not emitted:
                    if before_play and not await before_play():
                        LOG.info('语音合成[丢弃] engine=%s；首段已生成但战场事件失效',label)
                        return False
                    output = PCMOutput(config['output_device'], stop)
                    emitted = True
                    LOG.info('语音合成[首段] engine=%s elapsed=%.3fs bytes=%s',label,time.monotonic()-started,len(pcm))
                    if status:
                        status(f'{label} 首段 {time.monotonic()-started:.2f} 秒；正在播放：{text}')
                await output.put(pcm)
                chunk_count += 1; pcm_bytes += len(pcm)
            if not emitted:
                raise RuntimeError('语音服务未返回音频')
            await output.close()
            output = None
            LOG.info('语音播放[完成] engine=%s chunks=%s audio=%.2fs elapsed=%.3fs output=%s',
                     label,chunk_count,pcm_bytes/48000,time.monotonic()-started,config['output_device'])
            return True
        finally:
            try:
                await iterator.aclose()
            finally:
                if output:
                    # Always join before fallback or the next queued utterance starts.
                    try:
                        await output.close(abort=True)
                    except Exception:
                        LOG.exception('语音输出清理失败')
    try:
        return await attempt(sources[engine], engine)
    except PlaybackStopped:
        return False
    except asyncio.CancelledError:
        raise
    except Exception as exc:
        if stop.is_set():
            return False
        if engine == 'windows' or not config['windows_fallback']:
            raise
        reason = str(exc).strip() or type(exc).__name__
        LOG.warning('%s 语音失败，使用 Windows 兜底：%s', engine, reason)
        if status:
            status(f'{engine} 异常（{reason[:120]}），Windows 兜底播报：{text}')
        try:
            return await attempt(windows_pcm, 'windows')
        except PlaybackStopped:
            return False


async def check_server(config):
    import httpx
    async with httpx.AsyncClient(trust_env=False, timeout=2) as client:
        response = await client.get(config['server_url'] + '/health')
        response.raise_for_status()
        data = response.json()
        if data.get('protocol') != 'pcm-s16le-framed-v1':
            raise ValueError('该地址不是兼容的 Qwen 服务')
        return data
