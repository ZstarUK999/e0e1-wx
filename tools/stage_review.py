"""读自动推关的复盘记录。只读文件，不连游戏。

python tools/stage_review.py            最近一局的时间线
python tools/stage_review.py <文件>     指定一局
python tools/stage_review.py --all      全部对局汇总（按规则版本）
"""
from __future__ import annotations

import json
import sys
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
BOOKS = {111300: "遣将阵", 111700: "黄天令", 111200: "风煞阵", 110600: "青女", 111400: "霜轮阵", 110200: "断佛手",
         110800: "石敢当", 111800: "九九消寒图", 110400: "风沙琵琶", 110900: "业火幡", 110500: "火焰山"}
book = lambda i: BOOKS.get(int(i), str(i))


def load(path):
    rows = []
    for line in Path(path).read_text(encoding="utf8").splitlines():
        try:
            rows.append(json.loads(line))
        except ValueError:
            continue
    return sorted(rows, key=lambda r: r["seq"])


def outcome(end):
    if not end:
        return "没有结算（记录中断）"
    return {True: "胜利", False: "主动退出" if end.get("quit") else "失败"}.get(end.get("win"), "中途停止")


def stuck(row):
    return "、".join(f"{book(i)}{state}" for i, state in row.get("books") or [])


def describe(r):
    who = f"{r.get('name') or r.get('target') or ''}#{r['n']}" if r.get("n") else r.get("name") or ""
    kind = r["e"]
    if kind == "deck":
        return f"整关精英：{'、'.join(r['elites'] or []) or '未知'}；带书：{'、'.join(book(b[0]) for b in r['books'])}"
    if kind == "spawn":
        return f"出场 {who}（第 {r['wave']} 波，x={r['x']}）"
    if kind == "cast":
        return f"放 {book(r['id'])} x={r.get('x')}，理由：{r['why']}" + (f"，目标 {who} 剩余控制 {r.get('left')} 秒" if r.get("n") else "")
    if kind == "free":
        extra = "，霸体中" if r.get("armor") else "，免疫控制" if r.get("immune") else ""
        return f"断控 {who} x={r['x']}{extra}；当时在：{r.get('step')}；{stuck(r)}"
    if kind == "leak":
        return f"★漏怪 {who} x={r['x']}；当时在：{r.get('step')}；{stuck(r)}"
    if kind == "hurt":
        return f"★掉血 {r['loss']}%，剩 {r['hp']}%（{'、'.join(f'{k} {v}%' for k, v in r.get('from', {}).items()) or '来源未知'}）；最靠前：" + "、".join(f"{n} x={x}" for n, x in r["front"])
    if kind == "dead":
        return f"{r['how']} {who} x={r['x']}（最左到过 {r.get('min')}）"
    if kind == "refused":
        return f"没放成 {book(r.get('id') or 0)}，理由：{r['why']}"
    if kind in ("stop", "broken"):
        return f"★{'停手' if kind == 'stop' else '记录中断'}：{r.get('reason') or r.get('message')}"
    return None


def timeline(path):
    rows = load(path)
    first = lambda kind: next((r for r in rows if r["e"] == kind), None)
    start, end = first("open") or {}, first("end")
    print(f"{path.name}　{start.get('name') or ''}（{start.get('stage')}）规则 {start.get('rules')}　{outcome(end)}")
    if end:
        print(f"用时 {end['t']} 秒，第 {end['wave']}/{end['waves']} 波，剩余血量 {end['hp']}%，放书："
              + "、".join(f"{book(k)}×{v}" for k, v in end["casts"].items()))
        if end.get("damage"):
            total = end["damage"].get("总") or 1
            print("伤害：" + "、".join(f"{book(k) if k.isdigit() else k} {v / total:.0%}" for k, v in
                                    sorted(end["damage"].items(), key=lambda kv: -kv[1]) if k != "总" and v))
            print("掉血来源（占最大血量）：" + ("、".join(f"{k} {v}%" for k, v in end.get("taken", {}).items()) or "无"))
        print(f"小鬼：{end['small']}，漏过：{end['smallLeaks']}，撞到主角：{end['smallHits']}，满手作废：{end.get('fullLoss')}")
    if end and end.get("forecast"):
        print("符咒预测命中：" + "、".join(f"第{i}张 {h}/{n}" + (f"（{h / n:.0%}）" if n else "")
                                      for i, (h, n) in enumerate(end["forecast"], 1)) + f"；定时抽牌 {end.get('draws')} 次")
    for r in rows:
        text = describe(r)
        if text:
            print(f"{r['t'] or 0:7.1f}  {text}")


def overview(files):
    groups = defaultdict(list)
    for path in files:
        rows = load(path)
        groups[next((r.get("rules") for r in rows if r["e"] == "open"), "未知")].append((path, rows))
    for rules, games in sorted(groups.items(), key=lambda kv: str(kv[0])):
        ends = [(p, rows, next((r for r in rows if r["e"] == "end"), None)) for p, rows in games]
        results = Counter(outcome(e) for *_, e in ends)
        leaks, frees = Counter(), Counter()
        for _, rows in games:
            leaks.update(r["name"] for r in rows if r["e"] == "leak")
            frees.update(r["name"] for r in rows if r["e"] == "free")
        print(f"规则 {rules}：{len(games)} 局，" + "，".join(f"{k} {v}" for k, v in results.items()))
        print("  漏怪最多：" + ("、".join(f"{k}×{v}" for k, v in leaks.most_common(6)) or "无"))
        print("  断控最多：" + ("、".join(f"{k}×{v}" for k, v in frees.most_common(6)) or "无"))
        for path, _, end in ends:
            print(f"  {path.name}　{outcome(end)}" + (f"　{end['t']} 秒　第 {end['wave']}/{end['waves']} 波　血量 {end['hp']}%" if end else ""))


def main(args):
    if args and args[0] != "--all":
        return timeline(Path(args[0]))
    from package.plugin_manager.stage_log import folder
    files = sorted(folder().glob("*.jsonl"))
    if not files:
        print(f"还没有记录：{folder()}")
    elif args:
        overview(files)
    else:
        timeline(files[-1])


if __name__ == "__main__":
    main(sys.argv[1:])
