"""Standalone HTML viewer for a replay or an evidence audit."""
import json
from pathlib import Path


def write_replay_html(path, title, data):
    payload = json.dumps(dict(data, title=title), ensure_ascii=False, allow_nan=False).replace('<', r'\u003c')
    Path(path).write_text(_HTML.replace('<!-- REPLAY_DATA -->', payload, 1), encoding='utf-8')


_HTML = """<!doctype html>
<html lang="zh-CN">
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>血月战场回放</title>
<style>
:root{color-scheme:dark;--bg:#101018;--panel:#1b1b28;--line:#37374c;--text:#f5efff;--muted:#beb6cc;--rose:#ff8fa6;--lime:#cbeea3}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--text);font:15px/1.55 system-ui,"Microsoft YaHei",sans-serif}
main{max-width:1300px;margin:auto;padding:28px 24px 42px}h1,h2,p{margin:0}h1{font-size:clamp(25px,5vw,40px)}h2{font-size:18px}
.muted{color:var(--muted)}#summary{margin-top:6px}.metrics{display:flex;flex-wrap:wrap;gap:8px;margin:18px 0}.metrics span{padding:5px 10px;border:1px solid var(--line);border-radius:8px;color:var(--lime)}
.layout{display:grid;grid-template-columns:minmax(0,3fr) minmax(240px,1fr);gap:16px}
.panel{border:1px solid var(--line);border-radius:13px;background:var(--panel);padding:14px;min-width:0}
.scene canvas{display:block;width:100%;height:clamp(280px,52vw,640px);background:#151521;border-radius:8px;touch-action:manipulation}
.controls{display:grid;grid-template-columns:minmax(0,1fr) auto;gap:12px;align-items:center;margin-top:10px;padding:5px 0}
input[type=range]{width:100%;accent-color:var(--rose);min-height:32px}.section{margin-top:15px}
ul{padding-left:20px;margin:9px 0 0}li{margin:4px 0}.note{margin-top:8px;font-size:13px}
.key{display:flex;flex-wrap:wrap;gap:6px 13px;margin-top:10px;color:var(--muted)}
.swatch{display:inline-block;width:.65em;height:.65em;border-radius:50%;margin-right:6px;vertical-align:1px}
#selection{margin-top:10px;color:var(--muted)}#selection label{display:grid;gap:6px}
select{max-width:100%;font:inherit;padding:8px;color:var(--text);background:#151521;border:1px solid var(--line);border-radius:6px}
@media(max-width:760px){main{padding:18px 12px 32px}.layout{grid-template-columns:minmax(0,1fr)}.panel{padding:10px}}
</style>
<main>
 <h1 id="title"></h1><p id="summary" class="muted"></p><div class="metrics" id="metrics"></div>
 <div class="layout">
  <section class="panel scene">
   <canvas id="map" aria-label="血月战场拓扑图"></canvas>
   <div class="controls"><input id="time" type="range" min="0" step="1" value="0" aria-label="时间轴（秒）"><output id="clock" for="time"></output></div>
   <p class="note muted" id="clock-note"></p><div id="legend" class="key"></div>
  </section>
  <aside class="panel">
   <h2>建筑状态</h2><div id="selection"></div>
   <section class="section"><h2>战报质检</h2><ul id="audit"></ul></section>
   <section class="section"><h2>守卫击杀</h2><ul id="activity"></ul></section>
   <section class="section"><h2>回溯记录</h2><ul id="repairs"></ul></section>
  </aside>
 </div>
</main>
<script id="replay-data" type="application/json"><!-- REPLAY_DATA --></script>
<script>
'use strict';
const data=JSON.parse(document.getElementById('replay-data').textContent);
const get=id=>document.getElementById(id);
const add=(parent,tag,text)=>{const el=document.createElement(tag);el.textContent=text;parent.append(el);return el;};
const nodes=new Map(data.nodes.map(node=>[node.id,node]));
const factions=[...new Set([...data.nodes.map(n=>n.initial_owner),...data.timeline.map(n=>n.clan)].filter(Boolean))];
const colors=['#fa8094','#68dcdf','#eac777','#a7a5fa','#a8e18c','#f596cf','#ffa266','#7cb4ff'];
const color=owner=>owner ? colors[factions.indexOf(owner)%colors.length] : '#a09ab7';
const name=clan=>clan ? data.names[clan] || '阴司 '+clan : data.hits ? '无主' : '未知';
const canvas=get('map'),ctx=canvas.getContext('2d'),slider=get('time');
const origin=Math.floor(data.timeRange[0]/1000);
slider.max=String(Math.max(0,Math.floor(data.timeRange[1]/1000)-origin));
slider.disabled=Number(slider.max)===0;
get('title').textContent=data.title;
get('summary').textContent=Object.keys(data.unverified).length
 ? '部分观测缺少定位或初始归属，回放以可验证的数据为限。' : '按本场耐久顺序计数，出现矛盾时回溯补记。';
get('clock-note').textContent=origin ? '时间轴以本次纳入的首条战报为起点。' : '当前没有带时间的守卫战报。';
for(const [key,value] of Object.entries({...data.coverage,建筑节点:nodes.size,可定位击杀:data.located,参与回放:data.hits}))
  add(get('metrics'),'span',key+' '+value);
for(const [key,value] of Object.entries(data.unverified)) add(get('audit'),'li',key+' · '+value+' 条');
if(!get('audit').childElementCount) add(get('audit'),'li','当前输入均有必要的地理与归属信息。');
for(const [key,value] of Object.entries(data.activity)) add(get('activity'),'li',key+' · '+value+' 次');
if(!get('activity').childElementCount) add(get('activity'),'li','暂无数据');
const issues=new Map();
for(const entry of data.diagnostics){
  const key=entry.kind+(entry.repair?'（已回溯）':'（未解决）');
  issues.set(key,(issues.get(key)||0)+(entry.count||1));
}
for(const [key,value] of issues) add(get('repairs'),'li',key+' · '+value+' 次');
if(!issues.size) add(get('repairs'),'li',data.hits ? '未发现可检验的矛盾。' : '证据不足，尚未执行占领纠错。');
for(const clan of [null,...factions]){
  const label=add(get('legend'),'span',name(clan));
  const dot=document.createElement('i');dot.className='swatch';dot.style.background=color(clan);label.prepend(dot);
}
const label=add(get('selection'),'label','选择建筑');
const chooser=add(label,'select','');
for(const node of nodes.values()) add(chooser,'option',node.name).value=node.id;
chooser.disabled=!nodes.size;
const detail=add(get('selection'),'p','');
let projected=new Map();
const offset=seconds=>[Math.floor(seconds/60),seconds%60].map(x=>String(x).padStart(2,'0')).join(':');
function draw(){
  const {width,height}=canvas.getBoundingClientRect(),scale=devicePixelRatio||1;
  if(!width||!height)return;
  const w=Math.round(width*scale),h=Math.round(height*scale);
  if(canvas.width!==w||canvas.height!==h){canvas.width=w;canvas.height=h;}
  ctx.setTransform(scale,0,0,scale,0,0);ctx.clearRect(0,0,width,height);
  const seconds=Number(slider.value);
  get('clock').textContent=offset(seconds);
  if(!nodes.size){
    ctx.fillStyle='#beb6cc';ctx.font='15px system-ui';ctx.textAlign='center';
    ctx.fillText('暂无该场地图拓扑',width/2,height/2);
    return;
  }
  const seen=new Map(data.nodes.map(row=>[row.id,{owner:row.initial_owner}]));
  const ms=(origin+seconds+1)*1000-1;
  for(const event of data.timeline){
    if(event.time>ms)break;
    seen.set(event.node,{owner:event.clan,event});
  }
  const xs=data.nodes.map(n=>n.x),ys=data.nodes.map(n=>n.y);
  const minX=Math.min(...xs),maxX=Math.max(...xs),minY=Math.min(...ys),maxY=Math.max(...ys);
  const zoom=Math.min((width-26)/Math.max(1,maxX-minX),(height-26)/Math.max(1,maxY-minY));
  projected=new Map(data.nodes.map(n=>[n.id,[width/2+(n.x-(minX+maxX)/2)*zoom,height/2+(n.y-(minY+maxY)/2)*zoom]]));
  ctx.strokeStyle='#3a3852';ctx.lineWidth=1;
  for(const node of nodes.values()){
    const [x,y]=projected.get(node.id);
    for(const next of node.neighbors){
      if(next<=node.id)continue;
      ctx.beginPath();ctx.moveTo(x,y);ctx.lineTo(...projected.get(next));ctx.stroke();
    }
  }
  for(const node of nodes.values()){
    const [x,y]=projected.get(node.id),state=seen.get(node.id);
    const radius=node.type_id==='6'?6:node.type_id==='1'?5:4;
    ctx.beginPath();ctx.arc(x,y,radius,0,2*Math.PI);ctx.strokeStyle=color(state.owner);
    ctx.fillStyle=color(state.owner);ctx.lineWidth=chooser.value===node.id?3:1.25;
    if(state.owner)ctx.fill();
    if(state.event?.inferred)ctx.setLineDash([2,2]);
    ctx.stroke();ctx.setLineDash([]);
  }
  const selected=nodes.get(chooser.value);
  if(selected){
    const state=seen.get(selected.id);
    const affiliation=state.event?.inferred ? name(state.owner)+'（推断）' : name(state.owner);
    const repair=state.event?.missing
      ? ' · 补记 '+state.event.missing+' 次 · 时段 '+(state.event.earliest
        ? offset(Math.max(0,Math.floor(state.event.earliest/1000)-origin)) : '未知起点')
        +' 至 '+offset(Math.max(0,Math.floor(state.event.time/1000)-origin)) : '';
    detail.textContent=selected.name+' · '+selected.id+' · 耐久 '+selected.guards+' · '+affiliation+repair;
  }
}
slider.addEventListener('input',draw);
chooser.addEventListener('change',draw);
canvas.addEventListener('click',event=>{
  const bounds=canvas.getBoundingClientRect(),x=event.clientX-bounds.left,y=event.clientY-bounds.top;
  let best=null,distance=169;
  for(const [id,[a,b]] of projected){
    const candidate=(x-a)**2+(y-b)**2;
    if(candidate<distance){distance=candidate;best=id;}
  }
  if(best){chooser.value=best;draw();}
});
if(typeof ResizeObserver!=='undefined')new ResizeObserver(draw).observe(canvas);
draw();
</script>
</html>
"""
