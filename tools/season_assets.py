"""下载并转换血月战场的游戏原版地图与贴图，供本机回放网页使用。

素材是游戏的美术资源：只放在本机 logs/season_assets/（已被 .gitignore 忽略），不进仓库、不进安装包。

来源（2026-12 核对，抖音 0.1.82）：
  · 资源服务器在游戏 src/settings.*.json 的 assets.server（…/tap/），远程包版本在 bundleVers；
  · 包清单 remote/<包>/config.<版本>.json；导入数据打成一个 pack，里面有 4 张 Tiled 地图（TMX 原文）；
  · 贴图只有 ASTC：remote/<包>/native/<uuid前两位>/<uuid>.<版本>.astc，用 texture2ddecoder 解成 PNG。

用法：
  python tools/season_assets.py                 # 用默认版本下载到 logs/season_assets/
  python tools/season_assets.py --settings <游戏目录>/src/settings.xxx.json   # 跟随游戏新版本
依赖：pip install texture2ddecoder pillow
"""
from __future__ import annotations

import argparse
import json
import re
import struct
import sys
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_SERVER = 'https://sw-yqzd-res.hortorgames.com/tap/'
DEFAULT_VERSION = 'e317b'  # season 包，抖音 0.1.82
ASSET_DIR = ROOT / 'logs' / 'season_assets'
B64 = 'ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/'


def decompress_uuid(text: str) -> str:
    base, _, sub = text.partition('@')
    if len(base) != 22:
        return text
    value = {ch: i for i, ch in enumerate(B64)}
    hexs = base[:2]
    for i in range(2, 22, 2):
        a, b = value[base[i]], value[base[i + 1]]
        hexs += f'{a >> 2:x}{((a & 3) << 2) | (b >> 4):x}{b & 15:x}'
    uuid = f'{hexs[:8]}-{hexs[8:12]}-{hexs[12:16]}-{hexs[16:20]}-{hexs[20:]}'
    return uuid + ('@' + sub if sub else '')


def fetch(url: str) -> bytes:
    request = urllib.request.Request(url, headers={'User-Agent': 'Mozilla/5.0'})
    with urllib.request.urlopen(request, timeout=60) as response:
        return response.read()


def decode_astc(data: bytes):
    import texture2ddecoder
    from PIL import Image
    magic, bx, by, _bz = struct.unpack('<I3B', data[:7])
    if magic != 0x5CA1AB13:
        raise ValueError('不是 ASTC 文件')
    width = int.from_bytes(data[7:10], 'little')
    height = int.from_bytes(data[10:13], 'little')
    rgba = texture2ddecoder.decode_astc(data[16:], width, height, bx, by)
    return Image.frombytes('RGBA', (width, height), rgba, 'raw', 'BGRA')


def _atlas_frames(config: dict, pack_id: str, data: list) -> dict:
    """pack 里引用自动图集（贴图 uuid 不在 paths 里）的 SpriteFrame：路径 → (图 uuid, 矩形, 是否旋转)。"""
    out = {}
    paths, types, uuids = config['paths'], config['types'], config['uuids']
    for index, key in enumerate(config['packs'][pack_id]):
        entry = paths.get(str(key))
        if not entry or types[entry[1]] != 'cc.SpriteFrame':
            continue
        section = data[5][index]
        try:
            info, deps = section[0][0], section[-1]
            texture = data[1][deps[0]]
        except (IndexError, KeyError, TypeError):
            continue
        image = texture.split('@')[0]
        if image not in uuids or any(str(uuids.index(image)) == k for k in paths):
            continue  # 有独立 ImageAsset 的已经按整张图下载
        rect = info['rect']
        out[entry[0].rsplit('/spriteFrame', 1)[0]] = (image, (rect['x'], rect['y'], rect['width'], rect['height']), bool(info.get('rotated')))
    return out


