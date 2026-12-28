"""Recover locked equipment on a prepared board through one or more actual promotions."""
from collections import Counter
from itertools import permutations, product

from . import board_codes, board_loadout
from .cancellation import check_cancelled
from .pool_state import snapshot, shop_price

NAME = "plan_gear_recovery"
# Confirmed on both normal purchase and mimic of either copy. Additional
# equipment must be accounted for before claiming that the stash is safe.
_GIFTS = frozenset("承曦格雷伊 车尔尼 卡涅利安 耶拉 凯瑟琳 奥尔佳 诗怀雅 缪尔赛思".split())
_ITEMS = {"type":"array","maxItems":2,"items":{"type":"string"}}
_CASH = {"type":"integer","minimum":0,"maximum":200}
_HOLDER = {"type":"object","additionalProperties":False,"required":["name"],"properties":{
    "name":{"type":"string","description":"场上常驻干员。"},
    "elite":{"type":"boolean","description":"这张已经精锐时填 true。棋盘码有记录时省略。"},
    "equipped":dict(_ITEMS,description="这张身上的常驻装备，按栏位顺序。已有棋盘码可省略。"),
    "want":dict(_ITEMS,description="换完必须穿的整套，顺序不限。省略保留全套，空列表要求空装。"),
    "hand":dict(_ITEMS,description="手里还有一张同名初始时才给。副本空装给 []，没副本省略。"),
    "shown":{"type":"boolean","description":"眼前商店已有可买的最后一张，默认否。"},
    "price":dict(_CASH,description="只给已亮牌的实际买价，默认普通商店价。"),
}}
TOOL = {
    "name":NAME,"type":"function","strict":False,
    "description":"休整期把锁在身上的装备取回、转给别人或相互对调。可连续用拟态、买已亮的合成牌、补穿。"
                  "不卖、不顶掉、不领奖，给先后顺序、最低花费和少用拟态的办法。手牌满与装备五格分开。"
                  "最多三名可升精。带入棋盘时省略 code、equipped，只写要改变或有副本的人。",
    "parameters":{"type":"object","additionalProperties":False,"required":["wearers"],"properties":{
        "wearers":{"type":"array","minItems":1,"maxItems":8,"items":_HOLDER},
        "code":{"type":"string","description":"本地可传原盘码。"},
        "board_from":{"type":"string","enum":["a","b","c","d"]},
        "budget":dict(_CASH,description="能拿来买牌的预算，省略只算需要多少块。"),
        "hand_full":{"type":"boolean","description":"当前干员手牌是否已满，默认有空位。"},
        "mimics":{"type":"integer","minimum":0,"maximum":5,"description":"手头的拟态物质，占装备区格数。"},
        "reserve":dict(_ITEMS,maxItems=5,description="已有闲置常驻装备，拟态单独给。"),
        "occupied":{"type":"integer","minimum":0,"maximum":5,"description":"其余不能动的装备区占格，不含拟态和 reserve。"},
    }},
}


def apply_question(args, question):
    boards = board_codes.supplied(question)
    if not boards:
        return
    source = board_codes.select_source(args,boards,question)
    if not source or not source[1]:
        raise ValueError("有多张棋盘时请指定 board_from。")
    stage, members, layers = source
    code = board_codes.encode(stage,list(members.values()),layers)
    if "code" in args and args["code"] != code:
        raise ValueError("请用原棋盘码核对锁定装备。")
    args["code"] = code


def _count(n, hi):
    return type(n) is int and 0 <= n <= hi


