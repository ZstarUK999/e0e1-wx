"""Disk-cached PCM clips; generation is online, alert assembly and playback are local."""
from __future__ import annotations

import asyncio
import hashlib
import json
import tempfile
import threading
import time
import wave
from pathlib import Path


def audio_profile(config):
    return {key: config[key] for key in ('voice', 'rate', 'pitch')}


def output_devices():
    import sounddevice as sd
    apis = sd.query_hostapis()
    return [dict(index=i, name=d['name'], api=apis[d['hostapi']]['name'],
                 label=f"{d['name']} [{apis[d['hostapi']]['name']}]")
            for i, d in enumerate(sd.query_devices()) if d['max_output_channels'] > 0]


def resolve_output(selection):
    candidates = [d for d in output_devices() if d['label'] == selection or d['name'] == selection or
                  (selection == 'CABLE Input' and d['name'].lower().startswith('cable input'))]
    if not candidates:
        raise RuntimeError('未找到输出设备 ' + selection + '，请安装虚拟声卡或刷新设备；不会自动改用扬声器')
    priority = {'Windows WASAPI': 0, 'Windows DirectSound': 1, 'MME': 2}
    return min(candidates, key=lambda d: priority.get(d['api'], 9))['index']


class ClipCache:
    def __init__(self, root):
        self.root = Path(root)
        self._lock = asyncio.Lock()
        self._next_request = 0.0

    def path(self, fragment, config):
        identity = dict(version=1, profile=audio_profile(config), kind=fragment[0], text=fragment[1])
        digest = hashlib.sha256(json.dumps(identity, ensure_ascii=False, sort_keys=True).encode('utf-8')).hexdigest()
        return self.root / (digest + '.wav')

    def read(self, path):
        with wave.open(str(path), 'rb') as stream:
            if (stream.getnchannels(), stream.getsampwidth(), stream.getframerate()) != (1, 2, 24000):
                raise ValueError('缓存音频格式无效，请重新预生成')
            data = stream.readframes(stream.getnframes())
            if not data or len(data) != stream.getnframes() * 2:
                raise ValueError('缓存音频不完整，请重新预生成')
            return data

    def exists(self, fragment, config):
        path = self.path(fragment, config)
        if not path.is_file():
            return False
        try:
            self.read(path)
            return True
        except (OSError, ValueError, EOFError, wave.Error):
            return False

    async def ensure(self, fragment, config):
        async with self._lock:
            if self.exists(fragment, config):
                return self.path(fragment, config)
            import edge_tts
            import miniaudio
            from .voice_connection_cleanup import install_connection_cleanup
            install_connection_cleanup(asyncio.get_running_loop())
            self.root.mkdir(parents=True, exist_ok=True)
            for attempt in range(3):
                await asyncio.sleep(max(0, self._next_request - time.monotonic()))
                self._next_request = time.monotonic() + 4.0
                try:
                    with tempfile.TemporaryDirectory(prefix='voice-', dir=self.root) as temporary:
                        mp3 = Path(temporary) / 'clip.mp3'
                        await asyncio.wait_for(edge_tts.Communicate(
                            fragment[2], config['voice'], rate=f"{config['rate']:+d}%",
                            pitch=f"{config['pitch']:+d}Hz").save(str(mp3)), timeout=45)
                        decoded = await asyncio.to_thread(miniaudio.decode_file, str(mp3),
                            output_format=miniaudio.SampleFormat.SIGNED16, nchannels=1, sample_rate=24000)
                        samples = decoded.samples
                        if not samples:
                            raise ValueError('语音服务未返回有效音频')
                        # Trim only leading/trailing silence, retaining 10ms around the speech.
                        threshold = max(50, max(abs(v) for v in samples) * .008)
                        first = next((i for i, v in enumerate(samples) if abs(v) > threshold), 0)
                        last = next((len(samples)-i for i, v in enumerate(reversed(samples)) if abs(v) > threshold), len(samples))
                        pcm = samples[max(0, first-240):min(len(samples), last+240)].tobytes()
                        wav = Path(temporary) / 'clip.wav'
                        with wave.open(str(wav), 'wb') as stream:
                            stream.setnchannels(1); stream.setsampwidth(2); stream.setframerate(24000)
                            stream.writeframes(pcm)
                        wav.replace(self.path(fragment, config))
                    return self.path(fragment, config)
                except asyncio.CancelledError:
                    raise
                except Exception:
                    if attempt == 2:
                        raise
                    self._next_request = time.monotonic() + (8 * 2**attempt)

    def assemble(self, fragments, config):
        import array
        pcm = bytearray()
        for fragment in fragments:
            if not self.exists(fragment, config):
                raise RuntimeError('缺少预生成语音：' + fragment[1] + '；请在语音配置中预生成')
            clip = array.array('h')
            clip.frombytes(self.read(self.path(fragment, config)))
            # A 3ms edge fade reduces clicks when splicing independently generated clips.
            fade = min(72, len(clip) // 2)
            for i in range(fade):
                clip[i] = int(clip[i] * i / fade)
                clip[-i-1] = int(clip[-i-1] * i / fade)
            pcm.extend(clip.tobytes())
            if fragment[0] != 'number':
                pcm.extend(bytes(240 * 2))
        return bytes(pcm)


def play_pcm(pcm, selection, stop: threading.Event):
    import miniaudio
    import sounddevice as sd
    if stop.is_set():
        return
    device = resolve_output(selection)
    info = sd.query_devices(device, 'output')
    rate, channels = int(info['default_samplerate']), min(2, info['max_output_channels'])
    decoded = miniaudio.convert_frames(miniaudio.SampleFormat.SIGNED16, 1, 24000, pcm,
        miniaudio.SampleFormat.SIGNED16, channels, rate)
    step = max(1, rate // 50) * channels * 2
    with sd.RawOutputStream(device=device, samplerate=rate, channels=channels, dtype='int16', latency='low') as stream:
        for offset in range(0, len(decoded), step):
            if stop.is_set():
                stream.abort()
                return
            stream.write(decoded[offset:offset + step])


async def play(pcm, config, stop):
    job = asyncio.create_task(asyncio.to_thread(play_pcm, pcm, config['output_device'], stop))
    try:
        await asyncio.shield(job)
    except asyncio.CancelledError:
        stop.set()
        try:
            await asyncio.shield(job)
        except Exception:
            pass
        raise
