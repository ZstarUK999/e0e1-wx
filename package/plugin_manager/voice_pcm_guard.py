"""Bound silent or runaway PCM generation without requiring speech recognition."""
import array
import sys


class SpeechStreamError(RuntimeError):
    pass


class PCMGuard:
    def __init__(self, text, *, silence_seconds=2):
        self.silence_samples = int(silence_seconds * 24000)
        self.max_seconds = min(120, max(12, len(text) * .8 + 5))
        self.total_samples = 0
        self.quiet_samples = 0

    def feed(self, pcm):
        if len(pcm) % 2:
            raise SpeechStreamError('语音 PCM 数据长度无效')
        samples = array.array('h')
        samples.frombytes(pcm)
        if sys.byteorder != 'little':
            samples.byteswap()
        self.total_samples += len(samples)
        if self.total_samples > self.max_seconds * 24000:
            raise SpeechStreamError(f'语音生成超过 {self.max_seconds:g} 秒，已中止异常生成')
        # Inspect 10ms windows so the result does not depend on network framing.
        # |sample| <= 64 is below about -54 dBFS (the reproduced failure was <=24).
        for offset in range(0, len(samples), 240):
            window = samples[offset:offset+240]
            if max(map(abs, window), default=0) <= 64:
                self.quiet_samples += len(window)
            else:
                self.quiet_samples = 0
            if self.quiet_samples >= self.silence_samples:
                raise SpeechStreamError('语音连续静音超过 2 秒，已中止异常生成')
