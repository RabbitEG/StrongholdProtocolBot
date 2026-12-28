"""Compare permanent layers at the next prep and the cost of defending one lane."""
from . import normal_defense as ordinary
from .case_conditions import condition_key
from .normal_defense import _BOARD, _INT, _TEXT, _int, _name
from .regulation_rules import RULE_REVISION
from .research import check_scale
from .skill_selection import LINEUP_SKILLS

NAME = "run_round_progress"
_PLAN = {"type": "object", "additionalProperties": False, "required": ["label", "units"],
         "properties": {"label": _TEXT, "units": _BOARD}}
TOOL = {
    "type": "function", "name": NAME, "strict": False,
    "description": "普通轮给同一路的几套上阵方案，兼看漏怪和下次休整实留的固定层数。"
                   "给休整结束前现有层数，不重复获得干员。未给层数默认零。可带常驻装备。无队友联防、机变、自选或经营。"
                   "最多六种棋盘、每组十二种子，总计最多四十八场。位置省略时按顺序自动摆位，默认向右。",
    "parameters": {"type": "object", "additionalProperties": False, "required": ["round_no", "bond", "plans"],
                   "properties": {
                       **{k: ordinary.TOOL["parameters"]["properties"][k]
                          for k in ("round_no", "stage", "trials", "seed", "wave_seed")},
                       "board_from": ordinary._SOURCE,
                       "bond": dict(_TEXT, description="追踪的一项可叠层盟约全名。"),
                       "layers": {"type": "object", "additionalProperties": dict(_INT, minimum=0, maximum=999),
                                  "description": "本轮点准备前已有的固定层数，按盟约全名列出。"},
                       "life": dict(_INT, minimum=1, maximum=999, description="本路现有生命，默认20。"),
                       "target": dict(_INT, minimum=1, maximum=999, description="下轮至少要有的固定层数，填绝对值。"),
                       "max_leaks": dict(_INT, minimum=0, maximum=999, description="最多能漏几只，默认零。"),
                       "plans": {"type": "array", "minItems": 1, "maxItems": 6, "items": _PLAN},
                   }},
}


def _payload(args, preferences, choices):
    if not isinstance(args, dict) or args.keys() - TOOL["parameters"]["properties"].keys():
        raise ValueError("只支持普通轮一路的现成棋盘。")
    seed, wave_seed, trials = ordinary.round_settings(args)
    life, limit = args.get("life", 20), args.get("max_leaks", 0)
    if not _int(life, 1, 999) or not _int(limit, 0, 999) or ("target" in args and not _int(args["target"], 1, 999)):
        raise ValueError("生命、目标层数请给1至999的整数，最多漏怪数可填零。")
    layers = args.get("layers", {})
    if (not _name(args.get("bond")) or not isinstance(layers, dict) or len(layers) > 26
            or any(not _name(k) or not _int(v, 0, 999) for k, v in layers.items())):
        raise ValueError("请给追踪盟约全名，各盟约已有固定层数为0至999的整数。")
    plans = args.get("plans")
    if not isinstance(plans, list) or not 1 <= len(plans) <= 6 or trials * len(plans) > 48:
        raise ValueError("请给一至六套上阵方案，方案数乘样本数最多48。")
    checked, labels = [], set()
    for plan in plans:
        if (not isinstance(plan, dict) or plan.keys() != _PLAN["properties"].keys()
                or not _name(plan["label"]) or plan["label"] in labels):
            raise ValueError("每套方案给不同的简短名称和本路干员列表。")
        labels.add(plan["label"])
        checked.append(dict(label=plan["label"], units=ordinary._board(plan["units"], preferences, choices)))
    return dict(args, progress=True, layers=layers, life=life, max_leaks=limit, trials=trials, seed=seed,
                wave_seed=wave_seed, lineup_skills=LINEUP_SKILLS, plans=checked)


def _summarize(plan, options):
    rows = plan["samples"]
    target, limit = options.get("target"), options["max_leaks"]
    if [r["seed"] for r in rows] != list(range(options["seed"], options["seed"] + options["trials"])):
        raise ValueError("样本种子不匹配。")
    for r in rows:
        if not (r["initial"] == options["layers"].get(options["bond"], 0)
                and 0 <= r["initial"] <= r["ready"] <= r["ready"] + r["battle"] <= r["settled"] <= 999
                and 0 <= r["temporary"] <= 10000
                and ((r["life"] > 0 and r["next"] is not None and r["round_start"] is not None
                      and r["settled"] <= r["round_start"] <= r["next"] <= 999)
                     or (r["life"] == 0 and r["next"] is None and r["round_start"] is None))):
            raise ValueError("固定层数、临时层与结算记录冲突，未采纳样本。")
        r.update(prep_gain=r["ready"] - r["initial"], settlement_gain=r["settled"] - r["ready"] - r["battle"],
                 opening_gain=None if not r["life"] else r["next"] - r["settled"])
        r["held"] = r["life"] > 0 and r["leaks"] <= limit
        if target is not None:
            r["reached"] = r["next"] is not None and r["next"] >= target
            r["short"] = None if r["next"] is None else max(0, target - r["next"])
    kept = [r["next"] for r in rows if r["next"] is not None]
    plan.update(alive=len(kept), held=sum(r["held"] for r in rows),
                min_next=min(kept, default=None), max_next=max(kept, default=None),
                mean_next=sum(kept) / len(kept) if kept else None,
                mean_leaks=sum(r["leaks"] for r in rows) / len(rows))
    if target is not None:
        plan.update(reached=sum(r["reached"] for r in rows),
                    both=sum(r["held"] and r["reached"] for r in rows))


def run(engine, arguments, *, skill_preferences=None, player_skills=None):
    payload = _payload(arguments, skill_preferences, player_skills)
    check_scale(payload["trials"] * len(payload["plans"]), 230)
    data = ordinary.simulate(engine, payload)
    for plan in data["plans"]:
        _summarize(plan, payload)
    data.update({k: payload.get(k) for k in ("round_no", "life", "seed", "wave_seed", "trials", "layers",
                                             "bond", "target", "max_leaks")})
    return dict(data, engine_commit=engine.commit, rules_revision=RULE_REVISION, auto_stage="stage" not in arguments,
                scope="社区引擎联合终极普通轮样例，仅一路，无人联防。给本轮点准备前的现成棋盘，未列盟约从零算。"
                      "不重发获得收益。默认初始、满练、默认模组，未给装备按空装，无机变、悬赏、手牌或额外召唤物。"
                      "下轮不选奖励或机变，进入休整立即读固定层。临时余额另列，出局无下轮。"
                      "达标只看固定层数，是否激活另列。自动摆位只是一种合法站位。")


def case_keys(result):
    return {condition_key([result["stage_id"], result["round_no"], result["wave_seed"], result["life"],
                           result["layers"], result["bond"],
                           {u["name"]: {k:v for k,v in u.items() if k != "auto"} for u in p["board"]}])
            for p in result["plans"] if p["samples"]}
