"""Only players' actual question ancestry supplies inherited skill choices."""
import unittest
from stronghold.operator_aliases import OperatorAliases
from stronghold.skill_selection import player_skill_choices


class FollowupSkillsTest(unittest.TestCase):
    def setUp(self):
        self.aliases = OperatorAliases(('荒芜拉普兰德','贝洛内','克莱门莎','浊心斯卡蒂','魔王'))

    def resolve(self, question, *parents):
        return player_skill_choices(question, self.aliases, previous_questions=parents)

    def test_anonymous_update_and_later_non_skill_question(self):
        chain=('荒芜拉普兰德用S2打90秒','其余不变，改成S3')
        self.assertEqual(self.resolve('其他不变，法抗改成65', *chain), {'荒芜拉普兰德':(3,)})
        self.assertEqual(self.resolve('那换成S1呢', *chain, '其他不变，法抗改成65'), {'荒芜拉普兰德':(1,)})

    def test_multiple_operators_retain_individual_skills(self):
        chain=('荒芜拉普兰德用S2，贝洛内用S1','贝洛内换成S3')
        self.assertEqual(self.resolve('其他不变，法抗改成65', *chain), {'荒芜拉普兰德':(2,), '贝洛内':(3,)})
        self.assertEqual(self.resolve('那换成S2呢', *chain, '其他不变，法抗改成65'), {'荒芜拉普兰德':(2,), '贝洛内':(2,)})

    def test_anonymous_change_is_not_guessed_when_two_subjects_are_ambiguous(self):
        self.assertEqual(self.resolve('那换成S3呢','荒芜拉普兰德用S2和贝洛内用S1'),
                         {'荒芜拉普兰德':(2,), '贝洛内':(1,)})

    def test_replaced_operator_does_not_inherit_another_operators_skill(self):
        self.assertEqual(self.resolve('换成贝洛内','荒芜拉普兰德用S2打90秒'), {})
        self.assertEqual(self.resolve('那换贝洛内','荒芜拉普兰德用S2打90秒'), {})
        self.assertEqual(self.resolve('再改成S3','荒芜拉普兰德用S2打90秒','换成贝洛内'), {'贝洛内':(3,)})
        self.assertEqual(self.resolve('法抗65','荒芜拉普兰德用S2，贝洛内用S1','把贝洛内换成克莱门莎'),
                         {'荒芜拉普兰德':(2,)})
        self.assertEqual(self.resolve('法抗65','荒芜拉普兰德用S2，贝洛内用S1','把贝洛内换成克莱门莎 S3'),
                         {'荒芜拉普兰德':(2,), '克莱门莎':(3,)})

    def test_old_interface_and_mutually_exclusive_ancestry(self):
        self.assertEqual(player_skill_choices('换成S3',self.aliases,previous_question='贝洛内用S1'), {'贝洛内':(3,)})
        with self.assertRaises(ValueError):
            player_skill_choices('换成S3',self.aliases,previous_question='贝洛内用S1',previous_questions=('贝洛内用S1',))

    def test_explicit_default_clears_a_previous_skill_not_equipment(self):
        history=('贝洛内S2', '改为500层')
        self.assertEqual(self.resolve('其它不变，改用S3',*history),{'贝洛内':(3,)})
        self.assertEqual(self.resolve('别的都不变，改用S1',*history),{'贝洛内':(1,)})
        for change in ('这次按默认','技能改回默认','其他条件不变，改成默认技能'):
            self.assertEqual(self.resolve(change,*history),{})
            self.assertEqual(self.resolve('其余不变，30法抗',*history,change),{})
        self.assertEqual(self.resolve('用默认装备',*history),{'贝洛内':(2,)})
        both=('荒芜拉普兰德S3，贝洛内S2',)
        self.assertEqual(self.resolve('贝洛内改回默认技能',*both),{'荒芜拉普兰德':(3,)})
        self.assertEqual(self.resolve('都用默认',*both),{})

if __name__=='__main__':unittest.main()
