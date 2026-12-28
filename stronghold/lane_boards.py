"""Rank portable regular boards on the same spawns and find a small set worth saving."""
from . import board_codes as codes, facing_defense, lane_waves, normal_defense as defense
from .cancellation import check_cancelled
from .case_conditions import condition_key
from .regulation_rules import RULE_REVISION
from .research import check_scale

NAME = "compare_lane_boards"
_BASE = lane_waves.TOOL["parameters"]["properties"]
TOOL = {
    "type":"function", "name":NAME, "strict":False,
    "description":"普通轮对照2至4张同图棋盘，成员可以不同。各自守相同来敌，找一张最稳的盘。"
                  "还可试每盘最多转一人。给漏怪上限时算看清敌人后最少备几张盘才够。不是联防。"
                  "用 -队 和 -对照 已带入棋盘时省略 boards。总计至多360场。",
    "parameters":{"type":"object","additionalProperties":False,"required":["round_no"],"properties":{
        **{k:_BASE[k] for k in ("round_no","trials","seed","max_leaks")},
        "kinds":dict(_BASE["kinds"],minItems=1),
        "wave_seeds":dict(_BASE["wave_seeds"],minItems=1),
        "wave_count":dict(_BASE["wave_count"],minimum=1),
        "boards":{"type":"array","minItems":2,"maxItems":4,"items":{"type":"string"},
                  "description":"本地复算按甲乙丙丁给原棋盘码，带入时不填。"},
        "turn_one":{"type":"boolean","description":"每张盘最多转一人，保留原朝向候选，默认只比原盘。"},
        "turn":{"type":"array","items":{"type":"string"},"minItems":1,"maxItems":32,"uniqueItems":True,
                "description":"只让这些干员转向。在任意一盘出现即可，给名单时自动允许转一人。"},
    }},
}
_SEATS = "甲乙丙丁"


def apply_question(args, question, choices, aliases):
    boards = codes.supplied(question)
    if not boards:
        if any(line.startswith(tuple(s+"队干员为" for s in _SEATS)) for line in question.splitlines()):
            raise ValueError("请带入有站位的棋盘码，不能用名单猜每一盘的站位。")
        return choices
    labels = [f"{k}队" for k in _SEATS[:len(boards)]]
    if (not 2 <= len(boards) <= 4 or set(boards)!=set(labels)
            or any(line in {codes.PARTY_CONTEXT,*codes.PAIRING_CONTEXT.values(),*codes.ASSAULT_CONTEXT.values()}
                   or line.startswith(tuple(s+"队干员为" for s in _SEATS))
                   for line in question.splitlines())):
        raise ValueError("单路选盘请用 -队 甲棋盘码 -对照 乙棋盘码,丙棋盘码。各队都要带站位。")
    tokens = [codes.encode(stage,list(members.values()),layers) for stage,members,layers in (boards[k] for k in labels)]
    if "boards" in args and (not isinstance(args["boards"],list) or not all(isinstance(x,str) for x in args["boards"])
                             or [s.upper() for s in args["boards"]]!=tokens):
        raise ValueError("请按甲乙丙丁顺序使用本题的全部原盘，省略 boards。")
    args["boards"] = tokens
    return defense.BoardSkills(defense.board_skills(boards,choices,question,aliases))


def _settings(args, preferences, choices):
    if not isinstance(args,dict) or args.keys()-TOOL["parameters"]["properties"].keys():
        raise ValueError("请给同图备选棋盘和同一轮的来敌，不支持多路联防。")
    tokens = args.get("boards")
    if not isinstance(tokens,list) or not 2 <= len(tokens) <= 4 or not all(isinstance(k,str) for k in tokens):
        raise ValueError("请给2至4张同图棋盘码。")
    turning = args.get("turn_one","turn" in args)
    if type(turning) is not bool or not turning and "turn" in args:
        raise ValueError("请确认是否允许每盘转一人。")
    common = {k:v for k,v in args.items() if k not in ("boards","turn_one","turn")}
    setups = []
    for side,token in zip("abcd",tokens):
        skills = choices.sides[side] if isinstance(choices,defense.BoardSkills) else choices
        setup,select,target = lane_waves._settings(dict(common,code=token,move=[]),preferences,skills,min_waves=1)
        setups.append(setup)
    if len({p["stage"] for p in setups})!=1:
        raise ValueError("几张盘必须是同一张图，换图后请重新确认站位。")
    names = {u["name"] for p in setups for u in p["units"]}
    allowed = args.get("turn",sorted(names))
    if (not isinstance(allowed,list) or not allowed or not all(isinstance(n,str) and n in names for n in allowed)
            or len(set(allowed))!=len(allowed)):
        raise ValueError("转向名单只写至少在一盘上场的人，每人写一次。")
    for p in setups:
        p["facing"] = list(facing_defense._edits(p["units"],allowed,1)) if turning else [None]
    planned = sum(len(p["facing"]) for p in setups)*select["count"]*setups[0]["trials"]
    if planned > 360:
        raise ValueError(f"这次共{planned}场，超过360场。请减少可转向的人、波数或每波场次。")
    return setups,select,target,planned


def _edition(stage, label, board, layers, move, results):
    updated = [u.copy() for u in board]
    turn = None
    if move:
        change, = move["turns"]
        u = next(u for u in updated if u["name"]==change["name"])
        turn = dict(name=u["name"],cell=codes.cell(u),before=u["dir"],after=change["dir"])
        u["dir"] = change["dir"]
    leaks = [n for group in results for n in group]
    return dict(seat=label,turn=turn,code=codes.encode(stage,updated,layers),leaks=results,
                worst=max(leaks),total=sum(leaks),clean=leaks.count(0))


