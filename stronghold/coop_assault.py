"""Co-op leader rounds, with the actual paired fields sharing HP and life."""
from itertools import permutations
from math import ceil, isclose

from .cancellation import check_cancelled

from . import board_codes, hidden_swaps, normal_defense as defense
from .battle_clock import BOSS_FPS, BOSS_SPEED, COUNTDOWN, DEFAULT_LP, MAX_WINDOW
from .case_conditions import condition_key
from .normal_defense import SEATS, _INT, _TEXT, _int, _name
from .regulation_rules import RULE_REVISION
from .research import check_scale
from .skill_selection import LINEUP_SKILLS

NAME = "run_coop_assault"
_HIDDEN = tuple("胄铳管械茧鳍")
_MAX_LP = int(MAX_WINDOW / BOSS_SPEED - COUNTDOWN)
_PLAN = dict(defense._PLAN, properties={**defense._PLAN["properties"], "hands": hidden_swaps.HANDS})
TOOL = {
    "type": "function", "name": NAME, "strict": False,
    "description": "联合终极第14或15轮，按实际存活的二至四队同步试打领袖，合计场地扣血、加时、个人伤害和第14轮进隐藏资格。"
                   "一组 plans 是全部队友，a到d对应甲到丁，每人一至八名常驻干员，未写默认初始、空装、自动站位向右。"
                   "按准备前现有棋盘、装备和固定层数，不验获取，用各方案内的hands填手牌。不含自选、机变或额外布置。"
                   "通常方案数×种子数×领袖数×场地数≤24，三四人有两场。未知配对要遍历时指定一位领袖和 all_pairings。",
    "parameters": {"type": "object", "additionalProperties": False, "required": ["round_no", "plans"],
        "properties": {
            "round_no": dict(_INT, enum=[14, 15]),
            "boss": dict(_TEXT, description="该轮领袖名，例如矩兽、胄。14轮必填，15轮省略分算六种。"),
            "stage": defense.TOOL["parameters"]["properties"]["stage"],
            "pairs": {"type": "array", "items": _TEXT, "minItems": 1, "maxItems": 2,
                      "description": '实际配对，每场按左、右写一个字符串，如["ac","bd"]或["ba","c"]。省略固定抽一次。'},
            "continue_to": dict(_TEXT, description="只用于第14轮。同一局继续打第15轮，填一位隐秘核心名或全部。"
                                "照常重新抽配，保留剩余生命和真实跨轮状态。不上下人、不买牌、不换装、不换技能。"
                                "与 all_pairings 互斥。两轮都计入24块场地上限。"),
            "all_pairings": {"type":"boolean","description":"没揭晓配对时，遍历搭档、左右和场次。指定单个领袖，与 pairs 互斥。"
                             "两队共2种，三队6种，四队24种。方案数乘种子数分别不超过12、2、1。"},
            "life": dict(defense.TOOL["parameters"]["properties"]["life"],
                         description="仅14轮各人剩余正整数生命，与team_lp二选一。"),
            "team_lp": dict(_INT, minimum=1, maximum=_MAX_LP,
                            description="开战共享总生命，15轮填上轮剩余。未给生命按共40。"),
            "layers": defense._TEAM_LAYERS,
            "seed": dict(_INT, description="战斗种子起点，默认1。"),
            "wave_seed": dict(_INT, description="固定地图、配对和波次的种子，默认与首个战斗种子相同。"),
            "trials": dict(_INT, minimum=1, maximum=8),
            "plans": {"type": "array", "minItems": 1, "maxItems": 4, "items": _PLAN},
        }},
}


def apply_question(arguments, question, aliases):
    for count, text in board_codes.PAIRING_CONTEXT.items():
        if text not in question.splitlines():
            continue
        if ("pairs" in arguments or arguments.setdefault("all_pairings", True) is not True
                or any(not isinstance(p, dict) or set(p).intersection(SEATS) != set("abcd"[:count])
                       for p in arguments.get("plans", []))):
            raise ValueError(f"配对尚未揭晓，请按座次列全{count}队，遍历配对并省略 pairs。")
    for count, text in board_codes.ASSAULT_CONTEXT.items():
        if text not in question.splitlines():
            continue
        seats = "abcd"[:count]
        pairs = [seats[i:i+2] for i in range(0, count, 2)]
        if (arguments.get("all_pairings") or arguments.setdefault("pairs", pairs) != pairs
                or any(not isinstance(p, dict) or set(p).intersection(SEATS) != set(seats)
                       for p in arguments.get("plans", []))):
            raise ValueError(f"已指定{count}队合战，请按原顺序列全队友和配对，先左后右。")
    defense.resolve_layers(arguments, aliases)


