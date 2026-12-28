"""Which complete rosters or reserve operators cover complementary Ban draws?"""
from dataclasses import dataclass
from functools import lru_cache
from itertools import combinations

from .ban_codes import ADDON, CORE, MODE, TOTAL_COMBINATIONS, VERSION, current_bans, decode
from .lineup_search import CAP, _counts
from .match_pool import NAMES
from .pool_state import determining_covenants, excluded, resolve_mode, shop_price, snapshot
from .store import normalize

NAME = "plan_roster_coverage"
TOOL = {
    "type": "function", "name": NAME, "strict": False,
    "description": "开局前练哪几队最互补，或给一队练哪一两名替补最能挽回出池局。"
                   "穷举联合终极全部禁用，按指定本数常驻商店资格，不计实际刷新。已知单局补位用 plan_lineup。",
    "parameters": {
        "type": "object", "additionalProperties": False, "required": ["rosters"],
        "properties": {
            "rosters": {"type": "array", "minItems": 1, "maxItems": 20,
                        "items": dict(NAMES, minItems=1, maxItems=CAP),
                        "description": "按玩家给的顺序逐队列全名，常驻不同名，不含转职、自选，按从零组。"},
            "max_teams": {"type": "integer", "minimum": 1, "maximum": 3,
                          "description": "整队备选模式最多准备几队，默认两队。"},
            "anchor": {"type": "integer", "minimum": 1, "maximum": 20,
                       "description": "整队模式必选的主队，从 1 开始编号。"},
            "backup_slots": {"type": "integer", "enum": [1,2],
                             "description": "指定此项切换成单队替补模式。最多练几人，每局只补一位无法购买者且保住原核心3/6人档。"},
            "candidates": dict(NAMES, description="替补模式只考虑这些人，省略时穷举其他所有常驻。"),
            "keep": dict(NAMES, description="替补模式必须本人在队，缺他就无法挽回。"),
            "level": {"type": "integer", "minimum": 1, "maximum": 6, "description": "普通商店本数上限，默认六本。"},
        },
    },
}


@dataclass(frozen=True)
class Pool:
    rows: dict
    bonds: dict
    prices: dict
    masks: dict
    all_draws: int

    def available(self, name, level):
        return self.masks[name] if self.rows[name]["tier"] <= level else 0

    def full(self, members, level):
        valid = self.all_draws
        for name in members:
            valid &= self.available(name,level)
        return valid


@lru_cache(maxsize=1)
def _pool():
    """Bit n is Ban number n+1, using the same two combination orders as the codes."""
    data = snapshot(VERSION)
    _, _, rules = resolve_mode(MODE, VERSION)
    for core, names in ((True, CORE),(False, ADDON)):
        candidates = rules.candidates(core)
        if (len({weight for _,weight in candidates}) != 1 or
                {bit for bit,_ in candidates} != {rules.mask([k]) for k in names}):
            raise ValueError("禁用权重或候选已变，暂停使用等权开局统计。")
    if rules.fixed_off or (rules.core_draws, rules.addon_draws) != (5,5):
        raise ValueError("当前禁用规则与联合终极代号表不一致。")
    major, minor = (tuple(rules.mask(keys) for keys in combinations(names,5)) for names in (CORE,ADDON))
    width = len(minor)
    base = (1 << width) - 1
    universe = (1 << TOTAL_COMBINATIONS) - 1
    repeated = universe // base
    rows = {r["name"]:r for r in data["operators"] if not r["special"]}
    masks, bonds, prices, seen = {}, {}, {}, {}
    core_mask = rules.mask(CORE)
    for name,row in rows.items():
        bonds[name] = tuple(row["covenants"])
        prices[name] = shop_price(data["ultimate_shop"], name, row["tier"])
        required = rules.mask(determining_covenants(bonds[name],rules))
        if required not in seen:
            if required & core_mask:
                # All add-on draws share this core outcome.
                seen[required] = sum(base << (i*width) for i,d in enumerate(major) if not excluded(required,d))
            else:
                pattern = sum(1 << i for i,d in enumerate(minor) if not excluded(required,d))
                seen[required] = pattern * repeated
        masks[name] = seen[required]
    return Pool(rows,bonds,prices,masks,universe)


def _measure(bits):
    count = bits.bit_count()
    return dict(draws=count, probability=count/TOTAL_COMBINATIONS)


def _example(bits):
    if not bits:
        return None
    return decode(str((bits & -bits).bit_length())).code


