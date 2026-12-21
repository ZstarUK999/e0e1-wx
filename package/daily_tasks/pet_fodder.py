"""Merge unprotected fodder through Human Realm using confirmed native UI actions."""
import json
import logging
import os
from pathlib import Path

from .scheduler import ExecutionUncertain, TaskResult

LOG = logging.getLogger('daily_tasks')
REALMS = {2: '畜生道', 3: '饿鬼道', 4: '人道'}
DEFAULT_PAD_STREAK = 10
PAD_STREAK_MAX = 999
PAD_FILE = 'pet-fodder-pad.json'


def pad_path(store_path):
    """Pad counter file next to the plugin configuration."""
    return Path(store_path).with_name(PAD_FILE)


class PadCounter:
    """Consecutive sacrifices without an early breakthrough ("垫子").

    Persisted so the count survives restarts and the panel can clear it. Every
    change re-reads the file first, so a reset from the panel is not
    overwritten by a running task.
    """

    def __init__(self, path=None):
        self.path = Path(path) if path else None
        self._misses = 0

    @property
    def misses(self):
        if self.path is not None:
            try:
                value = json.loads(self.path.read_text(encoding='utf-8')).get('misses', 0)
                self._misses = value if type(value) is int and value >= 0 else 0
            except FileNotFoundError:
                self._misses = 0
            except (OSError, ValueError, AttributeError):
                LOG.warning('垫子计数文件无法读取，按0次处理：%s', self.path)
                self._misses = 0
        return self._misses

    def _write(self, misses):
        self._misses = misses
        if self.path is None:
            return
        temporary = self.path.with_name(self.path.name + '.tmp')
        temporary.write_text(json.dumps({'misses': misses}), encoding='utf-8')
        os.replace(temporary, self.path)

    def record(self, early):
        """A miss adds one; an early breakthrough clears the pad."""
        self._write(0 if early else self.misses + 1)

    def reset(self):
        self._write(0)


def pad_streak(params):
    value = params.get('pad_streak', DEFAULT_PAD_STREAK)
    return value if type(value) is int and 0 <= value <= PAD_STREAK_MAX else DEFAULT_PAD_STREAK


def guaranteed_breakthrough(pair, cap):
    """The sacrifice that brings the target's lamp to ``cap`` always breaks through."""
    return pair['target_progress'] + pair['material_progress'] + 1 >= cap


def finishing_pair(seven, group):
    """Next sacrifice towards finishing a seven-plus pet, or None to wait.

    The seven is sacrificed exactly once: into a pet whose progress fills the
    lamp to ``cap``, which always breaks through. That filling material is
    first built from cheap pieces (0+0 -> 1, 1+0 -> 2, ...); each of those
    sacrifices can still break through early at almost no cost.
    """
    cap = seven['cap']
    # Another seven-plus pet is a target of its own, never a piece.
    small = [p for p in group if p is not seven and p['progress'] < 7]
    if seven['progress'] >= cap:
        # Left over from the old overflowing strategy: its own lamp guarantees
        # the breakthrough, so it stays the target and takes the cheapest pet.
        cheapest = min(small, key=lambda p: p['progress'], default=None)
        return [seven, cheapest] if cheapest else None
    need = cap - seven['progress'] - 1
    exact = [p for p in small if p['progress'] == need]
    if exact:
        return [exact[0], seven]
    pieces = [p for p in small if p['progress'] < need]
    best = None
    for i, a in enumerate(pieces):
        for b in pieces[i + 1:]:
            made = a['progress'] + b['progress'] + 1
            if made <= need and (best is None or made > best[0]):
                best = (made, [a, b] if a['progress'] >= b['progress'] else [b, a])
    return best[1] if best else None


