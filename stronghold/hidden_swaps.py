"""Which existing reserve, if any, recovers enough active layers before the co-op boss?"""
from . import board_codes, board_loadout, normal_defense as defense
from .case_conditions import condition_key
from .normal_defense import SEATS, _INT, _TEXT, _int, _name
from .regulation_rules import RULE_REVISION
from .skill_selection import LINEUP_SKILLS

NAME = "plan_hidden_swaps"


def _by_seat(schema, description):
    return {"type": "object", "additionalProperties": False, "properties": {k: schema for k in SEATS},
            "description": description}


_RESERVE = {"type": "object", "additionalProperties": False, "required": ["name"],
            "properties": {k: defense._UNIT["properties"][k] for k in ("name", "elite", "items")}}
HANDS = _by_seat({"type": "array", "maxItems": 10, "items": _RESERVE},
                 "各人现有手牌干员，按甲乙丙丁填a至d。含不打算换上但计盟约的手牌，不含暂存。")
_NAMES = {"type": "array", "items": _TEXT, "uniqueItems": True}
TOOL = {
    "name": NAME, "type": "function", "strict": False,
    "description": "联合终极第14轮点准备前，算原样和全队只换一人时能计入隐秘核心的层数。"
                   "按给定棋盘和手牌实际互换，核对激活、掉档、休整结束增层。可只填本人和队友确认能计入的合计层数。"
                   "不试打、不推算战中增层。未给层数、装备或手牌按无，同一人手牌与场上限不重名常驻干员。",
    "parameters": {"type": "object", "additionalProperties": False, "required": ["boards"], "properties": {
        "boards": dict(_by_seat(defense._BOARD, "给出一至四人原盘，按a起连续列全。可沿用棋盘码。"), required=["a"]),
        "hands": HANDS,
        "layers": defense._TEAM_LAYERS,
        "keep": _by_seat(_NAMES, "各队不能换下的在场干员。"),
        "candidates": _by_seat(_NAMES, "各队允许上场的手牌名单，省略该队则全试，空名单表示该队不动。"),
        "other_layers": dict(_INT, minimum=0, maximum=99999,
                             description="未列棋盘的其他队友在准备结束时确认能计入的层数合计。不要重复计算已列队友。"),
        "stage": dict(_INT, enum=defense.STAGES, description="已摆好的战场，没指定用图04样例。"),
    }},
}


def checked_hands(boards, hands):
    if not isinstance(hands, dict) or not hands.keys() <= boards.keys():
        raise ValueError("手牌请按已列棋盘的座次给出。")
    result = {}
    for k, board in boards.items():
        raw = hands.get(k, [])
        if (not isinstance(raw, list) or len(raw) > 10
                or any(not isinstance(u, dict) or u.keys() - _RESERVE["properties"].keys() for u in raw)):
            raise ValueError("每队最多十张手牌，只填常驻干员名、精锐和所穿装备。")
        roster, names = [], {u["name"] for u in board}
        for u in raw:
            member = defense._board([u], None, None)[0]
            member.pop("dir")
            if member["name"] in names:
                raise ValueError("同一队的手牌与上场干员暂不支持重名，请保留原始条件。")
            names.add(member["name"])
            roster.append(member)
        board_loadout.validate_gear(board + roster)
        result[k] = roster
    return result


def _selection(raw, lists, default_all):
    if not isinstance(raw, dict) or not raw.keys() <= lists.keys():
        raise ValueError("请按原棋盘的座次给出保护和候选名单。")
    result = {}
    for k, roster in lists.items():
        names = [p["name"] for p in roster]
        values = raw.get(k, names if default_all else [])
        if (not isinstance(values, list) or not all(_name(n) and n in names for n in values)
                or len(set(values)) != len(values)):
            raise ValueError("保护名单只能填本队场上干员，候选只能填本队手牌，不可重复。")
        result[k] = values
    return result


