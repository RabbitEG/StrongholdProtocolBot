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
    "全力熔铸": "仅选此策略的玩家本人在指定轮进入休整时随机获得一件装备。装备阶数等于当时调度中心等级，没有盟约要求", "暴躁铁皮": "特殊干员暴躁铁皮一名",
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
        for idx, price in enumerate(result["coin_order"]):
            counts = [(s["counts"][idx], s["times"]) for s in result["screens"]]
            tier = result["tiers"][str(price)]
            tier["screens_missing"] = sum(n for count,n in counts if not count)
            tier["per_screen_range"] = [min(v for v,n in counts), max(v for v,n in counts)]
        result["screen_key"] = "六格指六个选项，counts是每档几张。screens_missing是完全没出这档的悬赏屏数。"
    if r == 11:
        gear = rules["team_gear_screens"]
        shops = result["observed"]["shop"]
        result["other"] = (f"{rules['sample_size']}局中{shops}局有机密商店，另{gear}局战术屏有列装，共{shops+gear}局"
                           "出现直接发装备的机会。不能推成自己获得装备的概率，需有人实际选择。"
                           "出现哪一类看当局，不能指定商店。机密商店无须付款，轮到自己从剩下的选一件，可同名重复。"
                           "战术列装给全队每人两件随机一阶装备，整备仅让本人下一次买的一件变进阶，财富给全队各1资金。"
                           "机变获得的现金按实际到账计入当轮，不能重复计入下轮。")
        if details:
            result.update(shop_total_slots=sum(rules["shop_slots"].values()),
                          shop_tier_screens=rules["shop_tier_screens"], shop_tier_slots=rules["shop_tier_slots"],
                          shop_seen_by_tier=rules["shop"], repeated=rules["repeated"], tactics_seen=rules["tactics"],
                          shop_screens=rules["shop_screens"], shop_slots=rules["shop_slots"],
                          shop_note="每次机密商店展示6格，含经济用途的装备。screens按局去重，slots数格子，tier按阶去重统计。未记实际领取。不能套普通商店本数或权重。")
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


def _full_list(text):
    return (re.search("哪[些几]个?(?:敌人|怪)|分别是谁|各是谁|全名单|列全|全部名单", text)
            and re.search("悬赏|面额|奖励怪|轮选|六选|各档|每档",text)
            and not re.search("只问|只看|只列|只要|没出现|未见|未实见|没见|没有见",text))


def with_bounty_names(question, results, fields, original):
    """Render confirmed names missing from an otherwise complete requested list."""
    if not _full_list(question) or not isinstance(fields.get("blocks"), list):
        return original
    notes = []
    printed = _key(original)
    for name, data in results:
        if name != NAME:
            continue
        for event in data.get("events", ()):
            turn = event["round_no"]
            chinese = {3:"三", 9:"九", 11:"十一"}.get(turn)
            if len(data["events"]) > 1 and not re.search(
                    rf"(?<![0-9])(?:{turn}|{chinese})(?:轮|回合)", question):
                continue
            for coin, row in event.get("tiers",{}).items():
                for key, label in (("seen","样本实见"),("additional","仅在卡面，样本未见")):
                    names = row[key]
                    if not names or all(_key(x) in printed for x in names):
                        continue
                    notes.append({"note": f"第{turn}轮每只{coin}块，{label}{len(names)}种。"+"、".join(names)+"。"})
                    printed += _key("".join(names))
    if not notes:
        return original
    result = json.dumps(dict(fields,blocks=fields["blocks"]+notes),ensure_ascii=False,separators=(",",":"))
    return result if len(result)<=20000 else original


def named_bounties(text):
    keys = _key(text)
    facts = []
    for r, groups in _rules()["bounties"].items():
        for coin, row in groups.items():
            for tag in ("seen","additional"):
                for name in row[tag]:
                    if len(name) >= 2 and _key(name) in keys:
                        facts.append(dict(轮选=int(r),敌人=name,每只资金=int(coin),战数=2 if r=="3" else 1,
                                          录像="15局实见" if tag=="seen" else "卡面有，15局未实见"))
    return facts


def draft_sample_hint(question):
    """Disambiguate a six-slot draft sample from the permanent store."""
    if re.search(r"普通店|普通商店|干员|调度中心|本数|刷店|卡池",question):
        return ""
    if (re.search(r"(?:[六6]格|[六6]选)",question)
            and re.search(r"实见|样本|录像|看过|几局|[一二三四五六七八九十\d]+局",question)
            and re.search(r"面额|悬赏|奖励怪|块|几张|几档",question)):
        return (f"本地有{_rules()['sample_size']}局机变六选的录像统计。这里可能问悬赏的面额和同屏张数，"
                "请区分普通商店干员的阶数。可查lookup_round_rewards的相应轮次，details=true。只问分布时聚焦样本，不展开击倒收益和玩法。")
    return ""


