"""One board against distinct actual enemy rosters on the same ordinary round."""
from . import board_codes as codes, lane_board, normal_defense as defense
from .cancellation import check_cancelled
from .case_conditions import condition_key
from .regulation_rules import RULE_REVISION
from .research import check_scale
from .skill_selection import LINEUP_SKILLS


NAME = "plan_lane_waves"
KINDS = "特异 飞行 频次 元素 持续 隐匿 折射 致命 复苏".split()
_FIELDS = defense.TOOL["parameters"]["properties"]
_LIST = {"type": "array", "uniqueItems": True, "minItems": 2, "maxItems": 6}
TOOL = {
    "name": NAME, "type": "function", "strict": False,
    "description": "同一轮不同来敌，哪波最怕、能否提前挪一人通吃、知道来敌后再选站位值多少。"
                   "比较原盘、各波共用的一张棋盘和按波分别摆。不是连打多轮。带入棋盘省略 code、units、stage、layers。"
                   "不改朝向，默认可挪任意一人，move 传空只看原位。2至6波，共最多360场。",
    "parameters": {"type": "object", "additionalProperties": False, "required": ["round_no"],
        "properties": {
            **{k: _FIELDS[k] for k in ("round_no", "stage", "seed", "trials")},
            "board_from": defense._SOURCE, "units": defense._BOARD, "layers": defense._LAYERS,
            "code": {"type": "string", "description": "本地复算可直接给原盘 B1 或 B2 码。"},
            "kinds": dict(_LIST, items={"type": "string", "enum": KINDS},
                          description="各挑一波实际出现指定特训敌人的样例。与 wave_seeds、wave_count 三选一。"),
            "wave_seeds": dict(_LIST, items={"type": "integer", "minimum": 1, "maximum": 2147483647},
                               description="按指定开局种子复算，实际出怪的种类和数量须有差别。"),
            "wave_count": {"type": "integer", "minimum": 2, "maximum": 6,
                           "description": "没有指定敌种或波次种子时，按实际出怪去重取前几波，默认3。"},
            "move": {"type": "array", "items": {"type": "string"}, "uniqueItems": True, "maxItems": 8,
                     "description": "只挪名单中一人到空格，默认全员可选，空列表只比原位。"},
            "max_leaks": {"type": "integer", "minimum": 0, "maximum": 999, "description": "每场最多漏几只，默认零。"},
        }},
}
apply_question = lane_board.apply_question


def _settings(args, preferences, choices, *, min_waves=2):
    if not isinstance(args, dict) or args.keys() - TOOL["parameters"]["properties"].keys():
        raise ValueError("只比较同一轮不同来敌。指定几波请用 wave_seeds，战斗种子另给 seed。")
    seed, _, trials = defense.round_settings(args)
    stage, units, layers = lane_board.read(args, preferences, choices)
    names = [u["name"] for u in units]
    move = args.get("move", names)
    if (not isinstance(move, list) or len(move) > len(names) or not all(n in names for n in move)
            or len(set(move)) != len(move)):
        raise ValueError("请只列本路允许挪动的人名，不要重复。只看原位填空列表。")
    target = args.get("max_leaks", 0)
    if not defense._int(target, 0, 999):
        raise ValueError("每场漏怪上限请给0至999的整数。")
    select = wave_selection(args, min_waves=min_waves)
    payload = dict(round_no=args["round_no"], lane=True, cross_wave=True, units=units, layers=layers,
                   seed=seed, trials=trials, move=move, lineup_skills=LINEUP_SKILLS)
    if stage is not None:
        payload["stage"] = stage
    return payload, select, target


