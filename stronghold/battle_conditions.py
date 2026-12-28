"""Carry-specific equipment and opening aura conditions for measured battle plans."""

import json
import re
from dataclasses import dataclass, replace
from math import dist
from pathlib import Path


@dataclass(frozen=True)
class BattleConditions:
    agility: str = ""
    item: str = ""
    item_ids: tuple[str, ...] = ()
    holder: str = ""
    bond: str = ""
    bond_name: str = ""
    outside_distance: int = 0

    @property
    def description(self) -> str:
        conditions = []
        if self.agility:
            conditions.append(f"有灵巧层数时，核对{self.agility}在每个目标的实测开场面板均有灵巧覆盖。")
        if self.item:
            conditions.append(f"有{self.bond_name}层数时给{self.holder}装备{self.item}，零层时全队移除此装备。")
        if self.outside_distance:
            conditions.append(f"各方案的受测输出位都须离固定目标中心严格大于 {self.outside_distance} 格。")
        return "".join(conditions)

    def distance_mismatches(self, result: dict) -> list[dict]:
        if not self.outside_distance:
            return []
        failures = []
        for plan in result["plans"]:
            for target, profile in result["targets"].items():
                position = profile.get("position")
                placements = plan.get("placements", {}).get(target, {})
                for slot in plan["focus"]:
                    coords = placements.get(slot)
                    distance = dist(position, coords[:2]) if position is not None and coords is not None else None
                    if distance is None or distance <= self.outside_distance:
                        failures.append({"plan": plan["label"], "target": target, "slot": slot,
                                         "distance": round(distance, 3) if distance is not None else None})
        return failures

    def prepare(self, arguments: dict) -> dict:
        if not self.agility or not isinstance(arguments.get("plans"), list):
            return arguments
        sweep = arguments.get("sweep")
        swept = isinstance(sweep, dict) and sweep.get("bond") in ("skillfulShip", "灵巧")
        axes = (arguments.get("matrix") or {}).get("layers", {}) if isinstance(arguments.get("matrix"), dict) else {}
        swept |= isinstance(axes, dict) and bool({"灵巧", "skillfulShip"} & axes.keys())
        plans = []
        for plan in arguments["plans"]:
            if not isinstance(plan, dict):
                return arguments
            layers = plan.get("layers") or {}
            if isinstance(layers, dict) and (swept or layers.get("skillfulShip") or layers.get("灵巧")):
                old = plan.get("agility_recipients", [])
                if isinstance(old, list) and self.agility not in old:
                    plan = dict(plan, agility_recipients=[*old, self.agility])
            plans.append(plan)
        return dict(arguments, plans=plans)

    def matches(self, plan: dict, point: dict) -> bool:
        bonds = point.get("bonds", {})
        if self.item:
            ids = set(self.item_ids)
            equipped = [u["name"] for u in plan["roster"] if ids.intersection(u.get("items", ()))]
            if bonds.get(self.bond, {}).get("layers", 0) > 0:
                if self.holder not in equipped:
                    return False
            elif equipped:
                return False
        if self.agility and bonds.get("skillfulShip", {}).get("layers", 0) > 0:
            slots = [u["uid"] for u in plan["roster"] if u["name"] == self.agility]
            fights = point.get("fights", [])
            return bool(slots and fights and all(any(
                f.get("panels_first_seed", {}).get(s, {}).get("agility_covered") for s in slots
            ) for f in fights))
        return True


