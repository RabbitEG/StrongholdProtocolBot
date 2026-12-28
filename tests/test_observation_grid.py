"""Exercise request parsing, raw sampled damage, phase steering and delivery."""
from copy import deepcopy
from itertools import product
import unittest
from unittest.mock import patch

from stronghold.battle_inputs import BattleInputs
from stronghold.decision_flow import fixed_training_only
from stronghold.lead_changes import lead_changes
from stronghold.observation_grid import ObservationGrid
from stronghold.question_edits import linked_question, linked_snapshot, question_turns, revised_question
from stronghold.report_data import capture_charts,record_calculation
from stronghold.battle_engine import BATTLE_NAME
from stronghold.routing import Topic,TopicRouter,Work
from tests.test_damage_goal import route
from tests import test_requested_battle as source


def grid(q, history=()):
    parsed = BattleInputs.parse(q,previous_questions=history,followup=bool(history))
    return ObservationGrid.parse(q,parsed,history)


def sample(seconds=120,resist=35):
    r=source.measured(source.request(seconds=seconds,resist=resist))
    r.update(_partial_verified=True,battle_result_id=1,sweep=None,times=list(range(0,seconds+1,30)))
    for i,plan in enumerate(r["plans"],1):
        point=plan["points"][0]
        fight=point["fights"][0]
        target=point["target_values"]["fixed"]
        target["timeline"]=point["timeline"]=[i*t for t in r["times"]]
        fight["timeline"]=[dict(t=t,leader_damage=i*t,team_leader_damage=2*i*t) for t in r["times"]]
        target["value"]=fight["focus"]["leader_damage"]=seconds*i
        fight["team"]["leader_damage"]=2*seconds*i
    return r


def paired_sample(seconds):
    r = sample(seconds)
    for plan in r["plans"]:
        p = plan["points"][0]
        p["value"] = p["timeline"][-1]
    return r


