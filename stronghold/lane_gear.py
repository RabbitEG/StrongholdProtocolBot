"""Allocate one or two items already in storage on a fixed ordinary lane."""
from itertools import combinations_with_replacement, permutations

from . import board_codes as codes, board_loadout, gear_picks, lane_board, normal_defense as defense
from .cancellation import check_cancelled
from .case_conditions import condition_key
from .equipment_rules import _MORPH
from .regulation_rules import RULE_REVISION
from .research import check_scale
from .skill_selection import LINEUP_SKILLS


NAME = "plan_lane_gear"
_FIELDS = defense.TOOL["parameters"]["properties"]
TOOL = {
    "name": NAME, "type": "function", "strict": False,
    "description": "第1至13轮本路守线，手里已有一两件闲置常驻装备。穷举不穿、穿一件、同人两件和分穿，比较本路漏怪。"
                   "只用空位，原装不动。给棋盘码或 units。已用 -队 带棋盘时省略 code、units、stage 和 layers。最多360场。",
    "parameters": {"type": "object", "additionalProperties": False, "required": ["round_no", "loose"],
        "properties": {
            **{k: _FIELDS[k] for k in ("round_no", "stage", "seed", "wave_seed", "trials")},
            "board_from": defense._SOURCE,
            "code": {"type": "string", "description": "本地复算可直接给原盘 B1 或 B2 码。"},
            "units": defense._BOARD, "layers": defense._LAYERS,
            "loose": dict(gear_picks._ITEMS, minItems=1, maxItems=2),
            "wearers": {"type": "array", "items": {"type": "string"}, "minItems": 1, "maxItems": 8,
                        "uniqueItems": True, "description": "只准穿给这些人，默认全队。"},
            "max_leaks": {"type": "integer", "minimum": 0, "maximum": 999,
                          "description": "每场最多能漏几只，默认零。"},
        }},
}


apply_question = lane_board.apply_question


def _kits(units, loose, wearers):
    # Canonical wearer order removes permutations of independent actions.
    # Keep both attachment orders when the same person gets different items.
    worn = {u["name"]: u.get("items", []) for u in units if u["name"] in wearers}
    for n in range(len(loose) + 1):
        for names in combinations_with_replacement(worn, n):
            for items in dict.fromkeys(permutations(loose, n)):
                give = [list(pair) for pair in zip(names, items)]
                for name in set(names):
                    kit = worn[name] + [item for who, item in give if who == name]
                    if len(kit) > 2 or kit.count(_MORPH) > 1:
                        break
                else:
                    keep = loose.copy()
                    for item in items:
                        keep.remove(item)
                    yield dict(give=give, keep=keep)


def _settings(args, preferences, choices):
    if not isinstance(args, dict) or args.keys() - TOOL["parameters"]["properties"].keys():
        raise ValueError("请给本路棋盘、轮数和手里已有的一至两件闲置装备。")
    seed, wave_seed, trials = defense.round_settings(args)
    stage, units, layers = lane_board.read(args, preferences, choices)
    names = [u["name"] for u in units]
    wearers = args.get("wearers", names)
    if (not isinstance(wearers, list) or not 1 <= len(wearers) <= len(names)
            or any(v not in names for v in wearers) or len(set(wearers)) != len(wearers)):
        raise ValueError("请从本路上场干员中指定可以拿装备的人，每人只列一次。")
    target = args.get("max_leaks", 0)
    if not defense._int(target, 0, 999):
        raise ValueError("每场漏怪上限请填 0 至 999 的整数。")
    raw = args.get("loose")
    if not isinstance(raw, list) or not 1 <= len(raw) <= 2:
        raise ValueError("请给手里已有的一至两件闲置常驻装备。")
    loose = [board_loadout.equipment([i])[0] for i in raw]
    board_loadout.validate_gear([*units, {"items": loose}])
    kits = list(_kits(units, loose, wearers))
    if len(kits) * trials > 360:
        raise ValueError(f"共有{len(kits)}种分法，请把 trials 降到{360 // len(kits)}以内，或缩小穿戴名单。")
    payload = dict(round_no=args["round_no"], seed=seed, wave_seed=wave_seed, trials=trials,
                   layers=layers, units=units, loose=loose, lane=True, move=[], lineup_skills=LINEUP_SKILLS)
    if stage is not None:
        payload["stage"] = stage
    return payload, wearers, kits, target


