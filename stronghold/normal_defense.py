"""Run two to four supplied ordinary boards through the isolated co-op match engine."""
from contextlib import ExitStack
from dataclasses import dataclass
from math import ceil
from pathlib import Path
import re

from . import board_codes, board_loadout, gear_picks

from .battle_clock import BOSS_FPS, BOSS_SPEED, COUNTDOWN, MAX_WINDOW, NORMAL_FPS
from .local_execution import run_isolated
from .regulation_rules import RULE_REVISION, regulation_mounts
from .reinforcements import REINFORCEMENTS
from .research import check_scale
from .skill_selection import LINEUP_SKILLS, player_skill_choices


NAME = "run_normal_defense"
SEATS = dict(zip("abcd", "甲乙丙丁"))
STAGES = [2, 3, 4, 5, 6, 9, 10, 11, 12]
DIRECTIONS = ["UP", "RIGHT", "DOWN", "LEFT"]
_INT = {"type": "integer"}
_TEXT = {"type": "string"}
_SOURCE = {"type": "string", "enum": ["a","b","c","d"],
           "description": "提问带入多份棋盘码时，本次单路取哪一盘，分别调用比较。只带一盘则省略。"}
_LAYERS = {"type": "object", "additionalProperties": dict(_INT, minimum=0, maximum=999),
           "description": "本轮点准备前已有的固定层数，按盟约全名列出，未给为零。"}
_TEAM_LAYERS = {"type": "object", "additionalProperties": False, "properties": {k:_LAYERS for k in SEATS},
                "description": "各队点准备前已有的固定层数，按座次、盟约全名列出。"}
_UNIT = {"type": "object", "additionalProperties": False, "required": ["name"], "properties": {
    "name": _TEXT, "elite": {"type": "boolean"}, "skill": dict(_INT, minimum=1, maximum=3),
    "row": dict(_INT, minimum=9, maximum=12), "col": dict(_INT, minimum=2, maximum=10),
    "items": dict(gear_picks._ITEMS, maxItems=2),
    "dir": {"type": "string", "enum": DIRECTIONS},
}}
_BOARD = {"type": "array", "minItems": 1, "maxItems": 8, "items": _UNIT}
_PLAN = {"type": "object", "additionalProperties": False, "required": ["label", "a", "b"],
         "properties": {"label": _TEXT, **{k: _BOARD for k in SEATS}}}
TOOL = {
    "name": NAME, "type": "function", "strict": False,
    "description": "终极模拟第1–13普通轮，二至四人合作。按座次用 a、b、c、d 给出甲乙丙丁现成棋盘。实跑本路、联防选人、各路扣血和完美。"
                   "第13轮可用 continue_to 原盘续打指定第14轮领袖，计入出局和准备效果。"
                   "同图同波至多4组，每组1–12种子，方案数×种子数×(路数+1)≤72。默认初始、空装、满练、已有层数为零。"
                   "不验获取，不带机变、自选、额外召唤物布置。坐标为引擎行列，须成对，省略按名单自动摆位，默认向右。",
    "parameters": {"type": "object", "additionalProperties": False, "required": ["round_no", "plans"],
                   "properties": {
                       "round_no": dict(_INT, minimum=1, maximum=13),
                       "stage": dict(_INT, enum=STAGES, description="战场编号，省略用波次种子抽出的样例图。"),
                       "seed": dict(_INT, description="战斗起始种子，默认1。"),
                       "wave_seed": dict(_INT, description="固定地图和波次的开局种子，默认与首个战斗种子相同。"),
                       "trials": dict(_INT, minimum=1, maximum=12),
                       "layers": _TEAM_LAYERS,
                       "continue_to": dict(_TEXT, description="只从第13轮接一位第14轮领袖，如矩兽。按剩余生命续战，不买卖换装。"
                                          "方案数×种子数×领袖场地数≤12，三四队按两场计。"),
                       "pairs": {"type":"array", "items":_TEXT, "minItems":1, "maxItems":2,
                                 "description":'仅续战。假设全员存活时的分场，每场先左后右，如["ac","bd"]。'
                                                '有出局则保留完整场，余者按输入顺序再组。省略按每局种子抽配。'},
                       "life": {"type": "object", "required": ["a", "b"], "additionalProperties": False,
                                "properties": {k: _INT for k in SEATS}, "description": "各自开打前生命，传入时列齐每路，默认各20。"},
                       "plans": {"type": "array", "minItems": 1, "maxItems": 4, "items": _PLAN},
                   }},
}


def _int(value, lo, hi):
    return type(value) is int and lo <= value <= hi


