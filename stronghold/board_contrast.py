"""Compare two existing boards by replaying every subset of their differences."""
from itertools import combinations

from . import board_codes as codes, normal_defense as defense
from .cancellation import check_cancelled
from .case_conditions import condition_key
from .regulation_rules import RULE_REVISION
from .research import check_scale
from .skill_selection import LINEUP_SKILLS


NAME = "compare_defense_boards"
_FIELDS = defense.TOOL["parameters"]["properties"]
TOOL = {
    "type": "function", "name": NAME, "strict": False,
    "description": "普通轮两张同图同成员的棋盘，对照甲乙盘为什么少漏、只抄哪一项或几项就够。"
                   "按站位、朝向、装备、层数、精锐、技能、名单顺序分类，最多四类不同。同类整组替换，逐组合试打。"
                   "已用 -队 和 -对照 带入两张棋盘码时，省略 a、b，只给轮数和种子条件。不算联防。",
    "parameters": {"type": "object", "required": ["round_no"], "additionalProperties": False,
        "properties": {
            **{k:_FIELDS[k] for k in ("round_no", "seed", "wave_seed", "trials")},
            "a": {"type":"string", "description":"原盘 B1 或 B2 棋盘码。本地复算必填。"},
            "b": {"type":"string", "description":"要借鉴的 B1 或 B2 棋盘码。本地复算必填。"},
            "max_leaks": {"type":"integer","minimum":0,"maximum":999,
                          "description":"每个种子最多漏多少只。省略时要求逐个种子都不比乙多漏。"},
        }},
}
_GROUPS = {"站位":("row","col"), "朝向":("dir",), "装备":("items",), "精锐":("elite",), "技能":("skill",)}
_FACES = {"LEFT":"左", "RIGHT":"右", "UP":"上", "DOWN":"下"}


def apply_question(args, question, choices, aliases):
    boards = codes.supplied(question)
    if not boards:
        return choices
    if set(boards) != {"甲队","乙队"} or any(line in question.splitlines() for line in
            [codes.PARTY_CONTEXT, *codes.ASSAULT_CONTEXT.values(), *codes.PAIRING_CONTEXT.values()]):
        raise ValueError("对照两个同阵容棋盘，请用 -队 甲棋盘码 -对照 乙棋盘码。")
    for k, label in (("a","甲队"), ("b","乙队")):
        stage, units, layers = boards[label]
        code = codes.encode(stage, list(units.values()), layers)
        if k in args and (not isinstance(args[k], str) or args[k].upper()!=code):
            raise ValueError(f"请直接沿用{label}的原棋盘，省略 a 和 b。")
        args[k] = code
    return defense.BoardSkills(defense.board_skills(boards, choices, question, aliases))


def _settings(args, preferences, choices):
    if not isinstance(args,dict) or args.keys() - TOOL["parameters"]["properties"].keys():
        raise ValueError("仅比较两张现有棋盘。请给原盘、对照盘、普通轮轮数和种子条件。")
    seed, wave_seed, trials = defense.round_settings(args)
    if "max_leaks" in args and not defense._int(args["max_leaks"],0,999):
        raise ValueError("每个种子允许漏几只，请给非负整数。")
    if any(not isinstance(args.get(k),str) for k in ("a","b")):
        raise ValueError("需要两张同图棋盘码。用 -队 和 -对照 各带一张，或直接给 a、b。")
    payloads = []
    for key in ("a","b"):
        stage, units, layers = codes.read(args[key])
        selected = dict((choices.sides[key] if isinstance(choices,defense.BoardSkills) else choices) or {})
        for u in units:
            if "skill" in u:
                selected.setdefault(u["name"],(u["skill"],))
        payloads.append(dict(stage=stage, round_no=args["round_no"], layers=layers,
                             units=defense._board(units,preferences,selected), lane=True, move=[],
                             seed=seed, wave_seed=wave_seed, trials=trials, lineup_skills=LINEUP_SKILLS))
    a,b = payloads
    if a["stage"] != b["stage"] or {u["name"] for u in a["units"]} != {u["name"] for u in b["units"]}:
        raise ValueError("请用同图且上场名单相同的两盘。名单不同可用 run_lane_defense 分别试打。")
    return a,b


def _format(group, u):
    if group == "站位":
        return codes.cell(u)
    if group == "朝向":
        return _FACES[u["dir"]]
    if group == "装备":
        return "+".join(u.get("items",[])) or "空装"
    if group == "精锐":
        return "精锐" if u["elite"] else "初始"
    return "S" + str(u["skill"]) if "skill" in u else "随设置"


def _diff(a,b,x,y):
    changes = {}
    for group,keys in _GROUPS.items():
        diff = [f"{n} {_format(group,x[n])}→{_format(group,y[n])}" for n in x
                if any(x[n].get(k)!=y[n].get(k) for k in keys)]
        if diff:
            changes[group] = diff
    if a != b:
        changes["层数"] = [f"{n} {a.get(n,0)}→{b.get(n,0)}" for n in sorted(a.keys()|b.keys())
                         if a.get(n,0)!=b.get(n,0)]
    if list(x)!=list(y):
        changes["名单顺序"] = ["、".join(x)+"→"+"、".join(y)]
    return changes


def _compose(x,y,take):
    units=[]
    for name in (y if "名单顺序" in take else x):
        u={"name":name}
        for group,keys in _GROUPS.items():
            source=y[name] if group in take else x[name]
            u.update({k:source[k] for k in keys if k in source})
        units.append(u)
    return units


