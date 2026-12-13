// 把血月骨骼动画（Spine 3.8）逐帧渲染成精灵图，供回放网页按帧播放。只在本机运行，产物在 logs/season_assets/sprites/。
// 先运行 tools/season_assets.py 下载素材。依赖：Playwright + 本机 Chrome；Spine 3.8 网页运行库首次运行时从 jsDelivr 下载到 logs/season_assets/lib/。
// 用法：node tools/season_sprites.cjs [素材目录] [--chrome <chrome.exe>]
'use strict';
const fs = require('fs');
const http = require('http');
const https = require('https');
const path = require('path');

const ROOT = path.resolve(__dirname, '..');
const args = process.argv.slice(2);
const flag = (name) => { const i = args.indexOf(name); return i >= 0 ? args.splice(i, 2)[1] : null; };
const CHROME = flag('--chrome') || process.env.CHROME_PATH || 'C:/Program Files/Google/Chrome/Application/chrome.exe';
const ASSETS = path.resolve(args[0] || path.join(ROOT, 'logs', 'season_assets'));
const LIB_URL = 'https://cdn.jsdelivr.net/gh/EsotericSoftware/spine-runtimes@3.8/spine-ts/build/spine-webgl.js';
const SCALE = 1;  // 骨骼单位 ≈ 游戏像素，按原尺寸出帧
const FPS = 12;
const MAX_FRAMES = 24;

// [骨骼名, 动画名] —— 来源见 docs/bloodmoon-recording.md：建筑预制体、行军飞鱼与皮肤、头顶状态旗帜、战斗烟雾。
const LIST = [
  ...['animation1', 'animation2', 'animation3', 'animation4'].map((a) => ['ui_yanchang_jianzhu', a]),
  ...['ui_mh_jianzhu_lianhuadeng', 'ui_mh_jianzhu_lianhuadeng2', 'ui_mh_jianzhu_lianhuadeng3', 'ui_mh_jianzhu_lianhuadeng4',
    'ui_mh_jianzhu_zhongxindian', 'ui_mh_jianzhu_chushengdian'].map((n) => [n, 'animation']),
  ...Array.from({ length: 11 }, (_, i) => [`ui_yan_battle_${i + 1}`, 'animation']),
  ...['Base1', 'Base2', 'Chest', 'Fight', 'Defense', 'Select', 'Seal'].map((n) => [`Season_fight_status_${n}`, 'animation']),
  ...['Smoke', 'Firework', 'Base1', 'Base2', 'Seal'].map((n) => [`Season_fight_perform_${n}`, 'animation']),
  ['zbz_ui_pointcircle', 'idle1'],
  ['ui_xuanzhong', 'animation2'],
];

function requirePlaywright() {
  for (const p of [process.env.PWP, 'playwright', 'playwright-core']) {
    if (!p) continue;
    try { return require(p); } catch (_) { /* 下一个 */ }
  }
  throw new Error('找不到 Playwright：npm i -D playwright，或设置 PWP 指向 playwright 包目录');
}

function download(url, file) {
  return new Promise((resolve, reject) => {
    https.get(url, (res) => {
      if (res.statusCode !== 200) return reject(new Error(`${url} → HTTP ${res.statusCode}`));
      fs.mkdirSync(path.dirname(file), { recursive: true });
      res.pipe(fs.createWriteStream(file)).on('finish', resolve).on('error', reject);
    }).on('error', reject);
  });
}

