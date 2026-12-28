"""Model-directed route suggestions remain independent from the user's question."""
import json
import unittest

from stronghold.providers import ModelTurn
from stronghold.routing import TopicRouter, Work, PRIMARY_ROUTING_RESPONSE_FORMAT


def response(**changes):
    payload = dict(topic="stronghold", profile="mechanics", paths=["draw", "pool", "shop"],
                   objectives=[], followup=False, reference_id=None, damage_model="L1", compare=False,
                   compare_targets=False, sweep=False, equal_damage=False, all_leaders=False,
                   aggregate_leaders=False, review_conditions=False)
    payload.update(changes)
    return ModelTurn(json.dumps(payload), [], [])


def parse(question, **changes):
    return TopicRouter._parse_primary({"current_question": question}, response(**changes))


class MultiPathRouting(unittest.TestCase):
    def test_production_schema_requires_ordered_paths(self):
        schema = PRIMARY_ROUTING_RESPONSE_FORMAT["schema"]
        self.assertIn("paths", schema["required"])
        self.assertNotIn("work", schema["properties"])
        self.assertIn("direct", schema["properties"]["paths"]["items"]["enum"])

    def test_multiple_routes_are_advice_and_do_not_reclassify(self):
        result = parse("商店刷到佩佩的概率", paths=["draw", "pool", "shop", "direct"],
                       objectives=["battle_damage"], all_leaders=True)
        self.assertEqual(result.intent.work, Work.DRAW)
        self.assertEqual(result.intent.paths, (Work.DRAW, Work.POOL, Work.SHOP, Work.DIRECT))
        self.assertEqual(result.intent.objectives, ("battle_damage",))
        self.assertTrue(result.intent.all_leaders)

    def test_both_protocols_prefer_paths(self):
        result = parse("单段伤害多少", paths=["battle", "hit"], work="lookup")
        self.assertEqual(result.intent.work, Work.BATTLE)
        self.assertEqual(result.intent.paths, (Work.BATTLE, Work.HIT))

    def test_legacy_recordings_remain_accepted(self):
        payload = json.loads(response().text)
        payload.pop("paths")
        payload["work"] = "draw"
        result = TopicRouter._parse_primary({"current_question": "从十个里取一个"}, ModelTurn(json.dumps(payload), [], []))
        self.assertEqual(result.intent.work, Work.DRAW)
        self.assertEqual(result.intent.paths, ())

    def test_empty_duplicate_or_unknown_paths_rejected(self):
        for paths in ([], ["draw", "draw"], ["draw", "invalid"], "draw"):
            with self.subTest(paths=paths), self.assertRaises(ValueError):
                parse("查概率", paths=paths)

    def test_model_topic_is_not_reclassified_by_local_keywords(self):
        result = parse("卫戍佩佩造成多少伤害", topic="arknights_numeric", profile=None,
                       paths=["direct"])
        self.assertEqual(result.topic.value, "arknights_numeric")
