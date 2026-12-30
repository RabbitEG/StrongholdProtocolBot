import json
from unittest import TestCase, skipUnless
from unittest.mock import patch
import numpy as np
from stronghold import collection, peer_tools, terminal_dps
from stronghold.report_components import build_components
from stronghold.match_pool import match_pool
from tests.test_collection_search import experiment


class DuetTests(TestCase):
    def test_only_first_per_round_even_when_reward_completes_pair(self):
        market = collection.Market(match_pool(None, "AAPN", None, 6, None), ["铃兰"], duet=True)
        sim = collection.Trials(market, 2, 15)
        a, b, c, d, e, f, g = map(int, np.flatnonzero((market.need == 3) & ~market.wanted)[:7])
        sim.held[0, [a, b, c, d]] = 2
        sim.row[0, :3] = [a, c, d]
        sim.cash[:] = 100
        # First acquisition causes a chain through b. Later in the same round
        # c must receive one reward. Simulate another round for d.
        with patch.object(sim, "gift", side_effect=[np.array([n]) for n in [b, e, e, f, f, g]]) as gifts:
            sim.take(np.array([0]), np.array([0]), 1)
            self.assertEqual(gifts.call_count, 3)
            sim.take(np.array([0]), np.array([1]), 1)
            self.assertEqual(gifts.call_count, 4)
            sim.duet_used.fill(False)
            sim.take(np.array([0]), np.array([2]), 1)
            self.assertEqual(gifts.call_count, 6)
        self.assertEqual(sim.bonus.tolist(), [2, 0])

    def test_duet_search_and_report(self):
        r = experiment(strategy="二重奏")
        self.assertEqual(r["strategy"], "复奏")
        self.assertTrue(any(row["mean_bonus_offers"] > 0 for row in r["search"]["groups"][0]["verified"]))
        self.assertIn("复奏", str(build_components(collection.NAME, r)))
        with self.assertRaises(ValueError):
            experiment(strategy="复奏", economy="利滚利")

    def test_followup_inherits_strategy_but_not_extra_search(self):
        raw = '{"upgrades":[2,4,6,8]}'
        for q in ("复奏策略每轮怎么拿齐", "玩复奏固定升本路线"):
            data = json.loads(
                collection.search_arguments(raw, q, [(collection.NAME, dict(search={"groups": []}))])
            )
            self.assertEqual(data["strategy"], "复奏")
            self.assertNotIn("search", data)
        self.assertNotIn(
            "strategy", json.loads(collection.search_arguments(raw, "我想尽快拿到复奏、空弦", []))
        )
        empty = '{"upgrades":[], "strategy":"普通"}'
        for q, strategy in [("玩复奏", "复奏"), ("不用复奏", "普通"), ("比较复奏策略和普通", "普通")]:
            self.assertEqual(json.loads(collection.search_arguments(empty, q, []))["strategy"], strategy)


class ToolTests(TestCase):
    def test_shop_quote_is_explicit_even_for_an_empty_row(self):
        schema = peer_tools.SHOP_TOOL["parameters"]
        self.assertIn("upgrade_price", schema["required"])
        for level, cap in enumerate((5, 8, 11, 12, 13), 1):
            with self.subTest(level=level):
                with self.assertRaisesRegex(ValueError, "缺.*upgrade_price"):
                    peer_tools.project(4, level, 2, [], [])
                with self.assertRaisesRegex(ValueError, f"0至{cap}"):
                    peer_tools.project(4, level, 2, [], [], cap + 1)
        with self.assertRaisesRegex(ValueError, "六本"):
            peer_tools.project(4, 6, 2, [], [], 1)

    def test_bounds(self):
        one = dict(operator="斥罪", skill=1, boss="管", seconds=180)
        for x in (
            [one] * 13,
            [dict(one, seconds=0)],
            [dict(one, skill=True)],
            [dict(one, boss="旧版本")],
            [dict(one, items=["<html>"])],
            [dict(one, js="...")],
            [dict(one, operator="未知")],
            [dict(one, bonds=[dict(name="奥术", members=1, layers=500)])],
            [dict(one, bonds=[dict(name="叙拉古", members=2, layers=400)])],
        ):
            with self.assertRaises(ValueError):
                terminal_dps.validate(x)
        with self.assertRaises(ValueError):
            peer_tools.project(3, 1, 6, [], [])
        self.assertEqual(terminal_dps.metric("前 180s 周期 DPS", 180), "周期")
        self.assertEqual(terminal_dps.metric("至击杀 DPS 下界（主体最迟 149.20s）", 180), "击杀下界")
        with self.assertRaises(ValueError):
            terminal_dps.metric("前 240s 周期 DPS", 180)

    @skipUnless(peer_tools.available(peer_tools.DPS), "须本机发行包")
    def test_actual_dps(self):
        args = dict(
            cases=[
                dict(
                    operator=n,
                    skill=s,
                    seconds=180,
                    boss="管",
                    bonds=[
                        dict(name="叙拉古", members=6, layers=400),
                        dict(name="奥术", members=3, layers=100),
                    ],
                )
                for n, s in [("荒芜拉普兰德", 2), ("贝洛内", 1)]
            ]
        )
        r = peer_tools.run(peer_tools.DPS, args)
        self.assertFalse(r["consistent_window"])
        self.assertEqual([x["metric"] for x in r["rows"]], ["周期", "击杀下界"])
        self.assertIn("击杀下界", str(build_components(peer_tools.DPS, r)))

    @skipUnless(peer_tools.available(peer_tools.SHOP), "须本机 Rust")
    def test_free_roll_spends_a_voucher_before_cash(self):
        for funds,free in ((4,1),(0,2)):
            r = peer_tools.project(6,4,funds,[],["初雪"],4,free_refreshes=free)
            actions = {item["action"]:item for item in r["rows"]}
            self.assertEqual(actions["刷新"]["funds"],funds)
            self.assertEqual(actions["刷新"]["free_refreshes"],free-1)
            self.assertEqual(actions["锁店"]["free_refreshes"],free)
            self.assertTrue(actions["刷新"]["unknown"])
            self.assertEqual("买初雪" in actions,funds>=3)
            if funds>=3:
                self.assertEqual(actions["买初雪"]["free_refreshes"],free)
            panel = build_components(peer_tools.SHOP,r)[0]
            self.assertIn("免费刷",panel["title"])
            self.assertIn("剩余免费刷",panel["headers"])

    @skipUnless(peer_tools.available(peer_tools.SHOP), "须本机 Rust")
    def test_rust_starts_from_the_same_position(self):
        r = peer_tools.project(2, 1, 5, ["霜叶", "霜叶"], ["霜叶", "镜匠"], 4)
        data = {x["action"]: x for x in r["rows"]}
        self.assertEqual(data["升本"]["funds"], 1)
        self.assertEqual(data["买霜叶"]["funds"], 3)
        self.assertEqual(data["买霜叶"]["hand"], ["精锐霜叶"])
        self.assertEqual(data["买霜叶"]["reward"], "merge")
        discounted = peer_tools.project(4, 3, 2, [], ["真理", "至简"], 4)
        self.assertEqual(
            [row["funds"] for row in discounted["rows"] if row["action"].startswith("买")], [1, 1]
        )
        self.assertIn("晋升奖励", str(build_components(peer_tools.SHOP, r)))
        self.assertTrue(data["刷新"]["unknown"])
        self.assertEqual(len(data), len(r["rows"]))
