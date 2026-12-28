"""Victoria milestone payouts in regulation 1.0.1, with two distinct merge times."""

from collections import Counter, defaultdict
from math import nextafter

from .cancellation import check_cancelled
from .gear_picks import _read


NAME = "plan_hammer_rewards"
# Community engine 8c3c6696, choices.pool_equip_vict (assumed), payHammers,
# SharedItemPool.pick and PlayerState._itemLocations. Only electric has a shop cap.
KINDS = tuple(k + "维式重锤" for k in ("战栗", "坚固", "加速", "灼燃", "电流"))
_BITS = {k: 1 << i for i, k in enumerate(KINDS)}
_ELECTRIC = _BITS["电流维式重锤"]
_SHORT = {k[:2] + s: k for k in KINDS for s in ("", "锤", "重锤")}
_LEVELS = {"type": "integer", "minimum": 0, "maximum": 999}
_HAMMERS = {"type": "array", "items": {"type": "string"}, "maxItems": 24}
TOOL = {
    "type": "function", "name": NAME, "strict": False,
    "description": "规程1.0.1维多利亚每25层领锤、补发、同名自动合成和凑齐种类。按社区假设估算本场前与下轮的脱装概率。",
    "parameters": {"type": "object", "additionalProperties": False, "required": ["layers"], "properties": {
        "layers": dict(_LEVELS, description="本次操作前已有固定层数。"),
        "paid": {"type": "integer", "minimum": 0, "maximum": 39,
                 "description": "此前一共领过几档。过去未激活漏领必须填，始终未领填0。默认旧档都已领。"},
        "active": {"type": "boolean", "description": "本次操作后是否激活，默认已激活。"},
        "gain": dict(_LEVELS, description="还在休整操作时实际新增的固定层，未激活只填无需激活的来源。"),
        "end_gain": dict(_LEVELS, description="休整结束瞬间实际新增的固定层，不含下项慕斯。"),
        "mousse": {"type": "string", "enum": ["普通", "精锐"], "description": "在场慕斯，单独计算结束时加层。"},
        "worn": dict(_HAMMERS, description="己方已经穿着的重锤，按款名逐个填，如加速锤，进阶加金。"),
        "reserve": dict(_HAMMERS, description="己方闲置的重锤。"),
        "other_electric": {"type": "integer", "minimum": 0, "maximum": 99,
                           "description": "上述列表外已占用的电流锤份数，普通一份金两份，缺省按0。"},
    }},
}


def _hammers(items):
    if items is None:
        return ()
    if not isinstance(items, list) or len(items) > 24 or not all(isinstance(i, str) for i in items):
        raise ValueError("请按件列出当前重锤，身上和闲置各至多24件。")
    names = []
    for raw in items:
        name = raw.strip()
        prefix = next((p for p in ("金色", "金", "进阶", "基础") if name.startswith(p)), "")
        stem = name[len(prefix):].lstrip(" ·")
        names.append(prefix + _SHORT.get(stem, stem))
    result = _read(names, 24)
    if any(not g.name.endswith("维式重锤") for g in result):
        raise ValueError("只需填写各款维式重锤。")
    return result


def _draws(initial, worn, stock, immediate, delayed):
    # Track which types have an unpaired base copy, were drawn, have merged,
    # and had an original removed immediately. During deferred delivery the
    # parity still predicts final inventory, but hand/temp pairs merge first.
    states = {(initial, 0, 0, 0, stock): 1}
    for step in range(immediate + delayed):
        check_cancelled()
        following = defaultdict(int)
        for (odd, seen, gold, stripped, left), probability in states.items():
            weight = probability * (4 if left else 5)  # Common denominator 20 per grant.
            for bit in _BITS.values():
                if bit == _ELECTRIC and not left:
                    continue
                now = stripped | (worn & bit) if step < immediate else stripped
                key = (odd ^ bit, seen | bit, gold | (odd & bit), now, left - (bit == _ELECTRIC))
                following[key] += weight
        states = following
    return states


