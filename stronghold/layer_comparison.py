"""Side-specific crossover hints. Ambiguous comparisons stay with the planner."""
from dataclasses import dataclass
import json
import re

from .covenants import ACTIVATION_COUNTS

_NAMES = {name: name for name in ACTIVATION_COUNTS}
_NAMES.update({name[0]: name for name in ACTIVATION_COUNTS if name[0] in "叙维谢炎乌阿莱"})
_BOND = "(?:" + "|".join(sorted(_NAMES, key=len, reverse=True)) + ")"
# One left-to-right pass: in 374层莱999层奥术 the 莱 is already consumed.
_TERM = re.compile(
    rf"(?<![\dSs])(?![236]{_BOND}(?:\d+|多少|几)层)"
    rf"(?P<value>多少|几|\d{{1,3}})(?P<unit>层)?(?P<plus>[+＋])?(?P<after>{_BOND})"
    rf"|(?P<before>{_BOND})(?:层数)?(?:需要|要|为|固定在|固定|取|按)?(?P<level>多少|几|\d{{1,3}})层"
)
_SEPARATOR = re.compile(r"相当于|能和|能与|能跟|对比|相比|追平|打平|反超|超过|赶上|追上|和|与|跟|vs", re.I)
_RELATION = re.compile(r"差不多|相当|相近|相等|一样|持平|等伤|交点|追平|打平|反超|超过|赶上|追上")


@dataclass(frozen=True)
class LayerComparison:
    fixed: dict[str, dict[str, int]]
    actor: str
    axis: str
    minimums: set[tuple[str, str]]

    def brief(self):
        rows = []
        for name, levels in self.fixed.items():
            constants = "、".join(f"{key}{value}" + ("+（下限）" if (name, key) in self.minimums else "")
                                  for key, value in levels.items())
            role = f"只扫描{self.axis}层数" if name == self.actor else "固定对照"
            rows.append(f"{name}（{role}）" + ("固定" + constants if constants else ""))
        return "。".join(rows)

    def samples(self, result):
        """Keep each side's measurements tied to the same window, targets and seeds."""
        if not result.get("complete"):
            return
        context = json.dumps([result.get(k) for k in
                              ("model", "metric", "window_s", "targets", "seeds")], sort_keys=True)
        labels = result.get("layer_names") or {}
        for plan in result.get("plans", ()):
            actors = {u["uid"]: u["name"] for u in plan.get("roster", ())
                      if u["uid"] in plan.get("focus", ()) and u["name"] in self.fixed}
            for point in plan.get("points", ()):
                active = {labels.get(k, k): b.get("layers") for k, b in point.get("bonds", {}).items()
                          if b.get("active") and b.get("layers") is not None}
                for uid, name in actors.items():
                    if not any(uid in f.get("units", {}) for f in point.get("fights", ())):
                        continue
                    if any(key not in active or (active[key] < v if (name, key) in self.minimums
                                                 else active[key] != v) for key, v in self.fixed[name].items()):
                        continue
                    if name != self.actor:
                        yield context, name, None
                    elif self.axis in active:
                        yield context, name, active[self.axis]

    def advice(self, samples):
        """Describe missing samples, never adjudicate the answer or invent a crossing."""
        groups = {}
        for context, name, level in samples:
            groups.setdefault(context, {actor: set() for actor in self.fixed})[name].add(level)
        if not groups:
            groups[None] = {actor: set() for actor in self.fixed}

        def coverage(group):
            return sum(min(len(values), 2 if name == self.actor else 1) for name, values in group.items())

        seen = max(groups.values(), key=coverage)
        missing = []
        for name, values in seen.items():
            if name == self.actor and len(values) < 2:
                missing.append(f"{name}符合条件的{self.axis}仅有{len(values)}个不同层数")
            elif not values:
                missing.append(f"{name}缺少同时满足各项层数且已激活的对照")
        if missing and len(groups) > 1:
            missing.append("不同窗口、目标、指标或种子的样本分开统计")
        return self.brief() + "。按已返回的战斗记录，" + "，".join(missing) if missing else ""


def asks_layer_count(text):
    return any((m["value"] or m["level"]) in ("多少", "几") for m in _TERM.finditer(text))


def reversed_comparison(question, operators, previous):
    """Resolve short axis swaps only where both owners are unambiguous."""
    text = re.sub(r"\s+", "", question)
    if not previous or not asks_layer_count(text) or any(name in text for name in operators):
        return None
    if re.search(r"同队|不算|取消|去掉|不带|换人|不考虑|[/、~～]|\d层?[至到-]\d", text):
        return None
    terms = list(_TERM.finditer(text))
    if len(terms) != 2 or re.search(r"\d", _TERM.sub("", text)):
        return None
    prior = comparison(previous[-1], operators)
    if not prior:
        return None
    values = {_NAMES[m["after"] or m["before"]]: m["value"] or m["level"] for m in terms}
    if len(values) != 2 or not values.get(prior.axis, "").isdigit() or any(m["plus"] for m in terms):
        return None
    axis = next(key for key in values if key != prior.axis)
    owners = [name for name, levels in prior.fixed.items() if axis in levels]
    if len(owners) != 1 or values[axis].isdigit():
        return None
    owner = owners[0]
    fixed = {name: dict(levels) for name, levels in prior.fixed.items()}
    fixed[prior.actor][prior.axis] = int(values[prior.axis])
    del fixed[owner][axis]
    return LayerComparison(fixed, owner, axis, prior.minimums - {(owner, axis)})


def comparison(question, operators):
    text = re.sub(r"\s+", "", question)
    if (not operators or not _RELATION.search(text) or not re.search("多少|几", text)
            or re.search(r"同队|同场|同阵容|同一队|\d层?[/、,，~～至到-]\d|(?:取消|不开|不带|不算)盟约", text)):
        return None
    matches = list(re.finditer("|".join(map(re.escape, sorted(operators, key=len, reverse=True))), text))
    if len(matches) != 2 or matches[0][0] == matches[1][0]:
        return None
    left, right = matches
    cut = _SEPARATOR.search(text, left.end(), right.start())
    if not cut:
        return None
    fixed, unknown, minimums = {}, [], set()
    for match, part in ((left, text[:cut.start()]), (right, text[cut.end():])):
        name = match[0]
        levels = fixed[name] = {}
        for m in _TERM.finditer(part.replace(name, "")):
            key = _NAMES[m["after"] or m["before"]]
            value = m["value"] or m["level"]
            if not value.isdigit():
                unknown.append((name, key))
            elif m["unit"] or m["before"] or int(value) > 6 or m["plus"]:
                if key in levels:
                    return None
                levels[key] = int(value)
                if m["plus"]:
                    minimums.add((name, key))
    if len(unknown) != 1:
        return None
    actor, axis = unknown[0]
    if axis in fixed[actor] or not any(levels for name, levels in fixed.items() if name != actor):
        return None
    return LayerComparison(fixed, actor, axis, minimums)
