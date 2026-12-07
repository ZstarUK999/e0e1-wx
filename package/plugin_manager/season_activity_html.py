"""Write a self-contained HTML snapshot of the activity assessment."""
from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path

from .power_format import format_power
from .season_affiliation import battle_affiliation


def export_activity_html(path, bucket, metrics, breakdown, average_drop, *, mode='mean', hints=None,
                         include_former_members=False):
    members = {str(member) for member in bucket.get('activity_members', ())}
    powers = bucket.get('activity_member_powers', {})
    ratings = bucket.get('activity_ratings', {})
    history = bucket.get('wars', {})
    wars = sorted(bucket.get('activity_wars', {}).values(),
                  key=lambda war: (war.get('seasonId') or 0, war.get('bTimeId') or 0), reverse=True)
    players = {}
    matches = []
    for war in wars:
        war_id = str(war['warId'])
        rows = []
        for row in war['rows']:
            player = str(row['id'])
            if not include_former_members and player not in members:
                continue
            info = players.setdefault(player, {
                'name': None, 'power': format_power(powers.get(player)),
                'rating': ratings.get(player, '待定'),
            })
            if not info['name'] and row.get('name'):
                info['name'] = row['name']
            affiliation = battle_affiliation(bucket, war_id, player, include_inferred=True)
            rows.append({'id': player, 'nameAtBattle': affiliation.get('observedName') or row.get('name'),
                         **affiliation,
                         **{key: row.get(key) for key, _ in (*metrics, *breakdown)}})
        matches.append(dict(id=war_id, name=war.get('name'), season=war.get('seasonId'),
                            week=history.get(war_id, {}).get('week'),
                            round=war.get('bTimeId'), rows=rows))
    if not players:
        raise ValueError('当前名单范围没有可导出的玩家战绩')
    updated = bucket.get('activity_updated_at')
    payload = json.dumps({
        'matches': matches, 'players': players, 'members': len(members),
        'includeFormerMembers': include_former_members,
        'metrics': metrics, 'breakdown': breakdown, 'hints': hints or {},
        'mode': mode, 'drop': average_drop,
        'updated': datetime.fromtimestamp(updated).astimezone().isoformat() if updated else None,
    }, ensure_ascii=False, allow_nan=False).replace('<', r'\u003c')
    Path(path).write_text(_PAGE.replace('<!-- ACTIVITY_DATA -->', payload, 1), encoding='utf-8')