def diff_command(parts, render):
    if len(parts)<3:
        raise ValueError("查差异用 " + render("/team diff 甲棋盘码 乙棋盘码") + "，要抄一项就再加类别，例如 装备。")
    first, left, a = codes.read(parts[1])
    second, right, b = codes.read(parts[2])
    x,y = ({u["name"]:u for u in roster} for roster in (left,right))
    if first!=second or x.keys()!=y.keys():
        raise ValueError("请给同图且上场名单相同的两张棋盘码。")
    changes = _diff(a,b,x,y)
    take = parts[3:]
    if not changes:
        return "两张棋盘码的条件相同，无需改动。"
    if take:
        if len(set(take))!=len(take) or not set(take)<=changes.keys():
            raise ValueError("请从有差异的类别中选，每类只写一次。可选" + "、".join(changes) + "。")
        units = _compose(x,y,take)
        layers = b if "层数" in take else a
        token = codes.encode(first,units,layers)
        return "\n".join([token,"以甲盘为底，从乙盘抄入" + "、".join(take) + "。原码不变。",
                          *("，".join(changes[k]) for k in take),render("/team board "+token)])
    return "\n".join([f"图{first:02} · 甲盘到乙盘，共 {len(changes)} 类变化",
                      *(k+"　"+"，".join(diff) for k,diff in changes.items()),
                      "这里只核对码里写的条件。未写技能沿用提问时的设置。",
                      "要抄其中一类，在原指令末尾加空格和类别名。可选多类。",
                      render(f"/ask -队 {parts[1]} -对照 {parts[2]} 第5轮只抄哪一类就能少漏？")])


def _rank(rows, limit):
    a,b = rows[0],rows[-1]
    target = [limit]*len(a["leaks"]) if limit is not None else b["leaks"]
    for r in rows:
        r["fewer"] = [x-y for x,y in zip(a["leaks"],r["leaks"],strict=True)]
        r["total"] = sum(r["leaks"])
        r["worst"] = max(r["leaks"])
        r["meets"] = all(x<=y for x,y in zip(r["leaks"],target,strict=True))
    def score(r):
        return r["total"], r["worst"], -r["leaks"].count(0)
    best_score = min(map(score,rows))
    best = [i for i,r in enumerate(rows) if score(r)==best_score]
    meets = [i for i,r in enumerate(rows) if r["meets"]]
    if meets:
        count = len(rows[meets[0]]["take"])
        meets = sorted((i for i in meets if len(rows[i]["take"])==count),key=lambda i:score(rows[i]))
    return dict(best=best, minimum=meets, threshold=target, max_leaks=limit)


def run(engine, arguments, *, skill_preferences=None, player_skills=None):
    a,b = _settings(arguments,skill_preferences,player_skills)
    # Resolve the actual skills of both original layouts before mixing conditions.
    left,right = [defense.simulate(engine,dict(p,layout_only=True)) for p in (a,b)]
    fixed = ("stage_id","stage","wave","enemy","seconds","tiles")
    if any(left[k]!=right[k] for k in fixed):
        raise ValueError("原盘与对照盘的地图或波次不同。")
    x,y = ({u["name"]:u for u in layout["board"]} for layout in (left,right))
    changes = _diff(a["layers"],b["layers"],x,y)
    if len(changes)>4:
        raise ValueError("这两盘相差"+str(len(changes))+"类，最多同时比较四类。请用 team diff 先统一部分条件。")
    trials = a["trials"]
    count = (2**len(changes))*trials
    check_scale(count,left["seconds"])
    rows=[]
    seeds=list(range(a["seed"],a["seed"]+trials))
    for size in range(len(changes)+1):
        for take in combinations(changes,size):
            check_cancelled()
            units=_compose(x,y,take)
            layers=b["layers"] if "层数" in take else a["layers"]
            token=codes.encode(a["stage"],units,layers)
            result=defense.simulate(engine,dict(a,units=units,layers=layers,expected=1))
            case, = result["cases"]
            # The pinned protocol applies the default module only in the elite form.
            form = y if "精锐" in take else x
            if (any(result[k]!=left[k] for k in fixed) or case["move"] is not None
                    or [r["seed"] for r in case["runs"]]!=seeds
                    or codes.encode(a["stage"],result["board"],layers)!=token
                    or any(u["module"]!=form[u["name"]]["module"] for u in result["board"])):
                raise ValueError("实际棋盘、模组、波次或种子与对照条件不符，未采用比较。")
            rows.append(dict(take=list(take),code=token,leaks=[r["leaks"] for r in case["runs"]]))
    if len(rows)*trials!=count or len({r["code"] for r in rows})!=len(rows):
        raise ValueError("组合重复或缺失，未采用比较。")
    return dict(round_no=a["round_no"],stage=left["stage"],wave=left["wave"],enemy=left["enemy"],
                trials=trials,seeds=seeds,wave_seed=a["wave_seed"],simulations=count,
                changes=changes,rows=rows,**_rank(rows,arguments.get("max_leaks")),engine_commit=engine.commit,
                rules_revision=RULE_REVISION,scope="社区引擎普通轮单路试打，仅看本路漏怪。首行甲盘，末行乙盘。"
                "同类差异按人名整组替换。fewer 为各种子比甲少漏数。best 与 minimum 是从0起的行号，"
                "分别是总漏最少和逐种子达标所需最少改动类别的全部并列。总漏同分比最差一场、再比零漏次数。"
                "只比较两盘给定条件，未核获取、跨轮叠层或联防扣血。棋盘码固定了本次实际技能。")


def case_keys(result):
    return {condition_key([result["round_no"],result["wave_seed"],r["code"]]) for r in result["rows"]}
