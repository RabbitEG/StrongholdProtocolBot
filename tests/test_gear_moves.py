"""Reassignment costs and floors are checked against physical item placements."""
from itertools import product
import json
import os
import unittest

from stronghold import gear_moves
from stronghold.answer_receipt import capture_answer_receipt
from stronghold.assistant import Assistant
from stronghold.battle_engine import BATTLE_NAME, BattleEngine
from stronghold.decision_context import compact_tool_result
from stronghold.experiment_matrix import expand
from stronghold.providers import ToolCall, ModelTurn
from stronghold.report_components import build_components
from stronghold.report_layout import capture_report
from stronghold.requested_items import requested_items_gap
from stronghold.routing import TopicRouter
from stronghold.store import KnowledgeStore
from tests.test_allocation_generation import CatalogEngine
from tests.test_assistant import TracingProvider
from tests.test_damage_goal import route


class Catalog(CatalogEngine):
    def _invoke(self, payload):
        data = super()._invoke(payload)
        slot = payload["input"]["slot"]
        data["index"] = "甲乙丙".index(slot)
        if slot == "甲":
            data["items"]["d"]["forbidden"] = False
        return data


def prepare(items, owners, **options):
    slots = list("甲乙丙")
    args = dict(plans=[dict(label="模板",units=[dict(name=s) for s in slots])],
                matrix=dict(allocation=dict(slots=slots,items=items,owners=owners,**options)))
    return expand(Catalog(),{"input":args})


def fixture(**options):
    rows, matrix = prepare(["a","b"],["甲","甲"],**options)
    plans = []
    for row in rows:
        roster = [dict(name=u["name"],uid=u["name"],items=u["items"]) for u in row["units"]]
        cards = {u["name"]: u["items"] for u in roster}
        fights = []
        for target, favored in (("x","乙"),("y","丙")):
            damage = {"甲":100+40*("a" in cards["甲"])+10*("b" in cards["甲"]),
                      "乙":10, "丙":10}
            damage[favored] += 120*("a" in cards[favored])+30*("b" in cards[favored])
            units = {k: dict(first_deploy_s=0,leader_damage=v) for k,v in damage.items()}
            fights.append(dict(target=target,team=dict(leader_damage=sum(damage.values())),units=units))
        plans.append(dict(label=row["label"],roster=roster,placements={},points=[dict(complete=True,fights=fights)]))
    return dict(complete=True,warnings=[],metric="leader_damage",plans=plans,matrix=matrix,
                targets={"x":dict(label="第一靶"),"y":dict(label="第二靶")},seeds=[1],window_s=90)


class GearMovesTests(unittest.TestCase):
    def test_identical_copies_match_minimum_over_physical_permutations(self):
        recipients = "甲乙丙"
        items = ["a","a","b","b"]
        def placement(where):
            return tuple(tuple(sorted(k for k,s in zip(items,where) if s==actor)) for actor in recipients)
        for owners in [list("甲乙丙丙"),list("甲甲乙丙")]:
            choices = {}
            for current in product(recipients, repeat=4):
                if max(current.count(s) for s in recipients)>2:
                    continue
                cost = sum(x!=y for x,y in zip(owners,current))
                key = placement(current)
                choices[key] = min(cost,choices.get(key,99))
            for cap in range(5):
                _, meta = prepare(items,owners,max_moves=cap)
                allocation = meta["allocation"]
                measured = allocation["variants"]
                base = measured[allocation["movement"]["baseline"]]
                observed = {tuple(tuple(row[s]) for s in recipients):len(gear_moves.changes(base,row))
                            for row in measured.values()}
                self.assertEqual(observed,{k:v for k,v in choices.items() if v<=cap})

    def test_invalid_and_unwearable_baseline_cannot_be_substituted(self):
        for owners, options in [(["甲"],{}),(["甲","陌生人"],{}),(["乙","甲"],{}),
                                (["甲","乙"],dict(max_moves=True)),(["甲","乙"],dict(max_moves=3)),
                                (["甲","乙"],dict(keep_pct={"丙":101})),(["甲","乙"],dict(keep_pct={"其他":99})),
                                (["甲","乙"],dict(team_min=-1)),(["甲","乙"],dict(team_min=True))]:
            with self.subTest(owners=owners,options=options), self.assertRaises(ValueError):
                prepare(["d","b"],owners,**options)
        with self.assertRaises(ValueError):
            prepare(["a","a","b"],["甲"]*3)

    def test_per_target_minimum_goal_and_personal_floor(self):
        r = fixture(keep_pct={"甲":90},team_min=190)
        gear_moves.evaluate(r)
        movement = r["matrix"]["allocation"]["movement"]
        for target, actor in (("x","乙"),("y","丙")):
            case = movement["by_target"][target]
            self.assertEqual(case["baseline"]["team"],170)
            self.assertEqual(case["without_personal_floor"]["team"],270)
            self.assertEqual(case["best"]["team"],190)
            self.assertEqual(case["minimum_to_goal"]["moves"],1)
            self.assertEqual(movement["changes"][case["best"]["plan"]],[["b","甲",actor]])
        table = build_components(BATTLE_NAME,r)[0]
        self.assertIn("给乙",table["rows"][0][2])
        self.assertIn("给丙",table["rows"][1][2])
        r = fixture(team_min=190)
        gear_moves.evaluate(r)
        case = r["matrix"]["allocation"]["movement"]["by_target"]["x"]
        self.assertEqual(case["best"]["moves"],2)
        self.assertEqual(case["minimum_to_goal"]["moves"],1)

    def test_infeasible_limit_and_keep_original(self):
        for opts in [dict(max_moves=0),dict(keep_pct={"甲":100})]:
            r = fixture(team_min=191, **opts)
            gear_moves.evaluate(r)
            case = r["matrix"]["allocation"]["movement"]["by_target"]["x"]
            self.assertIsNone(case["best_change"])
            self.assertIsNone(case["minimum_to_goal"])
            self.assertEqual(case["shortfall"],21)
            self.assertEqual(case["best"],case["baseline"])

    def test_wrong_layout_partial_and_tampered_measurements_do_not_rank(self):
        for kind in ("partial","missing","layout","gear","deploy","total"):
            r = fixture()
            plan = r["plans"][0]
            f = plan["points"][0]["fights"][0]
            if kind=="partial": r["complete"] = False
            if kind=="missing": r["plans"].pop()
            if kind=="layout": plan["placements"] = {"x":[1,2]}
            if kind=="gear": plan["roster"][0]["items"] = ["unexpected"]
            if kind=="deploy": f["units"]["甲"]["first_deploy_s"] = None
            if kind=="total": f["team"]["leader_damage"] = 0
            gear_moves.evaluate(r)
            with self.subTest(kind=kind):
                self.assertFalse(r["complete"])
                self.assertNotIn("by_target",r["matrix"]["allocation"]["movement"])
                self.assertFalse(build_components(BATTLE_NAME,r))


