"""Covenant bans and shop eligibility in Regimen I's Ultimate Simulation."""

import re
from dataclasses import dataclass
import json
from urllib.parse import quote

from .pool_query import POOL_QUERY_DEFINITIONS, POOL_QUERY_PROPERTIES, query_pool
from .pool_state import ban_states, determining_covenants, excluded as is_excluded, resolve_mode
from .store import KnowledgeStore, normalize


SEASON = "卫戍协议·规程"
SEQUENCE = "Ⅰ"
PATCH = "1.0.1"
DIFFICULTY = "联合模拟 · 终极模拟"
_, _, _DEFAULT_RULES = resolve_mode("终极模拟", PATCH)
CORE_BANS = _DEFAULT_RULES.core_draws
ADDON_BANS = _DEFAULT_RULES.addon_draws
CORE_BAN_CANDIDATES = tuple(bond.name for bond in _DEFAULT_RULES.bonds if bond.core and bond.weight)
ADDON_BAN_CANDIDATES = tuple(bond.name for bond in _DEFAULT_RULES.bonds if not bond.core and bond.weight)
ADDON_BAN_EXEMPT = tuple(bond.name for bond in _DEFAULT_RULES.bonds if not bond.core and not bond.weight)
# isHidden in the official-extracted chess snapshot. Neither is a normal shop entry.
SPECIAL_ACQUISITION = {
    "盟约·辅助干员": "策略效果获得",
    "“暴躁铁皮”": "森蚺策略获得",
}

_BOND_SOURCE = {
    "title": "规程序列Ⅰ 1.0.1 游戏数据提取 · 盟约抽取权重",
    "url": "https://github.com/sganggs/Stronghold-Protocol/blob/master/data/versions/act3autochess-v3_1_1/bonds.json",
    "revision": "e823474c823b91d43bcc3bbdd01780b8a1e702d5",
}
_DRAW_SOURCE = {
    "title": "规程序列Ⅰ · 官服战前简报实测",
    "url": "https://github.com/sganggs/Stronghold-Protocol/blob/master/docs/design/match.md#65-waves-wavesjs",
}
_PRTS_SOURCE = {
    "title": "PRTS · 卫戍协议帮助 · 战前选择",
    "url": "https://prts.wiki/w/" + quote("卫戍协议/帮助v2") + "#" + quote("战前选择"),
}
_CHESS_SOURCE = {
    "title": "规程序列Ⅰ 1.0.1 游戏数据提取 · 调配池标记",
    "url": "https://github.com/sganggs/Stronghold-Protocol/blob/master/data/versions/act3autochess-v3_1_1/chess.json",
    "revision": "289a3cfc18e16596de97868371fea6ab1050b85e",
}

_NAMES = CORE_BAN_CANDIDATES + ADDON_BAN_CANDIDATES + ADDON_BAN_EXEMPT
_ALIASES = {
    name: name for name in _NAMES
}
_ALIASES.update({
    name[0]: name for name in _NAMES
})
_ALIASES.update({"协防": "协防干员", "不": "不屈", "屈": "不屈"})
_NAME_TOKEN = re.compile("|".join(re.escape(name) for name in sorted(_ALIASES, key=len, reverse=True)))
_SEPARATOR = re.compile(r"[\s、,/;:|+&及与和兼\[\]【】()〖〗「」]+")
BAN_REFERENCE_QUERY = re.compile(
    r"(?<![a-z\d])ban(?![a-z\d])|盟约.{0,8}(?:禁用|封禁|被禁|免禁)|(?:禁用|封禁|免禁).{0,8}(?:盟约|位)"
    r"|(?:禁(?:了|掉)|禁用|封禁).{0,52}(?:还剩|剩下|调配池|牌池)",
    re.I,
)

