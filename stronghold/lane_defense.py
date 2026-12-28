"""One ordinary lane. Audit actual returns and compare every legal one-piece relocation."""
from . import normal_defense as ordinary
from .regulation_rules import RULE_REVISION
from .research import check_scale
from .skill_selection import LINEUP_SKILLS


NAME = "run_lane_defense"
_FIELDS = ordinary.TOOL["parameters"]["properties"]
TOOL = {
    "name": NAME, "type": "function", "strict": False,
    "description": "联合终极第1至13轮，单看已知一路。实测本路漏怪、倒地、冷却、等费、回场和离场期间漏数。"
                   "看漏了谁、剩血、冲线还是超时、差几段伤害，开 review_leaks。"
                   "想少漏时用 move 枚举至多一人挪到空格，保持朝向及其余人位置。含不动。自动站位按名单顺序。"
                   "常驻干员，默认初始、满练、无装备、机变或历史层数。未算队友联防，不能当作最终扣血。",
    "parameters": {
        "type": "object", "additionalProperties": False, "required": ["round_no", "units"],
        "properties": {
            **{k: _FIELDS[k] for k in ("round_no", "stage", "seed", "wave_seed", "trials")},
            "board_from": ordinary._SOURCE,
            "units": ordinary._BOARD, "layers": ordinary._LAYERS,
            "review_leaks": {"type": "boolean", "description": "只复盘原位。逐场统计冲线和超时，首个漏怪种子逐只列出时间、剩血、最后实扣和当时倒地的人。"},
            "move": {"type": "array", "items": {"type": "string"}, "uniqueItems": True,
                     "description": "可挪动的人选名单，只挪其中一人。全员可选就填全队。不填只看原位。总计至多240场。"},
        },
    },
}


def _payload(arguments, preferences, choices):
    if not isinstance(arguments, dict) or arguments.keys() - TOOL["parameters"]["properties"].keys():
        raise ValueError("只算给定的一路，需轮数及上场名单。双人结算请用 run_normal_defense。")
    seed, wave_seed, trials = ordinary.round_settings(arguments)
    if type(arguments.get("review_leaks", False)) is not bool:
        raise ValueError("review_leaks 只能填布尔值。")
    units = ordinary._board(arguments.get("units"), preferences, choices)
    roster = {u["name"] for u in units}
    move = arguments.get("move", [])
    if (not isinstance(move, list) or len(move) > len(units) or not all(isinstance(k, str) and k in roster for k in move)
            or len(set(move)) != len(move)):
        raise ValueError("想尝试换位，请列出本路允许挪动的干员名，不能重复。")
    layers = ordinary.board_loadout.validate_layers(arguments.get("layers", {}))
    return dict(arguments, layers=layers, lane=True, seed=seed, wave_seed=wave_seed, trials=trials,
                move=move, units=units, lineup_skills=LINEUP_SKILLS)


def _scores(case):
    misses = [r["leaks"] for r in case["runs"]]
    return sum(misses), max(misses), -misses.count(0)


def _summary(case):
    runs = case["runs"]
    total, worst, neg_clear = _scores(case)
    by_name = {}
    for r in runs:
        for event in r["exits"]:
            name = event["name"]
            row = by_name.setdefault(name, dict(exits=0, returned=0, wait_dp=0, short_games=set()))
            row["exits"] += 1
            row["returned"] += event["returned"] is not None
            row["wait_dp"] += event["wait_dp"]
            if event["wait_dp"]:
                row["short_games"].add(r["seed"])
    for row in by_name.values():
        row["wait_dp"] = round(row["wait_dp"], 3)
        row["short_games"] = len(row["short_games"])
    return dict(move=case["move"], mean_leaks=total / len(runs), worst=worst, no_leak=-neg_clear,
                leaks=[r["leaks"] for r in runs], exits_by_name=by_name, first_game=runs[0])


