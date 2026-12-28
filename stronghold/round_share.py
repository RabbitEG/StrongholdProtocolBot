"""How many copies can leave the shared pool while a last slot remains attainable?"""
import re

from . import round_spend
from .cancellation import check_cancelled
from .probability import display_probability


def validate(request):
    if (not isinstance(request,dict) or set(request)!={"operator","confidence"}
            or not isinstance(request["operator"],str) or not request["operator"].strip()
            or type(request["confidence"]) not in (int,float) or not 0 < request["confidence"] <= 1):
        raise ValueError("请给一种候选名和要保住的概率，八成填 0.8。")


def capacity(pool, name):
    for row in pool.rows:
        if row["name"]==name and not pool.blocked(row):
            return pool.data["ultimate_shop"]["pool_copies"][str(row["tier"])]
    raise ValueError("请指定本局当前普通商店能出的候选人。")


def limit(name, goal, occupied, cap, base, trial):
    """Other people's purchases change both the useful mass and the denominator.

    Removing an unaffordable candidate can even *increase* the chance of
    finishing. Keep every passing interval and do not assume a prefix.
    """
    if occupied > cap:
        raise ValueError(f"{name}已占数量超过普通池的{cap}份。")
    points = {}
    ranges = []
    for count in range(occupied,cap+1):
        check_cancelled()
        odds,move = base if count==occupied else trial(count-occupied)
        points[count] = dict(occupied=count,probability=odds,action=move)
        if odds >= goal:
            if ranges and ranges[-1][1]==count-1:
                ranges[-1][1] = count
            else:
                ranges.append([count,count])
    result = dict(operator=name,confidence=goal,capacity=cap,current=points[occupied],
                  ranges=ranges,max_total=None,additional=None)
    if ranges:
        last = ranges[-1][1]
        result.update(max_total=last,at_limit=points[last])
        if ranges[0][0]==occupied:
            result["additional"] = ranges[0][1]-occupied
        if last < cap:
            result["one_more"] = points[last+1]
    else:
        result["best"] = max(points.values(),key=lambda x:x["probability"])
    return result


_ACTOR = r"(?:其他人|别人|其余人|队友们?|其他玩家|另外几家|他们|别家|同池的人)"
_SUM = r"(?:总共|一共|合计|加起来)?"
_NAME = r"[\u4e00-\u9fff·]{1,12}"
_HOW = r"(?:几|多少)[份张]"
_CAN = r"(?:最多)?(?:还|能|可以|再){0,4}(?:拿走?|占用?|买走?)"
_ASK = re.compile(r"(?:那)?"+_ACTOR+_SUM+_CAN+"(?:"+_HOW+"("+_NAME+")?|("+_NAME+")"+_HOW+")")
_KNOWN = re.compile(r"(?:已知|现在)?"+_ACTOR+_SUM+r"(?:已经|已)?(?:拿走?|占用?|买走?)了?"
                    r"([0-9]{1,2}|十[一二三四五六七八九]?|[一二两三四五六七八九])[份张]("+_NAME+")")
_OTHER = re.compile(r"那("+_NAME+r")呢")


def _parse(text,number):
    parts = round_spend._PUNCT.split(text)
    if not all(parts) or len(parts)>3:
        return
    known = {}
    target = who = None
    asked = False
    for part in parts:
        if m := _KNOWN.fullmatch(part):
            if known:
                return
            known[m[2]] = number(m[1])
        elif m := _ASK.fullmatch(part):
            if asked or not ("最多" in part or "还" in part):
                return
            asked = True
            who = m[1] or m[2]
        elif m := round_spend._GOAL.fullmatch(part.removeprefix("如果")):
            if target is not None:
                return
            target = round_spend._rate(m[1])
        else:
            return
    if asked and target is not None and 0 < target <= 1:
        return who,target,known


