"""Use the engine's training defaults only on unassigned target axes."""
from dataclasses import dataclass
import re

from .battle_inputs import BattleInputs, separate_target_inputs, target_stat_values


# Mirrors fixedTarget() in tools/stronghold_engine.mjs. These are modelling
# assumptions for unspecified dummies, never the stats of live round-15 bosses.
DEFAULTS = {"defense": 800, "resistance": 30}
_FIELDS = {"defense": r"防(?:御力?)?", "resistance": r"(?:法术抗性?|法抗|抗性?)"}
_LABELS = {"defense": "防御", "resistance": "法抗"}
_MODIFIER = r"(?:无视|穿透|忽略|被?减防|被?减抗|削减|降低|减少|减去|扣除|破防)[^，,。；;！？?]*"


@dataclass(frozen=True)
class TrainingTarget:
    values: dict
    defaults: tuple

    @classmethod
    def for_question(cls, question, inputs: BattleInputs, grid, previous=()):
        if not inputs.fixed:
            return cls({}, ())
        text = separate_target_inputs(re.sub(r"\s+", "", "。".join((*previous, question))))
        base = re.sub(_MODIFIER, "", text)
        values, defaults = {}, []
        for key, pattern in _FIELDS.items():
            value = getattr(inputs, key)
            if getattr(grid, key):
                continue
            if value is not None:
                values[key] = value
                continue
            # Ranges, relative descriptions and open-ended requests are for
            # the model to resolve. Lack of a parsed number alone is not a
            # sufficient reason to collapse an entire scan to one value.
            if (re.search(pattern, base) or re.search(r"双抗|防抗|高甲|低甲|重甲|白板靶|裸靶", base)
                    or re.search(r"不同(?:的)?(?:固定|训练)?靶|多(?:个|种|档)靶|多档属性", base)):
                continue
            values[key] = DEFAULTS[key]
            defaults.append(key)
        return cls(values, tuple(defaults))

    def describe(self):
        return "，".join(f"{_LABELS[k]} {v}" + ("（默认）" if k in self.defaults else "")
                         for k, v in self.values.items())

    def gap(self, result):
        # Resume may load measurements produced before defaults were bound.
        stats = measured_stats(result)
        if stats:
            for key in self.defaults:
                if stats[_LABELS[key]] != self.values[key]:
                    return f"恢复的固定靶{_LABELS[key]}与本题默认值 {self.values[key]} 不符，请按当前条件重新测量。"
        return ""

    def bind(self, args, *, packet=False, scan=False):
        """Prepare a fresh submission. Never change a restored observation."""
        if packet:
            key = {"physical": "defense", "arts": "resistance"}.get(args.get("damage_type"))
            if key in self.values:
                # This tool takes the stat after target debuffs, before penetration.
                value = max(0, self.values[key])
                if args.get("mitigation_stat") != value:
                    args["mitigation_stat"] = value
                    return True
            return False
        dest = args if scan else args.get("target")
        if not isinstance(dest, dict) or (not scan and dest.get("kind") != "fixed"):
            return False
        changed = False
        for key, value in self.values.items():
            # Keep explicit auxiliary battle conditions available. The main
            # result is checked independently by BattleInputs.gap.
            if not scan and key not in self.defaults and key in dest:
                continue
            if dest.get(key) != value:
                dest[key] = value
                changed = True
        return changed

    def conflict(self, text):
        """Check unambiguous *base* stat descriptions, not effective values."""
        if not self.values:
            return ""
        for clause in re.split(r"[。；;！？!?\n]", text):
            if not re.search(r"固定靶|训练靶|普通靶|木桩|靶子|目标基础|靶场", clause):
                continue
            if re.search(r"若|假如|如果|例如|改成|改为|换成|另测|不是|并非|无视|穿透|减防|减抗|降低|削减|有效防|有效法抗|破防", clause):
                continue
            for key, value in self.values.items():
                found = target_stat_values(separate_target_inputs(re.sub(r"\s+", "", clause)), _FIELDS[key])
                if len(found) == 1 and found[0] != value:
                    return f"固定靶基础{_LABELS[key]}应为 {value}，文中写成了 {found[0]}。请核对题设与实测值。"
        return ""


def measured_stats(result):
    if result.get("target_kind") != "fixed":
        return None
    targets = result.get("targets") or {}
    if len(targets) != 1:
        return None
    stats = next(iter(targets.values())).get("stats") or {}
    if "def" in stats and "res" in stats:
        return {"防御": stats["def"], "法抗": stats["res"]}
    return None