const PAGE = `<!DOCTYPE html><html><body><canvas id=c></canvas><script src="lib/spine-webgl.js"></script><script>
window.render = async (index, list, scale, fps, maxFrames) => {
  const cv = document.getElementById('c');
  const ctx = new spine.webgl.ManagedWebGLRenderingContext(cv, { alpha: true, premultipliedAlpha: false, preserveDrawingBuffer: true });
  const gl = ctx.gl; const r = new spine.webgl.SceneRenderer(cv, ctx);
  const out = {}; const sheets = {};
  for (const [name, anim] of list) {
    const info = index.spines[name];
    if (!info) { console.log('缺少骨骼 ' + name); continue; }
    const atlasText = await (await fetch('spine/' + name + '.atlas')).text();
    const img = new Image(); img.src = 'png/' + encodeURIComponent(info.png); await img.decode();
    const atlas = new spine.TextureAtlas(atlasText, () => new spine.webgl.GLTexture(gl, img));
    const bin = new Uint8Array(await (await fetch('spine/' + name + '.skel')).arrayBuffer());
    const data = new spine.SkeletonBinary(new spine.AtlasAttachmentLoader(atlas)).readSkeletonData(bin);
    const animation = data.findAnimation(anim);
    if (!animation) { console.log('缺少动画 ' + name + '/' + anim); continue; }
    const sk = new spine.Skeleton(data); const st = new spine.AnimationState(new spine.AnimationStateData(data));
    st.setAnimation(0, anim, true);
    const n = Math.max(1, Math.min(maxFrames, Math.round(animation.duration * fps)));
    const dt = animation.duration > 0 ? animation.duration / n : 0;
    const off = new spine.Vector2(), size = new spine.Vector2();
    let x0 = Infinity, y0 = Infinity, x1 = -Infinity, y1 = -Infinity;
    for (let i = 0; i < n; i++) {
      sk.setToSetupPose(); st.apply(sk); sk.updateWorldTransform(); sk.getBounds(off, size, []);
      if (size.x > 0) { x0 = Math.min(x0, off.x); y0 = Math.min(y0, off.y); x1 = Math.max(x1, off.x + size.x); y1 = Math.max(y1, off.y + size.y); }
      st.update(dt);
    }
    if (!isFinite(x0)) continue;
    const w = Math.ceil((x1 - x0) * scale) + 2, h = Math.ceil((y1 - y0) * scale) + 2;
    const cols = Math.ceil(Math.sqrt(n * h / w));
    const rows = Math.ceil(n / cols);
    cv.width = w; cv.height = h; gl.viewport(0, 0, w, h);
    const additive = sk.slots.some((slot) => slot.data.blendMode === spine.BlendMode.Additive);
    const pass = (skel, onlyAdditive, raw, only) => {
      if (onlyAdditive && !additive) return null;
      const saved = skel.slots.map((slot) => slot.attachment);
      skel.slots.forEach((slot) => { if (!only.has(slot)) slot.attachment = null; });
      gl.clearColor(0, 0, 0, onlyAdditive ? 1 : 0); gl.clear(gl.COLOR_BUFFER_BIT);
      r.begin(); r.drawSkeleton(skel, false); r.end();
      skel.slots.forEach((slot, k) => { slot.attachment = saved[k]; });
      if (!raw) return cv;
      const px = new Uint8Array(w * h * 4); gl.readPixels(0, 0, w, h, gl.RGBA, gl.UNSIGNED_BYTE, px);
      const out = document.createElement('canvas'); out.width = w; out.height = h; const oc = out.getContext('2d'); const img = oc.createImageData(w, h);
      for (let y = 0; y < h; y++) for (let x = 0; x < w; x++) {
        const s0 = ((h - 1 - y) * w + x) * 4, d0 = (y * w + x) * 4;
        const m = Math.max(px[s0], px[s0 + 1], px[s0 + 2]);
        if (m < 3) continue;
        img.data[d0] = px[s0] * 255 / m; img.data[d0 + 1] = px[s0 + 1] * 255 / m; img.data[d0 + 2] = px[s0 + 2] * 255 / m; img.data[d0 + 3] = m;
      }
      oc.putImageData(img, 0, 0); return out;
    };
    const sheet = document.createElement('canvas'); sheet.width = cols * w; sheet.height = rows * h;
    const g = sheet.getContext('2d');
    st.setAnimation(0, anim, true);
    for (let i = 0; i < n; i++) {
      sk.setToSetupPose(); st.apply(sk); sk.updateWorldTransform();
      r.camera.position.x = (x0 + x1) / 2; r.camera.position.y = (y0 + y1) / 2;
      r.camera.viewportWidth = w / scale; r.camera.viewportHeight = h / scale; r.camera.update();
      // 叠加（Additive）槽在游戏里是“加亮”，透明底上直接画会变成不透明黑/灰块：
      // 先画普通槽，再单独画叠加槽并读出原始像素，把亮度当透明度合成上去（近似加亮效果）。
      // 按绘制顺序把连续同类的槽分段，逐段合成，叠加槽不会盖住画在它上面的普通槽。
      const runs = []; for (const slot of sk.drawOrder) { const add = slot.data.blendMode === spine.BlendMode.Additive; if (!runs.length || runs[runs.length - 1].add !== add) runs.push({ add, slots: new Set() }); runs[runs.length - 1].slots.add(slot); }
      for (const run of runs) { const layer = pass(sk, run.add, run.add, run.slots); if (layer) g.drawImage(layer, (i % cols) * w, Math.floor(i / cols) * h); }
      st.update(dt);
    }
    const key = name + '@' + anim;
    // ax, ay：骨骼原点在单帧里的像素位置（y 向下），回放按它对齐到格子坐标。
    out[key] = { w, h, n, cols, fps: n / Math.max(animation.duration, 1 / fps), scale, ax: Math.round((-x0) * scale) + 1, ay: Math.round(y1 * scale) + 1 };
    sheets[key] = sheet.toDataURL('image/png');
  }
  return { out, sheets };
};
</script></body></html>`;

