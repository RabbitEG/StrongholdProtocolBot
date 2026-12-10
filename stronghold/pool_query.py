"""Declarative filters and exact conditional queries over the pre-match shop."""

from collections import Counter, defaultdict
from fractions import Fraction
from typing import Callable

from .pool_state import BanRules, ShopState, ban_states, determining_covenants, resolve_mode, snapshot
from .reinforcements import reinforcement_profile
from .store import KnowledgeStore, normalize


_PROFESSIONS = dict(zip(
    ("PIONEER", "WARRIOR", "TANK", "SNIPER", "CASTER", "MEDIC", "SUPPORT", "SPECIAL"),
    ("先锋", "近卫", "重装", "狙击", "术师", "医疗", "辅助", "特种"),
    strict=True,
))

_STRINGS = {"type": "array", "items": {"type": "string"}}
_SELECTOR = {"$ref": "#/$defs/selector"}
_COUNT = {"$ref": "#/$defs/count"}
_EVENT = {"$ref": "#/$defs/event"}
POOL_QUERY_PROPERTIES = {
    "mode": {"type": "string", "description": "默认终极模拟。也可用标准模拟、规程等级1等具体名称。"},
    "difficulty": {"type": "string", "description": "可选，与玩法一起指定难度名或快照标识，例如 ABYSS。"},
    "version": {"type": "string"},
    "solo_policy": {"type": "string", "enum": ["first_group", "uniform_group"]},
    "known_banned": _STRINGS,
    "known_active": _STRINGS,
    "given": _EVENT,
    "events": {"type": "object", "additionalProperties": _EVENT, "description": "事件名到事件的映射。"},
    "metric": _COUNT,
    "catalog": _SELECTOR,
    "roster": _SELECTOR,
    "combinations": {
        "type": "object", "additionalProperties": False,
        "properties": {
            "where": _EVENT, "offset": {"type": "integer"}, "limit": {"type": "integer", "maximum": 50},
            "score": {"type": "array", "items": {"type": "object",
                      "properties": {"count": _COUNT, "event": _EVENT, "weight": {"type": "integer"}},
                                                "additionalProperties": False}},
        },
    },
    "personal": {"type": "object", "description": "可选个人池：picks 是自选配置列表，已登记的外援可只填 name；"
                                                  "其他外援需填 name、tier 和 covenants。owned_presets 是拥有的常驻干员名。"},
}
POOL_QUERY_DEFINITIONS = {
    "selector": {
        "type": "object", "additionalProperties": False,
        "properties": {
            "names": _STRINGS, "tier": {"type": "integer", "minimum": 1, "maximum": 6},
            "covenants": _STRINGS, "profession": _STRINGS, "branch": _STRINGS,
            "anti_air": {"type": "boolean"}, "trait_category": _STRINGS, "trait_contains": _STRINGS,
            "stacking": {"type": "boolean"}, "acquisition": _STRINGS,
            "all": {"type": "array", "items": _SELECTOR}, "any": {"type": "array", "items": _SELECTOR}, "not": _SELECTOR,
        },
    },
    "count": {
        "type": "object", "additionalProperties": False,
        "properties": {"operators": _SELECTOR, "bonds": _STRINGS},
    },
    "event": {
        "type": "object", "additionalProperties": False,
        "properties": {
            "count": _COUNT, "relation": {"type": "string", "enum": ["all", "none", "some"]},
            "at_least": {"type": "integer"}, "at_most": {"type": "integer"}, "exactly": {"type": "integer"},
            "all": {"type": "array", "items": _EVENT}, "any": {"type": "array", "items": _EVENT}, "not": _EVENT,
        },
    },
}


def _object(value, fields, label):
    if not isinstance(value, dict) or value.keys() - set(fields):
        raise ValueError(f"{label} 必须是对象，可用字段为 {'、'.join(fields)}")
    return value


def _array(value, label, limit=160):
    if not isinstance(value, list) or len(value) > limit:
        raise ValueError(f"{label} 应为最多 {limit} 项的数组")
    return value


def _strings(value, label):
    values = _array(value, label) if isinstance(value, list) else [value]
    if any(not isinstance(item, str) or not item.strip() or len(item) > 180 for item in values):
        raise ValueError(f"{label} 应为非空文字")
    return tuple(values)


def _integer(value, label, lower, upper):
    if type(value) is not int or not lower <= value <= upper:
        raise ValueError(f"{label} 应为 {lower} 至 {upper} 的整数")
    return value


