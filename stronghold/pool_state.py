"""Versioned, exact pre-match shop states. No shop refresh or card-copy randomness."""

from dataclasses import dataclass
from fractions import Fraction
from functools import lru_cache
from itertools import combinations, product
import json
from math import comb, lcm
from pathlib import Path

from .store import normalize


@lru_cache(maxsize=1)
def _snapshots() -> tuple[dict, ...]:
    folder = Path(__file__).with_name("data")
    return tuple(json.loads(source.read_text(encoding="utf-8")) for source in sorted(folder.glob("pool-*.json")))


def snapshot(version: str | None = None) -> dict:
    if version is None:
        version = "act3autochess@V3_1_1"
    data = [entry for entry in _snapshots() if version in (entry["version"], entry["asset_version"])]
    if len(data) != 1:
        available = "、".join(entry["asset_version"] for entry in _snapshots())
        raise ValueError(f"该版本没有唯一的卡池配置，本地可用数据只有 {available}")
    return data[0]


def shop_price(config, name, tier):
    """Regulation I 1.0.1, ordinary shop before player-wide discounts.

    Match.player.priceOf dispatches the offered operator's SERVER_PRICE
    before other modifiers. Checked against all 142 visible base pieces.
    """
    return 1 if name in ("真理", "至简") else config["buy_prices"][str(tier)]


def promotion_copies(name, traits=()):
    """Initial cards needed to merge, independent of the elite's stock cost.

    The offline pool snapshot can lack the optional roster's trait text.
    Use the same regulation I recipe as the visible reward planner.
    """
    return 2 if name == "星极" or "只需两名本干员即可合成精锐" in traits else 3


@dataclass(frozen=True)
class Bond:
    name: str
    core: bool
    weight: int


@dataclass(frozen=True)
class BanRules:
    bonds: tuple[Bond, ...]
    fixed_off: frozenset[str]
    core_draws: int
    addon_draws: int

    def mask(self, names) -> int:
        by_name = {bond.name: 1 << index for index, bond in enumerate(self.bonds)}
        mask = 0
        for name in names:
            if name not in by_name:
                raise ValueError(f"没有盟约「{name}」的规则")
            mask |= by_name[name]
        return mask

    def names(self, mask: int) -> list[str]:
        return [bond.name for index, bond in enumerate(self.bonds) if mask & (1 << index)]

    def candidates(self, core: bool) -> tuple[tuple[int, int], ...]:
        return tuple((1 << index, bond.weight) for index, bond in enumerate(self.bonds)
                     if bond.core == core and bond.weight > 0 and bond.name not in self.fixed_off)


def resolve_mode(mode: str, version: str | None, difficulty: str | None = None) -> tuple[str, dict, BanRules]:
    data = snapshot(version)
    if not isinstance(mode, str):
        raise ValueError("mode 应为玩法名称或配置标识")
    modes = data["modes"]
    mode_name = normalize(mode).replace(" ", "")
    if difficulty is not None and not isinstance(difficulty, str):
        raise ValueError("difficulty 应为难度名或快照标识")
    difficulty = difficulty.strip().upper() if difficulty else None
    if mode_name in ("联合模拟", "联合", "独立模拟", "个人模拟"):
        family = "MULTI" if mode_name.startswith("联合") else "SINGLE"
        lookup = [key for key, value in modes.items() if value["type"] == family
                  and difficulty in (value["difficulty"], value["name"])]
    else:
        alias = mode_name.removeprefix("联合模拟").removeprefix("联合").lstrip("·：:")
        lookup = [key for key, value in modes.items() if alias in (
            key, value["name"], value["name"].removesuffix("模拟"),
        ) and (difficulty is None or difficulty in (value["difficulty"], value["name"]))]
    if len(lookup) != 1:
        raise ValueError(f"未匹配到玩法「{mode}」，请用终极模拟、标准模拟、极速模拟或规程等级1–20等具体名称")
    key, = lookup
    profile = modes[key]
    bonds = tuple(Bond(*bond) for bond in data["bonds"])
    fixed = frozenset(profile["fixed_off"])
    core_draws, addon_draws = profile["draws"]
    if profile["type"] == "SINGLE":
        core_draws = sum(bond.core and bond.weight > 0 and bond.name not in fixed for bond in bonds) // 2
    return key, profile, BanRules(bonds, fixed, core_draws, addon_draws)


