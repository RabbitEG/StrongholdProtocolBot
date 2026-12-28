"""Compare hand-summon placements on a fixed ordinary co-op field."""
from itertools import combinations
import re

from . import board_codes as codes, lane_board, normal_defense as defense
from .cancellation import check_cancelled
from .case_conditions import condition_key
from .regulation_rules import RULE_REVISION
from .research import check_scale
from .skill_selection import LINEUP_SKILLS


NAME = "plan_lane_summons"
_FIELDS = defense.TOOL["parameters"]["properties"]
_SPOT = {"type":"string", "description":"一个格子和朝向，如 B5右。"}
TOOL = {
    "name": NAME, "type": "function", "strict": False,
    "description": "终极普通轮，一名干员的召唤物手摆在哪、朝哪、放几个，能否比不手摆少漏。棋盘、技能和本体固定。"
                   "带入棋盘时省略 code、units、stage、layers。默认试所有合法空格四向各放一个。"
                   "凯瑟琳默认试正对已有干员的单个和双装置。要比较玩家指定的完整摆法用 plans。含不手摆最多360场。",
    "parameters":{"type":"object", "additionalProperties":False, "required":["round_no","owner"],
        "properties":{
            **{k:_FIELDS[k] for k in ("round_no","stage","seed","wave_seed","trials")},
            "board_from":defense._SOURCE, "units":defense._BOARD, "layers":defense._LAYERS,
            "code":{"type":"string", "description":"本地复算给原盘 B1 或 B2 码。"},
            "owner":{"type":"string", "description":"本路召唤者的干员本名，例如伺夜、凯瑟琳、涤火杰西卡或鸿雪。"},
            "max_deploy":{"type":"integer","minimum":1,"maximum":3,"description":"最多手摆几个，含更少的情况，不得超过发放数。"},
            "spots":{"type":"array","items":_SPOT, "minItems":1, "maxItems":36,
                     "description":"只从这些候选中选，B5 不写方向则试四向。与 plans 二选一。指定候选默认只放一个。"},
            "plans":{"type":"array","minItems":1,"maxItems":24,
                     "items":{"type":"array","items":_SPOT,"minItems":1,"maxItems":3},
                     "description":"每组是完整摆法，每格必须有方向。例如 [[\"C5右\"],[\"C5右\",\"B6下\"]]。不再给 max_deploy。"},
            "max_leaks":{"type":"integer","minimum":0,"maximum":999,"description":"每场最多漏几只，默认零。"},
        }},
}
apply_question = lane_board.apply_question
_DIRS = dict(zip("上右下左", defense.DIRECTIONS))
_DELTA = dict(zip(_DIRS, [(1,0),(0,1),(-1,0),(0,-1)]))
_SHIELD = "token_10041_cathy_catsld"


def _parse(values, exact=False):
    if not isinstance(values, list) or not 1 <= len(values) <= (3 if exact else 36):
        raise ValueError("每种摆法给一至三个位置，候选名单给一至三十六项。")
    result = []
    for s in values:
        m = re.fullmatch(r"([A-Da-d][1-9])([上右下左↑→↓←]?)", s) if isinstance(s,str) else None
        if not m or (exact and not m[2]):
            raise ValueError("格子用A1到D9，指定完整摆法要写方向，例如B5右。")
        face = m[2].translate(str.maketrans("↑→↓←","上右下左"))
        result.extend(m[1].upper()+f for f in (face or _DIRS))
    if len(result) != len(set(v[:2] if exact else v for v in result)):
        raise ValueError("摆法不能占同一格，候选格和方向不能重复。")
    return result


def _settings(args, preferences, choices):
    if not isinstance(args,dict) or args.keys() - TOOL["parameters"]["properties"].keys():
        raise ValueError("只试一名干员的召唤物，请核对本路棋盘及摆法。")
    seed, wave_seed, trials = defense.round_settings(args)
    stage, units, layers = lane_board.read(args, preferences, choices)
    owner = args.get("owner")
    if owner not in [u["name"] for u in units]:
        raise ValueError("请给本路已上场的召唤者姓名。")
    target = args.get("max_leaks",0)
    if not defense._int(target,0,999) or not defense._int(args.get("max_deploy",1),1,3):
        raise ValueError("每场漏怪上限请给0至999，召唤物个数给1至3。")
    select = {"max_deploy":args.get("max_deploy")}
    if "plans" in args:
        raw = args["plans"]
        if ({"spots","max_deploy"} & args.keys() or not isinstance(raw,list) or not 1 <= len(raw) <= 24):
            raise ValueError("指定1至24组完整摆法时，请省略候选格和最多个数。")
        plans = [_parse(plan,True) for plan in raw]
        if len({tuple(p) for p in plans}) != len(plans):
            raise ValueError("指定的摆法有重复。")
        select = {"plans":plans}
    elif "spots" in args:
        select["spots"] = _parse(args["spots"])
    payload = dict(round_no=args["round_no"], lane=True, summons=True, owner=owner, units=units,
                   seed=seed, wave_seed=wave_seed, trials=trials, layers=layers, lineup_skills=LINEUP_SKILLS)
    if stage is not None:
        payload["stage"] = stage
    return payload, select, target