NAMES = ["锏","逻各斯","克莱门莎"]
QUESTION = ("精锐锏S3、逻各斯S3、克莱门莎S3同队，锏现在带普通萨尔贡浓茶和普通迅捷作战粮，克莱门莎带普通可靠怀表，"
            "逻各斯空装。领袖固定靶防御800法抗30，90战斗秒，种子1和2。锏至少保留原伤害的九成，"
            "要全队平均打够74万，最少挪几件装备？")

def request():
    return dict(target=dict(kind="fixed",defense=800,resistance=30),time_s=90,trials=2,seed=1,
                plans=[dict(label="三人",units=[dict(name=n,skill=3,elite=True) for n in NAMES])],
                matrix=dict(allocation=dict(slots=NAMES,items=["可靠怀表","萨尔贡浓茶","迅捷作战粮"],
                    owners=["克莱门莎","锏","锏"],keep_pct={"锏":90},team_min=740000)))


@unittest.skipUnless(os.getenv("STRONGHOLD_ENGINE_ROOT"),"需要本地战斗引擎")
class LiveMovementTests(unittest.IsolatedAsyncioTestCase):
    @classmethod
    def setUpClass(cls):
        cls.engine = BattleEngine.configured()

    def test_real_assignment_one_change_budget_has_no_solution(self):
        args = request()
        args["matrix"]["allocation"]["max_moves"] = 1
        data = self.engine.run(BATTLE_NAME,args)
        self.assertTrue(data.get("complete"),data.get("error") or data.get("warnings"))
        view = compact_tool_result(BATTLE_NAME,dict(data,battle_result_id=1))
        rule = view["allocation"]["movement"]
        point = rule["by_target"]["fixed"]
        self.assertIsNone(point["minimum_to_goal"])
        self.assertEqual(point["best"]["moves"],1)
        self.assertEqual(rule["over_limit"] + len(data["plans"]),24)
        self.assertAlmostEqual(point["best"]["team"],691578.052,places=2)
        check = lambda q: requested_items_gap(q,set(NAMES),data,self.engine.root)
        self.assertFalse(check(QUESTION))
        self.assertTrue(check("锏必须带普通萨尔贡浓茶和普通迅捷作战粮，挪几件装备？"))
        self.assertTrue(check(QUESTION.replace("普通萨尔贡浓茶","进阶萨尔贡浓茶")))

    async def test_handoff_from_player_wording_to_measured_table(self):
        router = TopicRouter(mode="model",model_primary=TracingProvider([
            route("battle",all_leaders=False,compare=True)]))
        self.addAsyncCleanup(router.aclose)
        answer = "至少挪两件。锏把迅捷作战粮给克莱门莎，克莱门莎把可靠怀表给锏，全队约75.19万。"
        args = request()
        args["matrix"]["allocation"]["owners"][0] = "克莱门沙"
        args["matrix"]["allocation"]["keep_pct"]["克莱门沙"] = 0
        provider = TracingProvider([ModelTurn("",[ToolCall(BATTLE_NAME,json.dumps(args),"move")],[]),
                                    ModelTurn(answer,[],[])]+[ModelTurn("缺少资料。",[],[])]*3)
        bot = Assistant(provider,KnowledgeStore(),router=router,battle_engine=self.engine,public_search=False,
                        allow_python=True,require_numeric_workflow=True)
        with capture_answer_receipt() as rec, capture_report(True) as report:
            reply = await bot.answer(QUESTION,"test","synthetic")
        self.assertIn("gear_moves",provider.requests[0]["instructions"])
        self.assertTrue(any(e["stage"]=="verified_answer" for e in rec.trace),
                        (reply,[e for e in rec.trace if e["stage"]=="tool"]))
        output = next(m for m in provider.requests[1]["history"] if m.get("call_id")=="move")
        case = json.loads(output["output"])["allocation"]["movement"]["by_target"]["fixed"]
        self.assertEqual(case["minimum_to_goal"]["moves"],2)
        self.assertGreaterEqual(case["minimum_to_goal"]["team"],740000)
        self.assertIn("至少挪两件",reply)
        table = next(t for k,t in report.components.items() if k.startswith("gear-moves-"))
        self.assertEqual(len(table["rows"]),4)
        self.assertIn("可靠怀表",table["rows"][2][1])