def draft_review(question, results, answer):
    if draft_sample_hint(question) and not any(n == NAME for n, _ in results):
        return draft_sample_hint(question)
    if re.search(r"其中一场|只(?:在|有|让|影响|添加).{0,10}一场|仅一场",answer):
        for name, data in results:
            if name != NAME:
                continue
            for choice in data.get("events", ()):
                if len(choice.get("battles", ())) > 1:
                    return f"请核对附文的生效场数。第{choice['round_no']}轮规则为{choice['note']}区分生效和实际击倒次数。"
    if (any(n == NAME for n, _ in results)
            and re.search(r"\b(?:seen|additional|counts|coin_order|screens(?:_missing)?|observed_types|card_types)\b|档\s*\d+\s*[?？]", answer)):
        return "请复查名单和计数，用实见、只在卡面上有、分档张数和局数解释，检查是否留下程序字段或带问号的草稿数字。"
    return ""


def reward_guide(text):
    if not relevant(text):
        return ""
    note = draft_sample_hint(text) + "用玩家的话解释几个选项、几局实见，不向读者引用程序字段名。"
    if re.search("机密商店|机密店",text):
        note += "分清现有本数和询问门槛。问是否须升到某本，不代表本人已到该本。"
    if re.search("组合|漏看|保底|分布",text):
        note += ("各档能否缺席按screens_missing以及counts的零值核对。六格合计6张卡，不能称6块钱。"
                 "问漏看时先指出有无反例，对人数或局数不做额外假设。")
    if _full_list(text):
        note += "玩家要完整名单，按问题指定轮次查details=true。报告会按实见和卡面两组列名字，正文讲清分布即可。"
    if re.search(r"六选|六格|面额|奖励怪|几种|卡面|样本",text):
        note += ("按题目轮次用lookup_round_rewards，details=true 查轮选样本。"
                 "seen才是实见，additional是卡面有而样本未见，问分档时结论、表、名单都按这两组写。")
    if re.search(r"逐轮|逐回合|每轮|累计|拿钱表",text):
        note += ("算账只列给出的奖励和各轮收入，不加别的选项。选了悬赏就没有同轮机密商店或战术。"
                 "按实际击倒和到账次数叙述，优先用带本人悬赏的完整时间表。")
    if re.search(r"队友|联防|自己收|补刀|谁收",text) and re.search(r"买到|买一张|手刷|每排",text):
        note += ("把各个击倒归属分别算给提问人。队友收到赏金不增加本人的钱、代购和刷店机会。"
                 "若未给共同商店，不添加队友的排。禁止手刷用plan_round_hunt的caps=0，"
                 "当前已无货，只看到下轮结束时最多一次自然排，买不起就算0。")
    return note


def draft_hint(question, earlier):
    if not draft_followup(question, [earlier]):
        return ""
    cards = named_bounties(question)
    if cards:
        return "在卫戍规程机变悬赏资料中匹配到敌人名：" + "、".join(dict.fromkeys(c["敌人"] for c in cards))
    return "追问中的装备全名见于卫戍机密商店的样本展示统计。"


def draft_followup(question, earlier):
    """An abbreviated equipment name change can retain a draft-count question."""
    if not earlier or len(question) > 80:
        return False
    if re.search(r"样本|卡面|两次|击倒", question) and relevant(earlier[-1]) and named_bounties(question):
        return True
    if not re.search(r"那|换成|换作|换为|呢|也是|改成",question):
        return False
    if not re.search(r"机密商店|机密店|轮选|机变", "".join(earlier[-2:])):
        return False
    if not re.search(r"几局|几件|出现|展示|几次|多少局|多少格|重复|实见|去重",earlier[-1]):
        return False
    return bool(any(name in question for name in _rules()["shop_slots"])
                and not re.search(r"效果|价格|怎么用|给谁|售价|伤害|合成",question))


def payout_note(results):
    """Read actual zero-bonus receipts separately from the base wallet."""
    for name, data in reversed(results):
        if name != NAME or not data.get("settlements"):
            continue
        rows = {v["round_no"]:v for v in data["timeline"]}
        lines = []
        for payment in data["settlements"]:
            if payment["payee"] not in ("队友","未击倒"):
                continue
            row = rows.get(payment["credit"])
            if row is not None:
                lines.append(f"第{row['round_no']}轮本人悬赏为零，仍到账基础{row['base']}块。")
        if lines:
            return "\n最近这组结算只用于对应条件。" + "".join(lines)
    return ""