def _ratio(numerator: int, denominator: int) -> dict:
    fraction = Fraction(numerator, denominator) if denominator else None
    return {"mass_numerator": numerator, "mass_denominator": denominator,
            "fraction": str(fraction) if fraction is not None else None,
            "probability": float(fraction) if fraction is not None else None}


def _catalog(store: KnowledgeStore, data: dict, profile: dict, rules: BanRules, personal: dict | None) -> tuple[dict, ...]:
    status = store.status()
    version_matches = (status.get("patch") == data["version"] and status.get("season") == data["season"]
                       and normalize(str(status.get("sequence"))) == normalize(data["sequence"]))
    references = {row["names"][0]: row for row in store.roster()} if version_matches else {}
    entries = []
    for row in data["operators"]:
        if row["special"]:
            continue
        reference = references.get(row["name"], {})
        entries.append(dict(row, aliases=reference.get("names", [row["name"]])[1:], acquisition="常驻",
                            trait_category=reference.get("trait_category"),
                            traits=[trait for key in ("initial_trait", "elite_trait") if (trait := reference.get(key))]))
    if personal is None:
        return tuple(entries)
    _object(personal, ("picks", "owned_presets"), "personal")
    if "owned_presets" in personal:
        owned = {normalize(name) for name in _strings(personal["owned_presets"], "owned_presets")}
        unknown = owned - {normalize(entry["name"]) for entry in entries}
        if unknown:
            raise ValueError("owned_presets 包含未识别的常驻干员")
        for entry in entries:
            entry["form"] = "本体" if normalize(entry["name"]) in owned else (
                "原型" if entry["prototype_id"] else "未载明原型")
    limits = profile["custom_limits"]
    picked = Counter()
    used = {normalize(entry["name"]) for entry in entries}
    for pick in _array(personal.get("picks", []), "picks", sum(limits.values())):
        _object(pick, ("name", "tier", "covenants", "profession", "branch", "anti_air"), "自选干员")
        requested, = _strings(pick.get("name"), "自选干员名")
        defaults = reinforcement_profile(requested) or {}
        name = defaults.get("name", requested)
        tier = _integer(pick.get("tier", defaults.get("tier")), "自选阶级", 5, 6)
        covenants = list(_strings(pick.get("covenants", defaults.get("covenants")), "自选盟约"))
        if normalize(name) in used:
            raise ValueError(f"自选干员「{name}」与常驻或其他自选重名")
        rules.mask(covenants)
        picked[tier] += 1
        if picked[tier] > limits.get(str(tier), 0):
            raise ValueError(f"{tier} 阶自选超出该模式上限")
        used.add(normalize(name))
        air = pick.get("anti_air")
        if air is not None and type(air) is not bool:
            raise ValueError("自选 anti_air 应为 true 或 false")
        aliases = [requested] if requested != name else []
        entries.append({"name": name, "tier": tier, "covenants": covenants, "aliases": aliases, "acquisition": "自选",
                        "profession": pick.get("profession", defaults.get("profession")),
                        "branch": pick.get("branch", defaults.get("branch")), "basic_anti_air": air,
                        "traits": [], "trait_category": None, "form": "自选"})
    return tuple(entries)


