"""Covenant bans and shop eligibility in Regimen I's Ultimate Simulation."""

import re
from dataclasses import dataclass
from itertools import groupby
from urllib.parse import quote

from . import ban_codes, ban_readings, equipment_shop
from .ban_codes import with_bans
from .pool_query import POOL_QUERY_DEFINITIONS, POOL_QUERY_PROPERTIES, query_pool
from .pool_state import ban_states, determining_covenants, excluded as is_excluded, resolve_mode, snapshot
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
INCOME_REFERENCE_QUERY = re.compile(
    r"(?:基础|初始|固定|期望|(?:回合|轮|开局|调度中心|商店).{0,10})(?:资金|收入|经济|金币)"
    r"|(?:回合|轮|开局)\s*[有发给]?(?:多少钱|多少块|几块)"
    r"|^(?:资金|收入|经济|金币)(?:表|规则)?$"
)
OTHER_MODE = re.compile(
    r"独立模拟|个人模拟|单人模拟|标准模拟|险境模拟|绝境模拟|极速模拟|入门协议|序列\s*(?:ii+|iv|[2-9二三四五六七八九])"
)

_COVENANT_NAMES = {"type": "array", "items": {"type": "string"}, "maxItems": len(_NAMES)}
BAN_POOL_TOOL = {
    "type": "function",
    "name": "lookup_ban_pool",
    "description": (
        "查询规程序列Ⅰ终极模拟的核心及附加盟约禁用池、免禁规则和概率。"
        "本 Bot 的 Ban 代号表也在这里。名单查字只传 banned_covenants，精确反查只传 code。按读音、汉字加拼音查代号用 pinyin 全表搜索，勿逐字猜。"
        "提供 tier 可按本局已禁盟约筛选指定等阶的完整常驻调配池。"
        "普通刷新找装备的概率和等待分布用 query.equipment_shop，使用装备获牌用 query.item_draw，寻呼模块保底用 query.events 中的 pager。count.active_bonds 数未禁盟约，count.bonds 数被禁盟约。"
        "tier 指干员等阶。任意干员组合、条件概率、数量分布、列举和排序用 query。"
    ),
    "strict": False,
    "parameters": {
        "type": "object",
        "$defs": POOL_QUERY_DEFINITIONS,
        "properties": {
            "pinyin": {"type": "string", "description": "查现行代号读音，支持全拼连写、分写或固定一个汉字，如 mingyue、明yue。独立于 code 和 query。"},
            "position": {"type": "string", "enum": ["auto", "first", "second", "pair"],
                         "description": "配合 pinyin。首字 first、次字 second、两字 pair，默认 auto。分问两侧时分别调用。"},
            "code": {"type": "string", "description": "反查禁用名单。单字、两位字母、两字代号、四字母短码或编号。单独使用。"},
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
                **_COVENANT_NAMES, "description": "已禁盟约，支持连写简称。查代号可单独传五大、五小或两组。也可配合 tier、tiers 或 covenants。",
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


def parse_covenant_names(text: str, *, reject_repeated: bool = False) -> tuple[str, ...]:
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
    if reject_repeated and len(names) != len(set(names)):
        raise ValueError("盟约名称重复。")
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


def _query_probabilities(names: list[str], known_banned=()) -> dict:
    states = ban_states(_DEFAULT_RULES, ())
    if known_banned:
        given = _DEFAULT_RULES.mask(known_banned)
        states = tuple(state for state in states if state.disabled & given == given)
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
    code: str | None = None, pinyin: str | None = None, position: str | None = None,
) -> dict:
    """Use the versioned pool and filter structured rows by the game's eligibility rule."""
    if pinyin is not None or position is not None:
        if any(value is not None for value in (code, tier, tiers, banned_covenants, covenants, query)):
            raise ValueError("按读音查代号只传 pinyin 和可选的 position。")
        return {"readings": ban_readings.lookup(pinyin, position or "auto"), "sources": []}
    if code is not None:
        if any(value is not None for value in (tier, tiers, banned_covenants, covenants, query)):
            raise ValueError("code 单独用于反查 Ban 代号。筛选卡池请用反查得到的禁用名单。")
        return _code_result(ban_codes.lookup_code(code))
    store = KnowledgeStore() if store is None else store
    if query is not None:
        if any(value is not None for value in (tier, tiers, banned_covenants, covenants)):
            raise ValueError("query 与旧版 tier、banned_covenants、covenants 参数分别调用")
        result = query_pool(store, query)
        if result["mode_id"] == ban_codes.MODE and result["asset_version"] == ban_codes.VERSION and result["denominator"]:
            known = set(result["known_banned"])
            if any(len(known.intersection(side)) == 5 for side in (ban_codes.CORE, ban_codes.ADDON)):
                result["ban_code"] = ban_codes.lookup_names(known)
        result["sources"] = [dict(source) for source in (_BOND_SOURCE, _DRAW_SOURCE, _PRTS_SOURCE, _CHESS_SOURCE)]
        if "equipment_shop" in result:
            result["sources"].extend(dict(source) for source in equipment_shop.SOURCES)
        if "item_draw" in result:
            result["sources"].extend([
                {"title": "PRTS · 规程装备说明及备注", "url": "https://prts.wiki/w/" + quote("卫戍协议·规程/PRTS盟约记录/装备数据库")},
                {"title": "PRTS · 规程盟约报告", "url": "https://prts.wiki/w/" + quote("卫戍协议·规程/PRTS盟约记录/盟约报告")},
                {"title": "Stronghold-Protocol · 社区装备模型",
                 "url": "https://github.com/sganggs/Stronghold-Protocol/blob/8c3c6696019b86a3c2340ff0382a557762913ea2/server/match/builtinMeta.js"},
            ])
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
    if requested or targets:
        banned = set(with_bans(banned))
    if exempt := banned.intersection(ADDON_BAN_EXEMPT):
        names = "、".join(name for name in ADDON_BAN_EXEMPT if name in exempt)
        raise ValueError(f"{names}不会进入终极模拟的随机禁用名单，请核对本局名单。")
    banned_core = [name for name in CORE_BAN_CANDIDATES if name in banned]
    banned_addon = [name for name in ADDON_BAN_CANDIDATES if name in banned]
    if len(banned_core) > CORE_BANS or len(banned_addon) > ADDON_BANS:
        raise ValueError(f"联合终极模拟每类最多 Ban {CORE_BANS} 个，请核对本局名单。")
    if banned and not (requested or targets):
        return _code_result(ban_codes.lookup_names(banned))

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
        result["probabilities"] = _query_probabilities(targets, banned)
    if requested or banned:
        result["banned_covenants"] = {"core": banned_core, "addon": banned_addon}
        result["complete_ban_list"] = len(banned_core) == CORE_BANS and len(banned_addon) == ADDON_BANS
        if len(banned_core) == CORE_BANS or len(banned_addon) == ADDON_BANS:
            result["ban_code"] = ban_codes.lookup_names(banned)
    if requested:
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


def _code_result(info: dict) -> dict:
    return {"ban_code": info, "codebook": "本 Bot 的规程Ⅰ联合终极模拟 Ban 代号表（出池版）", "sources": []}


def _rule_lines() -> list[str]:
    return [
        f"大盟约（核心）{len(CORE_BAN_CANDIDATES)} 选 {CORE_BANS} 禁。单个被禁概率 {CORE_BANS / len(CORE_BAN_CANDIDATES):.2%}。",
        "候选 " + "、".join(CORE_BAN_CANDIDATES),
        f"小盟约（附加）{len(ADDON_BAN_CANDIDATES)} 选 {ADDON_BANS} 禁。单个被禁概率 {ADDON_BANS / len(ADDON_BAN_CANDIDATES):.2%}。",
        "候选 " + "、".join(ADDON_BAN_CANDIDATES),
        "免禁 " + "、".join(ADDON_BAN_EXEMPT) + "。",
        _FILTER_RULE,
    ]


def income_reference_passage(query: str, version: dict) -> dict | None:
    """Read the same one-indexed income schedule as the shop planners."""
    if not INCOME_REFERENCE_QUERY.search(query) or not _supports(version):
        return None
    if OTHER_MODE.search(query) or "规程等级" in query:
        return None
    data = snapshot(version["patch"])
    shop = data["ultimate_shop"]
    schedule = []
    start = 1
    for amount, rounds in groupby(shop["income"][1:]):
        end = start + len(list(rounds)) - 1
        span = f"第{start}回合" if start == end else f"第{start}至{end}回合每回合"
        schedule.append(f"{span}{amount}")
        start = end + 1
    return {
        **equipment_shop.SHOP_CONFIG_SOURCE, "revision": data["asset_version"],
        "kind": "mode_rule", "section": "终极模拟调度中心", "subject": "基础收入",
        "text": f"序列{SEQUENCE} {PATCH} · {DIFFICULTY}。基础收入为" + "、".join(schedule)
                + f"。付费刷新每次{shop['refresh_price']}。免费刷新节省的支出与额外现金收入分开计算。",
    }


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
        "text": f"序列Ⅰ {PATCH} · {DIFFICULTY}。\n"
                "某类禁用名单不完整时，该类其余候选仍可能被禁。\n" + "\n".join(_rule_lines()),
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
    if "readings" in result:
        data = result["readings"]
        labels = {"first": "首字", "second": "次字", "pair": "两字代号"}
        rows = [
            f"{labels[row['position']]}「{row['han']}」" + (
                f" · {row['code']} · #{row['number']:06d}" if "code" in row else f" · {row['letters']}"
            ) for row in data["matches"]
        ]
        return BanPoolAnswer("Ban 代号读音", [data["scope"]], f"「{data['input']}」匹配 {len(rows)} 项。", rows, [])
    if "codebook" in result:
        info = result["ban_code"]
        if info.get("found") is False:
            return BanPoolAnswer("Ban 代号", [result["codebook"]], f"未查到「{info['input']}」。", [info["reason"]], [])
        lines = []
        for part in info["parts"]:
            origin = f"取自{part['origin']}，" if part["origin"] else ""
            if part["borrowed"]:
                origin += f"本组出池示例为{part['excluded_operator']}，"
            lines.append(f"{part['position']}「{part['han']}」（{part['letters']}），{origin}禁用{'、'.join(part['banned'])}。")
        lead = info.get("label") or ("这段短码有两种解释。" if info["ambiguous"] else lines.pop())
        return BanPoolAnswer("Ban 代号", [result["codebook"]], lead, lines, [])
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
        known = [name for pool in result.get("banned_covenants",{}).values() for name in pool]
        if not rosters:
            title = "指定盟约被 Ban 的概率"
            if known:
                conditions.append("已知禁用 · " + "、".join(known))
            conclusion = ("在已知条件下，" if known else "") + "单个盟约被禁概率 · " + "、".join(individual)
            if len(individual) == 1:
                conclusion += f"，未被禁概率 {probabilities['none']:.2%}。"
            analysis = []
        else:
            analysis.append(("在已知条件下，" if known else "") + "指定盟约被禁概率 · " + "、".join(individual))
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
    groups = []
    fields = ("events", "metric", "roster", "combinations", "item_draw", "equipment_shop", "individual", "determining_covenants")
    for result in results:
        if "universe_states" not in result or not any(key in result for key in fields[:6]):
            continue
        basis = (result["asset_version"], result["mode_id"], result["difficulty"], result["sampling"],
                 result["known_banned"], result["known_active"], result["given"], result["denominator"],
                 result["scope"]["personal_picks"])
        for other, existing in groups:
            if basis != other or any(existing[k] != result[k] for k in fields if k in existing and k in result):
                continue
            # Different custom pools can give the same operator different
            # covenants. Keep them separate unless the measurements match.
            if basis[-1] and any(existing.get(k) != result.get(k) for k in fields):
                continue
            existing.update({k: result[k] for k in fields if k in result})
            break
        else:
            groups.append((basis, dict(result)))
    answers = [_describe_exact_query(result) for _, result in groups]
    if not answers:
        return None
    if len(answers) == 1:
        return answers[0]

    def lead(index, answer):
        labels = [line.removeprefix("已知事件 · ").replace(" · ", "") for line in answer.conditions
                  if line.startswith(("已知禁用 ·", "已知启用 ·", "已知事件 ·"))]
        prefix = "，".join(labels)+"时，" if labels else f"第 {index} 组 · "
        return prefix + answer.conclusion.splitlines()[0]

    return BanPoolAnswer(
        "卡池组合与条件概率",
        [f"查询 {index} · " + "。".join(answer.conditions) for index, answer in enumerate(answers, 1)],
        "\n".join(lead(index, answer)
                  for index, answer in enumerate(answers[:3], 1)),
        [line for index, answer in enumerate(answers, 1)
         for line in (f"查询 {index} · {answer.title}", answer.conclusion, *answer.analysis)],
        list(dict.fromkeys(line for answer in answers for line in answer.appendix)),
    )


def _odds(item):
    if item["probability"] is None:
        return "概率未定义（已知条件没有合法组合）"
    return f"{item['mass_numerator']:,} / {item['mass_denominator']:,} ≈ {item['probability']:.2%}"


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
    # A user-supplied event name is never proof of the measured predicate.
    # Render from the compiler's description, including the complementary
    # probability for a single explicitly named operator.
    if shop := result.get("equipment_shop"):
        title = f"{shop['level']}本刷新找{shop['target']}，还需{shop['copies']}件"
        conditions.extend([shop["assumptions"], shop.get("model", "按当前装备池")])
        if shop.get("reason"):
            findings.append(shop["reason"])
        if shop.get("expected_refreshes") is not None:
            findings.append(f"单刷出现率 {shop['per_refresh']:.2%}，预计还要刷 {shop['expected_refreshes']:.2f} 次。")
        if shop.get("quantiles"):
            analysis.append(shop["distribution"] + " · " + "，".join(
                f"{q}% 需 {n} 刷" for q,n in shop["quantiles"].items() if n is not None))
            appendix.extend(f"{v['n']} 刷内达标 {v['cdf']:.2%}" for v in shop["rows"])
    if draw := result.get("item_draw"):
        title = draw["item"] + "获得" + draw["target"] + "的概率"
        findings.append(f"单次至少出现一名{draw['target']}的概率为 {draw['percentage']}。")
        if draw["carrier"]:
            conditions.append("已持有" + draw["carrier"])
        if draw["level"]:
            conditions.append(f"调度中心 {draw['level']} 级")
        if draw["advanced"]:
            conditions.append("进阶装备")
            analysis.append(f"两张都是目标的概率为 {draw['twice']:.2%}。")
        analysis.extend([draw["model"], *draw["notes"]])
    single = result.get("individual")
    if single:
        name = single["name"]
        title = f"{name}的留池和出池概率"
        if result["condition_states"]:
            findings.append(f"{name}留池 {_odds(single['retained'])}，出池 {_odds(single['excluded'])}。")
        else:
            findings.append("已知条件没有合法组合，留池和出池概率均未定义。")
    links = result.get("determining_covenants", {})
    if 0 < len(links) <= 8:
        for operator, bonds in links.items():
            if bonds:
                how = "同时被禁" if len(bonds)>1 else "被禁"
                analysis.append(f"{operator}只有在{'、'.join(bonds)}{how}时才出池。")
    if events := result.get("events"):
        if not single:
            first = next(iter(events.values()))["description"]
            title = first+"的概率" if len(events)==1 and len(first)<=32 else "卡池组合事件概率"
        for item in events.values():
            description = item["description"]
            if single and description in (single["name"]+"留池",single["name"]+"出池"):
                continue
            findings.append(f"{description} · {_odds(item)}")
            if "routes" in item:
                analysis.append(item["note"])
                for first, route in item["routes"].items():
                    analysis.append(f"第一盟约为{first} · {_odds(route)}")
    if metric := result.get("metric"):
        operators = "operators" in metric["definition"]
        status = "未禁" if "active_bonds" in metric["definition"] else "被禁"
        if not events and not single:
            title = "留池和出池人数分布" if operators else f"盟约{status}数量分布"
        if metric["expected"] is None:
            if not single:
                findings.append("已知条件对应 0 个合法组合，数量分布未定义。")
        elif single and metric["selected"] == [single["name"]]:
            pass
        else:
            if operators and (absent := metric.get("excluded")):
                if "any_excluded" in metric:
                    names = metric["selected"]
                    subject = "、".join(names) if len(names) <= 8 else f"这 {len(names)} 名干员"
                    findings.insert(0, f"{subject}中，至少一人出池 {_odds(metric['any_excluded'])}，"
                                       f"至少一人留池 {_odds(metric['any_retained'])}。")
                tier = metric["definition"]["operators"].get("tier")
                group = f"{tier} 阶" if isinstance(tier, int) else "所选"
                findings.append(f"{group}共 {len(metric['selected'])} 名干员，平均出池 {absent['expected']:.2f} 人"
                                f"（最少 {absent['min']}，最多 {absent['max']}），"
                                f"平均留池 {metric['expected']:.2f} 人（最少 {metric['min']}，最多 {metric['max']}）。")
            else:
                findings.append(f"{status}盟约最少 {metric['min']} 项，最多 {metric['max']} 项，期望 {metric['expected']:.2f} 项。")
            analysis.append("计数对象 · " + "、".join(metric["selected"]))
            for row in sorted(metric["distribution"], key=lambda item: item.get("excluded", item["count"])):
                label = (f"出池 {row['excluded']} 人，留池 {row['count']} 人" if "excluded" in row
                         else f"{status} {row['count']} 项")
                appendix.append(label+" · "+_odds(row))
    if roster := result.get("roster"):
        if not findings:
            title = "Ban 后有哪些干员留池？"
            findings.append(f"确定在池 {len(roster['certain'])} 人，仅可能在池 {len(roster['possible_only'])} 人。"
                            if result["condition_states"] else "已知条件对应 0 个合法组合。")
        for key, label in (("certain", "确定留池"), ("possible_only", "仅部分组合留池"), ("absent", "确定出池")):
            if roster[key] and not (single and [r["name"] for r in roster[key]] == [single["name"]]):
                analysis.append(label + " · " + "、".join(row["name"] for row in roster[key]))
    if combos := result.get("combinations"):
        title = "符合条件的 Ban 位组合"
        if combos["mass_denominator"]:
            terms = combos.get("score_terms", [])
            if (metric and "operators" in metric["definition"] and combos["items"] and not combos["offset"]
                    and len(terms) == 1 and terms[0].get("count") == metric["definition"]
                    and terms[0].get("weight", 1) in (1, -1)):
                weight = terms[0].get("weight", 1)
                limit = metric["max" if weight == 1 else "min"]
                top = combos["items"][0]
                if top["score"] == weight * limit:
                    label = "最多" if weight == 1 else "最少"
                    findings.insert(0, f"所选干员{label}可留池 {limit} 人。达到该值的一组禁用名单为"
                                       + ("、".join(top["disabled"]) or "空") + "。")
            count = f"符合条件的组合有 {combos['total']:,} 个（{combos['mass_numerator']:,} / {combos['mass_denominator']:,}）。"
            if terms:
                count = "排序前" + count
            (analysis if findings else findings).append(count)
        else:
            findings.append("已知条件对应 0 个合法组合，概率未定义。")
        analysis.append(combos["description"])
        for index, item in enumerate(combos["items"], combos["offset"] + 1):
            analysis.append(f"{index}. " + ("、".join(item["disabled"]) or "没有禁用项")
                            + (f"（得分 {item['score']}）" if item["score"] else ""))
        if combos["next_offset"] is not None:
            appendix.append(f"还有后续组合，从第 {combos['next_offset'] + 1} 项起继续列举。")
    if len(findings) > 3:
        analysis = findings[2:] + analysis
        conclusion = "\n".join(findings[:2])
    else:
        conclusion = "\n".join(findings)
    return BanPoolAnswer(title, conditions, conclusion, analysis, appendix)
