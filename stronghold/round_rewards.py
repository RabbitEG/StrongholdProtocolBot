"""Regulation I co-op Ultimate. Keep printed cards, sightings and settlements distinct."""
from copy import deepcopy
from functools import lru_cache
import json
from pathlib import Path
import re

from .level_route import _integer
from .pool_state import snapshot

NAME = "lookup_round_rewards"
_TURN = {"type": "integer", "minimum": 1, "maximum": 15}
_PAYEES = ("自己", "队友", "未击倒", "未知")
ECONOMY_FIELDS = {
    "deferred": {"type": "boolean", "description": "仅老鲤策略得闲饮茶填真，前三轮改为0、0、15。"},
    "bounties": {"type": "array", "maxItems": 3,
                 "description": "本人各次选中的悬赏。按击倒者逐场结算，不再重复填extra。未定的击倒不作保底。",
                 "items": {"type": "object", "additionalProperties": False, "required": ["round_no"],
                           "properties": {
                               "round_no": {"type": "integer", "enum": [3, 9, 11], "description": "选择的轮次。"},
                               "enemy": {"type": "string", "description": "敌人全名。只知面额可省略。"},
                               "coin": {"type": "integer", "minimum": 0, "maximum": 5, "description": "只知面额时填每次击倒的钱。"},
                               "outcomes": {"type": "array", "maxItems": 2,
                                            "description": "从选择当轮起逐场写。第三轮两场，九或十一轮一场。未给视为未知。",
                                            "items": {"type": "string", "enum": list(_PAYEES)}},
                           }}},
}
TOOL = {
    "name": NAME, "type": "function", "strict": False,
    "description": "查规程联合终极1至15轮基础资金、累计、奖励怪与轮选名单、机变装备、刷新与收入时点。"
                   "六选面额分布与15局实见分列。输入悬赏可算本人、队友各轮入账和上下界。无需禁用。",
    "parameters": {"type": "object", "additionalProperties": False, "properties": {
        "rounds": {"type": "array", "items": _TURN, "maxItems": 15, "minItems": 1,
                   "description": "要看的轮次，如[3]或[9,11]。省略给完整时间表。"},
        "details": {"type": "boolean", "description": "需名单、档位、装备种类和战术效果时填真。指定至多三轮默认真。"},
        **ECONOMY_FIELDS,
    }},
}


@lru_cache(maxsize=1)
def _rules():
    data = json.loads((Path(__file__).parent / "data/round-rewards-regulation-i-1.0.1.json").read_text("utf-8"))
    pool = snapshot(data["version"])
    if data["asset_version"] != pool["asset_version"] or data["mode"] != "mode_multi_abyss":
        raise ValueError("当前版本的联合终极奖励资料与商店不匹配。")
    return data


def base_income(r, deferred=False):
    data = _rules()
    if deferred and r <= len(data["deferred"]):
        return data["deferred"][r - 1]
    return snapshot(data["version"])["ultimate_shop"]["income"][r]


def _key(name):
    return re.sub(r'[\s“”"‘’·，,：:「」]', '', name).casefold()