class GridTests(unittest.TestCase):
    def test_new_match_preserves_only_the_named_experimental_settings(self):
        first = "六叙400/700层，固定靶防御300/700法抗20/60一一对应，打30/60现实秒，种子17。"
        q = "保留同一固定靶和时长，换局后只看三维100层"
        current = BattleInputs.parse(q, previous_question=first, followup=True)
        self.assertEqual((current.layers, current.seeds), ({"维多利亚": (100, 3)}, ()))
        grid = ObservationGrid.parse(q, current, (first,))
        self.assertTrue(grid.paired and grid.real)
        self.assertEqual(list(grid.cells()), [(30, 300, 20), (30, 700, 60), (60, 300, 20), (60, 700, 60)])
        chain = (first, q)
        for edit, expected in (("下一局，只保留原来固定靶，改打45秒", [(None, 300, 20), (None, 700, 60)]),
                               ("换一局，只沿用时间窗", [(30, None, None), (60, None, None)])):
            b = BattleInputs.parse(edit, previous_questions=chain, followup=True)
            self.assertEqual((b.layers, b.seeds), ({}, ()))
            self.assertEqual(list(ObservationGrid.parse(edit, b, chain).cells()), expected)

    def test_preserving_one_fixed_value_never_revives_the_previous_match(self):
        old = "六叙400层，固定靶防御560法抗35，打50秒，种子1至4。"
        q = "新一局，固定靶不变，三奥术160层。"
        b = BattleInputs.parse(q, previous_question=old, followup=True)
        self.assertEqual((b.defense, b.resistance, b.time, b.seeds), (560, 35, None, ()))
        self.assertEqual(b.layers, {"奥术": (160, 3)})
        seeds = "换一局，只保留种子"
        self.assertEqual(BattleInputs.parse(seeds, previous_question=old, followup=True).seeds, (1, 2, 3, 4))
        for edit in (seeds, "下一局，不保留木桩和时长"):
            b = BattleInputs.parse(edit, previous_questions=(old, q), followup=True)
            self.assertFalse(b.fixed or b.time or b.layers or b.seeds)

    def test_two_horizons_show_differences_only_at_the_requested_samples(self):
        g = grid("固定靶打60和120战斗秒")
        result = paired_sample(120)
        a, b = result["plans"]
        # The second plan overtakes the first after 60 seconds.
        point = a["points"][0]
        curve = [0, 80, 159, 170, 180]
        point["timeline"] = point["target_values"]["fixed"]["timeline"] = curve
        point["target_values"]["fixed"]["value"] = point["value"] = curve[-1]
        fight = point["fights"][0]
        fight["focus"]["leader_damage"] = curve[-1]
        fight["team"]["leader_damage"] = curve[-1] * 2
        for row, v in zip(fight["timeline"], curve):
            row.update(leader_damage=v, team_leader_damage=v*2)
        result["plans"] = [b, a]
        g.observe(result)
        evidence = lead_changes([result])
        note = g.tables(evidence).tables[0]["note"]
        self.assertIn("60 战斗秒时「逻各斯 S1」多 39.00 点", note)
        self.assertIn("120 战斗秒时「逻各斯 S3」多 60.00 点", note)
        self.assertNotIn("90 战斗秒", note)
        self.assertNotIn("多 ", g.tables().summary)
        stale = lead_changes([paired_sample(120)], include_stable=True)
        self.assertNotIn("多 ", g.tables(stale).summary)

    def test_split_windows_only_join_consistent_samples_from_the_same_pair(self):
        q = "固定靶打60和120战斗秒"
        short, long = paired_sample(60), paired_sample(120)
        long["plans"].reverse()
        def combine(*results, text=q):
            g = grid(text)
            for result in results:
                g.observe(result)
            return g.timed_pair(results)
        for pair in ((short, long), (long, short)):
            evidence = combine(*pair)
            self.assertIn("「S3」多 120.000 点", evidence.point_conflict("120秒时S1领先。"))
            self.assertFalse(evidence.point_conflict("60秒时S3领先。"))
            self.assertFalse(evidence.point_conflict("实测，90秒时S3领先。"))
            self.assertIn("没有采样", evidence.point_conflict("实测，95秒时S3领先。"))
        self.assertIsNone(combine(short, long, text=q + "全队总伤害"))
        self.assertIsNone(combine(short, long, text="固定靶打40和80现实秒"))
        for field in ("seeds", "resistance", "gear", "label", "conflict", "total", "rejected"):
            r = deepcopy(short)
            plan = r["plans"][0]
            point = plan["points"][0]
            if field == "seeds":
                r["seeds"] = [87]
            if field == "resistance":
                r["targets"]["fixed"]["stats"]["res"] += 2
            if field == "gear":
                plan["roster"][0]["items"] = ["other"]
            if field == "label":
                plan["label"] = "另一组"
            if field == "conflict":
                point["fights"][0]["timeline"][1]["leader_damage"] += 1
                point["target_values"]["fixed"]["timeline"][1] += 1
            if field == "total":
                point["value"] += 1
            if field == "rejected":
                r["_partial_verified"] = False
            self.assertIsNone(combine(r, long), field)

    def test_accepted_scalar_edits_with_an_explicit_old_value(self):
        base = "固定靶，防御350，法抗20，种子1至4，打30秒，三维多利亚80层"
        q = revised_question(base, "请把观察窗口从30秒改为42秒，防御从350改成600")
        q = revised_question(q, "将法术抗性由20点换成35点，维多利亚从80层改成120层")
        conditions = BattleInputs.parse(q)
        self.assertEqual((conditions.time, conditions.defense, conditions.resistance),
                         ((42, False), 600, 35))
        self.assertEqual(conditions.layers, {"维多利亚": (120, 3)})
        self.assertEqual(conditions.seeds, (1, 2, 3, 4))
        self.assertFalse(grid(q))
        self.assertEqual(grid(revised_question(q, "改成10/20秒")).times, (10, 20))
        for edit in ("把窗口从30战斗秒改到50战斗秒", "窗口从30秒改到50"):
            self.assertEqual(BattleInputs.parse(revised_question(base, edit)).time, (50, False))

    def test_live_followups_keep_player_turns_and_ignore_preview_and_plan_numbers(self):
        base = "固定靶，防御350，法抗20，打到30战斗秒，种子1至4"
        initial = revised_question(base, "防御换成400")
        first = linked_question(linked_snapshot(initial, "先测法抗45，打90秒", "目标防御900"), "那防御700呢？")
        later = linked_question(linked_snapshot(first, "看看前120秒", None), "那只打到55战斗秒呢？")
        self.assertEqual(question_turns(later), [base, "防御换成400", "那防御700呢？", "那只打到55战斗秒呢？"])
        self.assertFalse(grid(later))
        result = BattleInputs.parse("法抗改成38", previous_questions=(later,), followup=True)
        self.assertEqual((result.defense, result.resistance, result.time, result.seeds),
                         (700, 38, (55, False), (1, 2, 3, 4)))
        self.assertEqual(linked_snapshot(base, "假设" * 2000, None, limit=len(base) + 2), base)
        for text in ("沿用原题「不完整", "普通提问」。本次要求（优先）防御800", "沿用原题「条件」。本次要求（优先）"):
            self.assertEqual(question_turns(text), [text])

    def test_scalar_edits_never_rewrite_other_requests_or_change_units(self):
        base = "打30秒，维多利亚80层"
        for text in ("若从30秒改成45秒会怎样", "别把维多利亚80层改成120层",
                     "把维多利亚80层换成谢拉格120层", "维多利亚从80层改成100层和120层两组",
                     "把维多利亚80层改成120层，150层", "维多利亚从80层改成120层前后各是多少？",
                     "把窗口从30秒改成45层", "技能持续时间从30秒改成45秒",
                     "把窗口从30秒改成45秒？", "法抗从20改成35%", "把攻速100改成120"):
            self.assertEqual(question_turns(revised_question(base, text)), [base, text])
        edit = "维多利亚从80层改成120层"
        self.assertEqual(question_turns(edit), [edit])
        self.assertEqual(question_turns(edit, (base,)), [base, edit])

    def test_accepted_edits_and_answer_followups_share_one_order_of_conditions(self):
        base = "固定靶，防御350，法抗20，种子1至4，打30秒和60秒，维多利亚80层"
        change = "时间窗改成42秒，防御改成600，其他不变"
        later = "把法抗改成35，别的照旧"
        first = revised_question(base, change)
        updated = revised_question(first, later)
        self.assertEqual(question_turns(updated), [base, change, later])
        expected = BattleInputs.parse(later, previous_questions=(base, change), followup=True)
        self.assertEqual(BattleInputs.parse(updated), expected)
        self.assertEqual((expected.time, expected.defense, expected.resistance, expected.seeds),
                         ((42, False), 600, 35, (1, 2, 3, 4)))
        self.assertEqual(expected.layers["维多利亚"][0], 80)
        self.assertFalse(grid(updated))
        self.assertEqual(grid("把窗口改成15/45秒", (updated,)).times, (15, 45))
        self.assertEqual(grid(revised_question(base, later)).times, (30, 60))
        for text in (base + "\n最新修改（优先）" + change, "原题（保留未修改的要求）退回到原题"):
            self.assertEqual(question_turns(text), [text])

    def test_change_one_or_many_windows_and_keep_the_other_axes(self):
        first = "固定靶，防御1000，法抗20/50，种子61和62，打到30秒和拖到90秒分别看累计伤害"
        for q, expected in (("那只打到45秒呢",(45,False)), ("只看短局20秒",(20,False)),
                            ("只测60秒",(60,False)), ("只打到第40秒谁高",(40,False)),
                            ("原来打30/90秒，换成撑到35现实秒",(35,True))):
            history = (first, q)
            target = BattleInputs.parse("再把法抗改为55", previous_questions=history, followup=True)
            self.assertEqual((target.time,target.defense,target.resistance,target.seeds),
                             (expected,1000,55,(61,62)),q)
            self.assertFalse(grid("再把法抗改为55",history),q)
            current = grid(q,(first,))
            self.assertEqual((current.times,current.resistance), ((),(20,50)),q)
        history = ("固定靶，打满120秒", "打到35秒谁高，拖至80秒呢")
        self.assertEqual(grid("只改装备",history).times,(35,80))
        self.assertIsNone(BattleInputs.parse("只改装备",previous_questions=history,followup=True).time)
        self.assertFalse(grid("改测75秒",history))
        self.assertEqual(grid("改成60/90秒",history).times,(60,90))
        self.assertEqual(grid("只看60秒或90秒",history).times,(60,90))
        for q in ("只算45秒", "其余不变，改到45秒", "改为只看45秒"):
            self.assertEqual(BattleInputs.parse(q,previous_questions=history,followup=True).time, (45,False), q)
        self.assertFalse(grid("打30~50秒",history))
        self.assertIsNone(BattleInputs.parse("打30~50秒",previous_questions=history[:1],followup=True).time)

    def test_short_question_changes_only_an_established_window(self):
        first = "固定靶，防御750法抗40，打45现实秒，种子61和62"
        turns = (first, "只按三人合计算占比", "其余不变，那30秒呢？")
        current = BattleInputs.parse("换回全队分母", previous_questions=turns, followup=True)
        self.assertEqual((current.time, current.defense, current.resistance, current.seeds),
                         ((30, True), 750, 40, (61, 62)))
        multiple = grid("那25秒和50秒呢？", turns)
        self.assertEqual((multiple.times, multiple.real), ((25, 50), True))
        self.assertFalse(grid("30秒呢", (first, "那25/50秒呢")))
        self.assertEqual(BattleInputs.parse("那30战斗秒呢", previous_questions=turns, followup=True).time,
                         (30, False))
        self.assertIsNone(BattleInputs.parse("30秒呢？").time)
        for q in ("技能持续20秒", "冷却间隔10秒", "部署后第7秒开技"):
            self.assertEqual(BattleInputs.parse("那30秒呢", previous_questions=(first, q), followup=True).time,
                             (45, True))

    def test_event_times_and_negated_changes_preserve_the_previous_windows(self):
        for q in ("打到20秒时开技", "拖到第30秒后部署", "不打到60战斗秒", "技能持续时长50秒",
                  "只看打到20秒至50秒这段", "有效输出窗口10秒", "杂兵每批可打5秒",
                  "技能持续20/40秒，先别改时长", "时窗不变，改测装备"):
            self.assertEqual(grid(q, ("固定靶打30/90秒",)).times, (30,90),q)
            item = BattleInputs.parse(q, previous_question="固定靶打120秒", followup=True)
            self.assertEqual(item.time, (120,False),q)

    def test_separate_horizons_keep_the_observed_clock_and_exact_samples(self):
        for q in ("总时长120战斗秒，打到30秒谁强？拖到90秒呢？",
                  "短局30秒和长局90秒，打满120秒也要算。",
                  "如果只打30秒，打至90秒，再打满120秒分别选谁？"):
            g = grid("固定靶，" + q)
            self.assertEqual(g.times, (30,90,120), q)
            g.observe(sample())
            self.assertFalse(g.gap())
            self.assertEqual(len(g.tables().tables[0]["rows"]), 3)
        g = grid("固定靶，撑到20现实秒谁高？打到80现实秒呢？")
        self.assertTrue(g.real)
        g.observe(sample())
        self.assertEqual(g.tables().tables[0]["rows"][0][1], "30.00 / 1.00")
        missing = grid("固定靶，打到31秒看累计，拖至90秒还领先吗？")
        missing.observe(sample())
        self.assertIn("31战斗秒", missing.gap())
        self.assertIsNone(missing.tables())

    def test_do_not_turn_corrections_or_skill_timings_into_observations(self):
        for q in ("原来打30秒，改成打满90秒", "只打满60秒，不打90秒",
                  "打到20现实秒呢？打满120战斗秒呢？", "打满60秒，打到第30秒时开技",
                  "只比较打到40秒至60秒这一段，整场打满120秒", "总时长120秒，技能窗口10秒，首开20秒"):
            self.assertFalse(grid("固定靶，" + q), q)

    def test_exact_samples_and_endpoints(self):
        g=grid("固定靶防御1000，打60/90/120战斗秒，累计伤害各多少")
        self.assertEqual(g.size,3)
        g.observe(sample())
        self.assertEqual(g.gap(),"")
        table=g.tables().tables[0]
        self.assertEqual(len(table['rows']),3)
        self.assertEqual(table["rows"][1],["90战斗秒","90.00 / 1.00","180.00 / 2.00","+90.00 / +100.00%"])
        self.assertIn("防御 1000",table["note"])

    def test_interpolation_and_corrupt_intermediate_values_do_not_pass(self):
        for cause in ("missing","mismatch","incomplete","wrong_t","missing_target"):
            with self.subTest(cause=cause):
                g=grid("固定靶打90和120战斗秒")
                r=sample()
                point=r["plans"][1]["points"][0]
                fight=point["fights"][0]
                if cause=="missing":fight.pop("timeline")
                if cause=="mismatch":fight["timeline"][3]["leader_damage"]+=1
                if cause=="incomplete":r["_partial_verified"]=False
                if cause=="wrong_t":fight["timeline"][3]["t"]=89.9
                if cause=="missing_target":point["fights"].clear()
                g.observe(r)
                self.assertIn("90战斗秒",g.gap())
                self.assertIsNone(g.tables())
        g=grid("固定靶打91/120战斗秒")
        g.observe(sample())
        self.assertIn("91战斗秒",g.gap())

    def test_actual_clock_and_team_damage(self):
        g=grid("打固定靶40秒和80现实秒的全队累计伤害")
        g.observe(sample())
        self.assertFalse(g.gap())
        self.assertIn("120.00 / 2.00",g.tables().tables[0]["rows"][0])
        self.assertIn("240.00 / 2.00",g.tables().tables[0]["rows"][1])

    def test_team_focus_and_combined_scopes(self):
        for scope in ("全队输出","队伍总伤害","团队伤害","整队DPS"):
            g=grid("固定靶打60/120战斗秒，"+scope)
            g.observe(sample())
            self.assertEqual(g.tables().tables[0]["rows"][0][1],"120.00 / 2.00",scope)
        for scope in ("占全队伤害的比例","全队伤害占比","不算全队输出，只看个人伤害"):
            self.assertFalse(grid("固定靶打60/120战斗秒，"+scope).team)
        for scope in ("个人和全队累计伤害","全队与个人输出","主C伤害及全队输出"):
            g=grid("固定靶打60/120战斗秒，"+scope)
            g.observe(sample())
            rows=g.tables().tables[0]["rows"]
            self.assertEqual(len(rows),4)
            self.assertEqual(rows[0][:2],["60战斗秒 · 个人","60.00 / 1.00"])
            self.assertEqual(rows[1][:2],["60战斗秒 · 全队","120.00 / 2.00"])
        g=grid("改为打60/90秒",("固定靶打60/120秒，个人和全队累计伤害",))
        self.assertTrue(g.both)
        r=sample()
        del r["plans"][1]["points"][0]["fights"][0]["timeline"][2]["team_leader_damage"]
        g.observe(r)
        self.assertTrue(g.gap())

    def test_charts_use_the_requested_damage_scope(self):
        for scopes,expected in [((True,), [240,480]), ((False,True), [120,240,240,480])]:
            with capture_charts() as charts:
                record_calculation(BATTLE_NAME,sample(),fixed_scopes=scopes)
                self.assertEqual(len(charts),1)
                self.assertIn("全队",charts[0].title)
                self.assertEqual([round(s.points[-1][1]*10000) for s in charts[0].series],expected)

    def test_decreasing_or_impossible_cumulative_samples_do_not_count(self):
        for value in (91,125):
            r=sample()
            pt=r["plans"][0]["points"][0]
            pt["fights"][0]["timeline"][2]["leader_damage"]=value
            pt["target_values"]["fixed"]["timeline"][2]=value
            g=grid("固定靶打60/120秒")
            g.observe(r)
            self.assertIn("60战斗秒",g.gap())

    def test_numbers_do_not_cross_axes(self):
        for q in ("固定靶防御1,200，法抗20/50，60/90战斗秒累计伤害",
                  "固定靶1200防20/50抗，打60/90秒",
                  "固定靶防1200抗20、50，60秒和90秒的伤害"):
            g=grid(q)
            self.assertEqual((g.defense, g.resistance,g.times),((),(20,50),(60,90)),q)
            self.assertEqual(g.constants(BattleInputs.parse(q)).defense,1200,q)

    def test_controls_and_seed_drift(self):
        for field in ["seeds","focus","gear","model","time_scale","fixed_position"]:
            with self.subTest(field=field):
                g=grid("固定靶打120秒，分别测20和50法抗")
                one=sample(resist=20)
                two=sample(resist=50)
                if field=="seeds":two["seeds"]=[123]
                if field=="focus":two["plans"][0]["focus"]=[]
                if field=="gear":two["plans"][0]["roster"][0]["items"]=["new"]
                if field=="model":two["model"]="L2"
                if field=="time_scale":two["clock"]["speed"]=2
                if field=="fixed_position":two["targets"]["fixed"]["position"]=[5,11]
                g.observe(one)
                g.observe(two)
                self.assertIn("1/2",g.gap())
                good=sample(resist=50)
                good["plans"].reverse()
                for plan in good["plans"]:plan["label"]="补测"+plan["label"]
                g.observe(good)
                self.assertFalse(g.gap())

    def test_followup_overrides_and_non_windows(self):
        first="固定靶防御1000，法抗20/50，打60/90/120战斗秒"
        g=grid("其他不变，法抗改为30。",(first,))
        self.assertEqual((g.times,g.resistance),((60,90,120),()))
        self.assertEqual(grid("其余不变，时长改为80秒",(first,)).times,())
        g=grid("改打领袖，不再打固定靶，打200战斗秒",(first,))
        self.assertFalse(g)
        self.assertFalse(grid("换个问题，固定靶累计伤害"))
        self.assertEqual(grid("按一一对应的防御1000/2000、法抗20/50固定靶").size,2)
        for q in ("技能持续30/50秒，攻击间隔1.2/1.5秒","分别在20/30战斗秒开技","固定靶的防御降低20%/40%",
                  "普通和精锐在60/120秒时开技", "技能持续20/40战斗秒，打固定靶150秒",
                  "只给我60秒到120秒的输出区间","固定靶打60战斗秒和80现实秒"):
            self.assertFalse(grid(q),q)

    def test_shorter_plots_replaced_only_for_identical_samples(self):
        for order in ((60,90,120),(120,90,60)):
            with capture_charts() as charts:
                for seconds in order:
                    for res in (20,50):
                        record_calculation(BATTLE_NAME,sample(seconds,res))
                self.assertEqual(len(charts),2)
                self.assertTrue(all(c.series[0].points[-1][0]==120 for c in charts))
                self.assertTrue(all('逻各斯' in c.title for c in charts))
                self.assertIn("法抗 50",charts[1].title)
                changed=sample(60,20)
                changed["plans"][0]["points"][0]["timeline"][1]+=5
                record_calculation(BATTLE_NAME,changed)
                self.assertEqual(len(charts),3)

    def test_training_target_is_not_an_explicit_game_mode(self):
        self.assertTrue(fixed_training_only("分别测试固定靶，用防御0/1200。"))
        self.assertFalse(fixed_training_only("别测固定靶"))
        router=TopicRouter(mode="model")
        for q,topic,follow in [
            ("固定靶测试两个技能",Topic.STRONGHOLD,False),
            ("本体普通关卡的固定靶",Topic.ARKNIGHTS_NUMERIC,False),
            ("非卫戍，固定靶",Topic.ARKNIGHTS_NUMERIC,False),
            ("改打固定靶",Topic.ARKNIGHTS_NUMERIC,True),
        ]:
            state=dict(current_question=q,previous_question="本体怎么计算",previous_topic="arknights_numeric")
            choice=router._parse_primary(state,route("battle",topic="arknights_numeric",profile=None,followup=follow,objectives=["battle_damage"]))
            self.assertEqual(choice.topic,topic)
            self.assertEqual(choice.intent.work,Work.BATTLE)