def follow(question,previous,parse,number):
    if not previous or len(question)>128:
        return
    def clean(line):
        return re.sub(r"\s+","",line).rstrip("，,。？！?!；;")

    raw = question.strip()
    text = clean(raw)
    if not re.search("占|拿|买|成|%|％|呢",text):
        return
    history = list(previous)
    name = goal = None
    known = {}
    mentioned = set()
    complete = False
    while True:
        request = _parse(text,number)
        if not request and "开店" in text and "过" in text:
            parts = round_spend._PUNCT.split(text)
            for size in (3,2):
                if len(parts)>size and (request := _parse("，".join(parts[-size:]),number)):
                    history.append("，".join(parts[:-size]))
                    break
        if request:
            who,target,stock = request
            complete = True
            if who:
                mentioned.add(who)
            if name is None:
                name = who or next(iter(stock),None)
            if goal is None:
                goal = target
            for n,count in stock.items():
                if known.setdefault(n,count)!=count:
                    return
        elif m := _KNOWN.fullmatch(text):
            if raw.endswith(("?","？")) or not complete:
                return
            if known.setdefault(m[2],number(m[1]))!=number(m[1]):
                return
        elif m := round_spend._CHANGE.fullmatch(text):
            if goal is None:
                goal = round_spend._rate(m[1])
        elif m := _OTHER.fullmatch(text):
            mentioned.add(m[1])
            if name is None:
                name = m[1]
        else:
            break
        if not history:
            return
        raw = history.pop().strip()
        text = clean(raw)
    if not complete or not goal or goal>1 or "开店" not in raw:
        return
    # Only consume receipts that reach an observed new shop. A second roll,
    # a changed wallet or an unrelated question cannot be skipped.
    origin = parse(raw,history)
    if not origin.get("接续开店"):
        return
    board = origin["补位范围"]
    legal = {n for n, in board["routes"]}
    if name is None and len(known)==1:
        name, = known
    if name not in legal or not (known.keys()|mentioned)<=legal:
        return
    if known:
        from .match_pool import match_pool
        from .shop_finish import prepare_routes
        pool = match_pool(None,origin["ban_code"],None,board["level"],None)
        if any(count>capacity(pool,n) for n,count in known.items()):
            return
        window,_,info = prepare_routes(pool,owned=list(origin["在场占用"]),targets=board["targets"],
                                       slots=1,offers=board["offers"],taken=known)
        origin["题设总占用"] = known
        origin["补位范围"] = dict(board,routes=info["routes"],requested=board["routes"],
                              taken={n:v for n,v in info["taken"].items() if v})
        origin["接续开店"] = dict(origin["接续开店"],total=window.total)
    return dict(origin,占用门槛=dict(operator=name,confidence=goal))


def matches(context,plan):
    bound = plan.get("occupancy_limit",{})
    return all(bound.get(k)==v for k,v in context.get("占用门槛",{}).items())


def table(plan):
    if not (main := plan.get("occupancy_limit")):
        return
    name = main["operator"]
    held = main["current"]["occupied"]
    threshold = round_spend._percent(main["confidence"])
    title = f"想保{threshold}，其他人合计能占多少{name}"
    note = (f"已占{held}份，普通池共{main['capacity']}份。只改变{name}的占用，已亮出的牌仍能买。"
            "假设此后没人再买卖这张牌。")
    def percent(value):
        text = display_probability(value)
        if value not in (0.,1.) and text==display_probability(main["confidence"]):
            return "低于目标" if value<main["confidence"] else "达到目标"
        return text
    rows = []
    for rule,test in [("可锁" if plan["allow_freeze"] else "禁锁",main),
                      ("禁锁",plan.get("without_freeze",{}).get("occupancy_limit"))]:
        if not test:
            continue
        groups = test["ranges"]
        if not groups:
            best = test["best"]
            rows.append([rule,"达不到","—","—","—"])
            note += f"{rule}时占{best['occupied']}份，最高概率{percent(best['probability'])}。"
            continue
        total = "、".join(f"{a}至{b}" if a!=b else str(a) for a,b in groups)+"份"
        spare = test["additional"]
        further = f"{spare}份" if spare is not None else "当前未达标"
        point = test["at_limit"]
        more = "已占满"
        if extra := test.get("one_more"):
            more = percent(extra["probability"])
        rows.append([rule,total,further,percent(point["probability"]),more])
        note += f"{rule}时占到上限，先{point['action']}。"
        if spare is None:
            note += "买不起的候选变少时，反而更容易刷到买得起的搭档。"
    return title,["条件","达标总占用","还能占","上限时概率","再多1份"],rows,note


def note(plan):
    title,_,rows,detail = table(plan)
    lines = [title+"？"+detail]
    for rule,band,extra,odds,more in rows:
        if band=="达不到":
            lines.append(f"{rule}时达不到。")
        else:
            room = "不能再占" if extra=="0份" else "还能占"+extra if extra.endswith("份") else extra
            edge = "已占满" if more=="已占满" else "多占一份"+more
            lines.append(f"{rule}时合计占{band}达标，{room}，上限时{odds}，{edge}。")
    return "".join(lines)+"后面的行动表按当前占用计算。"
