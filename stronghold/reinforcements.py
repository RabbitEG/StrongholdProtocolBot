"""Default self-selected operators for Regulation Sequence I."""

from .operator_aliases import ALIASES, normalize


REINFORCEMENTS = {
    "维什戴尔": {"covenant": "协防干员", "profession": "SNIPER", "branch": "bombarder", "summons": ("魂灵之影",)},
    "赤刃明霄陈": {"covenant": "炎", "profession": "WARRIOR", "branch": "artsfghter", "summons": ()},
    "重岳": {"covenant": "炎", "profession": "WARRIOR", "branch": "fighter", "summons": ()},
    "莫菲丝": {"covenant": "维多利亚", "profession": "CASTER", "branch": "soulcaster", "summons": ("卡尔顿",)},
}
DEFAULT_REINFORCEMENT_TIER = 5


def reinforcement_profile(name: str) -> dict | None:
    canonical = normalize(name.strip())
    canonical = ALIASES.get(canonical, canonical)
    if canonical not in REINFORCEMENTS:
        return None
    record = REINFORCEMENTS[canonical]
    return {
        "name": canonical,
        "acquisition": "自选",
        "tier": DEFAULT_REINFORCEMENT_TIER,
        "available_tiers": [5, 6],
        "covenants": [record["covenant"]],
        "profession": record["profession"],
        "branch": record["branch"],
        "traits": [],
        "summons": list(record["summons"]),
        "forms": {
            "initial": {"promotion": 2, "level": 1, "skill_rank": 4, "module_stage": 0},
            "elite": {"promotion": 2, "level": 60, "skill_rank": 7, "module_stage_by_tier": {"5": 1, "6": 3}},
        },
    }
