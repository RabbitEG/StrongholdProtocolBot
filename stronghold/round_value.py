"""Compare two complete purchases using the player's own scores."""
import re
from functools import cache
from math import fsum

from .cancellation import check_cancelled
from .probability import display_probability


SCORES = {
    "type":"array","minItems":2,"maxItems":2,
    "description":"两组不同的双人搭配，按玩家明确给的分值最大化期望。每组填 members 和 points，没买成得零分。仍用 routes 列两组，最多买两人或三人。未给分值时省略。",
    "items":{"type":"object","additionalProperties":False,"required":["members","points"],
             "properties":{"members":{"type":"array","items":{"type":"string"},"minItems":2,"maxItems":2},
                           "points":{"type":"number","minimum":0,"maximum":1000000}}},
}


def prepare(pool, scores, routes, limit):
    if (not isinstance(scores,list) or len(scores)!=2 or not isinstance(routes,list)
            or len(routes)!=2 or limit not in (2,3)):
        raise ValueError("按分值比较请列两组双人搭配，每组各给一个分值，全程最多买两人或三人。")
    result = []
    for entry in scores:
        if (not isinstance(entry,dict) or set(entry)!={"members","points"}
                or not isinstance(entry["members"],list) or len(entry["members"])!=2
                or type(entry["points"]) not in (int,float) or not 0<=entry["points"]<=1000000):
            raise ValueError("每组请给两个不同名字 members 和非负分值 points，最高一百万分。")
        result.append(dict(members=sorted(pool.names(entry["members"])),points=entry["points"]))
    if (len(set().union(*(x["members"] for x in result)))!=4
            or sorted(x["members"] for x in result)!=sorted(sorted(pool.names(group)) for group in routes)
            or not any(x["points"] for x in result)):
        raise ValueError("两组共四人，分值按姓名对应原组合，至少一组大于零分。")
    return sorted(result,key=lambda x:(-x["points"],x["members"]))


def _value(a, b, miss, high, low):
    # A guaranteed completion cannot lose a tie to a fresh draw just
    # because it was split between two equally valued outcomes.
    success = 1. if not miss else min(1.,a+b)
    score = success*high if high==low else min(high,fsum((a*high,b*low)))
    return score,success


def _row(scores, move, odds, opening):
    a,b,miss = odds
    expected,_ = _value(a,b,miss,scores[0]["points"],scores[1]["points"])
    return dict(action=move,probabilities=[a,b],miss=miss,opening=opening,expected=expected)


def settled(scores, held):
    """A depleted route stays in the output even when it has zero probability."""
    a,b = (float(set(r["members"])<=set(held)) for r in scores)
    step = "已买齐" if a+b else "无可行组合"
    return dict(routes=scores,first=[],best=_row(scores,step,(a,b,1-a-b),[]))


def optimize(scores, start, visible, holes, actions, reveal, label):
    """Choose one policy for all outcomes. Never optimize each pair independently."""
    value_a,value_b = (r["points"] for r in scores)
    visited = 0

    def key(item):
        move,(a,b,miss) = item
        value,success = _value(a,b,miss,value_a,value_b)
        return (value,success,move.action=="买齐",
                move.action in ("过轮","收手"),move.action=="锁店",move.action=="买",move.action=="手刷")

    @cache
    def draw(state, keep, fresh):
        columns = [[],[],[]]
        for weight,nxt,row,empty in reveal(state,keep,fresh):
            _,odds = best(nxt,row,empty)
            for column,chance in zip(columns,odds):
                column.append(weight*chance)
        totals = tuple(map(fsum,columns))
        mass = fsum(totals)
        return tuple(x/mass for x in totals)

    def outcomes(state,row,empty):
        for move in actions(state,row,empty,compare=True,defer=True):
            if move.action=="买齐":
                bought = label(state.held|move.buy)
                first = set(scores[0]["members"])<=set(bought)
                odds = (1.,0.,0.) if first else (0.,1.,0.)
            elif move.action=="收手":
                odds = (0.,0.,1.)
            elif move.action in ("手刷","过轮","锁店"):
                odds = draw(move.after,move.visible,move.fresh)
            else:
                _,odds = best(move.after,move.visible,move.empty)
            yield move,odds

    @cache
    def best(state,row,empty):
        nonlocal visited
        visited += 1
        if visited%256==0:
            check_cancelled()
        if visited>150000:
            raise ValueError("分支太多，请限定每轮手刷次数或缩短期限。")
        return max(outcomes(state,row,empty),key=key)

    def describe(item):
        move,odds = item
        opening = []
        while True:
            opening.append("买"+"和".join(label(move.buy)) if move.buy else move.action)
            if move.action not in ("买","升本"):
                break
            move,_ = best(move.after,move.visible,move.empty)
        return _row(scores,opening[0],odds,opening)

    try:
        first = list(outcomes(start,visible,holes))
        return dict(routes=scores,best=describe(max(first,key=key)),first=[describe(x) for x in first])
    finally:
        best.cache_clear()
        draw.cache_clear()