def _choose(by_key, limit, *, anchor=None, costs=None):
    """Maximize distinct covered draws, then minimize the number of extra choices."""
    fixed = (anchor,) if anchor is not None else ()
    free = [k for k,v in by_key.items() if k!=anchor and v]
    start = by_key[anchor] if fixed else 0
    best = (start.bit_count(),0)
    tied = []
    for size in range(0, min(limit-len(fixed),len(free))+1):
        for keys in combinations(free,size):
            union = start
            for k in keys:
                union |= by_key[k]
            score = (union.bit_count(),-size)
            if score > best:
                best = score
                tied.clear()
            if score == best:
                tied.append(fixed+keys)
    if costs:
        tied.sort(key=lambda seq:(sum(costs[k] for k in seq),seq))
    return tied


def _reserve(pool, team, level, keep, candidates):
    original = _counts(team,CORE,pool.bonds)
    targets = {k:6 if v>=6 else 3 for k,v in original.items() if v>=3}
    base = pool.full(team,level)
    # Each mask covers exactly one unavailable member. These masks are disjoint.
    missing = {old:pool.full([k for k in team if k!=old],level) & ~base for old in team}
    rescue = {}
    for fresh in candidates:
        eligible = pool.available(fresh,level)
        ways = {}
        for old,draws in missing.items():
            if old in keep or not (draws & eligible):
                continue
            changed = [k for k in team if k!=old]+[fresh]
            new = _counts(changed,targets,pool.bonds)
            if all(new[k]>=n for k,n in targets.items()):
                ways[old] = draws & eligible
        if ways:
            rescue[fresh] = ways
    return base, targets, missing, rescue


def plan_roster_coverage(*, rosters, level=6, max_teams=None, anchor=None, backup_slots=None, keep=None, candidates=None):
    pool = _pool()
    official = {normalize(k):k for k in pool.rows}

    def resolve(values, limit=CAP):
        if not isinstance(values,list) or len(values)>limit:
            raise ValueError(f"请给最多 {limit} 个不同名的常驻干员。")
        names = [official.get(normalize(k)) if isinstance(k,str) else None for k in values]
        if None in names or len(set(names))!=len(names):
            raise ValueError("请按不同名常驻干员列名单，暂不支持自选外援或重复名。")
        return names

    if type(level) is not int or not 1<=level<=6:
        raise ValueError("商店本数请用 1 至 6。")
    if not isinstance(rosters,list) or not 1<=len(rosters)<=20:
        raise ValueError("请给 1 至 20 份常驻阵容。")
    teams = [resolve(t) for t in rosters]
    if not all(teams):
        raise ValueError("不能把空名单当作所有开局都能组齐的队。")
    matches = current_bans()
    selected = 1 << (matches.number-1) if matches else 0
    result = dict(version=snapshot(VERSION)["version"],level=level,total=TOTAL_COMBINATIONS,
                  rosters=teams,scope="开局前联合终极等权禁用。只算指定本数的常驻调配池能否从零凑齐整份名单，"
                                     "不计转职、自选、已占库存、刷新预算或强度。")
    if matches:
        result["also_check"] = dict(code=matches.code)
    if backup_slots is None:
        if keep is not None or candidates is not None:
            raise ValueError("指定保留成员或候选替补时，请给一份阵容和 backup_slots。")
        limit = 2 if max_teams is None else max_teams
        if type(limit) is not int or not 1<=limit<=3 or (anchor is not None and
                (type(anchor) is not int or not 1<=anchor<=len(teams))):
            raise ValueError("最多练 1 至 3 队，必留队的编号请从 1 开始。")
        masks = {i:pool.full(t,level) for i,t in enumerate(teams,1)}
        tied = _choose(masks,limit,anchor=anchor)
        chosen = tied[0]
        covered = 0
        for i in chosen:
            covered |= masks[i]
        result.update(mode="整队",anchor=anchor,max_teams=limit,chosen=list(chosen),
                      individual=[dict(index=i,**_measure(bits)) for i,bits in masks.items()],
                      best=_measure(covered),unique_coverage=[])
        for i in chosen:
            rest = 0
            for j in chosen:
                if j!=i:
                    rest |= masks[j]
            unique = masks[i] & ~rest
            result["unique_coverage"].append(dict(index=i,example=_example(unique),**_measure(unique)))
        if matches:
            result["also_check"]["available"] = [i for i,bits in masks.items() if bits & selected]
    else:
        if len(teams)!=1 or max_teams is not None or anchor is not None or type(backup_slots) is not int or backup_slots not in (1,2):
            raise ValueError("单队替补模式只给一份阵容，准备一或两名替补，不填整队数或必留队。")
        team = teams[0]
        locked = resolve([] if keep is None else keep)
        if not set(locked)<=set(team):
            raise ValueError("只能指定原队成员为必须保留。")
        fresh = (sorted(set(pool.rows)-set(team)) if candidates is None else resolve(candidates,len(pool.rows)))
        if set(fresh)&set(team):
            raise ValueError("替补名单中已有原队成员，请改用其他人。")
        base, tiers, missing, rescue = _reserve(pool,team,level,set(locked),fresh)
        masks = {k:sum(ways.values()) for k,ways in rescue.items()}
        tied = _choose(masks,backup_slots,costs=pool.prices)
        chosen = tied[0]
        covered = base
        for k in chosen:
            covered |= masks[k]
        swaps = []
        for k in chosen:
            for old,draws in rescue[k].items():
                swaps.append(dict(add=k,drop=old,price=pool.prices[k],example=_example(draws),**_measure(draws)))
        ordered = sorted(fresh,key=lambda k:(-masks.get(k,0).bit_count(),pool.prices[k],k))
        result.update(mode="替补",backup_slots=backup_slots,keep=locked,thresholds=tiers,chosen=list(chosen),
                      single_backups=[dict(name=k, price=pool.prices[k], extra=_measure(masks.get(k,0)),
                                           full=_measure(base|masks.get(k,0))) for k in ordered[:12]],
                      base=_measure(base),best=_measure(covered),extra=_measure(covered & ~base),swaps=swaps,
                      exactly_one_missing=_measure(sum(missing.values())),candidate_count=len(fresh))
        result["scope"] += ("每局只补一个无法购买的人，按场上不同名及调和保住原有三人、六人核心档。"
                            "不同替补能挽回的开局可能重叠，合计已去重。同率先选人数少，再按备选买价之和排序。")
        if matches:
            result["also_check"].update(full=bool(base & selected),swaps=[
                dict(add=k,drop=old) for k in chosen for old,draws in rescue[k].items() if draws & selected])
    if not chosen:
        result["reason"] = ("在给定名单和保留要求下，没有替补能增加可用开局。" if backup_slots else
                            "没有一队能在这个本数全员留池。")
    result.update(tie_count=len(tied),alternatives=[list(seq) for seq in tied[1:6]],
                  miss_example=_example(pool.all_draws & ~covered))
    return result