def next_fodder_merge(pets):
    """Build one seven at a time (3+3 > 1+1 > 0+0) and top it up to exactly full.

    The seven is then sacrificed once, into a pet built from cheap pieces
    whose progress fills the lamp exactly; that sacrifice always breaks
    through, and every piece built before it is one more cheap chance.

    Every sacrifice can break through, so the 0+0 -> 1 -> 3 -> 7 tree keeps the
    number of sacrifices per fodder. Pairing the highest level first means
    only one seven grows at a time and singles stay in the pool to fill its
    lamp exactly, which triggers the guaranteed breakthrough. Pairing all
    zeroes first would leave the sevens nothing that fits.
    """
    for quality in REALMS:
        group = sorted((p for p in pets if p.get('eligible') is True and p.get('quality') == quality
                        and type(p.get('progress')) is int and p['progress'] >= 0
                        and type(p.get('cap')) is int and p['cap'] >= 7), key=lambda p: str(p['id']))
        by_progress = {n: [p for p in group if p['progress'] == n] for n in (0, 1, 3)}
        pair = None
        # Finishing comes first so the zeroes and ones a seven needs are not
        # paired away, which would leave it waiting or force an overflow.
        for seven in sorted((p for p in group if p['progress'] >= 7), key=lambda p: -p['progress']):
            pair = finishing_pair(seven, group)
            if pair:
                break
        if pair is None:
            for n in (3, 1, 0):
                if len(by_progress[n]) >= 2:
                    pair = by_progress[n][:2]
                    break
        if pair:
            return {'target_id': pair[0]['id'], 'material_id': pair[1]['id'], 'quality': quality,
                    'target_progress': pair[0]['progress'], 'material_progress': pair[1]['progress']}
    return None


class PetFodderTask:
    def __init__(self, game, pad_file=None):
        self.game = game
        self.pad = PadCounter(pad_file)

    @staticmethod
    def _pad_full(streak, misses):
        return streak > 0 and misses >= streak

    async def run(self, ctx, *, force_trigger=False):
        if ctx.stop_requested():
            return TaskResult('waiting', '已请求停止')
        streak = pad_streak(ctx.task.params)
        if self._pad_full(streak, self.pad.misses):
            return TaskResult('waiting', self._paused_message(self.pad.misses))
        await self.game.home()
        merged = advanced = 0
        paused = False
        while not ctx.stop_requested():
            snapshot = await self.game.pet_fodder_state()
            if not isinstance(snapshot, dict) or not isinstance(snapshot.get('pets'), list):
                raise ExecutionUncertain('鬼仆合成状态未确认')
            pair = next_fodder_merge(snapshot['pets'])
            if pair is None:
                break
            if ctx.stop_requested():
                break
            target = next(p for p in snapshot['pets'] if isinstance(p, dict) and p.get('id') == pair['target_id'])
            result = await self.game.pet_fodder_merge(pair)
            if not isinstance(result, dict) or result.get('confirmed') is not True or type(result.get('advanced')) is not bool:
                raise ExecutionUncertain('鬼仆献祭结果未确认，停止自动合成，不重复执行')
            merged += 1
            advanced += result['advanced']
            # The sacrifice that fills the lamp always breaks through; that says
            # nothing about luck, so it neither adds to nor clears the pad.
            if guaranteed_breakthrough(pair, target['cap']):
                LOG.info('狗粮合成：补满燃魂灯必定突破，不计垫子（%s）', self._pad_text(streak))
            else:
                self.pad.record(result['advanced'])
                LOG.info('狗粮合成：%s，%s', '提前进阶，垫子清零' if result['advanced'] else '未进阶', self._pad_text(streak))
                if self._pad_full(streak, self.pad.misses):
                    paused = True
                    LOG.warning('狗粮合成垫子已满：连续%s次献祭未提前进阶，暂停自动合成', self.pad.misses)
                    break
        await self.game.home()
        summary = f'狗粮合成{merged}次，进阶{advanced}次；'
        if paused:
            return TaskResult('success', summary + self._paused_message(self.pad.misses))
        pad = '；' + self._pad_text(streak)
        return TaskResult('success' if merged else 'waiting',
                          summary + ('已停止' if ctx.stop_requested() else '畜生道至人道已处理完成') + pad)

    def _pad_text(self, streak):
        return f'垫子{self.pad.misses}/{streak}' if streak else f'垫子{self.pad.misses}（不暂停）'

    @staticmethod
    def _paused_message(misses):
        return (f'垫子已满：连续{misses}次献祭未提前进阶，已暂停狗粮合成。'
                '可以趁现在手动献祭高阶鬼仆；之后在面板点“清零垫子并继续合成”。')
