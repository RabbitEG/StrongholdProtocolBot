"""Select a representative carry lineup. A preference is not a feasibility rule."""
from dataclasses import dataclass
import json
from pathlib import Path
import re

from .battle_scope import _party_witnesses
from .covenants import ACTIVATION_COUNTS


def chongyue_support(operators, skills, preferences, history, current):
    """Shared player preference for a representative team, scoped to this question."""
    if "重岳" not in operators or "冻河" in skills:
        return False
    selected = skills.get("重岳") or preferences.get("重岳", (1,))[:1]
    if 1 not in selected:
        return False
    for text in reversed((*history, current)):
        text = re.sub(r"\s+", "", text)
        if re.search(r"(?:没有|没带|没上|没|无|不带|不算|不考虑|不用|不上|别带|不含|禁用|去掉|排除|撤掉|不要|下掉|换掉)(?:了)?冻河"
                     r"|冻河(?:换成|换为|下场|不上|不带|去掉|不要|不算|禁用)"
                     r"|(?:无|不带|不用|不要|不考虑)(?:任何|其他|额外)?(?:辅助|队友|拐)|单人(?:伤害|输出|打)|重岳(?:单独打|单打|单挑|单刷)", text):
            return False
        if "冻河" in text or re.search(r"恢复默认|按默认阵容", text):
            break
    return True


CHONGYUE_SUPPORT_GUIDE = (
    "跨群阵容偏好。计算重岳 S1 输出且可自行配队时，默认将冻河 S2 编入同队参与实算，"
    "单独补测仍用 S2。在报告中说明是否带冻河及重岳实际受益次数。"
    "玩家指定的阵容、排除辅助、禁用或其他技能优先，不挤掉指定队员。"
    "不要自行补足未指定的迅捷层数来保证连发。"
)


def chongyue_support_observation(result):
    """Expose what actually ran, leaving the decision to run more cases to the model."""
    rows = set()
    for plan in result.get("plans", []):
        for point in plan.get("points", []):
            for fight in point.get("fights", []):
                panels = fight.get("panels_first_seed", {})
                for slot in plan.get("focus", []):
                    panel = panels.get(slot, {})
                    if panel.get("name", slot) != "重岳" or (panel.get("skill") or {}).get("number") != 1:
                        continue
                    helpers = [p for p in panels.values() if p.get("name") == "冻河"]
                    if not any((p.get("skill") or {}).get("number") == 2 for p in helpers):
                        rows.add("冻河未带 S2" if helpers else "未带冻河")
                        continue
                    stats = fight.get("units", {}).get(slot, {}).get("skill_stats") or {}
                    rows.add("冻河 S2 已触发重岳" if stats.get("tocka_s2_forced_casts") else "未观察到冻河 S2 触发重岳")
    return sorted(rows)


def tier_mentions(text):
    """Read headcounts, without treating the last digit of a layer value as one."""
    text = re.sub(r"\s+", "", text)
    counts = {"三": 3, "六": 6, "3": 3, "6": 6}
    return [(name, counts[m[1]]) for name, minimum in ACTIVATION_COUNTS.items()
            if minimum == 3 and name != "投资人"
            for m in re.finditer(r"(?<![0-9sS])([三六36])(?:人)?" + name[0], text)]


def tier_followup(question, recent, previous):
    """Resolve a bare pair of tier edits only if both bonds identify the latest group topic."""
    pair = tier_mentions(question)
    if len(pair) != 2 or not recent:
        return None
    names = {name for name, _ in pair}
    token = "(?:[三六36]人?(?:" + "|".join(sorted(names | {n[0] for n in names}, key=len, reverse=True)) + "))"
    if len(names) != 2 or not re.fullmatch(r"(?:那|改成|换成)?" + token + r"[、,，+＋]?" + token +
                                          r"(?:呢|怎么样|如何)?[?？]?", re.sub(r"\s+", "", question)):
        return None

    def matches(text):
        return all(n in text or re.search(r"(?:\d[+＋]?层?|[三六]|转职?|主|副)" + n[0], text) for n in names)

    if previous and matches(previous[1]):
        return None
    hits = [item for item in recent if item.topic == "stronghold" and matches(item.question)]
    return hits[0] if len(hits) == 1 and hits[0].id == recent[-1].id else None


