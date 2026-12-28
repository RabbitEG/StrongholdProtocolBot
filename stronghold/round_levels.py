"""Keep a required shop opening distinct from an optional or later upgrade."""
import re


_FIELDS = ("opening_level", "end_level", "ceiling")
_LEVEL = r"([一二三四五六1-6])本"
_DUE = re.compile(r"(?:改成|改为|的|在|[，,、])*(自然开店|开门|开店|结束|轮?末)"
                  r"(?:时|前|就|才|必须|至少|得|升|要|达到|上|是|到|为|已经|已|改成|改为)*"
                  + _LEVEL + r"(?=[，,、。！；;]|$)")
_UNCERTAIN = re.compile(r"如果|假如|要是|假设|若|可能|还是|是否|对比|分别算|可不可以|不要求")
_PRICE = re.compile(r"(?:升(?:级)?到?[一二三四五六1-6]本?|升本价?|面板价)"
                    r"(?:现在|当前|改为|改成|是|为|需|要|花)+(\d{1,2}|一|两|二|三|四|五|六|七|八|九|十[一二三]?)[块元金]"
                    r"(?=[，,、。！；;]|$)")


def read(origin, text, events, number):
    """Use dated, declarative clauses only. An upgrade price alone is not a goal."""
    start = origin["round_no"]
    required = origin.get("升本要求", {})
    for left, pos, r in events:
        if not start <= r <= 15 or _UNCERTAIN.search(re.split(r"[。！？?；;]",text[:left])[-1]):
            continue
        if re.match(r"(?:不必|不用|无需|不再要求)(?:升本|在?开店时?升到[一二三四五六1-6]本)了?(?=[，,。！]|$)", text[pos:]):
            required.pop(r, None)
            continue
        m = _DUE.match(text,pos)
        if not m:
            continue
        key = "end_level" if m[1] in ("结束","轮末","末") else "opening_level"
        if re.search(r"更正|改成|改为",text[max(0,left-6):m.end()]):
            required.pop(r,None)
        required.setdefault(r,{})[key] = number(m[2])
        if re.match(r"[，,、](?:之后|后面)?不再升级(?=[，,。！]|$)",text[m.end():]):
            origin["升本上限"] = number(m[2])
        elif "升本上限" in origin and number(m[2]) > origin["升本上限"]:
            origin.pop("升本上限")
    if not required:
        for key in ("升本要求","当前本数","升本面板价","升本上限"):
            origin.pop(key,None)
        return
    origin["升本要求"] = required
    current = re.search(r"(?:现在|当前|本轮|这轮|(?:^|[，,。])(?:第?" + str(start) + r"轮)?)"
                        + _LEVEL + r"(?=只有|手上|手里|眼前|[0-9]+块|[，,。]|$)",text)
    if current:
        origin["当前本数"] = number(current[1])
    quotes = [m for m in _PRICE.finditer(text)
              if not _UNCERTAIN.search(re.split(r"[。！？?；;]",text[:m.start()])[-1])]
    if len(quotes) == 1:
        quote = quotes[0]
        target = re.match(r"升(?:级)?到?([一二三四五六1-6])",quote[0])
        if not target or ("当前本数" in origin and number(target[1]) == origin["当前本数"] + 1):
            origin["升本面板价"] = number(quote[1])


def defaults(context, args):
    """Fill omitted requirements without rewriting an explicit comparison."""
    required = context.get("升本要求")
    if not required:
        return {}
    out = {}
    if "level" not in args and "当前本数" in context:
        out["level"] = context["当前本数"]
    level = args.get("level", out.get("level"))
    if not level or level != context.get("当前本数",level):
        return out
    steps = args.get("steps", [])
    if not isinstance(steps,list) or any(not isinstance(s,dict) for s in steps):
        return out
    supplied = any(key in args for key in ("target","max_level","by_opening")) or any(
        any(k in step for k in _FIELDS) for step in steps)
    last = required.get(args["deadline"],{})
    if not supplied and len(required) == len(last) == 1:
        out.update(target=next(iter(last.values())), by_opening="opening_level" in last)
    elif not supplied and max(required) <= args["deadline"]:
        if any(type(s.get("round_no")) is not int for s in steps):
            return out
        merged = {s["round_no"]:s.copy() for s in steps}
        if len(merged) != len(steps):
            return out
        for r, values in required.items():
            merged.setdefault(r,dict(round_no=r)).update(values)
        out["steps"] = [merged[r] for r in sorted(merged)]
    if "upgrade_price" not in args and "升本面板价" in context and (supplied or "target" in out or "steps" in out):
        out["upgrade_price"] = context["升本面板价"]
    return out


def details(plan):
    """Persist constraints from the solver, independent of any one chosen path."""
    result = {}
    goals = {str(r):{k:v for k,v in s.items() if k in _FIELDS}
             for r,s in plan.turns.items() if any(k in s for k in _FIELDS)}
    if goals:
        result["level_requirements"] = goals
    if plan.target > plan.level:
        result["upgrade_price"] = plan.quote
    return result


def describe(goals):
    parts = []
    for r, step in sorted(goals.items(), key=lambda item:int(item[0])):
        if "opening_level" in step:
            parts.append(f"第{r}轮开店时至少{step['opening_level']}本")
        if "end_level" in step:
            parts.append(f"第{r}轮结束前至少{step['end_level']}本")
        if "ceiling" in step:
            parts.append(f"第{r}轮最多升到{step['ceiling']}本")
    return "，".join(parts)


def _deadlines(goals, level):
    # Opening round r and closing r-1 are the same boundary. Compare the
    # earliest obligation for each level, ignoring redundant later demands.
    deadlines = {}
    for r,step in goals.items():
        for key in ("opening_level", "end_level"):
            end = int(r) - int(key == "opening_level")
            for lv in range(level+1,step.get(key,0)+1):
                deadlines[lv] = min(end,deadlines.get(lv,end))
    return deadlines


def difference(context, plan):
    required = context.get("升本要求")
    if not required:
        return ""
    level = plan.get("level")
    if not level or level != context.get("当前本数",level):
        current = f"{level}本" if level else "未知本数"
        return f"本次从{current}起算，题设起点为{context.get('当前本数','指定')}本。"
    actual = plan.get("level_requirements", {})
    if max(required) > plan.get("deadline",0) or _deadlines(required,level) != _deadlines(actual,level):
        scope = "要求" + describe(actual) if actual else "未要求按时升本"
        return f"本次{scope}，题设要求{describe(required)}。"
    if "升本上限" in context and plan.get("max_level",level) > context["升本上限"]:
        return f"本次允许升到{plan['max_level']}本，题设最高{context['升本上限']}本。"
    if "升本面板价" in context and context["升本面板价"] != plan.get("upgrade_price"):
        quote = f"按{plan['upgrade_price']}块" if "upgrade_price" in plan else "未列面板价"
        return f"本次升本{quote}，题设为{context['升本面板价']}块。"
    return ""


def guide(context):
    if not (goals := context.get("升本要求")):
        return ""
    hint = f"题设要求{describe(goals)}。"
    if "升本面板价" in context:
        hint += f"当前升本面板价{context['升本面板价']}块。"
    return (hint + "开店要求须在前一轮升完，用对应轮次的steps.opening_level，轮末用end_level。"
            "只要求最后一轮开店时达到可传target和by_opening=true。max_level只表示允许升级。")
