"""Promotion choices for two owned initial copies, one deployed and one in hand."""

from collections import Counter
import re

from .equipment_rules import _FUSIONS, _MERGEABLE
from .gear_picks import _item, _label, _read
from .pool_state import shop_price, snapshot
from .store import normalize


NAME = "plan_pair_promotion"
_NORMAL, _GOLD, _MIMIC = "博士投影", "金博士投影", "拟态物质"
_DEVICES = (_NORMAL, _GOLD, _MIMIC)
_ITEMS = {"type": "array", "maxItems": 2, "items": {"type": "string"}}
TOOL = {
    "type": "function", "name": NAME, "strict": False,
    "description": "已持有同一常驻初始干员两张，场上和手牌各一张。对照商店第三张、拟态物质、博士投影。"
                   "看本场或下轮谁精锐、晋升奖励、装备退回、重穿与销毁。无需禁用。",
    "parameters": {"type": "object", "additionalProperties": False, "required": ["operator"],
                   "properties": {
        "operator": {"type": "string", "description": "这对初始干员的全名。"},
        "board": dict(_ITEMS, description="场上这张的现装，进阶用金前缀。已挂普通博士投影也写在这里。"),
        "hand": dict(_ITEMS, description="手牌这张的现装，未穿填空列表。"),
        "devices": {"type": "array", "items": {"enum": list(_DEVICES)}, "uniqueItems": True, "maxItems": 3,
                    "description": "手上已有或想逐一比较的用具，不重复列已经穿上的投影。"},
        "shown": {"type": "boolean", "description": "商店已有未买的第三张，默认否。"},
        "price": {"type": "integer", "minimum": 0, "maximum": 99, "description": "眼前该牌实际价，默认普通买价。"},
        "budget": {"type": "integer", "minimum": 0, "maximum": 200, "description": "现有资金，不给时列需多少钱。"},
        "hand_full": {"type": "boolean", "description": "当前常规干员手牌已满，默认有空位。"},
        "round_no": {"type": "integer", "minimum": 1, "maximum": 15, "description": "当前普通局轮次，末轮不算下轮。"},
        "level": {"type": "integer", "minimum": 1, "maximum": 6, "description": "当前本数，只用于普通晋升奖励档位及检查显示牌。"},
        "replace_board": {"type": "string", "description": "只在玩家明确允许销毁场上一件装备时填具体名称和品质。"},
        "replace_hand": {"type": "string", "description": "只在玩家明确允许销毁手牌一件装备时填具体名称和品质。"},
    }},
}


def fixed_pair(question):
    """Distinguish using an owned item from shopping for it or drawing a random operator."""
    return bool(re.search(r"投影|拟态|三合一|第三张|第3张", question)
                and re.search(r"第三张|第3张|对子|[两二2]张|场上.{0,36}手[里牌]|手[里牌].{0,36}场上", question)
                and not re.search(r"概率|几率|期望|分布|出率|几刷|刷几|几次|等多久|库存|随机|留池|出池", question))


def _gear(values):
    if values is None:
        return []
    if not isinstance(values, list) or len(values) > 2:
        raise ValueError("场上和手牌各列至多两件现装。")
    plain = _read([v for v in values if v != _NORMAL], 2)
    return [_label(g) for g in plain] + [_NORMAL] * values.count(_NORMAL)