_AURA = re.compile(r"(?<!不)(?<!没)(?<!没法)(?<!未)(?:吃(?:到|满)?|享受|获得)[\d\s层+/＋、\u3400-\u9fff]{0,48}?灵巧")
_CONDITIONAL_ITEM = re.compile(
    r"(?:不叠|不开|不选)\s*(?P<bond>[\u3400-\u9fff]{1,7}?)\s*就?(?:没有|不带|不给)\s*"
    r"(?P<item>[\u3400-\u9fff]{2,12})[，,、。；;]\s*(?:叠|开|选)(?:了|到)?.{0,16}?(?:给到|给)\s*(?P<holder>[^，,。；;！？?!\s]+)"
)
_DISTANCE_NUMBER = r"[1-9一二两三四五六七八九]"
_OUTSIDE_DISTANCE = re.compile(
    rf"(?<!不)(?<!不能)(?<!无法)(?:都(?:能|可以)?(?:稳定)?打|(?:能|可以)?稳定(?:打|输出)|只算|"
    rf"(?:都|均)?(?:在|位于|处于|站在))\s*(?P<distance>{_DISTANCE_NUMBER})\s*格(?:以)?外"
)
_DISTANCE_GREATER = re.compile(
    rf"距离[^，。；;！？?!]{{0,16}}?(?<!不)(?<!未)(?<!不能)(?<!无法)(?<!不可)"
    rf"(?:超过|大于|多于)\s*(?P<distance>{_DISTANCE_NUMBER})\s*格"
)
_DISTANCE_EDIT = re.compile(
    rf'距离(?:从\s*{_DISTANCE_NUMBER}\s*格(?:以)?外)?'
    rf'(?:改成|改为|换成|设成|设为|调整成|调整为|调成|调到|为|是)\s*'
    rf'(?P<distance>{_DISTANCE_NUMBER})\s*格(?:以)?外'
)
_DISTANCE_RELEASE = re.compile(
    rf'(?:不(?:再)?限制|不(?:再)?要求|不用|不必|无需限制|无需|取消|放开|不限)(?:站位|站在|站|输出|攻击)?'
    rf'(?:的)?(?:距离|射程|{_DISTANCE_NUMBER}格(?:以)?外)'
    rf'|距离(?:不(?:再)?限制|不限|无需限制|不作限制|不做限制|取消限制|无要求)'
    rf'|取消(?:{_DISTANCE_NUMBER}格(?:以)?外|距离)(?:的)?(?:限制|要求)'
)


def _one_battle_conditions(question, names, engine_root) -> BattleConditions:
    names = tuple(names)
    outside = _OUTSIDE_DISTANCE.search(question) or _DISTANCE_GREATER.search(question) or _DISTANCE_EDIT.search(question)
    distance = outside["distance"].replace("两", "二") if outside else "0"
    outside_distance = int(distance) if distance.isascii() else "零一二三四五六七八九".index(distance)
    aura = _AURA.search(question)
    recipient = ""
    mixed_coverage = re.search(r"吃不到|无覆盖|不受光环|没(?:有)?覆盖|不吃灵巧", question)
    if aura and not mixed_coverage and not re.search(r"不(?:吃|考虑)|吃不到", aura[0]):
        before = re.split(r"[。；;！？?!]", question[:aura.start()])[-1]
        if not re.search(r"(?:能否|能不能|是否|能不能够|不(?:需要|考虑|用)|无需|假如不|能)$", before.rstrip()):
            matches = [(before.rfind(name), name) for name in names if name in before]
            recipient = max(matches)[1] if matches else names[0] if len(names) == 1 else ""
    item = _CONDITIONAL_ITEM.search(question)
    if not item or not engine_root:
        return BattleConditions(agility=recipient, outside_distance=outside_distance)
    holder = next((name for name in sorted(names, key=len, reverse=True) if item["holder"].startswith(name)), "")
    if not holder:
        return BattleConditions(agility=recipient, outside_distance=outside_distance)
    path = Path(engine_root) / "data/versions/act3autochess-v3_1_1"
    bonds = json.loads((path / "bonds.json").read_text())
    matching_bonds = [(k, b["name"]) for k, b in bonds.items() if b["name"].startswith(item["bond"])]
    items = json.loads((path / "items.json").read_text())
    query = item["item"].removeprefix("普通").removeprefix("精锐")
    by_name = {}
    for key, record in items.items():
        if record.get("itemType") != "EQUIP" or (
            item["item"].startswith("精锐") and not record.get("isGolden")
            or item["item"].startswith("普通") and record.get("isGolden")
        ):
            continue
        title = record["name"]
        if query in {title, title.replace("维式重锤", "锤子")}:
            by_name.setdefault(title, []).append(key)
    if len(matching_bonds) != 1 or len(by_name) != 1:
        return BattleConditions(agility=recipient, outside_distance=outside_distance)
    (bond_id, bond_name), = matching_bonds
    (title, ids), = by_name.items()
    return BattleConditions(recipient, title, tuple(ids), holder, bond_id, bond_name, outside_distance)