def _settle(pick):
    if not isinstance(pick, dict) or pick.keys() - {"round_no", "enemy", "coin", "outcomes"}:
        raise ValueError("请按选择轮次写悬赏敌人或面额，以及每场的击倒者。")
    r = _integer(pick.get("round_no"), 1, 15, "选悬赏的回合")
    if r not in _rules()["special"]:
        raise ValueError("规程联合终极只有第3、9、11轮有机变。请填选悬赏的轮次。")
    catalog = _rules()["bounties"][str(r)]
    if "coin" in pick:
        coin = _integer(pick["coin"], 0, 5, "每次击倒的赏金")
        if str(coin) not in catalog:
            raise ValueError(f"第{r}轮未核实这个面额，请核对所选卡面。")
    if "enemy" in pick:
        enemy = pick["enemy"]
        if not isinstance(enemy, str) or len(enemy) > 60 or not _key(enemy):
            raise ValueError("请给出悬赏敌人的全名。")
        match = [(name, int(k), group == "seen") for k, tier in catalog.items()
                 for group in ("seen", "additional") for name in tier[group] if _key(name) == _key(enemy)]
        if len(match) != 1:
            raise ValueError(f"未在第{r}轮对应卡类核实该敌人。请核对全名，或只按题给面额条件计算。")
        name, coin, seen = match[0]
        if "coin" in pick and coin != pick["coin"]:
            raise ValueError(f"{name}的卡面为每次{coin}资金，请核对。")
    elif "coin" in pick:
        name, seen = "按题给面额", None
    else:
        raise ValueError("悬赏请给出敌人或每次赏金。")
    count = 2 if r == 3 else 1
    outcomes = pick.get("outcomes", [])
    if not isinstance(outcomes, list) or len(outcomes) > count or any(x not in _PAYEES for x in outcomes):
        raise ValueError(f"第{r}轮悬赏共{count}场。依次填自己、队友、未击倒或未知。")
    return [dict(picked=r, enemy=name, seen=seen, battle=r + i, credit=r + i + 1, value=coin,
                 payee=p, mine=coin if p == "自己" else 0, teammate=coin if p == "队友" else 0,
                 possible=coin if p == "未知" else 0)
            for i, p in enumerate(outcomes + ["未知"] * (count - len(outcomes)))]


def settlements(bounties, deferred=False):
    if type(deferred) is not bool:
        raise ValueError("得闲饮茶请用开关表示。")
    if bounties is None:
        return []
    if not isinstance(bounties, list) or len(bounties) > len(_rules()["special"]):
        raise ValueError("每次机变仅列自己选的一张。")
    rows = [entry for pick in bounties for entry in _settle(pick)]
    if len({x["battle"] for x in rows}) != len(rows):
        raise ValueError("同一轮六项只轮选一项。不同选择请分别试算。")
    return sorted(rows, key=lambda x: x["battle"])


_EVENTS = {
    3: "两场悬赏，3、4轮各加一只，击倒者分4、5轮领。",
    9: "单场悬赏，含0块的源石虫特训。第9轮打，10轮领。样本未见商店。",
    11: "见过单场悬赏、机密商店或战术决策。第11轮击倒，12轮领赏。商店免费选一件，当轮领。",
    14: "领袖战。通过后满足隐藏条件才进第15轮。",
    15: "已进入隐秘核心才有本轮收入。",
}
_BANDS = {
    "优等生": "调和特殊干员一名", "集结指示": "寻呼模块一个", "协力共进": "信标一个",
    "人才盲盒": "不超过本数的维多利亚干员一名", "变形同构": "变形同构体一件",
    "全力熔铸": "与调度中心同阶的随机装备一件", "暴躁铁皮": "特殊干员暴躁铁皮一名",
    "不融信念": "耶拉一名",
}


def _event(r, details):
    rules = _rules()
    key = str(r)
    cards = rules["bounties"][key]
    result = dict(round_no=r, note=_EVENTS[r], observed=rules["families"][key],
                  battles=[3, 4] if r == 3 else [r], paid=[4, 5] if r == 3 else [r+1],
                  coin_order=list(map(int, cards)))
    if details:
        result["tiers"] = {c: dict(**v, observed_types=len(v["seen"]),
                                   card_types=len(v["seen"]) + len(v["additional"])) for c, v in cards.items()}
        result["screens"] = rules["distribution"][key]
    if r == 11:
        gear = rules["team_gear_screens"]
        shops = result["observed"]["shop"]
        result["other"] = (f"{rules['sample_size']}局中{shops}局有机密商店，另{gear}局战术屏有列装，共{shops+gear}局"
                           "出现直接发装备的机会。不能推成自己获得装备的概率，需有人实际选择。"
                           "出现哪一类看当局，不能指定商店。机密商店无须付款，轮到自己从剩下的选一件，可同名重复。"
                           "战术列装给全队每人两件随机一阶装备，整备仅让本人下一次买的一件变进阶，财富给全队各1资金。"
                           "机变获得的现金按实际到账计入当轮，不能重复计入下轮。")
        if details:
            result.update(shop_seen_by_tier=rules["shop"], repeated=rules["repeated"], tactics_seen=rules["tactics"],
                          shop_screens=rules["shop_screens"], shop_slots=rules["shop_slots"],
                          shop_note="shop_screens是四次商店里见过该物品的屏数，shop_slots是展示总件数。没有实际领取统计。")
    return result


