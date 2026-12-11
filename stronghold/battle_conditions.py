"""Carry-specific equipment and opening aura conditions for measured battle plans."""

import json
import re
from dataclasses import dataclass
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
_OUTSIDE_DISTANCE = re.compile(r"(?<!不)(?<!不能)(?<!无法)(?:都(?:能|可以)?(?:稳定)?打|(?:能|可以)?稳定(?:打|输出)|只算)\s*"
                               r"(?P<distance>[1-9一二两三四五六七八九])\s*格(?:以)?外")


def requested_battle_conditions(question, names, engine_root) -> BattleConditions:
    names = tuple(names)
    outside = _OUTSIDE_DISTANCE.search(question)
    distance = outside["distance"].replace("两", "二") if outside else "0"
    outside_distance = int(distance) if distance.isascii() else "零一二三四五六七八九".index(distance)
    aura = _AURA.search(question)
    recipient = ""
    if aura and not re.search(r"不(?:吃|考虑)|吃不到", aura[0]):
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