def _dressed(board, plan):
    result = []
    for u in board:
        added = [item for name, item in plan["give"] if name == u["name"]]
        result.append(dict(u, items=u.get("items", []) + added) if added else u)
    return result


def _group(row):
    give = row["give"]
    if not give:
        return "原盘"
    if len(give) == 1:
        return "只穿" + give[0][1]
    return "给同一人" if give[0][0] == give[1][0] else "分给两人"


def _rank(rows, target, board, stage, layers):
    def score(row):
        leaks = row["leaks"]
        return sum(leaks), max(leaks), -leaks.count(0), len(row["give"])

    def entry(row):
        return dict(row, code=codes.encode(stage, _dressed(board, row), layers))

    groups = {}
    for row in rows:
        groups.setdefault(_group(row), []).append(row)
    breakdown = []
    for name, options in groups.items():
        chosen = min(options, key=score)
        breakdown.append(dict(label=name, count=len(options), tied=sum(score(r) == score(chosen) for r in options),
                              best=entry(chosen), passed=sum(max(r["leaks"]) <= target for r in options)))
    best = min(rows, key=score)
    passing = [r for r in rows if max(r["leaks"]) <= target]
    minimum = min(passing, key=lambda r: (len(r["give"]), score(r))) if passing else None
    return dict(groups=breakdown, best=entry(best), minimum=entry(minimum) if minimum else None,
                tied=sum(score(r) == score(best) for r in rows), original=entry(rows[0]))


def run(engine, arguments, *, skill_preferences=None, player_skills=None):
    payload, wearers, kits, target = _settings(arguments, skill_preferences, player_skills)
    layout = defense.simulate(engine, dict(payload, layout_only=True))
    if layout.pop("moves") != [None]:
        raise ValueError("分装试打不应移动站位。")
    stage = int(layout["stage_id"].removeprefix("act3autochess_m"))
    if stage != payload.get("stage", stage):
        raise ValueError("原盘地图发生变化。")
    board, layers = layout["board"], payload["layers"]
    codes.encode(stage, board, layers)
    trials, seed = payload["trials"], payload["seed"]
    seeds = list(range(seed, seed + trials))
    planned = len(kits) * trials
    check_scale(planned, layout["seconds"])
    rows = []
    size = max(1, 60 // trials)
    for start in range(0, len(kits), size):
        check_cancelled()
        edits = kits[start:start+size]
        batch = defense.simulate(engine, dict(payload, kits=edits, expected=len(edits)))
        if (any(batch.get(k) != v for k, v in layout.items()) or batch["moves"] != edits
                or [case["move"] for case in batch["cases"]] != edits):
            raise ValueError("棋盘、波次或分装清单不一致，未合并比较。")
        for case in batch["cases"]:
            runs = case["runs"]
            if ([r["seed"] for r in runs] != seeds or any(type(r["leaks"]) is not int or r["leaks"] < 0 for r in runs)):
                raise ValueError("有战斗种子或漏怪记录缺失，未排名。")
            rows.append(dict(case["move"], leaks=[r["leaks"] for r in runs]))
    return dict(**layout, **_rank(rows, target, board, stage, layers), rows=rows, layers=layers,
                round_no=payload["round_no"], wave_seed=payload["wave_seed"], seeds=seeds, trials=trials,
                auto_stage="stage" not in payload, loose=payload["loose"], wearers=wearers, max_leaks=target,
                count=len(kits), simulations=planned, rules_revision=RULE_REVISION, engine_commit=engine.commit,
                scope="社区引擎，满练无机变，原格原朝向及实测技能不动。只用空位，单人至多一个变形同构体。"
                      "give 按顺序列干员和新增装备，keep 是没用的装备，棋盘码只带已穿装备和准备前层数。"
                      "best 先比总漏、最差场、零漏场数，再少用装备。minimum 是每场不超上限时用得最少的分法。"
                      "groups 分别比较单件、集中和分穿。只看本路同图同波样本，不推算联防扣血。")


def case_keys(result):
    return {condition_key([result["stage_id"], result["round_no"], result["wave_seed"], result["layers"],
                           [{k: v for k, v in u.items() if k != "auto"} for u in _dressed(result["board"], plan)]])
            for plan in result["rows"] if plan["leaks"]}