class MultiInputWorkflow(unittest.IsolatedAsyncioTestCase):
    async def test_winner_contradicting_the_second_window_cannot_pass_after_two_runs(self):
        probe = source.RequestedBattle()
        q = "固定靶防御1000法抗35，打60和120战斗秒，比较逻各斯两种方案累计伤害。"
        cases = [source.experiment(source.request(seconds=t, resist=35), str(t)) for t in (60, 120)]
        with patch.object(source, "measured", side_effect=[paired_sample(60), paired_sample(120)]):
            text, trace, _ = await probe.answer(q, [cases], draft="60秒时S3领先，120秒时S1领先。")
        self.assertFalse(probe.verified(trace))
        self.assertIn("120 战斗秒时", text)
        self.assertIn("「S3」多 120.000 点", text)
        self.assertIn("60 战斗秒时「逻各斯 S3」多 60.00 点", text)

    async def test_only_accepted_original_measurements_cover_requested_combinations(self):
        q="固定靶分别测防御1000/2000和法抗45/65，打90/120战斗秒，比较逻各斯两种方案累计伤害。"
        cases=[source.experiment(source.request(seconds=t,defense=d,resist=r),str(i))
               for i,(t,d,r) in enumerate(product([90,120],[1000,2000],[45,65]))]
        probe=source.RequestedBattle()
        text,trace,_=await probe.answer(q,[cases[:-1]])
        self.assertFalse(probe.verified(trace))
        self.assertIn("7/8",text)
        self.assertIn("120战斗秒 · 防御2000 · 法抗65",text)
        self.assertIn("本地记录",text)
        _,trace,_=await probe.answer(q,[cases],actual=source.request(seconds=90))
        self.assertFalse(probe.verified(trace))
        text,trace,_=await probe.answer(q,[cases[:5],cases[5:]])
        self.assertTrue(probe.verified(trace),text)
        self.assertIn("固定靶｜累计伤害与窗口 DPS",text)
        self.assertEqual(sum(e["stage"]=="observation_grid" for e in trace),8)
