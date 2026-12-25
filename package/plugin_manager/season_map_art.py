"""血月原版地图（Tiled TMX）解析与回放底图数据。

素材放在 logs/season_assets/。默认内嵌到回放页，缺少素材时使用纯色六边形。
"""
from __future__ import annotations

import json
import os
import re
from pathlib import Path

ASSET_DIR = Path(os.environ.get('E0E1_SEASON_ASSETS') or Path('logs') / 'season_assets')
SKIP_LAYERS = {'ui', 'data'}


def parse_tmx(path: Path) -> dict:
    text = Path(path).read_text(encoding='utf-8')
    head = re.search(r'<map [^>]*>', text).group(0)
    attr = lambda name, src=head: re.search(r'\s' + name + r'="([^"]+)"', src).group(1)
    width, height = int(attr('width')), int(attr('height'))
    tiles = {}
    for ts in re.finditer(r'<tileset firstgid="(\d+)" name="([^"]+)"[^>]*>([\s\S]*?)</tileset>', text):
        first, tsname, body = int(ts.group(1)), ts.group(2), ts.group(3)
        offset = re.search(r'<tileoffset x="(-?\d+)" y="(-?\d+)"', body)
        ox, oy = (int(offset.group(1)), int(offset.group(2))) if offset else (0, 0)
        for tile in re.finditer(r'<tile id="(\d+)">([\s\S]*?)</tile>', body):
            image = re.search(r'<image width="(\d+)" height="(\d+)" source="([^"]+)"', tile.group(2))
            kind = re.search(r'<property name="type" type="int" value="(\d+)"', tile.group(2))
            if image:
                tiles[first + int(tile.group(1))] = {'source': image.group(3), 'w': int(image.group(1)), 'h': int(image.group(2)),
                                                     'ox': ox, 'oy': oy, 'tileset': tsname, 'type': int(kind.group(1)) if kind else 0}
    layers = []
    for layer in re.finditer(r'<layer [^>]*name="([^"]+)"[^>]*>[\s\S]*?<data encoding="csv">([\s\S]*?)</data>', text):
        values = [int(v) & 0x1FFFFFFF for v in layer.group(2).replace('\n', '').split(',') if v.strip()]
        layers.append((layer.group(1), values))
    props = dict(re.findall(r'<property name="(miniMapBackground|tileUiOffsetY)"(?: type="\w+")? value="([^"]+)"', text))
    return {'path': str(path), 'width': width, 'height': height, 'tiles': tiles, 'layers': layers, 'props': props,
            'tilewidth': int(attr('tilewidth')), 'tileheight': int(attr('tileheight'))}


def find_tmx(asset_dir: Path, map_res_id: str = '', geometry: dict | None = None) -> Path | None:
    folder = Path(asset_dir) / 'tmx'
    if not folder.exists():
        return None
    candidates = sorted(folder.glob('*.tmx'))
    key = (map_res_id or '').replace('/', '__')
    for path in candidates:
        if key and (path.stem == key or key.startswith(path.stem) or path.stem.startswith(key)):
            return path
    # 名字对不上时按尺寸和建筑格匹配（地图资源名在不同版本可能带后缀）。
    if geometry:
        tiles = {(int(x), int(y)) for x, y, _t in geometry.get('buildingTiles') or []}
        best, score = None, -1
        for path in candidates:
            tmx = parse_tmx(path)
            if tmx['width'] != geometry.get('width') or tmx['height'] != geometry.get('height'):
                continue
            hits = len(tiles & set(building_cells(tmx)))
            if hits > score:
                best, score = path, hits
        return best
    return None