def _name(value):
    return isinstance(value, str) and value == value.strip() and 0 < len(value) <= 32 and value.isprintable()


def _board(roster, preferences, choices):
    if not isinstance(roster, list) or not 1 <= len(roster) <= 8:
        raise ValueError("每路给一至八名上场干员。")
    names, positions, board = set(), set(), []
    for unit in roster:
        if (not isinstance(unit, dict) or unit.keys() - _UNIT["properties"].keys()
                or not _name(name := unit.get("name")) or name in names):
            raise ValueError("每路用不重名的常驻干员，核对装备、格子和技能字段。")
        if name in REINFORCEMENTS:
            raise ValueError(f"{name}为自选外援，棋盘试打暂时只支持常驻干员，请勿自行删人重算。")
        names.add(name)
        if (type(unit.get("elite", False)) is not bool or unit.get("dir", "RIGHT") not in DIRECTIONS
                or not _int(unit.get("skill", 1), 1, 3)):
            raise ValueError(f"请核对{name}的精锐、技能档位与朝向。")
        if "row" in unit or "col" in unit:
            pos = unit.get("row"), unit.get("col")
            if not _int(pos[0], 9, 12) or not _int(pos[1], 2, 10) or pos in positions:
                raise ValueError("站位须给行9–12、列2–10，同路不能占同一格。")
            positions.add(pos)
        u = {"elite": False, "dir": "RIGHT", **unit}
        if "items" in unit:
            items = board_loadout.equipment(unit["items"])
            if items:
                u["items"] = items
            else:
                u.pop("items")
        selected = (choices or {}).get(name) or (preferences or {}).get(name)
        if selected:
            if "skill" in u and u["skill"] not in selected and choices is not None:
                raise ValueError(f"{name}的技能与提问或群设置不符，请核对后再算。")
            if "skill" not in u and len((choices or {}).get(name, ())) > 1:
                raise ValueError(f"请给{name}的每种技能分别安排试打方案。")
            u.setdefault("skill", selected[0])
        elif choices is not None and name in LINEUP_SKILLS:
            u.pop("skill", None)  # Match counts active cores on each actual board.
        board.append(u)
    board_loadout.validate_gear(board)
    return board


def team_layers(args, seats):
    layers = args.get("layers", {})
    if not isinstance(layers, dict) or not layers.keys() <= set(seats):
        raise ValueError("请按实际座次列出各人已有的固定层数。")
    for fields in layers.values():
        board_loadout.validate_layers(fields)
    return layers


def round_settings(args):
    if "board_from" in args:
        raise ValueError("board_from 只在带入棋盘码的提问中使用，本地复算请列出实际棋盘和层数。")
    seed, trials = args.get("seed", 1), args.get("trials", 1)
    wave_seed = args.get("wave_seed", seed)
    if not _int(args.get("round_no"), 1, 13):
        raise ValueError("终极模拟的普通轮为第1至13轮，领袖战和隐秘核心另算。")
    if "stage" in args and (type(args["stage"]) is not int or args["stage"] not in STAGES):
        raise ValueError("请给当前终极模拟的战场编号。")
    if not _int(seed, 1, 2**31-1) or not _int(wave_seed, 1, 2**31-1) or not _int(trials, 1, 12):
        raise ValueError("请给正整数种子和1至12个战斗样本。")
    return seed, wave_seed, trials


@dataclass(frozen=True)
class BoardSkills:
    sides: dict


def resolve_layers(arguments, aliases):
    if isinstance(layers := arguments.get("layers"), dict):
        for k, row in layers.items():
            if isinstance(row, dict):
                resolved = {aliases.name_for_tool(name, kind="alliance"): value for name, value in row.items()}
                if len(resolved) != len(row):
                    raise ValueError("同一队的同一盟约给了两次层数，请核对。")
                layers[k] = resolved


def board_skills(boards, choices, question, aliases):
    explicit = {name for _, units, _ in boards.values() for name, u in units.items() if "skill" in u}
    scoped = {}
    shared = {k: v for k, v in (choices or {}).items() if k not in explicit}
    if question and aliases:
        # Read the player's own text separately from the expanded board lines.
        text = "\n".join(line for line in question.splitlines()
                         if not re.match(r"^(?:[甲乙丙丁]队|本题)(?:普通轮战场|干员为)", line))
        if explicit:
            direct = player_skill_choices(text, aliases)
            shared.update({k: v for k, v in direct.items() if k in explicit})
        parts = {label: [] for label in SEATS.values()}
        for clause in re.split(r"[，,。？！?!；;\n]", text):
            if m := re.match(r"\s*(?:让|把)?([甲乙丙丁])(?:队|路)?(?:的)?(.+)", clause):
                parts[m[1]].append(m[2])
        for seat, clauses in parts.items():
            if clauses:
                scoped[seat] = player_skill_choices("，".join(clauses), aliases)
                for name in scoped[seat]:
                    shared.pop(name, None)
    return {key:{**shared, **scoped.get(label, {})} for key,label in SEATS.items()}


