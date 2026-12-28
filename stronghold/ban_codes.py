"""Stable, reversible Regimen I codes. Never use a group's latest code implicitly."""
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from functools import lru_cache
from hashlib import sha256
from itertools import combinations
import json
from pathlib import Path
from secrets import choice

from .pool_state import determining_covenants, excluded, resolve_mode, snapshot


# These orders are part of the wire format. Do not reorder with upstream data.
CORE = tuple("炎 萨尔贡 维多利亚 谢拉格 阿戈尔 叙拉古 卡西米尔 乌萨斯 伊比利亚 莱塔尼亚".split())
ADDON = tuple("精准 迅捷 灵巧 坚守 助力 远见 奇迹 突袭 不屈 聚合 奥术".split())
LETTERS = "ABCDEFGHJKMNPRSTUVWXYZ"  # no I, L, O, Q
VERSION = "act3autochess@V3_1_1"
MODE = "mode_multi_abyss"


def _pairs(names):
    return {a+b: group for (a,b),group in zip(
        ((a,b) for a in LETTERS for b in LETTERS), combinations(names, 5))}


_CORE = _pairs(CORE)
_ADDON = _pairs(ADDON)
# Stable one-based IDs follow the wire order, never the display names.
_CORE_KEYS, _ADDON_KEYS = tuple(_CORE), tuple(_ADDON)
_CORE_INDEX = {key: i for i, key in enumerate(_CORE_KEYS)}
_ADDON_INDEX = {key: i for i, key in enumerate(_ADDON_KEYS)}
TOTAL_COMBINATIONS = len(_CORE_KEYS) * len(_ADDON_KEYS)
_CODES = {frozenset(group): pair for book in (_CORE, _ADDON) for pair, group in book.items()}
_CURRENT = ContextVar("match_bans", default=None)
NAME_VERSION = "5.0"
_HAN_FILE = Path(__file__).with_name("data") / "ban-han-v1.json"
_ROLE_FILE = Path(__file__).resolve().parents[1] / "private/uploads/ban/ew_acg_codes_v2.json"
_ROLE_SHA256 = "3ac48a24524ecd7b4d515ad67ce59263688860f6e64c38eb8408c393fa23da49"


@lru_cache(maxsize=1)
def _role_names() -> dict[str, tuple[str, str]]:
    """Optional private credits only. The code mapping never depends on this file."""
    try:
        raw = _ROLE_FILE.read_bytes()
    except OSError:
        return {}
    if sha256(raw).hexdigest() != _ROLE_SHA256:
        return {}
    names = {}
    for row in sorted(json.loads(raw)["Y"], key=lambda item: item["rank"]):
        for char in row["character"]:
            if "一" <= char <= "鿿":
                names.setdefault(char, (row["character"], row["work"]))
    return names


@lru_cache(maxsize=1)
def _pool_covenants() -> dict[str, tuple[str, ...]]:
    rules = resolve_mode(MODE, VERSION)[2]
    return {op["name"]: determining_covenants(op["covenants"], rules)
            for op in snapshot(VERSION)["operators"] if not op["special"]}


@dataclass(frozen=True)
class HanPart:
    char: str
    operator: str
    source: str
    faction: str
    example: str = ""

    @property
    def out_of_pool(self):
        return self.example or self.operator

    def origin(self, disabled=()):
        if self.source == "acg":
            role = _role_names().get(self.char)
            return f"{role[0]}（{role[1]}，借字）" if role else ""
        if self.source == "excluded":
            label = "、".join(_pool_covenants()[self.operator]) + "，出池"
        elif self.source == "external":
            label = "明日方舟，借字"
        else:
            label = self.faction + "，阵营借字"
        return f"{self.operator}（{label}）"