def determining_covenants(covenants, rules: BanRules) -> tuple[str, ...]:
    """Regulation uses all core memberships, falling back to all add-ons."""
    rules.mask(covenants)
    core = {bond.name for bond in rules.bonds if bond.core}
    return tuple(name for name in covenants if name in core) or tuple(covenants)


def excluded(required: int, disabled: int) -> bool:
    return bool(required) and required & disabled == required


def _weighted_subsets(candidates: tuple[tuple[int, int], ...], draws: int) -> tuple[tuple[int, int], ...]:
    """Give each unordered subset an integer mass on a common denominator."""
    if not 0 <= draws <= len(candidates):
        raise ValueError("Ban 抽取数超出候选数")
    if draws in (0, len(candidates)) or len({weight for _, weight in candidates}) <= 1:
        return tuple((sum(bit for bit, _ in group), 1) for group in combinations(candidates, draws))
    total = sum(weight for _, weight in candidates)
    current = {0: (Fraction(1), 0)}
    for _ in range(draws):
        following = {}
        for mask, (mass, drawn_weight) in current.items():
            for bit, weight in candidates:
                if mask & bit:
                    continue
                new_mask = mask | bit
                previous = following.get(new_mask, (Fraction(0), 0))[0]
                following[new_mask] = (previous + mass * Fraction(weight, total - drawn_weight), drawn_weight + weight)
        current = following
    scale = lcm(*(mass.denominator for mass, _ in current.values()))
    return tuple((mask, int(mass * scale)) for mask, (mass, _) in current.items())


@dataclass(frozen=True, slots=True)
class ShopState:
    disabled: int
    present: int
    weight: int


@lru_cache(maxsize=8)
def ban_states(rules: BanRules, requirements: tuple[int, ...]) -> tuple[ShopState, ...]:
    core = rules.candidates(True)
    addon = rules.candidates(False)
    if not 0 <= rules.core_draws <= len(core) or not 0 <= rules.addon_draws <= len(addon):
        raise ValueError("Ban 抽取数超出候选数")
    if comb(len(core), rules.core_draws) * comb(len(addon), rules.addon_draws) > 500_000:
        raise ValueError("该配置的精确状态空间超过 50 万")
    fixed = rules.mask(rules.fixed_off)
    blocked = {}
    for index, requirement in enumerate(requirements):
        if requirement:
            blocked[requirement] = blocked.get(requirement, 0) | (1 << index)

    def absent(disabled: int, groups: dict[int, int]) -> int:
        mask = 0
        for required, operators in groups.items():
            if excluded(required, disabled):
                mask |= operators
        return mask

    core_mask = sum(bit for bit, _ in core)
    addon_mask = sum(bit for bit, _ in addon)
    core_groups, addon_groups, mixed_groups = {}, {}, {}
    fixed_absent = absent(fixed, blocked)
    for required, operators in blocked.items():
        if not operators & fixed_absent:
            possible = required & ~fixed
            if not possible & ~core_mask:
                core_groups[required] = operators
            elif not possible & ~addon_mask:
                addon_groups[required] = operators
            elif not possible & ~(core_mask | addon_mask):
                mixed_groups[required] = operators

    def enumerate_draws(candidates, draws, groups):
        return [(mask, weight, absent(mask | fixed, groups))
                for mask, weight in _weighted_subsets(candidates, draws)]

    every_operator = (1 << len(requirements)) - 1
    states = []
    for (core_ban, cw, ca), (addon_ban, aw, aa) in product(
        enumerate_draws(core, rules.core_draws, core_groups),
        enumerate_draws(addon, rules.addon_draws, addon_groups),
    ):
        disabled = fixed | core_ban | addon_ban
        missing = fixed_absent | ca | aa
        if mixed_groups:
            missing |= absent(disabled, mixed_groups)
        states.append(ShopState(disabled, every_operator ^ missing, cw * aw))
    return tuple(states)