# Inlined so the packaged desktop app and the exported file need no web assets.
_PAGE = """<!doctype html>
<html lang="zh-CN">
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>血月积极度考核</title>
<style>
:root{color-scheme:dark;--bg:#100b12;--surface:#1d141d;--line:#3d2936;--text:#f8ebef;--muted:#c4aab7;--rose:#ff8c9f;--gold:#ffd099;--green:#a5e0bb}
*{box-sizing:border-box}
body{margin:0;background:radial-gradient(ellipse at 70% 0,#351522,transparent 600px),var(--bg);color:var(--text);font:15px/1.55 "Microsoft YaHei UI","PingFang SC",system-ui,sans-serif}
a{color:var(--rose);text-decoration:none}
a:hover{text-decoration:underline}
:focus-visible{outline:2px solid var(--gold);outline-offset:3px}
.wrap{width:min(1280px,calc(100% - 64px));margin:auto}
header{border-bottom:1px solid var(--line)}
.hero{position:relative;isolation:isolate;overflow:hidden;min-height:176px;padding:36px 0 24px}
.hero:after{content:"";position:absolute;z-index:-1;right:8%;top:-104px;width:282px;height:282px;border-radius:50%;background:radial-gradient(circle at 44% 70%,#b64455,#591d31 57%,#301322 74%);box-shadow:0 0 85px #b532543e,inset 0 0 38px #ffabba38;opacity:.67}
h1,h2,h3,p{margin:0}
h1{font-size:clamp(30px,5vw,54px);line-height:1.2;color:var(--gold);letter-spacing:.05em}
.hero p,.sub,.mini{color:var(--muted)}
.hero p{margin-top:12px}
.nav{display:flex;gap:10px}
.nav a{color:var(--muted);border-bottom:2px solid transparent;padding:10px 20px;white-space:nowrap}
.nav a[aria-current]{color:var(--gold);border-color:var(--rose)}
main{padding:28px 0 52px}
main:focus{outline:none}
.heading{margin-bottom:18px}
.heading h2{font-size:27px;overflow-wrap:anywhere}
.heading .sub,.heading .rating{margin-top:5px}
.back{display:inline-block;margin-bottom:10px;padding:5px 0}
.cards{display:grid;grid-template-columns:repeat(auto-fit,minmax(135px,1fr));gap:12px;margin-bottom:22px}
.card,.panel,.match-link{background:linear-gradient(160deg,#271722,var(--surface));border:1px solid var(--line);border-radius:13px}
.card{padding:13px 16px;min-width:0}
.card b{display:block;font:700 clamp(20px,3vw,30px)/1.3 "Bahnschrift",system-ui,sans-serif;color:var(--gold);overflow-wrap:anywhere}
.card small{display:block}
.leaderboards{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(310px,100%),1fr));gap:16px;margin-bottom:20px}
.rank-controls{margin-top:8px}
.ranking-note{margin-bottom:12px}
.match-chart{margin-bottom:20px}
.panel{min-width:0;padding:17px}
.panel h3{font-size:17px;margin-bottom:12px}
.bars{display:grid;gap:8px}
.bar-row{display:grid;grid-template-columns:minmax(65px,1fr) minmax(35px,2fr) auto;gap:10px;align-items:center;min-height:29px}
.bar-row a{overflow-wrap:anywhere}
.bar-track{height:8px;border-radius:9px;overflow:hidden;background:#442936}
.bar-fill{height:100%;display:block;background:linear-gradient(90deg,#9e3b5a,#fe8b96);border-radius:9px}
.more-ranks{margin-top:8px}
.more-ranks summary{color:var(--rose);cursor:pointer;padding:8px 0}
.more-ranks .bars{margin-top:4px}
.number,.card b,td{font-variant-numeric:tabular-nums}
.toolbar{display:flex;gap:12px;align-items:end;flex-wrap:wrap;margin:0 0 14px}
.toolbar label{display:grid;gap:4px;color:var(--muted)}
input,select{background:#211521;color:var(--text);font:inherit;border:1px solid #624252;border-radius:8px;padding:8px 10px;max-width:100%;min-height:42px}
input[type=number]{width:105px}
.rating{display:inline-block;color:var(--gold);background:#4c3127;padding:2px 8px;border-radius:8px;font-size:13px;white-space:nowrap}
.rating.pass{background:#233b30;color:var(--green)}
.rating.fail{background:#4a2330;color:#ffafba}
.table-wrap{border:1px solid var(--line);border-radius:12px;overflow:auto;background:var(--surface)}
table{width:100%;border-collapse:collapse;text-align:right}
th,td{padding:10px 12px;border-bottom:1px solid var(--line)}
th{white-space:nowrap;background:#2b1b28;color:var(--muted);font-weight:600}
td:first-child,th:first-child{text-align:left}
tr:last-child td{border-bottom:0}
tbody tr:hover{background:#281b27}
td a{overflow-wrap:anywhere}
.mobile-rows{display:none}
.matches{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(240px,100%),1fr));gap:12px}
.match-link{display:block;padding:14px 16px;color:var(--text);overflow-wrap:anywhere}
.match-link:hover{border-color:var(--rose);text-decoration:none}
.match-link b{color:var(--rose);display:block;margin:2px 0}
.empty{color:var(--muted);padding:12px 0}
.note{color:var(--muted);font-size:13px;margin-top:12px}
@media(max-width:740px){
 .wrap{width:calc(100% - 28px)}
 .hero{min-height:126px;padding:25px 0 17px}
 .hero:after{right:-45px;top:-91px;width:195px;height:195px}
 .nav{display:grid;grid-template-columns:repeat(3,1fr);gap:0}
 .nav a{text-align:center;padding:10px 4px}
 main{padding-top:19px}
 .leaderboards,.matches{grid-template-columns:1fr}
 .cards{grid-template-columns:repeat(2,minmax(0,1fr));gap:8px}
 .card{padding:11px}
 .toolbar>label{flex:1 1 135px;min-width:0}
 .table-wrap{display:none}
 .mobile-rows{display:grid;gap:10px}
 .data-card{padding:12px}
 .data-card>a{display:block;font-weight:700;min-height:34px;overflow-wrap:anywhere}
 .data-card dl{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:9px 6px;margin:2px 0 0}
 .data-card dt{color:var(--muted);font-size:12px}
 .data-card dd{margin:0;overflow-wrap:anywhere}
}
</style>
<header>
  <div class="wrap">
    <div class="hero"><h1>血月积极度考核</h1><p id="snapshot"></p></div>
    <nav class="nav" aria-label="战绩导航">
      <a href="#overview">总览</a><a href="#matches">比赛</a><a href="#players">玩家</a>
    </nav>
  </div>
</header>
<main class="wrap" id="content" tabindex="-1"></main>
<noscript>请使用支持 JavaScript 的浏览器打开战绩网页。</noscript>
<script type="application/json" id="activity-data"><!-- ACTIVITY_DATA --></script>
<script>
'use strict';
const data = JSON.parse(document.getElementById('activity-data').textContent);
const root = document.getElementById('content');
const number = new Intl.NumberFormat('zh-CN', {maximumFractionDigits: 2});
const fmt = value => typeof value === 'number' ? number.format(value) : value ?? '—';
const metricColumns = [...data.metrics, ...data.breakdown];
const labels = Object.fromEntries(metricColumns);
const modes = {mean: '平均', max: '最高', min: '最低'};
const filters = new Map();
let mode = data.mode;
let drop = data.drop;
let season = '';
const matches = new Map(data.matches.map(match => [match.id, match]));
const players = new Map(Object.entries(data.players).map(([id, info]) =>
  [id, {...info, id, name: info.name || id, battles: []}]));
for (const match of matches.values()) {
  for (const row of match.rows) players.get(row.id).battles.push({match, row});
}
const snapshotText = data.updated
  ? '考核名单更新于 ' + new Intl.DateTimeFormat('zh-CN', {
      dateStyle: 'medium', timeStyle: 'short'
    }).format(new Date(data.updated))
  : '本阴司战绩';
document.getElementById('snapshot').textContent = data.includeFormerMembers
  ? snapshotText + ' · 包含当前不在阴司的玩家'
  : snapshotText;

function add(parent, tag, text, className) {
  const node = document.createElement(tag);
  if (text != null) node.textContent = text;
  if (className) node.className = className;
  parent.append(node);
  return node;
}
function link(parent, label, type, id, className) {
  const node = add(parent, 'a', label, className);
  node.href = '#' + type + (id == null ? '' : '/' + encodeURIComponent(id));
  return node;
}
function badge(parent, rating) {
  const className = rating === '合格' ? 'rating pass' : rating === '不合格' ? 'rating fail' : 'rating';
  add(parent, 'span', rating, className);
}
function heading(title, subtitle, back) {
  const head = add(root, 'section', null, 'heading');
  if (back) link(head, '‹ ' + back[0], back[1], null, 'back');
  add(head, 'h2', title);
  if (subtitle) add(head, 'p', subtitle, 'sub');
  return head;
}
function cards(parent, entries) {
  const list = add(parent, 'div', null, 'cards');
  for (const [name, value, note] of entries) {
    const card = add(list, 'div', null, 'card');
    add(card, 'span', name, 'mini');
    add(card, 'b', fmt(value));
    if (note) add(card, 'small', note, 'mini');
  }
}
function stats(rows, key) {
  const values = rows.map(row => row[key]).filter(value => value != null);
  if (!values.length) return {total: null, mean: null, max: null, min: null, count: 0, used: 0};
  values.sort((a, b) => a - b);
  const sample = values.slice(drop);
  const sum = numbers => numbers.reduce((total, value) => total + value, 0);
  return {
    total: sum(values), mean: sample.length ? sum(sample) / sample.length : null,
    max: values.at(-1), min: values[0], count: values.length, used: sample.length
  };
}
function matchTitle(match) {
  const name = match.name || '战场';
  if (match.week > 0) return '第 ' + match.week + ' 周 · ' + name;
  if (match.round > 0) return name + ' · 场次 ' + match.round;
  return name + ' · ' + match.id;
}
const matchSeason = match => match.season == null ? '赛季未标注' : 'S' + match.season;
const scopedMatches = () => [...matches.values()].filter(match => !season || String(match.season) === season);
const scopedBattles = player => player.battles.filter(({match}) => !season || String(match.season) === season);
const performance = player => {
  const rows = scopedBattles(player).map(battle => battle.row);
  return {player, count: rows.length, metrics: Object.fromEntries(
    data.metrics.map(([key]) => [key, stats(rows, key)]))};
};
function select(parent, label, options, value, changed) {
  const caption = add(parent, 'label', label);
  const input = add(caption, 'select');
  for (const [key, text] of options) add(input, 'option', text).value = key;
  input.value = value;
  input.addEventListener('change', () => changed(input.value));
  return input;
}
function seasonControl(parent, changed) {
  const seasons = [...new Set(data.matches.map(match => match.season).filter(value => value != null))];
  const toolbar = add(parent, 'div', null, 'toolbar');
  if (seasons.length) select(toolbar, '赛季', [['', '全部赛季'], ...seasons.map(id => [id, 'S' + id])],
    season, value => { season = value; changed(); });
  return toolbar;
}
function metricCell(parent, row, key) {
  const value = add(parent, 'span', fmt(row[key]));
  if (data.hints[key]) value.title = data.hints[key];
}
function affiliationCell(parent, row) {
  const value = add(parent, 'span', row.legionName || '阴司未知');
  const matches = row.affiliationEvidence?.guardMatches;
  if (row.affiliationSource) value.title = matches
    ? row.affiliationSource + ' · ' + matches + ' 次重合（±5 秒）' : row.affiliationSource;
}
function records(parent, columns, rows, emptyMessage) {
  if (!rows.length) { add(parent, 'p', emptyMessage, 'empty'); return; }
  const frame = add(parent, 'div', null, 'table-wrap');
  const table = add(frame, 'table');
  const header = add(add(table, 'thead'), 'tr');
  for (const [name] of columns) add(header, 'th', name).scope = 'col';
  const body = add(table, 'tbody');
  const mobile = add(parent, 'div', null, 'mobile-rows');
  for (const row of rows) {
    const tr = add(body, 'tr');
    for (const [, draw] of columns) draw(add(tr, 'td'), row);
    const card = add(mobile, 'article', null, 'card data-card');
    columns[0][1](card, row);
    const properties = add(card, 'dl');
    for (const [name, draw] of columns.slice(1)) {
      const group = add(properties, 'div');
      add(group, 'dt', name);
      draw(add(group, 'dd'), row);
    }
  }
}
function chart(parent, title, entries, visible = entries.length) {
  const panel = add(parent, 'section', null, 'panel');
  add(panel, 'h3', title);
  if (!entries.length) { add(panel, 'p', '暂无数据', 'empty'); return; }
  const max = Math.max(1, ...entries.map(entry => entry.value ?? 0));
  drawBars(panel, entries.slice(0, visible));
  if (entries.length > visible) {
    const more = add(panel, 'details', null, 'more-ranks');
    add(more, 'summary', '展开其余 ' + (entries.length - visible) + ' 位玩家');
    drawBars(more, entries.slice(visible));
  }
  function drawBars(container, items) {
    const bars = add(container, 'div', null, 'bars');
    for (const entry of items) {
      const row = add(bars, 'div', null, 'bar-row');
      link(row, entry.label, entry.type, entry.id);
      const track = add(row, 'div', null, 'bar-track');
      track.setAttribute('aria-hidden', 'true');
      add(track, 'span', null, 'bar-fill').style.width = Math.max(0, (entry.value ?? 0) / max * 100) + '%';
      add(row, 'span', fmt(entry.value), 'number');
    }
  }
}
function matchList(parent, list) {
  if (!list.length) { add(parent, 'p', '暂无比赛', 'empty'); return; }
  const grid = add(parent, 'div', null, 'matches');
  for (const match of list) {
    const anchor = link(grid, null, 'match', match.id, 'match-link');
    add(anchor, 'span', matchSeason(match), 'mini');
    add(anchor, 'b', matchTitle(match));
    add(anchor, 'span', match.rows.length + ' 人有战绩 · 总积分 ' + fmt(stats(match.rows, 'score').total), 'mini');
  }
}
function overview() {
  heading('战绩总览');
  let rankingMode = 'total';
  const output = document.createElement('div');
  seasonControl(root, paint);
  root.append(output);
  paint();
  function paint() {
    output.replaceChildren();
    const list = scopedMatches();
    const rows = list.flatMap(match => match.rows);
    const active = [...players.values()]
      .map(player => ({player, battles: scopedBattles(player)}))
      .filter(entry => entry.battles.length);
    const eligible = active.filter(({player}) => player.rating === '合格').length;
    const ineligible = active.filter(({player}) => player.rating === '不合格').length;
    cards(output, [
      ['收录比赛', list.length], ['有战绩玩家', active.length, '当前在籍 ' + data.members + ' 人'],
      ['全勤玩家', active.filter(({battles}) => new Set(battles.map(b => b.match.id)).size === list.length).length],
      ['总积分', stats(rows, 'score').total], ['合格玩家', eligible],
      ['不合格 / 待定', ineligible + ' / ' + (active.length - eligible - ineligible)]
    ]);
    cards(output, data.metrics.filter(([key]) => key !== 'score').map(([key, label]) => {
      const stat = stats(rows, key);
      return ['总' + label, stat.total, stat.count + ' 条有效战绩'];
    }));
    add(output, 'h2', '玩家排行榜');
    const controls = add(output, 'div', null, 'toolbar rank-controls');
    select(controls, '排名口径', [['total', '累计'], ['mean', '场均']], rankingMode, value => {
      rankingMode = value;
      paintRanks();
    });
    const note = add(output, 'p', null, 'sub ranking-note');
    const leaderboards = add(output, 'div', null, 'leaderboards');
    paintRanks();
    const matchChart = add(output, 'div', null, 'match-chart');
    chart(matchChart, '单场总积分', [...list].reverse().map(match => ({
      label: matchTitle(match), type: 'match', id: match.id, value: stats(match.rows, 'score').total
    })));
    add(add(output, 'div', null, 'heading'), 'h2', '最近比赛');
    matchList(output, list.slice(0, 4));

    function paintRanks() {
      const average = rankingMode === 'mean';
      note.hidden = !average;
      note.textContent = average ? '各指标分别剔除最低 ' + drop + ' 个有效场次后计算场均。' : '';
      leaderboards.replaceChildren();
      const prefix = average ? '场均' : '总';
      for (const [key, title] of [['score', '积分'], ['killRoleNum', '击杀'], ['killGuardNum', '刨地']]) {
        const ranked = active.map(({player, battles}) => ({
          label: player.name, id: player.id, type: 'player',
          value: stats(battles.map(battle => battle.row), key)[rankingMode]
        })).filter(entry => entry.value != null).sort((a, b) => b.value - a.value);
        chart(leaderboards, prefix + title + '榜', ranked, 10);
      }
    }
  }
}
function games() {
  heading('比赛列表');
  const output = document.createElement('div');
  seasonControl(root, paint);
  root.append(output);
  paint();
  function paint() { output.replaceChildren(); matchList(output, scopedMatches()); }
}
function searchControls(toolbar, page, items, recalc) {
  if (!filters.has(page)) filters.set(page, {query: '', rating: '', sort: 'score'});
  const state = filters.get(page);
  const label = add(toolbar, 'label', '搜索玩家');
  const search = add(label, 'input');
  search.type = 'search';
  search.placeholder = '玩家名或 ID';
  search.value = state.query;
  search.addEventListener('input', () => { state.query = search.value; recalc(); });
  select(toolbar, '考核', [['', '全部状态'], ...['合格', '不合格', '待定'].map(x => [x, x])],
    state.rating, value => { state.rating = value; recalc(); });
  select(toolbar, '排序（从高到低）', items, state.sort, value => { state.sort = value; recalc(); });
  return state;
}
function filtered(entries, state) {
  const query = state.query.trim().toLocaleLowerCase();
  return entries.filter(({player}) =>
    (!state.rating || player.rating === state.rating) &&
    (player.name.toLocaleLowerCase().includes(query) || player.id.includes(query)));
}
function desc(a, b) {
  if (a == null) return b == null ? 0 : 1;
  return b == null ? -1 : b - a;
}
const playerColumn = ['玩家', (parent, entry) => link(parent, entry.player.name, 'player', entry.player.id)];
const ratingColumn = ['考核', (parent, entry) => badge(parent, entry.player.rating)];
function people() {
  heading('玩家考核');
  const toolbar = seasonControl(root, paint);
  const state = searchControls(toolbar, 'players', [...data.metrics, ['count', '战绩场次']],
    paint);
  const summary = add(root, 'div', null, 'toolbar');
  const modeSelect = select(summary, '指标口径', Object.entries(modes), mode, value => {
    mode = value; exclude.disabled = mode !== 'mean'; paint();
  });
  const label = add(summary, 'label', '剔除最低场次');
  const exclude = add(label, 'input');
  exclude.type = 'number'; exclude.min = '0'; exclude.max = '2147483647'; exclude.step = '1';
  exclude.value = drop; exclude.disabled = modeSelect.value !== 'mean';
  exclude.addEventListener('change', () => {
    drop = Math.max(0, Math.min(2147483647, Math.trunc(exclude.valueAsNumber || 0)));
    exclude.value = drop;
    paint();
  });
  const output = add(root, 'div');
  paint();
  function paint() {
    output.replaceChildren();
    const entries = filtered([...players.values()].map(performance).filter(entry => entry.count), state);
    const sortValue = entry => state.sort === 'count' ? entry.count : entry.metrics[state.sort][mode];
    entries.sort((a, b) => desc(sortValue(a), sortValue(b)));
    records(output, [playerColumn, ratingColumn,
      ['战力', (node, entry) => add(node, 'span', entry.player.power)],
      ['战绩场次', (node, entry) => add(node, 'span', entry.count)],
      ...data.metrics.map(([key, title]) => [title, (node, entry) => {
        const stat = entry.metrics[key];
        const value = add(node, 'span', fmt(stat[mode]));
        value.title = (mode === 'mean' ? stat.used : stat.count) + ' 条计入统计';
      }])
    ], entries, '没有符合条件的玩家');
    if (mode === 'mean') add(output, 'p', '每项平均值分别剔除最低的有效场次，缺失值显示为 —。', 'note');
  }
}
function game(match) {
  heading(matchTitle(match), matchSeason(match) + ' · 战场 ID ' + match.id, ['比赛列表', 'matches']);
  cards(root, [['有战绩玩家', match.rows.length], ...data.metrics.map(([key, label]) => {
    const stat = stats(match.rows, key);
    return ['总' + label, stat.total, stat.count + ' 条有效战绩'];
  })]);
  const toolbar = add(root, 'div', null, 'toolbar');
  const state = searchControls(toolbar, 'match/' + match.id, metricColumns, paint);
  const output = add(root, 'div');
  paint();
  function paint() {
    output.replaceChildren();
    const entries = filtered(match.rows.map(row => ({player: players.get(row.id), row})), state);
    entries.sort((a, b) => desc(a.row[state.sort], b.row[state.sort]));
    const matchPlayer = ['玩家', (node, entry) => link(
      node, entry.row.nameAtBattle || entry.player.name, 'player', entry.player.id)];
    records(output, [matchPlayer, ['本场阴司', (node, entry) => affiliationCell(node, entry.row)],
      ratingColumn, ...metricColumns.map(([key, title]) =>
      [title, (node, entry) => metricCell(node, entry.row, key)])], entries, '本场没有符合条件的玩家战绩');
  }
}
function person(player) {
  const head = heading(player.name, '玩家 ID ' + player.id + ' · 当前战力 ' + player.power, ['玩家列表', 'players']);
  badge(head, player.rating);
  const output = document.createElement('div');
  seasonControl(root, paint);
  root.append(output);
  paint();
  function paint() {
    output.replaceChildren();
    const battles = scopedBattles(player);
    const rows = battles.map(item => item.row);
    cards(output, [['战绩场次', battles.length], ...data.metrics.map(([key, label]) =>
      ['总' + label, stats(rows, key).total])]);
    const overview = add(output, 'section', null, 'heading');
    add(overview, 'h2', '玩家汇总');
    add(overview, 'p', '平均值每项剔除最低 ' + drop + ' 个有效场次。', 'sub');
    records(output, [['指标', (node, row) => add(node, 'strong', labels[row.key])],
      ...[['total', '合计'], ['mean', '平均'], ['max', '最高'], ['min', '最低'], ['count', '有效场次']]
        .map(([key, title]) => [title, (node, row) => add(node, 'span', fmt(row[key]))])
    ], battles.length ? metricColumns.map(([key]) => ({key, ...stats(rows, key)})) : [], '本赛季暂无战绩');
    const section = add(output, 'section', null, 'heading');
    section.style.marginTop = '22px';
    add(section, 'h2', '每场战绩');
    records(output, [['战场', (node, item) => link(node, matchTitle(item.match), 'match', item.match.id)],
      ['赛季', (node, item) => add(node, 'span', matchSeason(item.match))],
      ['本场阴司', (node, item) => affiliationCell(node, item.row)],
      ['当时名字', (node, item) => add(node, 'span', fmt(item.row.nameAtBattle))],
      ...metricColumns.map(([key, title]) => [title, (node, item) => metricCell(node, item.row, key)])
    ], battles, '本赛季暂无战绩');
  }
}
function render(focus) {
  const [page, encodedId] = location.hash.slice(1).split('/');
  let id;
  try { id = decodeURIComponent(encodedId ?? ''); } catch { id = ''; }
  const active = page === 'match' ? 'matches' : page === 'player' ? 'players' : page || 'overview';
  for (const node of document.querySelectorAll('nav a')) {
    if (node.getAttribute('href') === '#' + active) node.setAttribute('aria-current', 'page');
    else node.removeAttribute('aria-current');
  }
  root.replaceChildren();
  if (page === 'matches') games();
  else if (page === 'players') people();
  else if (page === 'match' && matches.has(id)) game(matches.get(id));
  else if (page === 'player' && players.has(id)) person(players.get(id));
  else if (!page || page === 'overview') overview();
  else heading('找不到这条战绩', '该记录未包含在这份导出中。', ['返回总览', 'overview']);
  if (focus) {
    root.focus({preventScroll: true});
    window.scrollTo(0, 0);
  }
}
window.addEventListener('hashchange', () => render(true));
render(false);
</script>
</html>
"""
