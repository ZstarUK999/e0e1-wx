"""Persistent voice settings and deterministic speech fragments (no network or audio imports)."""
from __future__ import annotations

from decimal import Decimal, ROUND_HALF_UP
import math
from string import Formatter
from urllib.parse import urlsplit

ENGINES = {'Faster Qwen 1.7B（本地服务）': 'qwen', 'Windows 本地语音': 'windows',
           'Edge 在线流式': 'edge_stream', 'Edge 预生成缓存（原方案）': 'edge_cache'}
WINDOWS_VOICES = {'慧慧 · 女声': 'Microsoft Huihui Desktop', '瑶瑶 · 女声': 'Microsoft Yaoyao',
                  '康康 · 男声': 'Microsoft Kangkang'}
QWEN_SPEAKERS = ('Serena', 'Vivian', 'Uncle_Fu', 'Dylan', 'Eric', 'Ryan', 'Aiden', 'Ono_Anna', 'Sohee')

VOICES = {
    '晓晓 · 普通话女声': ('zh-CN-XiaoxiaoNeural', 0, 0),
    '云希 · 普通话男声': ('zh-CN-YunxiNeural', 0, 0),
    '甜嗓女声': ('zh-CN-XiaoxiaoNeural', 45, -8),
    '小风车 · 参考风格女声': ('zh-CN-XiaoyiNeural', 55, -6),
}
SHORT_TEMPLATE = '玩家{player}请撤离，有{power}战力向你潜行'
LONG_TEMPLATE = '玩家{player}请撤离，有{power}战力向{place}{number}潜行'
NUMBER_SOUNDS = tuple('零一二三四五六七八九十百千万亿点两')


def default_voice():
    return dict(output_device='CABLE Input', voice='zh-CN-XiaoxiaoNeural', pitch=0, rate=0,
                engine='qwen', server_url='http://127.0.0.1:8765', windows_fallback=True,
                windows_voice='Microsoft Huihui Desktop', windows_rate=0, qwen_speaker='Serena',
                qwen_temperature=0.9, qwen_top_p=1.0, qwen_do_sample=True,
                qwen_instruction='成年女生甜软俏皮的撒娇语气，音调稍高，声音轻柔，带少量气声和鼻音，吐字清晰，语速稍快，保持提醒的紧迫感。',
                first_audio_timeout=3,
                single_template=SHORT_TEMPLATE, multiple_template=LONG_TEMPLATE)


def template_parts(template):
    parts = []
    try:
        for literal, field, spec, conversion in Formatter().parse(template):
            if literal:
                parts.append(('text', literal))
            if field is not None:
                if field not in {'player', 'power', 'place', 'number'} or spec or conversion:
                    raise ValueError('模板仅支持 {player}/{power}/{place}/{number}，不支持格式或转换指令')
                parts.append((field, ''))
    except (ValueError, KeyError) as exc:
        raise ValueError('语音模板格式错误：' + str(exc)) from exc
    return parts


def validate_voice(raw):
    result = default_voice()
    if raw is None:
        raw = {}
    if not isinstance(raw, dict) or set(raw) - set(result):
        raise ValueError('voice 含未知配置字段')
    result.update(raw)
    for key, low, high in (('qwen_temperature', 0.1, 2.0), ('qwen_top_p', 0.01, 1.0)):
        value = result[key]
        if type(value) not in (int, float) or not math.isfinite(value) or not low <= value <= high:
            raise ValueError(f'{key} 须为 {low}～{high} 的有限数值')
    if type(result['qwen_do_sample']) is not bool:
        raise ValueError('Qwen 随机采样必须为布尔值')
    if result['engine'] not in ENGINES.values():
        raise ValueError('请选择有效的语音引擎')
    if type(result['windows_fallback']) is not bool:
        raise ValueError('Windows 兜底配置必须为布尔值')
    if result['windows_voice'] not in WINDOWS_VOICES.values() or result['qwen_speaker'] not in QWEN_SPEAKERS:
        raise ValueError('请选择有效的 Windows / Qwen 音色')
    if type(result['windows_rate']) is not int or not -10 <= result['windows_rate'] <= 10:
        raise ValueError('Windows 语速须为 -10 至 10')
    if type(result['first_audio_timeout']) is not int or not 1 <= result['first_audio_timeout'] <= 15:
        raise ValueError('首段超时须为 1～15 秒')
    if not isinstance(result['qwen_instruction'], str) or len(result['qwen_instruction']) > 1000:
        raise ValueError('Qwen 语气描述最多 1000 字')
    url = result['server_url']
    if not isinstance(url, str) or len(url) > 300:
        raise ValueError('Qwen 地址无效')
    try:
        parsed = urlsplit(url)
        port = parsed.port
        if parsed.scheme != 'http' or parsed.hostname not in ('localhost', '127.0.0.1', '::1') or parsed.username or parsed.password or parsed.query or parsed.fragment or parsed.path not in ('', '/'):
            raise ValueError()
    except ValueError:
        raise ValueError('Qwen 地址须为本机 HTTP 地址，例如 http://127.0.0.1:8765')
    result['server_url'] = url.rstrip('/')
    for key in ('output_device', 'voice'):
        if not isinstance(result[key], str) or not result[key].strip() or len(result[key]) > 300:
            raise ValueError('语音输出设备和音色不能为空或超长')
    for key, low, high in (('pitch', -30, 100), ('rate', -50, 100)):
        if type(result[key]) is not int or not low <= result[key] <= high:
            raise ValueError(f'voice.{key} 必须是 {low} 至 {high} 的整数')
    if result['voice'] not in {v[0] for v in VOICES.values()}:
        raise ValueError('请选择有效的语音音色')
    for key in ('single_template', 'multiple_template'):
        value = result[key]
        if not isinstance(value, str) or not value.strip() or len(value) > 500:
            raise ValueError('语音模板须为 1 至 500 个字符')
        # Older templates added 万 after a numeric placeholder; power now includes its units.
        value = value.replace('{power}万', '{power}')
        result[key] = value
        fields = {kind for kind, _ in template_parts(value) if kind != 'text'}
        required = {'player', 'power'} | ({'place', 'number'} if key == 'multiple_template' else set())
        if not required <= fields:
            raise ValueError('语音模板缺少占位符：' + '/'.join(sorted(required - fields)))
    return result