_COVENANT_NAMES = {"type": "array", "items": {"type": "string"}, "maxItems": len(_NAMES)}
BAN_POOL_TOOL = {
    "type": "function",
    "name": "lookup_ban_pool",
    "description": (
        "查询规程序列Ⅰ终极模拟的核心及附加盟约禁用池、免禁规则和概率。"
        "提供 tier 可按本局已禁盟约筛选指定等阶的完整常驻调配池。"
        "tier 指干员等阶。任意干员组合、条件概率、数量分布、列举和排序用 query。"
    ),
    "strict": False,
    "parameters": {
        "type": "object",
        "$defs": POOL_QUERY_DEFINITIONS,
        "properties": {
            "query": {
                "type": "object",
                "description": "通用卡池查询。用 mode、known_banned、known_active、given 指定条件；"
                               "events 为事件名到布尔事件的映射，metric 计数分布，catalog 查可选干员，"
                               "roster 查确定/可能留池的干员，combinations 分页列举和按分数排序。",
                "properties": POOL_QUERY_PROPERTIES,
                "additionalProperties": False,
            },
            "tier": {
                "type": "integer", "minimum": 1, "maximum": 6,
                "description": "筛选预设调配池的干员等阶。如五本还剩哪些人，取 5。",
            },
            "tiers": {
                "type": "array", "items": {"type": "integer", "minimum": 1, "maximum": 6},
                "minItems": 1, "maxItems": 6, "description": "同时查询几个等阶，各阶分别列出常驻干员。",
            },
            "banned_covenants": {
                **_COVENANT_NAMES, "description": "已经被禁用的盟约名单。支持规范全名和常见连写简称。必须和 tier 一起用。",
            },
            "covenants": {
                **_COVENANT_NAMES, "description": "要查询被禁概率或是否免禁的盟约名。",
            },
        },
        "additionalProperties": False,
    },
}

_FILTER_RULE = (
    "有核心盟约的干员，核心全部被禁才出池。没有核心盟约的干员，附加盟约全部被禁才出池。"
)


def parse_covenant_names(text: str) -> tuple[str, ...]:
    """Expand full names and concatenated nicknames without dropping unknown text."""
    if not isinstance(text, str):
        raise ValueError("盟约名称须为文字。")
    names = []
    for chunk in _SEPARATOR.split(normalize(text)):
        position = 0
        while position < len(chunk):
            found = _NAME_TOKEN.match(chunk, position)
            if found is None:
                raise ValueError(f"不认识盟约简称「{chunk}」，请按全名重填。")
            names.append(_ALIASES[found[0]])
            position = found.end()
    if not names:
        raise ValueError("请给出盟约名称。")
    return tuple(dict.fromkeys(names))


def _normalize_covenants(values: list[str] | None) -> list[str]:
    if values is None:
        return []
    if type(values) is not list or len(values) > len(_NAMES):
        raise ValueError("请提供盟约名称列表。")
    return list(dict.fromkeys(name for value in values for name in parse_covenant_names(value)))


def _supports(version: dict) -> bool:
    return (
        version.get("season") == SEASON
        and normalize(str(version.get("sequence", ""))) == "i"
        and version.get("patch") == PATCH
    )


def _query_probabilities(names: list[str]) -> dict:
    states = ban_states(_DEFAULT_RULES, ())
    denominator = sum(state.weight for state in states)
    targets = _DEFAULT_RULES.mask(names)
    bits = {name: _DEFAULT_RULES.mask([name]) for name in names}
    individual = {
        name: sum(state.weight for state in states if state.disabled & bit) / denominator
        for name, bit in bits.items()
    }
    none = sum(state.weight for state in states if not state.disabled & targets)
    all_banned = sum(state.weight for state in states if state.disabled & targets == targets)
    return {"individual": individual, "any": (denominator - none) / denominator,
            "all": all_banned / denominator, "none": none / denominator}


def _filter_roster(roster: list[dict], tier: int, banned: set[str]) -> dict:
    candidates = [row for row in roster if row["tier"] == tier]
    if not candidates:
        raise ValueError(f"本地资料缺少 {tier} 阶的结构化干员名单，无法完整筛选。")
    retained, excluded, special = [], [], []
    disabled = _DEFAULT_RULES.mask(banned)
    for row in candidates:
        name = row["names"][0]
        covenants = row["covenants"]
        if unknown := set(covenants).difference(_NAMES):
            raise ValueError(f"{name} 的盟约 {'、'.join(sorted(unknown))} 缺少禁用规则。")
        determining = determining_covenants(covenants, _DEFAULT_RULES)
        remaining = [name for name in determining if name not in banned]
        entry = {"name": name, "covenants": covenants, "remaining_determining_covenants": remaining}
        if name in SPECIAL_ACQUISITION:
            special.append(dict(entry, acquisition=SPECIAL_ACQUISITION[name]))
        elif is_excluded(_DEFAULT_RULES.mask(determining), disabled):
            excluded.append(entry)
        else:
            retained.append(entry)
    result = {
        "tier": tier,
        "retained": retained,
        "excluded": excluded,
        "special_acquisition": special,
        "base_count": len(retained) + len(excluded),
    }
    sample = candidates[0]
    if sample.get("url"):
        result["source"] = {
            "title": "PRTS · 规程干员数据库", "url": sample["url"].split("#", 1)[0], "revision": sample.get("revision"),
        }
    return result