def _placements(layout, select, trials):
    info = layout["info"]
    stock = info["limit"]
    cells = {codes.cell(c):c for c in info["cells"]}
    if not defense._int(stock,1,3) or len(cells) != len(info["cells"]):
        raise ValueError("可放格或发放数量不符，无法枚举。")
    occupants = {(u["row"],u["col"]):u["name"] for u in layout["board"]}
    options, aimed = {}, {}
    for key,c in sorted(cells.items()):
        for face,(dr,dc) in _DELTA.items():
            label = key+face
            options[label] = dict(**c,dir=_DIRS[face])
            if name := occupants.get((c["row"]+dr,c["col"]+dc)):
                aimed[label] = name

    def check(seq):
        for s in seq:
            if s not in options:
                legal = "、".join(sorted(cells)) or "无"
                raise ValueError(f"{info['name']}不能放在{s[:2]}。原盘合法空格为{legal}。")

    plans = [[]]
    if "plans" in select:
        scope = "指定完整摆法"
        for p in select["plans"]:
            check(p)
            plans.append(p)
        limit = max(map(len,plans))
    else:
        direct = info["id"] == _SHIELD and "spots" not in select
        scope = "指定候选" if "spots" in select else "正对原盘干员的空格" if direct else "全部合法空格和四个方向"
        candidates = select.get("spots", list(aimed if direct else options))
        check(candidates)
        limit = select["max_deploy"] or (stock if direct else 1)
        if limit <= stock:
            for n in range(1,limit+1):
                for group in combinations(candidates,n):
                    if len({s[:2] for s in group}) != n:
                        continue
                    plans.append(list(group))
                    if len(plans)*trials > 360:
                        raise ValueError("含不手摆超过360场。请用 spots 缩小候选或给几组 plans，或减少场次。")
    if limit > stock:
        raise ValueError(f"这个技能只发{stock}个{info['name']}，请减少数量。")
    return scope, plans, [[options[s] for s in p] for p in plans], aimed


def _rank(plans, results, target, aimed):
    def score(r):
        return r["worst"], sum(r["leaks"]), -r["leaks"].count(0)

    rows = []
    for p, (leaks, exits) in zip(plans,results,strict=True):
        rows.append(dict(spots=p, facing=[aimed.get(s) for s in p], leaks=leaks, exits=exits,
                         worst=max(leaks), passed=max(leaks)<=target))
    best = min(rows, key=lambda r:(score(r),len(r["spots"])))
    passed = [r for r in rows if r["passed"]]
    minimum = min(passed,key=lambda r:(len(r["spots"]),score(r)),default=None)
    groups = []
    for n in sorted({len(r["spots"]) for r in rows}):
        subset = [r for r in rows if len(r["spots"]) == n]
        win = min(subset,key=score)
        groups.append(dict(count=n, tested=len(subset), tied=sum(score(r)==score(win) for r in subset), best=win))
    return dict(best=best, original=rows[0], minimum=minimum, passed=len(passed), by_count=groups,
                tied=sum(score(r)==score(best) for r in rows), cases=[[r["spots"],r["leaks"],r["exits"]] for r in rows])


def run(engine, arguments, *, skill_preferences=None, player_skills=None):
    payload, select, target = _settings(arguments, skill_preferences, player_skills)
    layout = defense.simulate(engine, dict(payload,layout_only=True))
    info, board = layout["info"], layout["board"]
    stage = int(layout["stage_id"].split("_m")[-1])
    if (stage not in defense.STAGES or stage != payload.get("stage",stage)
            or not any(u["name"] == payload["owner"] and u["skill"] == info["skill"] for u in board)):
        raise ValueError("试打地图或本体技能不符。")
    trials, seed = payload["trials"], payload["seed"]
    seeds = list(range(seed,seed+trials))
    scope, plans, placements, aimed = _placements(layout,select,trials)
    games = len(plans)*trials
    check_scale(games,layout["seconds"])
    batch = 72//trials
    results = []
    for offset in range(0,len(plans),batch):
        check_cancelled()
        positions = placements[offset:offset+batch]
        cases = defense.simulate(engine, dict(payload,layout=layout,placements=positions))["cases"]
        if [c["spots"] for c in cases] != positions:
            raise ValueError("实际召唤物摆法与候选不符。")
        for case in cases:
            runs = case["runs"]
            if ([r["seed"] for r in runs] != seeds or any(type(r[k]) is not int or r[k] < 0
                    for r in runs for k in ("leaks","exits"))):
                raise ValueError("试打样本有缺失，无法比较。")
            results.append(([r["leaks"] for r in runs],[r["exits"] for r in runs]))
    ranked = _rank(plans,results,target,aimed)
    return dict(**ranked, owner=payload["owner"], summon=info["name"], stock=info["limit"], skill=info["skill"],
                board=board, layers=payload["layers"], round_no=payload["round_no"], stage_id=layout["stage_id"],
                stage=layout["stage"], auto_stage="stage" not in payload, wave=layout["wave"],
                seeds=seeds, wave_seed=payload["wave_seed"], max_leaks=target, trials=trials, count=len(plans),
                search=scope, cells=sorted(codes.cell(c) for c in info["cells"]), simulations=games,
                engine_commit=engine.commit, rules_revision=RULE_REVISION,
                scope="终极普通轮本路，满练无机变，除指定召唤者外不手摆。原盘保留引擎自动召唤。"
                      "按最差场、总漏、零漏场数排序，同分少摆优先。minimum 为每场都达标中用得最少的摆法。"
                      "by_count 按实际摆放个数列出组内最优。facing 只是正前格原有干员，不代表一定受益。"
                      "cases 逐组给格子与方向、各场漏怪、干员倒地记录数。仅比较所列摆法，同组按列表顺序放，"
                      "不穷举拖动先后。棋盘码不含召唤物。不能当成联防后扣血。")


def case_keys(result):
    base = [result["stage_id"],result["round_no"],result["wave_seed"],result["layers"],result["owner"],
            [{k:v for k,v in u.items() if k != "auto"} for u in result["board"]]]
    return {condition_key([*base,spots]) for spots,leaks,_ in result["cases"] if leaks}