def plan_pair_promotion(*, operator, board=None, hand=None, devices=None, shown=False, price=None,
                        budget=None, hand_full=False, round_no=None, level=None, replace_board=None, replace_hand=None):
    data = snapshot("1.0.1")
    unit = next((u for u in data["operators"] if not u["special"] and isinstance(operator, str)
                 and normalize(operator) == normalize(u["name"])), None)
    if not unit:
        raise ValueError("只支持场上一张、手牌一张的同名常驻初始干员。")
    if unit["name"] == "星极":
        raise ValueError("星极两张就会合成。若想取回装备，请用 plan_gear_recovery 核对第二张。")
    for n, lo, hi, label in [(price, 0, 99, "价格"), (budget, 0, 200, "余额"),
                             (round_no, 1, 15, "轮次"), (level, 1, 6, "本数")]:
        if n is not None and (type(n) is not int or not lo <= n <= hi):
            raise ValueError(f"请核对{label}，范围为{lo}至{hi}。")
    if type(shown) is not bool or type(hand_full) is not bool or price is not None and not shown:
        raise ValueError("请核对手牌与眼前商店。只在第三张已展示时指定价格。")
    if shown and level is not None and level < unit["tier"]:
        raise ValueError("该干员高于当前普通商店本数，请核对是否为特殊刷新或奖励。")
    if devices is None:
        devices = []
    if (not isinstance(devices, list) or len(devices) > 3 or any(g not in _DEVICES for g in devices)
            or len(set(devices)) != len(devices)):
        raise ValueError("分别列出拟态物质、博士投影或金博士投影，每种至多一次。")
    gear = {"场上": _gear(board), "手牌": _gear(hand)}
    worn = gear["场上"] + gear["手牌"]
    real = [_item(k) for k in worn if k != _NORMAL]
    if (any(not g.advanced and g.name in _MERGEABLE and n > 1 for g, n in Counter(real).items())
            or any(pair <= {g.name for g in real} for pair in _FUSIONS)
            or worn.count(_NORMAL) + int(_NORMAL in devices) > 1):
        raise ValueError("初始库存中有会立即合成的装备，请按合成后的现状填写。")
    waiting = next((k for k, v in gear.items() if _NORMAL in v), None)
    if waiting and _GOLD in devices:
        raise ValueError("已戴普通投影时只比较等待、拿第三张或拟态。金投影请按未挂普通投影的另一方案计算。")
    if not (waiting or shown or devices):
        raise ValueError("请说明是否已看到第三张，或列出手中的投影和拟态物质。")
    replace = {}
    for side, value in (("场上", replace_board), ("手牌", replace_hand)):
        if value is None:
            continue
        k = _label(_item(value))
        if len(gear[side]) != 2 or k not in gear[side]:
            raise ValueError("指定销毁的必须是对应满格干员已穿的同品质常驻装备。")
        replace[side] = k
    cfg = data["ultimate_shop"]
    price = shop_price(cfg, unit["name"], unit["tier"]) if price is None else price
    rule = cfg["promotion"]
    tier = min(level + rule["tierOffset"], rule["maxTier"]) if level else None
    rows = []

    def merge(action, cost, lost=None, device=None, side=None):
        returned = list(worn)
        re_equip = [g for g in gear["场上"] if g != _NORMAL]
        if lost:
            returned.remove(lost)
            if side == "场上":
                re_equip.remove(lost)
        rows.append(dict(action=action, cost=cost, used=device, allowed=True, destroyed=lost,
                         elite_now="场上", elite_next=None, normals_left=0, promotion=True,
                         reward_tier=tier, returned=returned, still_worn={"场上": [], "手牌": []},
                         re_equip=re_equip))

    if shown:
        reasons = []
        if hand_full:
            reasons.append("先腾一格干员手牌")
        if budget is not None and budget < price:
            reasons.append(f"还差{price - budget}块")
        if reasons:
            rows.append(dict(action="买第三张", allowed=False, cost=price, reason="，".join(reasons)))
        else:
            merge("买第三张", price)
    if waiting:
        now = {side: list(v) for side, v in gear.items()}
        if round_no == 15:
            rows.append(dict(action="等已挂投影", allowed=False, reason="常规末轮没有下轮，不能靠投影升精锐"))
        else:
            rows.append(dict(action="等已挂投影", cost=0, used=_NORMAL, allowed=True, destroyed=None, elite_now=None,
                             elite_next=waiting, normals_left=1, promotion=False, returned=[], still_worn=now, re_equip=[]))
    for device in devices:
        for side, items in gear.items():
            action = f"{device}给{side}"
            lost = replace.get(side)
            if device == _NORMAL and round_no == 15:
                rows.append(dict(action=action, allowed=False, reason="常规末轮没有下轮，普通投影来不及"))
            elif len(items) == 2 and not lost:
                rows.append(dict(action=action, allowed=False, reason="满格，强行装备会销毁一件现装"))
            elif device == _MIMIC:
                merge(action, 0, lost, device, side)
            else:
                now = {k: list(v) for k, v in gear.items()}
                if lost:
                    now[side].remove(lost)
                if device == _NORMAL:
                    now[side].append(device)
                rows.append(dict(action=action, cost=0, used=device, allowed=True, destroyed=lost,
                                 elite_now=side if device == _GOLD else None,
                                 elite_next=side if device == _NORMAL else None, normals_left=1,
                                 promotion=False, returned=[], still_worn=now, re_equip=[]))
    instant = [r for r in rows if r["allowed"] and r["elite_now"] == "场上" and not r["destroyed"]
               and (not r["cost"] or budget is not None)]
    return dict(version=data["version"], operator=unit["name"], round_no=round_no, level=level, gear=gear,
                budget=budget, hand_full=hand_full, price_conditional=shown and budget is None and price > 0 and not hand_full,
                options=rows, safe_board_now=[r["action"] for r in instant],
                safe_reward_now=[r["action"] for r in instant if r["promotion"]],
                scope="社区引擎终极模拟，场上和手牌各一张同名初始，两格常驻装备。未说明按干员手牌有空位。"
                      "各方案从同一状态单独操作，商店购买要有足够余额。满格即使用消耗品也需先销毁一件。"
                      "三合一按原格合法保留场上位置，装备退回需补穿。按正常库存有晋升奖励，缺货可降档。直接投影只升一张，不触发合并奖励。"
                      "普通投影到下回合开始才消耗，须还有下轮。手牌精锐不会自动替换场上。"
                      "不算其他特质、特殊奖励、后续操作、暂存损失或额外得失。")
