import unittest

from stronghold.module_evidence import ModuleEvidence
from tests.test_skill_schedule import record


def sample(code, title, default):
    r=record()
    r["_partial_verified"]=True
    panel=r["plans"][0]["points"][0]["fights"][0]["panels_first_seed"]["逻各斯"]
    panel["module"]=key="module_"+code
    panel["module_info"]=dict(id=key,name=title,type=code,default=default)
    return r


class ModuleTests(unittest.TestCase):
    def test_actual_module_type_and_title(self):
        info=ModuleEvidence({"逻各斯"})
        info.observe(sample("CCR-Y","《语义范式百科》",True))
        info.observe(sample("CCR-D","来自河谷的笔盒",False))
        self.assertIn("CCR-Δ《来自河谷的笔盒》",info.summary())
        for text in ("默认Δ模组会给额外技力。","换成Y模组《来自河谷的笔盒》后。","领袖靶带默认Δ模组。"):
            self.assertTrue(info.conflict(text),text)
        for text in ("默认使用Y模组。","换成Δ模组《来自河谷的笔盒》。","换成Y模组《语义范式百科》后。"):
            self.assertFalse(info.conflict(text),text)

    def test_ignored_mismatched_or_ambiguous_loadouts(self):
        info=ModuleEvidence({"逻各斯","甲"})
        info.observe(sample("CCR-Y","《语义范式百科》",True))
        self.assertFalse(info.conflict("默认Δ模组。"))
        self.assertTrue(info.conflict("逻各斯带默认Δ模组。"))
        wrong=sample("CCR-D","来自河谷的笔盒",False)
        wrong["plans"][0]["points"][0]["fights"][0]["panels_first_seed"]["逻各斯"]["module"]="wrong"
        info.observe(wrong)
        self.assertNotIn("笔盒",info.summary())