def download(out: Path = ASSET_DIR, server: str = DEFAULT_SERVER, version: str = DEFAULT_VERSION, log=print) -> Path:
    base = server.rstrip('/') + '/remote/season/'
    config = json.loads(fetch(f'{base}config.{version}.json'))
    types, paths, uuids = config['types'], config['paths'], config['uuids']
    native = dict(zip(config['versions']['native'][::2], config['versions']['native'][1::2]))
    imports = dict(zip(config['versions']['import'][::2], config['versions']['import'][1::2]))
    (out / 'png').mkdir(parents=True, exist_ok=True)
    (out / 'tmx').mkdir(parents=True, exist_ok=True)

    # 地图：TiledMapAsset 都在同一个 pack 里，按 pack 内顺序与 TMX 原文一一对应。
    maps = []
    for pack_id, members in config['packs'].items():
        tiled = sorted((members.index(int(k)), v[0]) for k, v in paths.items()
                       if types[v[1]] == 'cc.TiledMapAsset' and int(k) in members)
        if not tiled:
            continue
        ver = imports[uuids.index(pack_id)]  # pack 的 ID 也登记在 uuids 里，版本按它的下标查
        text = json.dumps(json.loads(fetch(f'{base}import/{pack_id[:2]}/{pack_id}.{ver}.json')), ensure_ascii=False)
        sources = [json.loads('"' + m + '"') for m in re.findall(r'<map [\s\S]*?</map>', text)]
        if len(sources) != len(tiled):
            raise RuntimeError(f'地图数量对不上：清单 {len(tiled)} 张，pack 里 {len(sources)} 张')
        for (_index, name), source in zip(tiled, sources):
            target = out / 'tmx' / (name.replace('/', '__') + '.tmx')
            target.write_text(source, encoding='utf-8')
            maps.append(name)
    images = {}
    for key, (path, type_index, *_rest) in paths.items():
        if types[type_index] != 'cc.ImageAsset':
            continue
        uuid = decompress_uuid(uuids[int(key)])
        name = path.replace('/', '__') + '.png'
        target = out / 'png' / name
        if not target.exists():
            data = fetch(f'{base}native/{uuid[:2]}/{uuid}.{native[int(key)]}.astc')
            decode_astc(data).save(target)
        images[path] = name
    # 骨骼动画（Spine 3.8 二进制）：.skel 在 native/…/<uuid>.<版本>.bin，atlas 文本在导入 pack 里，贴图就是上面同名 PNG。
    (out / 'spine').mkdir(exist_ok=True)
    atlases, frames = {}, {}
    for pack_id in config['packs']:
        ver = imports[uuids.index(pack_id)]
        data = json.loads(fetch(f'{base}import/{pack_id[:2]}/{pack_id}.{ver}.json'))
        frames.update(_atlas_frames(config, pack_id, data))
        stack = [data]
        while stack:
            item = stack.pop()
            if isinstance(item, str):
                if re.search(r'\.png\nsize:', item):
                    atlases[item.strip().split('\n')[0][:-4]] = item
            elif isinstance(item, list):
                stack.extend(item)
            elif isinstance(item, dict):
                stack.extend(item.values())
    spines = {}
    for key, (path, type_index, *_rest) in paths.items():
        if types[type_index] != 'sp.SkeletonData':
            continue
        name = path.rsplit('/', 1)[-1]
        uuid = decompress_uuid(uuids[int(key)])
        skel = out / 'spine' / (name + '.skel')
        if not skel.exists():
            skel.write_bytes(fetch(f'{base}native/{uuid[:2]}/{uuid}.{native[int(key)]}.bin'))
        if name in atlases:
            (out / 'spine' / (name + '.atlas')).write_text(atlases[name], encoding='utf-8')
        spines[name] = {'path': path, 'png': images.get(path, path.replace('/', '__') + '.png')}
    # 自动图集里的界面小图（血条、旗帜、指令标签、选中框）：按 SpriteFrame 的矩形从图集里裁出来。
    textures = {}
    for name, (image_uuid, rect, rotated) in frames.items():
        if image_uuid not in textures:
            key = uuids.index(image_uuid)
            textures[image_uuid] = decode_astc(fetch(f'{base}native/{image_uuid[:2]}/{image_uuid}.{native[key]}.astc'))
        x, y, w, h = rect
        crop = textures[image_uuid].crop((x, y, x + (h if rotated else w), y + (w if rotated else h)))
        if rotated:
            crop = crop.rotate(90, expand=True)
        crop.save(out / 'png' / (name.replace('/', '__') + '.png'))
        images[name] = name.replace('/', '__') + '.png'
    index = {'server': server, 'version': version, 'maps': maps, 'images': images, 'spines': spines}
    (out / 'index.json').write_text(json.dumps(index, ensure_ascii=False, indent=1), encoding='utf-8')
    log(f'血月素材：{len(maps)} 张地图，{len(images)} 张贴图，{len(spines)} 个骨骼动画 → {out}')
    return out


DEFAULT_PLAYER_VERSION = '8fe0b'  # player 包（头像、头像框），抖音 0.1.82
# 血月里的头像框不用玩家自己的：我方蓝框、敌方红框，守卫用固定头像（seasonHelper.setSeasonHeadIcon）。
SEASON_HEAD_FRAMES = ('frame_icon/ui_img_saiji_lanfang', 'frame_icon/ui_img_saiji_hongfang', 'head_icon/ui_icon_saiji_shouwei')


