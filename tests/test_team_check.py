"""Explicit planning from zero is distinct from bringing an existing board to /ask."""
from contextlib import closing
from itertools import combinations
import unittest

from stronghold.ban_codes import CORE
from stronghold.group_commands import COMMAND_SCHEMES
from stronghold.group_help import help_text
from stronghold.team_check import MatchCheck
from tests import test_match_selection as harness
from tests.test_qq import MEMBER


SNOW = "角峰 锏 耶拉 灵知 野鬃 初雪 魔王".split()


class PlannedBoard(unittest.TestCase):
    def test_repair_preserves_all_core_tiers_not_only_missing_names(self):
        p = MatchCheck("DMGR",6)
        x = p.inspect(SNOW)
        self.assertEqual(x["tiers"],{"谢拉格":6,"卡西米尔":3})
        self.assertEqual(x["lost"],{"卡西米尔":3})
        self.assertEqual(x["blocked"],{"野鬃":"本局出池"})
        self.assertEqual(x["repair"]["plans"][0]["buy"],["薇薇安娜"])
        self.assertEqual(x["repair"]["plans"][0]["cost"],4)
        p = MatchCheck("MATK",5)
        x = p.inspect(SNOW)
        self.assertEqual(set(x["blocked"]),{"锏","魔王"})
        self.assertFalse(x["repair"]["feasible"])
        self.assertEqual(x["repair"]["short_by"],2)
        self.assertNotIn("出池",p.describe("雪",SNOW))

    def test_independent_small_replacement_choices(self):
        tested = 0
        for code in ("GCSF","DMGR","AAAA","MATK","MNAV"):
            pool = MatchCheck(code,6)
            def counts(lineup):
                harmony = any("调和" in pool.bonds[n] for n in lineup)
                raw = {k:sum(k in pool.bonds[n] for n in lineup) for k in CORE}
                return {k:x+int(harmony and x>0) for k,x in raw.items()}
            for roster in [SNOW, "哈洛德 慕斯 酒神 薇薇安娜 锏".split(),
                           "卡涅利安 复奏 黑键 车尔尼 奥斯塔 折光".split(),
                           "重岳 烛煌 余 角峰 维什戴尔".split()]:
                x = pool.inspect(roster)
                if not (x["lost"] and 1<=len(x["blocked"])<=2):
                    continue
                tested += 1
                targets = {k:3*(min(v,6)//3) for k,v in counts(roster).items() if v>=3}
                self.assertEqual(x["tiers"],targets)
                available = [name for name in pool.prices if not pool.reason[name] and name not in roster]
                options = []
                for n in range(1,len(x["blocked"])+1):
                    for group in combinations(available,n):
                        actual = counts((*x["keep"],*group))
                        if all(actual[k]>=v for k,v in targets.items()):
                            options.append((n,sum(pool.prices[a] for a in group)))
                self.assertEqual(x["repair"]["feasible"],bool(options))
                if options:
                    plan=x["repair"]["plans"][0]
                    self.assertEqual((len(plan["buy"]),plan["cost"]),min(options))
        self.assertGreaterEqual(tested,4)


class CheckInGroup(unittest.IsolatedAsyncioTestCase):
    asyncSetUp = harness.MatchSelection.asyncSetUp
    send = harness.MatchSelection.send

    async def test_check_does_not_mutate_or_purchase_and_uses_only_my_match(self):
        for scheme in COMMAND_SCHEMES.values():
            self.assertIn(scheme.render("/team check 雪队 5"),help_text(scheme,topic="ask"))
        self.assertIn("还没选局",await self.send("/team check"))
        await self.send("/team save 雪队 "+" ".join(SNOW))
        await self.send("/team save 自选 重岳 维什戴尔")
        await self.send("/ban use DMGR")
        self.assertIn("还没选局",await self.send("/team check 雪队",MEMBER+1))
        await self.send("/ban use AAAA",MEMBER+1)
        self.assertIn("还没有保存",await self.send("/team check",MEMBER+1))
        self.assertIn("还没有",await self.send("/team check 雪队",MEMBER+1))
        listing=await self.send("/team check")
        self.assertIn("雪队　缺 1/7",listing)
        self.assertIn("自选　缺 2/2",listing)
        self.assertIn("自选外援",await self.send("/team check 自选"))
        text=await self.send("/team check 雪队")
        for word in ("DMGR","野鬃","薇薇安娜","4","原队"):
            self.assertIn(word,text)
        self.assertIn("野鬃",await self.send("/team show 雪队"))
        await self.send("/ban use MATK")
        self.assertIn("全员可买",await self.send("/team check"))
        self.assertIn("可买范围",await self.send("/team check 雪队"))
        self.assertIn("超过5本",await self.send("/team check 雪队 5本"))
        for invalid in ("0","7","1 2","六个"):
            self.assertIn("指定队伍",await self.send("/team check 雪队 "+invalid))
        self.assertIn("MATK",await self.send("/ban current"))
        self.assertFalse(self.asked)
        with closing(self.memory._connect()) as db:
            self.assertEqual(db.execute("select count(*) from answer_tasks").fetchone()[0],0)
        await self.send("/ban use DMGR")
        await self.send("/ask -队 雪队 -局 已经拿到的这队怎么样？")
        self.assertIn("野鬃",self.asked[-1][0])
        self.assertNotIn("薇薇安娜",self.asked[-1][0])