def apply_boards(arguments, boards, choices, *, question="", aliases=None):
    # Do not let an explicit skill from one seat's board or clause set the
    # default on another seat with the same operator.
    plans = arguments.get("plans")
    if not isinstance(plans, list):
        raise ValueError("请按方案列出各路棋盘。")
    if board_codes.PARTY_CONTEXT in question:
        tail = question.rsplit(board_codes.PARTY_CONTEXT, 1)[1]
        labels = re.findall(r"^([甲乙丙丁])队(?:干员为|普通轮战场)", tail, re.M)
        if labels and any(not isinstance(p, dict) or set(p).intersection(SEATS) != set("abcd"[:len(labels)])
                          for p in plans):
            raise ValueError(f"这次联防带入了{len(labels)}路，每个方案须按座次列全。")
    skills = board_skills(boards, choices, question, aliases)
    sides = {}
    for key, label in SEATS.items():
        board = boards.get(label+"队") or (boards.get("本题") if key == "a" else None)
        groups = [p.get(key) for p in plans if isinstance(p, dict)]
        sides[key] = board_codes.fill_defaults(arguments, groups, board, skills[key], seat=key)
    return BoardSkills(sides)


def _payload(args, preferences, choices):
    if not isinstance(args, dict) or args.keys() - TOOL["parameters"]["properties"].keys():
        raise ValueError("普通轮只支持指定二至四路棋盘、战场、回合、生命和种子。")
    seed, wave_seed, trials = round_settings(args)
    plans = args.get("plans")
    if not isinstance(plans, list) or not 1 <= len(plans) <= 4 or not isinstance(plans[0], dict):
        raise ValueError("请给一至四组方案。")
    seats = "abcd" if "d" in plans[0] else "abc" if "c" in plans[0] else "ab"
    if len(plans)*trials*(1+len(seats)) > 72:
        raise ValueError("含联防至多72场，请减少方案或种子数。")
    life = args.get("life", dict.fromkeys(seats,20))
    if not isinstance(life, dict) or life.keys() != set(seats) or not all(_int(x, 1, 999) for x in life.values()):
        raise ValueError("请按座次给齐各路开打前的剩余生命正整数。")
    life = {k: life[k] for k in seats}
    extra = {}
    if "continue_to" in args:
        if args["round_no"] != 13 or not _name(args["continue_to"]):
            raise ValueError("从第13轮联防续打，请给一位第14轮领袖名。")
        if sum(life.values()) > int(MAX_WINDOW / BOSS_SPEED - COUNTDOWN):
            raise ValueError("续打领袖战时，请把开局总生命控制在280以内。")
        if len(plans)*trials*((len(seats)+1)//2) > 12:
            raise ValueError("续战至多12块领袖场地，请减少方案或战斗种子。")
        extra["final_assault"] = dict(normal_fps=NORMAL_FPS, fps=BOSS_FPS, speed=BOSS_SPEED, countdown=COUNTDOWN)
    if "pairs" in args:
        pairs = args["pairs"]
        if (not extra or not isinstance(pairs, list) or any(not isinstance(pair, str) for pair in pairs)
                or list(map(len,pairs)) != [len(seats[i:i+2]) for i in range(0,len(seats),2)]
                or sorted("".join(pairs)) != list(seats)):
            raise ValueError("仅续战时可给领袖配对，请按原座次列全，每场先左后右，落单者列最后。")
    checked, labels = [], set()
    for plan in plans:
        if (not isinstance(plan, dict) or plan.keys() != {"label", *seats}
                or not _name(plan["label"]) or plan["label"] in labels):
            raise ValueError("请给不同的简短方案名，按座次从甲队起连续列出，各方案队数一致。")
        labels.add(plan["label"])
        checked.append(dict(label=plan["label"], **{
            k: _board(plan[k], preferences, choices.sides[k] if isinstance(choices, BoardSkills) else choices)
            for k in seats}))
    return dict(args, seed=seed, wave_seed=wave_seed, trials=trials, life=life, plans=checked,
                layers=team_layers(args, seats), lineup_skills=LINEUP_SKILLS, **extra)


def _multi_sample(row, cap, life):
    perfect = {k for k in life if not row[k]["leaks"] and row[k]["perfect"]}
    missed = {k for k in life if row[k]["leaks"]}
    candidates = row["candidates"]
    if candidates.keys() != perfect:
        raise ValueError("联防候选与本路完美记录不符。")

    def priority(k, order):
        c = candidates[k]
        return -c["units"], -int(c["active"]), -c["layers"] if order else 0, -c["standing"], k

    chosen = sorted(perfect, key=lambda k: priority(k, False))[:2] if missed else []
    helpers = sorted(chosen, key=lambda k: priority(k, True))
    source = row["by_source"]
    if (helpers != row["helpers"] or (not helpers and (source is not None or row["through"] is not None))
            or helpers and (not isinstance(source,dict) or source.keys() != missed
                            or not all(_int(n,0,row[k]["leaks"]) for k,n in source.items())
                            or sum(source.values()) != row["through"])):
        raise ValueError("联防参与人、剩余敌人来源或总数不符。")
    for k in life:
        side = row[k]
        charge = source.get(k,0) if helpers else side["leaks"]
        if side["loss"] != min(cap,charge):
            raise ValueError("联防分路扣血不符。")
        side["remaining"] = max(0,life[k]-side["loss"])


def _summarize(plan, cap, life):
    samples = plan["samples"]
    for row in samples:
        if len(life) > 2:
            _multi_sample(row,cap,life)
            continue
        helper = next((k for k, peer in (("a", "b"), ("b", "a")) if row[k]["perfect"] and row[peer]["leaks"]), None)
        through = row["through"]
        if (row["helper"] != helper or (through is not None) != bool(helper)
                or helper and not _int(through, 0, row["a"]["leaks"] + row["b"]["leaks"])):
            raise ValueError("联防与本路漏怪记录不符，未采用该批结果。")
        for k in ("a", "b"):
            side = row[k]
            charge = through if helper and k != helper else side["leaks"]
            if side["loss"] != min(cap, charge):
                raise ValueError("联防结算与扣血上限不符，未采用该批结果。")
            side["remaining"] = max(0, life[k] - side["loss"])
    plan["no_loss"] = sum(all(not r[k]["loss"] for k in life) for r in samples)
    plan["both_alive" if len(life)==2 else "all_alive"] = sum(all(r[k]["remaining"] > 0 for k in life) for r in samples)
    if len(life) > 2:
        plan["helped"] = {k: sum(k in r["helpers"] for r in samples) for k in life}
        plan["survived"] = {k: sum(r[k]["remaining"] > 0 for r in samples) for k in life}
    plan["rescued_all"] = sum(r["through"] == 0 for r in samples)
    plan["mean_loss"] = {k: sum(r[k]["loss"] for r in samples) / len(samples) for k in life}


def _surviving_pairs(groups, life):
    complete, singles = [], ""
    for group in groups:
        players = "".join(k for k in group if k in life)
        if len(players) == 2:
            complete.append(players)
        else:
            singles += players
    return complete + [singles[i:i+2] for i in range(0, len(singles), 2)]


def _boss_name(name):
    return re.sub(r"^假想敌[：:]", "", name).replace("“", "").replace("”", "")


def _audit_assault(result, options):
    from .coop_assault import _audit

    target = options["continue_to"]
    result.update(continue_to=target, pairs=options.get("pairs"), clock=options["final_assault"])
    if len(result["plans"]) != len(options["plans"]):
        raise ValueError("续战方案数不符。")
    for p, original in zip(result["plans"], options["plans"], strict=True):
        samples = p["samples"]
        if (p["label"] != original["label"] or [row["seed"] for row in samples] !=
                list(range(options["seed"], options["seed"] + options["trials"]))):
            raise ValueError("续战方案或种子不符。")
        p["reached"] = p["wins"] = p["unlocks"] = 0
        for row in samples:
            life = {k: row[k]["remaining"] for k in options["life"] if row[k]["remaining"]}
            scene = row["assault"]
            if bool(life) != (scene is not None):
                raise ValueError("联防后存活队伍与领袖战参战记录不符。")
            if not life:
                continue
            if (scene["stage_id"] != result["stage_id"] or scene["life"] != life
                    or scene["team_lp"] != sum(life.values()) or scene["max_hp"] <= 0
                    or target != scene["boss_id"] and _boss_name(target) != _boss_name(scene["boss"])
                    or sorted("".join(scene["pairs"])) != sorted(life)
                    or list(map(len, scene["pairs"])) != [2]*(len(life)//2) + [1]*(len(life)%2)
                    or len(scene["waves"]) != len(scene["pairs"])
                    or options.get("pairs") and _surviving_pairs(options["pairs"], life) != scene["pairs"]
                    or any(scene[k].keys() != life.keys() for k in ("settled", "start", "active", "inactive"))):
                raise ValueError("续战的领袖、场地、配对、生命或盟约不符。")
            record = dict(samples=[scene["sample"]], active=scene["active"], eligible_layers=scene["eligible_layers"])
            _audit(scene, record, dict(round_no=14, seed=row["seed"], trials=1, life=life, team_lp=scene["team_lp"]))
            scene["missing_layers"] = record["missing_layers"]
            p["reached"] += 1
            p["wins"] += record["wins"]
            p["unlocks"] += record["unlocks"]
    result["scope"] += ("同一局从第13轮接第14轮。只让存活者带着实际剩余生命续战，不买卖、不换人换装或技能。"
                        "settled 和 start 分别是守线结算与下轮休整，开战仅计 active。未指定配对时每个战斗种子另抽。"
                        "reached、wins、unlocks 按原始种子数统计进入领袖战、击杀和进隐藏的场数。")


def simulate(engine, payload):
    tools = Path(__file__).resolve().parents[1] / "tools"
    mounts = {"/node": engine.node, "/engine": engine.root, "/adapter.mjs": tools / "normal_defense.mjs"}
    if payload.get("progress"):
        mounts["/progress.mjs"] = tools / "round_progress.mjs"
    if payload.get("lane"):
        mounts["/lane.mjs"] = tools / "lane_defense.mjs"
    if payload.get("summons"):
        mounts["/summons.mjs"] = tools / "lane_summons.mjs"
    if payload.get("hidden_swaps"):
        mounts["/hidden.mjs"] = tools / "hidden_swaps.mjs"
    elif payload.get("assault") or payload.get("final_assault"):
        mounts["/assault.mjs"] = tools / "coop_assault.mjs"
    with ExitStack() as stack:
        overlay = stack.enter_context(regulation_mounts(engine.root, boss_round=bool(payload.get("assault"))))
        if payload.get("final_assault"):
            mounts["/boss"] = engine.root
            boss = stack.enter_context(regulation_mounts(engine.root, boss_round=True))
            mounts.update({"/boss/" + key.removeprefix("/engine/"): value for key, value in boss.items()})
        result = run_isolated(["/node", "--max-old-space-size=352", "/adapter.mjs"], payload,
                              mounts={**mounts, **overlay}, cpu=50, wall=75, memory=3 * 1024**3,
                              output_limit=6_000_000 if payload.get("lane") or payload.get("hidden_swaps") else 1_000_000)
    if result.get("error"):
        raise ValueError(result["error"])
    return result


def run(engine, arguments, *, skill_preferences=None, player_skills=None):
    payload = _payload(arguments, skill_preferences, player_skills)
    size, games = len(payload["life"]), payload["trials"] * len(payload["plans"])
    fields, duration = size+1, 230
    if payload.get("final_assault"):
        bosses = (size+1)//2
        seconds = ceil((COUNTDOWN + sum(payload["life"].values())) * BOSS_SPEED)
        duration = ceil((duration*fields + bosses*seconds) / (fields+bosses))
        fields += bosses
    check_scale(fields*games, duration)
    result = simulate(engine, payload)
    for plan in result["plans"]:
        _summarize(plan, result["cap"], payload["life"])
    result.update({k: payload[k] for k in ("round_no", "life", "layers", "seed", "wave_seed", "trials")})
    result.update(engine_commit=engine.commit, rules_revision=RULE_REVISION, auto_stage="stage" not in arguments,
                  scope="社区引擎终极模拟样例，同图同波次，按现成棋盘试打。满练默认模组，未填装备或已有层数按空装及零层，无机变或额外召唤物布置。"
                        "不核获取。自动位置按名单找合法格，非最优。漏怪被救回也会断本路完美连胜。零剩余表示此次扣血已达到原生命。")
    if len(payload["life"]) > 2:
        result["scope"] += ("按甲乙丙丁座次。有人漏时从本路完美者中按上场人数（含倒地）、是否开约、站立人数、座次选至多两队。"
                            "两队帮守时再在站立人数前比已开盟约的层数和，helpers 先右后左。开约和层数的优先级为社区引擎假设。"
                            "by_source 按来源列未拦下的只数，尚未按各路封顶。")
    if payload.get("final_assault"):
        _audit_assault(result, payload)
    return result
