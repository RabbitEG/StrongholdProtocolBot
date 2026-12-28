"""Display the three plans from a single pre-purchase wallet and row."""
from .probability import display_probability


def _chance(p):
    return "—" if p is None else display_probability(p)


def _blocked(m):
    return m.get("reason") or f"还差{m['shortfall']}块"


def _timing(plan):
    parts = []
    for r,step in plan.get("level_requirements",{}).items():
        for key,when in (("opening_level","开店时"),("end_level","结束时")):
            if key in step:
                parts.append(f"第{r}轮{when}至少{step[key]}本")
        if "ceiling" in step:
            parts.append(f"第{r}轮至多{step['ceiling']}本")
    return "，".join(parts)+"。" if parts else "升本可选。"


def _intro(plan,d):
    text = (f"第{plan['round_no']}轮有{plan['budget']}块，升一级要{d['upgrade_price']}块，"
            f"买{d['buy']}碰精要{d['price']}块。"+_timing(plan))
    if plan["round_no"]+1==plan["deadline"]:
        text += f"下轮到账{plan['credits'][str(plan['deadline'])]}块。"
    if not plan["allow_freeze"]:
        text += "全程不锁店。"
    if any(step.get("opening_level",0)>plan["level"] for step in plan.get("level_requirements",{}).values()):
        text += "提前凑齐也要按时升本。"
    return text+f"达成率算到第{plan['deadline']}轮末，含领奖后继续买。"


def _pool(rows):
    return "、".join(str(row["tier"])+"阶" for row in rows) or "无库存"


def _action(b):
    if b["next"]=="锁店" and (buy:=b.get("opening",{}).get("next_buy")):
        return "锁店，下轮买"+"和".join(buy)
    return b["next"]


def note(plan,labels):
    d = plan["merge_decision"]
    text = "三条走法从同一排开始。"+_intro(plan,d)+"结论是"+d["best"]+"。"
    for key,label in labels:
        b = d[key]
        if b["probability"] is None:
            text += label+_blocked(b)+"。"
            continue
        text += f"{label}的达成率为{_chance(b['probability'])}。"
        if key=="direct":
            text += "下一步"+_action(b)+"。"
            continue
        pool = d["tiers" if key=="merge" else "upgraded_tiers"]
        text += f"碰完剩{b['left']}块，奖励池{_pool(pool)}，见目标{_chance(b['offer_hit'])}。"
        if b["after_miss"] is not None:
            text += f"没见目标时继续找的达成率为{_chance(b['after_miss'])}。"
        if pool:
            text += "按顺序选。"+"。".join(f"领{row['choice']}，{_action(row)}，达成率{_chance(row['probability'])}"
                                         for row in b["choices"])+"。"
    if no := d.get("no_lock"):
        text += "禁锁时"+"，".join(label+_chance(no[key]) for key,label in labels)+"，结论是"+no["best"]+"。"
    return text+d["scope"]


def tables(plan,labels):
    d = plan["merge_decision"]
    no = d.get("no_lock")
    headers = ["走法","碰后余额","奖励见目标","可锁" if no else "达成率"]
    if no:
        headers.append("禁锁")
    rows,choices = [],[]
    for key,label in labels:
        b = d[key]
        if key=="direct":
            left = "—"
        elif b["feasible"]:
            left = f"{b['left']}块"
            for pick in b["choices"]:
                choices.append([label,pick["choice"],_chance(pick["selected"]),_action(pick),_chance(pick["probability"])])
        else:
            left = _blocked(b)
        row = [label,left,_chance(b.get("offer_hit")),_chance(b["probability"])]
        if no:
            row.append(_chance(no[key]))
        rows.append(row)
    note = _intro(plan,d)
    note += ("直接找先"+_action(d["direct"])+"。" if d["direct"]["probability"] else "直接找无法按时补齐。")
    if no and no["best"]!=d["best"]:
        note += "禁锁时改为"+no["best"]+"。"
    if d["merge"]["feasible"]:
        note += f"{d['level']}本先碰的余额还没扣升本费。"
    yield "碰精和升本怎么排 · "+d["best"],headers,rows,note
    for i in range(0,len(choices),6):
        detail = "每条走法从上往下选能领的第一人。选到率含优先顺序，达成率从领完这位开始算。"+d["scope"]
        yield ("奖励亮出后怎么选" if not i else "接上表继续选"),["走法","先领","选到率","下一步","达成率"],choices[i:i+6],detail