class Conditions:
    """Compile set selectors and bounded Boolean predicates into bit operations."""

    def __init__(self, operators: tuple[dict, ...], rules: BanRules):
        self.operators = operators
        self.rules = rules
        self.everyone = (1 << len(operators)) - 1
        self.exact = {normalize(row["name"]): 1 << index for index, row in enumerate(operators)}
        self.aliases = defaultdict(int)
        for index, row in enumerate(operators):
            for alias in row["aliases"]:
                self.aliases[normalize(alias)] |= 1 << index
        self.budget = 250

    def _node(self, depth: int):
        self.budget -= 1
        if self.budget < 0 or depth > 10:
            raise ValueError("查询表达式过长或嵌套过深")

    def _resolve_names(self, names) -> int:
        mask = 0
        for name in _strings(names, "names"):
            key = normalize(name)
            found = self.exact.get(key) or self.aliases[key]
            if not found or found.bit_count() > 1:
                raise ValueError(f"「{name}」没有唯一的干员匹配，请给出常驻干员全名")
            mask |= found
        return mask

    def selector(self, spec: dict, depth: int = 0) -> int:
        self._node(depth)
        fields = ("names", "tier", "covenants", "profession", "branch", "anti_air", "trait_category",
                  "trait_contains", "stacking", "acquisition", "all", "any", "not")
        _object(spec, fields, "干员筛选")
        mask = self._resolve_names(spec["names"]) if "names" in spec else self.everyone
        for op in ("all", "any"):
            if op not in spec:
                continue
            child_mask = self.everyone if op == "all" else 0
            for child in _array(spec[op], op, 30):
                selected = self.selector(child, depth + 1)
                child_mask = child_mask & selected if op == "all" else child_mask | selected
            mask &= child_mask
        if "not" in spec:
            mask &= ~self.selector(spec["not"], depth + 1)
        checks = []
        if "tier" in spec:
            tiers = spec["tier"] if isinstance(spec["tier"], list) else [spec["tier"]]
            wanted = {_integer(tier, "tier", 1, 6) for tier in _array(tiers, "tier", 6)}
            checks.append(lambda row: row["tier"] in wanted)
        if "covenants" in spec:
            covenants = set(_strings(spec["covenants"], "covenants"))
            self.rules.mask(covenants)
            checks.append(lambda row: bool(covenants.intersection(row["covenants"])))
        if "anti_air" in spec:
            air = spec["anti_air"]
            if type(air) is not bool:
                raise ValueError("anti_air 应为 true 或 false")
            checks.append(lambda row: row["basic_anti_air"] is air)
        if "stacking" in spec:
            stacking = spec["stacking"]
            if type(stacking) is not bool:
                raise ValueError("stacking 应为 true 或 false")
            checks.append(lambda row: row["trait_category"] is not None
                          and (row["trait_category"] in {"持续叠加", "单次叠加"}) is stacking)
        if "trait_contains" in spec:
            keywords = _strings(spec["trait_contains"], "trait_contains")
            checks.append(lambda row: any(word in trait for word in keywords for trait in row["traits"]))
        for field in ("profession", "branch", "trait_category", "acquisition"):
            if field in spec:
                values = _strings(spec[field], field)
                if field == "profession":
                    values = tuple(_PROFESSIONS.get(value.upper(), value) for value in values)
                checks.append(lambda row, field=field, values=values:
                              _PROFESSIONS.get(row[field], row[field]) in values if field == "profession"
                              else row[field] in values)
        needs_traits = bool({"stacking", "trait_contains", "trait_category"} & spec.keys())
        for index, row in enumerate(self.operators):
            bit = 1 << index
            if not mask & bit:
                continue
            if needs_traits and row["acquisition"] == "常驻" and row["trait_category"] is None:
                raise ValueError("需要与快照同版本的本地干员特质资料才能按特质筛选")
            if not all(check(row) for check in checks):
                mask &= ~bit
        return mask

    def metric(self, spec: dict) -> tuple[Callable[[ShopState], int], int]:
        _object(spec, ("operators", "bonds"), "计数对象")
        if spec.keys() == {"operators"}:
            mask = self.selector(spec["operators"])
            return (lambda state: (state.present & mask).bit_count()), mask
        if spec.keys() == {"bonds"}:
            mask = self.rules.mask(_strings(spec["bonds"], "bonds"))
            return (lambda state: (state.disabled & mask).bit_count()), mask
        raise ValueError("计数对象必须指定 operators 或 bonds 之一")

    def event(self, spec: dict, depth: int = 0) -> tuple[Callable[[ShopState], bool], str]:
        self._node(depth)
        _object(spec, ("all", "any", "not", "count", "relation", "at_least", "at_most", "exactly"), "事件")
        if spec.keys() in ({"all"}, {"any"}):
            op, = spec
            children = [self.event(child, depth + 1) for child in _array(spec[op], op, 30)]
            quantifier = all if op == "all" else any
            wording = (" 且 " if op == "all" else " 或 ").join(f"（{description}）" for _, description in children)
            return (lambda state: quantifier(child(state) for child, _ in children)), wording or (
                "恒成立" if op == "all" else "恒不成立")
        if spec.keys() == {"not"}:
            child, description = self.event(spec["not"], depth + 1)
            return (lambda state: not child(state)), f"不满足（{description}）"
        if "count" not in spec or {"all", "any", "not"} & spec.keys():
            raise ValueError("事件须为 all、any、not 或带数量条件的 count")
        measure, mask = self.metric(spec["count"])
        size = mask.bit_count()
        bonds = "bonds" in spec["count"]
        names = self.rules.names(mask) if bonds else [row["name"] for row in self.rows(mask)]
        subject = "、".join(names[:12]) + (f"等 {size} 项" if size > 12 else "") or "空集合"
        status = "禁用" if bonds else "留池"
        unit = "项" if bonds else "名"
        bounds = spec.keys() - {"count"}
        if bounds == {"relation"}:
            relation = spec["relation"]
            if relation == "all":
                return (lambda state: measure(state) == size), f"{subject}全部{status}"
            if relation == "none":
                return (lambda state: measure(state) == 0), f"{subject}中没有任何{status}"
            if relation == "some":
                return (lambda state: 0 < measure(state) < size), f"{subject}中部分{status}（至少一项且未全部）"
            raise ValueError("relation 应为 all、none 或 some（部分但非全部）")
        if bounds == {"exactly"}:
            exactly = _integer(spec["exactly"], "exactly", 0, 500)
            return (lambda state: measure(state) == exactly), f"{subject}中恰好 {exactly} {unit}{status}"
        if bounds and bounds <= {"at_least", "at_most"}:
            low = _integer(spec.get("at_least", 0), "at_least", 0, 500)
            high = _integer(spec.get("at_most", 500), "at_most", 0, 500)
            if low > high:
                raise ValueError("at_least 不得大于 at_most")
            bounds_text = "且".join(f"{label} {spec[key]} {unit}" for key, label in (
                ("at_least", "至少"), ("at_most", "至多"),
            ) if key in spec)
            return (lambda state: low <= measure(state) <= high), f"{subject}中{bounds_text}{status}"
        raise ValueError("count 要给一个 relation、exactly，或 at_least / at_most 区间")

    def rows(self, mask: int) -> list[dict]:
        return [row for index, row in enumerate(self.operators) if mask & (1 << index)]