def building_cells(tmx: dict) -> dict:
    """建筑层：(x, y) → (建筑类型, 贴图名)。"""
    out = {}
    for name, values in tmx['layers']:
        if name != 'building':
            continue
        for index, gid in enumerate(values):
            tile = tmx['tiles'].get(gid)
            if gid and tile:
                out[(index % tmx['width'], index // tmx['width'])] = (tile['type'], tile['source'])
    return out


def data_mesh(tmx: dict) -> list[str]:
    values = dict(tmx['layers']).get('data') or []
    w, h = tmx['width'], tmx['height']
    return [''.join('1' if values and values[y * w + x] else '0' for y in range(h)) for x in range(w)]


def _image_file(png_dir: Path, tmx_path: Path, source: str) -> str | None:
    stem = Path(source).stem
    folder = Path(tmx_path).stem.split('__')[0]
    for prefix in (folder, 'map_2.90_champianship', 'map02', 'map01'):
        name = f'{prefix}__{stem}.png'
        if (png_dir / name).exists():
            return name
    found = sorted(png_dir.glob(f'*__{stem}.png'))
    return found[0].name if found else None


def _data_uri(path: Path, scale: float = 1.0) -> str:
    """贴图转内嵌 WebP。素材不变时结果也不变，按「文件 + 修改时间 + 缩放」缓存在素材旁的 .webp_cache/，
    第二次生成直接读缓存（WebP 高压缩编码很慢，大精灵图一张要好几秒）。"""
    import base64
    import hashlib
    import io
    path = Path(path)
    try:
        stat = path.stat()
        key = hashlib.sha1(f'{path.resolve()}|{stat.st_mtime_ns}|{stat.st_size}|{scale:.4f}|q90m6'.encode('utf-8')).hexdigest()[:20]
        cached = path.parent / '.webp_cache' / (key + '.b64')
        if cached.exists():
            return 'data:image/webp;base64,' + cached.read_text(encoding='ascii')
    except OSError:
        cached = None
    try:
        from PIL import Image, features
    except ImportError:
        features = None
    # 精简发行包不带 Pillow。浏览器可按 TMX 和精灵表中的尺寸绘制原始 PNG。
    if features is None or not features.check('webp'):
        return 'data:image/png;base64,' + base64.b64encode(path.read_bytes()).decode('ascii')
    image = Image.open(path).convert('RGBA')
    image = image.resize((max(1, round(image.width * scale)), max(1, round(image.height * scale))), Image.LANCZOS)
    buffer = io.BytesIO()
    image.save(buffer, 'WEBP', quality=90, method=6)
    text = base64.b64encode(buffer.getvalue()).decode('ascii')
    if cached is not None:
        try:
            cached.parent.mkdir(exist_ok=True)
            cached.write_text(text, encoding='ascii')
        except OSError:
            pass
    return 'data:image/webp;base64,' + text


# 建筑预制体（SeasonBuildingCfg.buildingRes，按战场 buildId 分组；抖音 0.1.82 配置）：组 1 血月用盐场鼎，组 2 冥河用莲花灯。
# 没有预制体的类型（组 1 的营地、阎王鼎）照游戏一样画地图里的静态图。
BUILDING_PREFABS = {
    1: {2: 'ui_yanchang_jianzhu@animation1', 3: 'ui_yanchang_jianzhu@animation2',
        4: 'ui_yanchang_jianzhu@animation3', 5: 'ui_yanchang_jianzhu@animation4'},
    2: {1: 'ui_mh_jianzhu_chushengdian@animation', 2: 'ui_mh_jianzhu_lianhuadeng@animation',
        3: 'ui_mh_jianzhu_lianhuadeng2@animation', 4: 'ui_mh_jianzhu_lianhuadeng3@animation',
        5: 'ui_mh_jianzhu_lianhuadeng4@animation', 6: 'ui_mh_jianzhu_zhongxindian@animation'},
}
# 行军飞鱼皮肤（SeasonSkinCfg.seasonSkinAvatar → prefabs/season_skin_* → 骨骼）；没有皮肤用 prefabs/flyFish 的默认模型。
DEFAULT_UNIT = 'ui_yan_battle_1@animation'
SKIN_UNITS = {1002: 2, 1003: 5, 1004: 3, 1005: 4, 1006: 7, 1007: 6, 1008: 8, 1009: 9, 1010: 10, 1011: 11}
STATUS_SPRITES = ('Season_fight_status_Base1@animation', 'Season_fight_status_Base2@animation',
                  'Season_fight_status_Chest@animation', 'Season_fight_perform_Smoke@animation', 'zbz_ui_pointcircle@idle1')
# 血条图：01 青绿（我方）、05 红（他方）、03 深色底槽。
UI_IMAGES = {'hpGreen': 'topUIRes/UI_pbar_common_tianshujindu01', 'hpRed': 'topUIRes/UI_pbar_common_tianshujindu05',
             'hpBack': 'topUIRes/UI_pbar_common_tianshujindu03', 'nameBack': 'topUIRes/ui_img_saiji_heidi',
             'arrow': 'ui_img_saijiwan_jiantou',
             # 战旗（SeasonWarRestraintCfg.icon）：火魂幡 qizhi1、土壁幡 qizhi2、风息幡 qizhi3、水敛幡 qizhi4
             'flag1': 'topUIRes/qizhi1', 'flag2': 'topUIRes/qizhi2', 'flag3': 'topUIRes/qizhi3', 'flag4': 'topUIRes/qizhi4'}
LOWER_LAYERS = ('ground', 'sea', 'offshore')


def unit_sprite(skin) -> str:
    try:
        skin = int(skin or 0)
    except (TypeError, ValueError):
        skin = 0
    return f'ui_yan_battle_{SKIN_UNITS[skin]}@animation' if skin in SKIN_UNITS else DEFAULT_UNIT


def _sprite_entries(asset_dir: Path, keys) -> dict:
    import json
    folder = Path(asset_dir) / 'sprites'
    try:
        table = json.loads((folder / 'sprites.json').read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return {}
    out = {}
    for key in keys:
        entry = table.get(key)
        if entry and (folder / entry['file']).exists():
            out[key] = dict(entry, src=_data_uri(folder / entry['file'], 1.0))
    return out


def replay_art(asset_dir: Path, html_dir: Path, map_res_id: str = '', geometry: dict | None = None,
               embed: bool = True, build_id: int = 0, skins=()) -> dict | None:
    """回放页底图：每层按游戏的绘制顺序列出 [x, y, 贴图序号]，贴图给相对路径与尺寸偏移。

    另带游戏里的动态元素（tools/season_sprites.cjs 渲染的骨骼动画帧）：建筑预制体、行军模型、营地旗帜、战斗烟雾，
    以及头顶信息条的血条、名牌底图。没有渲染精灵图时这些字段为空，回放退回简单图形。
    """
    asset_dir = Path(asset_dir)
    path = find_tmx(asset_dir, map_res_id, geometry)
    if path is None:
        return None
    tmx = parse_tmx(path)
    png_dir = asset_dir / 'png'
    prefabs = BUILDING_PREFABS.get(int(build_id or 0), {})
    sprites = _sprite_entries(asset_dir, set(prefabs.values()) | {DEFAULT_UNIT, *map(unit_sprite, skins), *STATUS_SPRITES}) if embed else {}
    prefabs = {t: k for t, k in prefabs.items() if k in sprites}
    images, index, draws = [], {}, []
    for name, values in tmx['layers']:
        if name in SKIP_LAYERS or 'draft' in name:
            continue
        cells = []
        for i, gid in enumerate(values):
            tile = tmx['tiles'].get(gid)
            if not gid or not tile:
                continue
            if name == 'building' and tile['type'] in prefabs:
                continue  # 游戏在这里挂建筑预制体，不画静态图
            file = _image_file(png_dir, path, tile['source'])
            if not file:
                continue
            if file not in index:
                index[file] = len(images)
                images.append([file, tile['w'], tile['h'], tile['ox'], tile['oy']])
            x, y = i % tmx['width'], i // tmx['width']
            cells.append((y, x & 1, x, index[file]))
        cells.sort()
        draws.append({'layer': name, 'lower': name in LOWER_LAYERS, 'cells': [[x, y, img] for y, _odd, x, img in cells]})
    ui = {}
    if embed:
        # 内嵌：只放本图用到的贴图，原尺寸存 WebP，网页单文件可拷走打开。
        for entry in images:
            entry[0] = _data_uri(png_dir / entry[0])
        for key, name in UI_IMAGES.items():
            file = png_dir / (name.replace('/', '__') + '.png')
            if file.exists():
                ui[key] = _data_uri(file, 1.0)
        base = ''
    else:
        try:
            base = os.path.relpath(png_dir.resolve(), Path(html_dir).resolve()).replace(os.sep, '/')
        except ValueError:  # 不同盘符：用绝对地址
            base = png_dir.resolve().as_uri()
    return {'map': path.stem, 'width': tmx['width'], 'height': tmx['height'], 'tileW': tmx['tilewidth'],
            'tileH': tmx['tileheight'], 'base': base, 'images': images, 'layers': draws,
            'background': tmx['props'].get('miniMapBackground', ''), 'tileUiOffsetY': float(tmx['props'].get('tileUiOffsetY') or 0),
            'buildId': int(build_id or 0), 'prefabs': prefabs, 'sprites': sprites, 'ui': ui,
            'skinUnits': {str(k): f'ui_yan_battle_{v}@animation' for k, v in SKIN_UNITS.items()}, 'defaultUnit': DEFAULT_UNIT}


# ── 玩家头像 ──
# 游戏规则（HeadIcon.updateItem + seasonHelper.setSeasonHeadIcon）：headIcon = [头像 id, 头像框 id]；
# 头像 id 为 0 用平台头像 img（抖音的 http 地址），其他按 HeadIconCfg 找 player 包里的 head_icon 贴图；
# 血月里头像框固定换成我方蓝框、敌方红框，守卫用 ui_icon_saiji_shouwei。
HEAD_SIZE = 48


def _head_uri(image) -> str:
    import base64
    import io
    from PIL import Image
    image = image.convert('RGB')
    side = min(image.size)
    left, top = (image.width - side) // 2, (image.height - side) // 2
    image = image.crop((left, top, left + side, top + side)).resize((HEAD_SIZE, HEAD_SIZE), Image.LANCZOS)
    buffer = io.BytesIO()
    image.save(buffer, 'WEBP', quality=80, method=6)
    return 'data:image/webp;base64,' + base64.b64encode(buffer.getvalue()).decode('ascii')


def _fetch_avatar(url: str, cache: Path) -> Path | None:
    """平台头像按地址的哈希缓存到本机；下载失败返回 None（网页里退回文字头像）。"""
    import hashlib
    import urllib.request
    target = cache / (hashlib.sha1(url.encode('utf-8')).hexdigest()[:16] + '.img')
    failed = target.with_suffix('.fail')
    if target.exists() and target.stat().st_size:
        return target
    if failed.exists():  # 下载失败过的地址（头像过期、404）不再重试，免得每次生成都卡在超时上
        return None
    cache.mkdir(parents=True, exist_ok=True)
    try:
        request = urllib.request.Request(url, headers={'User-Agent': 'Mozilla/5.0'})
        with urllib.request.urlopen(request, timeout=8) as response:
            data = response.read()
    except Exception:
        failed.write_text(url, encoding='utf-8')
        return None
    if not data:
        failed.write_text(url, encoding='utf-8')
        return None
    cache.mkdir(parents=True, exist_ok=True)
    target.write_bytes(data)
    return target


def avatar_art(asset_dir: Path, roles: dict, download: bool = True) -> dict:
    """回放页用的玩家头像：{'images': {键: data URI}, 'roles': {玩家: 键}, 'frames': {self, enemy}, 'guard': data URI}。"""
    from concurrent.futures import ThreadPoolExecutor
    from PIL import Image
    asset_dir = Path(asset_dir)
    heads_dir = asset_dir / 'heads'
    try:
        index = json.loads((heads_dir / 'index.json').read_text(encoding='utf-8'))
    except (OSError, ValueError):
        index = {}
    files, table = index.get('images') or {}, index.get('heads') or {}

    def game_head(head_id):
        path = table.get(str(head_id))
        file = heads_dir / files[path] if path in files else None
        return file if file and file.exists() else None

    wanted = {}
    for rid, role in roles.items():
        img, head = str(role.get('img') or ''), role.get('head') or []
        head_id = head[0] if head else None
        file = game_head(head_id) if head_id not in (None, 0) else None
        if file:
            wanted[rid] = ('h' + str(head_id), file)
        elif img.startswith('http'):
            wanted[rid] = ('u' + img, None)
    urls = sorted({key[1:] for key, file in wanted.values() if file is None})
    fetched = {}
    if urls and download:
        with ThreadPoolExecutor(max_workers=12) as pool:
            for url, path in zip(urls, pool.map(lambda u: _fetch_avatar(u, asset_dir / 'avatars'), urls)):
                fetched[url] = path
    images, keys, out_roles = {}, {}, {}
    for rid, (key, file) in wanted.items():
        file = file or fetched.get(key[1:])
        if not file:
            continue
        if key not in keys:
            try:
                with Image.open(file) as im:
                    if key.startswith('h'):
                        im = im.crop((30, 30, 150, 150)) if im.size == (180, 180) else im
                    images[str(len(keys))] = _head_uri(im)
            except Exception:
                continue
            keys[key] = str(len(keys))
        out_roles[rid] = keys[key]
    frames = {}
    for side, name in (('self', 'frame_icon/ui_img_saiji_lanfang'), ('enemy', 'frame_icon/ui_img_saiji_hongfang'), ('guard', 'head_icon/ui_icon_saiji_shouwei')):
        file = heads_dir / files[name] if name in files else None
        if file and file.exists():
            with Image.open(file) as im:
                frames[side] = _data_uri(file, 64 / im.width) if side != 'guard' else _head_uri(im.crop((30, 30, 150, 150)))
    return {'images': images, 'roles': out_roles, 'frames': frames}