@lru_cache(maxsize=1)
def han_book():
    """The two positions have independent alphabets. Never renumber on a wiki refresh."""
    data = json.loads(_HAN_FILE.read_text(encoding="utf8"))
    if data["version"] != NAME_VERSION:
        raise ValueError("两字代号版本不匹配")
    sides, inverse = [], []
    for key, book in (("core", _CORE), ("addon", _ADDON)):
        side = {code: HanPart(*row) for code, row in data[key].items()}
        codes = {part.char: code for code, part in side.items()}
        if side.keys() != book.keys() or len(codes) != len(book):
            raise ValueError("两字代号表缺失或重码")
        for code, part in side.items():
            required = set(_pool_covenants().get(part.out_of_pool, ()))
            if not required or not required.issubset(book[code]):
                raise ValueError(f"{part.char} 对应的干员必须在该组禁用下出池")
            if part.source == "excluded":
                if part.example or part.char not in part.operator:
                    raise ValueError("出池取字必须来自实际出池的干员姓名")
                continue
            if not part.example or part.operator in _pool_covenants():
                raise ValueError("借字来源与出池示例必须分开")
            if key == "core":
                if part.source != "faction" or part.faction not in book[code]:
                    raise ValueError("首字借字必须来自被禁阵营的池外干员")
            elif part.source not in {"external", "acg"}:
                raise ValueError("小盟约字源无效")
        sides.append(side)
        inverse.append(codes)
    if inverse[0].keys() & inverse[1].keys():
        raise ValueError("大小盟约的现行代号不能共用汉字")
    return sides, inverse


@dataclass(frozen=True)
class MatchBans:
    code: str
    core: tuple[str, ...]
    addon: tuple[str, ...]

    @property
    def names(self):
        return self.core + self.addon

    @property
    def parts(self):
        (core, addon), _ = han_book()
        return core[self.code[:2]], addon[self.code[2:]]

    @property
    def han(self):
        return "".join(p.char for p in self.parts)

    @property
    def number(self) -> int:
        return _CORE_INDEX[self.code[:2]] * len(_ADDON_KEYS) + _ADDON_INDEX[self.code[2:]] + 1

    def label(self):
        return f"{self.han} · {self.code} · #{self.number:06d}"

    def origins(self):
        labels = [part.origin(self.names) for part in self.parts]
        return " × ".join(labels) if all(labels) else ""

    def description(self):
        return f"核心禁用　{'、'.join(self.core)}\n附加禁用　{'、'.join(self.addon)}"

    def guide(self):
        _, _, rules = resolve_mode(MODE, VERSION)
        disabled = rules.mask(self.names)
        out = [row["name"] for row in snapshot(VERSION)["operators"] if not row["special"]
               and excluded(rules.mask(determining_covenants(row["covenants"], rules)), disabled)]
        return (f"本题已指定本局 Ban 代号 {self.code}，规程Ⅰ 1.0.1 联合终极模拟。\n{self.description()}\n"
                f"其余盟约未禁。常规调配池中被排除的干员为{'、'.join(out)}。自选、原型和特殊获取另计。"
                "本题以该局为准，忽略历史中的其他局。卡池、商店、获牌和阵容可行性都要用本局条件，"
                "工具会自动带入完整禁用，不要再对其他 Ban 组合求平均。禁用影响常规获取，不等于已有干员不能战斗。"
                "若题设冲突，指出具体冲突，不要擅自换局。")


def decode(code: str) -> MatchBans:
    code = code.strip()
    digits = code.removeprefix("#")
    if digits.isascii() and digits.isdecimal():
        if len(digits) > 6 or not 1 <= int(digits) <= TOTAL_COMBINATIONS:
            raise ValueError(f"Ban 编号范围为 1 到 {TOTAL_COMBINATIONS}。")
        core_index, addon_index = divmod(int(digits) - 1, len(_ADDON_KEYS))
        code = _CORE_KEYS[core_index] + _ADDON_KEYS[addon_index]
    if len(code) == 2:
        _, (core, addon) = han_book()
        if code[0] not in core or code[1] not in addon:
            raise ValueError("Ban 代号无效，请核对两个汉字的顺序，或使用四字母短码。")
        code = core[code[0]] + addon[code[1]]
    if len(code) != 4 or not code.isascii() or not code.isalpha():
        raise ValueError("Ban 代号无效，请使用编号、两字代号或四字母短码。")
    code = code.upper()
    if code[:2] not in _CORE or code[2:] not in _ADDON:
        raise ValueError("Ban 代号无效，请核对两字代号或四字母短码。")
    return MatchBans(code, _CORE[code[:2]], _ADDON[code[2:]])