def _read(args):
    if not isinstance(args,dict) or args.keys() - TOOL["parameters"]["properties"].keys() or "board_from" in args:
        raise ValueError("请核对条件。本地复算只给原盘码或佩戴者，不另选座次。")
    rows = args.get("wearers")
    if not isinstance(rows,list) or not 1 <= len(rows) <= 8:
        raise ValueError("请给一到八名场上干员。")
    raw = args.get("reserve",[])
    if not isinstance(raw,list) or len(raw) > 5:
        raise ValueError("请按实际装备区列出闲置常驻装备。")
    reserve = [board_loadout.equipment([item])[0] for item in raw]
    mimics, other = args.get("mimics",0), args.get("occupied",0)
    if not _count(mimics,5) or not _count(other,5) or len(reserve)+mimics+other > 5:
        raise ValueError("装备区共五格，拟态、闲置装备和其他占用分开报，先清掉已有暂存。")
    if not _count(args.get("budget",0),200) or type(args.get("hand_full",False)) is not bool:
        raise ValueError("预算填0至200的整数，手牌是否已满填布尔值。")
    members = {}
    if "code" in args:
        if not isinstance(args["code"],str):
            raise ValueError("请给原盘码。")
        _, board, _ = board_codes.read(args["code"])
        members = {u["name"]:u for u in board}

    data = snapshot("1.0.1")
    tiers = {u["name"]:u["tier"] for u in data["operators"] if not u["special"]}
    have, want, spare, prices = {}, {}, {}, {}
    for row in rows:
        if not isinstance(row,dict) or row.keys() - _HOLDER["properties"].keys():
            raise ValueError("每位请按 name、equipped、want 和实际持有情况填写。")
        n = row.get("name")
        if not isinstance(n,str) or n not in tiers or n in have or members and n not in members:
            raise ValueError("佩戴者须为本路不重名的常驻干员。")
        u = members.get(n,{})
        elite, shown = row.get("elite",u.get("elite",False)), row.get("shown",False)
        if type(elite) is not bool or type(shown) is not bool or not _count(row.get("price",0),200) or (
                not shown and "price" in row):
            raise ValueError("精锐和已亮用布尔值。只给已亮的牌填实际买价。")
        have[n] = board_loadout.equipment(row.get("equipped",u.get("items",[])))
        if members and (elite != u["elite"] or have[n] != u.get("items",[])):
            raise ValueError(f"请保留原盘{n}的精锐与穿戴顺序，换完的整套装备放在 want。")
        want[n] = board_loadout.equipment(row.get("want",have[n]))
        if elite and ("hand" in row or shown):
            raise ValueError(f"{n}已精锐，不能再用初始副本给这张退装。")
        if "hand" in row:
            if n == "星极":
                raise ValueError("星极两张就会合成。已有一张时只需报店里是否亮出第二张。")
            spare[n] = board_loadout.equipment(row["hand"])
        if shown:
            if n not in spare and n != "星极":
                raise ValueError(f"请先确认{n}已有手牌副本。空装副本填 hand 空列表。")
            prices[n] = row.get("price",shop_price(data["ultimate_shop"],n,tiers[n]))
    for n,u in members.items():
        if n not in have:
            have[n] = want[n] = u.get("items",[])
    board_loadout.validate_gear([{"items":group} for group in [*have.values(),*spare.values(),reserve]])
    candidates = [n for n in have if n in prices or n in spare and mimics]
    if len(candidates) > 3:
        raise ValueError("一次最多比较三名能合成的干员，请只给参与者报副本和已亮牌。")
    special = set(candidates) & _GIFTS
    if special:
        raise ValueError("、".join(sorted(special))+"合成还会额外发物品，暂时不能保证装备区不溢出。")
    return dict(have=have,want=want,spare=spare,prices=prices,reserve=reserve,mimics=mimics,
                occupied=other,hand_full=args.get("hand_full",False),candidates=candidates,budget=args.get("budget"))


def _options(data):
    ways = {}
    for n in data["candidates"]:
        opts = []
        if n in data["prices"]:
            opts.append("买入")
        if n in data["spare"] and data["mimics"]:
            if len(data["spare"][n]) < 2:
                opts.append("拟态给手牌")
            elif len(data["have"][n]) < 2:
                opts.append("拟态给场上")
        ways[n] = opts
    mandatory = {n for n,items in data["have"].items() if Counter(items)-Counter(data["want"][n])}
    for size in range(len(mandatory),len(ways)+1):
        for order in permutations(ways,size):
            if not mandatory <= set(order):
                continue
            for methods in product(*(ways[n] for n in order)):
                if sum(method != "买入" for method in methods) <= data["mimics"]:
                    yield list(zip(order,methods))


def _attempt(data, path):
    # Unused visible slots are interchangeable. The first five cards are
    # accessible, minus inert slots and any unused mimic. Hidden cards refill
    # in arrival order as the player consumes or attaches a visible item.
    remaining = data["mimics"]
    full = data["hand_full"]
    bag = data["reserve"].copy()
    worn = {n:items.copy() for n,items in data["have"].items()}
    spend = peak = 0
    steps = []
    pending = {n for n,_ in path}
    goals = data["want"]

    def visible():
        return 5-data["occupied"]-remaining

    def record(action,name,**extra):
        nonlocal peak
        stash = bag[visible():]
        steps.append(dict(action=action,name=name,stash=stash,**extra))
        peak = max(peak,len(stash))

    def put_on():
        # Only wear a requested piece on its final holder. Such a move
        # permanently opens a slot without consuming another action's card.
        for n,goal in goals.items():
            if n in pending:
                continue
            for item in (Counter(goal)-Counter(worn[n])).elements():
                if item in bag[:visible()]:
                    bag.remove(item)
                    worn[n].append(item)
                    record("穿上",n,item=item)

    def fill_visible():
        while True:
            size = len(bag)
            put_on()
            if len(bag) == size:
                return

    fill_visible()
    for n,action in path:
        if action == "买入":
            if full:
                return None,"干员手牌满，不能先买合成牌。"
            price = data["prices"][n]
            spend += price
        else:
            price = 0
            remaining -= 1
        # The merger consumes hand copies before board copies. A hand-free
        # slot remains after it, except when 星极 merges from one deployed card.
        if n in data["spare"]:
            full = False
        released = data["spare"].get(n,[]) + worn[n]
        bag.extend(released)
        worn[n] = []
        pending.remove(n)
        record(action,n,price=price,returned=released)
        fill_visible()
    if bag[visible():]:
        return None,"还有装备在暂存里，按目标补穿也腾不出足够的装备格。"
    missing = {n:list((Counter(want)-Counter(worn[n])).elements()) for n,want in goals.items()}
    if any(missing.values()):
        return None,"目标装备仍在别的干员身上，或还锁在未合成的手牌副本上。"
    assert all(Counter(worn[n]) == Counter(goals[n]) for n in worn)
    return dict(cost=spend,used=data["mimics"]-remaining,steps=steps,elite=[n for n,_ in path],
                peak_stash=peak,reserve=bag,final=worn),None