def _fmt(value):
    if 0<value<.0001:
        return "<0.0001"
    return f"{value:.5f}".rstrip("0").rstrip(".")


def _groups(scores):
    return ["和".join(s["members"])+"算"+_fmt(s["points"])+"分" for s in scores]


def tables(plan):
    if not plan.get("route_strategy"):
        return
    for rule,trial in [("可锁" if plan["allow_freeze"] else "禁锁",plan),("禁锁",plan.get("without_freeze",{}))]:
        if not (strategy := trial.get("route_strategy")):
            continue
        scores = strategy["routes"]
        best = strategy["best"]
        first = strategy["first"]
        title = f"{rule} · 按平均得分选首步"
        rows = []
        for option in sorted(first or [best],key=lambda r:r!=best):
            a,b = option["probabilities"]
            rows.append([option["action"],display_probability(a),display_probability(b),
                         display_probability(option["miss"]),_fmt(option["expected"])])
        path = "，再".join(best["opening"]) or best["action"]
        note = (f"截至第{plan['deadline']}轮末，最多买{plan['purchase_limit']}人。"
                + "，".join(_groups(scores))+"，都没成算0分。"
                + ((f"建议{path}。" if best["expected"] else "没有能拿到正分的走法。") if first else path+"。")
                + "每行只固定首步，之后按新牌和余钱重新选。")
        yield title,["首步",*["＋".join(x["members"]) for x in scores],"都没成","平均分"],rows,note


def note(plan):
    text = []
    for title,columns,rows,detail in tables(plan):
        text.append(title+"。"+detail)
        for step,a,b,miss,mean in rows:
            text.append(f"{step}时{columns[1]}成组{a}，{columns[2]}成组{b}，都没成{miss}，平均{mean}分。")
    return "".join(text)+"普通买齐率对照不区分两组分值。"


_SPLIT = re.compile(r"[，,。；;！!？?]+")
_AMOUNT = r"(?:满分|一半|零分|[0-9]{1,6}(?:\.[0-9]{1,4})?分)"
_CLAUSE = re.compile(r"(?:那|如果|假如|要是|我把|把|就|这次|按){0,3}(.{2,24}?)"
                     r"(?:这组|这对|成对)?(?:只|就)?(?:改成|改为|换成|算作|看作|算|计|给|值|按|是)"
                     r"("+_AMOUNT+r")(?:算|计)?(?:呢|怎么样)?")
_ZERO = re.compile(r"(?:两组|两对)?(?:都没成|没成|没买齐|空手|都没买齐|一个都没成|没成组)(?:就|只)?(?:算|计|得|给|是)?[零0]分")
_ASK = re.compile(r"(?:那|这轮|现在|我|该|应该|按|看|比|比较|只看|平均分|平均得分|期望分|期望得分|期望收益|"
                  r"怎么选|怎么走|怎么买|先做什么|先干嘛|先买还是先?刷|买还是刷|哪个划算|哪个更好|怎么选更好|"
                  r"各有几成|各有多大把握|各自几成|哪边更值|高些|更高|谁|分开算|呢){1,8}")
