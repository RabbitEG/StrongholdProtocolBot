"""Resolve one complete match consistently for board and shop decisions."""
from dataclasses import dataclass

from .ban_codes import ADDON, CORE, MODE, VERSION, current_bans, decode, encode
from .pool_query import Conditions, _catalog
from .pool_state import determining_covenants, excluded, resolve_mode, snapshot
from .reinforcements import reinforcement_profile
from .store import KnowledgeStore, normalize


NAMES = {"type": "array", "items": {"type": "string"}, "uniqueItems": True}
MATCH_FIELDS = {
    "ban_code": {"type": "string", "description": "本题已带入对局时省略。否则传玩家指定的短码、汉字或编号。"},
    "banned_covenants": dict(NAMES, description="没有代号时可填完整禁用名单。"),
    "level": {"type": "integer", "minimum": 1, "maximum": 6, "description": "普通商店本数上限，默认六本。"},
    "picks": {"type": "array", "maxItems": 4, "description": "玩家已配置的自选外援，只用已核对的外援档案。",
              "items": {"type": "object", "additionalProperties": False, "required": ["name"],
                        "properties": {"name": {"type": "string"}, "tier": {"type": "integer", "enum": [5, 6]}}}},
}


def _match(code, banned):
    match = current_bans()
    if code is not None:
        if not isinstance(code, str):
            raise ValueError("请给出 Ban 代号。")
        specified = decode(code)
        if match and specified != match:
            raise ValueError(f"代号与本题 {match.code} 冲突，请核对后重新计算。")
        match = specified
    if banned is not None:
        if (not isinstance(banned, list) or not all(isinstance(n, str) for n in banned)
                or len(banned) != 10 or len(set(banned)) != 10 or set(banned) - set(CORE + ADDON)):
            raise ValueError("请给完整的五个核心和五个附加禁用，不能把部分禁用当作整局。")
        specified = encode(set(banned).intersection(CORE), set(banned).intersection(ADDON))
        if match and specified != match:
            raise ValueError(f"禁用名单与本题 {match.code} 冲突。")
        match = specified
    if not match:
        raise ValueError("缺少本局禁用。请提供短码、完整禁用名单，或先选局再加 -局 提问。")
    return match


def match_pool(store, ban_code, banned_covenants, level, picks):
    match = _match(ban_code, banned_covenants)
    data = snapshot(VERSION)
    _, profile, rules = resolve_mode(MODE, VERSION)
    store = store or KnowledgeStore()
    status = store.status()
    if status.get("patch") and (status["patch"] != data["version"] or status.get("season") != data["season"]
                               or normalize(str(status.get("sequence"))) != normalize(data["sequence"])):
        raise ValueError("资料库和本局卡池版本不同，不能混用。")
    if type(level) is not int or not 1 <= level <= 6:
        raise ValueError("商店本数必须为 1 至 6。")
    if picks is not None and (not isinstance(picks, list) or len(picks) > 4 or any(
            not isinstance(p, dict) or p.keys() - {"name", "tier"} or not isinstance(p.get("name"), str)
            or not reinforcement_profile(p["name"]) for p in picks)):
        raise ValueError("请给已登记的自选外援姓名和五或六阶，不能自行指定其盟约。")
    rows = _catalog(store, data, profile, rules, {"picks": picks} if picks else None)
    return MatchPool(match.code, data, profile["name"], rows, Conditions(rows, rules), rules.mask(match.names), level)


@dataclass(frozen=True)
class MatchPool:
    code: str
    data: dict
    mode: str
    rows: tuple
    compiler: Conditions
    mask: int
    level: int

    def blocked(self, row):
        rules = self.compiler.rules
        if excluded(rules.mask(determining_covenants(row["covenants"], rules)), self.mask):
            return "本局出池"
        if row["tier"] > self.level:
            return f"{row['tier']}阶，超过{self.level}本"
        return ""

    @property
    def picks(self):
        return [{k: row[k] for k in ("name", "tier", "covenants")} for row in self.rows if row["acquisition"] == "自选"]

    def names(self, values):
        rows, compiler = self.rows, self.compiler
        if not isinstance(values, list) or len(values) > len(rows) or not all(isinstance(v, str) for v in values):
            raise ValueError("请用干员名列表。")
        out = tuple(rows[compiler._resolve_names([v]).bit_length()-1]["name"] for v in values)
        if len(set(out)) != len(out):
            raise ValueError("同名干员只能列一次，初始和精锐填同一干员名。")
        return out