def _distribution(states: list[ShopState], measure, denominator: int) -> dict:
    histogram = Counter()
    counts = Counter()
    for state in states:
        value = measure(state)
        histogram[value] += state.weight
        counts[value] += 1
    expectation = Fraction(sum(count * weight for count, weight in histogram.items()), denominator) if denominator else None
    return {"expected": float(expectation) if expectation is not None else None,
            "expected_fraction": str(expectation) if expectation is not None else None,
            "min": min(histogram, default=None), "max": max(histogram, default=None),
            "distribution": [{"count": count, "states": counts[count], **_ratio(histogram[count], denominator)}
                             for count in sorted(histogram)]}


def _combinations(spec: dict, states: list[ShopState], compiler: Conditions, denominator: int) -> dict:
    _object(spec, ("where", "offset", "limit", "score"), "combinations")
    where, description = compiler.event(spec["where"]) if "where" in spec else (None, "全部条件状态")
    matching = [state for state in states if where is None or where(state)]
    offset = _integer(spec.get("offset", 0), "offset", 0, 500_000)
    limit = _integer(spec.get("limit", 20), "limit", 1, 50)
    terms = []
    for term in _array(spec.get("score", []), "score", 12):
        _object(term, ("count", "event", "weight"), "score 项")
        if ("count" in term) == ("event" in term):
            raise ValueError("score 每项须给 count 或 event 之一")
        if "count" in term:
            measure, _ = compiler.metric(term["count"])
        else:
            measure, _ = compiler.event(term["event"])
        terms.append((measure, _integer(term.get("weight", 1), "weight", -1000, 1000)))

    def score(state):
        return sum(measure(state) * weight for measure, weight in terms)

    if terms:
        matching.sort(key=lambda state: (-score(state), state.disabled))
    return {"total": len(matching), "offset": offset, "description": description,
            "next_offset": offset + limit if offset + limit < len(matching) else None,
            **_ratio(sum(state.weight for state in matching), denominator),
            "items": [{"disabled": compiler.rules.names(state.disabled), "score": score(state),
                       **_ratio(state.weight, denominator)} for state in matching[offset:offset + limit]]}


