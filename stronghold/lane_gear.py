"""Allocate one or two items already in storage on a fixed ordinary lane."""
from itertools import combinations_with_replacement, permutations

from . import board_codes as codes, board_loadout, gear_picks, lane_board, lane_waves, normal_defense as defense
from .cancellation import check_cancelled
from .case_conditions import condition_key
from .equipment_rules import _MORPH
from .regulation_rules import RULE_REVISION
from .research import check_scale
from .skill_selection import LINEUP_SKILLS


NAME = "plan_lane_gear"
_FIELDS = defense.TOOL["parameters"]["properties"]
_WAVE_FIELDS = ("wave_seeds", "kinds", "wave_count")
TOOL = {
    "name": NAME, "type": "function", "strict": False,
    "description": "第1至13轮本路守线，手里已有一两件闲置常驻装备。穷举不穿、穿一件、同人两件和分穿，比较本路漏怪。"
                   "多种来敌用 wave_seeds、kinds、wave_count 之一，比较提前穿好、先穿一件和看清来敌再穿。单波才填 wave_seed。"
                   "只用空位，原装不动。给棋盘码或 units。已用 -队 带棋盘时省略 code、units、stage 和 layers。最多360场。",
    "parameters": {"type": "object", "additionalProperties": False, "required": ["round_no", "loose"],
        "properties": {
            **{k: _FIELDS[k] for k in ("round_no", "stage", "seed", "wave_seed", "trials")},
            **{k: lane_waves.TOOL["parameters"]["properties"][k] for k in ("kinds", "wave_seeds")},
            "wave_count": dict(lane_waves.TOOL["parameters"]["properties"]["wave_count"],
                               description="按出怪种类和数量去重，选前几波。省略全部多波参数时只试单波。"),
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


def _entry(row, board, stage, layers, target=None):
    result = dict(row, code=codes.encode(stage, _dressed(board, row), layers))
    if target is not None:
        leaks = row["leaks"]
        result.update(worst=max(leaks), total=sum(leaks), passed=max(leaks) <= target)
    return result


def _minimum(rows, target, score):
    return min((r for r in rows if max(r["leaks"]) <= target),
               key=lambda r: (len(r["give"]), score(r)), default=None)


def _rank(rows, target, board, stage, layers, *, robust=False):
    def score(row):
        if robust:
            return _wave_score(row)
        leaks = row["leaks"]
        return sum(leaks), max(leaks), -leaks.count(0), len(row["give"])

    def entry(row):
        return _entry(row, board, stage, layers, target if robust else None)

    groups = {}
    for row in rows:
        groups.setdefault(_group(row), []).append(row)
    breakdown = []
    for name, options in groups.items():
        chosen = min(options, key=score)
        breakdown.append(dict(label=name, count=len(options), tied=sum(score(r) == score(chosen) for r in options),
                              best=entry(chosen), passed=sum(max(r["leaks"]) <= target for r in options)))
    best = min(rows, key=score)
    minimum = _minimum(rows, target, score)
    return dict(groups=breakdown, best=entry(best), minimum=entry(minimum) if minimum else None,
                tied=sum(score(r) == score(best) for r in rows), original=entry(rows[0]))


def _wave_score(row):
    leaks = row["leaks"]
    return max(leaks), sum(leaks), -leaks.count(0), len(row["give"])


def _second_item(first, row):
    """None if that final kit cannot follow this irreversible first equip."""
    who, item = first
    given = row["give"]
    # Per-wearer order matters. Across wearers the enumeration uses board order.
    if next((name for owner, name in given if owner == who), None) != item:
        return None
    rest = given.copy()
    rest.remove(first)
    return rest


def _one_early(rows, per_wave, describe, target):
    choices = []
    for early in rows:
        if len(early["give"]) != 1:
            continue
        first, = early["give"]
        allowed = [(i, extra) for i, row in enumerate(rows)
                   if (extra := _second_item(first, row)) is not None]
        # One action per observed wave. Never select separately by combat seed.
        steps = []
        for group in per_wave:
            i, extra = min(allowed, key=lambda pair: _wave_score(group[pair[0]]))
            steps.append(dict(extra=extra, result=describe(group[i])))
        leaks = [n for step in steps for n in step["result"]["leaks"]]
        score = max(leaks), sum(leaks), -leaks.count(0), sum(len(s["extra"]) for s in steps)
        choices.append((score, early, steps))
    if not choices:
        return None
    score, early, steps = min(choices, key=lambda opt: opt[0])
    initial = {k: v for k, v in describe(early).items() if k in ("give", "keep", "code")}
    return dict(first=initial, steps=steps, worst=score[0], total=score[1],
                passed=score[0] <= target, tied=sum(s == score for s, _, _ in choices))


def _wave_plans(waves, kits, results, board, stage, layers, target, two_items):
    per_wave = [[dict(kit, leaks=values) for kit, values in zip(kits, samples, strict=True)]
                for samples in results]
    rows = [dict(kit, leaks=[n for wave in results for n in wave[i]]) for i, kit in enumerate(kits)]

    def describe(row):
        return _entry(row, board, stage, layers, target)

    summary = _rank(rows, target, board, stage, layers, robust=True)
    best = summary["best"]
    index = next(i for i, row in enumerate(rows) if row["give"] == best["give"])
    details = []
    for wave, group in zip(waves, per_wave, strict=True):
        chosen = min(group, key=_wave_score)
        fixed = group[index]["leaks"]
        cheapest = _minimum(group, target, _wave_score)
        details.append(dict(**wave, original=group[0]["leaks"], fixed=fixed, best=describe(chosen),
                            minimum=describe(cheapest) if cheapest else None,
                            gap=max(fixed) - max(chosen["leaks"])))
    worst = max(w["best"]["worst"] for w in details)
    early = _one_early(rows, per_wave, describe, target) if two_items else None
    if early:
        for wave, step in zip(waves, early["steps"], strict=True):
            step["wave_seed"] = wave["wave_seed"]
    return dict(**summary, rows=rows, waves=details,
                passed=sum(max(row["leaks"]) <= target for row in rows),
                hardest=[w["wave_seed"] for w in details if max(w["fixed"]) == best["worst"]],
                adaptive_worst=worst, adaptive_pass=worst <= target, gap=best["worst"] - worst,
                one_early=early)


def _multi(engine, payload, wearers, kits, target, select):
    trials, seed = payload["trials"], payload["seed"]
    planned = len(kits) * trials * select["count"]
    if planned > 360:
        raise ValueError(f"共{len(kits)}种分装、{select['count']}波，各试{trials}场合计{planned}场，超过360场。"
                         "请减少穿戴人选、波数或每波场次。")
    setup = dict(payload, cross_wave=True, kits=kits)
    setup.pop("wave_seed")
    stage, waves, layout = lane_waves._preview(engine, setup, select)
    if (layout["moves"] != kits or layout["stage_id"] != f"act3autochess_m{stage:02}"
            or layout["roster"] != waves[0]):
        raise ValueError("棋盘、出怪或穿戴顺序与分装预检不符，无法比较。")
    board, layers = layout["board"], payload["layers"]
    codes.encode(stage, board, layers)
    check_scale(planned, max(w["seconds"] for w in waves))
    seeds = list(range(seed, seed + trials))
    results = lane_waves._measure(engine, dict(setup, stage=stage), layout, waves, seeds)
    ranked = _wave_plans(waves, kits, results, board, stage, layers, target, len(payload["loose"]) == 2)
    return dict(**ranked, board=board, layers=layers, stage=layout["stage"], stage_id=layout["stage_id"],
                round_no=payload["round_no"], seeds=seeds, trials=trials, selection=select,
                auto_stage="stage" not in payload, loose=payload["loose"], wearers=wearers, max_leaks=target,
                count=len(kits), simulations=planned, rules_revision=RULE_REVISION, engine_commit=engine.commit,
                scope="同图同轮不同来敌的独立样本，满练无机变。保留原装、格子和朝向，只用空位。"
                      "best 是提前固定穿法，先看最差场、总漏、零漏场数，再少用装备。minimum 是每场都达标时最省装备的穿法。"
                      "按 waves 顺序，再按战斗种子排列漏数。每波 best 为看清来敌再穿，不能提前知道战斗结果。"
                      "若能在开战前看清来敌，one_early 先按 first 穿一件，再按该波 steps 的 extra 补穿，空则留着。"
                      "result 是最终穿法，不能再次穿第一件。不同波都从原盘出发，不能按战斗种子临时改装。"
                      "gap 对比两种时机的最差场。闲置物不进棋盘码。只看本路，不代表出现概率或联防扣血。")


def run(engine, arguments, *, skill_preferences=None, player_skills=None):
    payload, wearers, kits, target = _settings(arguments, skill_preferences, player_skills)
    if any(k in arguments for k in _WAVE_FIELDS):
        if "wave_seed" in arguments:
            raise ValueError("单波 wave_seed 与多波选法不能同时填写。战斗种子另给 seed。")
        return _multi(engine, payload, wearers, kits, target, lane_waves.wave_selection(arguments))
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
    waves = [w["wave_seed"] for w in result["waves"]] if "waves" in result else [result["wave_seed"]]
    return {condition_key([result["stage_id"], result["round_no"], wave_seed, result["layers"],
                           [{k: v for k, v in u.items() if k != "auto"} for u in _dressed(result["board"], plan)]])
            for plan in result["rows"] if plan["leaks"] for wave_seed in waves}

