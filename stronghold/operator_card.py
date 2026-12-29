"""Phone-size operator sheets, using the same fields in text, archived reports and PNG/PDF."""
from html import escape
import math
import unicodedata

from .operator_profile import STAT_NAMES
from .report_html import _operator_mark


def training(x):
    parts = [f"精{x['elite']} {x['level']}级"]
    if x["kind"] != "mode":
        parts += [f"{x['potential']}潜" if x["potential_steps"] else "无潜能档", f"信赖{x['trust']}%"]
    m = x["module"]
    parts.append(f"{m['code']} {m['level']}级" if m else "无模组")
    return " · ".join(parts)


def pool_line(x):
    pool = x["stronghold"]
    info = f"卫戍 {pool['version']}　{pool['kind']}"
    if pool.get("tier"):
        info += f" {pool['tier']}阶"
    if pool.get("tiers"):
        info += " " + "/".join(map(str, pool["tiers"])) + "阶"
    if pool.get("covenants"):
        info += " · " + "、".join(pool["covenants"])
    if pool["kind"] == "非常驻" and x["variants"]:
        info += "（当前形态）"
    return info


def _stats(x):
    for key, value in x["stats"]["total"].items():
        if key == "attackSpeed" and value == 100:
            continue
        unit = "秒" if key in ("baseAttackTime", "respawnTime") else ""
        yield STAT_NAMES[key], str(value) + unit


def _bonuses(values):
    return "、".join(f"{STAT_NAMES[k]}{v:+g}" for k, v in values.items() if v)


def _skill_meta(s):
    parts = [s["rank_label"], s["recovery"], s["trigger"]]
    if "initial" in s:
        parts.append(f"初始{s['initial']} / 消耗{s['cost']}")
    if s.get("duration"):
        parts.append(f"{s['duration']}秒")
    if s.get("ammo"):
        parts.append("弹药")
    return " · ".join(filter(None, parts))


def _entries(x):
    yield "trait", "特性", "", x["trait"]
    for t in x["talents"]:
        yield "talent", t["title"], "", t["text"]
    if not x["talents"]:
        yield "talent", "天赋", "", "当前档位无可见天赋"
    for s in x["skills"]:
        body = s.get("locked") or s["text"]
        if note := s.get("correction"):
            body += "\n边界说明　" + note["clarification"]
        yield "skill", f"{s['slot']}　{s['name']}", "" if "locked" in s else _skill_meta(s), body
    if not x["skills"]:
        yield "skill", "技能", "", "该角色没有主动或被动技能"
    m = x["module"]
    if m:
        head = f"{m['code']}　{m['name']} · {m['level']}级"
        changes = [f"{'召唤物 · ' if e['token'] else ''}{e['title']}　{e['text']}" for e in m["effects"]]
        for actor in m["summons"]:
            label = (f"{actor['skill']}技能 · " if actor["skill"] else "") + actor["name"]
            changes.append(label + "　" + _bonuses(actor["bonus"]))
        label = "额外效果仅限" + m["scope"] if m["scope"] else "同名天赋以此处为准"
        yield "change", head, _bonuses(m["stats"]) + " · " + label, "\n".join(changes)
    if x["potential_steps"]:
        yield "detail", "潜能", "", "　".join(f"{i}潜 {t}" for i, t in enumerate(x["potential_steps"], 2))
    if x["options"]:
        lines = [f"{v['code']}　{v['name']}"+(" · "+v["scope"] if v["scope"] else "") for v in x["options"]]
        yield "detail", "可选模组", "", "\n".join(lines)
    elif x["kind"] != "mode":
        yield "detail", "模组", "", "当前形态暂无可升级模组"
    if x["variants"]:
        yield "detail", "其他形态", "", "、".join(x["variants"])


def _subtitle(x):
    return f"{x['profession']} · {x['branch']}　{x['position']}"


def _scope(x):
    if x["kind"] == "mode":
        return "模式专属资料值，实际练度和可用效果按玩法确定"
    notes = ["局外面板，不计天赋与技能", f"基础攻击{x['stats']['base']['atk']}"]
    for k, title in (("trust", "信赖"), ("potential", "潜能")):
        if value := _bonuses(x["stats"][k]):
            notes.append(title + value)
    return " · ".join(notes)


