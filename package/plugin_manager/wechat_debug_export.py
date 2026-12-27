"""微信调试版：归档本机已下载的最新完整游戏包。"""
import asyncio
import hashlib
import logging
import tempfile
import time
from pathlib import Path

from package.decompiler.core import extract_wxapkg
from package.monitor.paths import default_applet_packages_root, default_users_root, resolve_packages_roots

LOG = logging.getLogger('plugin_manager')
PACKAGES = ('__WITHOUT_MULTI_PLUGINCODE__.wxapkg', '_subpackages_game_.wxapkg')
ENTRIES = ('game.js', 'subpackages/game/game.js')


def repository_output():
    # PyInstaller debug builds live under build/debug/.../_internal.
    for root in Path(__file__).resolve().parents:
        if (root / 'plugin_main.py').is_file() and (root / 'tools/build_exe.py').is_file():
            return root / 'output'
    raise FileNotFoundError('未找到代码仓库，跳过微信代码提取')


def package_roots(home=None):
    """本机微信存放小程序包的 packages 目录（公共目录 + 各账号目录）。"""
    return [default_applet_packages_root(home), *resolve_packages_roots(default_users_root(home))]


def signature(files):
    stats = [path.stat() for path in files]
    return tuple((s.st_size, s.st_mtime_ns) for s in stats)


def complete(path):
    return all((path / name).is_file() and (path / name).stat().st_size for name in ENTRIES)


class WechatDebugExport:
    def __init__(self, appid):
        self.appid = appid
        self.session = self.job = self.last = self.destination = None
        self.next_check = 0
        self.missing_logged = False

    def schedule(self, session):
        if not session or (self.job and not self.job.done()):
            return
        if session == self.session and time.monotonic() < self.next_check:
            return
        self.session = session
        self.next_check = time.monotonic() + 60
        self.job = asyncio.create_task(self._check())

    async def close(self):
        if self.job:
            await self.job

    async def _check(self):
        try:
            await asyncio.to_thread(self.export_latest)
        except Exception:
            LOG.warning('微信代码提取未完成，下次检测时重试', exc_info=True)

    def export_latest(self):
        roots = package_roots()
        candidates = []
        for root in roots:
            for folder in (root / self.appid).glob('*'):
                if not folder.name.isascii() or not folder.name.isdecimal() or not folder.is_dir():
                    continue
                files = tuple(folder / name for name in PACKAGES)
                if all(path.is_file() for path in files):
                    stats = signature(files)
                    candidates.append((int(folder.name), max(t for _, t in stats), files, stats))
        if not candidates:
            # 每分钟检查一次，只提示一次，免得找错目录时毫无痕迹。
            if not self.missing_logged:
                self.missing_logged = True
                LOG.warning('未找到完整的微信游戏包，暂不提取代码；已查找：%s', '、'.join(map(str, roots)))
            return
        version, _, files, stats = max(candidates)
        if self.last == (files, stats) and complete(self.destination):
            return
        base = repository_output() / self.appid
        base.mkdir(parents=True, exist_ok=True)
        if any(p.name.isdecimal() and int(p.name) > version and complete(p) for p in base.iterdir()):
            return
        digest = hashlib.sha256()
        for path in files:
            digest.update(hashlib.sha256(path.read_bytes()).digest())
        key = digest.hexdigest()
        dest = base / str(version)
        marker = '.wx-package-sha256'
        # Keep manual exports and earlier revisions intact.
        def matches(folder):
            stamp = folder / marker
            return complete(folder) and stamp.is_file() and stamp.read_text('ascii') == key
        if dest.exists() and not matches(dest):
            dest = base / f'{version}-{key[:12]}'
        if not matches(dest):
            with tempfile.TemporaryDirectory(dir=base, prefix='.wx-') as tmp:
                stage = Path(tmp) / 'code'
                for path in files:
                    extract_wxapkg(path, stage, self.appid)
                if not complete(stage) or signature(files) != stats:
                    raise ValueError('游戏包仍在写入或缺少游戏入口')
                (stage / marker).write_text(key, encoding='ascii')
                stage.rename(dest)
            LOG.info('微信本地缓存版本 %s 已提取至 %s', version, dest)
        self.last, self.destination = (files, stats), dest
