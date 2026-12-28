"""Project the pinned simulator snapshot onto the fields used to query the shop pool."""

import argparse
import json
from pathlib import Path


def build(source: Path) -> dict:
    def read(name):
        return json.loads((source / f"{name}.json").read_text(encoding="utf-8"))

    config, bonds, chess, bands = (read(name) for name in ("config", "bonds", "chess", "bands"))
    names = {key: value["name"] for key, value in bonds.items()}
    modes = {}
    for key, mode in config["modes"].items():
        difficulty = mode["difficulty"]
        counts = {**config["bans"][difficulty], **mode.get("bans", {}).get(difficulty, {})}
        modes[key] = {
            "name": mode["name"], "type": mode["type"], "difficulty": difficulty,
            "fixed_off": [names[bond] for bond in mode.get("inactiveBondIds", [])],
            "draws": [counts["core"], counts["addon"]],
            "custom_limits": mode.get("diyBringLimits", config["diyBringLimits"]),
        }
    operators = []
    ultimate = config["modes"]["mode_multi_abyss"]
    economy = {**config["economy"], **ultimate.get("economy", {})}
    equipment = {}
    for key, row in read("items").items():
        if row["itemType"] != "EQUIP" or row["isGolden"] or row["hideInShop"]:
            continue
        tier = row["tier"]
        if row["shopExcluded"]:
            equipment[row["name"]] = {"tier": tier, "excluded": row["shopExcludedBy"]}
            continue
        # The operator co-op multiplier does not apply to equipment stock.
        cap = economy.get("itemPoolCopiesOverrides", {}).get(key, economy["itemPoolCopies"][str(tier)])
        equipment[row["name"]] = {"tier": tier, "copies": cap, "mergeable": row["mergeable"]}
    copy_multiplier = economy["coopPoolMultiplier"]
    copy_overrides = economy.get("poolCopiesOverrides", {})
    for row in chess.values():
        if row["isGolden"] or row["isDiy"]:
            continue
        if not row["visible"] and not row["isHidden"]:
            continue
        elite = chess.get(row.get("goldenId"), {})
        can_hit_air = any(form.get("canHitFly") and form.get("dmgType") in {"phys", "arts", "true", "elemental"}
                          for form in (row, elite))
        operators.append({
            "name": row["name"], "tier": row["tier"], "covenants": [names[bond] for bond in row["bonds"]],
            "profession": row["profession"], "branch": row["subProfessionName"], "basic_anti_air": can_hit_air,
            "special": row["isHidden"], "prototype_id": (row.get("backup") or {}).get("charId"),
            **({"shop_copies": copy_overrides[row["chessId"]] * copy_multiplier} if row["chessId"] in copy_overrides else {}),
        })
    return {
        "asset_version": config["version"]["id"], "version": "1.0.1", "season": "卫戍协议·规程", "sequence": "Ⅰ",
        "bonds": [[name, bond["isCore"], bond["weight"]] for name, bond in zip(names.values(), bonds.values(), strict=True)],
        "modes": modes, "operators": operators,
        "ultimate_shop": {
            "income": economy["income"],
            "upgrade_prices": ultimate["upgradePrices"],
            "refresh_price": economy["refreshPrice"],
            "pool_copies": {tier: copies * copy_multiplier for tier, copies in economy["poolCopies"].items()},
            "buy_prices": {tier: prices["normal"] for tier, prices in economy["chessPrice"].items()},
            "slots": {level: slots["chess"] for level, slots in ultimate["shopSlots"].items()},
            "item_slots": {level: slots["item"] for level, slots in ultimate["shopSlots"].items()},
            "equipment": equipment,
            "promotion": {key: economy["rewardOffer"][key] for key in ("count", "tierOffset", "maxTier")},
            "first_promotion_bonuses": {
                band["name"]: buff["bb"]["count"]
                for band in bands.values()
                for buff in band.get("buffs", [])
                if buff["key"] == "promote_char_extra_award" and buff["bb"]["n"] == 1
            },
        },
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    args.output.write_text(json.dumps(build(args.source), ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