def lookup_ban_pool(
    store: KnowledgeStore | None = None, *, tier: int | None = None, banned_covenants: list[str] | None = None,
    covenants: list[str] | None = None, query: dict | None = None, tiers: list[int] | None = None,
) -> dict:
    """Use the versioned pool and filter structured rows by the game's eligibility rule."""
    store = KnowledgeStore() if store is None else store
    if query is not None:
        if any(value is not None for value in (tier, tiers, banned_covenants, covenants)):
            raise ValueError("query 与旧版 tier、banned_covenants、covenants 参数分别调用")
        result = query_pool(store, query)
        result["sources"] = [dict(source) for source in (_BOND_SOURCE, _DRAW_SOURCE, _PRTS_SOURCE, _CHESS_SOURCE)]
        return result
    status = store.status()
    if not _supports(status):
        raise ValueError("本地 Ban 规则适用于规程序列Ⅰ 1.0.1 的联合终极模拟，当前资料库版本无法匹配。")
    if tiers is not None and (tier is not None or not isinstance(tiers, list) or not 1 <= len(tiers) <= 6):
        raise ValueError("多阶查询请用 tiers 指定一至六个等阶。")
    requested = tiers or ([tier] if tier is not None else [])
    if any(type(n) is not int or not 1 <= n <= 6 for n in requested):
        raise ValueError("干员等阶应为 1 至 6。")
    banned = set(_normalize_covenants(banned_covenants))
    targets = _normalize_covenants(covenants)
    if banned and not requested:
        raise ValueError("请同时给出要筛选的干员等阶。")
    if exempt := banned.intersection(ADDON_BAN_EXEMPT):
        names = "、".join(name for name in ADDON_BAN_EXEMPT if name in exempt)
        raise ValueError(f"{names}不会进入终极模拟的随机禁用名单，请核对本局名单。")
    banned_core = [name for name in CORE_BAN_CANDIDATES if name in banned]
    banned_addon = [name for name in ADDON_BAN_CANDIDATES if name in banned]
    if len(banned_core) > CORE_BANS or len(banned_addon) > ADDON_BANS:
        raise ValueError(f"联合终极模拟每类最多 Ban {CORE_BANS} 个，请核对本局名单。")

    result = {
        "ruleset": f"{SEASON} · 序列{SEQUENCE}",
        "patch": PATCH,
        "difficulty": DIFFICULTY,
        "core": {"candidates": list(CORE_BAN_CANDIDATES), "draw_count": CORE_BANS},
        "addon": {"candidates": list(ADDON_BAN_CANDIDATES), "draw_count": ADDON_BANS, "exempt": list(ADDON_BAN_EXEMPT)},
        "draw_model": "两类各等权无放回抽样。联合概率按两类抽样独立计算。",
        "roster_rule": _FILTER_RULE,
        "sources": [dict(source) for source in (_BOND_SOURCE, _DRAW_SOURCE, _PRTS_SOURCE)],
    }
    if targets:
        result["probabilities"] = _query_probabilities(targets)
    if requested:
        result["banned_covenants"] = {"core": banned_core, "addon": banned_addon}
        result["complete_ban_list"] = len(banned_core) == CORE_BANS and len(banned_addon) == ADDON_BANS
        roster = store.roster()
        rosters = [_filter_roster(roster, n, banned) for n in dict.fromkeys(requested)]
        result["sources"].append(dict(_CHESS_SOURCE))
        for group in rosters:
            source = group.pop("source", None)
            if source and source not in result["sources"]:
                result["sources"].append(source)
        if len(rosters) == 1:
            result["roster"] = rosters[0]
        else:
            result["rosters"] = rosters
    return result


def _rule_lines() -> list[str]:
    return [
        f"大盟约（核心）{len(CORE_BAN_CANDIDATES)} 选 {CORE_BANS} 禁。单个被禁概率 {CORE_BANS / len(CORE_BAN_CANDIDATES):.2%}。",
        "候选 " + "、".join(CORE_BAN_CANDIDATES),
        f"小盟约（附加）{len(ADDON_BAN_CANDIDATES)} 选 {ADDON_BANS} 禁。单个被禁概率 {ADDON_BANS / len(ADDON_BAN_CANDIDATES):.2%}。",
        "候选 " + "、".join(ADDON_BAN_CANDIDATES),
        "免禁 " + "、".join(ADDON_BAN_EXEMPT) + "。",
        _FILTER_RULE,
    ]