def plan_hammer_rewards(*, layers, paid=None, active=True, gain=0, end_gain=0, mousse=None,
                        worn=None, reserve=None, other_electric=0):
    if (any(type(n) is not int or not 0 <= n <= 999 for n in (layers, gain, end_gain))
            or type(active) is not bool or mousse not in (None, "普通", "精锐")
            or type(other_electric) is not int or not 0 <= other_electric <= 99):
        raise ValueError("层数填0至999的整数，请核对激活、慕斯档位及额外占用份数。")
    prior = layers // 25 if paid is None else paid
    if type(prior) is not int or not 0 <= prior <= layers // 25:
        raise ValueError("已领次数应在零和原层数对应的奖励档数之间。")
    equipped, loose = _hammers(worn), _hammers(reserve)
    items = equipped + loose
    basic = Counter(g.name for g in items if not g.advanced and g.name in KINDS)
    if any(n > 1 for n in basic.values()):
        raise ValueError("已有两件同款基础锤会自动合成。请从领取前的状态开始算。")
    initial = sum(_BITS[k] for k in basic)
    owned = sum(_BITS[k] for k in {g.name for g in items} if k in _BITS)
    wearing = sum(_BITS[g.name] for g in equipped if not g.advanced and g.name in KINDS)
    used = other_electric + sum(1 + int(g.advanced) for g in items if g.name == KINDS[-1])
    stock = max(0, 7 - used)
    bonus = {None: 0, "普通": 3, "精锐": 6}[mousse] if active else 0
    ready = min(999, layers + gain)
    final = min(999, ready + end_gain + bonus)
    immediate = ready // 25 - prior if active else 0
    delayed = final // 25 - ready // 25 if active else 0
    states = _draws(initial, wearing, stock, immediate, delayed)
    rows = {k: dict(name=k, worn_base=bool(wearing & bit), owned=bool(owned & bit),
                    drawn=0, new_gold=0, lost_now=0, lost_by_next=0) for k, bit in _BITS.items()}
    totals = dict(new_gold=0, lost_now=0, lost_by_next=0, new_kind=0, all_five=0)
    counts, kinds = defaultdict(int), defaultdict(int)
    for (odd, seen, gold, now, _), prob in states.items():
        lost = now | (wearing & ~odd)
        counts[(initial.bit_count() + immediate + delayed - odd.bit_count()) // 2] += prob
        kinds[(owned | seen).bit_count()] += prob
        for key, hit in (("new_gold", gold), ("lost_now", now), ("lost_by_next", lost),
                         ("new_kind", seen & ~owned), ("all_five", owned | seen == 31)):
            if hit:
                totals[key] += prob
        for k, bit in _BITS.items():
            row = rows[k]
            for key, mask in (("drawn", seen), ("new_gold", gold), ("lost_now", now), ("lost_by_next", lost)):
                if mask & bit:
                    row[key] += prob

    denominator = 20 ** (immediate + delayed)

    def chance(n):
        return min(nextafter(1., 0.), n / denominator) if n < denominator else 1.

    def distribution(values):
        return [dict(count=n, probability=chance(p)) for n, p in sorted(values.items())]

    for row in [*rows.values(), totals]:
        for key, value in row.items():
            if type(value) is int:
                row[key] = chance(value)
    return dict(version="1.0.1", active=active, layers=layers, paid=prior, paid_assumed=paid is None,
                ready=ready, final=final, mousse_bonus=bonus, immediate=immediate, delayed=delayed,
                catch_up=layers // 25 - prior if active else 0, owed=final // 25 - prior - immediate - delayed,
                next_at=25 * (final // 25 + 1) if final < 975 else None,
                electric_left=stock, other_electric=other_electric, owned_kinds=owned.bit_count(),
                rows=list(rows.values()), probabilities=totals,
                gold_counts=distribution(counts), kind_counts=distribution(kinds),
                expected_gold=sum(n * p for n, p in counts.items()) / denominator,
                scope="社区引擎假设可发的款式等概率，电流按7份扣除已报占用。普通维式和终极不进池。"
                      "只计本次固定层奖励，无其他得失、换装或白铁升装。休整中立即合，点准备触发的下轮先合闲置。"
                      "只跟踪原先佩戴的基础件是否脱下。金件回整备区，需重穿。持有种类不等于场上生效种类。")