_EQUAL = re.compile(r"(?:那)?(?:两组|两对|两套)(?:都|改成|按|算|一样){0,3}(?:同分|一样值钱|满分|等分|100分)(?:算|呢)?")
_EXTRA = re.compile(r"(?:那)?(?:允许|可以|能)多买[一1][张人名](?:转路|改走另一套)?了?(?:呢)?"
                    r"(?:，(?:重新比较|其他不变|仍然要原来两对中的一整对))?(?:。这轮先做什么)?[。？?]?")


def _parts(text):
    """Separate a complete board from a final, explicit valuation of the pairs."""
    parts = _SPLIT.split(text.rstrip("，,。；;！!？?"))
    while parts and (_ZERO.fullmatch(parts[-1]) or _ASK.fullmatch(parts[-1])):
        parts.pop()
    if parts and _EQUAL.fullmatch(parts[-1]):
        parts.pop()
        return "，".join(parts),"equal"
    changes = []
    while parts and (m := _CLAUSE.fullmatch(parts[-1]) or re.fullmatch(r"(.{2,24}?)("+_AMOUNT+r")",parts[-1])):
        changes.append(m.groups())
        parts.pop()
    if 1<=len(changes)<=2:
        return "，".join(parts),changes


def _apply(routes, previous, change):
    keys = [tuple(r) for r in routes]
    if change=="equal":
        return dict.fromkeys(keys,100)
    result = previous.copy()
    seen = set()
    half = None
    for pair,raw in change:
        key = next((r for r in keys if any(pair==a+sep+b for a,b in (r,r[::-1])
                                            for sep in ("加","和","与","＋","+","配","搭","、",""))),None)
        if key is None or key in seen:
            return
        seen.add(key)
        if raw=="一半":
            if half:
                return
            half = key
        else:
            result[key] = 100 if raw=="满分" else 0 if raw=="零分" else float(raw[:-1])
    if half:
        other, = set(keys)-{half}
        if other not in result:
            return
        result[half] = result[other]/2
    if result.keys()==set(keys) and any(result.values()):
        return result


def follow(question, previous, parse):
    """Retain named points across verified purchases, new rows and an extra slot."""
    if not any(re.search(r"(?:满|同|等|零|[0-9])分|一半|一样值钱",q) for q in [question,*previous[-5:]]):
        return
    changes = []
    receipts = []
    for raw in reversed([*previous[-6:],question]):
        text = re.sub(r"\s+","",raw)
        if part := _parts(text):
            text,valuation = part
            changes.append(valuation)
            if not text:
                continue
        else:
            text = raw
        if _EXTRA.fullmatch(text.strip()):
            receipts.append("允许多买一人转路了。")
            continue
        if "轮" in text and "块" in text:
            break
        if not re.search("买|拿|刷|升",text):
            return
        receipts.append(text)
    else:
        return
    if not changes or all(change=="equal" for change in changes):
        return
    origin = parse(text,())
    routes = origin.get("备选组合")
    if (not routes or len(routes)!=2 or len(set().union(*routes))!=4
            or not origin.get("跨轮组合") or "budget" not in origin
            or {"另给待分","原条件","次轮对照","补钱时点"} & origin.keys()):
        return
    history = [text]
    for line in reversed(receipts):
        new = parse(line,history)
        if new.get("备选组合")!=routes:
            return
        if _EXTRA.fullmatch(line):
            if origin.get("purchase_limit")!=2 or new.get("purchase_limit")!=3:
                return
        elif len(new.get("本轮实况",[]))<=len(origin.get("本轮实况",[])):
            return
        if origin.get("本轮实况",[])!=new.get("本轮实况",[])[:len(origin.get("本轮实况",[]))]:
            return
        history.append(line)
        origin = new
    if origin.get("purchase_limit",2) not in (2,3):
        return
    points = {}
    for change in reversed(changes):
        if not (points := _apply(routes,points,change)):
            return
    scores = [dict(members=list(pair),points=score) for pair,score in points.items()]
    return dict(origin,组合分值=sorted(scores,key=lambda x:(-x["points"],x["members"])))


def matches(context,plan):
    return "组合分值" not in context or context["组合分值"]==plan.get("route_strategy",{}).get("routes")