def _score(plan):
    return plan["cost"], plan["used"], len(plan["steps"]), plan["peak_stash"]


def _solve(data):
    plans, blocked = [], {}
    for path in _options(data):
        check_cancelled()
        plan, reason = _attempt(data,path)
        if plan is not None:
            plans.append(plan)
        elif path:
            blocked.setdefault(path[0],reason)
    return sorted(plans,key=_score),blocked


def _reasons(data):
    result = []
    stock = Counter(data["reserve"])
    requested = Counter()
    for n,items in data["have"].items():
        stock.update(items)
        stock.update(data["spare"].get(n,[]))
        requested.update(data["want"][n])
        if not Counter(items)-Counter(data["want"][n]):
            continue
        if n not in data["candidates"]:
            result.append(n+"的现装要取下，但没有可用的合成途径。")
        elif n not in data["prices"] and len(items) == len(data["spare"][n]) == 2:
            result.append(n+"的两张都已穿满，使用拟态会销毁现装。")
    if absent := list((requested-stock).elements()):
        result.append("还缺"+"、".join(absent)+"。")
    return result


def plan_gear_recovery(**arguments):
    d = _read(arguments)
    budget = d["budget"]
    plans, blocked = _solve(d)
    valid = [p for p in plans if budget is None or p["cost"] <= budget]
    best = valid[0] if valid else None
    cheapest = plans[0] if plans else None
    conserve = min(valid,key=lambda p:(p["used"],*_score(p)),default=None)
    by_first = {}
    for p in plans:
        first = next(((s["name"],s["action"]) for s in p["steps"] if s["action"]!="穿上"),None)
        if first and first not in by_first:
            by_first[first] = dict(name=first[0],action=first[1],cost=p["cost"],used=p["used"],
                                   affordable=budget is None or p["cost"] <= budget)
    why = []
    if not best:
        if cheapest:
            why.append(f"最少需要{cheapest['cost']}块，还差{cheapest['cost']-budget}块。")
        else:
            why = _reasons(d)
            if not why:
                why = list(dict.fromkeys(blocked.values())) or ["没有足够的合成途径把目标装备全部取回。"]
    alternatives = []
    if not best or best["cost"] or best["used"]:
        # Compare the least additional space for each resource trade-off.
        # Freeing a hand slot and freeing an equipment slot are different actions.
        routes = []
        for h in range(1+int(d["hand_full"])):
            for g in range(d["occupied"]+1):
                if h or g:
                    changed = dict(d,hand_full=d["hand_full"] and not h,occupied=d["occupied"]-g)
                    options,_ = _solve(changed)
                    usable = [p for p in options if budget is None or p["cost"] <= budget]
                else:
                    usable = valid
                for p in usable:
                    key = (h,g,p["cost"],p["used"])
                    if any(all(x<=y for x,y in zip(other,key)) for other,_ in routes):
                        continue
                    routes = [(other,v) for other,v in routes if not all(x<=y for x,y in zip(key,other))]
                    routes.append((key,p))
        for (h,g,_,_),plan in sorted(routes,key=lambda row:row[0]):
            if h or g:
                alternatives.append(dict(hand_slots=h,gear_slots=g,plan=plan))
    return dict(best=best, save_mimic=conserve if conserve!=best else None, over_budget=cheapest if not best else None,
                reasons=why, alternatives=alternatives, first=list(by_first.values()), routes=len(valid),
                original=d["have"], target=d["want"], spare=d["spare"], prices=d["prices"], budget=budget,
                mimics=d["mimics"], hand_full=d["hand_full"], reserve=d["reserve"], occupied=d["occupied"],
                scope="同一次休整，常驻干员留在场上，按给定装备和栏位顺序。手牌空列表表示有空装副本。"
                      "不卖、不销毁、不临时借穿、不手动卸装。目标是每人的整套装备，顺序不限。"
                      "只用已亮出的合成牌和现有拟态。升精后先暂缓领奖，拟态优先给手牌副本。未报价格用普通商店价。"
                      "同名召唤物数量不变且原本在手牌。无其他触发赠物、机变、既有暂存或延迟合成。"
                      "先省钱再少用拟态、少操作、少暂存。save_mimic 是优先省拟态的不同方案。first 只列有完整办法的首步及最低花费。"
                      "alternatives 的 hand_slots 和 gear_slots 分别是要先腾的干员手牌和其他装备格，不包含腾格本身的操作。未给预算只报所需金额。")