def bond_switch(text):
    """Read an unambiguous whole-experiment bond switch, not a comparison axis."""
    bond = r"(?:所有|全部|任何|任意)?盟约"
    no = r"(?:无|没有|没|没开|没开通|未开|不加|不计(?:算)?|忽略|排除|不算|不开(?:启)?|没开启|不用|不要|不带|不吃|不考虑|不启用|不激活|不触发|不使用|关闭|禁用|取消)" + bond
    yes = r"(?:有|启用|激活|开启|使用|恢复|打开)" + bond
    # Equipment and layers are distinct from the effects of active bonds.
    suffix = r"(?!层数|层|装备|道具|转职器|人数|数量|等级|门槛|限制|要求)"
    no += suffix
    yes += suffix
    if re.search(r"有无(?:任何|所有|全部)?盟约|盟约(?:有无|开关|是否开启)", text):
        return None, True
    matches = sorted([(m.start(), m.end(), True) for m in re.finditer(no, text)] +
                     [(m.start(), m.end(), False) for m in re.finditer(yes, text)])
    matches = [m for m in matches if not re.search(r"(?:额外|再|多|不|没|未)$", text[max(0, m[0]-3):m[0]])]
    if not matches:
        return None, False
    values = {m[2] for m in matches}
    if len(values) > 1:
        # Explicit modifications are sequential; a comparison is not.
        if re.search(r"对比|比较|分别|还是|两种|有无|是否|与否|哪个好", text):
            return None, True
        last = matches[-1]
        if re.search(r"改为|改成|换成|换为|切换|改回|恢复", text[max(0,last[0]-5):last[0]]):
            return last[2], True
        return None, True
    return matches[-1][2], True


def requested_battle_conditions(question, names, engine_root, *, previous=()) -> BattleConditions:
    """Merge explicitly related player turns oldest first, including cancellations."""
    condition = BattleConditions()
    for turn in (*previous, question):
        if not isinstance(turn, str):
            continue
        parsed = _one_battle_conditions(turn, names, engine_root)
        if parsed.agility:
            condition = replace(condition, agility=parsed.agility)
        if re.search(r'(?:不(?:再)?要求|不(?:再)?需要|取消|不考虑|无需|不要|不吃|吃不到|没有|无)'
                     r'.{0,10}(?:灵巧覆盖|灵巧光环|灵巧)|(?:灵巧覆盖|灵巧光环).{0,8}'
                     r'(?:不要求|不需要|取消|不限)', turn):
            condition = replace(condition, agility='')
        if bond_switch(re.sub(r'\s+', '', turn))[0]:
            condition = replace(condition, agility='')
        if parsed.item:
            condition = replace(condition, item=parsed.item, item_ids=parsed.item_ids,
                                holder=parsed.holder, bond=parsed.bond, bond_name=parsed.bond_name)
        elif condition.item and re.search(r'(?:不(?:再)?要求|取消|不需要|不限制).{0,12}(?:装备|配装|携带)', turn):
            condition = replace(condition, item='', item_ids=(), holder='', bond='', bond_name='')
        for clause in re.split(r'[，,。；;！？?!\n]', turn):
            if _DISTANCE_RELEASE.search(clause):
                condition = replace(condition, outside_distance=0)
                continue
            nums = re.findall(rf'({_DISTANCE_NUMBER})\s*格(?:以)?外', clause)
            if len(set(nums)) > 1 and re.search(r'还是|或者|对比|分别|各自|比较', clause):
                condition = replace(condition, outside_distance=0)
                continue
            match = _OUTSIDE_DISTANCE.search(clause) or _DISTANCE_GREATER.search(clause) or _DISTANCE_EDIT.search(clause)
            if match:
                value = match['distance'].replace('两', '二')
                distance = int(value) if value.isascii() else '零一二三四五六七八九'.index(value)
                condition = replace(condition, outside_distance=distance)
    return condition