async function main() {
  const index = JSON.parse(fs.readFileSync(path.join(ASSETS, 'index.json'), 'utf8'));
  if (!index.spines) throw new Error('index.json 里没有骨骼动画，请先运行新版 tools/season_assets.py');
  const lib = path.join(ASSETS, 'lib', 'spine-webgl.js');
  if (!fs.existsSync(lib)) { console.log('下载 Spine 3.8 网页运行库…'); await download(LIB_URL, lib); }
  const server = http.createServer((req, res) => {
    const rel = decodeURIComponent(req.url.split('?')[0]);
    if (rel === '/') { res.writeHead(200, { 'Content-Type': 'text/html; charset=utf-8' }); return res.end(PAGE); }
    const file = path.join(ASSETS, rel);
    if (!file.startsWith(ASSETS) || !fs.existsSync(file)) { res.writeHead(404); return res.end(); }
    res.writeHead(200); fs.createReadStream(file).pipe(res);
  });
  await new Promise((resolve) => server.listen(0, '127.0.0.1', resolve));
  const { chromium } = requirePlaywright();
  const browser = await chromium.launch({ executablePath: CHROME, args: ['--headless=new'] });
  try {
    const page = await browser.newPage();
    page.on('console', (m) => console.log(m.text()));
    await page.goto(`http://127.0.0.1:${server.address().port}/`);
    const { out, sheets } = await page.evaluate(([i, l, s, f, m]) => window.render(i, l, s, f, m), [index, LIST, SCALE, FPS, MAX_FRAMES]);
    const dir = path.join(ASSETS, 'sprites');
    fs.mkdirSync(dir, { recursive: true });
    for (const [key, url] of Object.entries(sheets)) {
      out[key].file = key.replace('@', '__') + '.png';
      fs.writeFileSync(path.join(dir, out[key].file), Buffer.from(url.split(',')[1], 'base64'));
    }
    fs.writeFileSync(path.join(dir, 'sprites.json'), JSON.stringify(out, null, 1));
    console.log(`精灵图：${Object.keys(out).length} 个动画 → ${dir}`);
  } finally {
    await browser.close();
    server.close();
  }
}

main().catch((e) => { console.error(e.message || e); process.exit(1); });
