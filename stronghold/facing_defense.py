"""Choose one or two new directions on a fixed regular board with paired waves."""
from itertools import combinations, product

from . import normal_defense as ordinary
from .board_codes import cell
from .cancellation import check_cancelled
from .regulation_rules import RULE_REVISION
from .research import check_scale
from .skill_selection import LINEUP_SKILLS


NAME = "run_facing_defense"
_COMMON = ordinary.TOOL["parameters"]["properties"]
TOOL = {
    "name": NAME, "type": "function", "strict": False,
    "description": "联合终极模拟普通轮，格子不动。穷举只改一人或两人朝向，找少漏怪或达到本路漏怪上限的最少转向人数。"
                   "原盘、同图同波、配对战斗种子。满练无机变，可带常驻装备和准备前层数，不算联防。最多360场。",
    "parameters": {"type": "object", "additionalProperties": False, "required": ["round_no", "units"],
        "properties": {
            **{k: _COMMON[k] for k in ("round_no", "stage", "seed", "wave_seed", "trials")},
            "board_from": ordinary._SOURCE,
            "layers": ordinary._LAYERS,
            "units": dict(ordinary._BOARD, description="原队。行列与朝向按题目或棋盘，未给格子按名单自动站位，默认初始朝右。"),
            "turn": {"type": "array", "items": {"type": "string"}, "minItems": 1, "maxItems": 8, "uniqueItems": True,
                     "description": "允许转向的干员白名单，默认全队。朝向固定的人不能放在里面。"},
            "max_turns": {"type": "integer", "enum": [1, 2], "description": "最多改几个人，默认一人。"},
            "max_leaks": {"type": "integer", "minimum": 0, "maximum": 999, "description": "每个种子都要守住的本路漏怪上限，默认0。"},
        }},
}


def _edits(units, allowed, limit):
    yield None
    for size in range(1, limit + 1):
        for group in combinations([u for u in units if u["name"] in allowed], size):
            for directions in product(*[[d for d in ordinary.DIRECTIONS if d != u["dir"]] for u in group]):
                yield {"turns": [dict(name=u["name"], dir=d) for u, d in zip(group, directions)]}


def _settings(arguments, preferences, choices):
    if not isinstance(arguments, dict) or arguments.keys() - TOOL["parameters"]["properties"].keys():
        raise ValueError("只在普通轮原盘改变朝向。换格子请用 run_lane_defense。")
    seed, wave_seed, trials = ordinary.round_settings(arguments)
    units = ordinary._board(arguments.get("units"), preferences, choices)
    roster = [u["name"] for u in units]
    allowed = arguments.get("turn", roster)
    limit, target = arguments.get("max_turns", 1), arguments.get("max_leaks", 0)
    if (not isinstance(allowed, list) or not allowed or len(allowed) > len(roster)
            or any(n not in roster for n in allowed) or len(set(allowed)) != len(allowed)):
        raise ValueError("请从本路上场干员中指定可以转向的人，每人只列一次。")
    if not ordinary._int(limit, 1, 2) or not ordinary._int(target, 0, 999):
        raise ValueError("最多改一人或两人朝向，请给非负整数漏怪上限。")
    changes = list(_edits(units, allowed, limit))
    count = trials * len(changes)
    if count > 360:
        raise ValueError(f"含原方向共{len(changes)}种摆法，合计{count}场。请将 trials 降到{360 // len(changes)}或缩小转向名单。")
    layers = ordinary.board_loadout.validate_layers(arguments.get("layers", {}))
    payload = dict(round_no=arguments["round_no"], layers=layers, units=units, lane=True, move=[], seed=seed, wave_seed=wave_seed,
                   trials=trials, lineup_skills=LINEUP_SKILLS)
    if "stage" in arguments:
        payload["stage"] = arguments["stage"]
    return payload, allowed, changes, target


