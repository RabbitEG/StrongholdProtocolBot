from itertools import combinations
import unittest

from stronghold.assistant import run_local_tool
from stronghold.ban_codes import match_scope, decode
from stronghold.lineup_search import plan_lineup
from stronghold.pool_state import snapshot
from stronghold.report_components import build_components


OWNED = ["角峰", "锏", "耶拉", "灵知", "野鬃"]
GOAL = {"谢拉格": 6, "卡西米尔": 3}


def endgame(**changes):
    return plan_lineup(**dict(dict(owned=OWNED, slots=2, targets=GOAL, ban_code="MATK"), **changes))


class LineupSearch(unittest.TestCase):
    def test_last_two_and_alternatives_require_harmony(self):
        result = endgame()
        self.assertEqual(result["current"], {"谢拉格": 4, "卡西米尔": 2})
        self.assertEqual(result["gap"], {"谢拉格": 2, "卡西米尔": 1})
        self.assertEqual(result["minimum_additions"], 2)
        self.assertEqual(result["must_buy"], ["魔王"])
        self.assertEqual(result["plans"][0], dict(buy=["初雪", "魔王"], cost=7, counts=GOAL))
        alt = endgame(exclude=["初雪"])
        self.assertEqual(alt["plans"][0]["buy"], ["哈洛德", "魔王"])
        self.assertTrue(all("初雪" not in plan["buy"] for plan in alt["plans"]))
        for r in (endgame(exclude=["魔王"]), endgame(level=5)):
            self.assertFalse(r["feasible"])
            self.assertEqual((r["minimum_additions"], r["short_by"]), (3, 1))
            self.assertNotIn("plans", r)

    def test_optional_and_required_conversion(self):
        conversion = dict(partner="卡西米尔竞技旗", wearer="角峰")
        regular = endgame(transfer=conversion)
        self.assertEqual(regular["transfers"], 0)
        saved = endgame(exclude=["魔王"], transfer=conversion)
        self.assertEqual(saved["transfer"]["slots"], 2)
        self.assertEqual(saved["plans"][0], dict(buy=["哈洛德", "初雪"], counts=GOAL, cost=6, wearer="角峰"))
        self.assertFalse(endgame(transfer=dict(conversion, required=True, wearer="锏"))["feasible"])
        with self.assertRaisesRegex(ValueError, "装备格"):
            endgame(transfer=conversion, locked_gear=["角峰"])
        with self.assertRaisesRegex(ValueError, "转职"):
            endgame(transfer={"partner": "寻呼模块"})
        self.assertFalse(endgame(transfer={"partner": "卡西米尔竞技旗"}, locked_gear=OWNED,
                                 candidates=["极光", "初雪"], slots=1)["feasible"])
        self.assertTrue(endgame(transfer={"partner": "卡西米尔竞技旗"}, locked_gear=OWNED,
                                candidates=["极光", "初雪"])["feasible"])

    def test_held_cards_survive_bans_and_multicore_still_buyable(self):
        with match_scope("MATK"):
            result = run_local_tool("plan_lineup", dict(owned=["慕斯"], targets={"维多利亚": 3},
                                   slots=2, candidates=["酒神", "哈洛德", "魔王", "慕斯"]))
        self.assertEqual(result["owned_out_of_pool"], ["慕斯"])
        self.assertEqual(result["must_buy"], ["哈洛德", "魔王"])
        self.assertEqual(result["unavailable"]["酒神"], "本局出池")
        self.assertEqual(result["ban_code"], "MATK")
        self.assertFalse(endgame(owned=["魔王"], targets={"炎": 1}, candidates=[], slots=0)["feasible"])
        self.assertEqual(endgame(owned=OWNED + ["魔王", "初雪"], slots=0)["minimum_additions"], 0)

    def test_picks_require_real_profile_and_obey_tier_limit(self):
        options = dict(owned=["黍", "余"], targets={"炎": 3}, candidates=["重岳"], slots=1)
        self.assertTrue(endgame(**options, picks=[dict(name="重岳")], level=5)["feasible"])
        self.assertFalse(endgame(**options, picks=[dict(name="重岳", tier=6)], level=5)["feasible"])
        self.assertFalse(endgame(**options, picks=[dict(name="重岳")], ban_code="AAAA")["feasible"])
        for picks in ([dict(name="重岳", covenants=["叙拉古"])], [dict(name="未知外援")],
                      [dict(name=n) for n in ("重岳", "维什戴尔", "莫菲丝")]):
            with self.assertRaises(ValueError):
                endgame(picks=picks)

    def test_invalid_conditions_do_not_shift_the_match_or_overcount(self):
        with match_scope("GCSF"), self.assertRaisesRegex(ValueError, "冲突"):
            endgame()
        for changes in [dict(owned=["锏", "锏"]), dict(owned=["未知干员"]), dict(slots=4),
                        dict(slots=True), dict(level=False), dict(targets={"绝技": 5}), dict(targets={}),
                        dict(exclude=["角峰"]), dict(ban_code=None), dict(banned_covenants=["炎"])]:
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                endgame(**changes)
        self.assertEqual(endgame(ban_code=None, banned_covenants=list(decode("MATK").names))["ban_code"], "MATK")

    def test_six_plus_three_in_both_directions(self):
        r = plan_lineup(owned=["角峰", "锏"], slots=6, ban_code="MATK")
        self.assertEqual(r["combination_count"], 12)
        counts = {tuple(row["targets"]): row["minimum_additions"] for row in r["combinations"]}
        self.assertEqual(counts["谢拉格", "卡西米尔"], 5)
        self.assertEqual(counts["卡西米尔", "谢拉格"], 5)
        self.assertEqual(len(build_components("plan_lineup", r)[0]["rows"]), 12)

    def test_independent_subset_oracle_and_must_buy_beyond_display_limit(self):
        # Different draw, other goals. Enumerate all name subsets, without the DP.
        owned = ["地灵", "折光", "车尔尼", "黑键", "奥斯塔"]
        pool = ["复奏", "魔王", "卡涅利安", "艾雅法拉", "薇薇安娜", "锏", "伺夜", "拉普兰德", "忍冬"]
        data = snapshot()
        rows = {r["name"]: r for r in data["operators"]}
        for level in (3, 5, 6):
            for omission in ([], ["复奏"], ["魔王"]):
                allowed = [n for n in pool if rows[n]["tier"] <= level and n not in omission]
                goals = {"莱塔尼亚": 6, "叙拉古": 3}
                result = plan_lineup(owned=owned, slots=3, targets=goals, ban_code="AAAA",
                                     candidates=pool, level=level, exclude=omission)
                for size in range(4):
                    exact = [set(team) for team in combinations(allowed, size)
                             if all(sum(k in rows[n]["covenants"] for n in (*owned, *team)) + ("魔王" in team) >= v
                                    for k, v in goals.items())]
                    if exact:
                        break
                self.assertEqual(result["feasible"], bool(exact))
                if exact:
                    self.assertEqual(result["minimum_additions"], size)
                    self.assertEqual(set(result["must_buy"]), set.intersection(*exact))
                    for plan in result["plans"]:
                        self.assertIn(set(plan["buy"]), exact)

    def test_shop_choices_are_forced_and_include_all_last_cards(self):
        r = endgame(offers=["初雪", "砾", "魔王", "酒神", "角峰"])
        snow, gravel, king, banned, duplicate = r["offers"]
        self.assertEqual(snow["last_card_choices"], ["魔王"])
        self.assertEqual(gravel["short_by"], 1)
        self.assertEqual(set(king["last_card_choices"]), {"初雪", "雪猎", "哈洛德", "极光", "圣聆初雪", "凛御银灰"})
        self.assertEqual(king["plans"][0]["cost"], 7)
        self.assertEqual(king["example_remaining"], ["初雪"])
        self.assertEqual(banned["reason"], "本局出池")
        self.assertEqual(duplicate["reason"], "已上阵")
        table, = build_components("plan_lineup", r)
        self.assertEqual(len(table["rows"]), 5)
        self.assertIn("还少 1 格", table["rows"][1])
        self.assertIn("6 人", table["rows"][2][1])
        # Independently pin each choice as a current unit and remove its slot.
        for op in (snow, gravel, king):
            test = endgame(owned=OWNED+[op["first"]], slots=1)
            self.assertEqual(op["feasible"], test["feasible"])
            self.assertEqual(op["minimum_additions"], test["minimum_additions"]+1)
            if op["feasible"]:
                self.assertEqual(op["last_card_choices"], test["last_card_choices"])

    def test_pivot_is_opt_in_and_examines_all_ties(self):
        team = OWNED + ["拜松", "截云", "余"]
        self.assertFalse(endgame(owned=team, slots=0)["feasible"])
        r = endgame(owned=team, slots=0, keep=["角峰", "余"])
        self.assertEqual(r["minimum_changes"], 2)
        self.assertEqual(set(r["must_remove"]), {"拜松", "截云"})
        self.assertEqual(set(r["must_keep"]), set(OWNED+["余"]))
        self.assertEqual(set(r["plans"][0]["remove"]), {"拜松", "截云"})
        self.assertEqual(r["must_buy"], ["魔王"])
        self.assertIn("换下", build_components("plan_lineup", r)[0]["headers"])
        self.assertFalse(endgame(owned=team, slots=0, keep=["拜松", "截云"])["feasible"])
        free = endgame(owned=team, slots=0, keep=[])
        self.assertEqual(free["must_remove"], [])
        self.assertEqual(set(free["must_keep"]), set(OWNED))
        for kwargs in (dict(keep=["砾"]), dict(keep=[], targets=None), dict(offers=[]), dict(offers=["锏"]*2)):
            with self.assertRaises(ValueError):
                endgame(**kwargs)

    def test_unseen_pivot_matches_all_legal_drop_and_purchase_subsets(self):
        team = ["安哲拉", "斯卡蒂", "深巡", "水月", "烈夏", "真理", "老鲤", "野鬃"]
        pool = ["幽灵鲨", "歌蕾蒂娅", "浊心斯卡蒂", "克莱门莎", "魔王", "维伊", "折桠"]
        rows = {r["name"]: r for r in snapshot()["operators"]}
        goals = {"阿戈尔": 6, "乌萨斯": 3}
        for lock in ([], ["老鲤"], ["野鬃", "老鲤"]):
            for first in (None, "折桠", "魔王"):
                answer = plan_lineup(owned=team, slots=0, targets=goals, ban_code="GCSF", candidates=pool,
                                     keep=lock, offers=[first] if first else None)
                case = answer["offers"][0] if first else answer
                optimum, solutions = None, []
                for drop_count in range(len(team)+1):
                    for dropped in combinations(set(team)-set(lock), drop_count):
                        for added in combinations(pool, drop_count):
                            if first and first not in added:
                                continue
                            present = (set(team)-set(dropped)) | set(added)
                            if all(sum(b in rows[n]["covenants"] for n in present) + ("魔王" in present) >= v
                                   for b, v in goals.items()):
                                optimum = drop_count
                                solutions.append((set(dropped), set(added)))
                    if solutions:
                        break
                self.assertEqual(case["feasible"], bool(solutions))
                if solutions:
                    self.assertEqual(case["minimum_changes"], optimum)
                    self.assertEqual(set(case["must_keep"]), set(team)-set.union(*(p[0] for p in solutions)))
                    self.assertEqual(set(case["must_remove"]), set.intersection(*(p[0] for p in solutions)))
                    self.assertEqual(set(case["must_buy"]), set.intersection(*(p[1] for p in solutions)))