def encode(core, addon) -> MatchBans:
    a, b = tuple(core), tuple(addon)
    if not (len(a) == len(set(a)) == len(b) == len(set(b)) == 5 and set(a) <= set(CORE) and set(b) <= set(ADDON)):
        raise ValueError("核心和附加必须各有五个不同的可禁盟约。")
    return decode(_CODES[frozenset(a)] + _CODES[frozenset(b)])


def _code_info(keys, match: MatchBans | None = None) -> dict:
    """Describe only known positions. Two Latin letters can refer to either position."""
    sides, _ = han_book()
    parts = []
    for i, key in keys:
        part = sides[i][key]
        names = (_CORE, _ADDON)[i][key]
        origin = part.origin(match.names if match else names)
        parts.append({
            "position": ("大盟约首字", "小盟约次字")[i], "han": part.char,
            "letters": key, "banned": list(names), "origin": origin,
            "borrowed": bool(part.example), "excluded_operator": part.out_of_pool,
            "excluded_bonds": list(_pool_covenants()[part.out_of_pool]),
        })
    if match:
        return {"parts": parts, "han": match.han, "code": match.code, "number": match.number,
                "label": match.label()}
    if not parts:
        raise ValueError("查 Ban 代号请给齐五个不同的大盟约或五个不同的小盟约。")
    return {"parts": parts, "ambiguous": len(parts) > 1}


def lookup_names(names) -> dict:
    banned = set(names)
    if banned - set(CORE) - set(ADDON):
        raise ValueError("含有不可禁用的盟约。")
    groups = [banned.intersection(side) for side in (CORE, ADDON)]
    if any(len(group) > 5 for group in groups):
        raise ValueError("每类最多禁用五个盟约。")
    keys = [(i, _CODES[frozenset(group)]) for i, group in enumerate(groups) if len(group) == 5]
    return _code_info(keys, encode(*groups) if len(keys) == 2 else None)


def lookup_code(code: str) -> dict:
    if not isinstance(code, str) or not (code := code.strip()):
        raise ValueError("请输入 Ban 代号、短码或编号。")
    # A well-formed text search may return no hits. Binding a game still
    # uses decode(), which must reject an unrecognised or reversed pair.
    if len(code) <= 2 and all("一" <= c <= "鿿" for c in code):
        _, (core, addon) = han_book()
        if ((len(code) == 1 and code not in core and code not in addon)
                or (len(code) == 2 and (code[0] not in core or code[1] not in addon))):
            return {"input": code, "found": False, "parts": [], "reason": "现行出池版未收录该写法及字序。"}
    if len(code) == 1 and not code.isascii():
        _, inputs = han_book()
        keys = [(i, side[code]) for i, side in enumerate(inputs) if code in side]
    elif len(code) == 2 and code.isascii() and code.isalpha():
        keys = [(i, code.upper()) for i, book in enumerate((_CORE, _ADDON)) if code.upper() in book]
    else:
        return lookup_names(decode(code).names)
    if not keys:
        raise ValueError("未找到这个 Ban 代号字或两位短码，请核对输入。")
    return _code_info(keys)


def random_bans() -> MatchBans:
    """The pinned mode has equal weights on each side. Draw from canonical codes only."""
    return decode(choice(_CORE_KEYS) + choice(_ADDON_KEYS))


def current_bans() -> MatchBans | None:
    return _CURRENT.get()


@contextmanager
def match_scope(code):
    token = _CURRENT.set(decode(code) if code else None)
    try:
        yield
    finally:
        _CURRENT.reset(token)


def with_bans(names, *, mode=MODE, version=VERSION):
    match = current_bans()
    if match is None:
        return names
    if mode != MODE or version != VERSION:
        raise ValueError("该 Ban 代号仅适用于规程Ⅰ 1.0.1 联合终极模拟。")
    if set(names).difference(match.names):
        raise ValueError(f"指定的禁用条件与 Ban 代号 {match.code} 冲突。\n{match.description()}")
    return match.names