def _review(runs):
    samples, by_enemy = [], {}
    detail = None
    for run in runs:
        events = run.pop("events")
        if len(events) != run["leaks"] or any(e["cause"] not in ("goal", "timeout") for e in events):
            raise ValueError("漏怪明细与结算不符。")
        goals = sum(e["cause"] == "goal" for e in events)
        samples.append(dict(seed=run["seed"], goal=goals, timeout=len(events)-goals))
        if events and detail is None:
            detail = dict(seed=run["seed"], events=events)
        for e in events:
            row = by_enemy.setdefault(e["key"], dict(enemy=e["enemy"], goal=0, timeout=0, seeds=set()))
            row[e["cause"]] += 1
            row["seeds"].add(run["seed"])
    for row in by_enemy.values():
        row["seeds"] = sorted(row["seeds"])
    return dict(samples=samples, by_enemy=by_enemy, detail=detail,
                scope="仅原位。goal 为到终点，timeout 为超时仍在场。按各敌种累计，detail 只列首个有漏怪的种子，"
                      "同秒无先后结论。at 为战斗秒，down 为当时倒地名单，不能推断因果。"
                      "last 为最后一次归我方的实扣生命。count 是实扣段数，非攻击次数。空值仅表示没记录到我方实扣。"
                      "equivalent 假设每段仍实扣同样的血量，按剩血向上取整，不保证有出手机会或能击杀。")


def _rank(result, payload):
    cases, moves = result.pop("cases"), result.pop("moves")
    seeds = list(range(payload["seed"], payload["seed"] + payload["trials"]))
    if (not cases or moves[0] is not None or [c["move"] for c in cases] != moves
            or any([r["seed"] for r in c["runs"]] != seeds for c in cases)):
        raise ValueError("换位或种子有缺失，本次不排名。")
    if payload.get("review_leaks"):
        result["leak_review"] = _review(cases[0]["runs"])
    ranked = sorted(cases, key=_scores)
    first = ranked[0]
    tied = [c["move"] for c in ranked if _scores(c) == _scores(first)]
    # Stable sort keeps the original position first when all three measures tie.
    result.update(round_no=payload["round_no"], wave_seed=payload["wave_seed"], seeds=seeds,
                  layers=payload.get("layers", {}),
                  trials=len(seeds), auto_stage="stage" not in payload, considered=payload["move"],
                  count=len(cases), simulations=len(seeds) * len(cases),
                  original=_summary(cases[0]), best=_summary(first) if first["move"] else None,
                  tied=len(tied), examples=tied[:6],
                  order="先少漏，再比最差一场，仍同分选零漏场次多的。完全相同优先原位。",
                  alternatives=[[c["move"]["name"], c["move"]["row"], c["move"]["col"],
                                 [r["leaks"] for r in c["runs"]]] for c in ranked if c["move"]],
                  scope="社区引擎本路样例，满练、无机变，未给装备和已有层数按空装及零层，不推断购买或联防后扣血。"
                        "离场时间仅列首个种子，单位战斗秒。按名字汇总所有种子。离场期间漏怪会重叠，不能相加或据此认定原因。"
                        "alternatives 每行依次为姓名、行、列、各战斗种子漏数，best 为空表示留原位。",
                  rules_revision=RULE_REVISION)
    return result


def run(engine, arguments, *, skill_preferences=None, player_skills=None):
    payload = _payload(arguments, skill_preferences, player_skills)
    if payload["move"]:
        layout = ordinary.simulate(engine, dict(payload, layout_only=True))
        expected, limit = len(layout["moves"]), layout["seconds"]
    else:
        expected, limit = 1, 230
    planned = expected * payload["trials"]
    if planned > 240:
        raise ValueError(f"含原位共{expected}种站位，合计{planned}场。请将 trials 降到{240 // expected}或缩小候选名单。")
    check_scale(planned, limit)
    data = ordinary.simulate(engine, dict(payload, expected=expected))
    if payload["move"] and any(layout[key] != data[key] for key in layout):
        raise ValueError("实际试打与预检的棋盘不符，结果未采用。")
    return dict(_rank(data, payload), engine_commit=engine.commit)


def case_keys(result):
    from .case_conditions import condition_key
    board = {u["name"]: {k: v for k, v in u.items() if k != "auto"} for u in result["board"]}

    def key(positions):
        return condition_key([result["stage_id"], result["round_no"], result["wave_seed"], result.get("layers", {}), positions])

    return {key(board)} | {
        key({**board, name: dict(board[name], row=row, col=col)})
        for name, row, col, leaks in result["alternatives"] if leaks
    }
