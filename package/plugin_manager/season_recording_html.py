"""血月整场录制回放网页：单文件 HTML，内联数据与播放器，离线可开。"""
from __future__ import annotations

import html
import json

TEMPLATE = r"""<!DOCTYPE html>
<html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>__TITLE__</title>
<style>
:root{--bg:#0b1a1e;--panel:#10272c;--panel2:#143238;--ink:#dff4f1;--muted:#7fa7a5;--line:#1f4a50;--tile:#1a3d42;--accent:#56d8df;--gold:#e9c46a}
/* 配色取自游戏血月地图：深墨绿底、青色水路、金色标题 */
*{box-sizing:border-box}html{color-scheme:dark;accent-color:var(--accent)}body{margin:0;min-height:100vh;background:var(--bg) radial-gradient(ellipse at top,#12343a 0%,var(--bg) 60%) fixed;color:var(--ink);font:14px/1.5 -apple-system,"Segoe UI","Microsoft YaHei",sans-serif}
header{padding:14px 20px 6px}h1{font-size:19px;margin:0;color:var(--gold);letter-spacing:1px;text-shadow:0 1px 6px rgba(233,196,106,.25)}.sub{color:var(--muted);font-size:12px}
main{display:grid;grid-template-columns:minmax(0,1fr) 12px var(--asideW,360px);gap:0;padding:8px 20px 20px}
/* 地图和右栏之间的拖动条：拖动调整两边占比，宽度记在本机 */
#split{cursor:col-resize;position:relative;align-self:stretch}#split::after{content:'';position:absolute;top:0;bottom:0;left:4px;width:4px;border-radius:2px;background:#2a4a50;opacity:.6}#split:hover::after,#split.on::after{background:var(--accent);opacity:1}
#asideGrip{display:none}body.resizing{cursor:col-resize;user-select:none}body.resizing canvas{pointer-events:none}
.card{background:linear-gradient(180deg,var(--panel2),var(--panel));border:1px solid var(--line);border-radius:10px;padding:10px;box-shadow:0 2px 12px rgba(0,0,0,.35),inset 0 1px 0 rgba(86,216,223,.08)}
#mapWrap{position:relative}canvas#map{width:100%;height:auto;display:block;border-radius:8px;background:#0a171a;cursor:grab;border:1px solid var(--line)}
.controls{display:flex;gap:8px;align-items:center;margin-top:8px;flex-wrap:wrap}
.controls input[type=range]{flex:1;min-width:200px}
.controls .brk{display:none}
/* 桌面：进度条（连同到终点、时间）单独占第一行，按钮放第二行，进度条才够长；手机布局不变 */
@media (min-width:1001px) and (min-height:561px){.controls #tl{order:-3;flex:1 1 60%}.controls #endLbl{order:-2}.controls #clock{order:-1}.controls .brk{display:block;order:-1;flex-basis:100%;height:0}}
/* 时间轴：左边金色竖条是起点、右边是终点（拖动设置，双击还原）。行军路线、轨迹、事件流和历史交战默认只显示起点到当前时刻，勾「到终点」显示起点到终点；播放限制在起点和终点之间 */
#tl{position:relative;flex:1;min-width:120px;display:flex;align-items:center;--th:16px;--sf:0;--tf:0;--ef:1}#tl.endm{--mid:rgba(86,216,223,.45)}
#tl #slider{flex:1;min-width:0;width:100%;margin:0;height:24px;-webkit-appearance:none;appearance:none;background:transparent;cursor:pointer}
#slider::-webkit-slider-runnable-track{height:6px;border-radius:3px;background:linear-gradient(90deg,#0d1d21 0 calc(var(--th)/2 + (100% - var(--th))*var(--sf)),var(--accent) 0 calc(var(--th)/2 + (100% - var(--th))*var(--tf)),var(--mid,#2a5359) 0 calc(var(--th)/2 + (100% - var(--th))*var(--ef)),#0d1d21 0)}
#slider::-moz-range-track{height:6px;border-radius:3px;background:linear-gradient(90deg,#0d1d21 0 calc(var(--th)/2 + (100% - var(--th))*var(--sf)),var(--accent) 0 calc(var(--th)/2 + (100% - var(--th))*var(--tf)),var(--mid,#2a5359) 0 calc(var(--th)/2 + (100% - var(--th))*var(--ef)),#0d1d21 0)}
#slider::-webkit-slider-thumb{-webkit-appearance:none;appearance:none;box-sizing:border-box;width:var(--th);height:var(--th);margin-top:calc(3px - var(--th)/2);border-radius:50%;background:#dff4f1;border:2px solid var(--accent)}
#slider::-moz-range-thumb{box-sizing:border-box;width:var(--th);height:var(--th);border-radius:50%;background:#dff4f1;border:2px solid var(--accent)}
#startH,#endH{position:absolute;top:50%;left:calc(var(--th)/2 + (100% - var(--th))*var(--sf));width:8px;height:22px;margin-left:-4px;transform:translateY(-50%);border-radius:2px;background:var(--gold);box-shadow:0 0 0 1px #3a2a00,0 1px 4px rgba(0,0,0,.6);cursor:ew-resize;touch-action:none;z-index:2}#endH{left:calc(var(--th)/2 + (100% - var(--th))*var(--ef))}
#startH::before,#endH::before{content:'';position:absolute;inset:-8px -12px}#startH:hover,#startH.on,#endH:hover,#endH.on{background:#ffe08a}
#endLbl{display:inline-flex;align-items:center;gap:3px;white-space:nowrap;cursor:pointer;font-size:13px}
#startH::after,#endH::after{content:'';position:absolute;left:1px;right:1px;top:5px;bottom:5px;border-left:1px solid rgba(0,0,0,.45);border-right:1px solid rgba(0,0,0,.45);margin:0 1px}button,select{font:inherit;padding:4px 12px;border:1px solid #2d6a70;border-radius:6px;background:#174047;color:var(--ink);cursor:pointer}button:hover{background:#1d5058;border-color:var(--accent)}
#clock{font-variant-numeric:tabular-nums;min-width:120px}
table{width:100%;border-collapse:collapse;font-size:12px}th,td{text-align:right;padding:3px 4px;border-bottom:1px solid var(--line)}th:first-child,td:first-child{text-align:left}
.sw{display:inline-block;width:9px;height:9px;border-radius:2px;margin-right:5px;vertical-align:middle}
#events{max-height:360px;overflow:auto;font-size:12px}#events div{padding:3px 4px;border-bottom:1px solid var(--line);cursor:pointer;color:var(--muted)}
#events div.past{color:var(--ink)}#events div.hid{display:none}#events div.now{background:rgba(86,216,223,.16);box-shadow:inset 3px 0 0 var(--accent)}
#events .tm{font-variant-numeric:tabular-nums;margin-right:6px;color:var(--muted)}
.filters{display:flex;gap:8px;font-size:12px;color:var(--muted);margin:4px 0;flex-wrap:wrap}
#chart{width:100%;height:150px;display:block}#tip{position:absolute;pointer-events:none;background:var(--panel);border:1px solid var(--line);border-radius:6px;padding:4px 8px;font-size:12px;display:none}
.kv{display:grid;grid-template-columns:auto 1fr;gap:2px 10px;font-size:12px;color:var(--muted)}.kv b{color:var(--ink);font-weight:500}
/* 玩家头像：血月里我方蓝框、敌方红框（游戏 seasonHelper 的 selfColor / enemyColor） */
.hd{display:inline-flex;flex:none;width:22px;height:22px;border-radius:4px;border:2px solid #ff5f5f;overflow:hidden;vertical-align:middle;margin-right:4px;align-items:center;justify-content:center;font-size:11px;font-weight:700;color:#fff;box-sizing:border-box}
.hd.me{border-color:#4adaff}.flg{height:18px;width:auto;vertical-align:middle;margin:0 4px 0 -1px;flex:none}.hd img{width:100%;height:100%;display:block}.hd.big{width:30px;height:30px}
#pageTabs{display:flex;gap:6px;margin-bottom:2px}#pageTabs button.on,#insTabs button.on{background:var(--accent);color:#06272b}
#insTable{width:100%;border-collapse:collapse;font-size:12.5px}#insTable th{position:sticky;top:0;background:#13333a;cursor:pointer;white-space:nowrap;text-align:left;padding:5px 6px;z-index:1}
#insTable td{padding:4px 6px;border-bottom:1px solid var(--line);white-space:nowrap;text-align:left}#insTable th.n{text-align:right}#insTable td.n{text-align:right;font-variant-numeric:tabular-nums}#insTable tr.me td{background:rgba(74,218,255,.07)}#insTable tr.row:hover td{background:rgba(86,216,223,.12);cursor:pointer}
#insTable td.diff{color:#ffd84a;font-weight:700}#insTable tr.sel td{background:rgba(255,216,74,.12)}
#irTable{width:100%;border-collapse:collapse;font-size:12.5px}#irTable th{position:sticky;top:0;background:#13333a;white-space:nowrap;text-align:left;padding:5px 6px;z-index:1}#irTable td{padding:4px 6px;border-bottom:1px solid var(--line);white-space:nowrap;text-align:left}#irTable td.n,#irTable th.n{text-align:right;font-variant-numeric:tabular-nums}#irTable tr.row:hover td{background:rgba(86,216,223,.12);cursor:pointer}#irTable .win{color:#ffd84a;font-weight:700}#irTable .lose{color:#ff7a7a}#irHead{font-size:16px;font-weight:700}
body.ins main{display:none!important}body.ins #insightPage{display:block!important}
@media (max-width:1000px),(max-height:560px){#insightPage{padding:4px 6px!important}}
#pvList{max-height:340px;overflow:auto;font-size:12px}#pvList label{display:flex;gap:6px;align-items:center;padding:2px 4px;border-bottom:1px solid var(--line);cursor:pointer}
.pvgh{display:flex;gap:6px;align-items:center;padding:4px;cursor:pointer;background:#13333a;border-bottom:1px solid var(--line);position:sticky;top:0;z-index:2;box-shadow:0 2px 4px rgba(0,0,0,.35)}.pvgh:hover{background:#18414a}.pvgh small{margin-left:auto;color:var(--muted)}.pvgh .arw{width:10px;color:var(--muted)}.pvgh button{padding:0 8px;font-size:11px}.pvg.open .pvgh{background:#1a454d}#pvList .pvg label{padding-left:22px}
#pvList label small{margin-left:auto;color:var(--muted);font-variant-numeric:tabular-nums}#pvList .lg{color:var(--muted);font-size:11px}
#pvChips{display:flex;flex-direction:column;gap:4px;margin:6px 0;font-size:12px}#pvChips div{display:flex;gap:6px;align-items:center;padding:3px 6px;border-radius:4px;background:rgba(255,255,255,.04)}
#pvChips button{margin-left:auto;padding:0 6px}#pvChips small{color:var(--muted)}.pvbar{display:flex;gap:6px;align-items:center;font-size:12px;flex-wrap:wrap}.pvbar input[type=search]{flex:1;min-width:90px}
#evModal{position:fixed;inset:0;background:rgba(0,0,0,.55);display:none;align-items:center;justify-content:center;z-index:20}
#evModal .box{background:var(--panel);border:1px solid var(--line);border-radius:8px;padding:12px 14px;width:min(760px,92vw);max-height:80vh;overflow:auto}
#evModal table td,#evModal table th{text-align:left;padding:4px 6px}#evModal tr.row{cursor:pointer}#evModal tr.row:hover{background:rgba(86,216,223,.12)}
.pvkinds{display:inline-flex;gap:6px;flex-wrap:wrap}.pvkinds label{display:inline-flex;align-items:center;gap:3px;font-size:12px}.pvkinds canvas{width:16px;height:16px}
.en{margin-left:3px;padding:0 4px;border-radius:6px;background:rgba(106,207,93,.18);color:#9be58f;font-size:10px;font-variant-numeric:tabular-nums}
.en::before{content:'体力 '}.pw{margin-left:4px;color:#e9c46a;font-size:11px;font-variant-numeric:tabular-nums;white-space:nowrap}.pw::before{content:'⚔'; margin-right:2px;opacity:.7}#pvList label .nm{white-space:nowrap;overflow:hidden;text-overflow:ellipsis;min-width:2em}#pvList label small{white-space:nowrap;flex:none;display:flex;flex-direction:column;align-items:flex-end;line-height:1.2}#pvList label small .pw{margin:0}#tip{white-space:nowrap}.en{white-space:nowrap}
#foTable td,#foTable th{text-align:left;vertical-align:top}#foTable th,#foTable td:first-child{white-space:nowrap}#foTable{font-size:11.5px}#foTable td:last-child,#foTable th:last-child{text-align:right}#foTable tr.row:hover{background:rgba(86,216,223,.08)}
#evTable tr.own td{color:var(--muted);background:rgba(255,255,255,.03)}
.k-kill{color:#ffd84a}.k-death{color:#ff6a6a}.k-respawn{color:#7ddcff}.k-revive{color:#c08bff}.k-guard{color:#5fd3a0}
.qtabs{display:flex;gap:6px;margin:8px 0}.qtabs button{padding:4px 14px}.qtabs button.on{background:var(--accent);color:#06272b;border-color:var(--accent)}
.badge{font-size:11px;padding:1px 6px;border-radius:8px;background:rgba(255,255,255,.08)}.vs{color:#ed8f52;font-weight:700;padding:0 6px}
/* 宽屏：右栏加宽成两列；地图高度按窗口算，播放条始终在首屏内，并在卡片里吸底 */
/* 右栏够宽时卡片排成两列（按右栏实际宽度判断，不按屏幕宽度） */
aside.two{display:grid;grid-template-columns:1fr 1fr;gap:12px;align-content:start}aside.two>.card{margin-top:0!important}aside.two>.card.wide{grid-column:1/-1;order:-1}
main>section{position:sticky;top:8px;align-self:start}/* 地图连同播放条固定在屏幕上，右栏单独滚动 */
/* 手机横屏（或窄屏）：隐藏标题，地图铺满屏幕高度，右栏变成从右侧滑出的抽屉 */
.mOnly{display:none}#portraitTip{display:none}
canvas#map{touch-action:none}
@media (max-width:1000px),(max-height:560px){
 header{display:none}main{display:block;padding:4px 6px}main>section{position:static}
 .card{padding:6px;border-radius:8px}#mapWrap .controls{margin-top:4px;gap:4px;flex-wrap:nowrap}#tl{min-width:60px}
 button,select{padding:3px 8px;font-size:13px}#clock{min-width:0;font-size:12px;white-space:nowrap}
 #mapWrap .filters.bar{position:absolute;top:10px;left:10px;margin:0;padding:2px 8px;border-radius:6px;background:rgba(10,23,26,.75);z-index:4}#mapWrap .filters.bar span{display:none}
 .mOnly{display:inline-block}
 /* 手机：地图铺满整屏（横竖屏都是），顶部一条半透明工具栏（画面风格 + 图层开关），底部半透明播放条，面板和透视收成两侧的半透明竖按钮 */
 body:not(.ins){overflow:hidden;height:100dvh}
 #mapWrap{position:fixed;inset:0;padding:0!important;border:0;border-radius:0!important;background:#0a171a;z-index:5}
 canvas#map{border:0;border-radius:0}
 #mTop{position:absolute;top:max(6px,env(safe-area-inset-top));left:50%;transform:translateX(-50%);display:flex;gap:6px;align-items:center;z-index:6;max-width:calc(100vw - 16px);overflow-x:auto;padding:3px 6px;border-radius:18px;background:rgba(10,23,26,.6);backdrop-filter:blur(4px)}
 #mTop .filters.bar{position:static!important;background:none!important;padding:0!important;margin:0;flex-wrap:nowrap;white-space:nowrap}
 #mTop select{background:rgba(20,45,50,.7)}
 #mapWrap .controls{position:absolute;left:6px;right:6px;bottom:max(6px,env(safe-area-inset-bottom));margin:0!important;z-index:6;padding:5px 8px;border-radius:22px;background:rgba(10,23,26,.65);backdrop-filter:blur(4px);gap:6px;flex-wrap:nowrap}
 #mapWrap .controls button,#mapWrap .controls select{min-height:34px;min-width:34px;padding:2px 8px;font-size:14px;background:rgba(30,60,66,.75)}
 #tl{flex:1;min-width:40px;--th:22px}#tl #slider{height:34px}#startH,#endH{width:10px;height:28px;margin-left:-5px}#startH::before,#endH::before{inset:-10px -16px}#endLbl input{width:18px;height:18px;margin:0}
 .lbl{display:none}#clock{cursor:pointer}
 .side{position:absolute!important;top:50%;transform:translateY(-50%);z-index:7;min-height:0!important;padding:10px 6px!important;line-height:1.25;font-size:13px!important;background:rgba(20,45,50,.55)!important;border:1px solid rgba(110,220,230,.45);backdrop-filter:blur(3px)}
 #panelBtn{right:0;border-radius:10px 0 0 10px}#insightBtn{left:0;border-radius:0 10px 10px 0}
 #portraitTip{bottom:auto!important;top:56px}
 #split{display:none}aside,aside.two{display:block}
 aside{position:fixed;top:0;right:0;bottom:0;width:min(var(--drawerW,400px),94vw);overflow:auto;z-index:30;background:var(--bg);padding:6px;box-shadow:-6px 0 18px rgba(0,0,0,.5);transform:translateX(105%);transition:transform .2s}
 aside.open{transform:none}aside>.card{margin-top:8px!important}#asideClose{position:sticky;top:0;z-index:2;width:100%;margin-bottom:4px}
 #evModal .box{width:96vw;max-height:92vh;padding:8px}#evModal table{font-size:11px}#tip{max-width:70vw;white-space:normal}
}
/* 手机竖屏：播放条分两行，上面整行进度条 + 时间，下面按钮 */
@media (max-width:600px) and (orientation:portrait){
 #mapWrap .controls{flex-wrap:wrap;border-radius:16px;row-gap:4px}#tl{order:-2;flex:1 1 70%!important}#clock{order:-1}#mapWrap .controls select{flex:0 0 auto}
}
@media (orientation:portrait) and (max-width:700px){#portraitTip{display:block;position:fixed;left:8px;right:8px;bottom:8px;z-index:40;padding:8px 10px;border-radius:8px;background:var(--panel2);border:1px solid var(--accent);font-size:13px;text-align:center}}
/* 全屏：只留地图和播放条铺满屏幕。iPhone 的 Safari 不支持网页全屏，这时用同样的铺满样式代替 */
body.fs header{display:none}body.fs main{display:block;padding:4px 6px}body.fs main>section{position:static}body.fs #mapWrap{border-radius:0}
body.fs .mOnly{display:inline-block}body.fs #split{display:none}body.fs aside,body.fs aside.two{display:block}
body.fs aside.open #asideGrip,body.mob aside.open #asideGrip{display:block;position:fixed;top:0;bottom:0;width:14px;margin-left:-7px;cursor:col-resize;z-index:31;touch-action:none}
body.fs aside{position:fixed;top:0;right:0;bottom:0;width:min(var(--drawerW,400px),94vw);overflow:auto;z-index:30;background:var(--bg);padding:6px;transform:translateX(105%);transition:transform .2s}body.fs aside.open{transform:none}
body.fs main>section>.card:not(#mapWrap){display:none}
h2{font-size:13px;margin:4px 0 8px;color:var(--gold);font-weight:600}th{color:var(--muted);font-weight:500}
</style></head><body>
<header><div style="display:flex;align-items:flex-end;gap:16px;flex-wrap:wrap"><div><h1>__TITLE__</h1><div class="sub" id="subtitle"></div></div><nav id="pageTabs"><button data-p="replay" class="on">战场回放</button><button data-p="insight">数据透视</button></nav></div></header>
<main>
<section>
 <div class="card" id="mapWrap"><div id="mTop"></div><canvas id="map" width="1200" height="820"></canvas><div id="tip"></div><div id="evModal"><div class="box"><div style="display:flex;align-items:center;gap:8px"><h2 id="evTitle" style="margin:0"></h2><button id="evClose" style="margin-left:auto">关闭</button></div><div class="filters" id="evNote"></div><table id="evTable"></table></div></div>
  <div class="controls"><button id="play" title="播放 / 暂停">▶<span class="lbl"> 播放</span></button><button id="back30" class="step" title="后退 30 秒">−30s</button><button id="fwd30" class="step" title="前进 30 秒">+30s</button><select id="style" title="地图画面"><option value="game">游戏原版</option><option value="flat">扁平（清晰）</option></select><select id="speed"><option value="1">1×</option><option value="5">5×</option><option value="20" selected>20×</option><option value="60">60×</option><option value="180">180×</option></select>
  <button id="startBtn" title="把当前时刻设为起始点（已设时再点一下清除）">⇤<span class="lbl"> 起点</span></button><div id="tl"><input id="slider" type="range" min="0" max="1000" value="0" step="0.1"><div id="startH" title="起点：拖动设置，双击回到开头"></div><div id="endH" title="终点：拖动设置，双击回到结尾"></div></div><label id="endLbl" title="勾选：行军路线、轨迹、事件流、历史交战显示起点到终点；不勾：显示起点到当前时刻"><input type="checkbox" id="endMode">⇥<span class="lbl"> 到终点</span></label><span id="clock" title="点一下跳到正式开打"></span><button id="fitBtn" class="mOnly" title="地图复位">⌖</button><button id="fsBtn" title="全屏">⛶<span class="lbl"> 全屏</span></button><i class="brk"></i></div>
  <button id="panelBtn" class="mOnly side" title="面板">☰<br>面<br>板</button><button id="insightBtn" class="mOnly side" title="数据透视">▦<br>透<br>视</button>
  <div class="filters bar"><label><input type="checkbox" id="showRoles" checked> 玩家</label><label><input type="checkbox" id="showMoves" checked> 行军线</label><label><input type="checkbox" id="showHp" checked> 建筑耐久</label><label><input type="checkbox" id="showHeads" checked> 驻守头像</label><label><input type="checkbox" id="showMarks" checked> 人数标记</label><span>滚轮缩放，拖动平移，悬停看详情</span></div>
 </div>
</section>
<div id="split" title="拖动调整地图和右栏的宽度，双击恢复默认"></div>
<aside id="aside"><div id="asideGrip" title="拖动调整面板宽度"></div><button id="asideClose" class="mOnly">收起面板 ✕</button>
 <div class="card"><h2>玩家视角 · 轨迹</h2>
  <div class="pvbar"><input type="search" id="pvSearch" placeholder="搜玩家名或 ID"><select id="pvLegion"><option value="">全部阴司</option></select><button id="pvClear">清空</button></div>
  <div class="pvbar" style="margin-top:4px"><label><input type="checkbox" id="pvOnly"> 地图只显示选中的人</label><label><input type="checkbox" id="pvFollow"> 镜头跟随</label><label><input type="checkbox" id="pvMarks" checked> 事件标志</label><span id="pvKinds" class="pvkinds"></span></div>
  <div class="pvbar" style="margin-top:4px"><button id="pvLegionAll">选中当前阴司全部玩家</button><button id="pvEvList">选中玩家的事件列表</button></div>
  <div id="pvChips"></div><div id="pvList"></div>
  <div class="filters"><span>也可以在地图上点玩家来选中或取消</span></div></div>
 <div class="card wide" style="margin-top:12px"><h2>阴司积分随时间 <small style="color:#ed8f52;font-weight:400">┆ 橙色虚线 = 正式开打</small></h2><svg id="chart"></svg></div>
 <div class="card" style="margin-top:12px"><h2>首占 · 金鼎 / 阎王鼎 <small id="foNote" style="color:var(--muted);font-weight:400"></small></h2><table id="foTable"></table></div>
 <div class="card" style="margin-top:12px"><h2>当前时刻 · 各阴司 <small style="color:var(--muted);font-weight:400">积分 = 基础分 + 当前占领建筑分（石1 铜3 营地3 金7 镇魂1 阎王15）</small></h2><table id="legionTable"></table></div>
 <div class="card" style="margin-top:12px"><h2>事件流</h2>
  <div class="filters" id="eventFilters"></div><div id="events"></div></div>
 <div class="card" style="margin-top:12px"><h2>整场统计</h2><table id="statTable"></table></div>
 <div class="card" style="margin-top:12px"><h2>录制覆盖</h2><div class="kv" id="coverage"></div></div>
</aside>
</main>
<div id="insightPage" style="display:none;padding:12px 20px 20px"><div class="card" id="insList">
 <div style="display:flex;align-items:center;gap:8px;flex-wrap:wrap"><div class="qtabs" id="insTabs" style="margin:0"><button data-k="roles" class="on">个人排名</button><button data-k="legions">阴司列表</button></div>
  <input id="insSearch" placeholder="搜玩家 / 阴司 / ID" style="min-width:180px"><select id="insLegion"><option value="">全部阴司</option></select>
  <span id="insNote" class="filters" style="margin-left:auto"></span><button id="insBack" class="mOnly">← 回放</button></div>
 <div style="overflow:auto;max-height:calc(100vh - 150px);margin-top:8px"><table id="insTable"></table></div>
 <div class="filters" style="margin-top:6px">数据来自插件「血月数据透视」的本机缓存（生成回放时读取）。点表头排序，双击玩家行打开他的个人战报。主动复活 = 打赢玩家后体力回到 100 的次数，按完整玩家战报统计。「录制」三列是录制里游戏自带的实时计数，和透视按战报统计的对不上时标黄（鼠标悬停看两边数值）；本场阴司优先用录制里玩家自带的阴司。</div>
</div>
<div id="insRole" class="card" style="display:none">
 <div style="display:flex;align-items:center;gap:8px;flex-wrap:wrap"><button id="irBack">← 个人排名</button><span id="irHead"></span><button id="irReplay" style="margin-left:auto">在回放中查看</button></div>
 <div id="irSum" class="filters" style="margin-top:6px"></div>
 <div class="qtabs" id="irTabs" style="margin:8px 0 0"></div>
 <div style="overflow:auto;max-height:calc(100vh - 230px);margin-top:6px"><table id="irTable"></table></div>
 <div class="filters" style="margin-top:6px">战报来自插件「血月数据透视」的本机缓存，只有在插件里拉取过战报的玩家才有。点一行回到回放的那一刻并选中他。</div>
</div></div>
<div id="portraitTip">把手机横过来看更清楚 · <u id="portraitOk">知道了</u></div>
<script>
const D=__DATA__;
// 阴司色：照游戏 clacLegionColorMap —— 阴司按 ID 升序取 TileColorList，录制者自己的阴司固定 C_GREEN。
const PALETTE=['#969e71','#ffc43e','#00abff','#e5740f','#03832e','#0087ff','#1b57ce','#db2e69','#ff9c00','#c300aa','#a5af33','#009a64','#00e0d3','#7d3af9','#c7657e','#d881d9','#ef6452','#918900','#19939f','#3a1cd8','#a954c7','#6de850','#ff6236'];
const GREEN='#6de850',RED='#ff6236';
const TYPES={1:['阴司营地',14],2:['石鼎',7],3:['铜鼎',8],4:['金鼎',10],5:['镇魂鼎',11],6:['阎王鼎',13]};
const STATES={0:'未入场',1:'待命',2:'行军',3:'战斗',4:'阵亡',5:'观战'};
const legionIds=Object.keys(D.legions).sort((a,b)=>(D.stats.findIndex(s=>s.id===a))-(D.stats.findIndex(s=>s.id===b)));
const color={};Object.keys(D.legions).sort((a,b)=>(+a)-(+b)||(a<b?-1:1)).forEach((id,i)=>color[id]=PALETTE[i%PALETTE.length]);
const SELF=D.meta&&D.meta.self&&D.meta.self.legionId?String(D.meta.self.legionId):'';if(SELF&&color[SELF])color[SELF]=GREEN;
// 扁平风格配色：我方固定亮绿，其他阴司按最终排名依次取色相差最大的颜色（避开绿色），排名靠后的用灰。
const FLAT_SELF='#3ddc84',FLAT_P=['#4c9eff','#ff5c5c','#ffb02e','#c77dff','#2ee6d6','#ff7ac6','#f97316','#e2e8f0','#a78bfa','#facc15','#60a5fa','#fb7185'];
const flatColor={};{let i=0;const order=Object.keys(D.legions).sort((a,b)=>{const ia=D.stats.findIndex(s=>s.id===a),ib=D.stats.findIndex(s=>s.id===b);return (ia<0?1e9:ia)-(ib<0?1e9:ib)});
 for(const id of order){if(SELF&&id===SELF){flatColor[id]=FLAT_SELF;continue}flatColor[id]=i<FLAT_P.length?FLAT_P[i]:'#7c8794';i++}}
let FLAT=false;
// 游戏自带的 TileColorList 里好几家颜色很接近（例：天枢 #0087ff 和 不/悔 #1b57ce 都是蓝），回放要靠颜色分清各家，所以两种画面都用按排名取的高区分度配色；原版画面里录制者阴司仍用游戏的我方绿
const colorOf=id=>id&&(FLAT?flatColor[id]:(SELF&&id===SELF?GREEN:flatColor[id]))||(FLAT?'#56616b':'#9a9aa2');const nameOf=id=>id?(D.legions[id]&&D.legions[id].name||('阵营'+id)):'无主';
const dur=s=>{s=Math.max(0,Math.floor(s));const h=Math.floor(s/3600),m=Math.floor(s%3600/60),x=s%60;return (h?h+':':'')+String(m).padStart(h?2:1,'0')+':'+String(x).padStart(2,'0')};
// 时间轴以正式开打（meta.startTime）为 0 点，开打前的提前入场显示为负数；dur 用于时长，fmt 用于时刻
const ZERO=(()=>{const st=+((D.meta||{}).startTime||0),o=+(D.origin||0);if(!st||!o)return 0;const z=(st-o)/1000;return z>0&&z<D.duration?z:0})();
const fmt=t=>{const r=Math.round(t-ZERO);return r<0?'-'+dur(-r):dur(r)};
const meta=D.meta||{},cfg=meta.cfg||{};
document.getElementById('subtitle').textContent=[meta.battleName||'',cfg.mapResId?'地图 '+cfg.mapResId:'',cfg.buildId?'布局 '+cfg.buildId:'','时长 '+dur(D.duration)+(ZERO?' · 开打前入场 '+dur(Math.ceil(ZERO)):''),meta.self?('录制者 '+meta.self.name):''].filter(Boolean).join(' · ');
function at(track,t){if(!track||!track.length||track[0][0]>t)return null;let lo=0,hi=track.length-1;while(lo<hi){const m=(lo+hi+1)>>1;if(track[m][0]<=t)lo=m;else hi=m-1}return track[lo]}
// ── 地图坐标：六边形错列（与游戏 x*0.75 / y+半格 一致） ──
const G=D.geometry||null;let W=0,H=0;
const pts=[];Object.values(D.buildings).forEach(b=>pts.push([b.x,b.y]));
if(G){W=G.width;H=G.height}else{pts.forEach(p=>{W=Math.max(W,p[0]+2);H=Math.max(H,p[1]+2)})}
const stag=G&&G.oddStaggerDown===false?-0.5:0.5;
// 与游戏 SeasonSourceMap.vec2pos 一致：平顶六边形，列距 0.75 格宽，奇数列错开半格，行距一格高。
const ratio=G&&G.tileW>0&&G.tileH>0?G.tileH/G.tileW:0.866;
const hx=(x,y)=>[x*0.75,(y+((Math.round(x)&1)?stag:0))*ratio];
const cv=document.getElementById('map'),ctx=cv.getContext('2d');
// 高清：画布按显示尺寸 × 屏幕像素比分配，绘制仍用逻辑坐标（LW×LH）。
const PR=Math.max(1,Math.min(3,window.devicePixelRatio||1));let LW=1200,LH=820;
const MOB=window.matchMedia('(max-width:1000px),(max-height:560px)');
function fitCanvas(){if(MOB.matches&&!document.body.classList.contains('ins')){LW=window.innerWidth;LH=window.innerHeight;cv.style.width=LW+'px';cv.style.height=LH+'px';cv.width=Math.round(LW*PR);cv.height=Math.round(LH*PR);ctx.imageSmoothingQuality='high';return}cv.style.width='';cv.style.height='';LW=Math.round(cv.clientWidth||1200);const top=cv.getBoundingClientRect().top+window.scrollY;const chrome=document.getElementById('mapWrap').offsetHeight-cv.offsetHeight;const small=document.body.classList.contains('fs')||window.innerHeight<=560||window.innerWidth<=1000;LH=Math.round(Math.max(small?200:360,Math.min(small?1e9:LW*820/1200,window.innerHeight-Math.min(top,90)-Math.max(40,chrome)-(small?8:24))));cv.style.height=LH+'px';cv.width=Math.round(LW*PR);cv.height=Math.round(LH*PR);ctx.imageSmoothingQuality='high'}
// ── 地图 / 右栏占比：桌面拖中间的竖条，全屏或手机抽屉拖面板左边缘；宽度存本机 ──
{const root=document.documentElement,aside=document.getElementById('aside'),split=document.getElementById('split'),grip=document.getElementById('asideGrip');
 const load=k=>{try{return +localStorage.getItem(k)||0}catch(_){return 0}},save=(k,v)=>{try{localStorage.setItem(k,String(Math.round(v)))}catch(_){}};
 const isDrawer=()=>document.body.classList.contains('fs')||getComputedStyle(split).display==='none';
 const place=()=>{grip.style.left=aside.getBoundingClientRect().left+'px'};
 const apply=()=>{const w=load('replay.asideW')||(window.innerWidth>=2000?760:360);root.style.setProperty('--asideW',Math.max(260,Math.min(w,window.innerWidth-420))+'px');
  const d=load('replay.drawerW');if(d)root.style.setProperty('--drawerW',d+'px');
  document.body.classList.toggle('mob',getComputedStyle(split).display==='none');
  const two=!isDrawer()&&aside.clientWidth>=700;if(aside.classList.contains('two')!==two)aside.classList.toggle('two',two);requestAnimationFrame(place)};
 apply();
 const start=(e,drawer)=>{e.preventDefault();document.body.classList.add('resizing');split.classList.add('on');
  const move=ev=>{if(ev.cancelable)ev.preventDefault();const x=(ev.touches?ev.touches[0]:ev).clientX;
   if(drawer){const w=Math.max(260,Math.min(window.innerWidth-60,window.innerWidth-x));root.style.setProperty('--drawerW',w+'px');save('replay.drawerW',w);place()}
   else{const r=document.querySelector('main').getBoundingClientRect();const w=Math.max(260,Math.min(r.right-20-x-6,r.width-420));root.style.setProperty('--asideW',w+'px');save('replay.asideW',w);const two=aside.clientWidth>=700;if(aside.classList.contains('two')!==two)aside.classList.toggle('two',two);window.dispatchEvent(new Event('resize'))}};
  const up=()=>{document.body.classList.remove('resizing');split.classList.remove('on');removeEventListener('mousemove',move);removeEventListener('mouseup',up);removeEventListener('touchmove',move);removeEventListener('touchend',up);window.dispatchEvent(new Event('resize'))};
  addEventListener('mousemove',move);addEventListener('mouseup',up);addEventListener('touchmove',move,{passive:false});addEventListener('touchend',up)};
 split.addEventListener('mousedown',e=>start(e,false));split.addEventListener('dblclick',()=>{try{localStorage.removeItem('replay.asideW')}catch(_){}apply();window.dispatchEvent(new Event('resize'))});
 grip.addEventListener('mousedown',e=>start(e,true));grip.addEventListener('touchstart',e=>start(e,true),{passive:false});
 window.addEventListener('resize',()=>{if(!document.body.classList.contains('resizing'))apply()});
 aside.addEventListener('transitionend',place);}
fitCanvas();
function layer(){const c=document.createElement('canvas');c.width=Math.round(LW*PR);c.height=Math.round(LH*PR);const x=c.getContext('2d');x.setTransform(PR,0,0,PR,0,0);x.imageSmoothingQuality='high';return c}
let view={s:Math.min((LW-20)/(W*0.75+0.25),(LH-20)/((H+0.5)*ratio)),ox:10,oy:10};
function fitView(){const pad=MOB.matches?48:10;const s=Math.min((LW-20)/(W*0.75+0.25),(LH-pad*2)/((H+0.5)*ratio));view={s,ox:(LW-(W*0.75+0.25)*s)/2,oy:(LH-(H+0.5)*ratio*s)/2}}
if(MOB.matches)fitView();
// 手机：画面风格和图层开关移到顶部半透明条；回到电脑尺寸时放回原处
{const top=document.getElementById('mTop'),sty=document.getElementById('style'),bar=document.querySelector('#mapWrap .filters.bar'),ctrls=document.querySelector('#mapWrap .controls'),home=sty.nextSibling;
 const place=()=>{if(MOB.matches){if(sty.parentNode!==top){top.append(sty,bar)}}else if(sty.parentNode===top){ctrls.insertBefore(sty,home);ctrls.after(bar)}};
 place();MOB.addEventListener?MOB.addEventListener('change',()=>{place();window.dispatchEvent(new Event('resize'))}):MOB.addListener(place);
 document.getElementById('fitBtn').onclick=()=>{fitView();base=null;terrCanvas=null;draw()};}
view.ox=(LW-(W*0.75+0.25)*view.s)/2+view.s*0.5;view.oy=(LH-(H+0.5)*ratio*view.s)/2+view.s*ratio*0.5;
const toPx=(x,y)=>{const p=hx(x,y);return [view.ox+p[0]*view.s,view.oy+p[1]*view.s]};
function hexPath(c,px,py,inset){const r=view.s*0.5-inset,k=ratio/0.866;c.beginPath();for(let i=0;i<6;i++){const a=Math.PI/3*i;c.lineTo(px+r*Math.cos(a),py+r*Math.sin(a)*k)}c.closePath()}
const LABEL={1:'营',2:'石',3:'铜',4:'金',5:'镇',6:'阎'};
// 建筑占的格子：几何里按格子类型记录，归到同类型最近的建筑上；没有几何就只画建筑所在格。
const buildingCells={};for(const [id,b] of Object.entries(D.buildings))buildingCells[id]=[[b.x,b.y]];
if(G&&G.buildingTiles){for(const [x,y,type] of G.buildingTiles){let best=null,bd=9;const [px,py]=hx(x,y);
 for(const [id,b] of Object.entries(D.buildings)){if(b.type!==type)continue;const [qx,qy]=hx(b.x,b.y);const d=Math.hypot(px-qx,py-qy);if(d<bd){bd=d;best=id}}
 if(best&&!(D.buildings[best].x===x&&D.buildings[best].y===y)&&bd<3)buildingCells[best].push([x,y])}}
let base=null;
// 原版底图：tools/season_assets.py 下载到本机的游戏贴图，按 TMX 图层顺序铺；缺图时退回纯色格子。
const ARTDATA=D.art||null,artImgs=[];let ART=ARTDATA;let artPending=0,artTimer=0;
if(ARTDATA){cv.style.background='#121a20';ARTDATA.images.forEach(([file],i)=>{const im=new Image();artPending++;im.onload=im.onerror=()=>{artPending--;base=null;clearTimeout(artTimer);artTimer=setTimeout(draw,artPending?120:0)};im.src=file.startsWith('data:')?file:ARTDATA.base+'/'+encodeURI(file);artImgs[i]=im})}
function drawArt(b,lower){const k=view.s/ART.tileW;for(const layer of ART.layers){if(!!layer.lower!==lower)continue;for(const [x,y,i] of layer.cells){const im=artImgs[i];if(!im||!im.complete||!im.naturalWidth)continue;const [file,w,h,ox,oy]=ART.images[i];
 const [cx,cy]=toPx(x,y);const tlx=cx-view.s/2,tly=cy-view.s*ratio/2;b.drawImage(im,tlx+ox*k,tly+(ART.tileH-h+oy)*k,w*k,h*k)}}}
let upper=null;
function drawBase(){base=layer();const b=base.getContext('2d');
 if(ART){drawArt(b,true);upper=layer();drawArt(upper.getContext('2d'),false);return}
 if(FLAT){b.fillStyle='#0e1318';b.fillRect(0,0,LW,LH);b.fillStyle='#232d35';b.strokeStyle='#2f3b45';b.lineWidth=1;
  if(G&&G.dataMesh){for(let x=0;x<G.width;x++){const col=G.dataMesh[x]||'';for(let y=0;y<col.length;y++){if(col[y]!=='1'&&!bKeyOwner.has(x+'_'+y))continue;const [px,py]=toPx(x,y);hexPath(b,px,py,0.5);b.fill();if(view.s>=14)b.stroke()}}}return}
 const st=getComputedStyle(document.documentElement);b.fillStyle=st.getPropertyValue('--tile');b.strokeStyle=st.getPropertyValue('--line');b.lineWidth=1;
 if(G&&G.dataMesh){for(let x=0;x<G.width;x++){const col=G.dataMesh[x]||'';for(let y=0;y<col.length;y++){if(col[y]!=='1')continue;const [px,py]=toPx(x,y);hexPath(b,px,py,0.5);b.fill();if(view.s>=9)b.stroke()}}}}
// 行军按道路走：在可走格上 BFS 求最短格子路径（游戏 navPath 也只走 Data 层非空格），求不出就走直线。
const walkable=(x,y)=>!G||!G.dataMesh?true:x>=0&&x<G.width&&y>=0&&y<G.height&&(G.dataMesh[x]||'')[y]==='1';
const NB=(x,y)=>{const o=x&1,d=stag>0?[[0,-1],[0,1],[-1,-1+o],[-1,o],[1,-1+o],[1,o]]:[[0,-1],[0,1],[-1,-o],[-1,1-o],[1,-o],[1,1-o]];return d.map(([dx,dy])=>[x+dx,y+dy])};
const pathCache=new Map();
function roadPath(ax,ay,bx,by){ax=Math.round(ax);ay=Math.round(ay);bx=Math.round(bx);by=Math.round(by);const key=ax+','+ay+'>'+bx+','+by;if(pathCache.has(key))return pathCache.get(key);
 let path=null;if(G&&G.dataMesh){const prev=new Map([[ax+','+ay,null]]);const q=[[ax,ay]];
  for(let i=0;i<q.length&&i<40000;i++){const [x,y]=q[i];if(x===bx&&y===by){path=[];let k=x+','+y;while(k){const [px,py]=k.split(',').map(Number);path.push([px,py]);k=prev.get(k)}path.reverse();break}
   for(const [nx,ny] of NB(x,y)){const k=nx+','+ny;if(prev.has(k)||!(walkable(nx,ny)||(nx===bx&&ny===by)))continue;prev.set(k,x+','+y);q.push([nx,ny])}}}
 if(!path)path=[[ax,ay],[bx,by]];pathCache.set(key,path);return path}
// 建筑（鼎）的触摸半径：缩小地图时也保留一个手指能点中的最小半径；行军单位的命中半径与之配套，用于把行军起终点挪出建筑触摸区
const B_TOUCH_MIN=22;function bTouchR(){return Math.max(view.s*0.5,B_TOUCH_MIN)}
function unitHitR(){return Math.max(Math.max(3,view.s*0.15)+2,view.s*0.2)}
function posAt(pts,seg,want){for(let i=1;i<pts.length;i++){if(want<=seg[i-1]||i===pts.length-1){const k=seg[i-1]?Math.max(0,Math.min(1,want/seg[i-1])):1;return [pts[i-1][0]+(pts[i][0]-pts[i-1][0])*k,pts[i-1][1]+(pts[i][1]-pts[i-1][1])*k,Math.atan2(pts[i][1]-pts[i-1][1],pts[i][0]-pts[i-1][0]),i]}want-=seg[i-1]}
 return [pts[0][0],pts[0][1],0,1]}
// 行军路线起点/终点落在某个建筑触摸区内时，截掉这段：单位的命中圆始终在建筑触摸圆之外，点建筑不会误点到行军玩家
function clipSpan(pts,seg,total){const need=bTouchR()+unitHitR()+2,oy=view.s*0.15;const cs=Object.values(D.buildings).map(b=>toPx(b.x,b.y));
 const inside=(q,c)=>Math.hypot(q[0]-c[0],q[1]-oy-c[1])<need;const zone=q=>cs.find(c=>inside(q,c));
 let s0=0,s1=total;const st=Math.max(0.5,total/400);const za=zone(pts[0]),zb=zone(pts[pts.length-1]);
 if(za)while(s0<total&&inside(posAt(pts,seg,s0),za))s0+=st;
 if(zb)while(s1>0&&inside(posAt(pts,seg,s1),zb))s1-=st;
 if(s1<s0){const m=(s0+s1)/2;s0=s1=m}return [s0,s1]}
// 行军路径：游戏原版是从出发格直线走到目的格（SeasonMoveLine），平铺画面仍沿道路逐格画，方便看走了哪条路
function mvPath(m){return FLAT?roadPath(m[3],m[4],m[5],m[6]):[[m[3],m[4]],[m[5],m[6]]]}
function alongPath(path,f,clip){const pts=path.map(([x,y])=>toPx(x,y));let total=0;const seg=[];for(let i=1;i<pts.length;i++){const d=Math.hypot(pts[i][0]-pts[i-1][0],pts[i][1]-pts[i-1][1]);seg.push(d);total+=d}
 const ff=Math.max(0,Math.min(1,f));let want=total*ff;if(clip&&total>0){const [s0,s1]=clipSpan(pts,seg,total);want=s0+(s1-s0)*ff}
 const [x,y,ang,i]=posAt(pts,seg,want);return [x,y,ang,pts,i]}
// 命中测试：建筑优先。点落在任一建筑触摸圆内就选最近的建筑，其他标识（玩家、驻守人数、事件图标）只在建筑之外才响应
// 选中玩家的事件图标（击杀/阵亡等）画在最上层，悬停时优先于建筑
function pick(p){const pe=hits.slice().reverse().find(o=>o.kind==='pe'&&Math.hypot(o.x-p[0],o.y-p[1])<=o.r);if(pe)return pe;let best=null,bd=Infinity;for(const o of hits){if(o.kind!=='b')continue;const d=Math.hypot(o.x-p[0],o.y-p[1]);if(d<=o.r&&d<bd){bd=d;best=o}}
 return best||hits.slice().reverse().find(o=>o.kind!=='b'&&Math.hypot(o.x-p[0],o.y-p[1])<=o.r)}
function moveAt(id,t){let best=null;for(const m of movesBy[id]||[]){if(m[1]<=t&&t<m[2])best=m;if(m[1]>t)break}return best}
const movesBy={};D.moves.forEach(m=>{(movesBy[m[0]]=movesBy[m[0]]||[]).push(m)});
// ── 游戏动态元素：骨骼动画逐帧精灵图（tools/season_sprites.cjs），按真实时间循环播放 ──
const SPR={};const UI={};
if(ARTDATA&&ARTDATA.sprites){for(const [k,e] of Object.entries(ARTDATA.sprites)){const im=new Image();im.onload=()=>draw();im.src=e.src;SPR[k]=Object.assign({im},e)}}
if(ARTDATA&&ARTDATA.ui){for(const [k,src] of Object.entries(ARTDATA.ui)){const im=new Image();im.onload=()=>draw();im.src=src;UI[k]=im}}
const SPRITES_OK=Object.keys(SPR).length>0;let hasSprites=SPRITES_OK;
// 骨骼单位 ≈ 游戏像素；地图格宽 tileW 对应屏幕 view.s
function sprite(key,px,py,mul,flip,alpha){const s=SPR[key];if(!s||!s.im.complete||!s.im.naturalWidth)return false;const f=Math.floor(performance.now()/1000*s.fps)%s.n;
 const k=view.s/(ART.tileW||180)/s.scale*(mul||1);const sx=(f%s.cols)*s.w,sy=Math.floor(f/s.cols)*s.h;ctx.save();ctx.globalAlpha=alpha==null?1:alpha;ctx.translate(px,py);if(flip)ctx.scale(-1,1);
 ctx.drawImage(s.im,sx,sy,s.w,s.h,-s.ax*k,-s.ay*k,s.w*k,s.h*k);ctx.restore();return true}
// ── 数据透视页：插件「血月数据透视」的表格（阴司列表、全场个人排名） ──
const INS=D.insight||null;const PAIR={recKillRoleNum:'killRoleNum',recKillGuardNum:'killGuardNum',recDieNum:'dieNum'};let insTab='roles',insSort=null;
function showPage(p){document.body.classList.toggle('ins',p==='insight');document.querySelectorAll('#pageTabs button').forEach(b=>b.classList.toggle('on',b.dataset.p===p));if(p==='insight')renderInsight();else{window.dispatchEvent(new Event('resize'))}}
function renderInsight(){if(!INS)return;const t=INS[insTab];const keys=t.keys;const q=document.getElementById('insSearch').value.trim().toLowerCase();const lg=document.getElementById('insLegion').value;
 const li=keys.indexOf('legionName'),ni=keys.indexOf('name'),ii=keys.indexOf('id');document.getElementById('insLegion').style.display=insTab==='roles'?'':'none';
 let rows=t.rows.map((r,i)=>({r,i})).filter(({r})=>(!q||r.some(v=>v!=null&&String(v).toLowerCase().includes(q)))&&(insTab!=='roles'||!lg||String(r[li])===lg));
 if(insSort&&insSort.tab===insTab){const k=insSort.col,d=insSort.dir;rows.sort((a,b)=>{const x=a.r[k],y=b.r[k];if(x==null&&y==null)return 0;if(x==null)return 1;if(y==null)return -1;return (typeof x==='number'&&typeof y==='number'?x-y:String(x).localeCompare(String(y),'zh'))*d})}
 const selfName=SELF?nameOf(SELF):'';
 const cell=(k,v)=>{if(v==null||v==='')return '<td class="n" style="color:var(--muted)">—</td>';if(k==='fightPower')return `<td class="n">${wan(v)}</td>`;if(k==='id')return `<td>${esc(v)}</td>`;return typeof v==='number'?`<td class="n">${v}</td>`:`<td>${esc(v)}</td>`};
 document.getElementById('insTable').innerHTML='<tr>'+t.columns.map((c,i)=>`<th data-i="${i}"${typeof (t.rows[0]||[])[i]==='number'?' class="n"':''}>${esc(c)}${insSort&&insSort.tab===insTab&&insSort.col===i?(insSort.dir>0?' ▲':' ▼'):''}</th>`).join('')+'</tr>'+
  rows.map(({r})=>{const me=insTab==='roles'?String(r[li]).trim()===String(selfName).trim():String(r[ni]).trim()===String(selfName).trim();
   return `<tr class="row${me?' me':''}" data-id="${esc(r[ii])}">`+r.map((v,i)=>i===ni&&insTab==='roles'&&D.roles[String(r[ii])]?`<td>${headHtml(String(r[ii]))}${esc(v)}</td>`:(PAIR[keys[i]]&&r[keys.indexOf(PAIR[keys[i]])]!=null&&v!=null&&r[keys.indexOf(PAIR[keys[i]])]!==v?cell(keys[i],v).replace('<td class="n"','<td class="n diff" title="透视统计 '+r[keys.indexOf(PAIR[keys[i]])]+'，录制 '+v+'"'):cell(keys[i],v))).join('')+'</tr>'}).join('');
 document.getElementById('insNote').textContent=`${rows.length} / ${t.rows.length} 行`+(INS.fetchedAt?` · 扫描于 ${new Date(INS.fetchedAt).toLocaleString('zh-CN',{hour12:false}).slice(0,-3)}${INS.complete?'':'（未扫完）'}`:'');
 document.querySelectorAll('#insTable th').forEach(th=>th.onclick=()=>{const i=+th.dataset.i;insSort={tab:insTab,col:i,dir:insSort&&insSort.tab===insTab&&insSort.col===i?-insSort.dir:(typeof (t.rows[0]||[])[i]==='number'?-1:1)};renderInsight()});
 // 单击选中一行；双击（手机上连点两下）打开个人战报
 if(insTab==='roles')document.querySelectorAll('#insTable tr.row').forEach(tr=>tr.onclick=()=>{const id=tr.dataset.id,now=performance.now();
  document.querySelectorAll('#insTable tr.sel').forEach(x=>x!==tr&&x.classList.remove('sel'));tr.classList.add('sel');
  if(insTap.id===id&&now-insTap.at<450){insTap={id:null,at:0};openRoleReport(id)}else insTap={id,at:now}})}
let insTap={id:null,at:0};
// ===== 个人战报：数据透视里双击玩家打开，和插件「血月数据透视」的玩家对战 / 守卫战报两页一致 =====
const REP=INS&&INS.reports||null;let irRid=null,irTab='players';
const isGuardId=id=>{const n=+id;return n>0&&n<1e5};
function irName(id){if(isGuardId(id))return '守卫';const r=D.roles[id];return (r&&r.name)||(REP&&REP.names[id])||('#'+id)}
function openRoleReport(rid){irRid=String(rid);irTab='players';document.getElementById('insList').style.display='none';document.getElementById('insRole').style.display='';renderRoleReport();document.getElementById('insightPage').scrollTop=0}
function closeRoleReport(){irRid=null;document.getElementById('insRole').style.display='none';document.getElementById('insList').style.display=''}
function renderRoleReport(){const rid=irRid;if(!rid)return;const all=((REP&&REP.byRole[rid])||[]).map(i=>REP.rows[i]);
 const players=all.filter(r=>r[1]&&r[2]&&!isGuardId(r[1])&&!isGuardId(r[2])),guards=all.filter(r=>isGuardId(r[1])||isGuardId(r[2]));
 const comp=(REP&&REP.complete[rid])||{},gk=guards.filter(r=>r[3]===rid).length;
 const t=INS.roles,k=t.keys,row=t.rows.find(r=>String(r[k.indexOf('id')])===rid)||[],g=key=>row[k.indexOf(key)];
 document.getElementById('irHead').innerHTML=(D.roles[rid]?headHtml(rid):'')+esc(g('name')||irName(rid))+` <small style="color:var(--muted);font-weight:400">${esc(g('legionName')||'')}${g('sName')?' · '+esc(g('sName')):''} · ID ${esc(rid)}</small>`;
 document.getElementById('irSum').innerHTML=[['排名',g('rank')],['积分',g('score')],['杀敌',g('killRoleNum')],['攻城',g('killGuardNum')],['死亡',g('dieNum')],['主动复活',g('activeReviveCount')],['战力',g('fightPower')!=null?wan(g('fightPower')):null]].filter(x=>x[1]!=null&&x[1]!=='').map(([a,b])=>`${a} <b style="color:var(--text)">${esc(b)}</b>`).join('　');
 document.getElementById('irTabs').innerHTML=[['players',`玩家对战（${players.length} 条${comp.players?'':' · 未拉完'}）`],['guards',`守卫战报（${gk} 次击杀 / ${guards.length} 条${comp.guards?'':' · 未拉完'}）`]].map(([key,lbl])=>`<button data-k="${key}" class="${irTab===key?'on':''}">${lbl}</button>`).join('');
 document.querySelectorAll('#irTabs button').forEach(b=>b.onclick=()=>{irTab=b.dataset.k;renderRoleReport()});
 const list=irTab==='players'?players:guards;const bj=ms=>ms?new Date(ms).toLocaleTimeString('zh-CN',{hour12:false,timeZone:'Asia/Shanghai'}):'—';
 const rt=ms=>ms&&D.origin?(ms-D.origin)/1000:null;const num=v=>v==null||v===''?'—':esc(v);
 document.getElementById('irTable').innerHTML='<tr><th>回放时刻</th><th>时间</th><th>对手</th><th>输赢</th><th>攻守</th><th>地点</th><th class="n">玩家体力</th><th class="n">对手体力</th><th class="n">玩家战力</th><th class="n">对手战力</th></tr>'+
  (list.map(r=>{const atk=r[1]===rid,o=atk?r[2]:r[1],t=rt(r[0]);const res=r[3]?(r[3]===rid?'<span class="win">胜</span>':'<span class="lose">负</span>'):'<span style="color:var(--muted)">未结算</span>';
   return `<tr class="row" data-t="${t==null?'':t}"><td>${t==null?'—':fmt(t)}</td><td>${bj(r[0])}</td><td>${D.roles[o]?headHtml(o):''}${esc(irName(o))}</td><td>${res}</td><td>${atk?'进攻':'防守'}</td><td>${num(r[4])}</td><td class="n">${num(atk?r[5]:r[6])}</td><td class="n">${num(atk?r[6]:r[5])}</td><td class="n">${(atk?r[7]:r[8])!=null?wan(atk?r[7]:r[8]):'—'}</td><td class="n">${(atk?r[8]:r[7])!=null?wan(atk?r[8]:r[7]):'—'}</td></tr>`}).join('')||`<tr><td colspan="10" class="filters">本机缓存里没有${esc(irName(rid))}的${irTab==='players'?'玩家对战':'守卫战报'}（需要先在插件「血月数据透视」里拉取他的战报）</td></tr>`);
 document.querySelectorAll('#irTable tr.row').forEach(tr=>tr.onclick=()=>{const t=tr.dataset.t;irToReplay(t===''?null:+t)})}
function irToReplay(t){const rid=irRid;showPage('replay');if(rid&&D.roles[rid]&&!PV.has(rid))pvToggle(rid);if(t!=null){T=Math.max(R0,Math.min(RE(),t));draw()}}
document.getElementById('irBack').onclick=closeRoleReport;document.getElementById('irReplay').onclick=()=>irToReplay(null);
if(INS){const sel=document.getElementById('insLegion');[...new Set(INS.roles.rows.map(r=>r[INS.roles.keys.indexOf('legionName')]).filter(Boolean))].sort().forEach(n=>{const o=document.createElement('option');o.value=n;o.textContent=n;sel.append(o)});
 document.querySelectorAll('#pageTabs button').forEach(b=>b.onclick=()=>showPage(b.dataset.p));document.getElementById('insightBtn').onclick=()=>showPage('insight');document.getElementById('insBack').onclick=()=>showPage('replay');
 document.querySelectorAll('#insTabs button').forEach(b=>b.onclick=()=>{insTab=b.dataset.k;document.querySelectorAll('#insTabs button').forEach(x=>x.classList.toggle('on',x===b));renderInsight()});
 document.getElementById('insSearch').oninput=renderInsight;sel.onchange=renderInsight}
else{document.getElementById('pageTabs').style.display='none';document.getElementById('insightBtn').style.display='none'}
// 头像：art.avatars.images 是内嵌 data URI，roles 指向其中一张；没有的玩家用阴司色的首字
const AVS=(ARTDATA&&ARTDATA.avatars)||{},AVI={};
function avImg(key){if(key==null)return null;if(!AVI[key]){const src=key==='guard'?(AVS.frames||{}).guard:(AVS.images||{})[key];if(!src)return null;const im=new Image();im.onload=()=>{if(!playing)draw()};im.src=src;AVI[key]=im}const im=AVI[key];return im.complete&&im.naturalWidth?im:null}
const FRAMEI={};function frameImg(side){if(!FRAMEI[side]){const src=(AVS.frames||{})[side];if(!src)return null;FRAMEI[side]=new Image();FRAMEI[side].src=src}const im=FRAMEI[side];return im.complete&&im.naturalWidth?im:null}
// 战旗：role.flag = flagId。本地配置 SeasonWarRestraintCfg 只有 1–4（火魂幡 qizhi1、土壁幡 qizhi2、风息幡 qizhi3、水敛幡 qizhi4），
// 新赛季的 5–8 按同样顺序对应（(id-1)%4+1），没有素材时不画
const FLAGN={1:'火魂幡',2:'土壁幡',3:'风息幡',4:'水敛幡'};function flagNo(rid){const f=+((D.roles[rid]||{}).flag||0);return f>0?((f-1)%4)+1:0}
function flagSrc(rid){const n=flagNo(rid);return n&&ARTDATA&&ARTDATA.ui?ARTDATA.ui['flag'+n]||'':''}
function flagHtml(rid){const s=flagSrc(rid);return s?`<img class="flg" src="${s}" alt="" title="战旗：${FLAGN[flagNo(rid)]}">`:''}
function headHtml(rid,big){const r=D.roles[rid]||{};const k=(AVS.roles||{})[rid];const src=k!=null?(AVS.images||{})[k]:'';const me=SELF&&String(r.legion)===String(SELF);
 return `<span class="hd${me?' me':''}${big?' big':''}"${src?'':` style="background:${colorOf(r.legion)}"`}>${src?`<img src="${src}" alt="">`:esc(String(r.name||'?').trim().slice(0,1))}</span>${flagHtml(rid)}`}
function uiImg(key,x,y,w,h){const im=UI[key];if(!im||!im.complete||!im.naturalWidth)return false;ctx.drawImage(im,x,y,w,h);return true}
// 领地：照游戏 SeasonSourceMap._resolveTileForce —— 可走格按连通块归到相邻建筑；相邻建筑都属同一阴司才算它的领地，录制者阴司优先。
const bKeyOwner=(()=>{const m=new Map();for(const [id,cells] of Object.entries(buildingCells))for(const [x,y] of cells)m.set(x+'_'+y,id);return m})();
let compOf=null,compAdj=null;
function buildComponents(){compOf=new Map();compAdj=[];if(!G||!G.dataMesh)return;let c=0;
 for(let x=0;x<G.width;x++)for(let y=0;y<G.height;y++){const k=x+'_'+y;if(!walkable(x,y)||bKeyOwner.has(k)||compOf.has(k))continue;
  const q=[[x,y]];compOf.set(k,c);const adj=new Set();for(let i=0;i<q.length;i++){const [qx,qy]=q[i];for(const [nx,ny] of NB(qx,qy)){const nk=nx+'_'+ny;if(bKeyOwner.has(nk)){adj.add(bKeyOwner.get(nk));continue}
   if(!walkable(nx,ny)||compOf.has(nk))continue;compOf.set(nk,c);q.push([nx,ny])}}compAdj[c++]=[...adj]}}
let terrKey='',terrCanvas=null;
function territory(owners){if(!G||!G.dataMesh)return null;if(!compOf)buildComponents();const key=JSON.stringify(owners);
 if(key+FLAT===terrKey&&terrCanvas&&terrCanvas._s===view.s&&terrCanvas._ox===view.ox&&terrCanvas._oy===view.oy)return terrCanvas;
 terrKey=key+FLAT;terrCanvas=layer();Object.assign(terrCanvas,{_s:view.s,_ox:view.ox,_oy:view.oy});
 const t=terrCanvas.getContext('2d');const force=(x,y)=>{const k=x+'_'+y;if(bKeyOwner.has(k))return owners[bKeyOwner.get(k)]||'';const c=compOf.get(k);if(c==null)return '';
  const list=compAdj[c].map(id=>owners[id]||'');if(SELF&&list.includes(SELF))return SELF;const f=list[0];if(!f)return '';return list.every(o=>o===f)?f:''};
 for(let x=0;x<G.width;x++)for(let y=0;y<G.height;y++){if(!walkable(x,y)&&!bKeyOwner.has(x+'_'+y))continue;const o=force(x,y);if(!o)continue;const [px,py]=toPx(x,y);
  hexPath(t,px,FLAT?py:py-view.s*0.11,FLAT?1:0.5);t.fillStyle=colorOf(o);if(FLAT){t.globalAlpha=.30;t.fill()}t.globalAlpha=FLAT?.55:1;t.lineWidth=FLAT?1:Math.max(1.2,view.s*0.02);t.strokeStyle=colorOf(o);t.stroke()}
 t.globalAlpha=1;return terrCanvas}
// 鼎旁的头像：和游戏顶栏一样取建筑上的前 3 个驻守玩家（members 顺序），多出来的显示 +N；放大后在头像下写名字
let CELL2B=null;function bKeyOfCell(x,y){if(!CELL2B){CELL2B=new Map();for(const [bid,cells] of Object.entries(buildingCells))for(const c of cells)CELL2B.set(Math.round(c[0])+'_'+Math.round(c[1]),bid)}const k=x+'_'+y;return D.buildings[k]?k:(CELL2B.get(k)||null)}
// 驻守头像：照游戏，头像紧挨着排、不留缝也不写名字；人多时整体缩小（1 人 1.0，2 人 0.82，3 人 0.78）；战旗在左上角
function drawHeads(id,cx,cy,sz0,list){const all=list||[...queueState(id,T).members.keys()];if(!all.length)return;const ids=all.slice(0,3);const sz=sz0*[1,1,0.82,0.78][ids.length];const top=cy-sz/2;
 const more=all.length>3&&document.getElementById('showMarks').checked?sz*0.9:0;// +N 属于人数标记，跟着勾选框一起隐藏
 let x0=cx-(ids.length*sz+more)/2;
 ctx.save();ctx.textAlign='center';ctx.textBaseline='top';
 ids.forEach((rid,i)=>{const r=D.roles[rid]||{};const hx=x0+i*sz,hy=top;const me=SELF&&String(r.legion)===String(SELF);const im=avImg((AVS.roles||{})[rid]);
  if(im)ctx.drawImage(im,hx,hy,sz,sz);else{ctx.fillStyle=colorOf(r.legion);ctx.fillRect(hx,hy,sz,sz);ctx.fillStyle='#fff';ctx.font=`bold ${sz*0.5}px "Microsoft YaHei",sans-serif`;ctx.textBaseline='middle';ctx.fillText(String(r.name||'?').trim().slice(0,1),hx+sz/2,hy+sz/2);ctx.textBaseline='top'}
  // 头像框：照游戏原图的颜色和粗细（约为头像边长的 4~6%）自己画，框压在头像边缘上
  {const lw=Math.max(1.5,sz*0.065),o=lw*0.2;ctx.save();ctx.lineJoin='miter';ctx.strokeStyle=me?'rgb(45,178,172)':'rgb(236,89,88)';ctx.lineWidth=lw;ctx.strokeRect(hx-o,hy-o,sz+o*2,sz+o*2);ctx.restore()}
  if(sz>=22){const fn=flagNo(rid);if(fn){const fw=sz*0.34,fh=fw*28/23;uiImg('flag'+fn,hx-fw*0.3,hy-fh*0.3,fw,fh)}}});
 if(more){const ox=x0+ids.length*sz+sz*0.12;ctx.font=`bold ${sz*0.4}px sans-serif`;ctx.textBaseline='middle';ctx.textAlign='left';ctx.lineWidth=3;ctx.strokeStyle='rgba(0,0,0,.85)';ctx.strokeText('+'+(all.length-3),ox,top+sz/2);ctx.fillStyle='#fff';ctx.fillText('+'+(all.length-3),ox,top+sz/2)}
 ctx.restore()}
function hpRecentlyDropped(id,t){const tr=D.buildingTrack[id];if(!tr)return false;for(let i=tr.length-1;i>0;i--){if(tr[i][0]>t)continue;if(tr[i][0]<t-10)return false;if(tr[i][2]<tr[i-1][2])return true}return false}
// 原版字体是游戏自带的书法体，这里用系统楷体近似；字间距照原版拉开
const UIFONT='"STKaiti","KaiTi","Kaiti SC","KaiTi_GB2312","楷体",serif';
function spaced(t,sp){let w=0;for(const ch of t)w+=ctx.measureText(ch).width;return w+sp*Math.max(0,[...t].length-1)}
function drawSpaced(t,x,y,sp,col,lw){let cx=x;for(const ch of t){const w=ctx.measureText(ch).width;ctx.lineWidth=lw;ctx.strokeText(ch,cx+w/2,y);ctx.fillStyle=col;ctx.fillText(ch,cx+w/2,y);cx+=w+sp}}
function topUI(b,id,tr,owner,px,py){if(view.s<48)return;const H=view.s*ratio,k=view.s/(ART.tileW||180);
 const fs=Math.max(9,view.s*0.14),y1=py+H*0.3+(ART.tileUiOffsetY||0)*k;const ours=owner&&owner===SELF;
 ctx.save();ctx.textAlign='center';ctx.textBaseline='middle';ctx.lineJoin='round';ctx.strokeStyle='rgba(8,12,12,.9)';
 const title=(TYPES[b.type]||['建筑'])[0],num=BNUM[id]||'';ctx.font=`bold ${fs}px ${UIFONT}`;const sp=fs*0.32,tw=spaced(title,sp),br=fs*0.72,gap=fs*0.3;
 const x0=px-(tw+gap+br*2)/2;drawSpaced(title,x0,y1,sp,'#fff',Math.max(2,fs*0.2));
 const bx=x0+tw+gap+br;if(!uiImg('nameBack',bx-br,y1-br*1.02,br*2,br*2*28/26)){ctx.beginPath();ctx.arc(bx,y1,br,0,Math.PI*2);ctx.fillStyle='rgba(0,0,0,.85)';ctx.fill()}
 ctx.font=`bold ${fs*0.92}px "Arial Rounded MT Bold",Arial,sans-serif`;ctx.fillStyle='#fff';ctx.fillText(num,bx,y1+fs*0.04);
 let y=y1+fs*1.45;
 if(owner){ctx.font=`bold ${fs*0.95}px ${UIFONT}`;const nm=String(nameOf(owner)).replace(/\s*\|\s*/,' | '),s2=fs*0.12;drawSpaced(nm,px-spaced(nm,s2)/2,y,s2,ours?GREEN:RED,Math.max(2,fs*0.2))}
 y+=fs*0.85;
 if(document.getElementById('showHp').checked&&tr&&tr[3]>0){const bw=view.s*0.9,bh=Math.max(6,view.s*0.13),bx0=px-bw/2,fw=bw*0.86,f=Math.max(0,Math.min(1,tr[2]/tr[3]));
  ctx.save();ctx.beginPath();ctx.roundRect?ctx.roundRect(bx0,y,bw,bh,bh/2):ctx.rect(bx0,y,bw,bh);ctx.clip();
  if(!uiImg('hpBack',bx0,y,bw,bh)){ctx.fillStyle='rgba(0,0,0,.55)';ctx.fillRect(bx0,y,bw,bh)}
  if(f>0){ctx.beginPath();ctx.roundRect?ctx.roundRect(bx0,y,Math.max(bh,fw*f),bh,bh/2):ctx.rect(bx0,y,fw*f,bh);ctx.clip();/* 和游戏一样：我方用 tianshujindu01（青绿），其他（敌方、无主）用 tianshujindu05（红） */if(!uiImg(ours?'hpGreen':'hpRed',bx0,y,fw,bh)){ctx.fillStyle=ours?'#2fb3ad':'#e04848';ctx.fillRect(bx0,y,fw,bh)}}
  ctx.restore();
  if(view.s>=70){ctx.font=`bold ${bh*0.92}px ${UIFONT}`;ctx.lineWidth=Math.max(2,bh*0.18);const txt=Math.round(tr[2])+'/'+Math.round(tr[3]);ctx.strokeText(txt,bx0+fw/2,y+bh/2+1);ctx.fillStyle='#fff';ctx.fillText(txt,bx0+fw/2,y+bh/2+1)}
  y+=bh}
 ctx.restore();
 // 驻守头像和游戏一样画在鼎的上方（名字行往上约一格高）
 if(document.getElementById('showHeads').checked){const sz=Math.max(14,view.s*0.27);drawHeads(id,px,y1-view.s*0.83,sz)}}
let T=0,playing=false,hover=null,hits=[];
// ===== 玩家视角：选一名或多名玩家，画整场轨迹 =====
const PV=new Map();const PVCOL=['#ffd84a','#ff5ad1','#4ad8ff','#ff8a3d','#b4ff4a','#c79bff','#ffffff','#ff4a4a','#4affc0','#ffb0b0'];
const pvOnly=document.getElementById('pvOnly'),pvFollow=document.getElementById('pvFollow');
const trailCache=new Map();
// 轨迹点 [t,x,y,行军中?]：行军按道路逐格插值时间，停留点取自玩家快照里的坐标。
function trailOf(id){if(trailCache.has(id))return trailCache.get(id);const pts=[];
 for(const s of D.roleTrack[id]||[])if(s[2]!=null&&s[1]!==0&&s[1]!==5&&(s[2]||s[3]))pts.push([s[0],s[2],s[3],0]);  // 未入场/观战和 (0,0) 占位坐标不算
 for(const m of movesBy[id]||[]){const path=mvPath(m),n=path.length;path.forEach(([x,y],i)=>pts.push([m[1]+(m[2]-m[1])*(n>1?i/(n-1):1),x,y,1,[m[1]]]))}
 pts.sort((a,b)=>a[0]-b[0]);const out=[];for(const p of pts){const l=out[out.length-1];if(l&&Math.round(l[1])===Math.round(p[1])&&Math.round(l[2])===Math.round(p[2])){if(p[3])l[3]=1;if(p[4])l[4]=(l[4]||[]).concat(p[4]);continue}out.push(p)}
 trailCache.set(id,out);return out}
function pvPos(id){const tr=at(D.roleTrack[id],T);if(!tr||tr[1]===0)return null;const m=moveAt(id,T);
 if(m){const [px,py]=alongPath(mvPath(m),(T-m[1])/(m[2]-m[1]),true);return [px,py,tr]}if(tr[2]==null)return null;const [px,py]=toPx(tr[2],tr[3]);return [px,py,tr]}
function drawTrails(){if(!PV.size)return;ctx.save();ctx.lineJoin='round';ctx.lineCap='round';
 for(const [id,col] of PV){const pts=trailOf(id).filter(p=>p[0]>=R0&&p[0]<=RE());if(pts.length<2)continue;const px=pts.map(p=>toPx(p[1],p[2]));
  // 相邻两点隔得远（阵亡回营、断线重进）就断开，不画连线，新起点画一个空心圈。
  // 原版画面的行军是鼎到鼎直线，一段行军本身就可能很长：同一次行军的两点之间不算断开
  const sameMv=i=>{const a=pts[i-1][4],b=pts[i][4];return !!(a&&b&&a.some(v=>b.includes(v)))};
  const jump=i=>!sameMv(i)&&Math.hypot(px[i][0]-px[i-1][0],px[i][1]-px[i-1][1])>view.s*1.3;
  const path=(from,to)=>{ctx.beginPath();ctx.moveTo(px[from][0],px[from][1]);for(let i=from+1;i<=to;i++){if(jump(i))ctx.moveTo(px[i][0],px[i][1]);else ctx.lineTo(px[i][0],px[i][1])}};
  let k=-1;for(let i=0;i<pts.length;i++)if(pts[i][0]<=T)k=i;
  const w=Math.max(2,view.s*0.07);
  if(END.checked&&k<pts.length-1){path(Math.max(0,k),pts.length-1);ctx.globalAlpha=.3;ctx.lineWidth=w*0.8;ctx.strokeStyle=col;ctx.setLineDash([view.s*0.08,view.s*0.1]);ctx.stroke();ctx.setLineDash([])}
  if(k>0){ctx.save();conveyor(()=>path(0,k),col,w+1,.95);ctx.restore();for(let i=1;i<=k;i++)if(!jump(i))dirMarks(ctx,px[i-1][0],px[i-1][1],px[i][0],px[i][1],col,Math.max(10,view.s*0.2))}// 已走过的轨迹也用传送带，滚动方向就是行进方向
  for(let i=1;i<=(END.checked?pts.length-1:k);i++){if(!jump(i))continue;ctx.globalAlpha=i<=k?1:.35;ctx.beginPath();ctx.arc(px[i][0],px[i][1],Math.max(4,view.s*0.09),0,Math.PI*2);ctx.lineWidth=2;ctx.strokeStyle=col;ctx.stroke()}
  ctx.globalAlpha=1;const dr=Math.max(2,view.s*0.045);
  for(let i=0;i<=Math.max(k,END.checked?pts.length-1:k);i++){if(pts[i][3])continue;ctx.beginPath();ctx.arc(px[i][0],px[i][1],dr,0,Math.PI*2);ctx.fillStyle=col;ctx.globalAlpha=i<=k?1:.35;ctx.fill();ctx.strokeStyle='rgba(0,0,0,.7)';ctx.lineWidth=1;ctx.stroke()}
  ctx.globalAlpha=1;const [sx,sy]=px[0];ctx.font=`bold ${Math.max(9,view.s*0.09)}px "Microsoft YaHei",sans-serif`;ctx.textAlign='center';ctx.textBaseline='middle';ctx.lineWidth=3;ctx.strokeStyle='#000';ctx.strokeText('起',sx,sy);ctx.fillStyle=col;ctx.fillText('起',sx,sy)}
 ctx.restore()}
function drawPvMarkers(){if(!PV.size)return;ctx.save();
drawPvEvents();
 for(const e of []){const s=at(D.roleTrack[e[3]],e[0]-0.01)||at(D.roleTrack[e[3]],e[0]);if(!s||s[2]==null)continue;const [x,y]=toPx(s[2],s[3]);const r=Math.max(4,view.s*0.07);
  ctx.strokeStyle='#000';ctx.lineWidth=4;ctx.beginPath();ctx.moveTo(x-r,y-r);ctx.lineTo(x+r,y+r);ctx.moveTo(x+r,y-r);ctx.lineTo(x-r,y+r);ctx.stroke();ctx.strokeStyle=PV.get(String(e[3]));ctx.lineWidth=2;ctx.stroke()}
 for(const [id,col] of PV){const p=pvPos(id);if(!p)continue;const [x,y,tr]=p;const r=Math.max(8,view.s*0.26);
  ctx.globalAlpha=.9;ctx.lineWidth=Math.max(2,view.s*0.03);ctx.strokeStyle=col;ctx.beginPath();ctx.ellipse(x,y,r,r*ratio/0.866*0.7,0,0,Math.PI*2);ctx.stroke();ctx.globalAlpha=1;
  const nm=(D.roles[id]&&D.roles[id].name)||('#'+id);const fs=Math.max(11,Math.min(15,view.s*0.11));ctx.font=`bold ${fs}px "Microsoft YaHei",sans-serif`;ctx.textAlign='center';ctx.textBaseline='top';ctx.lineWidth=4;ctx.strokeStyle='#000';
  const label=nm+(tr[1]===4?'（阵亡）':'');ctx.strokeText(label,x,y+r*0.75);ctx.fillStyle=col;ctx.fillText(label,x,y+r*0.75)}
 ctx.restore();
 if(pvFollow.checked&&PV.size&&!drag){const ps=[...PV.keys()].map(pvPos).filter(Boolean);if(ps.length){const cx=ps.reduce((a,p)=>a+p[0],0)/ps.length,cy=ps.reduce((a,p)=>a+p[1],0)/ps.length;
  const dx=LW/2-cx,dy=LH/2-cy;if(Math.abs(dx)>LW*0.2||Math.abs(dy)>LH*0.2){view.ox+=dx*0.5;view.oy+=dy*0.5;base=null;terrCanvas=null;requestAnimationFrame(draw)}}}}
// ----- 时间范围 -----
// 时间轴的起点 R0、终点 R1；HI() 是数据显示的上限：勾「到终点」时是终点，否则是当前时刻
let R0=0,R1=Infinity;const END=document.getElementById('endMode');const RE=()=>Math.min(R1,D.duration),HI=()=>END.checked?RE():T;
function setRange(a,b){R0=Math.max(0,a==null?0:a);R1=b==null?Infinity:b;if(R1<R0)[R0,R1]=[R1,R0];if(T<R0)T=R0;if(T>RE())T=RE();pvMarksCache=null;pvChipKey='';draw()}
// 起始点之后已走完的行军画成淡色路线（起始点在开头时不画，免得整场路线糊满地图；只显示选中的人时由 drawTrails 按各自颜色画，这里不重复）；按颜色合并成一条路径，缓存到行军结束数变化或视图变化
let mvHist={key:'',c:null};
// 线段方向标记：沿 a→b 每隔一段画一个带深色描边的三角箭头（和线同色时靠描边区分），静态
function dirMarks(g,ax,ay,bx,by,col,w){const L=Math.hypot(bx-ax,by-ay);if(L<w*1.2)return;const h=w*0.8,img=null,ang=Math.atan2(by-ay,bx-ax),sp=Math.max(w*2.6,view.s*0.45),n=Math.max(1,Math.floor(L/sp));
 for(let i=0;i<n;i++){const f=(i+0.5)/n,x=ax+(bx-ax)*f,y=ay+(by-ay)*f;g.save();g.translate(x,y);g.rotate(ang);
  if(img)g.drawImage(img,-w/2,-h/2,w,h);else{g.beginPath();g.moveTo(w/2,0);g.lineTo(-w/2,-h/2);g.lineTo(-w*0.15,0);g.lineTo(-w/2,h/2);g.closePath();g.globalAlpha=1;g.lineJoin='round';g.lineWidth=Math.max(2,w*0.22);g.strokeStyle='rgba(10,10,10,.9)';g.stroke();g.fillStyle=col;g.fill()}g.restore()}}
function drawMoveHistory(onlyM){if(R0<=0||onlyM)return;let n=0;for(const m of D.moves)if(m[1]>=R0&&m[2]<=HI()&&!(onlyM&&!PV.has(String(m[0]))))n++;if(!n)return;
 const vk=[view.s,view.ox,view.oy,LW,LH,R0,onlyM?[...PV.keys()].join(','):'',FLAT].join('|'),key=vk+'|'+n;
 // 播放中只要视图没变，最多每 0.4 秒重建一次（几千条行军时重建要几十毫秒）
 if(mvHist.key!==key&&!(playing&&mvHist.vk===vk&&performance.now()-mvHist.at<400)){const c=layer(),g=c.getContext('2d');g.lineJoin='round';g.lineCap='round';const byCol=new Map();
  for(const m of D.moves){if(m[1]<R0||m[2]>HI()||(onlyM&&!PV.has(String(m[0]))))continue;const r=D.roles[m[0]];const col=r&&r.legion===SELF&&SELF?GREEN:colorOf(r&&r.legion);let segs=byCol.get(col);if(!segs){segs=new Set();byCol.set(col,segs)}
   const path=mvPath(m);for(let i=1;i<path.length;i++){const a=Math.round(path[i-1][0])+','+Math.round(path[i-1][1]),b=Math.round(path[i][0])+','+Math.round(path[i][1]);segs.add(onlyM||a<b?a+'>'+b:b+'>'+a)}}
  const dirSegs=new Map(byCol);for(const [col,segs] of byCol){const p=new Path2D();for(const s of segs){const [a,b]=s.split('>').map(v=>v.split(',').map(Number));const [ax,ay]=toPx(a[0],a[1]),[bx,by]=toPx(b[0],b[1]);p.moveTo(ax,ay);p.lineTo(bx,by)}byCol.set(col,p)}
  const w=Math.max(1.5,view.s*0.04);for(const p of byCol.values()){g.strokeStyle='rgba(0,0,0,.45)';g.lineWidth=w+2;g.stroke(p)}g.globalAlpha=.7;for(const [col,p] of byCol){g.strokeStyle=col;g.lineWidth=w;g.stroke(p)}g.globalAlpha=1;
  // 只看选中玩家时线少，给每段画上方向箭头
  if(onlyM)for(const [col,segs] of dirSegs)for(const sg of segs){const [a,b]=sg.split('>').map(v=>v.split(',').map(Number));const [ax,ay]=toPx(a[0],a[1]),[bx,by]=toPx(b[0],b[1]);dirMarks(g,ax,ay,bx,by,col,Math.max(8,view.s*0.1))}
  mvHist={key,vk,c,at:performance.now()}}
 ctx.drawImage(mvHist.c,0,0,LW,LH)}
// ----- 选中玩家的事件：击杀 / 击杀守卫 / 阵亡 / 重生，按格子聚合 -----
function cellAt(id,t){const m=moveAt(id,t);if(m){const path=roadPath(m[3],m[4],m[5],m[6]);const f=Math.max(0,Math.min(1,(t-m[1])/(m[2]-m[1])));const c=path[Math.round(f*(path.length-1))];return [Math.round(c[0]),Math.round(c[1])]}
 const s=at(D.roleTrack[id],t);if(!s||s[2]==null||(!s[2]&&!s[3]))return null;return [Math.round(s[2]),Math.round(s[3])]}
// 建筑编号和游戏一致（getBuildingDisplayNameAt）：同类建筑按 y 再按 x 排序后依次编号，两位数补零，如「石鼎 35」
const BNUM={};{const cnt={};Object.entries(D.buildings).sort((a,b)=>a[1].y-b[1].y||a[1].x-b[1].x).forEach(([id,b])=>{cnt[b.type]=(cnt[b.type]||0)+1;BNUM[id]=String(cnt[b.type]).padStart(2,'0')})}
function bname(id){const b=D.buildings[id]||{};return (TYPES[b.type]||['建筑'])[0]+' '+(BNUM[id]||'')}
// 首占：游戏在开打后固定时刻按当时归属写入 firstOccupied（阴司 → 结算时刻）。表里同时给出首次占领、当前归属和易手次数
const FO=D.firstOccupied||{};const FO_IDS=Object.keys(D.buildings).filter(id=>D.buildings[id].type===4||D.buildings[id].type===6).sort((a,b)=>D.buildings[b].type-D.buildings[a].type||(+BNUM[a])-(+BNUM[b]));
// renderFirst 会在初次 draw 时调用，那时 const esc 还没初始化，这里用提升的函数声明
function escF(v){return String(v==null?'':v).replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'})[c])}
let foKey='';function renderFirst(){const tb=document.getElementById('foTable');if(!tb)return;if(!FO_IDS.length){tb.closest('.card').style.display='none';return}
 const rows=FO_IDS.map(id=>{const tr=D.buildingTrack[id]||[];const fo=(FO[id]||[]).slice().sort((a,b)=>a[1]-b[1]);const st=fo.length?fo[0][1]:null;
  const firstCap=tr.find(r=>r[1]);let changes=0,prev='';for(const r of tr){if(r[0]>T)break;if(r[1]!==prev){if(prev)changes++;prev=r[1]}}/* 易手：从有主变成别人或无主算一次 */const cur=(at(tr,T)||[])[1]||'';
  const lg=k=>k?`<span class="sw" style="background:${colorOf(k)}"></span>${escF(nameOf(k))}`:'<span style="color:var(--muted)">无主</span>';
  const foCell=st==null?'<span style="color:var(--muted)">—</span>':(T>=st?lg(String(fo[0][0]))+`<br><small style="color:var(--muted)">${fmt(st)} 结算</small>`:`<span style="color:var(--muted)">待结算 ${fmt(st)}</span>`);
  const capCell=firstCap&&firstCap[0]<=T?lg(firstCap[1])+`<br><small style="color:var(--muted)">${fmt(firstCap[0])}</small>`:'<span style="color:var(--muted)">—</span>';
  return `<tr class="row" data-id="${escF(id)}" style="cursor:pointer"><td><b>${escF(bname(id))}</b></td><td>${foCell}</td><td>${capCell}</td><td>${lg(cur)}</td><td>${changes}</td></tr>`}).join('');
 if(rows===foKey)return;foKey=rows;
 const sts=[].concat(...FO_IDS.map(id=>(FO[id]||[]).map(x=>x[1])));document.getElementById('foNote').textContent=sts.length?`开打 ${fmt(Math.min(...sts))} 按当时归属结算`:'';
 tb.innerHTML='<tr><th>建筑</th><th>首占</th><th>首次占领</th><th>当前归属</th><th>易手</th></tr>'+rows;
 tb.querySelectorAll('tr.row').forEach(tr=>tr.onclick=()=>openQueue(tr.dataset.id))}
function buildingAt(x,y){for(const [bid,cells] of Object.entries(buildingCells))if(cells.some(c=>Math.round(c[0])===x&&Math.round(c[1])===y)){return bname(bid)}return null}
const KIND={kill:['击杀玩家','⚔','#ffd84a'],guard:['击杀守卫','🛡','#5fd3a0'],death:['阵亡','☠','#ff6a6a'],respawn:['重生','↻','#7ddcff'],revive:['主动复活','✚','#c08bff']};
// 事件图标用矢量画，不依赖系统字体：击杀玩家=交叉双剑，击杀守卫=盾牌，阵亡=骷髅头，重生=循环箭头
// 传送带效果：深色描边 + 阵营色带 + 带内一串浅色短条沿方向滚动（相位按真实时间走，暂停时也在动）
// trace() 负责建路径（beginPath/moveTo/lineTo），按路径前进方向滚动
function conveyor(trace,col,w,alpha){const ph=performance.now()/1000;ctx.save();ctx.lineJoin='round';ctx.lineCap='butt';trace();
 ctx.globalAlpha=(alpha||1)*.7;ctx.lineWidth=w+2.5;ctx.strokeStyle='rgba(0,0,0,.75)';ctx.stroke();
 ctx.globalAlpha=alpha||1;ctx.lineWidth=w;ctx.strokeStyle=col;ctx.stroke();
 const seg=Math.max(4,w*1.1),gap=Math.max(4,w*1.2);ctx.setLineDash([seg,gap]);ctx.lineDashOffset=-((ph*Math.max(18,view.s*0.6))%(seg+gap));
 ctx.lineWidth=Math.max(1,w*0.42);ctx.strokeStyle=light(col)?'rgba(0,0,0,.5)':'rgba(255,255,255,.62)';ctx.stroke();ctx.restore()}
// 浅色（黄、浅绿等）上用深色条纹，否则白条看不清
// 原版行军线：一串 ui_img_saijiwan_jiantou 小箭头（我方绿、敌方红），从当前位置指向目的地并缓慢前移
const ARROWT={};function arrowTint(col){if(ARROWT[col])return ARROWT[col];const im=UI.arrow;if(!im||!im.complete||!im.naturalWidth)return null;const c=document.createElement('canvas');c.width=im.naturalWidth*2;c.height=im.naturalHeight*2;const g=c.getContext('2d');
 g.drawImage(im,0,0,c.width,c.height);g.globalCompositeOperation='source-in';g.fillStyle=col;g.fillRect(0,0,c.width,c.height);return ARROWT[col]=c}
function arrowLine(line,col){if(line.length<2)return;const sp=Math.max(10,view.s*0.17),w=Math.max(7,view.s*0.09),h=w*18/25;const img=arrowTint(col);
 const seg=[];let total=0;for(let i=1;i<line.length;i++){const d=Math.hypot(line[i][0]-line[i-1][0],line[i][1]-line[i-1][1]);seg.push(d);total+=d}
 const ph=(performance.now()/1000*sp*0.8)%sp;ctx.save();
 for(let d=sp*0.6+ph;d<total-w*0.3;d+=sp){let k=d,i=0;while(i<seg.length-1&&k>seg[i]){k-=seg[i];i++}const a=line[i],b=line[i+1],f=seg[i]?k/seg[i]:0;
  const x=a[0]+(b[0]-a[0])*f,y=a[1]+(b[1]-a[1])*f,ang=Math.atan2(b[1]-a[1],b[0]-a[0]);ctx.setTransform(PR,0,0,PR,0,0);ctx.translate(x,y);ctx.rotate(ang);
  if(img)ctx.drawImage(img,-w/2,-h/2,w,h);else{ctx.beginPath();ctx.moveTo(w/2,0);ctx.lineTo(-w/2,-h/2);ctx.lineTo(-w*0.2,0);ctx.lineTo(-w/2,h/2);ctx.closePath();ctx.fillStyle=col;ctx.fill()}}
 ctx.restore()}
// ── 地图人数标记（自绘，配色和描边照游戏：深色外圈 + 立体渐变 + 白字黑描边，和鼎编号圆标同一套字） ──
function mixC(c,t,k){const m=/^#?([0-9a-f]{6})$/i.exec(String(c).trim());if(!m)return c;const v=parseInt(m[1],16),w=parseInt(t.slice(1),16);const f=(s)=>Math.round(((v>>s)&255)*(1-k)+((w>>s)&255)*k);return 'rgb('+f(16)+','+f(8)+','+f(0)+')'}
function markNum(n,x,y,r,size){ctx.save();ctx.font=`bold ${size||r*1.05}px "Arial Rounded MT Bold",Arial,sans-serif`;ctx.textAlign='center';ctx.textBaseline='middle';ctx.lineJoin='round';ctx.lineWidth=Math.max(2,r*0.26);ctx.strokeStyle='rgba(10,12,12,.9)';ctx.strokeText(String(n),x,y+r*0.05);ctx.fillStyle='#f6ecd2';ctx.fillText(String(n),x,y+r*0.05);ctx.restore()}
// 做旧纹理：程序生成一张斑驳底纹（颗粒、污渍、划痕），叠到圆标上去掉塑料感
let AGED=null;function agedTex(){if(AGED)return AGED;const N=192,c=document.createElement('canvas');c.width=c.height=N;const g=c.getContext('2d');let sd=7;const rnd=()=>(sd=(sd*16807)%2147483647)/2147483647;
 g.fillStyle='rgb(128,128,128)';g.fillRect(0,0,N,N);
 for(let i=0;i<110;i++){const x=rnd()*N,y=rnd()*N,r=4+rnd()*22,d=rnd()<.6;const gr=g.createRadialGradient(x,y,0,x,y,r);gr.addColorStop(0,d?'rgba(35,25,15,.55)':'rgba(235,220,185,.35)');gr.addColorStop(1,'rgba(128,128,128,0)');g.fillStyle=gr;g.fillRect(x-r,y-r,r*2,r*2)}
 const im=g.getImageData(0,0,N,N),a=im.data;for(let i=0;i<a.length;i+=4){const v=(rnd()-.5)*60;a[i]+=v;a[i+1]+=v;a[i+2]+=v}g.putImageData(im,0,0);
 g.lineCap='round';for(let i=0;i<26;i++){const x=rnd()*N,y=rnd()*N,l=6+rnd()*26,an=rnd()*Math.PI;g.beginPath();g.moveTo(x,y);g.lineTo(x+Math.cos(an)*l,y+Math.sin(an)*l);g.lineWidth=.6+rnd()*1.2;g.strokeStyle=rnd()<.5?'rgba(25,18,10,.55)':'rgba(240,225,190,.4)';g.stroke()}
 return AGED=c}
function agedOver(x,y,r){const tx=agedTex(),N=tx.width,sw=Math.min(N,Math.max(64,r*4)),h=Math.abs(Math.round(x*7+y*13))%(N-sw+1);ctx.save();ctx.beginPath();ctx.arc(x,y,r,0,Math.PI*2);ctx.clip();
 ctx.globalCompositeOperation='overlay';ctx.globalAlpha=1;ctx.drawImage(tx,h,(h*3)%(N-sw+1),sw,sw,x-r,y-r,r*2,r*2);
 ctx.globalCompositeOperation='multiply';ctx.globalAlpha=1;const v=ctx.createRadialGradient(x,y,r*0.35,x,y,r);v.addColorStop(0,'rgba(255,250,235,1)');v.addColorStop(1,'rgba(120,100,80,1)');ctx.fillStyle=v;ctx.fillRect(x-r,y-r,r*2,r*2);ctx.restore()}
// 古铜边：深色外沿 + 铜色环 + 暗内沿，替代原来的光滑黑边
function bronzeRim(x,y,r){ctx.save();ctx.beginPath();ctx.arc(x,y,r,0,Math.PI*2);ctx.lineWidth=Math.max(2,r*0.24);ctx.strokeStyle='rgba(18,12,6,.95)';ctx.stroke();
 const g=ctx.createLinearGradient(x-r,y-r,x+r,y+r);g.addColorStop(0,'#d8b56e');g.addColorStop(.45,'#8a6430');g.addColorStop(.7,'#b48a48');g.addColorStop(1,'#4a3216');ctx.lineWidth=Math.max(1,r*0.12);ctx.strokeStyle=g;ctx.stroke();ctx.restore()}
// 颜色压一点饱和度、往旧纸的黄褐色靠，避免发亮
function oldC(c){return mixC(c,'#7a6040',.22)}
function badgeDot(x,y,r,col,n){ctx.save();const c=oldC(col);const g=ctx.createRadialGradient(x-r*0.25,y-r*0.3,r*0.1,x,y,r);g.addColorStop(0,mixC(c,'#fff2d0',.18));g.addColorStop(.7,c);g.addColorStop(1,mixC(c,'#1a1208',.45));
 ctx.beginPath();ctx.arc(x,y,r,0,Math.PI*2);ctx.fillStyle=g;ctx.fill();ctx.restore();agedOver(x,y,r);bronzeRim(x,y,r);if(n>1||r>=9)markNum(n,x,y,r)}
// 阴阳鱼：左右两条鱼分别涂交战两家的颜色，鱼头（上下两个小圆的位置）写各自参战人数
function taiji(x,y,R,ca,cb,na,nb){ctx.save();ctx.translate(x,y);ca=oldC(ca);cb=oldC(cb);const grad=(c)=>{const g=ctx.createRadialGradient(-R*0.25,-R*0.3,R*0.1,0,0,R);g.addColorStop(0,mixC(c,'#fff2d0',.18));g.addColorStop(.7,c);g.addColorStop(1,mixC(c,'#1a1208',.4));return g};
 ctx.beginPath();ctx.arc(0,0,R,0,Math.PI*2);ctx.fillStyle=grad(cb);ctx.fill();
 ctx.beginPath();ctx.arc(0,0,R,Math.PI/2,Math.PI*1.5);ctx.arc(0,-R/2,R/2,Math.PI*1.5,Math.PI/2,true);ctx.arc(0,R/2,R/2,Math.PI*1.5,Math.PI/2,false);ctx.closePath();ctx.fillStyle=grad(ca);ctx.fill();ctx.lineWidth=Math.max(1,R*0.07);ctx.strokeStyle='rgba(14,16,16,.85)';ctx.stroke();
 ctx.restore();agedOver(x,y,R);bronzeRim(x,y,R);
 // A 鱼的头在下半、B 鱼的头在上半
 if(R>=8){markNum(na,x,y+R/2,R*0.5,R*0.55);markNum(nb,x,y-R/2,R*0.5,R*0.55)}}
// 双刀小图标（照游戏 Season_fight_status_Fight 的交叉双刀：金色刀身、深色描边）
function swords(x,y,s){ctx.save();ctx.translate(x,y);ctx.lineCap='round';const blade=(sg)=>{ctx.save();ctx.rotate(sg*Math.PI/4);ctx.beginPath();ctx.moveTo(0,-s*0.55);ctx.lineTo(0,s*0.3);ctx.lineWidth=s*0.26;ctx.strokeStyle='rgba(20,14,8,.95)';ctx.stroke();ctx.lineWidth=s*0.14;ctx.strokeStyle='#ffd27a';ctx.stroke();
  ctx.beginPath();ctx.moveTo(-s*0.18,s*0.22);ctx.lineTo(s*0.18,s*0.22);ctx.lineWidth=s*0.2;ctx.strokeStyle='rgba(20,14,8,.95)';ctx.stroke();ctx.lineWidth=s*0.1;ctx.strokeStyle='#e8913a';ctx.stroke();
  ctx.beginPath();ctx.moveTo(0,s*0.3);ctx.lineTo(0,s*0.5);ctx.lineWidth=s*0.16;ctx.strokeStyle='#8a4a1c';ctx.stroke();ctx.restore()};blade(1);blade(-1);ctx.restore()}
function light(c){const m=/^#?([0-9a-f]{6})$/i.exec(String(c).trim());if(!m)return false;const v=parseInt(m[1],16);return (0.299*(v>>16)+0.587*(v>>8&255)+0.114*(v&255))>165}
function marquee(line,col){if(line.length<2)return;conveyor(()=>{ctx.beginPath();ctx.moveTo(line[0][0],line[0][1]);for(let i=1;i<line.length;i++)ctx.lineTo(line[i][0],line[i][1])},col,Math.max(3,view.s*0.075),.9)}
function drawIcon(k,x,y,r,col,g){g=g||ctx;g.save();g.translate(x,y);g.strokeStyle=col;g.fillStyle=col;g.lineCap='round';g.lineJoin='round';const u=r*0.62;
 if(k==='kill'){g.lineWidth=Math.max(1.6,r*0.16);for(const sgn of [1,-1]){g.beginPath();g.moveTo(-u*sgn,-u);g.lineTo(u*0.75*sgn,u*0.75);g.stroke();g.beginPath();g.moveTo(u*0.35*sgn,u*0.85);g.lineTo(u*0.85*sgn,u*0.35);g.stroke()}}
 else if(k==='guard'){g.lineWidth=Math.max(1.4,r*0.13);g.beginPath();g.moveTo(0,-u);g.lineTo(u*0.85,-u*0.6);g.lineTo(u*0.75,u*0.2);g.quadraticCurveTo(u*0.5,u*0.8,0,u*1.05);g.quadraticCurveTo(-u*0.5,u*0.8,-u*0.75,u*0.2);g.lineTo(-u*0.85,-u*0.6);g.closePath();g.globalAlpha=.35;g.fill();g.globalAlpha=1;g.stroke();
  g.beginPath();g.moveTo(-u*0.4,-u*0.35);g.lineTo(u*0.4,u*0.45);g.moveTo(u*0.4,-u*0.35);g.lineTo(-u*0.4,u*0.45);g.stroke()}
 else if(k==='death'){g.beginPath();g.arc(0,-u*0.15,u*0.82,Math.PI*0.85,Math.PI*0.15);g.lineTo(u*0.5,u*0.55);g.lineTo(-u*0.5,u*0.55);g.closePath();g.fill();g.fillRect(-u*0.42,u*0.5,u*0.84,u*0.42);
  g.fillStyle='rgba(8,18,22,.95)';for(const sx of [-1,1]){g.beginPath();g.ellipse(sx*u*0.34,-u*0.12,u*0.22,u*0.26,0,0,Math.PI*2);g.fill()}
  g.beginPath();g.moveTo(0,u*0.18);g.lineTo(u*0.12,u*0.4);g.lineTo(-u*0.12,u*0.4);g.closePath();g.fill();g.lineWidth=Math.max(1,r*0.07);g.strokeStyle='rgba(8,18,22,.95)';for(const tx of [-0.14,0.14]){g.beginPath();g.moveTo(tx*u,u*0.58);g.lineTo(tx*u,u*0.92);g.stroke()}}
 else if(k==='revive'){const w=u*0.36,h=u*0.95;g.beginPath();g.moveTo(-w,-h);g.lineTo(w,-h);g.lineTo(w,-w);g.lineTo(h,-w);g.lineTo(h,w);g.lineTo(w,w);g.lineTo(w,h);g.lineTo(-w,h);g.lineTo(-w,w);g.lineTo(-h,w);g.lineTo(-h,-w);g.lineTo(-w,-w);g.closePath();g.fill()}
 else{g.lineWidth=Math.max(1.6,r*0.15);g.beginPath();g.arc(0,0,u*0.78,-Math.PI*0.35,Math.PI*1.45);g.stroke();const a=-Math.PI*0.35,ex=Math.cos(a)*u*0.78,ey=Math.sin(a)*u*0.78;g.beginPath();g.moveTo(ex+u*0.38,ey-u*0.05);g.lineTo(ex,ey);g.lineTo(ex+u*0.05,ey+u*0.4);g.stroke()}
 g.restore()}
let pvMarksCache=null;
function pvEventsList(ids){const out=[];const want=new Set(ids);
 for(const e of D.events){if(!want.has(String(e[3]))||e[0]<R0||e[0]>R1)continue;if(e[1]!=='kill'&&e[1]!=='guard'&&e[1]!=='death')continue;const id=String(e[3]);
  const c=e[1]==='death'?(cellAt(id,e[0]-0.5)||cellAt(id,e[0])):cellAt(id,e[0]);const n=+((/\+(\d+)/.exec(e[2])||[])[1]||1);out.push({t:e[0],id,kind:e[1],n,cell:c,text:e[2]})}
 // 重生：阵亡(4) → 未入场(0) → 重新进场(1/2/3)。主动复活：没阵亡就离场(→0)，再在营地满体力进场——就是游戏里"主动复活"补体力
 for(const id of want){const tr=D.roleTrack[id]||[];let dead=false,left=null;for(let i=1;i<tr.length;i++){const st=tr[i][1],pst=tr[i-1][1];
  if(st===4){dead=true;left=null;continue}
  if(st===0&&!dead&&(pst===1||pst===2||pst===3)){left={t:tr[i][0],en:tr[i-1][9],cell:tr[i-1][2]!=null?[Math.round(tr[i-1][2]),Math.round(tr[i-1][3])]:null};continue}
  if(st===0||st===5)continue;if(!dead&&!left)continue;
  const kind=dead?'respawn':'revive';const lv=left;dead=false;left=null;if(tr[i][0]<R0||tr[i][0]>R1)continue;
  const c=tr[i][2]!=null&&(tr[i][2]||tr[i][3])?[Math.round(tr[i][2]),Math.round(tr[i][3])]:null;
  out.push({t:tr[i][0],id,kind,n:1,cell:c,text:kind==='revive'?`离场 ${fmt(lv.t)}${lv.en!=null?'（体力 '+lv.en+'）':''}${lv.cell?' · '+(buildingAt(lv.cell[0],lv.cell[1])||lv.cell.join(',')):''} → 满体力回到战场`:''})}}
 return out.sort((a,b)=>a.t-b.t)}
// 同一格前后 5 秒内敌方的阵亡/击杀，作为"可能的对手"（游戏数据里没有一对一的击杀记录）。
// 血月透视缓存的"玩家对战"战报（D.duels：[秒, 进攻方, 对手, 胜者, 建筑类型]）与击杀/阵亡时间对得上（实测差 <0.1 秒），能确定真正的对手。
const duelsBy={};(D.duels||[]).forEach(d=>{for(const id of [d[1],d[2]])(duelsBy[id]=duelsBy[id]||[]).push(d)});
// 体力取录制到的玩家快照（roleTrack 第 10 列），按事件时刻取值
function enAt(id,t){const s=at(D.roleTrack[id],t);return s&&s[9]!=null?s[9]:null}
function enTag(id,t){const v=enAt(id,t);return v==null?'':'〔体力 '+v+'〕'}
function exactDuels(ev){const list=duelsBy[ev.id];if(!list||(ev.kind!=='kill'&&ev.kind!=='death'))return null;
 const hit=list.filter(d=>Math.abs(d[0]-ev.t)<=3&&d[3]&&(ev.kind==='kill'?d[3]===ev.id:d[3]!==ev.id)).sort((a,b)=>Math.abs(a[0]-ev.t)-Math.abs(b[0]-ev.t)).slice(0,ev.kind==='kill'?ev.n:1);
 return hit.length?hit.map(d=>({o:d[1]===ev.id?d[2]:d[1],t:d[0],atk:d[1]===ev.id})):null}
function exactOpponents(ev){const h=exactDuels(ev);if(!h)return null;return h.map(x=>{const r=D.roles[x.o];return (r&&r.name||'#'+x.o)+'（'+(r?nameOf(r.legion):'?')+'）'+enTag(x.o,x.t)+(x.atk?' · 主动进攻':' · 被进攻')})}
function opponents(ev){const ex=exactOpponents(ev);if(ex)return ex;const g=guessOpponents(ev);return g.length?['推测：'+g.join('、')]:[]}
function guessOpponents(ev){if(!ev.cell)return [];const me=D.roles[ev.id];const want=ev.kind==='death'?'kill':(ev.kind==='kill'?'death':null);if(!want)return [];const out=[];
 for(const e of D.events){if(e[1]!==want||Math.abs(e[0]-ev.t)>5)continue;const r=D.roles[e[3]];if(!r||r.legion===me.legion)continue;const c=want==='death'?(cellAt(String(e[3]),e[0]-0.5)||cellAt(String(e[3]),e[0])):cellAt(String(e[3]),e[0]);
  if(c&&Math.abs(c[0]-ev.cell[0])<=1&&Math.abs(c[1]-ev.cell[1])<=1)out.push((r.name||'#'+e[3])+'（'+nameOf(r.legion)+'）'+enTag(String(e[3]),e[0]))}return out}
function drawPvEvents(){if(!PV.size||!pvMarks.checked)return;const evs=pvEventsList([...PV.keys()]).filter(e=>e.t<=HI()&&e.cell&&kindOn[e.kind]!==false);const groups=new Map();
 for(const e of evs){const key=e.cell.join(',')+'|'+e.kind;if(!groups.has(key))groups.set(key,[]);groups.get(key).push(e)}
 const OFF={kill:[-0.32,-0.1],guard:[0,-0.38],death:[0.32,-0.1],respawn:[-0.3,0.32],revive:[0.3,0.32]};// 重生放左下，避开正下方的选中名字
 for(const [key,list] of groups){const [xy,k]=key.split('|');const [x,y]=xy.split(',').map(Number);const [cx,cy]=toPx(x,y);const o=OFF[k];const px=cx+o[0]*view.s,py=cy+o[1]*view.s*ratio/0.866;
  const r=Math.max(7,view.s*0.1);const [,icon,col]=KIND[k];const recent=T-list[list.length-1].t<8;
  ctx.save();if(recent){ctx.globalAlpha=.5;ctx.beginPath();ctx.arc(px,py,r*1.8,0,Math.PI*2);ctx.fillStyle=col;ctx.fill();ctx.globalAlpha=1}
  ctx.beginPath();ctx.arc(px,py,r,0,Math.PI*2);ctx.fillStyle='rgba(8,18,22,.92)';ctx.fill();ctx.lineWidth=2;ctx.strokeStyle=col;ctx.stroke();
  drawIcon(k,px,py,r,col);ctx.textAlign='center';ctx.textBaseline='middle';
  const n=list.reduce((a,e)=>a+e.n,0);if(n>1){const bx=px+r*0.85,by=py-r*0.85,br=Math.max(6,r*0.6);ctx.beginPath();ctx.arc(bx,by,br,0,Math.PI*2);ctx.fillStyle=col;ctx.fill();ctx.font=`bold ${br*1.2}px sans-serif`;ctx.fillStyle='#111';ctx.fillText(String(n),bx,by+0.5)}
  ctx.restore();hits.push({x:px,y:py,r:r+2,kind:'pe',list,cell:[x,y],k})}}
function evLine(e){const r=D.roles[e.id]||{};const ex=exactDuels(e);const fight=e.kind==='kill'||e.kind==='death';const my=fight?enAt(e.id,e.t):null;
 return `${fmt(e.t)} <b>${esc(r.name||'#'+e.id)}</b>${my!=null?`<small class="en">${my}</small>`:''} <span class="k-${e.kind}">${KIND[e.kind][0]}${e.n>1?' +'+e.n:''}</span>`+(ex?(e.kind==='kill'?' → ':' ← ')+ex.map(x=>{const o=D.roles[x.o];const v=enAt(x.o,x.t);return esc(o&&o.name||'#'+x.o)+(v!=null?`<small class="en">${v}</small>`:'')}).join('、'):'')}
const evModal=document.getElementById('evModal');document.getElementById('evClose').onclick=()=>{evModal.style.display='none';qOpen=null};evModal.onclick=e=>{if(e.target===evModal){evModal.style.display='none';qOpen=null}};
function openEvents(title,list){qOpen=null;document.getElementById('evTitle').textContent=title;
 const counts={};list.forEach(e=>counts[e.kind]=(counts[e.kind]||0)+e.n);
 document.getElementById('evNote').textContent=Object.entries(counts).map(([k,n])=>KIND[k][0]+' '+n).join('　')+'　·　'+(D.duels&&D.duels.length?`对手取自血月透视的玩家对战战报（本场 ${D.duels.length} 场）；没有战报的才按同一位置前后 5 秒内敌方的阵亡或击杀推测，标"推测"。`:'"推测"的对手是同一位置前后 5 秒内敌方的阵亡或击杀；在血月透视里拉取本场战报后重新生成回放，可得到确切对手。')+'点一行跳到那个时刻。';
 document.getElementById('evTable').innerHTML='<tr><th>时间</th><th>玩家</th><th>体力</th><th>事件</th><th>位置</th><th>对手</th></tr>'+list.map((e,i)=>{const r=D.roles[e.id]||{};const where=e.cell?(buildingAt(e.cell[0],e.cell[1])||'('+e.cell.join(',')+')'):'—';
  return `<tr class="row" data-i="${i}"><td>${fmt(e.t)}</td><td><span class="sw" style="background:${PV.get(e.id)||colorOf(r.legion)}"></span>${esc(r.name||'#'+e.id)}</td><td>${(v=>v==null?'—':v)(enAt(e.id,e.t))}</td><td class="k-${e.kind}">${KIND[e.kind][0]}${e.n>1?' +'+e.n:''}</td><td>${esc(where)}</td><td>${esc(opponents(e).join('、')||'—')}</td></tr>`}).join('');
 document.querySelectorAll('#evTable tr.row').forEach(tr=>tr.onclick=()=>{T=list[+tr.dataset.i].t;evModal.style.display='none';draw()});evModal.style.display='flex'}
const pvMarks=document.getElementById('pvMarks');
// 每类事件单独开关，图例里的小图标和地图上画的是同一个
const kindOn={};{const box=document.getElementById('pvKinds');for(const k of ['kill','guard','death','respawn','revive']){kindOn[k]=true;const lb=document.createElement('label');const c=document.createElement('canvas');c.width=c.height=32;
 const cb=document.createElement('input');cb.type='checkbox';cb.checked=true;cb.onchange=()=>{kindOn[k]=cb.checked;draw()};lb.append(cb,c,document.createTextNode(KIND[k][0]));lb.style.color=KIND[k][2];box.append(lb);
 const g=c.getContext('2d');g.beginPath();g.arc(16,16,14,0,Math.PI*2);g.fillStyle='rgba(8,18,22,.92)';g.fill();g.lineWidth=2;g.strokeStyle=KIND[k][2];g.stroke();drawIcon(k,16,16,14,KIND[k][2],g)}}
// ----- 建筑队列（点击鼎）：和游戏 getBuildingOpSnapshot 一样拆成进攻 / 防守 / 交战三列 -----
// 进攻/防守 = 正在向这里行军的人 + 已在建筑上的人（members），按是否属于占领方分开；正在交战的人只出现在交战列。
// 排序：已到达的在前（到达时间 0），其余按到达先后；同一档按战力从高到低。交战按开战先后；对手 tId<100000 是守卫傀儡。
const BADGE={2:['行军中','#6acf5d'],3:['战斗中','#ed8f52'],G:['驻守中','#31c3be'],1:['待命中','#6acf5d']};
let qOpen=null,qTab='atk',qLastT=-1,qHideRobot=false;
// 队列轨迹是差量：从头叠加到 t（每座建筑几百条，够快）；同一建筑连续查询时从上次位置接着叠。
const qCache={};
function queueState(bid,t){const rows=(D.queueTrack||{})[bid]||[];let c=qCache[bid];if(!c||c.t>t)c=qCache[bid]={i:0,t:-1,members:new Map(),battles:new Map()};
 while(c.i<rows.length&&rows[c.i][0]<=t){const [,add,gone,fa,fg]=rows[c.i];for(const rid of gone)c.members.delete(String(rid));for(const [rid,en] of add)c.members.set(String(rid),en);for(const a of fg)c.battles.delete(String(a));for(const [a,tid,st] of fa)c.battles.set(String(a),[a,tid,st]);c.i++}
 c.t=t;return {members:new Map(c.members),battles:[...c.battles.values()]}}
function queueAt(bid,t){const b=D.buildings[bid];const owner=(at(D.buildingTrack[bid],t)||[])[1]||'';const q=queueState(bid,t);
 const members=q.members;const busy=new Set();const battles=q.battles.map(([a,tid,st])=>{busy.add(String(a));if(+tid>=1e5)busy.add(String(tid));return {a:String(a),d:String(tid),robot:+tid>0&&+tid<1e5,st}}).sort((x,y)=>(x.st||0)-(y.st||0));
 const atk=[],def=[];const seen=new Set();
 const push=(rid,arrive)=>{if(seen.has(rid))return;seen.add(rid);const r=D.roles[rid];if(!r)return;const tr=at(D.roleTrack[rid],t)||[];if(busy.has(rid)||tr[1]===3)return;
  const e={rid,r,tr,arrive,member:members.has(rid),en:members.get(rid)};(owner&&r.legion===owner?def:atk).push(e)};
 for(const m of D.moves){if(m[1]<=t&&t<m[2]&&Math.round(m[5])===Math.round(b.x)&&Math.round(m[6])===Math.round(b.y))push(String(m[0]),m[2])}
 for(const rid of members.keys())push(rid,0);
 const sort=(x,y)=>(x.member?0:x.arrive)-(y.member?0:y.arrive)||(y.r.power||0)-(x.r.power||0);atk.sort(sort);def.sort(sort);
 return {owner,atk,def,battles,members}}
// 历史交战：把队列轨迹里每场交战的开始/结束拼成完整记录，再插入归属变化，整座建筑算一次后缓存
const qHist={};function battleHistory(bid){if(qHist[bid])return qHist[bid];const rows=(D.queueTrack||{})[bid]||[];const open=new Map(),out=[];
 for(const [t,,,fa,fg] of rows){for(const a of fg){const x=open.get(String(a));if(x){x.end=t;open.delete(String(a))}}
  for(const [a,tid,st] of fa){const k=String(a);const old=open.get(k);if(old){old.end=t;open.delete(k)}const x={a:k,d:String(tid),robot:+tid>0&&+tid<1e5,st:st!=null?st:t,end:null};open.set(k,x);out.push(x)}}
 for(const x of out){const d=(duelsBy[x.a]||[]).find(d=>d[1]===x.a&&d[2]===x.d&&d[0]>=x.st-1&&d[0]<=(x.end!=null?x.end:x.st+600)+2);x.duel=d||null}
 const own=[];let prev='';for(const r of D.buildingTrack[bid]||[]){if(r[1]!==prev){own.push({t:r[0],from:prev,to:r[1]});prev=r[1]}}
 return qHist[bid]={battles:out,own}}
const wan=v=>!v?'—':v<1e4?String(Math.round(v)):(Math.floor(v/1e3)/10)+'万';
// 战力显示成「本体战力+赛季战力」（planPower 两项）；老录制没有本体战力时用总战力减赛季
const powerOf=r=>{if(!r)return '—';const sp=r.seasonPower||0,bp=r.basePower||(r.power?r.power-sp:0);return bp||sp?wan(bp)+'+'+(sp?wan(sp):'0'):'—'};
function roleCell(rid,noPower){const r=D.roles[rid];if(!r)return `<span class="filters">#${esc(rid)}</span>`;return `${headHtml(rid)}<b>${esc(r.name||'#'+rid)}</b> <small style="color:${colorOf(r.legion)}">${esc(nameOf(r.legion))}</small>${noPower?'':` <small class="pw" title="本体战力+赛季战力">${powerOf(r)}</small>`}`}
function renderQueue(){if(!qOpen)return;const b=D.buildings[qOpen];const q=queueAt(qOpen,T);qLastT=T;const tr=at(D.buildingTrack[qOpen],T)||[];
 document.getElementById('evTitle').textContent=`${bname(qOpen)} · ${fmt(T)}`;
 document.getElementById('evNote').innerHTML=`归属 <b style="color:${colorOf(q.owner)}">${esc(q.owner?nameOf(q.owner):'未占领')}</b>　耐久 ${Math.round(tr[2]||0)}/${Math.round(tr[3]||0)}　建筑上 ${q.members.size} 人`+
  `<div class="qtabs">${[['atk','进攻',q.atk.length],['def','防守',q.def.length],['bat','交战',q.battles.length],['his','历史交战',battleHistory(qOpen).battles.filter(x=>x.st>=R0&&x.st<=HI()).length]].map(([k,n,c])=>`<button data-k="${k}" class="${qTab===k?'on':''}">${n}（${c}）</button>`).join('')}</div>`;
 if(qTab==='his')document.querySelector('#evNote .qtabs').insertAdjacentHTML('beforeend',`<label class="filters" style="margin-left:8px"><input type="checkbox" id="qHideRobot" ${qHideRobot?'checked':''}> 隐藏打守卫</label>`);
 const hr=document.getElementById('qHideRobot');if(hr)hr.onchange=()=>{qHideRobot=hr.checked;renderQueue()};
 document.querySelectorAll('#evNote .qtabs button').forEach(x=>x.onclick=()=>{qTab=x.dataset.k;renderQueue()});
 const tb=document.getElementById('evTable');
 if(qTab==='his'){const h=battleHistory(qOpen);const lg=k=>k?`<b style="color:${colorOf(k)}">${esc(nameOf(k))}</b>`:'无主';
  const items=[...h.battles.filter(x=>x.st>=R0&&x.st<=HI()&&!(qHideRobot&&x.robot)).map(x=>({t:x.st,x})),...h.own.filter(o=>o.t>=R0&&o.t<=HI()&&(o.from||o.to)).map(o=>({t:o.t,o}))].sort((p,q)=>q.t-p.t);
  tb.innerHTML='<tr><th>开战</th><th>进攻方</th><th></th><th>防守方</th><th>时长</th><th>结果</th></tr>'+(items.map(({x,o})=>{
   if(o)return `<tr class="own"><td>${fmt(o.t)}</td><td colspan="5">🚩 归属 ${lg(o.from)} → ${lg(o.to)}</td></tr>`;
   const ended=x.end!=null&&x.end<=T;const len=ended?dur(x.end-x.st):dur(T-x.st)+'（进行中）';
   const res=x.duel&&x.duel[0]<=T?(x.duel[3]===x.a?'<span style="color:#ffd84a">进攻方胜</span>':'<span style="color:#7ddcff">防守方胜</span>'):(!ended?'—':x.robot?'<span style="color:var(--muted)">打守卫</span>':'<span style="color:var(--muted)">无战报</span>');
   return `<tr class="row" data-rid="${esc(x.a)}" data-t="${x.st}"><td>${fmt(x.st)}</td><td>${roleCell(x.a)}</td><td class="vs">VS</td><td>${x.robot?'<b>守卫傀儡</b>':roleCell(x.d)}</td><td>${len}</td><td>${res}</td></tr>`}).join('')||'<tr><td colspan="6" class="filters">到当前时刻为止没有交战</td></tr>');
  tb.querySelectorAll('tr.row').forEach(r=>r.onclick=()=>pvToggle(r.dataset.rid));return}
 if(qTab==='bat'){tb.innerHTML='<tr><th>进攻方</th><th></th><th>防守方</th><th>开战</th><th>已交战</th><th>结果（战报）</th></tr>'+(q.battles.map(x=>{const d=(duelsBy[x.a]||[]).find(d=>d[1]===x.a&&d[2]===x.d&&x.st!=null&&d[0]>=x.st-1&&d[0]<=x.st+600);const res=d?(d[3]===x.a?'进攻方胜':'防守方胜')+'（'+fmt(d[0])+'）':'—';return `<tr><td>${roleCell(x.a)}</td><td class="vs">VS</td><td>${x.robot?'<b>守卫傀儡</b>':roleCell(x.d)}</td><td>${x.st!=null?fmt(x.st):'—'}</td><td>${x.st!=null?dur(T-x.st):'—'}</td><td>${res}</td></tr>`}).join('')||'<tr><td colspan="6" class="filters">当前没有交战</td></tr>');return}
 const list=qTab==='atk'?q.atk:q.def;
 tb.innerHTML='<tr><th>#</th><th>玩家</th><th>状态</th><th>战力</th><th>体力</th><th>入驻 / 到达</th></tr>'+(list.map((e,i)=>{const bd=e.tr[1]===2?BADGE[2]:e.member?BADGE.G:BADGE[1];
  const when=e.member?(e.en!=null?'入驻 '+fmt(e.en):'已在建筑上'):(e.arrive?'到达 '+fmt(e.arrive)+'（还有 '+dur(e.arrive-T)+'）':'—');
  return `<tr class="row" data-rid="${esc(e.rid)}"><td>${i+1}</td><td>${roleCell(e.rid,true)}</td><td><span class="badge" style="color:${bd[1]}">${bd[0]}</span></td><td>${powerOf(e.r)}</td><td>${e.tr[9]!=null?e.tr[9]:'—'}</td><td>${when}</td></tr>`}).join('')||`<tr><td colspan="6" class="filters">${qTab==='atk'?'没有进攻方':'没有防守方'}</td></tr>`);
 tb.querySelectorAll('tr.row').forEach(r=>r.onclick=()=>pvToggle(r.dataset.rid))}
function openQueue(bid,tab){qOpen=bid;qTab='atk';const q=queueAt(bid,T);if(tab)qTab=tab;else if(!q.atk.length&&q.battles.length)qTab='bat';else if(!q.atk.length&&q.def.length)qTab='def';renderQueue();evModal.style.display='flex'}
function pvToggle(id){id=String(id);if(PV.has(id))PV.delete(id);else{const used=new Set(PV.values());PV.set(id,PVCOL.find(c=>!used.has(c))||PVCOL[PV.size%PVCOL.length])}pvRenderList();draw()}
function roleStat(id){const tr=D.roleTrack[id]||[];const last=tr[tr.length-1]||[];return {kills:last[5]||0,deaths:last[6]||0,score:last[4]||0,moves:(movesBy[id]||[]).length}}
const pvLegion=document.getElementById('pvLegion'),pvSearch=document.getElementById('pvSearch'),pvList=document.getElementById('pvList');
// 玩家列表按阴司分组：阴司按最终排名排序，点阴司行展开/收起，默认只展开我方阴司；搜索时自动展开有匹配的阴司
const pvOpen=new Set(SELF?[String(SELF)]:[]);
function pvRenderList(){const q=pvSearch.value.trim().toLowerCase(),lg=pvLegion.value;
 const ids=Object.keys(D.roles).filter(id=>{const r=D.roles[id];if(lg&&r.legion!==lg)return false;if(q&&!String(r.name||'').toLowerCase().includes(q)&&!String(id).includes(q))return false;return (D.roleTrack[id]||[]).some(s=>s[1]!==0&&s[1]!==5)});
 const groups=new Map();for(const id of ids){const k=String(D.roles[id].legion);if(!groups.has(k))groups.set(k,[]);groups.get(k).push(id)}
 const rank=new Map((D.stats||[]).map((s,i)=>[String(s.id),i]));
 const keys=[...groups.keys()].sort((a,b)=>(b===String(SELF))-(a===String(SELF))||(rank.has(a)?rank.get(a):99)-(rank.has(b)?rank.get(b):99));
 const row=id=>{const r=D.roles[id],st=roleStat(id),c=PV.get(id);return `<label><input type="checkbox" data-id="${esc(id)}" ${c?'checked':''}><span class="sw" style="background:${c||colorOf(r.legion)}"></span>${headHtml(id)}<span class="nm">${esc(r.name||'#'+id)}</span><small><span class="pw" title="本体战力+赛季战力">${powerOf(r)}</span><span>行军${st.moves} 杀${st.kills} 亡${st.deaths}</span></small></label>`};
 pvList.innerHTML=keys.map(k=>{const list=groups.get(k).sort((a,b)=>(PV.has(b)-PV.has(a))||(roleStat(b).score-roleStat(a).score));const open=pvOpen.has(k)||!!q||!!lg;const sel=list.filter(id=>PV.has(id)).length;
  const kills=list.reduce((a,id)=>a+roleStat(id).kills,0);
  return `<div class="pvg${open?' open':''}" data-k="${esc(k)}"><div class="pvgh"><span class="arw">${open?'▾':'▸'}</span><span class="sw" style="background:${colorOf(k)}"></span><b>${esc(nameOf(k))}</b>${k===String(SELF)?'<span class="badge">我方</span>':''}<small>${list.length} 人${sel?' · 已选 '+sel:''} · 杀${kills}</small><button class="pvgAll" title="选中或取消这个阴司的全部玩家">${sel===list.length?'取消':'全选'}</button></div>`+(open?list.map(row).join(''):'')+'</div>'}).join('')+(ids.length?'':'<div class="filters">没有匹配的玩家</div>');
 pvList.querySelectorAll('input').forEach(i=>i.onchange=()=>pvToggle(i.dataset.id));
 pvList.querySelectorAll('.pvg').forEach(g=>{const k=g.dataset.k;g.querySelector('.pvgh').onclick=e=>{if(e.target.closest('.pvgAll'))return;pvOpen.has(k)?pvOpen.delete(k):pvOpen.add(k);pvRenderList()};
  g.querySelector('.pvgAll').onclick=()=>{const list=groups.get(k);const all=list.every(id=>PV.has(id));list.forEach(id=>{if(all===PV.has(id))pvToggle(id)});pvRenderList()}})}
let pvChipKey='';function pvChips(){const box=document.getElementById('pvChips');if(!PV.size){if(pvChipKey){box.innerHTML='';pvChipKey=''}return}
 const rows=[...PV].map(([id,col])=>{const r=D.roles[id],tr=at(D.roleTrack[id],T)||[];return `<div><span class="sw" style="background:${col}"></span><b>${esc(r.name||'#'+id)}</b><small>${STATES[tr[1]]||'未入场'}　积分${Math.round(tr[4]||0)} 杀${tr[5]||0} 亡${tr[6]||0}</small><button data-id="${esc(id)}">×</button></div>`}).join('');
 if(rows===pvChipKey)return;pvChipKey=rows;box.innerHTML=rows;box.querySelectorAll('button').forEach(b=>b.onclick=()=>pvToggle(b.dataset.id))}
pvSearch.oninput=pvRenderList;pvLegion.onchange=pvRenderList;document.getElementById('pvClear').onclick=()=>{PV.clear();pvRenderList();draw()};[pvOnly,pvFollow,pvMarks].forEach(x=>x.onchange=()=>draw());
document.getElementById('pvLegionAll').onclick=()=>{const lg=pvLegion.value;if(!lg){alert('先在上面选一个阴司');return}for(const id of Object.keys(D.roles))if(D.roles[id].legion===lg&&!PV.has(id)&&(D.roleTrack[id]||[]).some(s=>s[1]!==0&&s[1]!==5))pvToggle(id)};
document.getElementById('pvEvList').onclick=()=>{if(!PV.size){alert('先选中玩家');return}openEvents('选中玩家的事件（'+fmt(R0)+' – '+fmt(HI())+'）',pvEventsList([...PV.keys()]).filter(e=>e.t<=HI()))};
// 扁平建筑：占地格涂归属色；中心圆章大小按等级，外圈是耐久环（被打时变红闪烁），放大后下方写名称和归属。
function flatBuilding(id,b,tr,owner,px,py,showHp){const col=colorOf(owner);
 for(const [x,y] of buildingCells[id]){const [cx,cy]=toPx(x,y);hexPath(ctx,cx,cy,1);ctx.fillStyle=col;ctx.globalAlpha=owner?.75:.5;ctx.fill();ctx.globalAlpha=1}
 const tier=b.type===1?3:b.type;const r=Math.max(6,view.s*(0.2+tier*0.035));
 ctx.beginPath();ctx.arc(px,py,r,0,Math.PI*2);ctx.fillStyle='#0e1318';ctx.fill();ctx.lineWidth=Math.max(2,r*0.16);ctx.strokeStyle=col;ctx.stroke();
 const hit=hpRecentlyDropped(id,T);
 if(showHp&&tr&&tr[3]>0){const f=Math.max(0,Math.min(1,tr[2]/tr[3])),rr=r+Math.max(3,r*0.22),lw=Math.max(2,r*0.16);
  ctx.beginPath();ctx.arc(px,py,rr,0,Math.PI*2);ctx.strokeStyle='rgba(255,255,255,.15)';ctx.lineWidth=lw;ctx.stroke();
  ctx.beginPath();ctx.arc(px,py,rr,-Math.PI/2,-Math.PI/2+Math.PI*2*f);ctx.strokeStyle=hit?(Math.floor(performance.now()/250)%2?'#ff3b3b':'#ffd0d0'):(f<0.35?'#ff8a5c':'#f1f5f9');ctx.lineWidth=lw;ctx.stroke()}
 const fs=Math.max(9,r*1.05);ctx.font=`bold ${fs}px "Microsoft YaHei",sans-serif`;ctx.textAlign='center';ctx.textBaseline='middle';ctx.fillStyle='#fff';ctx.fillText(LABEL[b.type]||'?',px,py+fs*0.04);
 if(view.s>=34){const ls=Math.max(10,Math.min(13,view.s*0.1));const y0=py+r+Math.max(5,r*0.35)+2;ctx.textBaseline='top';ctx.lineWidth=3;ctx.strokeStyle='#0e1318';
  ctx.font=`bold ${ls}px "Microsoft YaHei",sans-serif`;const nm=bname(id)+(showHp&&tr&&tr[3]>0?' '+Math.round(tr[2])+'/'+Math.round(tr[3]):'');ctx.strokeText(nm,px,y0);ctx.fillStyle='#e8eef2';ctx.fillText(nm,px,y0);
  const on=owner?nameOf(owner):'未占领';ctx.font=`${ls*0.95}px "Microsoft YaHei",sans-serif`;ctx.strokeText(on,px,y0+ls*1.2);ctx.fillStyle=owner?col:'#9aa4ad';ctx.fillText(on,px,y0+ls*1.2)}}
function setStyle(v){FLAT=v==='flat'||!ARTDATA;ART=FLAT?null:ARTDATA;hasSprites=!FLAT&&SPRITES_OK;cv.style.background=FLAT?'#0e1318':(ARTDATA?'#121a20':'');base=null;upper=null;terrCanvas=null;terrKey='';trailCache.clear();
 document.getElementById('style').value=FLAT?'flat':'game';try{localStorage.setItem('e0e1ReplayStyle',FLAT?'flat':'game')}catch(e){}
 if(window.__chartRedraw)window.__chartRedraw();if(typeof statTable==='function')statTable();if(typeof pvRenderList==='function')pvRenderList();draw()}
function draw(){if(T<R0)T=R0;if(T>RE())T=RE();if(!base)drawBase();ctx.setTransform(PR,0,0,PR,0,0);ctx.clearRect(0,0,LW,LH);ctx.drawImage(base,0,0,LW,LH);hits=[];
 const showHp=document.getElementById('showHp').checked;const owners={};const btr={};
 for(const id of Object.keys(D.buildings)){const tr=at(D.buildingTrack[id],T);btr[id]=tr;owners[id]=tr?tr[1]:''}
 if(ART||FLAT){const terr=territory(owners);if(terr)ctx.drawImage(terr,0,0,LW,LH);if(ART&&upper)ctx.drawImage(upper,0,0,LW,LH)}
 const order=Object.entries(D.buildings).sort((a,b)=>toPx(a[1].x,a[1].y)[1]-toPx(b[1].x,b[1].y)[1]);
 for(const [id,b] of order){const tr=btr[id];const owner=owners[id];const [px,py]=toPx(b.x,b.y);
  if(ART){const key=ART.prefabs&&ART.prefabs[b.type];if(key)sprite(key,px,py+view.s*ratio*0.18,1);
   if(b.type===1&&hasSprites){const flag=owner&&owner===SELF?'Season_fight_status_Base1@animation':owner?'Season_fight_status_Base2@animation':'Season_fight_status_Chest@animation';sprite(flag,px+view.s*0.28,py-view.s*ratio*0.05,0.75)}
   if(hasSprites&&hpRecentlyDropped(id,T))sprite('Season_fight_perform_Smoke@animation',px,py-view.s*ratio*0.2,0.8,false,.85)}
  else if(FLAT){flatBuilding(id,b,tr,owner,px,py,showHp)}
  else{for(const [x,y] of buildingCells[id]){const [cx,cy]=toPx(x,y);hexPath(ctx,cx,cy,1);ctx.fillStyle=colorOf(owner);ctx.globalAlpha=owner?0.85:0.45;ctx.fill();ctx.globalAlpha=1;ctx.strokeStyle='rgba(0,0,0,.35)';ctx.lineWidth=1;ctx.stroke()}
   hexPath(ctx,px,py,1);ctx.strokeStyle='#fff';ctx.lineWidth=2;ctx.stroke();
   const fs=Math.max(9,view.s*0.42);ctx.font=`bold ${fs}px "Microsoft YaHei",sans-serif`;ctx.textAlign='center';ctx.textBaseline='middle';ctx.fillStyle='#fff';ctx.fillText(LABEL[b.type]||'?',px,py);
   if(showHp&&tr&&tr[3]>0){const w=view.s*0.7,h=Math.max(2,view.s*0.08),y0=py+view.s*ratio*0.5-h-2;ctx.fillStyle='rgba(0,0,0,.45)';ctx.fillRect(px-w/2,y0,w,h);ctx.fillStyle='#7ddc6a';ctx.fillRect(px-w/2,y0,w*Math.max(0,Math.min(1,tr[2]/tr[3])),h)}}
  hits.push({x:px,y:py,r:bTouchR(),kind:'b',id,tr})}
 if(document.getElementById('showMoves').checked){const onlyM=pvOnly.checked&&PV.size>0;drawMoveHistory(onlyM);ctx.lineWidth=Math.max(1.5,view.s*0.05);ctx.lineJoin='round';for(const m of D.moves){if(m[1]>T||m[2]<T||(onlyM&&!PV.has(String(m[0]))))continue;const r=D.roles[m[0]];const path=mvPath(m);
  const [px,py,,pts,next]=alongPath(path,(T-m[1])/(m[2]-m[1]),true);const own=r&&r.legion===SELF&&SELF;const line=[[px,py]];for(let i=next;i<pts.length;i++)line.push(pts[i]);if(FLAT)marquee(line,own?GREEN:colorOf(r&&r.legion));else arrowLine(line,own?GREEN:colorOf(r&&r.legion));const end=pts[pts.length-1];if(ART&&hasSprites)sprite('zbz_ui_pointcircle@idle1',end[0],end[1],1.2)}}
 drawTrails();
 if(document.getElementById('showRoles').checked){const groups=new Map();const rr=Math.max(3,view.s*0.15);const units=[];
  const only=pvOnly.checked&&PV.size>0;
  for(const [id,r] of Object.entries(D.roles)){if(only&&!PV.has(id))continue;const tr=at(D.roleTrack[id],T);if(!tr||tr[1]===0||tr[1]===5)continue;
   // 阵亡的玩家坐标停在自家营地（等复活），游戏地图上不显示他们；这里也不画，否则营地上的人数球会把死人算进去
   if(tr[1]===4&&!(only&&PV.has(id)))continue;const m=moveAt(id,T);
   if(m){const [px,py,ang]=alongPath(mvPath(m),(T-m[1])/(m[2]-m[1]),true);units.push([py,px,ang,id,r,tr,m[2]]);continue}
   if(tr[2]==null)continue;const key=Math.round(tr[2])+','+Math.round(tr[3]);if(!groups.has(key))groups.set(key,new Map());const g=groups.get(key);
   if(!g.has(r.legion))g.set(r.legion,[]);g.get(r.legion).push([id,tr])}
  // 格子上的人按状态分组：发呆/驻守（阴司色圆标）、打守卫（圆标+双刀）、玩家交战（两家颜色的阴阳鱼，各写参战人数）
  const fightOf=new Map(),hitBy=new Map();for(const bid in D.buildings)for(const [a,tid] of queueState(bid,T).battles){fightOf.set(String(a),String(tid));if(+tid>=1e5)hitBy.set(String(tid),String(a))}
  // 原版画面：不在鼎上的玩家（道路格）和游戏一样直接在格子中间画头像
  const roadHeads=!!(ART&&document.getElementById('showHeads').checked),hsz=Math.max(14,view.s*0.27);
  if(roadHeads&&view.s>=48)for(const [key,g] of groups){const [x,y]=key.split(',').map(Number);if(D.buildings[x+'_'+y])continue;const [cx,cy]=toPx(x,y);const ids=[];for(const list of g.values())for(const e of list)ids.push(String(e[0]));drawHeads(null,cx,cy-view.s*0.08,hsz,ids)}
  if(document.getElementById('showMarks').checked)for(const [key,g] of groups){const [x,y]=key.split(',').map(Number);const [cx,cy]=toPx(x,y);const marks=[];const idle=new Map(),guard=new Map(),pairs=new Map();
   for(const [leg,list] of g)for(const e of list){const rid=String(e[0]);const tid=fightOf.get(rid);let other=null;
    if(tid!=null&&+tid>0&&+tid<1e5){(guard.get(leg)||guard.set(leg,[]).get(leg)).push(e);continue}
    if(tid!=null)other=D.roles[tid]?D.roles[tid].legion:null;else if(hitBy.has(rid)){const a=D.roles[hitBy.get(rid)];other=a?a.legion:null}
    if(other!=null&&other!==leg){const k=[leg,other].sort().join('|');const pr=pairs.get(k)||pairs.set(k,{a:k.split('|')[0],b:k.split('|')[1],la:[],lb:[]}).get(k);(leg===pr.a?pr.la:pr.lb).push(e);continue}
    (idle.get(leg)||idle.set(leg,[]).get(leg)).push(e)}
   for(const [leg,list] of idle)marks.push({k:'idle',leg,list});for(const [leg,list] of guard)marks.push({k:'guard',leg,list});for(const pr of pairs.values())marks.push({k:'pair',pr,list:[...pr.la,...pr.lb]});
   const n=marks.length;const base=Math.max(9,Math.min(39,view.s*0.15));
   // 原版画面的鼎中心格：标记在鼎名字上方排成一行，避开中间的建筑 UI；其他格子沿用环绕格心的排法
   const onB=!!(ART&&D.buildings[x+'_'+y]&&view.s>=48),onR=!onB&&roadHeads&&view.s>=48;const rowW=marks.reduce((w,m)=>w+(m.k==='pair'?base*2.6:base*2)+base*0.3,-base*0.3);let rx=cx-rowW/2;const ry=cy+view.s*ratio*0.3-Math.max(9,view.s*0.14)*1.15-base*1.3;
   const rowY=onR?cy-view.s*0.08+hsz*0.5+base*1.25:ry;marks.forEach((m,i)=>{let px,py;if(onB||onR){const w=m.k==='pair'?base*2.6:base*2;px=rx+w/2;py=rowY;rx+=w+base*0.3}else{const a=n>1?Math.PI*2*i/n-Math.PI/2:-Math.PI/4,d=view.s*(FLAT?0.4:(n>1?0.3:0.32));px=cx+Math.cos(a)*d;py=cy+Math.sin(a)*d*ratio/0.866}
    let rad=base;if(m.k==='pair'){rad=base*1.3;taiji(px,py,rad,colorOf(m.pr.a),colorOf(m.pr.b),m.pr.la.length,m.pr.lb.length)}
    else{badgeDot(px,py,rad,colorOf(m.leg),m.list.length);if(m.k==='guard')swords(px+rad*0.78,py-rad*0.78,rad*0.95)}
    // 建筑旁已经用头像列出驻守玩家时，标记旁不再重复写名字（只留给建筑上的进攻方、空地上的玩家）
    const bid=ART&&document.getElementById('showHeads').checked?bKeyOfCell(x,y):null;const shown=bid?queueState(bid,T).members:null;
    if(view.s>=110&&m.k==='idle'&&!onR&&!(shown&&shown.size&&m.list.every(([rid])=>shown.has(String(rid))))){const fs=Math.max(9,Math.min(12,view.s*0.075));ctx.font=`${fs}px ${UIFONT}`;ctx.textAlign='left';ctx.textBaseline='middle';ctx.lineWidth=3;ctx.strokeStyle='rgba(0,0,0,.8)';
     const names=m.list.slice(0,3).map(([rid])=>(D.roles[rid]&&D.roles[rid].name)||('#'+rid));if(m.list.length>3)names.push('…共'+m.list.length+'人');
     names.forEach((nm,j)=>{const ty=py+(j-(names.length-1)/2)*fs*1.15;ctx.strokeText(nm,px+rad+4,ty);ctx.fillStyle=SELF&&m.leg===SELF?GREEN:RED;ctx.fillText(nm,px+rad+4,ty)})}
    hits.push({x:px,y:py,r:rad+2,kind:'g',list:m.list,mk:m.k})})}
  units.sort((a,b)=>a[0]-b[0]);
  for(const [py,px,ang,id,r,tr,eta] of units){const key=ART&&ART.skinUnits&&ART.skinUnits[String(r.skin||0)]||(ART&&ART.defaultUnit);
   const flip=Math.cos(ang)<0;const ok=ART&&hasSprites&&sprite(SPR[key]?key:ART.defaultUnit,px,py,1,flip);
   if(!ok){ctx.beginPath();ctx.arc(px,py,rr,0,Math.PI*2);ctx.fillStyle=colorOf(r.legion);ctx.fill();ctx.strokeStyle='rgba(5,15,18,.85)';ctx.lineWidth=1.5;ctx.stroke();
    ctx.beginPath();ctx.moveTo(px+Math.cos(ang)*rr*1.9,py+Math.sin(ang)*rr*1.9);ctx.lineTo(px+Math.cos(ang+2.5)*rr,py+Math.sin(ang+2.5)*rr);ctx.lineTo(px+Math.cos(ang-2.5)*rr,py+Math.sin(ang-2.5)*rr);ctx.closePath();ctx.fill()}
   if(view.s>=(FLAT?70:40)){const fs=Math.max(9,Math.min(13,view.s*0.1));ctx.textAlign='center';ctx.textBaseline='bottom';ctx.lineWidth=3;ctx.strokeStyle='rgba(0,0,0,.8)';
    const nm=r.name||('#'+id);
    if(ok){const f2=Math.max(9,Math.min(16,view.s*0.085));ctx.font=`bold ${f2}px ${UIFONT}`;ctx.textBaseline='top';const ly=py+view.s*0.08,me=SELF&&r.legion===SELF;ctx.strokeText(nm,px,ly);ctx.fillStyle=me?GREEN:RED;ctx.fillText(nm,px,ly);}
    else{const ly=py-view.s*0.2;ctx.font=`bold ${fs}px "Microsoft YaHei",sans-serif`;ctx.strokeText(nm,px,ly);ctx.fillStyle='#fff';ctx.fillText(nm,px,ly);
    ctx.font=`${fs*0.85}px "Microsoft YaHei",sans-serif`;const lg=nameOf(r.legion);ctx.strokeText(lg,px,ly-fs*1.05);ctx.fillStyle=colorOf(r.legion);ctx.fillText(lg,px,ly-fs*1.05)}}
   hits.push({x:px,y:py-view.s*0.15,r:unitHitR(),kind:'r',id,tr})}}
 if(ART){for(const [id,b] of order){const [px,py]=toPx(b.x,b.y);topUI(b,id,btr[id],owners[id],px,py)}}
 drawPvMarkers();if(qOpen&&Math.abs(T-qLastT)>=0.5)renderQueue();
 document.getElementById('clock').textContent=END.checked?fmt(R0)+'–'+fmt(RE())+' · '+fmt(T):R0>0?fmt(R0)+' → '+fmt(T):fmt(T)+' / '+fmt(D.duration);
 document.getElementById('slider').value=D.duration?T/D.duration*1000:0;
 {const tl=document.getElementById('tl');tl.style.setProperty('--sf',D.duration?R0/D.duration:0);tl.style.setProperty('--tf',D.duration?T/D.duration:0);tl.style.setProperty('--ef',D.duration?RE()/D.duration:1);tl.classList.toggle('endm',END.checked);const sb=document.getElementById('startBtn'),on=R0>0;if(sb.dataset.on!==String(on)){sb.dataset.on=on;sb.innerHTML=on?'✕<span class="lbl"> 起点</span>':'⇤<span class="lbl"> 起点</span>';sb.title=on?'清除起始点（回到整场）':'把当前时刻设为起始点'}}
 table();renderFirst();events();cursor();pvChips()}
function table(){const rows=legionIds.map(id=>{const tr=at(D.legionTrack[id],T);let held=0,alive=0,total=0;
 for(const bid in D.buildingTrack){const b=at(D.buildingTrack[bid],T);if(b&&b[1]===id)held++}
 for(const rid in D.roles){if(D.roles[rid].legion!==id)continue;const r=at(D.roleTrack[rid],T);if(!r||r[1]===0)continue;total++;if(r[1]!==4)alive++}
 return [id,tr?tr[1]:0,held,alive,total]}).sort((a,b)=>b[1]-a[1]);
 document.getElementById('legionTable').innerHTML='<tr><th>阴司</th><th>积分</th><th>建筑</th><th>存活/在场</th></tr>'+rows.map(r=>`<tr><td><span class="sw" style="background:${colorOf(r[0])}"></span>${esc(nameOf(r[0]))}</td><td>${Math.round(r[1])}</td><td>${r[2]}</td><td>${r[3]}/${r[4]}</td></tr>`).join('')}
const esc=s=>String(s).replace(/[&<>"]/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c]));
const KINDS={capture:'占领',kill:'击杀',guard:'守卫',death:'阵亡',notice:'通知',gap:'中断',end:'结束'};const on={};Object.keys(KINDS).forEach(k=>on[k]=k!=='guard');
document.getElementById('eventFilters').innerHTML=Object.entries(KINDS).map(([k,v])=>`<label><input type="checkbox" data-k="${k}" ${on[k]?'checked':''}> ${v}</label>`).join('');
document.getElementById('eventFilters').addEventListener('change',e=>{on[e.target.dataset.k]=e.target.checked;renderEvents()});
const evBox=document.getElementById('events');let evNodes=[];
function renderEvents(){evBox.innerHTML='';evNodes=[];D.events.forEach(e=>{if(!on[e[1]])return;const d=document.createElement('div');d.innerHTML=`<span class="tm">${fmt(e[0])}</span>${esc(e[2])}`;d.onclick=()=>{T=e[0];draw()};evBox.appendChild(d);evNodes.push([e[0],d])});events(true)}
let lastNow=null;function events(force){let now=null;for(const [t,d] of evNodes){const past=t<=T,show=t<=HI()&&t>=R0;d.classList.toggle('past',past);d.classList.toggle('hid',!show);d.classList.remove('now');if(show)now=d}
 if(now){now.classList.add('now');if(now!==lastNow||force){const top=now.offsetTop-evBox.offsetTop;if(top<evBox.scrollTop||top>evBox.scrollTop+evBox.clientHeight-20)evBox.scrollTop=top-evBox.clientHeight/2}}lastNow=now}
// ── 积分曲线 ──
const svg=document.getElementById('chart');const CW=800,CH=150;svg.setAttribute('viewBox',`0 0 ${CW} ${CH}`);svg.setAttribute('preserveAspectRatio','none');
let maxScore=1;for(const id in D.legionTrack)for(const p of D.legionTrack[id])maxScore=Math.max(maxScore,p[1]);
const cx=t=>D.duration?t/D.duration*CW:0,cy=v=>CH-6-v/maxScore*(CH-14);
window.__chartRedraw=()=>{svg.innerHTML=legionIds.map(id=>{const tr=D.legionTrack[id]||[];if(!tr.length)return '';let d='M'+cx(tr[0][0])+','+cy(tr[0][1]);for(let i=1;i<tr.length;i++)d+=' H'+cx(tr[i][0])+' V'+cy(tr[i][1]);d+=' H'+CW;return `<path d="${d}" fill="none" stroke="${colorOf(id)}" stroke-width="1.6" vector-effect="non-scaling-stroke"/>`}).join('')+(ZERO?`<line x1="${cx(ZERO)}" x2="${cx(ZERO)}" y1="0" y2="${CH}" stroke="#ed8f52" stroke-dasharray="4 3" vector-effect="non-scaling-stroke"/>`:'')+'<rect id="stShade" x="0" y="0" height="'+CH+'" width="'+cx(R0)+'" fill="#000" fill-opacity=".5"/><rect id="enShade" y="0" height="'+CH+'" x="'+cx(RE())+'" width="'+(CW-cx(RE()))+'" fill="#000" fill-opacity=".5"/><line id="cur" y1="0" y2="'+CH+'" stroke="currentColor" stroke-opacity=".5" vector-effect="non-scaling-stroke"/>';};window.__chartRedraw();
svg.addEventListener('click',e=>{const r=svg.getBoundingClientRect();T=(e.clientX-r.left)/r.width*D.duration;draw()});
function cursor(){const l=document.getElementById('cur');l.setAttribute('x1',cx(T));l.setAttribute('x2',cx(T));const sh=document.getElementById('stShade');if(sh)sh.setAttribute('width',cx(R0));const se=document.getElementById('enShade');if(se){se.setAttribute('x',cx(RE()));se.setAttribute('width',CW-cx(RE()))}}
// ── 统计与覆盖 ──
function statTable(){document.getElementById('statTable').innerHTML='<tr><th>阴司</th><th>积分</th><th>击杀</th><th>阵亡</th><th>守卫</th><th title="各建筑被本阴司占领的时长相加">建筑占领累计</th></tr>'+D.stats.map(s=>`<tr><td><span class="sw" style="background:${colorOf(s.id)}"></span>${esc(s.name)}</td><td>${Math.round(s.score)}</td><td>${s.kills}</td><td>${s.deaths}</td><td>${s.guardKills}</td><td>${dur(s.holdSeconds)}</td></tr>`).join('');}statTable();
document.getElementById('coverage').innerHTML=Object.entries(D.coverage).map(([k,v])=>`<span>${esc(k)}</span><b>${esc(v)}</b>`).join('');
// ── 交互 ──
const slider=document.getElementById('slider');slider.oninput=()=>{T=Math.max(R0,Math.min(RE(),slider.value/1000*D.duration));draw()};
// 起点 / 终点：拖金色竖条（鼠标、触屏都行），双击还原；⇤ 按钮把当前时刻设为起点；「到终点」切换显示范围
{const at=e=>{const r=slider.getBoundingClientRect(),th=parseFloat(getComputedStyle(document.getElementById('tl')).getPropertyValue('--th'))||16;const f=Math.max(0,Math.min(1,(e.clientX-r.left-th/2)/(r.width-th)));return f<0.003?0:f>0.997?D.duration:f*D.duration};
 const setS=s=>setRange(Math.min(s,RE()),R1===Infinity?null:R1),setE=v=>setRange(R0,v>=D.duration?null:Math.max(v,R0));
 const handle=(h,set,reset)=>{let on=false;
  h.addEventListener('pointerdown',e=>{e.preventDefault();e.stopPropagation();on=true;h.classList.add('on');try{h.setPointerCapture(e.pointerId)}catch(_){}});
  h.addEventListener('pointermove',e=>{if(on)set(at(e))});
  const end=()=>{on=false;h.classList.remove('on')};h.addEventListener('pointerup',end);h.addEventListener('pointercancel',end);
  h.addEventListener('dblclick',reset)};
 handle(document.getElementById('startH'),setS,()=>setS(0));handle(document.getElementById('endH'),setE,()=>setE(D.duration));
 END.onchange=()=>{mvHist.key='';draw()};
 document.getElementById('startBtn').onclick=()=>setS(R0>0?0:T)}
const playBtn=document.getElementById('play');let lastFrame=0;
const playLabel=()=>{playBtn.innerHTML=playing?'❚❚<span class="lbl"> 暂停</span>':'▶<span class="lbl"> 播放</span>';keepAwake(playing)};
let wakeLock=null;function keepAwake(on){/* 手机播放时不让屏幕自动熄灭 */try{if(on&&!wakeLock&&navigator.wakeLock)navigator.wakeLock.request('screen').then(l=>{wakeLock=l;l.addEventListener('release',()=>{wakeLock=null})}).catch(()=>{});else if(!on&&wakeLock){wakeLock.release();wakeLock=null}}catch(_){}}
document.addEventListener('visibilitychange',()=>{if(document.visibilityState==='visible'&&playing)keepAwake(true)});
const jump=t=>{T=Math.max(R0,Math.min(RE(),t));draw()};document.getElementById('back30').onclick=()=>jump(T-30);document.getElementById('fwd30').onclick=()=>jump(T+30);
document.getElementById('clock').onclick=()=>{if(ZERO)jump(ZERO)};
playBtn.onclick=()=>{playing=!playing;playLabel();if(playing&&T>=RE())T=R0;lastFrame=performance.now();requestAnimationFrame(loop)};
function loop(now){if(!playing)return;const sp=+document.getElementById('speed').value;T+=(now-lastFrame)/1000*sp;lastFrame=now;if(T>=RE()){T=RE();playing=false;playLabel()}draw();if(playing)requestAnimationFrame(loop)}
['showRoles','showMoves','showHp','showHeads','showMarks'].forEach(id=>document.getElementById(id).onchange=draw);
const tip=document.getElementById('tip');
function scale(e){const r=cv.getBoundingClientRect();return [(e.clientX-r.left)*LW/r.width,(e.clientY-r.top)*LH/r.height]}
window.addEventListener('resize',()=>{const old=LW;fitCanvas();const k=LW/old;view.ox*=k;view.oy*=k;view.s*=k;base=null;terrCanvas=null;draw()});
cv.addEventListener('wheel',e=>{e.preventDefault();const [mx,my]=scale(e),k=e.deltaY<0?1.15:1/1.15;view.ox=mx-(mx-view.ox)*k;view.oy=my-(my-view.oy)*k;view.s*=k;base=null;draw()},{passive:false});
let drag=null,downAt=null;cv.addEventListener('mousedown',e=>{drag=scale(e);downAt=drag;cv.style.cursor='grabbing'});window.addEventListener('mouseup',()=>{drag=null;cv.style.cursor='grab'});
// ── 触屏：单指拖动、双指缩放、轻点等同鼠标点击（选人 / 打开建筑队列 / 打开事件），轻点空白处显示悬停信息 ──
// 全屏按钮：优先用浏览器全屏并在安卓上锁定横屏；不支持时（iPhone）退回到页面内铺满
{const btn=document.getElementById('fsBtn'),de=document.documentElement;
 const native=()=>document.fullscreenElement||document.webkitFullscreenElement;
 const sync=()=>{const on=document.body.classList.contains('fs');btn.innerHTML=on?'🗗<span class="lbl"> 退出全屏</span>':'⛶<span class="lbl"> 全屏</span>';btn.title=on?'退出全屏':'全屏';setTimeout(()=>window.dispatchEvent(new Event('resize')),150)};
 btn.onclick=async()=>{if(document.body.classList.contains('fs')){document.body.classList.remove('fs');if(native()){try{await(document.exitFullscreen||document.webkitExitFullscreen).call(document)}catch(_){}}sync();return}
  document.body.classList.add('fs');const req=de.requestFullscreen||de.webkitRequestFullscreen;if(req){try{await req.call(de,{navigationUI:'hide'});if(screen.orientation&&screen.orientation.lock)screen.orientation.lock('landscape').catch(()=>{})}catch(_){}}
  window.scrollTo(0,0);sync()};
 const onFs=()=>{if(!native()&&document.body.classList.contains('fs')&&btn.dataset.native){document.body.classList.remove('fs');sync()}btn.dataset.native=native()?'1':''};
 document.addEventListener('fullscreenchange',onFs);document.addEventListener('webkitfullscreenchange',onFs)}
let lastTouchEnd=0;
{const pts=new Map();let pinch=null,tap=null;
 const asideEl=document.getElementById('aside');document.getElementById('panelBtn').onclick=()=>asideEl.classList.add('open');document.getElementById('asideClose').onclick=()=>asideEl.classList.remove('open');
 document.getElementById('portraitOk').onclick=()=>document.getElementById('portraitTip').remove();setTimeout(()=>{const t=document.getElementById('portraitTip');if(t)t.remove()},5000);
 cv.addEventListener('pointerdown',e=>{if(e.pointerType==='mouse')return;if(e.isPrimary){pts.clear();pinch=null}try{cv.setPointerCapture(e.pointerId)}catch(_){}pts.set(e.pointerId,scale(e));
  if(pts.size===1)tap={p:scale(e),t:performance.now(),x:e.clientX,y:e.clientY};else tap=null;
  if(pts.size===2){const [a,b]=[...pts.values()];pinch={d:Math.hypot(a[0]-b[0],a[1]-b[1]),m:[(a[0]+b[0])/2,(a[1]+b[1])/2]}}});
 cv.addEventListener('pointermove',e=>{if(e.pointerType==='mouse'||!pts.has(e.pointerId))return;const prev=pts.get(e.pointerId),p=scale(e);pts.set(e.pointerId,p);
  if(pts.size===1){if(tap&&Math.hypot(p[0]-tap.p[0],p[1]-tap.p[1])<8)return;tap=null;view.ox+=p[0]-prev[0];view.oy+=p[1]-prev[1];base=null;draw();return}
  if(pts.size===2&&pinch){const [a,b]=[...pts.values()];const d=Math.hypot(a[0]-b[0],a[1]-b[1]),m=[(a[0]+b[0])/2,(a[1]+b[1])/2];const k=d/(pinch.d||d);
   view.ox=m[0]-(pinch.m[0]-view.ox)*k;view.oy=m[1]-(pinch.m[1]-view.oy)*k;view.s*=k;pinch={d,m};base=null;draw()}});
 const end=e=>{if(e.pointerType==='mouse'||!pts.has(e.pointerId))return;pts.delete(e.pointerId);lastTouchEnd=performance.now();if(pts.size<2)pinch=null;
  if(tap&&performance.now()-tap.t<400){const t=tap;tap=null;downAt=null;pts.clear();pinch=null;
   const p=t.p;const h=pick(p);
   if(h){cv.dispatchEvent(new MouseEvent('click',{clientX:t.x,clientY:t.y}))}
   else{cv.dispatchEvent(new MouseEvent('mousemove',{clientX:t.x,clientY:t.y}))}}};
 cv.addEventListener('pointerup',end);cv.addEventListener('pointercancel',end);
 cv.addEventListener('touchend',e=>e.preventDefault(),{passive:false})}// 阻止浏览器补发鼠标事件，否则补发的 click 会落在刚打开的弹窗上把它关掉
cv.addEventListener('click',e=>{if(e.isTrusted&&performance.now()-lastTouchEnd<700)return;// 触屏轻点由上面的手势代码派发，忽略浏览器补发的 click
 const p=scale(e);if(downAt&&Math.hypot(p[0]-downAt[0],p[1]-downAt[1])>4)return;const h=pick(p);if(!h)return;
 // 点事件图标：在鼎上就打开这座鼎的界面并直接切到历史记录；不在鼎上（道路格）仍弹事件列表
 if(h.kind==='pe'){const bid=bKeyOfCell(h.cell[0],h.cell[1]);if(bid&&D.buildings[bid]){openQueue(bid,'his');return}openEvents((buildingAt(h.cell[0],h.cell[1])||'('+h.cell.join(',')+')')+' · '+KIND[h.k][0]+'事件',h.list);return}
 if(h.kind==='b'){openQueue(h.id);return}
 if(h.kind==='r')pvToggle(h.id);else if(h.kind==='g'&&h.list.length<=5)h.list.forEach(([id])=>pvToggle(id))});
cv.addEventListener('mousemove',e=>{if(e.isTrusted&&performance.now()-lastTouchEnd<700)return;const p=scale(e);if(drag){view.ox+=p[0]-drag[0];view.oy+=p[1]-drag[1];drag=p;base=null;draw();return}
 const h=pick(p);if(!h){tip.style.display='none';return}
 let html='';if(h.kind==='pe'){html=`<b>${esc(buildingAt(h.cell[0],h.cell[1])||'('+h.cell.join(',')+')')}</b><br>`+h.list.slice(-8).map(evLine).join('<br>')+(h.list.length>8?`<br>…共 ${h.list.length} 条`:'')+'<br><small>'+(bKeyOfCell(h.cell[0],h.cell[1])?'点击查看这座鼎的历史记录':'点击查看详情')+'</small>'}
 else if(h.kind==='b'){const b=D.buildings[h.id],t=h.tr||[],q=queueAt(h.id,T);html=`<b>${esc(bname(h.id))}</b> <small>(${esc(h.id)})</small><br>归属：${esc(nameOf(t[1]))}<br>耐久：${Math.round(t[2]||0)}/${Math.round(t[3]||0)}<br>进攻 ${q.atk.length}　防守 ${q.def.length}　交战 ${q.battles.length}<br><small>点击查看队列</small>`}
 else if(h.kind==='g'){html=h.list.slice(0,12).map(([id,t])=>{const r=D.roles[id];return `<b>${esc(r.name||id)}</b> <small>ID ${esc(id)}</small>（${esc(nameOf(r.legion))}）${STATES[t[1]]||t[1]} 战力${Math.round(r.power/10000)}万`}).join('<br>')+(h.list.length>12?`<br>…共${h.list.length}人`:'')}
 else{const r=D.roles[h.id],t=h.tr;html=`<b>${esc(r.name||h.id)}</b> <small>ID ${esc(h.id)}</small>（${esc(nameOf(r.legion))}）<br>${STATES[t[1]]||t[1]}　战力 ${powerOf(r)}<br>击杀 ${t[5]}　阵亡 ${t[6]}　守卫 ${t[7]}　积分 ${Math.round(t[4])}`}
 const wr=document.getElementById('mapWrap').getBoundingClientRect();tip.innerHTML=html;tip.style.display='block';tip.style.left=(e.clientX-wr.left+12)+'px';tip.style.top=(e.clientY-wr.top+12)+'px'});
cv.addEventListener('mouseleave',()=>tip.style.display='none');
pvLegion.innerHTML+=legionIds.map(id=>`<option value="${esc(id)}">${esc(nameOf(id))}</option>`).join('');
{const sel=document.getElementById('style');if(!ARTDATA){sel.querySelector('option[value=game]').disabled=true}sel.onchange=()=>setStyle(sel.value);
 let saved=null;try{saved=localStorage.getItem('e0e1ReplayStyle')}catch(e){}FLAT=!ARTDATA||saved==='flat';ART=FLAT?null:ARTDATA;hasSprites=!FLAT&&SPRITES_OK;sel.value=FLAT?'flat':'game';if(FLAT)cv.style.background='#0e1318';window.__chartRedraw();statTable()}
renderEvents();pvRenderList();draw();
{let lastIdle=0;(function idle(now){// 暂停时也要重画：精灵动画、行军线跑马灯
 if(!playing&&now-lastIdle>60&&(hasSprites||PV.size>0||(document.getElementById('showMoves').checked&&D.moves.some(m=>m[1]<=T&&m[2]>=T)))){lastIdle=now;draw()}requestAnimationFrame(idle)})(0)}
</script></body></html>"""


def render(title: str, replay: dict) -> str:
    data = json.dumps(replay, ensure_ascii=False, separators=(',', ':')).replace('</', '<\\/')
    return TEMPLATE.replace('__TITLE__', html.escape(title)).replace('__DATA__', data)