def _rank(board, samples, target):
    positions = {u["name"]: u for u in board}

    def score(case):
        turns, leaks = case
        return sum(leaks), max(leaks), -leaks.count(0), len(turns)

    def entry(case):
        turns, leaks = case
        return dict(changes=[dict(name=n, cell=cell(positions[n]), before=positions[n]["dir"], after=d) for n,d in turns],
                    leaks=leaks, mean_leaks=sum(leaks) / len(leaks), worst=max(leaks), no_leak=leaks.count(0),
                    held=sum(x <= target for x in leaks))

    levels = []
    for n in sorted({len(t) for t, _ in samples}):
        group = [case for case in samples if len(case[0]) == n]
        best = min(group, key=score)
        levels.append(dict(turned=n, count=len(group), best=entry(best),
                           tied=sum(score(c) == score(best) for c in group),
                           passed=sum(max(ls) <= target for t,ls in group)))
    best = min(samples, key=score)
    passing = [case for case in samples if max(case[1]) <= target]
    minimum = min(passing, key=lambda c: (len(c[0]), score(c))) if passing else None
    return dict(original=entry(samples[0]), best=entry(best), by_count=levels, minimum=entry(minimum) if minimum else None,
                ties=[entry(c)["changes"] for c in samples if score(c) == score(best)][:5])


def run(engine, arguments, *, skill_preferences=None, player_skills=None):
    payload, allowed, changes, target = _settings(arguments, skill_preferences, player_skills)
    layout = ordinary.simulate(engine, dict(payload, layout_only=True))
    if layout.pop("moves") != [None]:
        raise ValueError("转向试打不应移动格子。")
    trials = payload["trials"]
    seeds = list(range(payload["seed"], payload["seed"] + trials))
    planned = trials * len(changes)
    check_scale(planned, layout["seconds"])
    cases = []
    # Every subprocess gets the same layout and wave, even when the search
    # is large enough to split across several sandbox invocations.
    size = max(1, 72 // trials)
    for start in range(0, len(changes), size):
        check_cancelled()
        edits = changes[start:start+size]
        batch = ordinary.simulate(engine, dict(payload, facing=edits, expected=len(edits)))
        if (any(batch.get(k) != v for k,v in layout.items()) or batch["moves"] != edits
                or [c["move"] for c in batch["cases"]] != edits):
            raise ValueError("原盘、波次或转向清单发生变化，未合并本批。")
        for c in batch["cases"]:
            runs = c["runs"]
            if ([r["seed"] for r in runs] != seeds
                    or not all(type(r["leaks"]) is int and r["leaks"] >= 0 for r in runs)):
                raise ValueError("有战斗种子或漏怪记录缺失，未排名。")
            turns = (c["move"] or {}).get("turns", [])
            cases.append(([[t["name"], t["dir"]] for t in turns], [r["leaks"] for r in runs]))
    return dict(**layout, **_rank(layout["board"], cases, target), round_no=payload["round_no"], layers=payload["layers"],
                auto_stage="stage" not in arguments, wave_seed=payload["wave_seed"], seeds=seeds, trials=trials,
                max_leaks=target, allowed=allowed, count=len(cases), simulations=planned, cases=cases,
                scope="社区引擎满练无机变，未给装备和已有层数按空装及零层。同图同波，保留原格子、技能和其余朝向。只看本路漏怪，不推断联防扣血。"
                      "best 先比平均漏数，再比最差一场、零漏场次、改动人数。minimum 是所有种子都不超上限时最少改几人，"
                      "同人数时按上述顺序挑选。by_count 按恰好转几人分组。cases 每行是转向名单和各样本漏数。"
                      "A到D从上到下为引擎行12至9，1到9从左到右为引擎列2至10。",
                engine_commit=engine.commit, rules_revision=RULE_REVISION)


def case_keys(result):
    from .case_conditions import condition_key
    original = {u["name"]: {k: v for k,v in u.items() if k != "auto"} for u in result["board"]}
    return {condition_key([result["stage_id"], result["round_no"], result["wave_seed"], result.get("layers", {}),
                           {**original, **{name: dict(original[name], dir=d) for name,d in turns}}])
            for turns, leaks in result["cases"] if leaks}