def ban_reference_passage(query: str, version: dict) -> dict | None:
    """Expose the exact same rules to local passage retrieval."""
    if not BAN_REFERENCE_QUERY.search(query) or not _supports(version):
        return None
    return {
        **_BOND_SOURCE,
        "title": "卫戍协议·规程 · 终极模拟 Ban 位",
        "kind": "mode_rule",
        "section": "战前盟约禁用与调配池",
        "subject": "Ban位",
        "text": f"序列Ⅰ {PATCH} · {DIFFICULTY}。\n" + "\n".join(_rule_lines()),
    }


@dataclass
class BanPoolAnswer:
    title: str
    conditions: list[str]
    conclusion: str
    analysis: list[str]
    appendix: list[str]

    def text(self) -> str:
        return "\n\n".join("\n".join(lines) for lines in (
            [self.conclusion], self.conditions, self.analysis, self.appendix,
        ) if lines)


def describe_ban_pool(result: dict) -> BanPoolAnswer:
    """Give the local answer explicit conditions, findings and supporting detail."""
    conditions = [f"{result['ruleset']} {result['patch']} · {result['difficulty']}"]
    appendix = [result["roster_rule"]]
    rosters = result.get("rosters") or ([result["roster"]] if "roster" in result else [])
    if not rosters:
        title = "终极模拟 Ban 位怎么抽？"
        conclusion = f"大盟约和小盟约各禁 {CORE_BANS} 个。"
        analysis = _rule_lines()[:-1]
    else:
        tier_names = "、".join(str(roster["tier"]) for roster in rosters)
        title = f"Ban 后 {tier_names} 阶调配池还剩谁？"
        conclusion = "\n".join(
            f"{roster['tier']} 阶常驻调配池剩 {len(roster['retained'])} / {roster['base_count']} 人。"
            for roster in rosters
        )
        analysis = []
        bans = result["banned_covenants"]
        for key, label in (("core", "大盟约"), ("addon", "小盟约")):
            if bans[key]:
                conditions.append("已 Ban " + label + " " + "、".join(bans[key]))
        if not result["complete_ban_list"]:
            conditions.append("按目前给出的 Ban 位筛选。补齐 5 大、5 小后可得到本局的完整名单。")
        analysis.append("括号内是使干员留在池中的盟约。")
        for roster in rosters:
            if len(rosters) > 1:
                analysis.append(f"{roster['tier']} 阶常驻")
            for entry in roster["retained"]:
                analysis.append(f"{entry['name']}（{'、'.join(entry['remaining_determining_covenants'])}）")
            for entry in roster["special_acquisition"]:
                appendix.append(f"{entry['name']}可通过{entry['acquisition']}，单列在常驻调配池之外。")
        appendix.append("名单按该干员等阶统计，自选追加和缺少本体时的补位原型另计。")
    if probabilities := result.get("probabilities"):
        individual = [f"{name} {probability:.2%}" for name, probability in probabilities["individual"].items()]
        if not rosters:
            title = "指定盟约被 Ban 的概率"
            conclusion = "单个盟约被禁概率 · " + "、".join(individual)
        else:
            analysis.append("指定盟约被禁概率 · " + "、".join(individual))
        if len(probabilities["individual"]) > 1:
            analysis.append(
                f"至少一个被禁 {probabilities['any']:.2%} · 全被禁 {probabilities['all']:.2%}"
                f" · 全保留 {probabilities['none']:.2%}"
            )
            appendix.append(result["draw_model"])
    return BanPoolAnswer(title, conditions, conclusion, analysis, appendix)


def summarize_ban_pool(result: dict) -> str:
    """Format simple lookups without requiring a model to restate the result."""
    return describe_ban_pool(result).text()


def describe_pool_queries(results: list[dict]) -> BanPoolAnswer | None:
    """Return verified output. The model can select events but cannot recalculate their values."""
    answers = []
    seen = set()
    for result in results:
        outputs = tuple(key for key in ("events", "metric", "roster", "combinations") if key in result)
        if "universe_states" not in result or not outputs:
            continue
        basis = (result["asset_version"], result["mode_id"], result["known_banned"], result["known_active"],
                 result["given"], result["scope"]["personal_picks"])
        identity = json.dumps([basis, {key: result[key] for key in outputs}], ensure_ascii=False, sort_keys=True)
        if identity in seen:
            continue
        seen.add(identity)
        answers.append(_describe_exact_query(result))
    if not answers:
        return None
    if len(answers) == 1:
        return answers[0]
    return BanPoolAnswer(
        "卡池组合与条件概率",
        [f"查询 {index} · " + "。".join(answer.conditions) for index, answer in enumerate(answers, 1)],
        f"已计算 {len(answers)} 组卡池查询。",
        [line for index, answer in enumerate(answers, 1)
         for line in (f"查询 {index} · {answer.title}", answer.conclusion, *answer.analysis)],
        list(dict.fromkeys(line for answer in answers for line in answer.appendix)),
    )