def describe(result, labels):
    """Short no-model reply for a player's local team library."""
    from .probability import display_probability as pct
    r = result
    lines = []
    def label(i):
        return f"「{labels[i-1]}」{len(r['rosters'][i-1])}人"
    def chance(part):
        return pct(part["probability"])
    if r["mode"] == "整队":
        chosen = r["chosen"]
        if chosen and r["best"]["draws"]:
            lines.append("、".join(map(label, chosen)))
            lines.append(f"至少一队能全员留池　{chance(r['best'])}（{r['best']['draws']:,} / {r['total']:,}）")
            for entry in r["unique_coverage"]:
                i = entry["index"]
                rate = chance(r["individual"][i-1])
                text = f"「{labels[i-1]}」单独 {rate}"
                if len(chosen)>1:
                    text += f"，只有它能凑齐 {entry['draws']:,} 局"
                lines.append(text)
            if len(chosen)<r["max_teams"] and len(labels)>len(chosen):
                lines.append("再多练一队也不会增加能凑齐的开局。")
            if r["tie_count"]>1:
                lines.append(f"同样覆盖率和队数的组合共 {r['tie_count']} 种。另一个选择为"+
                             "、".join(map(label,r["alternatives"][0])))
        else:
            lines.append("这些队伍没有能全员留池的组合，请核对队伍或必留要求。")
        if len(set(map(len,r["rosters"])))>1:
            lines.append("名单长短不同，人数少的队伍通常更容易凑齐。")
    else:
        chosen = r["chosen"]
        head = "、".join(chosen) if chosen else "没有能多救一局的替补"
        lines.append(f"「{labels[0]}」　{head}")
        lines.append(f"原队全留 {chance(r['base'])}，允许替补后 {chance(r['best'])}，多 {r['extra']['draws']:,} 局。")
        if r["thresholds"]:
            lines.append("保住原核心档　" + "、".join(f"{k}{v}人" for k,v in r["thresholds"].items()))
        else:
            lines.append("原队没有三人或六人核心档，只看补齐人数。")
        for name in chosen:
            ways = [m for m in r["swaps"] if m["add"]==name]
            lines.append(f"{name}可替下" + "、".join(m["drop"] for m in ways) + f"。例 {ways[0]['example']} 缺{ways[0]['drop']}。")
        if len(chosen)==1 and r["backup_slots"]==2:
            lines.append("多练第二人也不会再提高比例。")
        if r["tie_count"]>1:
            lines.append(f"同率同人数共 {r['tie_count']} 种。还可练" + "、".join(r["alternatives"][0]) + "。")
        lines.append("每局最多替一位出池干员，不叠加重复覆盖。")
    if r["miss_example"]:
        lines.append("仍然凑不齐的例子　"+r["miss_example"])
    lines.append("开局前按联合终极六本常驻池算，不计刷到的机会和实战强度。")
    return "\n".join(lines)