@dataclass(frozen=True)
class CarryLineup:
    actor: str
    main: str
    secondary: str
    witness: tuple
    explicit: bool

    @property
    def label(self):
        return f"6{self.main}＋3{self.secondary}"

    def guidance(self):
        source = "玩家指定" if self.explicit else "按主输出的原生大盟约推定，属于实验假设"
        text = f"{self.actor}首选基准为{self.label}（{source}）。"
        if self.witness:
            text += "按人数可尝试：" + "、".join(self.witness) + "。仍须用引擎核对装备和人数。"
        return text + "主结果先报基准。反向搭配可补充，若改用其他基准请说明理由。"

    def fixed_layers(self, question):
        """Only literal shorthand values for this one carry, never a scan or a range."""
        if re.search(r"扫描|范围|每层|每\d|多少层|变化|函数|不同|\d层?\s*[/、,，~～至到-]\s*\d", question):
            return {}
        result = {}
        for name, count in ((self.main, 6), (self.secondary, 3)):
            token = name if name[0] not in "叙维谢炎乌阿" else f"(?:{name}|{name[0]})"
            values = re.findall(r"(?<![0-9.至到/、~-])([1-9]\d{1,2})\s*" + token, question)
            if len(values) == 1:
                result[name] = (int(values[0]), count if self.explicit else None)
        return result

    def measured(self, result):
        if not result.get("complete"):
            return []
        ids = {name: k for k, name in result.get("layer_names", {}).items()}
        matches = []
        for plan in result.get("plans", ()):
            if not any(u["name"] == self.actor and u["uid"] in plan["focus"] for u in plan["roster"]):
                continue
            for point in plan["points"]:
                bonds = point.get("bonds", {})
                a, b = (bonds.get(ids.get(n, n), {}) for n in (self.main, self.secondary))
                if (point.get("complete") and point.get("fights") and a.get("active") and b.get("active")
                        and a.get("count", 0) >= 6 and 3 <= b.get("count", 0) < 6):
                    matches.append(plan["label"])
                    break
        return matches


def carry_lineup(question, operators, engine_root, current):
    """Only infer a direction for a unique native core and a named transfer."""
    if not engine_root or len(operators) != 1 or "转" not in question:
        return None
    if re.search(r"不转|没转|不带转|还是|对比|比较|哪个|两种|双六|都开六|不(?:用|开)六", question):
        return None
    actor, = operators
    path = Path(engine_root) / "data/versions/act3autochess-v3_1_1"
    try:
        bonds = json.loads((path / "bonds.json").read_text())
        units = json.loads((path / "chess.json").read_text())
        roster = {u["name"]: set(u["bonds"]) for u in units.values()
                  if u.get("visible") and u.get("isGolden") and not u.get("isHidden") and not u.get("isDiy")}
        cores = {k: v["name"] for k, v in bonds.items() if v.get("isCore") and v.get("thresholds") == [3, 6]}
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return None
    native = roster.get(actor, set()) & cores.keys()
    if len(native) != 1:
        return None
    home, = native
    q = re.sub(r"\s+", "", question)
    destinations = []
    for k, name in cores.items():
        token = f"(?:{name}|{name[0]})"
        if k != home and re.search(r"转(?:职)?(?:为|成|到)?" + token + "|" + token + r"转(?:职)?(?:的)?" + re.escape(actor), q):
            destinations.append(k)
    if len(destinations) != 1:
        return None
    away, = destinations
    pair = (home, away)
    tiers = tier_mentions(current) or tier_mentions(question)
    directions = {k if count == 6 else (away if k == home else home)
                  for name, count in tiers for k in pair if cores[k] == name}
    for k in pair:
        if re.search(r"主(?:玩|盟约(?:为|是)?)?" + cores[k][0], q):
            directions.add(k)
    if len(directions) > 1 or any(name not in {cores[home], cores[away]} for name, _ in tiers):
        return None
    main = next(iter(directions), home)
    secondary = away if main == home else home
    roster[actor].add(away)
    counts = {main: 6, secondary: 3}
    # Include short support requirements in the candidate, e.g. 满迅捷.
    for k, b in bonds.items():
        if not b.get("isCore") and b.get("thresholds") and re.search(r"(?:满|\d+[+＋]?层?)" + b["name"], q):
            counts[k] = min(b["thresholds"])
    party = ()
    if len(counts) <= 4:
        party = next((team for state, team in _party_witnesses(roster, (actor,), tuple(counts), counts, 8)
                      if state == tuple(counts.values())), ())
    return CarryLineup(actor, cores[main], cores[secondary], party, bool(directions))