def wave_selection(args, *, min_waves=2):
    if len({"kinds","wave_seeds","wave_count"} & args.keys()) > 1:
        raise ValueError("指定特训敌种、指定波次种子和自动选几波，只用一种选法。")
    select = {"count": args.get("wave_count", 3)}
    if "kinds" in args or "wave_seeds" in args:
        typed = "kinds" in args
        values = args["kinds" if typed else "wave_seeds"]
        if (not isinstance(values,list) or not min_waves <= len(values) <= 6
                or not all(v in KINDS if typed else defense._int(v,1,2**31-1) for v in values)
                or len(set(values)) != len(values)):
            raise ValueError(f"请给{min_waves}至6种不同的特训敌种，或{min_waves}至6个不同的波次种子。")
        select = {"kinds" if typed else "seeds": values, "count": len(values)}
    if not defense._int(select["count"], min_waves, 6):
        raise ValueError(f"请选{min_waves}至6波来敌。")
    return select


def _preview(engine, payload, select):
    found = defense.simulate(engine, dict(payload, find_waves=select))
    stage, waves = found["stage"], found["waves"]
    seeds = [w["wave_seed"] for w in waves]
    rosters = {tuple(sorted((f["key"],f["count"]) for f in w["foes"])) for w in waves}
    if (stage not in defense.STAGES or stage != payload.get("stage",stage) or len(waves) != select["count"]
            or len(set(seeds)) != len(waves) or len(rosters) != len(waves) or () in rosters
            or ("seeds" in select and select["seeds"] != seeds)
            or ("kinds" in select and select["kinds"] != [w["kind"] for w in waves])
            or any(w["featured"] and w["featured"] not in {f["name"] for f in w["foes"]} for w in waves)):
        raise ValueError("地图、来敌或种子不匹配，无法比较。")
    return stage, waves, found["layout"]


