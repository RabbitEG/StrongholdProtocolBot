"""Buy a single new card from this row or keep the original ordinary lane."""
from . import board_codes as codes, lane_board, normal_defense as defense
from .ban_codes import MODE, VERSION, current_bans
from .cancellation import check_cancelled
from .case_conditions import condition_key
from .match_pool import MATCH_FIELDS, NAMES, _match
from .pool_state import determining_covenants, excluded, resolve_mode, snapshot
from .regulation_rules import RULE_REVISION
from .research import check_scale
from .skill_selection import LINEUP_SKILLS


NAME = "plan_lane_purchase"
_FIELDS = defense.TOOL["parameters"]["properties"]
_MONEY = {"type": "integer", "minimum": 0, "maximum": 200}
TOOL = {
    "name": NAME, "type": "function", "strict": False,
    "description": "第1至13轮普通商店已亮出的新人，留钱还是买一人上空格守这一路。实买、上场、试打每个可用位置。"
                   "同图同波比较原盘、守住最少花费、放宽留钱的收益。不撤人，不买对子，不刷新。只看本路，最多360场。"
                   "已用 -队 带入棋盘时省略 code、units、stage 和 layers。手牌有空，未带机变，已领过旧层数奖励。",
    "parameters": {"type": "object", "additionalProperties": False, "required": ["round_no", "budget", "offers"],
        "properties": {
            **{k: _FIELDS[k] for k in ("round_no", "stage", "seed", "wave_seed", "trials")},
            **{k: MATCH_FIELDS[k] for k in ("level", "ban_code", "banned_covenants")},
            "board_from": defense._SOURCE, "units": defense._BOARD, "layers": defense._LAYERS,
            "code": {"type": "string", "description": "本地复算可直接给原盘 B1 或 B2 码。"},
            "budget": dict(_MONEY, description="目前余额。"),
            "reserve": dict(_MONEY, description="买完上场后，这次休整还要留几块。普通余额不跨轮。"),
            "offers": dict(NAMES, minItems=1, maxItems=5, description="这排待选的不同名常驻干员。默认初始、朝右。"),
            "cells": dict(NAMES, minItems=1, maxItems=36, description="只试指定空格，如 B4、C5。省略试所有空格。"),
            "directions": {"type": "array", "uniqueItems": True, "minItems": 1, "maxItems": 4,
                           "items": {"enum": defense.DIRECTIONS, "type": "string"}, "description": "新人的朝向，默认只向右。"},
            "max_leaks": {"type": "integer", "minimum": 0, "maximum": 999, "description": "每场最多漏多少只，默认零。"},
        }},
}
apply_question = lane_board.apply_question


def _settings(args, preferences, choices):
    if not isinstance(args, dict) or args.keys() - TOOL["parameters"]["properties"].keys():
        raise ValueError("请给已有棋盘、普通轮次、余额和这一排的新干员。只算买入一人上空格。")
    seed, wave_seed, trials = defense.round_settings(args)
    stage, units, layers = lane_board.read(args, preferences, choices)
    if len(units) >= 8:
        raise ValueError("已满8人，不能直接加人。需要换人请另给可换下的名单。")
    level, budget, reserve, target = (args.get("level", 6), args.get("budget"), args.get("reserve", 0),
                                      args.get("max_leaks", 0))
    if not defense._int(level, 1, 6) or not defense._int(budget, 0, 200) or not defense._int(reserve, 0, 200):
        raise ValueError("请给1至6本，余额和要留的钱各填0至200的整数。")
    if not defense._int(target, 0, 999):
        raise ValueError("请给每场漏怪上限，0至999的整数。")
    dirs = args.get("directions", ["RIGHT"])
    if (not isinstance(dirs, list) or not 1 <= len(dirs) <= 4 or
            any(v not in defense.DIRECTIONS for v in dirs) or len(set(dirs)) != len(dirs)):
        raise ValueError("请给新人不重复的试打方向。")
    cells = None
    if "cells" in args:
        values = args["cells"]
        if not isinstance(values, list) or not 1 <= len(values) <= 36 or not all(
                isinstance(x, str) and len(x) == 2 and x[0].upper() in "ABCD" and x[1] in "123456789" for x in values):
            raise ValueError("请给棋盘上的空格，如 B4、C5。")
        cells = [v.upper() for v in values]
        if len(set(cells)) != len(cells):
            raise ValueError("请不要重复填空格。")
    data = snapshot(VERSION)
    catalog = {r["name"]: r for r in data["operators"] if not r["special"]}
    limit = data["ultimate_shop"]["slots"][str(level)]
    raw = args.get("offers")
    if (not isinstance(raw, list) or not 1 <= len(raw) <= limit or
            not all(isinstance(n, str) and n in catalog for n in raw) or len(set(raw)) != len(raw)):
        raise ValueError(f"{level}本这排请列1至{limit}个不重名的常驻新人。")
    match = current_bans()
    if {"ban_code", "banned_covenants"} & args.keys():
        match = _match(args.get("ban_code"), args.get("banned_covenants"))
    _, _, rules = resolve_mode(MODE, VERSION)
    banned = list(match.names) if match else []
    names = {u["name"] for u in units}
    offers = []
    for name in raw:
        r = catalog[name]
        if name in names:
            raise ValueError(f"{name}已上场。买同名牌请另算对子或晋升。")
        if r["tier"] > level:
            raise ValueError(f"{name}为{r['tier']}阶，请核对{level}本的普通商店。")
        if match and excluded(rules.mask(determining_covenants(r["covenants"], rules)), rules.mask(banned)):
            raise ValueError(f"{name}在本局出池，请核对禁用与普通商店。")
        unit, = defense._board([dict(name=name)], preferences, choices)
        offers.append({k: unit[k] for k in ("name","skill") if k in unit})
    payload = dict(round_no=args["round_no"], seed=seed, wave_seed=wave_seed, trials=trials, units=units,
                   layers=layers, lane=True, move=[], lineup_skills=LINEUP_SKILLS, offers=offers, level=level,
                   budget=budget, bans=banned)
    if stage is not None:
        payload["stage"] = stage
    return payload, cells, dirs, reserve, target, match.code if match else None