def _payload(args, prefs, skills):
    if not isinstance(args, dict) or args.keys() - TOOL["parameters"]["properties"].keys():
        raise ValueError("只核对第14轮已有棋盘、手牌、固定层数和换人限制。")
    raw = args.get("boards")
    if not isinstance(raw, dict) or not raw or set(raw) != set("abcd"[:len(raw)]):
        raise ValueError("请从甲队起按座次连续给出一至四人的在场名单。")
    stage = args.get("stage", 4)
    if type(stage) is not int or stage not in defense.STAGES:
        raise ValueError("请给联合终极模拟的战场编号。")
    other = args.get("other_layers")
    if "other_layers" in args and (not _int(other, 0, 99999) or len(raw) == 4 and other):
        raise ValueError("只填未列出队友能计入的非负整数层数，四队已齐不可再加。")
    boards = {k: defense._board(raw[k], prefs, skills.sides[k] if isinstance(skills, defense.BoardSkills) else skills)
              for k in SEATS if k in raw}
    hands = checked_hands(boards, args.get("hands", {}))
    keep = _selection(args.get("keep", {}), boards, False)
    candidates = _selection(args.get("candidates", {}), hands, True)
    moves = [dict(side=k, out=u["name"], enter=n) for k in boards for n in candidates[k] for u in boards[k]
             if u["name"] not in keep[k]]
    seats = "".join(boards)
    return dict(boards=boards, hands=hands, keep=keep, candidates=candidates, moves=moves,
                pairs=[seats[i:i+2] for i in range(0,len(seats),2)],
                other_layers=other, layers=defense.team_layers(args, boards), stage=stage,
                assault=True, hidden_swaps=True, round_no=14, wave_seed=1, life=dict.fromkeys(boards, 10),
                lineup_skills=LINEUP_SKILLS)


def apply_question(args, question, aliases, skills):
    defense.resolve_layers(args, aliases)
    boards = args.get("boards")
    if not isinstance(boards, dict):
        raise ValueError("请列出原阵容。")
    for count, text in (*board_codes.ASSAULT_CONTEXT.items(), *board_codes.PAIRING_CONTEXT.items()):
        if text in question.splitlines() and set(boards) != set("abcd"[:count]):
            raise ValueError("请按合战带入的座次列全原队。")
    shared = board_codes.supplied(question)
    for key, label in SEATS.items():
        original = shared.get(label + "队") or (shared.get("本题") if key == "a" else None)
        if original:
            members = boards.get(key)
            if (not isinstance(members, list) or
                    {u.get("name") for u in members if isinstance(u, dict)} != original[1].keys()):
                raise ValueError("互换前请列全原棋盘干员，替补放在手牌。")
    proxy = dict(args, plans=[boards])
    result = defense.apply_boards(proxy, shared, skills, question=question, aliases=aliases)
    for key in ("stage", "layers"):
        if key in proxy:
            args[key] = proxy[key]
    return result


def _change(before, after):
    return {n: after.get(n, 0) - before.get(n, 0) for n in sorted(after.keys() | before.keys())
            if after.get(n, 0) != before.get(n, 0)}


def _audit(row, opts, gate):
    if any(row[field].keys() != opts["boards"].keys() for field in ("before", "after")):
        raise ValueError("准备前后座次不一致。")
    total = opts["other_layers"] or 0
    for k, state in row["after"].items():
        if state["active"].keys() & state["inactive"].keys():
            raise ValueError("同一盟约层数被重复计入。")
        total += sum(state["active"].values())
    if total != row["total"] or (total >= gate) != row["enough"]:
        raise ValueError("激活层数和引擎资格判定不一致。")
    row["missing"] = max(0, gate - total)


def _rank(row):
    # Ties preserve the board and hand order. No damage ranking is implied.
    return -row["total"], bool(row["move"])