def _rank(row):
    return row["worst"],row["total"],-row["clean"],bool(row["turn"])


def _wave_rank(row, i):
    return (*lane_waves._score(row["leaks"][i]),bool(row["turn"]))


def _cover(rows, n, limit):
    # A saved board has a fixed facing. A set covers a wave only when one
    # member handles *all* its combat seeds, before their outcomes are known.
    best = {0:(0,0,())}
    for idx,row in enumerate(rows):
        bits = sum(1<<i for i,leaks in enumerate(row["leaks"]) if max(leaks)<=limit)
        for prior,(count,turns,chosen) in list(best.items()):
            now = prior|bits
            score = (count+1,turns+int(bool(row["turn"])),chosen+(idx,))
            if now not in best or score<best[now]:
                best[now] = score
    full = (1<<n)-1
    if full not in best:
        return None
    _,turns,ids = best[full]
    selected = [rows[i] for i in ids]
    use = [min(range(len(ids)),key=lambda j:_wave_rank(selected[j],i)) for i in range(n)]
    return dict(count=len(ids),turns=turns,boards=selected,use=[i+1 for i in use])


def run(engine, arguments, *, skill_preferences=None, player_skills=None):
    setups,select,target,planned = _settings(arguments,skill_preferences,player_skills)
    layouts = []
    waves = None
    for setup in setups:
        check_cancelled()
        stage,current,layout = lane_waves._preview(engine,setup,select)
        if (waves is not None and current!=waves or layout["roster"]!=current[0] or layout["moves"]!=setup["facing"]
                or layout["stage_id"]!=f"act3autochess_m{stage:02}"):
            raise ValueError("各盘地图、转向清单或来敌不一致，无法合并。")
        waves = current
        layouts.append(layout)
    check_scale(planned,max(w["seconds"] for w in waves))
    first,trials = setups[0]["seed"],setups[0]["trials"]
    seeds = list(range(first,first+trials))
    rows,originals,leaders,sources = [],[],[],[]
    for i,(setup,layout) in enumerate(zip(setups,layouts,strict=True)):
        check_cancelled()
        results = lane_waves._measure(engine,setup,layout,waves,seeds)
        variants = [_edition(stage,_SEATS[i],layout["board"],setup["layers"],edit,[data[j] for data in results])
                    for j,edit in enumerate(layout["moves"])]
        originals.append(variants[0])
        leaders.append(min(variants,key=_rank))
        rows.extend(variants)
        sources.append(dict(seat=_SEATS[i],board=layout["board"],layers=setup["layers"],count=len(variants)))
    original = min(originals,key=_rank)
    best = min(leaders,key=_rank)
    details,missed = [],[]
    for i,wave in enumerate(waves):
        chosen = min(rows,key=lambda row:_wave_rank(row,i))
        if max(chosen["leaks"][i])>target:
            missed.append(wave["wave_seed"])
        details.append(dict(**wave,fixed=best["leaks"][i],seat=chosen["seat"],turn=chosen["turn"],
                            code=chosen["code"],adaptive=chosen["leaks"][i]))
    return dict(round_no=arguments["round_no"],stage=layouts[0]["stage"],stage_id=layouts[0]["stage_id"],
                sources=sources,waves=details,selection=select,seeds=seeds,trials=trials,max_leaks=target,
                originals=originals,leaders=leaders,original=original,best=best,
                tied=[p["seat"] for p in leaders if _rank(p)==_rank(best)],
                cover=_cover(rows,len(waves),target),missed=missed,count=len(rows),simulations=planned,
                cases=[[v["seat"],v["turn"],v["leaks"]] for v in rows],
                engine_commit=engine.commit,rules_revision=RULE_REVISION,
                scope="同图同轮独立守本路，保留各盘队员、格子、技能、装备、精锐和层数。满练无机变，不计联防或换人成本。"
                      "每波战斗种子相同，特训敌人按实际出怪筛选，不代表出现概率。"
                      "originals 只照抄，leaders 各盘最多转一人时各自选一个固定朝向方案，未开转向时等于原盘。"
                      "original 和 best 为对应最稳盘，先比最差一场、总漏、零漏场次，再优先不转向。"
                      "每波 fixed 是最稳盘，adaptive 是看到来敌后才选固定方案，不能预知战斗结果。"
                      "cover 按每场漏数上限找最少存几张固定棋盘，同数优先少转，再按输入和枚举顺序。"
                      "同一盘两种朝向要存两张。use 按波次给从1起的存盘序号。missed 是所有办法都无法达标的波次种子。"
                      "cases 按甲乙丙丁给来源、转向和按波次再按战斗种子排列的漏数。")


def case_keys(result):
    sources = {s["seat"]:s for s in result["sources"]}
    keys = set()
    for seat,turn,leaks in result["cases"]:
        source = sources[seat]
        marked = [dict(u,dir=turn["after"]) if turn and u["name"]==turn["name"] else u for u in source["board"]]
        for w,values in zip(result["waves"],leaks,strict=True):
            if values:
                keys.add(condition_key([result["stage_id"],result["round_no"],source["layers"],marked,w["wave_seed"]]))
    return keys

