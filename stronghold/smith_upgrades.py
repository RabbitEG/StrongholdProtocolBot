"""Schedule free White Iron upgrades against the next prep-start boundary."""

from collections import Counter

from .equipment_rules import _FUSIONS, _MERGEABLE
from .gear_picks import _label, _read


NAME = "plan_smith_upgrades"
_GEAR = {"type": "array", "items": {"type": "string"}}
TOOL = {
    "type": "function", "name": NAME, "strict": False,
    "description": "白铁借装备升金。按空格和已有装备，排每轮穿哪件、下轮回手哪些。可分开算准备结束时已知的延迟同名合并。",
    "parameters": {"type": "object", "additionalProperties": False, "properties": {
        "equipped": dict(_GEAR, maxItems=2, description="白铁原先佩戴的常驻装备。进阶用金前缀。"),
        "reserve": dict(_GEAR, maxItems=5, description="现在能交给他的闲置装备，急用的排前面。"),
        "occupied": {"type": "integer", "minimum": 0, "maximum": 5, "description": "除reserve以外另占的装备区格数，默认0。"},
        "pending": dict(_GEAR, maxItems=8, description="仅已知点准备后才发的基础可进阶装备，算条件分支。"),
        "on_board": {"type": "boolean", "description": "进入后续休整时白铁在场，默认是。"},
        "round_no": {"type": "integer", "minimum": 1, "maximum": 15, "description": "当前轮次，常规15轮局。"},
        "preps": {"type": "integer", "minimum": 0, "maximum": 14,
                  "description": "还能进入几次休整。给轮次时默认算到第15轮，否则默认只算到下次。"},
    }},
}


def _can_upgrade(item):
    return not item.advanced and item.name in _MERGEABLE


def plan_smith_upgrades(*, equipped=None, reserve=None, pending=None, occupied=0, on_board=True,
                        round_no=None, preps=None):
    if (type(on_board) is not bool or round_no is not None and
            (type(round_no) is not int or not 1 <= round_no <= 15)):
        raise ValueError("请核对白铁是否在场，常规轮次为1至15。")
    limit = 15 - round_no if round_no is not None else 14
    if preps is None:
        preps = limit if round_no is not None else 1
    if type(preps) is not int or not 0 <= preps <= limit:
        raise ValueError("请核对还能进入几次休整，常规第15轮之后不继续升装。")
    wearing = _read([] if equipped is None else equipped, 2)
    bag = _read([] if reserve is None else reserve, 5)
    if type(occupied) is not int or not 0 <= occupied <= 5 - len(bag):
        raise ValueError("请核对装备区，闲置件和其他占用合计最多五格，先处理原有暂存。")
    incoming = _read([] if pending is None else pending, 8)
    if not (wearing or bag or incoming):
        raise ValueError("请列出白铁的现装、可交给他的闲置件或准备结束时获得的装备。")
    if any(not _can_upgrade(g) for g in incoming):
        raise ValueError("延迟取得只支持同名合并的基础常驻装备。")
    stock = wearing + bag
    if (any(n > 1 and _can_upgrade(g) for g, n in Counter(stock).items())
            or any(pair <= {g.name for g in stock} for pair in _FUSIONS)):
        raise ValueError("现有装备会先合成，请按本次准备前合成后的库存填写。")

    fixed = [_label(g) for g in wearing if not _can_upgrade(g)]
    skipped = [_label(g) for g in bag if not _can_upgrade(g)]
    hand = [g.name for g in bag if _can_upgrade(g)]
    carried = [g.name for g in wearing if _can_upgrade(g)]
    scheduled = Counter(g.name for g in incoming)
    # All grants waiting for this boundary are merged from the hand first.
    # With an odd number of matching grants, a pre-existing single joins a
    # pair, wherever it was. Leave it in the bag to save the carrier's slot.
    auto = []
    consumed = []
    added = []
    for name, n in scheduled.items():
        old = name in carried or name in hand
        auto.extend(["金" + name] * ((n + int(old)) // 2))
        if n % 2:
            if old:
                consumed.append(name)
            else:
                added.append(name)

    plan = []
    short = 0
    for step in range(preps):
        take = []
        if on_board:
            take = [k for k in hand if step or k not in consumed][:2 - len(fixed) - len(carried)]
            for k in take:
                hand.remove(k)
            carried.extend(take)
        this_fight = [*fixed, *carried]
        if step == 0:
            carried = [k for k in carried if k not in consumed]
            hand = [k for k in hand if k not in consumed] + added
        upgraded = []
        if on_board:
            upgraded = ["金" + k for k in carried]
            carried.clear()
        merged = auto if not step else []
        slots = occupied + len(skipped) + len(hand) + len(merged) + len(upgraded)
        plan.append(dict(overflow=max(0, slots - 5), slots=slots, prep=step + 1, round_no=None if round_no is None else round_no + step + 1,
                         equip=take, fight=this_fight, merged=merged, upgraded=upgraded,
                         still_worn=fixed + carried))
        # The player hands every completed gold to its intended recipient.
        # Even after filling the next two slots, excess unpaired pieces would
        # expire. Do not invent a later schedule for those items.
        short = max(0, occupied + len(skipped) + len(hand) - 5 - (2 - len(fixed) if on_board else 0))
        if short or not hand or not on_board or len(fixed) == 2:
            break
    return dict(version="1.0.1", preps=preps, round_no=round_no, on_board=on_board,
                original=[_label(g) for g in wearing], fixed=fixed, skipped=skipped, plan=plan,
                occupied=occupied, extra_space_needed=short,
                merged_from_existing=consumed if preps else [], remaining=carried + hand,
                smith_count=sum(len(row["upgraded"]) for row in plan), merge_count=len(auto) if preps else 0,
                scope="普通和精锐白铁相同。进入下次休整先合并，再由在场白铁升装并退回整备区，溢出进暂存。"
                      "不另买第二件，不自动给主力穿。只排给定常驻件，按闲置清单顺序填空位，不替换销毁。"
                      "装备区按五格，暂存需在该轮点准备前移出。后续假设新金装都及时给别人穿上，"
                      "其余占用不变，白铁持续在场或持续在手。其他触发和额外获取另算。")