def run(engine, arguments, *, skill_preferences=None, player_skills=None):
    opts = _payload(arguments, skill_preferences, player_skills)
    raw = defense.simulate(engine, opts)
    base, rows = raw["baseline"], raw["choices"]
    gate = raw["required"]["layers"]
    if ([r["move"] for r in rows] != opts["moves"] or base["move"] is not None
            or raw["stage_id"] != f'act3autochess_m{opts["stage"]:02}'):
        raise ValueError("战场或候选名单与原始条件不一致。")
    _audit(base, opts, gate)
    base["ready_gain"] = {k: _change(base["before"][k]["active"], v["active"])
                          for k, v in base["after"].items()}
    legal, blocked = [], []
    for row in rows:
        move = row["move"]
        k = move["side"]
        off = next(u for u in raw["boards"][k] if u["name"] == move["out"])
        move["cell"] = board_codes.cell(off)
        if row.get("blocked"):
            blocked.append(row)
            continue
        _audit(row, opts, gate)
        changes = {}
        for side, state in row["after"].items():
            initial = base["after"][side]["active"]
            final = state["active"]
            delta = _change(initial, final)
            if side == k or initial != final:
                recovered = {n: v for n, v in base["after"][side]["inactive"].items() if n in final}
                changes[side] = dict(delta=delta, recovered=recovered,
                                     gained={n:v for n,v in final.items() if n not in initial},
                                     lost={n:v for n,v in initial.items() if n not in final},
                                     ready_gain=_change(row["before"][side]["active"], final), active=final)
        extra = row["total"] - base["total"]
        if sum(sum(c["delta"].values()) for c in changes.values()) != extra:
            raise ValueError("换人前后各盟约的层数变化不符。")
        legal.append(dict(move=move, total=row["total"], enough=row["enough"], missing=row["missing"],
                          delta=extra, changes=changes))
    legal.sort(key=_rank)
    best = min([base, *legal], key=_rank)
    pick = base if base["enough"] else best
    return dict(stage=raw["stage"], stage_id=raw["stage_id"], auto_stage="stage" not in arguments, round_no=14,
                boards=raw["boards"], pairs=opts["pairs"], required=raw["required"], baseline=base, choices=legal, blocked=blocked,
                legal=len(legal), attempted=len(rows), passing=sum(int(r["enough"]) for r in legal),
                recommended=pick["move"], maximum=best["total"], minimum_missing=best["missing"],
                needs_other_total=len(opts["boards"]) == 1 and opts["other_layers"] is None,
                engine_commit=engine.commit, rules_revision=RULE_REVISION,
                **{k: opts[k] for k in ("hands", "keep", "candidates", "layers", "other_layers")},
                scope="联合终极第14轮，只算所列棋盘和未列队友确认的有效层数。全队最多互换一人，原格原朝向，装备各自保留。"
                      "不换已达标则优先不换，否则按计入层数从高到低，同层并列。未报手牌或层数按无，自动站位仅为示例。"
                      "不验获取，不含暂存、自选、机变和额外布置。没有试打，仍须击杀领袖且结算生命达标。")


def model_view(result):
    if len(result["choices"]) <= 12 and len(result["blocked"]) <= 8:
        return result
    groups = {}
    for row in result["choices"]:
        move = row["move"]
        groups.setdefault((move["side"], move["enter"]), row)
    selected = list(groups.values())
    for row in result["choices"]:
        if len(selected) >= 12:
            break
        if row not in selected:
            selected.append(row)
    return dict(result, choices=sorted(selected, key=_rank), blocked=result["blocked"][:8],
                blocked_count=len(result["blocked"]),
                display="各替补至少保留一个计入最多的合法换法，展示部分并列或次选，受地形限制的仅列前八个。")


def case_keys(result):
    context = [result[k] for k in ("stage_id", "boards", "hands", "layers", "other_layers")]
    return {condition_key([context, row["move"]]) for row in [result["baseline"], *result["choices"]]}