def tier_review(results, conclusion):
    """A count of printed variants is not the number seen in the sample."""
    if not isinstance(conclusion,str):
        return ""
    for name, data in results:
        if name != NAME:
            continue
        for ev in data.get("events", ()):
            if screens := ev.get("screens"):
                top = max(x["times"] for x in screens)
                total = sum(x["times"] for x in screens)
                split = re.search(rf"(?<!\d){top}局[^。；\n]{{0,34}}?(?:其余|另外|剩下)(\d+)局", conclusion)
                missing = {k:v["screens_missing"] for k,v in ev["tiers"].items() if v.get("screens_missing")}
                if missing and re.search(r"漏看了|不可能|每屏都有|每局都有|没有出现只|每一屏都是\d+块|共\d+块[＝=]",conclusion):
                    counts = "、".join(f"{k}块档有{v}屏为零张" for k,v in missing.items())
                    return f"请核对零张档位。六格指6个选项，不是6块钱。第{ev['round_no']}轮样本中{counts}。"
                if split and int(split[1]) != total - top:
                    return f"核对样本总数。共{total}局，最多的一种组合出现{top}局，其余合计{total-top}局。"
            for coin, info in ev.get("tiers", {}).items():
                count = info["card_types"]
                seen = info["observed_types"]
                if count == seen:
                    continue
                price = rf"(?<!\d){coin}(?:块|元|资金)档?"
                observed = r"(?:实见|实录|见过|见到|出现过)"
                if re.search(rf"(?:{price}{observed}|{observed}{price})(?:有|共)?{count}种",conclusion):
                    return (f"核对结论的统计口径。第{ev['round_no']}轮{coin}块档卡面共{count}种，"
                            f"样本中只见到{seen}种。逐档检查，范围要与正文和表格一致。")
    return ""


def equipment_evidence(question, store=None):
    """Describe the denominator, not a prediction for the next draft."""
    text = _key(question)
    info = _rules()
    facts = {}
    for who, item in info["timed"].items():
        if (who in text or item["name"] in text) and "装备" in _BANDS.get(item["name"], ""):
            facts[who] = dict(**item, gain=_BANDS[item["name"]])
    if not re.search("机密商店|机密店|列装|整备|领装|出装|白拿|装备|轮选|机变", text):
        return facts
    shops = info["families"]["11"]["shop"]
    items = {}
    for tier, names in info["shop"].items():
        for item in names:
            if _key(item) in text:
                items[item] = dict(阶=tier, 实见局数=info["shop_screens"][item], 展示件数=info["shop_slots"][item])
    if items and hasattr(store, "search"):
        for name, item in list(items.items())[:8]:
            for row in store.search(name, limit=4):
                if row.get("kind") == "equipment" and row.get("subject") == name:
                    item["同名装备资料"] = row["text"][:420]
                    break
    if items or re.search("机密|11轮|十一轮|列装|整备|出装备|白拿", text):
        facts["第11轮机变实见"] = dict(
            总局数=info["sample_size"], 机密商店局数=shops, 每屏格数=6, 商店展示总格数=sum(info["shop_slots"].values()),
            各阶出现局数=info["shop_tier_screens"], 各阶展示件数=info["shop_tier_slots"],
            另有列装选项局数=info["team_gear_screens"], 各阶实见名称=info["shop"], 所问物品=items,
            范围="六格轮选，每人免费选剩余中的一件。展示不代表拿到，无法推断玩家领取率或服务器权重。",
            领取条件="客户端定义免费装备轮选，未写本数限制。社区引擎按轮到本人、选项未被拿走且仍有库存校验，"
                   "不查本人调度中心等级。可按此口径回答，无官服逐本实测；15局记录本身不能证明门槛。")
    return deepcopy(facts)


def relevant(question):
    """Offer the ledger on economics questions even if the first path is reference only."""
    return bool(draft_sample_hint(question) or re.search(r"机变|悬赏|赏金|奖励怪|奖励敌人|机密商店|机密店|样本.{0,8}出现|卡面.{0,10}击倒|得闲饮茶|全力熔铸|领装|基础收入|轮选|列装|何时到账|每轮发", question)
                or (re.search(r"轮|回合|开局|休整期|联防|隐藏|隐秘核心", question)
                    and re.search(r"奖励|补给|六选|六格|队友收|自己收|装备|资金|收入|经济|领钱|给钱|掉钱|几块|块钱|发钱|余钱|结算|到账|白拿|白给", question)))