def lookup_round_rewards(*, rounds=None, details=None, bounties=None, deferred=False):
    rules = _rules()
    credits = settlements(bounties, deferred)
    if rounds is None:
        rounds = list(range(1, 16))
    if not isinstance(rounds, list) or not 1 <= len(rounds) <= 15:
        raise ValueError("请给1至15轮的轮次列表。")
    selected = sorted({_integer(n, 1, 15, "轮次") for n in rounds})
    if details is None:
        details = len(selected) <= 3
    if type(details) is not bool:
        raise ValueError("是否列出名单请用开关表示。")
    timeline, total, received, pending = [], 0, 0, 0
    by_turn = {x["credit"]: x for x in credits}
    for r in range(1, 16):
        income = base_income(r, deferred)
        total += income
        line = by_turn.get(r, {})
        earn, possible = line.get("mine", 0), line.get("possible", 0)
        received += earn
        pending += possible
        if r not in selected and r not in by_turn:
            continue
        timeline.append(dict(round_no=r, base=income, cumulative_base=total, confirmed=earn,
                             minimum=income + earn, maximum=income + earn + possible,
                             cumulative_min=total + received, cumulative_max=total + received + pending,
                             teammate_bonus=line.get("teammate", 0), note=_EVENTS.get(r, "")))
    strategies = {}
    for who, item in rules["timed"].items():
        if set(item["rounds"]).intersection(selected):
            name = item["name"]
            strategies[who] = dict(**item, gain=("前三轮资金改为0、0、15，第三轮另得随机二阶和四阶干员各一"
                                                if name == "得闲饮茶" else _BANDS[name]))
    result = dict(version=rules["version"], mode="规程序列Ⅰ·联合终极", timeline=timeline, deferred=deferred,
                  settlements=credits, events=[_event(r, details) for r in selected if r in rules["special"]],
                  specific_strategies=strategies, sample_size=rules["sample_size"], source=rules["source"],
                  scope="轮初入账基础和上轮击倒的赏金，机变在普通休整操作前，全队从六项中轮流各选一项，不能重复选同一格。"
                        "选悬赏不立刻给钱，每场只加所选的一只。谁击倒谁得，队友联防收掉归队友，漏掉没有。"
                        "普通余钱离开休整清空。坎诺特利滚利可全带，满5额外1封顶。鸭爵神秘顾客从5轮起另有随机替换，击倒另得1。"
                        "表内只加本人给定的赏金，不含结转、其他策略收支、升精和盟约等触发。策略表仅对应策略才有，不普发。"
                        "15轮须进隐藏。基础与到账按规程实战转录，机变阶段自身即时所得以当轮实际领取为准。",
                  evidence="15局联合终极的机变记录。seen为见过的不同敌人，additional仅同类卡面，不能保证进该轮。"
                           "slots是累计展示张数。screens按coin_order统计每屏各档张数和出现局数。"
                           "没有核实服务器卡组、权重或保底。样本频数不是官方概率。不可将六项相加算个人收入。")
    return deepcopy(result)


def relevant(question):
    """Offer the ledger on economics questions even if the first path is reference only."""
    return bool(re.search(r"机变|悬赏|赏金|奖励怪|奖励敌人|机密商店|得闲饮茶|基础收入|轮选|列装|何时到账|每轮发", question)
                or (re.search(r"轮|回合|开局|休整期|联防|隐藏|隐秘核心", question)
                    and re.search(r"奖励|补给|装备|资金|收入|经济|领钱|给钱|掉钱|几块|块钱|发钱|余钱|结算|到账|白拿|白给", question)))