def _options(layout, payload, cells, dirs):
    stage = int(layout["stage_id"].removeprefix("act3autochess_m"))
    if stage != payload.get("stage", stage):
        raise ValueError("试打地图与指定图不符。")
    taken = {codes.cell(u) for u in layout["board"]}
    tiles = {r + str(i+1): (12-j, i+2, c) for j, r in enumerate("ABCD")
             for i, c in enumerate(codes.TILES[stage][j]) if c != "-"}
    if {f"{r},{c}" for r,c,_ in tiles.values()} != set(layout["tiles"]):
        raise ValueError("本图可部署区域与引擎不符。")
    if cells and any(x not in tiles or x in taken for x in cells):
        raise ValueError("指定格子有人或不可用，请只填可站的空格。")
    choices, audit = [None], []
    for offer, price in zip(payload["offers"], layout["prices"], strict=True):
        if type(price) is not int or price < 0:
            raise ValueError("候选买价异常。")
        name = offer["name"]
        valid = [k for k in (cells or tiles) if k not in taken and
                 (tiles[k][2] != "H" or name not in codes._GROUND_ONLY)]
        blocked = "买不起" if price > payload["budget"] else "没有能站的空格" if not valid else ""
        if not blocked:
            choices.extend(dict(name=name, row=tiles[k][0], col=tiles[k][1], dir=d) for k in valid for d in dirs)
        audit.append(dict(name=name, price=price, cells=valid, blocked=blocked))
    count = len(choices)
    if count * payload["trials"] > 360:
        limit = 360 // count
        hint = f"把 trials 降到{limit}以内，或" if limit else ""
        raise ValueError(f"含不买共{count}种，共{count*payload['trials']}场，超过360场。请{hint}缩小空格、方向或候选范围。")
    return stage, choices, audit


def _observe(layout, stage, payload, seeds, case):
    runs, move = case["runs"], case["move"]
    if ([r["seed"] for r in runs] != seeds or any(type(r["leaks"]) is not int or r["leaks"] < 0 for r in runs)
            or any(r["purchase"] != runs[0]["purchase"] for r in runs)):
        raise ValueError("买入结果、战斗种子或漏怪记录有差异，未采用比较。")
    purchase = runs[0]["purchase"]
    layers, budget = payload["layers"], payload["budget"]
    board = [dict(u, items=list(u.get("items", []))) for u in layout["board"]]
    row = dict(name=None, price=0, cash=budget, cell=None, dir=None, skill=None,
               layers=layers, gifts=[], removed=[], leaks=[r["leaks"] for r in runs])
    if move is not None:
        if not purchase or any(purchase["unit"][k] != v for k, v in move.items()):
            raise ValueError("新人的站位和实际试打不一致。")
        for name, item in purchase["removed"]:
            original = next(u for u in board if u["name"] == name)
            original["items"].remove(item)
        unit = purchase["unit"]
        board.append(unit)
        index = next(i for i,v in enumerate(payload["offers"]) if v["name"] == move["name"])
        price = layout["prices"][index]
        if not defense._int(purchase["cash"], budget-price, 10000):
            raise ValueError("购买后的实扣不符。")
        row.update(name=move["name"], cell=codes.cell(move), dir=move["dir"], skill=unit["skill"],
                   price=price, cash=purchase["cash"], gifts=purchase["gifts"], layers=purchase["layers"],
                   removed=purchase["removed"])
    elif purchase is not None:
        raise ValueError("原盘多了买入记录。")
    # Do not silently drop layers when the wire format cannot fit them.
    if any(n > 999 for n in row["layers"].values()) or sum(bool(v) for v in row["layers"].values())*2 + len(board)*5 > 56:
        row["code"] = None
    else:
        row["code"] = codes.encode(stage, board, row["layers"])
    return row