def integer_chinese(number, *, colloquial=False):
    number = int(number)
    if not 0 <= number < 10**16:
        raise ValueError('播报数字超出范围')
    if number == 0:
        return '零'
    digits = '零一二三四五六七八九'
    def group(n):
        out = ''
        zero = False
        for value, suffix in ((1000, '千'), (100, '百'), (10, '十'), (1, '')):
            digit, n = divmod(n, value)
            if digit:
                if zero and out:
                    out += '零'
                out += ('两' if colloquial and digit == 2 and suffix in ('百', '千') else digits[digit]) + suffix
                zero = False
            elif out:
                zero = True
        return out
    out = ''
    zero = False
    for value, suffix in ((10**12, '万亿'), (10**8, '亿'), (10**4, '万'), (1, '')):
        part, number = divmod(number, value)
        if part:
            if out and (zero or part < 1000):
                out += '零'
            out += ('两' if colloquial and part == 2 and suffix else group(part)) + suffix
            zero = False
        elif out:
            zero = True
    return out[1:] if out.startswith('一十') else out


def speak_number(value):
    number = Decimal(str(value))
    if not number.is_finite() or number < 0:
        raise ValueError('无效播报数字')
    text = format(number, 'f')
    whole, _, fraction = text.partition('.')
    spoken = integer_chinese(whole)
    fraction = fraction.rstrip('0')
    if fraction:
        spoken += '点' + ''.join('零一二三四五六七八九'[int(ch)] for ch in fraction)
    return list(spoken)


def power_spoken(power):
    value = Decimal(str(power))
    if not value.is_finite() or value < 0:
        raise ValueError('缺少不含战旗的玩家战力')
    rounded = int((value / 1000000).quantize(Decimal('1'), rounding=ROUND_HALF_UP)) * 1000000
    return integer_chinese(rounded, colloquial=True)


def alert_fragments(event, config):
    template = config['single_template' if event['friendly_count'] == 1 else 'multiple_template']
    fragments = []
    values = {'player': str(event['player_name']), 'power': power_spoken(event['power']),
              'place': str(event['place_name']), 'number': str(event['place_number'])}
    for kind, literal in template_parts(template):
        if kind == 'text':
            fragments.append(('text', literal, literal))
        elif kind == 'player':
            fragments.append(('player:' + str(event['player_id']), values[kind], values[kind]))
        elif kind == 'power':
            fragments.extend(('number', ch, ch) for ch in values[kind])
        elif kind == 'number':
            fragments.extend(('number', ch, ch) for ch in speak_number(values[kind]))
        else:
            fragments.append(('place', values[kind], values[kind]))
    return fragments, template.format(**values)


def generation_fragments(config, roster, places):
    fragments = []
    for key in ('single_template', 'multiple_template'):
        fragments.extend(('text', literal, literal) for kind, literal in template_parts(config[key]) if kind == 'text')
    fragments.extend(('number', ch, ch) for ch in NUMBER_SOUNDS)
    fragments.extend(('player:' + str(member['id']), str(member['name']), str(member['name'])) for member in roster)
    fragments.extend(('place', str(place), str(place)) for place in places if place)
    # Player IDs remain part of cache identity even if several players share a name.
    return list(dict.fromkeys(fragments))


def compact_alert(events):
    """Places and names share an order; each threatened place is named once."""
    places = {}
    for event in events:
        key = (str(event['place_name']), str(event['place_number']))
        previous = places.get(key)
        if previous is None or (event['friendly_max_power'], -int(event['player_id'])) > (previous['friendly_max_power'], -int(previous['player_id'])):
            places[key] = event
    locations = [event['place_name'] + integer_chinese(event['place_number']) for event in places.values()]
    players = [event['player_name'] for event in places.values()]
    return '、'.join(locations) + '危险，' + '、'.join(players) + '请撤离。'