def _measure(engine, payload, layout, waves, seeds):
    moves = layout["moves"]
    size = max(1, 72 // len(seeds))
    rows = [[] for _ in waves]
    # Flatten the grid in wave order, then split each batch at wave boundaries.
    for offset in range(0, len(waves)*len(moves), size):
        check_cancelled()
        stop = min(offset+size, len(waves)*len(moves))
        parts = []
        while offset < stop:
            index, first = divmod(offset, len(moves))
            last = min(first+stop-offset, len(moves))
            parts.append(dict(wave_seed=waves[index]["wave_seed"], first=first, last=last))
            offset += last-first
        traces = defense.simulate(engine, dict(payload, expected=len(moves), cross_batch=parts))["traces"]
        if len(traces) != len(parts):
            raise ValueError("返回的波次数量不符。")
        for obs, part in zip(traces, parts, strict=True):
            index = next(i for i,w in enumerate(waves) if w["wave_seed"] == part["wave_seed"])
            wave = waves[index]
            if (obs["roster"] != wave or obs["wave"] != wave["template"] or obs["seconds"] != wave["seconds"]
                    or any(obs[k] != layout[k] for k in ("stage_id","board","moves","tiles"))
                    or [c["move"] for c in obs["cases"]] != moves[part["first"]:part["last"]]):
                raise ValueError("不同波的原盘、落点或实际来敌与预检不符，不合并排名。")
            for case in obs["cases"]:
                runs = case["runs"]
                if ([r["seed"] for r in runs] != seeds or
                        any(type(r["leaks"]) is not int or r["leaks"] < 0 for r in runs)):
                    raise ValueError("战斗样本有缺失，不合并排名。")
                rows[index].append([r["leaks"] for r in runs])
    return rows


def _score(leaks):
    return max(leaks), sum(leaks), -leaks.count(0)


def _rank(stage, board, layers, moves, waves, results, target):
    start = {u["name"]: codes.cell(u) for u in board}
    positions = range(len(moves))
    together = [[x for group in results for x in group[i]] for i in positions]
    fixed = min(positions, key=lambda i: _score(together[i]))

    def describe(i, leaks):
        m = moves[i]
        lineup = [dict(u, **m) if m and u["name"] == m["name"] else u for u in board]
        token = (codes.encode(stage, lineup, layers)
                 if len(board)*5 + sum(bool(x) for x in layers.values())*2 <= 56 else None)
        return dict(name=m["name"] if m else None, cell=codes.cell(m) if m else None,
                    origin=start[m["name"]] if m else None, code=token, leaks=leaks,
                    worst=max(leaks), total=sum(leaks), passed=max(leaks) <= target)

    details = []
    for wave, rows in zip(waves, results, strict=True):
        chosen = min(positions, key=lambda i: _score(rows[i]))
        details.append(dict(**wave, original=rows[0], fixed=rows[fixed], best=describe(chosen, rows[chosen]),
                            gap=max(rows[fixed]) - max(rows[chosen]),
                            tied=sum(_score(row) == _score(rows[chosen]) for row in rows)))
    best = describe(fixed, together[fixed])
    return dict(original=describe(0, together[0]), best=best, waves=details,
                tied=sum(_score(row) == _score(together[fixed]) for row in together),
                passed=sum(max(row) <= target for row in together),
                adaptive_pass=all(w["best"]["passed"] for w in details),
                hardest=[w["wave_seed"] for w in details if max(w["fixed"]) == best["worst"]],
                cases=[[m["name"] if m else None, codes.cell(m) if m else None, row]
                       for m,row in zip(moves,together,strict=True)])


def run(engine, arguments, *, skill_preferences=None, player_skills=None):
    payload, select, target = _settings(arguments, skill_preferences, player_skills)
    stage, waves, layout = _preview(engine, payload, select)
    setup = dict(payload, stage=stage)
    moves, board = layout["moves"], layout["board"]
    keys = [(m["name"], m["row"], m["col"]) for m in moves if m]
    if (not moves or moves[0] is not None or len(set(keys)) != len(moves)-1
            or layout["stage_id"] != f"act3autochess_m{stage:02}" or layout["roster"] != waves[0]):
        raise ValueError("原盘、波次或换位清单不符。")
    trials, first = payload["trials"], payload["seed"]
    seeds = list(range(first, first + trials))
    planned = len(moves) * len(waves) * trials
    if planned > 360:
        raise ValueError(f"含原位{len(moves)}种站位，{len(waves)}波各试{trials}场共{planned}场，超过360场。"
                         "请缩小可移动名单、减少波数或每波场次。")
    check_scale(planned, max(w["seconds"] for w in waves))
    results = _measure(engine, setup, layout, waves, seeds)
    ranked = _rank(stage, board, payload["layers"], moves, waves, results, target)
    return dict(**ranked, board=board, stage=layout["stage"], stage_id=layout["stage_id"],
                round_no=setup["round_no"], layers=payload["layers"], considered=payload["move"],
                auto_stage="stage" not in payload, max_leaks=target, selection=select,
                trials=trials, seeds=seeds, count=len(moves), simulations=planned,
                engine_commit=engine.commit, rules_revision=RULE_REVISION,
                scope="同图同轮独立试打，满练无机变，只看本路漏数。不推断出现概率、连续轮结算或联防后扣血。"
                      "未给地图按首波选图。未给波次种子时在1至96中按实际敌人种类与数量去重，按类取首个特训敌人实际登场样例。"
                      "original 为原位，best 为同一张棋盘，先比最差一场、总漏数、零漏次数，全同优先原位。"
                      "passed 是各场都达标的站位数。每波 fixed 为共用棋盘，波内 best 为提前知道该波时从原盘单独选位，"
                      "gap 是两者最差场的漏数差。adaptive_pass 表示逐波另摆都能达标。hardest 为共用棋盘最差波次种子。"
                      "cases 依次是姓名、落点和按波次再按战斗种子顺序展开的各场漏数。code 空表示层数超出容量。")


def case_keys(result):
    base = [result["stage_id"], result["round_no"], result["layers"],
            [{k:v for k,v in u.items() if k != "auto"} for u in result["board"]]]
    return {condition_key([*base, w["wave_seed"], n, cell])
            for w in result["waves"] for n,cell,leaks in result["cases"] if leaks}
