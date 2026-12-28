import copy
import json
import tempfile
import unittest
from pathlib import Path

from stronghold.requested_items import (
    align_equipment_labels, bind_item_grades, fixed_equipment, requested_items_gap, requested_items_hint,
)


class RequestedItemsTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        data = self.root / "data/versions/act3autochess-v3_1_1"
        data.mkdir(parents=True)
        rows = {}
        for name, key in [("精准狙击镜", "s"), ("维式重锤", "h")]:
            for golden in (False, True):
                item = key + ("b" if golden else "a")
                rows[item] = {"id": item, "name": name, "itemType": "EQUIP", "isGolden": golden}
        (data / "items.json").write_text(json.dumps(rows, ensure_ascii=False), encoding="utf-8")
        self.result = {
            "plans": [
                {
                    "label": "基准",
                    "roster": [{"name": "甲", "items": ["sa", "ha"]}, {"name": "乙", "items": ["sb"]}],
                }
            ]
        }

    def gap(self, q, r=None, operators=("甲", "乙")):
        return requested_items_gap(q, set(operators), r or self.result, self.root)

    def test_equipment_label_exchange_follows_operands_and_leaves_raw_plans_unchanged(self):
        def make(label, item):
            return dict(label=label, focus=["甲"], roster=[dict(uid="甲", items=[item])])
        plans = [make("维式重锤", "sa"), make("精准狙击镜", "ha"), make("自选路线", "hb")]
        comparison = dict(left="精准狙击镜", right="维式重锤", differences=[[None, -245]])
        observed = dict(complete=True, plans=plans, comparisons=[comparison])
        original = copy.deepcopy(observed)
        corrected = align_equipment_labels(observed, self.root)
        self.assertEqual(observed, original)
        self.assertEqual([p["label"] for p in corrected["plans"]], ["精准狙击镜", "维式重锤", "自选路线"])
        self.assertEqual(corrected["comparisons"], [dict(comparison, left="维式重锤", right="精准狙击镜")])
        self.assertIs(align_equipment_labels(corrected, self.root), corrected)
        for i in range(3):
            self.assertIs(corrected["plans"][i]["roster"], observed["plans"][i]["roster"])
        plans[0] = make("普通维式重锤", "hb")
        plans[1] = make("金色维式重锤", "hb")
        result = align_equipment_labels(dict(complete=True, plans=plans), self.root)
        self.assertEqual(result["plans"][0]["label"], "金色维式重锤（方案 1）")
        self.assertEqual(result["plans"][1]["label"], "金色维式重锤")
        for item in (make("快捷方案", "ha"), make("精准狙击镜", "unknown"), make("金色精准狙击镜", "sb"),
                     dict(make("精准狙击镜", "ha"), focus=["乙"]), dict(self.result["plans"][0], label="精准狙击镜")):
            control = dict(complete=True, plans=[item])
            self.assertIs(align_equipment_labels(control, self.root), control)

    def test_paired_preview_describes_the_measured_gear_not_the_submitted_label(self):
        from stronghold.battle_engine import BATTLE_NAME
        from stronghold.research import measured_preview
        from tests.test_observation_grid import sample
        data = sample()
        for plan, label, item in zip(data["plans"], ("维式重锤", "精准狙击镜"), ("sa", "hb")):
            plan["label"] = label
            unit, = plan["roster"]
            unit["items"] = [item]
            point, = plan["points"]
            value = point["target_values"]["fixed"]["value"]
            point["value"] = point["fights"][0]["units"][unit["uid"]]["leader_damage"] = value
        original = copy.deepcopy(data)
        def preview():
            return measured_preview(BATTLE_NAME, data, engine_root=self.root)
        text = preview()
        for expected in ("防御 1000", "法抗 35", "普通精准狙击镜  120 点", "金色维式重锤  240 点"):
            self.assertIn(expected, text)
        self.assertLessEqual(len(text), 180)
        self.assertEqual(data, original)
        data["plans"][1]["points"][0]["value"] = 200
        self.assertNotIn("240 点", preview())
        data = copy.deepcopy(original)
        data["plans"][1]["roster"][0]["items"] = ["unknown"]
        self.assertNotIn("240 点", preview())
        data["_partial_verified"] = False
        self.assertFalse(preview())

    def test_only_disambiguate_the_requested_wearer_and_single_grade(self):
        gear = ["精准狙击镜", "维式重锤"]
        plans = [{"units": [{"name": name, "items": gear.copy()} for name in ("甲", "乙")]}]
        hint, bindings = fixed_equipment("法抗改成65", {"甲","乙"}, self.root, previous=("甲带金色精准狙击镜。",))
        self.assertIn("金色精准狙击镜（sb）", hint)
        self.assertFalse(bind_item_grades({"plans": plans, "matrix": {"equipment": True}}, bindings))
        self.assertTrue(bind_item_grades({"plans": plans}, bindings))
        self.assertEqual(plans[0]["units"][0]["items"], ["sb", "维式重锤"])
        self.assertEqual(plans[0]["units"][1]["items"], gear)
        for items in ([], ["sa"], ["sb"], ["sa", "精准狙击镜"], ["精准狙击镜"] * 2):
            submitted = {"plans": [{"units": [{"name": "甲", "items": items.copy()}]}]}
            self.assertFalse(bind_item_grades(submitted, bindings))
            self.assertEqual(submitted["plans"][0]["units"][0]["items"], items)
        for q in ("甲带金色精准狙击镜和普通精准狙击镜", "甲带精准狙击镜", "甲带与不带金色精准狙击镜"):
            self.assertFalse(fixed_equipment(q, {"甲"}, self.root)[1], q)

    def test_fixed_actor_and_grade(self):
        self.assertFalse(self.gap("甲带精准狙击镜，比较S1和S3伤害。"))
        self.assertFalse(self.gap("甲带普通精准狙击镜。"))
        self.assertTrue(self.gap("甲带金色精准狙击镜。"))
        self.assertFalse(self.gap("乙带金色精准狙击镜。"))
        self.assertTrue(self.gap("乙带普通精准狙击镜。"))
        self.assertTrue(self.gap("甲带精准狙击镜，乙带维式重锤。"))
        self.assertTrue(self.gap("把金色精准狙击镜给甲。"))
        self.assertFalse(self.gap("把金色精准狙击镜给乙。"))
        self.assertTrue(self.gap("甲和乙都带金色精准狙击镜。"))

    def test_multi_gear_and_repeated_counts(self):
        self.assertFalse(self.gap("甲带普通精准狙击镜和普通维式重锤。"))
        self.assertTrue(self.gap("甲带金精准狙击镜和普通维式重锤。"))
        self.assertTrue(self.gap("甲带两个普通精准狙击镜。"))
        r = copy.deepcopy(self.result)
        r["plans"][0]["roster"][0]["items"] = ["sa", "sa"]
        self.assertFalse(self.gap("甲带两个普通精准狙击镜。", r))
        self.assertFalse(self.gap("甲带普通精准狙击镜和普通精准狙击镜。", r))
        self.assertTrue(self.gap("甲带两件金装。", r))
        r["plans"][0]["roster"][0]["items"] = ["sa", "sb"]
        self.assertFalse(self.gap("甲带精准狙击镜和普通精准狙击镜。", r))

    def test_empty_single_subject_and_not_other_equipment(self):
        self.assertTrue(self.gap("不带装备，甲伤害多少？", operators=("甲",)))
        r = copy.deepcopy(self.result)
        r["plans"][0]["roster"][0]["items"] = []
        self.assertFalse(self.gap("不带装备，甲伤害多少？", r, operators=("甲",)))
        self.assertFalse(self.gap("甲带精准狙击镜，其他装备不变。"))
        self.assertFalse(self.gap("甲的其他装备不带。"))

    def test_equipment_selection_or_comparison_is_not_locked(self):
        for q in (
            "甲带精准狙击镜还是维式重锤好？",
            "甲带不带精准狙击镜差多少？",
            "甲装备组合怎么选？",
            "甲带精准狙击镜和维式重锤分别测试。",
            "甲的装备选择哪个最好？",
            "甲带金装还是普通装？",
        ):
            with self.subTest(q=q):
                self.assertFalse(self.gap(q))
        # Explicit fixed constraint survives an unrelated skill comparison.
        self.assertTrue(self.gap("甲带金精准狙击镜，比较S1和S3。"))
        self.assertTrue(self.gap("甲带金精准狙击镜时S1还是S3更好？"))

    def test_slashes_distinguish_loadouts_from_fixed_gear(self):
        for q in ("甲转职/只带一个精准狙击镜/什么都不做，各自看进阶与否",
                  "甲带金精准狙击镜／空装", "甲带精准狙击镜/维式重锤"):
            self.assertFalse(requested_items_hint(q, {"甲"}, self.root), q)
        for q in ("甲带金精准狙击镜比较S1/S3", "甲带金精准狙击镜测100/200层",
                  "甲带金精准狙击镜，普通/精锐都算"):
            self.assertTrue(self.gap(q), q)

    def test_missing_evidence_and_compact_item_representations(self):
        r = copy.deepcopy(self.result)
        del r["plans"][0]["roster"][0]["items"]
        self.assertIn("无法核对", self.gap("甲带精准狙击镜。", r))
        r = copy.deepcopy(self.result)
        r["plans"][0]["roster"][0]["items"] = [{"id": "sb"}]
        self.assertFalse(self.gap("甲带金精准狙击镜。", r))
        r["plans"][0]["roster"][0]["items"] = [{"name": "精准狙击镜", "isGolden": True}]
        self.assertFalse(self.gap("甲带金精准狙击镜。", r))
        r["plans"][0]["roster"][0]["items"] = ["精准狙击镜"]
        self.assertTrue(self.gap("甲带金精准狙击镜。", r))
        self.assertFalse(self.gap("甲带精准狙击镜。", r))

    def test_previous_explicit_fixed_item_is_inherited(self):
        old = ('甲带金精准狙击镜，比较伤害。',)
        self.assertTrue(requested_items_gap('其他条件不变，改成法抗65。', {'甲','乙'}, self.result, self.root, previous=old))
        self.assertIn('甲：1件金色精准狙击镜', requested_items_hint('其余不变。', {'甲','乙'}, self.root, previous=old))
        old = ('甲带普通精准狙击镜。',)
        self.assertFalse(requested_items_gap('其他条件不变。', {'甲','乙'}, self.result, self.root, previous=old))
        # No fabricated condition for the other actor.
        r=copy.deepcopy(self.result);r['plans'][0]['roster'][1]['items']=[]
        self.assertFalse(requested_items_gap('法抗改成65。', {'甲','乙'}, r, self.root, previous=old))

    def test_replace_named_item_and_keep_other_fixed_item(self):
        old=('甲带普通精准狙击镜和普通维式重锤。',)
        q='把精准狙击镜换成金精准狙击镜，其他条件不变。'
        hint=requested_items_hint(q, {'甲','乙'}, self.root, previous=old)
        self.assertIn('金色精准狙击镜',hint)
        self.assertIn('普通维式重锤',hint)
        self.assertNotIn('普通精准狙击镜',hint)
        r=copy.deepcopy(self.result);r['plans'][0]['roster'][0]['items']=['sb','ha']
        self.assertFalse(requested_items_gap(q, {'甲','乙'}, r, self.root, previous=old))
        self.assertTrue(requested_items_gap(q, {'甲','乙'}, self.result, self.root, previous=old))

    def test_remove_or_add_item_and_empty(self):
        old=('甲带普通精准狙击镜。',)
        q='再加一件普通维式重锤。'
        self.assertFalse(requested_items_gap(q, {'甲','乙'}, self.result, self.root, previous=old))
        r=copy.deepcopy(self.result);r['plans'][0]['roster'][0]['items']=['sa']
        self.assertTrue(requested_items_gap(q, {'甲','乙'}, r, self.root, previous=old))
        self.assertIn('普通维式重锤',requested_items_hint(q, {'甲','乙'}, self.root, previous=old))
        remove='卸下精准狙击镜。'
        self.assertTrue(requested_items_gap(remove, {'甲','乙'}, self.result, self.root, previous=old))
        r['plans'][0]['roster'][0]['items']=[]
        self.assertFalse(requested_items_gap(remove, {'甲','乙'}, r, self.root, previous=old))
        self.assertIn('不带精准狙击镜',requested_items_hint(remove, {'甲','乙'}, self.root, previous=old))
        self.assertTrue(requested_items_gap('甲不带装备。', {'甲','乙'}, self.result, self.root, previous=old))
        self.assertFalse(requested_items_gap('甲不带装备。', {'甲','乙'}, r, self.root, previous=old))

    def test_equipment_choice_unfixes_only_the_varying_item(self):
        old=('甲带普通精准狙击镜和普通维式重锤。',)
        q='精准狙击镜还是维式重锤更好？'
        self.assertFalse(requested_items_gap(q, {'甲','乙'}, self.result, self.root, previous=old))
        self.assertFalse(requested_items_hint(q, {'甲','乙'}, self.root, previous=old))
        q='换成精准狙击镜还是维式重锤？'
        self.assertFalse(requested_items_hint(q, {'甲','乙'}, self.root, previous=old))

    def test_multiturn_updates_never_read_answers(self):
        old=('甲带普通精准狙击镜。','再加一件普通维式重锤。')
        self.assertFalse(requested_items_gap('其他不变，法抗改65。', {'甲','乙'}, self.result, self.root, previous=old))
        self.assertIn('普通维式重锤',requested_items_hint('其他不变，法抗改65。', {'甲','乙'}, self.root, previous=old))
        hint=requested_items_hint('甲带普通精准狙击镜，甲带普通维式重锤。', {'甲','乙'}, self.root)
        self.assertIn('普通精准狙击镜',hint)
        self.assertIn('普通维式重锤',hint)
        self.assertFalse(self.gap('甲带普通精准狙击镜，甲带普通维式重锤。'))
        self.assertTrue(self.gap('甲不带精准狙击镜。'))


if __name__ == "__main__":
    unittest.main()