def _rank(rows, offers, reserve, target):
    def score(row):
        leaks = row["leaks"]
        return sum(leaks), max(leaks), -leaks.count(0), -row["cash"], row["price"], row["name"] is not None

    def minimum(options):
        valid = [r for r in options if max(r["leaks"]) <= target]
        return min(valid, key=lambda r:(r["price"], score(r))) if valid else None

    eligible = [r for r in rows if r["cash"] >= reserve]
    best = min(eligible, key=score, default=None)
    for offer in offers:
        group = [r for r in rows if r["name"] == offer["name"]]
        top = min(group, key=score, default=None)
        offer.update(count=len(group), best=top, tied=sum(score(r)==score(top) for r in group),
                     passed=sum(max(r["leaks"]) <= target for r in group), minimum=minimum(group))
    return dict(original=rows[0], best=best, minimum=minimum(eligible), offers=offers,
                unrestricted=min(rows, key=score), cheapest=minimum(rows),
                tied=sum(score(r)==score(best) for r in eligible),
                cases=[[r["name"], r["cell"], r["dir"], r["leaks"]] for r in rows])


def run(engine, arguments, *, skill_preferences=None, player_skills=None):
    payload, cells, dirs, reserve, target, ban = _settings(arguments, skill_preferences, player_skills)
    layout = defense.simulate(engine, dict(payload, layout_only=True))
    if layout.pop("moves") != [None]:
        raise ValueError("原盘不应移动。")
    stage, options, offers = _options(layout, payload, cells, dirs)
    trials, seed = payload["trials"], payload["seed"]
    seeds = list(range(seed, seed + trials))
    planned = trials * len(options)
    check_scale(planned, layout["seconds"])
    rows = []
    size = max(1, 48 // trials)
    for offset in range(0, len(options), size):
        check_cancelled()
        batch = options[offset:offset+size]
        observed = defense.simulate(engine, dict(payload, hires=batch, expected=len(batch)))
        if (any(observed.get(k) != v for k,v in layout.items()) or observed["moves"] != batch
                or [c["move"] for c in observed["cases"]] != batch):
            raise ValueError("原盘、价格、波次或落点清单发生改变，不合并排名。")
        rows.extend(_observe(layout, stage, payload, seeds, case) for case in observed["cases"])
    return dict(**layout, **_rank(rows, offers, reserve, target), layers=payload["layers"], ban_code=ban,
                round_no=payload["round_no"], wave_seed=payload["wave_seed"], seeds=seeds, trials=trials,
                auto_stage="stage" not in payload, directions=dirs, level=payload["level"], budget=payload["budget"],
                reserve=reserve, max_leaks=target, count=len(rows), simulations=planned,
                rules_revision=RULE_REVISION, engine_commit=engine.commit,
                scope="社区引擎满练无机变。普通商店已亮牌，手牌可接人，无同名手牌、额外召唤物布置及闲置装备，原层数奖励已领。"
                      "先按实价买入、结算获得特质，再放一人上空格。旧人原技能不变。gifts 是新增闲置物，不补穿，removed 是被合掉的原装备。"
                      "cash 为上场后本轮可用余额，通常不跨轮。best 在留够钱时按总漏、最差场、零漏次数、余钱、低价排序，"
                      "minimum 为留够钱且每场达标的最低买价。unrestricted 和 cheapest 放宽留钱，仍须够买。"
                      "各候选的 best 和 minimum 不限留钱。cases 依次为干员、格子、方向及各场漏数。code 缺失表示层数超出棋盘码容量。"
                      "棋盘码不含手牌、闲置物、波次和经济。不计联防扣血。")


def case_keys(result):
    base = [result["stage_id"], result["round_no"], result["wave_seed"], result["layers"],
            [{k: v for k, v in u.items() if k != "auto"} for u in result["board"]]]
    skills = {o["name"]: o["best"]["skill"] for o in result["offers"] if o["best"]}
    return {condition_key([*base, n, pos, face, skills.get(n)]) for n,pos,face,leaks in result["cases"] if leaks}