def _life(args, seats):
    size = len(seats)
    if "life" in args:
        life = args["life"]
        if (args["round_no"] != 14 or "team_lp" in args or not isinstance(life, dict)
                or life.keys() != set(seats) or any(not _int(v, 1, _MAX_LP) for v in life.values())):
            raise ValueError("各自生命仅在第14轮使用，按座次列全正整数。第15轮请直接填队伍剩余总生命。")
        total = sum(life.values())
    else:
        total = args.get("team_lp", DEFAULT_LP)
        if not _int(total, size if args["round_no"] == 14 else 1, _MAX_LP):
            raise ValueError(f"第14轮总生命不能低于存活人数。共享生命请给1至{_MAX_LP}的整数。")
        # Only the merged pool is used by the combat engine. In round 15 every
        # survivor still fields a board, even if the pool is smaller than the party.
        life = {k: max(1, total // size + (i < total % size)) for i, k in enumerate(seats)}
    if total > _MAX_LP:
        raise ValueError(f"按领袖战时长限制，合计生命最多{_MAX_LP}。")
    return total, {k: life[k] for k in seats}


def _payload(args, preferences, choices):
    if (not isinstance(args, dict) or args.keys() - TOOL["parameters"]["properties"].keys()
            or not _int(args.get("round_no"), 14, 15)):
        raise ValueError("请给第14或15轮联合终极模拟的领袖战条件。")
    if ("boss" in args or args["round_no"] == 14) and not _name(args.get("boss")):
        raise ValueError("请给本轮领袖名，第14轮需要指明领袖。")
    targets = [args["boss"]] if "boss" in args else list(_HIDDEN)
    seed, trials = args.get("seed", 1), args.get("trials", 1)
    wave_seed = args.get("wave_seed", seed)
    if (not _int(seed, 1, 2**31-1) or not _int(wave_seed, 1, 2**31-1) or not _int(trials, 1, 8)
            or "stage" in args and (type(args["stage"]) is not int or args["stage"] not in defense.STAGES)):
        raise ValueError("请核对战场编号、正整数种子和1至8个战斗样本。")
    plans = args.get("plans")
    if not isinstance(plans, list) or not 1 <= len(plans) <= 4 or not isinstance(plans[0], dict):
        raise ValueError("请给一至四套含队友的方案。")
    seats = "abcd" if "d" in plans[0] else "abc" if "c" in plans[0] else "ab"
    groups = [seats[i:i+2] for i in range(0, len(seats), 2)]
    every = args.get("all_pairings",False)
    if type(every) is not bool or every and ("pairs" in args or len(targets)!=1):
        raise ValueError("遍历配对请给一位领袖，不要同时指定已知配对。")
    follow = []
    if "continue_to" in args:
        target = args["continue_to"]
        if every or args["round_no"] != 14 or not _name(target):
            raise ValueError("连续试打从第14轮开始，请给隐秘核心名或全部，首轮固定一组配对。")
        follow = list(_HIDDEN) if target == "全部" else [target]
    rotations = []
    if every:
        for order in permutations(seats):
            rotations.append(["".join(order[i:i+2]) for i in range(0,len(order),2)])
    count = len(groups) * trials * len(plans) * len(targets) * (len(rotations) or 1)
    if follow:
        count *= 2 * len(follow)
        if count > 24:
            raise ValueError("连战每种隐秘核心都要从第14轮打起，合计至多24块场地，请减少方案、种子或领袖。")
    if every and count > (48 if len(seats)==4 else 24):
        raise ValueError("遍历配对时请减少方案或战斗种子。三队至多两组，四队每次一组。")
    if not every and count > 24:
        raise ValueError("每次最多试打24块场地，请分领袖或减少方案和样本。")
    if "pairs" in args:
        pairs = args["pairs"]
        if (not isinstance(pairs, list) or any(not isinstance(g, str) for g in pairs)
                or list(map(len, pairs)) != list(map(len, groups)) or sorted("".join(pairs)) != list(seats)):
            raise ValueError("每队须恰好出现一次，每场先左后右，三人把落单的放最后，如 ab、c。")
    total, life = _life(args, seats)
    layers = defense.team_layers(args, seats)
    labels, checked = set(), []
    for plan in plans:
        if (not isinstance(plan, dict) or (plan.keys() - {"hands"}) != {"label", *seats}
                or not _name(plan["label"]) or plan["label"] in labels):
            raise ValueError("每个方案用不同简短名称，按座次从甲乙起连续列全，队数须一致。")
        labels.add(plan["label"])
        boards = {k: defense._board(plan[k], preferences,
                                    choices.sides[k] if isinstance(choices, defense.BoardSkills) else choices)
                  for k in seats}
        checked.append(dict(label=plan["label"], **boards))
        if "hands" in plan:
            checked[-1]["hands"] = hidden_swaps.checked_hands(boards, plan["hands"])
    return dict(args, assault=True, targets=targets, count=count, follow=follow, pairings=rotations or None, seed=seed, wave_seed=wave_seed, trials=trials,
                plans=checked, life=life, team_lp=total, layers=layers, speed=BOSS_SPEED, fps=BOSS_FPS,
                countdown=COUNTDOWN, lineup_skills=LINEUP_SKILLS)


def _audit(scene, plan, options):
    rows, life = plan["samples"], options["team_lp"]
    gate = scene.get("required")
    if (bool(gate) != (options["round_no"] == 14) or
            [r["seed"] for r in rows] != list(range(options["seed"], options["seed"] + options["trials"]))):
        raise ValueError("领袖战样本或回合条件不一致。")
    if gate:
        layers = sum(sum(bonds.values()) for bonds in plan["active"].values())
        if layers != plan["eligible_layers"]:
            raise ValueError("开战时的激活层数与资格判定记录不一致。")
        plan["missing_layers"] = max(0, gate["layers"] - layers)
    for r in rows:
        fields = r["fields"]
        lost = scene["max_hp"] - r["hp"]
        r["battle_s"] = r["ticks"] / BOSS_FPS
        r["real_s"] = r["battle_s"] / BOSS_SPEED
        r["kill_real_s"] = r["kill_tick"] / BOSS_FPS / BOSS_SPEED if r["kill_tick"] else None
        combat = sum(f["loss"] for f in fields)
        if (r["personal"].keys() != options["life"].keys() or [f["players"] for f in fields] != scene["pairs"]
                or not _int(r["ticks"], 1, MAX_WINDOW * BOSS_FPS + 1)
                or r["won"] and not _int(r["kill_tick"], 1, r["ticks"])
                or r["countdown"] and not (r["hp"] <= r["countdown"]["hp"] <= scene["max_hp"]
                                           and r["life"] <= r["countdown"]["life"] <= life)
                or not isclose(sum(f["damage"] for f in fields), lost, abs_tol=1e-5)
                or not isclose(sum(r["personal"].values()) + r["unassigned"], lost, abs_tol=1e-5)
                or any(f["loss"] != f["leaks"] + f["effects"] for f in fields)
                or r["life"] + combat + r["overtime"] != life
                or r["overtime"] != min(life - combat, max(0, int(r["real_s"]) - COUNTDOWN))
                or (r["countdown"] is None) != (r["real_s"] < COUNTDOWN)
                or not (0 <= r["hp"] <= scene["max_hp"] and 0 <= r["life"] <= life)
                or r["won"] != (r["hp"] == 0) or r["won"] != bool(r["kill_tick"])
                or (not r["won"] and r["life"] != 0)
                or gate and r["hidden"] != (r["won"] and not plan["missing_layers"] and r["life"] >= gate["life"])):
            raise ValueError("共享血量、终场时钟、扣血或隐秘资格与引擎记录不符，未采用样本。")
        r.update(combat_loss=combat, damage=lost)
    plan["wins"] = sum(r["won"] for r in rows)
    if gate:
        plan["unlocks"] = sum(r["hidden"] for r in rows)


def _review(scenes, options):
    """Group whole games. Field order and left/right placement are part of each draw."""
    size = len(options["life"])
    first = scenes[0]
    if ([s["pairs"] for s in scenes] != options["pairings"] or
            any(s.get(k)!=first.get(k) for s in scenes for k in ("waves","required","max_hp","boss_id","stage_id"))):
        raise ValueError("领袖、波次或配对覆盖发生变化。")
    # Check the reference board and its mirror independently for every draw.
    for scene in scenes:
        for plan in scene["plans"]:
            if plan["boards"].keys() != options["life"].keys():
                raise ValueError("参与分场的棋盘不完整。")
            for pair in scene["pairs"]:
                for side, seat in enumerate(pair):
                    for u in plan["boards"][seat]:
                        col, direction = u["col"], u["dir"]
                        if side:
                            col = 20 - col
                            direction = {"LEFT": "RIGHT", "RIGHT": "LEFT"}.get(direction, direction)
                        if u["field"] != dict(row=u["row"]-7, col=col, dir=direction):
                            raise ValueError("分场左右侧与原棋盘的镜像不一致。")

    def layout(plan):
        return {k:[{key:v for key,v in u.items() if key!="field"} for u in board]
                for k,board in plan["boards"].items()}
    def aggregate(games):
        result=dict(total=len(games), wins=sum(g["won"] for g in games),
                    life=[min(g["life"] for g in games),max(g["life"] for g in games)],
                    max_hp_left=max(g["hp"] for g in games))
        if "required" in first:
            result["unlocks"]=sum(g["hidden"] for g in games)
        return result
    plans=[]
    for i,base in enumerate(first["plans"]):
        games,groups=[],{}
        original=layout(base)
        for scene in scenes:
            plan=scene["plans"][i]
            if (layout(plan)!=original or any(plan.get(k)!=base.get(k) for k in
                    ("active","inactive","eligible_layers","hands","label"))):
                raise ValueError("配对之外的棋盘、层数或手牌发生变化，不能合并。")
            pairs=scene["pairs"]
            group=(pairs[0] if size==2 else pairs[1] if size==3 else
                   next(p for p in pairs if "a" in p).replace("a",""))
            for row in plan["samples"]:
                game={k:row[k] for k in ("seed","won","life","hp","overtime","real_s","kill_real_s","hidden") if k in row}
                game.update(pairs=pairs,loss=[f["loss"] for f in row["fields"]])
                games.append(game)
                groups.setdefault(group,[]).append(game)
        if len(groups)!=(2 if size==2 else 3) or any(len(g)*len(groups)!=len(games) for g in groups.values()):
            raise ValueError("每一组的配对或战斗种子未完整覆盖。")
        plans.append(dict(label=base["label"],games=games,**aggregate(games),
                          groups={k:aggregate(groups[k]) for k in sorted(groups)}))
    return dict(size=size,orders=len(scenes),plans=plans,
                scope="两人按左右、三人按落单者、四人按甲的搭档分组。列全场次顺序与左右。"
                      "组内场次计入每个种子，仅为同条件试打覆盖，不是官服过关概率。第15轮重新抽配。")


def _chain(engine, options):
    """Replay one complete match per hidden target, counting the first round just once."""
    first = None
    targets, continuations = [], []
    for target in options["follow"]:
        check_cancelled()
        data = defense.simulate(engine, dict(options, continue_to=target, count=options["count"]//len(options["follow"])))
        scene, = data["encounters"]
        selected = scene.pop("future")
        label = selected["boss"].removeprefix("假想敌：")
        if target not in (label, selected["boss"], selected["boss_id"]) or label not in _HIDDEN or label in targets:
            raise ValueError("后续领袖与要求不符或重复。")
        targets.append(label)
        current = []
        for p in scene["plans"]:
            games = []
            for row in p["samples"]:
                g = row.pop("followup")
                if row["hidden"] != (g is not None):
                    raise ValueError("首轮进隐藏判定和实际续战不符。")
                if g is not None:
                    if (g["team_lp"] != row["life"] or g["boss_id"] != selected["boss_id"]
                            or g["boss"] != selected["boss"] or g["stage_id"] != scene["stage_id"]
                            or list(map(len,g["pairs"])) != list(map(len,scene["pairs"]))
                            or sorted("".join(g["pairs"])) != sorted(options["life"])
                            or any(g[key].keys() != options["life"].keys() for key in ("start", "active", "inactive"))
                            or row["settled"].keys() != options["life"].keys()):
                        raise ValueError("续战的领袖、生命、分场或盟约记录不匹配。")
                    _audit(g, {"samples":[g["sample"]]}, dict(options, round_no=15, seed=row["seed"],
                                                              trials=1, team_lp=row["life"]))
                    if g["cleared"] != g["sample"]["won"]:
                        raise ValueError("隐秘核心通关记录与实战不符。")
                games.append(g)
            current.append(games)
        if first is None:
            first = scene
        elif first != scene:
            raise ValueError("更换隐秘核心影响了第14轮，未合并样本。")
        continuations.append(current)
    for i,plan in enumerate(first["plans"]):
        for j,row in enumerate(plan["samples"]):
            row["followups"] = [runs[i][j] for runs in continuations] if row["hidden"] else []
        plan["clears"] = {target:sum(bool(runs[i][j] and runs[i][j]["cleared"])
                                     for j in range(len(plan["samples"])))
                          for target,runs in zip(targets,continuations,strict=True)}
    return dict(encounters=[first], chain=dict(targets=targets,
                scope="同一局从第14轮打起。第15轮重新抽配，沿用实际余血、战后层数和休整效果。"
                      "两轮用同一套阵容、技能和装备，不买牌或挑奖励。未进隐藏不试打后续。"
                      "clears 按每个目标统计两轮都过的次数，分母是每方案的首轮种子数。"))


def run(engine, arguments, *, skill_preferences=None, player_skills=None):
    options = _payload(arguments, skill_preferences, player_skills)
    check_scale(options["count"], ceil((COUNTDOWN + options["team_lp"]) * BOSS_SPEED))
    draws = options["pairings"]
    if options["follow"]:
        result = _chain(engine, options)
        scenes = result["encounters"]
    elif draws:
        scenes = []
        # Each Node invocation keeps the same per-process cap as a fixed-pair run.
        for start in range(0,len(draws),6):
            check_cancelled()
            part = draws[start:start+6]
            batch = defense.simulate(engine, dict(options,pairings=part,count=options["count"]*len(part)//len(draws)))
            if [s["pairs"] for s in batch["encounters"]] != part:
                raise ValueError("实际分场顺序与指定的完整配对不符。")
            scenes.extend(batch["encounters"])
        result = dict(encounters=scenes)
    else:
        result = defense.simulate(engine, options)
        scenes = result["encounters"]
    if len(scenes) != (len(draws) if draws else len(options["targets"])) or len({s["boss_id"] for s in scenes}) != len(options["targets"]):
        raise ValueError("领袖结果不齐或重复。")
    for scene in scenes:
        if ((not draws and scene["pairs"] != options.get("pairs", scenes[0]["pairs"])) or scene["stage_id"] != scenes[0]["stage_id"]
                or [p["label"] for p in scene["plans"]] != [p["label"] for p in options["plans"]]):
            raise ValueError("配对、战场或试打方案不一致。")
        for plan in scene["plans"]:
            _audit(scene, plan, options)
    if draws:
        result["pair_review"] = _review(scenes,options)
    result.update({k: options[k] for k in ("round_no", "team_lp", "layers", "trials", "seed", "wave_seed", "fps",
                                           "speed", "countdown")})
    return dict(result, engine_commit=engine.commit, rules_revision=RULE_REVISION, life=arguments.get("life"),
                default_lp="life" not in arguments and "team_lp" not in arguments, auto_stage="stage" not in arguments,
                auto_pairs="pairs" not in arguments and not draws,
                scope="社区引擎联合终极样例。按开战存活人数放大共享领袖血量，双人场先左后右，右侧列与左右朝向镜像。"
                      "无托管，120现实秒倒计时后每整秒扣1血，战斗另扣。按本项目20帧、1.5倍计时。"
                      "场地伤害含无个人归属部分，leaks为漏怪实扣生命，effects为其他场内扣血。"
                      "仅第14轮按准备结束时已激活层数、胜负和结算生命判进隐藏。"
                      "不验获取。满练默认模组，未给手牌按无，不含机变、自选、历史装备进度、额外布置或未列层数。自动落位仅为合法示例。")


def model_view(result):
    """Share repeated board details across the six leader results."""
    scenes = result["encounters"]
    if "pair_review" in result:
        return dict(result,encounters=[scenes[0]],encounter_note="仅留第一种分场的完整细节。所有排法见 pair_review 中各方案的 games。")
    if len(scenes) == 1:
        return result
    keys = ("boards", "active", "inactive")
    base = scenes[0]["plans"]
    packed = []
    for scene in scenes[1:]:
        plans = []
        for original, plan in zip(base, scene["plans"], strict=True):
            if all(plan[k] == original[k] for k in keys):
                plan = {k: v for k, v in plan.items() if k not in keys}
                plan["same_boards_and_layers_as"] = scenes[0]["boss"] + " · " + plan["label"]
            plans.append(plan)
        packed.append(dict(scene, plans=plans))
    return dict(result, encounters=[scenes[0], *packed])


def case_keys(result):
    cases = set()
    for scene in result["encounters"]:
        for plan in scene["plans"]:
            if not plan["samples"]:
                continue
            key = [result["round_no"], result["wave_seed"], result["team_lp"], result["layers"],
                   scene["stage_id"], scene["boss_id"], scene["pairs"], plan.get("hands", {}),
                   {k: {u["name"]: {a: b for a, b in u.items() if a != "auto"} for u in units}
                    for k, units in plan["boards"].items()}]
            cases.add(condition_key(key))
            for r in plan["samples"]:
                cases.update(condition_key([*key, g["boss_id"]]) for g in r.get("followups", []))
    return cases