def _describe_exact_query(result: dict) -> BanPoolAnswer:
    sampling = result["sampling"]
    conditions = [f"{result['season']} · 序列{result['sequence']} {result['version']} · {result['mode']}"]
    for key, label in (("known_banned", "已知禁用"), ("known_active", "已知启用")):
        if result[key]:
            conditions.append(label + " · " + "、".join(result[key]))
    if result["given_description"]:
        conditions.append("已知事件 · " + result["given_description"])
    if sampling["solo_policy"]:
        conditions.append("选组假设 · " + ("始终选首组" if sampling["solo_policy"] == "first_group" else "等概率选一组"))
    if result["scope"]["personal_picks"]:
        conditions.append("个人自选 · " + "、".join(result["scope"]["personal_picks"]))
    if sampling["fixed_off"]:
        conditions.append("固定停用 · " + "、".join(sampling["fixed_off"]))
    equal = all(len(set(sampling[key].values())) <= 1 for key in ("core", "addon"))
    weight = "等权" if equal else "按剩余权重"
    draws = sampling["draws"]
    appendix = [
        f"核心 {len(sampling['core'])} 抽 {draws['core']}，附加 {len(sampling['addon'])} 抽 {draws['addon']}。"
        f"两池独立、{weight}不放回。",
        f"全空间 {result['universe_states']:,} 个状态，已知条件下 {result['condition_states']:,} 个。",
        _FILTER_RULE,
    ]
    if not equal:
        appendix.append("分子、分母为整数质量，已合并产生同一禁用组合的所有抽取顺序。")
    title = "Ban 位与卡池查询"
    findings, analysis = [], []
    if events := result.get("events"):
        title = f"{next(iter(events))[:32]}的概率" if len(events) == 1 else "卡池组合事件概率"
        for label, item in events.items():
            if item["probability"] is None:
                value = "概率未定义（分母为 0）"
            else:
                value = f"{item['mass_numerator']:,} / {item['mass_denominator']:,} ≈ {item['probability']:.2%}"
            findings.append(f"{label[:80]} · {value}")
            analysis.append(item["description"])
    if metric := result.get("metric"):
        if not events:
            title = "卡池剩余数量分布" if "operators" in metric["definition"] else "盟约禁用数量分布"
        if metric["expected"] is None:
            findings.append("已知条件对应 0 个合法组合，数量分布未定义。")
        else:
            findings.append(f"数量最少 {metric['min']}，最多 {metric['max']}，期望 {metric['expected']:.2f}。")
            analysis.append("计数对象 · " + "、".join(metric["selected"]))
            appendix.extend(f"{row['count']} 项 · {row['mass_numerator']:,} / {row['mass_denominator']:,}"
                            f"（{row['probability']:.2%}）" for row in metric["distribution"])
    if roster := result.get("roster"):
        if not findings:
            title = "Ban 后有哪些干员留池？"
            findings.append(f"确定在池 {len(roster['certain'])} 人，仅可能在池 {len(roster['possible_only'])} 人。"
                            if result["condition_states"] else "已知条件对应 0 个合法组合。")
        for key, label in (("certain", "确定留池"), ("possible_only", "仅部分组合留池"), ("absent", "确定出池")):
            if roster[key]:
                analysis.append(label + " · " + "、".join(row["name"] for row in roster[key]))
    if combos := result.get("combinations"):
        title = "符合条件的 Ban 位组合"
        if combos["mass_denominator"]:
            findings.append(f"符合条件的组合有 {combos['total']:,} 个"
                            f"（{combos['mass_numerator']:,} / {combos['mass_denominator']:,}）。")
        else:
            findings.append("已知条件对应 0 个合法组合，概率未定义。")
        analysis.append(combos["description"])
        for index, item in enumerate(combos["items"], combos["offset"] + 1):
            analysis.append(f"{index}. " + ("、".join(item["disabled"]) or "没有禁用项")
                            + (f"（得分 {item['score']}）" if item["score"] else ""))
        if combos["next_offset"] is not None:
            appendix.append(f"还有后续组合，从第 {combos['next_offset'] + 1} 项起继续列举。")
    if len(findings) > 3:
        analysis = findings + analysis
        conclusion = f"已得到 {len(findings)} 项查询结果。\n" + "\n".join(findings[:2])
    else:
        conclusion = "\n".join(findings)
    return BanPoolAnswer(title, conditions, conclusion, analysis, appendix)