def _alias_line(x):
    return " · ".join(v for v in dict.fromkeys([x["en"], *x["aliases"]]) if v.casefold() != x["name"].casefold())


def plain(x, *, citations=True):
    head = f"{x['name']}　{x['stars']}星{_subtitle(x)}"
    lines = [head, _alias_line(x), training(x), pool_line(x)]
    lines.append("　".join(k + " " + v for k, v in _stats(x)))
    lines.append(_scope(x))
    for _, title, meta, body in _entries(x):
        lines.append("　".join(filter(None, (title, meta, body))))
    if citations:
        lines.append(x["source"] + " · PRTS 干员一览")
    return "\n".join(filter(None, lines))


def _range(x):
    grids = x.get("range", [])
    if not grids:
        return ""
    active = {tuple(pair) for pair in grids}
    ys, xs = zip(*active, (0, 0))
    w, h = max(xs) - min(xs) + 1, max(ys) - min(ys) + 1
    if w > 11 or h > 11:
        return ""
    size = min(25, 142 // w, 112 // h)
    cells = []
    for r in range(min(ys), max(ys)+1):
        for c in range(min(xs), max(xs)+1):
            state = "own" if (r,c) == (0,0) else "yes" if (r,c) in active else ""
            cells.append(f'<i class="{state}">{"▸" if state=="own" else ""}</i>')
    return (f'<aside><div style="grid-template-columns:repeat({w},{size}px);grid-auto-rows:{size}px">'
            + "".join(cells) + "</div>基础范围</aside>")


def _lines(s, width=23):
    return sum(max(1, math.ceil(sum(1 if unicodedata.east_asian_width(c) in "FWA" else .58
                                    for c in line) / width)) for line in s.splitlines())


def _main(x):
    stats = "".join(f'<div><span>{escape(k)}</span><b>{escape(v)}</b></div>' for k, v in _stats(x))
    style = "stats nine" if x["stats"]["total"]["attackSpeed"] != 100 else "stats"
    return (f'<div class="build">{escape(training(x))}</div><div class="{style}">{stats}</div>'
            f'<p class="fine">{escape(_scope(x))}</p><div class="pool">{escape(pool_line(x))}</div>')


def _heading(x, index):
    if index:
        return f'<header class="small"><b>{escape(x["name"])}</b>　{escape(training(x))}</header>'
    prefix = "模式角色" if x["kind"] == "mode" else "国服干员"
    mark = _operator_mark(x["name"], x.get("id"), profession=x.get("profession"))
    return (f'<header><div class="identity"><div class="stars">{"★" * x["stars"]}'
            f'<span>{prefix}</span></div><div class="identity-name">{mark}<div><h1>{escape(x["name"])}</h1>'
            f'<div class="job">{escape(_subtitle(x))}</div></div></div></div>{_range(x)}'
            f'<div class="alias">{escape(_alias_line(x))}</div></header>')


def pages(x, lead, footer, *, citations, compact=False):
    """Paginate whole entries. The browser checks the actual page height as a second guard."""
    header = _main(x)
    if lead:
        header += f'<p class="lead">{escape(lead)}</p>'
    batches = [[header]]
    used = 630 + 38 * _lines(lead)
    budget = (2060 if compact else 2680) - 28 * _lines(footer, 26)
    last = ""
    entries = list(_entries(x))
    for index, (kind, label, meta, text) in enumerate(entries):
        title = {"trait":"特性与天赋" if not x["module"] else "基础特性与天赋", "skill":"技能",
                 "change":"装备后变化", "detail":"培养资料"}.get(kind)
        section = f'<h2>{title}</h2>' if title and kind != last else ""
        height = 64 + 36 * _lines(text) + 31 * _lines(meta, 25) + (56 if section else 0)
        # Keep cultivation details together instead of stranding one short item on a new page.
        tail = sum(64 + 36 * _lines(body) for _, _, _, body in entries[index+1:]) if kind == "detail" and section else 0
        if used + height + tail > budget and (len(batches[-1]) > 1 or used > 1000):
            batches.append([])
            used = 110
        content = f'<h3>{escape(label)}</h3>' if label != title else ""
        if meta:
            content += f'<div class="meta">{escape(meta)}</div>'
        if kind == "detail" and label == "潜能":
            content += '<p class="steps">' + "".join(f"<span>{escape(v)}</span>" for v in text.split("　")) + "</p>"
        else:
            content += f'<p>{escape(text)}</p>'
        batches[-1].append(section + f'<section class="{kind}">{content}</section>')
        last = kind
        used += height
    documents = []
    for i, batch in enumerate(batches):
        source = (escape(x["source"]) + " · PRTS 干员一览") if citations else "明日方舟 · 国服"
        end = f'<footer><div>{source}　{i+1} / {len(batches)}</div>{escape(footer)}</footer>'
        documents.append('<!doctype html><html lang="zh-CN"><head><meta charset="utf-8"><style>' + _STYLE
                         + "</style></head><body>" + _heading(x,i) + "<main>" + "".join(batch)
                         + "</main>" + end + "</body></html>")
    return documents


_STYLE = """
*{box-sizing:border-box;margin:0}
body{width:650px;font:24px/1.47 'Noto Sans CJK SC',sans-serif;color:#192e3b;background:white;
     overflow-wrap:anywhere;font-variant-numeric:tabular-nums}
header{display:grid;grid-template-columns:1fr auto;gap:10px;background:#102a3b;color:white;
       padding:23px 28px 19px;border-top:7px solid #f6b748}
.stars{color:#ffc862;font-size:24px;letter-spacing:2px}
.stars span{font-size:20px;color:#bfd9e1;margin-left:15px;letter-spacing:1px}
h1{font-size:49px;line-height:1.33;margin:2px 0 5px}
.identity-name{display:flex;align-items:center;gap:12px}
.identity-name > div{min-width:0}
.identity-name .operator-job{width:54px;height:54px;background:#312755;border-radius:4px;flex:none}
.identity-name .operator-mark{width:68px;height:68px;object-fit:cover;border-radius:4px;flex:none}
.job{color:#a4ebda;font-size:25px;font-weight:600}
.alias{grid-column:1/-1;font-size:21px;color:#dcf0f5}
.small{display:block;font-size:21px;padding:18px 24px}
.small b{font-size:26px}
aside{align-self:center;text-align:center;font-size:18px;color:#c7e1e4}
aside div{display:grid;justify-content:center;margin-bottom:4px}
i{margin:1.3px;background:#254355;display:flex;align-items:center;justify-content:center}
.yes{background:#6ad4c0}.own{background:#ffbd52;color:#163a4c;font:17px sans-serif}
main{padding:0 27px 18px}
.build{background:#edf2f4;margin:0 -27px;padding:12px 27px;font-weight:600;font-size:23px}
.stats{display:grid;grid-template-columns:repeat(4,1fr);row-gap:10px;padding:18px 0 10px}
.stats div{text-align:center;border-left:2px solid #e4edef}
.stats:not(.nine) div:nth-child(4n+1),.nine div:nth-child(3n+1){border:none}
.nine{grid-template-columns:repeat(3,1fr)}
.stats span{font-size:21px;display:block;color:#526972}
.stats b{font-size:31px;line-height:1.28}
.fine,footer{font-size:20px;color:#49606b}
.pool{background:#e4f5f1;color:#07584e;margin:14px 0 0;padding:9px 15px;font-size:22px;font-weight:600}
.lead{margin-top:16px;font-weight:500}
h2{font-size:23px;color:#09695d;letter-spacing:2px;margin:22px 0 2px;border-bottom:3px solid #19766c;padding-bottom:6px}
section{padding:12px 0 14px;border-bottom:1px solid #d4e1e4}
h3{font-size:26px;margin-bottom:3px;line-height:1.4}
p,footer{white-space:pre-line}
.meta{font-size:21px;color:#166359;font-weight:500;margin:2px 0 5px}
.skill h3{color:#0d4256}.detail h3{font-size:23px}.detail p{font-size:22px}
footer{border-top:3px solid #dce8eb;padding:13px 27px 18px;background:#f5f8f9;font-size:18px}
footer div{font-weight:600;font-size:19px}
.steps span{display:inline-block;margin-right:16px}.alias:empty{display:none}
p{text-wrap:pretty}
"""