def config_cache_files():
    """游戏配置缓存（抖音、微信小游戏把整份配置存成二进制 .bin），新的在前。"""
    import glob
    import os
    roots = [os.environ.get('APPDATA', '')]
    found = []
    for root in roots:
        if root:
            found += glob.glob(os.path.join(root, 'douyin', 'microGameCache', '*', 'user', 'gamecaches', 'config', '*.bin'))
    return sorted(found, key=os.path.getmtime, reverse=True)


def head_icon_table(blob: bytes) -> dict:
    """从配置缓存里读 HeadIconCfg：头像 id → 贴图路径（head_icon/… 或 frame_icon/…）。

    缓存是游戏自己的二进制序列化：每条记录以 id 字段（c 02 01 + int32）开头，avatar 是带长度前缀的字符串。
    """
    start = blob.find(b'HeadIconCfg')
    if start < 0:
        return {}
    end = blob.find(b'Cfg\x08', start + 20)
    seg = blob[start:end if end > 0 else start + 200000]
    table, current = {}, None
    i = 0
    while i < len(seg) - 6:
        if seg[i:i + 3] == b'c\x02\x01':
            current = int.from_bytes(seg[i + 3:i + 7], 'little', signed=True)
            i += 7
            continue
        if seg[i] == 0x05 and seg[i + 2:i + 12] in (b'head_icon/', b'frame_icon'):
            length = seg[i + 1]
            text = seg[i + 2:i + 2 + length].decode('utf-8', 'ignore')
            if current is not None and current not in table:
                table[current] = text
            i += 2 + length
            continue
        i += 1
    return table


def download_heads(out: Path = ASSET_DIR, server: str = DEFAULT_SERVER, version: str = DEFAULT_PLAYER_VERSION, log=print) -> Path:
    """下载 player 包里的游戏头像（head_icon/*）和血月的蓝红头像框，并从本机配置缓存生成 id → 头像 的表。"""
    base = server.rstrip('/') + '/remote/player/'
    config = json.loads(fetch(f'{base}config.{version}.json'))
    types, paths, uuids = config['types'], config['paths'], config['uuids']
    native = dict(zip(config['versions']['native'][::2], config['versions']['native'][1::2]))
    folder = out / 'heads'
    folder.mkdir(parents=True, exist_ok=True)
    images = {}
    for key, (path, type_index, *_rest) in paths.items():
        if types[type_index] != 'cc.ImageAsset' or not (path.startswith('head_icon/') or path in SEASON_HEAD_FRAMES):
            continue
        if int(key) not in native:  # 没有原图文件（如空白默认头像 bg_Avatar_B_000）
            continue
        uuid = decompress_uuid(uuids[int(key)])
        name = path.replace('/', '__') + '.png'
        target = folder / name
        if not target.exists():
            data = fetch(f'{base}native/{uuid[:2]}/{uuid}.{native[int(key)]}.astc')
            decode_astc(data).save(target)
        images[path] = name
    table = {}
    for cache in config_cache_files():
        table = head_icon_table(Path(cache).read_bytes())
        if table:
            break
    index = {'version': version, 'images': images, 'heads': {str(k): v for k, v in table.items()}}
    (folder / 'index.json').write_text(json.dumps(index, ensure_ascii=False, indent=1), encoding='utf-8')
    log(f'头像：{len(images)} 张贴图，HeadIconCfg {len(table)} 条 → {folder}')
    return folder


def main():
    parser = argparse.ArgumentParser(description='下载并转换血月战场原版地图与贴图（仅本机使用）')
    parser.add_argument('--out', default=str(ASSET_DIR))
    parser.add_argument('--settings', help='游戏 src/settings.*.json，用其中的资源服务器与 season 包版本')
    args = parser.parse_args()
    if hasattr(sys.stdout, 'reconfigure'):
        sys.stdout.reconfigure(encoding='utf-8')
    server, version, player = DEFAULT_SERVER, DEFAULT_VERSION, DEFAULT_PLAYER_VERSION
    if args.settings:
        settings = json.loads(Path(args.settings).read_text(encoding='utf-8'))
        assets = settings.get('assets', {})
        server = assets.get('server') or server
        version = (assets.get('bundleVers') or {}).get('season') or version
        player = (assets.get('bundleVers') or {}).get('player') or player
    download(Path(args.out), server, version)
    download_heads(Path(args.out), server, player)


if __name__ == '__main__':
    main()
