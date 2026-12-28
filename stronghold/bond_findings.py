"""Cross-check explicit claims against consistently verified bond states."""
from dataclasses import dataclass
import json
from pathlib import Path
import re


_CONDITIONAL = re.compile(
    r"如果|假如|假设|假定|假使|倘若|若是|若|一旦|可能|不一定|不等于|不代表|并不意味着|"
    r"不能说明|不能认为|并非所有|不是所有|未必|也许|或许|"
    r"(?:激活|开启|触发)(?:后|时|的话|的情况下|需要|需|须|要求|门槛|条件)|"
    r"(?:未激活|没激活)(?:时|前|之前|的情况下|的话)|"
    r"激活[^，,。；;]{0,8}(?:需要|需|须|要求|门槛|条件)|"
    r"(?:要|需|满足|要求|达到)[^，,。；;]{0,16}(?:人|位|干员|成员)[^，,。；;]{0,6}激活"
)
_VERB = r"激活"
_CONFLICT = "答复中的盟约激活状态与已核验实验不符，请以实际阵容记录为准，并重新检查因此受影响的伤害与结论。"


@dataclass(frozen=True)
class BondFindings:
    # Name -> (count, activation, layers). None means the particular value varies.
    states: dict
    all_elite: bool = False

    @property
    def summary(self):
        rows = []
        for name, (count, active, layers) in sorted(self.states.items()):
            if active is None:
                continue
            text = name + ("已激活" if active else "未激活")
            if count is not None:
                text += f"（{count}人）"
            if layers is not None:
                text += f"，{layers}层"
            rows.append(text)
        return "各组实测中一致的盟约状态如下。\n" + "。".join(rows) + "。" if rows else ""

    def conflict(self, text):
        if not isinstance(text, str):
            return ""
        for sentence in re.split(r"[。！？!?\n]", text):
            if (not sentence or _CONDITIONAL.search(sentence)
                    or re.search(r"并非|不是|不确定|不代表|不意味着|不等于|不要|不应|不该|禁止", sentence)):
                continue
            clauses = re.split(r"[，,；;]|(?:但是|但|而|不过|然而)", sentence)
            for clause in clauses:
                clause = re.sub(r"\s+", "", clause)
                if not clause or re.search(r"并非|不是|不等于|不代表|不意味着", clause):
                    continue
                if self.all_elite and self.states.get("绝技", (None, None))[1] is True:
                    exclusive = re.search(r"(?:其他|其余|剩余|余下|全部|所有|全队)(?:\d+|[一二两三四五六七八九十]+)?"
                                          r"(?:名|位|个)?(?:干员|人|成员|队友)?(?:都|均)?(?:仅享受|只享受|只吃|仅吃)"
                                          r"(.+?)(?:\d+层)?(?:的加成|加成)?[！!。.）)]?$", clause)
                    if exclusive and exclusive[1] != "绝技" and exclusive[1] in self.states:
                        return "全员均为精锐且绝技已激活。其他成员也受绝技影响，请勿漏计共同加成。"
                if any(active is True for _, active, _ in self.states.values()):
                    none = r"(?:尚未|没有|没能|没|未|不曾|不)"
                    if re.search(rf"{none}(?:自然)?{_VERB}(?:任何|任一|一个)?盟约|"
                                 rf"(?:所有|全部|任何)?盟约(?:都|均)?{none}(?:被|自然)?{_VERB}|"
                                 rf"{none}(?:任何|任一)盟约(?:被)?{_VERB}", clause):
                        return _CONFLICT
            # Parse only tightly formed state statements.  In a coordinated
            # phrase the one negation applies to the whole list, rather than
            # assigning the verb to each nearby name independently.
            names = [name for name, (_, active, _) in self.states.items() if active is not None]
            if names:
                token = "(?:" + "|".join(re.escape(name) for name in sorted(names, key=len, reverse=True)) + ")"
                member = token + r"(?:盟约)?(?:[:：=]?\d+(?:人|位|层)?)?"
                # Prefix form does not use comma as a list separator: in
                # "未激活甲，乙已激活" it marks a new assertion.
                suffix_list = member + r"(?:(?:、|，|,|和|与|及|以及)" + member + r")*"
                prefix_list = member + r"(?:(?:、|和|与|及|以及)" + member + r")*"
                adverbs = r"(?:(?:目前|当前|现在|已经|已|自然|仍然|仍|都|均|全部|成功|被|还|也))*"
                negation = r"(?:尚未|仍未|未能|没有|没能|不曾|没|未|不)"
                suffix = re.compile(r"(?P<names>" + suffix_list + r")(?:[，,])?" + adverbs
                                    + r"(?P<negative>" + negation + r")?" + adverbs + r"激活")
                prefix = re.compile(adverbs + r"(?P<negative>" + negation + r")?" + adverbs
                                    + r"激活(?P<names>" + prefix_list + r")")
                # Search entire sentence, so commas inside a list are kept.
                # Conditional sentences were excluded above.
                for pattern in (suffix, prefix):
                    for match in pattern.finditer(re.sub(r"\s+", "", sentence)):
                        claimed = not bool(match.group("negative"))
                        for named in re.findall(token, match.group("names")):
                            if self.states[named][1] != claimed:
                                return _CONFLICT

        return ""


def bond_facts(results, engine_root):
    """Return common observed bond states; unverified scenes never become evidence."""
    if not engine_root or not isinstance(results, (list, tuple)):
        return None
    path = Path(engine_root) / "data/versions/act3autochess-v3_1_1/bonds.json"
    try:
        with path.open(encoding="utf8") as stream:
            names = {key: row["name"] for key, row in json.load(stream).items() if isinstance(row.get("name"), str)}
    except (OSError, ValueError, TypeError, AttributeError):
        return None

    scenes = []
    all_elite = True
    for result in results:
        if (not isinstance(result, dict) or not result.get("_partial_verified")
                or not result.get("complete") or result.get("warnings")):
            continue
        for plan in result.get("plans", ()):
            for point in plan.get("points", ()):
                fights = point.get("fights")
                bonds = point.get("bonds")
                if (not point.get("complete") or not isinstance(bonds, dict) or not isinstance(fights, list)
                        or not fights or any(not isinstance(fight, dict) or fight.get("warnings") for fight in fights)):
                    continue
                scenes.append(bonds)
                roster = plan.get("roster") or ()
                all_elite = all_elite and bool(roster) and all(
                    isinstance(u, dict) and isinstance(u.get("uid"), str)
                    and isinstance(panels := fight.get("panels_first_seed"), dict)
                    and isinstance(panel := panels.get(u["uid"]), dict) and panel.get("elite") is True
                    for fight in fights for u in roster)
    if not scenes:
        return None

    common = set(scenes[0])
    for scene in scenes[1:]:
        common.intersection_update(scene)
    states = {}
    for key in common:
        if key not in names:
            continue
        rows = [scene[key] for scene in scenes]
        if not all(isinstance(row, dict) and type(row.get("active")) is bool for row in rows):
            continue
        def common_value(field, expected):
            values = [row.get(field) for row in rows]
            return values[0] if all(type(v) is expected and v == values[0] for v in values) else None
        states[names[key]] = (common_value("count", int), common_value("active", bool), common_value("layers", int))
    finding = BondFindings(states, all_elite)
    return finding if finding.summary else None