def query_pool(store: KnowledgeStore, spec: dict) -> dict:
    fields = ("mode", "difficulty", "version", "solo_policy", "known_banned", "known_active", "personal", "given",
              "events", "metric", "catalog", "roster", "combinations")
    _object(spec, fields, "卡池查询")
    difficulty = spec.get("difficulty")
    default_mode = "联合模拟" if difficulty else "终极模拟"
    mode, profile, rules = resolve_mode(spec.get("mode", default_mode), spec.get("version"), difficulty)
    data = snapshot(spec.get("version"))
    solo = profile["type"] == "SINGLE"
    if solo and spec.get("solo_policy") not in ("first_group", "uniform_group"):
        raise ValueError("独立模拟需声明选组假设：first_group（始终选首组）或 uniform_group（等概率选一组）")

    compiler = Conditions(_catalog(store, data, profile, rules, spec.get("personal")), rules)
    required = 0 if "known_banned" not in spec else rules.mask(
        _strings(spec["known_banned"], "known_banned"))
    forbidden = 0 if "known_active" not in spec else rules.mask(_strings(spec["known_active"], "known_active"))
    if required & forbidden:
        raise ValueError("同一盟约不能同时已禁用和已启用")
    given, given_text = compiler.event(spec["given"]) if "given" in spec else (None, None)
    requirements = tuple(rules.mask(determining_covenants(row["covenants"], rules)) for row in compiler.operators)
    world = ban_states(rules, requirements)
    states = [state for state in world if required & state.disabled == required and not forbidden & state.disabled
              and (given is None or given(state))]
    denominator = sum(state.weight for state in states)
    result = {
        "version": data["version"], "asset_version": data["asset_version"],
        "season": data["season"], "sequence": data["sequence"],
        "mode": profile["name"], "mode_id": mode, "mode_type": profile["type"], "difficulty": profile["difficulty"],
        "sampling": {
            "method": "独立分池，不放回逐次按剩余权重抽取，精确合并同一无序组合",
            "core": dict((rules.names(bit)[0], weight) for bit, weight in rules.candidates(True)),
            "addon": dict((rules.names(bit)[0], weight) for bit, weight in rules.candidates(False)),
            "draws": {"core": rules.core_draws, "addon": rules.addon_draws},
            "fixed_off": rules.names(rules.mask(rules.fixed_off)),
            "exempt": [bond.name for bond in rules.bonds if bond.weight == 0 and bond.name not in rules.fixed_off],
            "solo_policy": spec.get("solo_policy") if solo else None,
            "provenance": "规程快照及社区模拟器口径。非默认模式的部分配置来自社区外推",
        },
        "universe_states": len(world), "condition_states": len(states),
        "denominator": denominator, "known_banned": rules.names(required), "known_active": rules.names(forbidden),
        "given": spec.get("given"), "given_description": given_text,
        "scope": {
            "common_operators": sum(row["acquisition"] == "常驻" for row in compiler.operators),
            "personal_picks": [row["name"] for row in compiler.operators if row["acquisition"] == "自选"],
            "special_excluded": [row["name"] for row in data["operators"] if row["special"]],
            "prototype": "原型与对应常驻干员共用池位，不是另一名可独立出现的干员",
            "anti_air": "普通或精锐基础攻击能直接对空造成伤害。技能专属、召唤物与装备效果另计",
            "stacking": "按当前资料库特质分类，持续叠加或单次叠加。特质未知不会当作不叠层",
        },
    }
    if "events" in spec:
        if not isinstance(spec["events"], dict) or len(spec["events"]) > 20:
            raise ValueError("events 应为最多 20 个命名事件的对象")
        result["events"] = {}
        for name, definition in spec["events"].items():
            _strings(name, "事件名")
            event, description = compiler.event(definition)
            matched = [state for state in states if event(state)]
            result["events"][name] = {"definition": definition, "description": description, "matching_states": len(matched),
                                      **_ratio(sum(state.weight for state in matched), denominator)}
    if "metric" in spec:
        measure, mask = compiler.metric(spec["metric"])
        selected = rules.names(mask) if "bonds" in spec["metric"] else [row["name"] for row in compiler.rows(mask)]
        result["metric"] = {"definition": spec["metric"], "selected": selected,
                            **_distribution(states, measure, denominator)}
    if "catalog" in spec:
        result["catalog"] = compiler.rows(compiler.selector(spec["catalog"]))
    if "roster" in spec:
        mask = compiler.selector(spec["roster"])
        possible, certain = 0, mask if states else 0
        for state in states:
            possible |= state.present & mask
            certain &= state.present
        result["roster"] = {key: compiler.rows(group) for key, group in (
            ("certain", certain), ("possible_only", possible & ~certain), ("absent", mask & ~possible if states else 0),
        )}
    if "combinations" in spec:
        result["combinations"] = _combinations(spec["combinations"], states, compiler, denominator)
    return result
