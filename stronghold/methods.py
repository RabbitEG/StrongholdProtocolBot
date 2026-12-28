"""Reviewed calculation methods. Only this source registry is visible to the agent."""

from dataclasses import dataclass
import re

from .battle_engine import BATTLE_NAME, ENGINE_COMMIT, ENGINE_PATCH, PYTHON_NAME
from .regulation_rules import RULE_REVISION

# Require an explicit recheck if the simulator pin, the overlay or the dataset changes.
PATCH = "1.0.1"
SEQUENCE = "Ⅰ"
REVISION = "regulation-1.0.1-r10"
COMMIT = "8c3c6696019b86a3c2340ff0382a557762913ea2"


@dataclass(frozen=True)
class Method:
    key: str
    tool: str
    terms: tuple[str, ...]
    example: str
    guide: str
    check: str
    inputs: str = ""

    def card(self):
        return {"id": self.key, "tool": self.tool, "做法": self.guide, "验收": self.check,
                **({"inputs示例": self.inputs} if self.inputs else {})}


METHODS = (
    Method("layer_deadline", "plan_layer_deadline", ("最迟哪轮", "晚一轮", "最后几轮", "每战至少", "开战前", "每轮叠", "最晚第", "投资人跨档", "再触发几轮"),
           "现在开始追，到领袖开战能叠几层？晚一轮还够吗？",
           "当前休整的固定层填 layers。上阵和换下按每个换人时点比较，常驻始终计入，开技次数未知可省略 count。"
           "获得特质可指定投资人层数 investor，递增特质用 prior_triggers 填已触发次数。"
           "goal 给截止轮开战目标，或给装备 gear 与 advanced 比单次同攻击力附伤，或给另一盟约现值、战后新增和寒冷伤害占比。",
           "先看不换是否达标，再比最晚可行时点与晚一轮。当前轮进入休整和截止当战均不入账。次数未知只算上界。"),
    Method("round_progress", "run_round_progress", ("追层", "战后几层", "临时层", "转固定", "打完几层", "下轮几层", "守住还能"),
           "第3轮追层，换谁能把临时层转固定还不漏怪？",
           "比较同一路的几种上阵方案。bond 给要追的盟约，layers 给点准备前固定层数，target 给下轮目标总层数。"
           "plans 各给 label 和 units，固定种子与地图。默认 max_leaks 为零，不含队友联防。",
           "按样本一起看漏怪和下次休整固定总量，不把临时层全算进去。出局无下轮，未激活另说。"),
    Method("board_transfer", "plan_board_transfer", ("换图", "换到图", "腾格", "留空", "腾出", "沿用站位", "最近的摆法"),
           "换到图05，给我留空C4，尽量照旧摆。最近的摆法哪种第五轮漏得少？",
           "原棋盘码带入 -队 时省略 code，target 给目标图号，同图腾格就用原图号。reserve 给留空格列表。"
           "只问怎么摆省略轮数，给 round_no 试打全部并列最近摆法，最多16种。",
           "先比换格人数，再比横纵偏移总格数。best 是从1开始的编号。试打只比并列摆法的本路漏怪，留空位不放新人。"),
    Method("lane_boards", "compare_lane_boards", ("哪盘", "哪一盘", "哪套最稳", "哪张盘", "哪套盘", "存几张", "存几套", "看怪选", "几套盘", "备几张", "各盘", "几张盘", "三张棋盘"),
           "三张棋盘守同一路，飞行、隐匿、复苏哪盘最稳？看怪选盘要存几张？",
           "两到四张同图棋盘，带入时省略 boards。用 kinds、wave_count 或 wave_seeds 选来敌，turn_one 允许每盘转一人，max_leaks 给每场上限。",
           "original 照抄，best 提前选一张。cover 是达标最少要备的棋盘，use 按来敌顺序给编号，missed 是没有解的波次种子。"),
    Method("board_contrast", "compare_defense_boards", ("只抄", "两张棋盘", "哪项少漏", "借哪项", "哪步少漏", "照搬", "分开试"),
           "两张棋盘是同一队，换装和转向只抄哪项少漏？",
           "同图同成员两盘，按站位、朝向、装备、层数、精锐、技能、名单顺序分组替换，最多四类。带入两张棋盘时省略 a 和 b，只给轮数和种子。"
           "max_leaks 是每个种子的本路漏怪上限，省略按逐场不多于乙盘。",
           "逐种子比较原盘、各单改与组合。best 是总漏最少，minimum 是达标所需改动类别最少。层数和装备要说明取得条件。"),
    Method("lane_summons", "plan_lane_summons", ("手摆", "手动摆", "召唤物", "打字机", "狼群", "防护单元", "支援装置", "机动盾", "铁钳号", "流形", "战术点", "海嗣放", "夜灯", "蓄水炮", "造型仪", "重构体", "装置放", "装置怎么摆"),
           "第5轮鸿雪的打字机放哪格、朝哪能少漏？留在手里呢？",
           "owner 给召唤者本名。带入棋盘时省略 code、units、stage、layers。只比较原盘和手动放置，给完整摆法用 plans，给候选格用 spots。",
           "按最差一场、总漏和零漏场次比较。先给每个格子和方向，再看多放一个值不值。原盘保留引擎自动召唤。"),
    Method("lane_waves", "plan_lane_waves", ("几种来敌", "不同来敌", "几种怪", "几波", "换怪", "通用站位", "最怕哪波", "看怪", "共用站位", "提前挪", "提前只挪", "不同波次",
           "波都能守", "几波都", "哪格最稳", "每波", "几种来怪", "看清来敌"),
           "第5轮飞行、隐匿和复苏，提前只挪一人，哪一格三波都能守？",
           "同图同轮原盘，用 kinds 指定特训敌种、wave_seeds 指定开局种子或 wave_count 自动取几波。带入棋盘不填 code、units、stage、layers。"
           "move 限可挪的一人，空列表只看原位。trials 是每波的战斗次数。",
           "先看各波共用的 best，再看按波单独调整的收益。先压低最差一场，再比总漏。只看实际出怪样例，不当作出现概率。"),
    Method("lane_purchase", "plan_lane_purchase", ("买谁守", "补一个人", "买一个", "上一个", "不买", "留几块", "留钱", "这排", "买谁上场"),
           "第5轮还空一人，这排买谁上哪格能少漏？还想留三块。",
           "offers 是普通店里已经看到的新人。给原盘、预算 budget、留钱 reserve、轮数，可限空格 cells 和 directions，默认只朝右。"
           "已带棋盘只用原盘。max_leaks 给每场漏怪上限。",
           "比较不买、留够钱时达标最便宜的 minimum、留够钱总漏最少的 best 和放宽留钱的结果。普通余钱不跨轮。"),
    Method("lane_gear", "plan_lane_gear", ("分装", "分给谁", "分着穿", "集中给", "给谁穿", "留一件", "只穿", "两件都给", "闲置装备", "先穿一件", "看怪再穿", "看清来敌再穿", "通用分装", "提前穿"),
           "第五轮手里有短刀和怀表，分给谁漏得最少？只穿一件够吗？",
           "loose 列已经拿到的一两件闲置常驻装备。可用 wearers 限人、max_leaks 限每场漏怪数。带入棋盘省略 units、stage、layers、code。多种来敌用 kinds、wave_seeds 或 wave_count。",
           "minimum 看每场达标的最少用量。单波 best 看总漏最少，多波先比最差场。one_early 先穿一件，再按波补穿。给出选中的棋盘码。"),
    Method("facing_defense", "run_facing_defense", ("不挪", "不动格", "转身", "转向", "朝向", "转一人", "转两人", "朝哪"),
           "格子不动，最多转两人，谁朝哪能不漏怪？",
           "units 按原盘列行列和朝向，turn 只列允许转的人，省略可转全队，max_turns 给一或二。max_leaks 是每场最多可漏，默认零。"
           "同图同波次，说明波次和战斗种子。",
           "按 minimum 看每场都达标最少要改几人，best 为平均最少。两者可能不同。只算本路，自动排的格子要说明。"),
    Method("lane_defense", "run_lane_defense", ("挪一人", "换位", "移到哪", "站哪", "倒地", "再部署", "等费", "回场",
           "换装前后", "同一路", "漏的是", "漏了谁", "漏的谁", "漏哪", "冲线", "差几刀", "出门还剩", "漏怪复盘"),
           "这一路只能挪一个人，谁站哪能少漏怪？",
           "单路比较两份棋盘码时分别用 board_from 选 a、b，按原装及准备前层数。换装写完整 items。"
           "按当前站位和种子试打。move 列允许移动的人选，最多一人移动。无队友也可算普通轮本路。"
           "关心倒地时查 first_game 的离场时间、冷却结束、实际等费、回场和战斗结束时刻。"
           "想知道漏了谁或差多少用 review_leaks=true，逐场分冲线和超时，原位首个有漏怪的种子有明细。"
           "last 只记我方实扣，equivalent 是照最后一段实扣还缺几段，不能推断出手次数或必能补刀。",
           "保持其他人位置和朝向，比较原位、较优空格和各种子的漏数。别用本路漏怪代替联防扣血。"),
    Method("hidden_swaps", "plan_hidden_swaps", ("换人凑层", "捞回", "替补凑", "层数够不够", "隐藏门槛", "换谁进隐藏"),
           "领袖前手牌换人凑层，能把没激活的老层数捞回来吗？",
           "第14轮点准备前，boards、hands、layers 按座次列出。keep 保护原队，candidates 限制可上替补。"
           "other_layers 只填未列队友已确认的有效层数。不知道时给还需要队友贡献多少。",
           "用准备结束时激活的层数，比较原盘和全队只换一人。达标还须打赢且结算至少两血。"),
    Method("coop_assault", "run_coop_assault", ("领袖战已知配对", "领袖战配对未揭晓", "谁落单", "重抽配对", "合战", "两轮都过", "连打隐藏", "打穿隐藏", "两场各", "进隐藏", "开隐藏", "共享生命", "共享血量"),
           "三个人打矩兽，两场各扣几血，能进隐藏吗？",
           "联合终极领袖轮。每套 plans 按实际队友列全 a 到 d，pairs 按已知左右侧填写。遍历未知配对用 all_pairings=true 加一位领袖，省略 pairs。按人给准备结束前的固定层数和装备，各方案的手牌写入该方案的 hands。"
           "第14轮给领袖名与各自生命或合计生命。第15轮只填合计，未指定目标分算六种。同盘连续两轮用第14轮加 continue_to，给隐秘核心名或全部，首轮固定一组配对。",
           "配对遍历按 pair_review 的方案和分组比较，勿当成官服胜率。核对领袖余血、战斗扣血、加时和结算生命。第14轮赢且开战激活层数与结算生命都够才进隐藏。"),
    Method("defense", "run_normal_defense", ("联防", "守完", "守一路", "守两路", "漏怪", "漏几只", "完美连胜"),
           "这轮队友守住了，联防能帮我保住最后五血吗？",
           "终极模拟普通轮。round_no、plans 必填，按座次 a、b、c、d 列出二至四路干员列表。用 stage 和 wave_seed 固定地图和波次。"
           "明确精锐、技能、朝向、各人 items 和各队 layers，未给位置时报告自动坐标。两套单人备选阵容不要凑成一组双人棋盘。第13轮可用 continue_to 指定第14轮领袖，原盘带余血和层数接着打，仅存活的队伍参战。",
           "核对各路漏怪、联防人选、剩下几只、按来源扣血和完美记录。仅给定棋盘，不推断购买、其他装备或下一局必然结果。"),
    Method("pair_lineups", "plan_pair_lineups", ("最后一张", "两边都要", "两队都要", "抢同", "让给谁", "分开拿", "错开补", "两队补"),
           "两边都要六加三，最后一张让给谁才能都开约？",
           "已知完整 Ban。a 和 b 分别写 owned、slots、targets，可限本数、备选名单和买牌预算。"
           "scarce 只列玩家说仅一份或约定不能同时买的人。保留现有人，不转职、不代买。",
           "分别比较甲拿、乙拿、都不拿的联合最优。只看目标和买价，不代表能刷到，已有不占最后一份。"),
    Method("roster_coverage", "plan_roster_coverage", ("备队", "练哪队", "练哪支", "替补", "一起出池", "一起被禁", "互补", "防禁", "多练", "保档"),
           "只练一名替补，谁能多救几局还不掉原来的核心档？",
           "开局前选队。rosters 逐队列人，max_teams 上限三队，anchor 是从 1 开始的必留队序号。单队替补填 backup_slots 一或二，"
           "可限 candidates 和 keep。只换一位无法购买的队员，保核心档。",
           "比较至少一队全员留池的并集或单人替补后的净增加。名单长度要说明，不能把调配池资格当成实际出货。"),
    Method("lineup", "plan_lineup", ("补位", "补谁", "空位", "空格", "还差谁", "凑齐", "主约", "副约", "六加三", "替代人选",
                                    "先买谁", "转阵", "换下", "换几人", "保留谁"),
           "只剩两个空位，想开六谢三卡还差谁？",
           "owned 填当前队伍，slots 是剩余空位。已指定本局时自动带入。targets 填盟约人数，省略找所有核心六加三。"
           "落选者放 exclude 重算。商店选一填 offers，转阵时 keep 填不能换下的队员。last_card_choices 给出最优方案中最后一张的全部选择。",
           "列实际组合、最低补员和必要人选，说明调和或转职如何凑足。保留手中已有的出池干员。以留池和本数核资格，不保证出货。"),
    Method("beacon_gift", "plan_beacon_gift", ("信标", "送给谁", "谁能收到", "送到谁", "收件人"),
           "信标给精锐锏，哪位队友会收？想让乙收，装备前换谁？",
           "carrier 填原干员，elite 填是否精锐。mates 按甲乙丙依次列所有在场队友，board 是上阵，hand 是手牌。"
           "指定收件人用 want。固定某队用 fixed，保人用 keep。只算常驻原生盟约。",
           "按 teams 看各项和同分概率，adjust 比装备前调一人的机会。发放时淘汰重选属社区假设。自己的两选一另算。"),
    Method("reward_buys", "plan_reward_buys", ("晋升三选一", "晋升奖励", "已亮", "三选一", "先买", "先领", "先拿", "手牌空", "手牌只空", "奖励和商店", "商店和奖励", "拿齐", "都拿", "留一格"),
           "奖励和商店都有锏，手牌只空一格，怎么买齐锏和魔王？",
           "reward 是眼前晋升三选一，shop 按格给已亮人选。held 中对子要写两次，targets 是还要的每一张，promote 是想升精的人。free_slots 是当前手牌空格，keep_slots 是最后要留的格数。",
           "按 best.steps 给收牌顺序。first 比首步，picks 比选谁。新晋升先点稍后，休整结束会过期。不要猜未翻开的奖励。"),
    Method("reward_chain", "plan_reward_chain", ("奖励三选一", "晋升三选一", "升精奖励", "晋升奖励", "对子", "连合", "先升本", "第三张"),
           "第三张到了，先升本再合，还是先看三选一能不能接着合？",
           "已知整局。level 填当前本数，buy 是店中买了即升精的一张，或用 offer 填已翻开的三选一。pairs 列其他差一张升精的人。"
           "targets 任一张就行，budget 是现钱，upgrade_price 用面板价，未知且要比升本填 compare_upgrade=true。有额外占用用 others，若已含本人则只填 taken。",
           "按 options 比较升本时机和此次连锁的 probability，区分首排与整条连锁。priority 只在下一排没有目标时用。"),
    Method("cash_items", "plan_cash_items", ("储蓄罐", "存钱罐", "砸罐", "开罐", "定期存折", "精打细算玩偶", "见钱眼开玩偶", "盟约之币"),
           "这轮还差三块，先开驮兽储蓄罐还是兑定期存折？",
           "只比较开罐收益时单传 payout_only=true。实际付款填 round_no，budget 是余额，spend 是本轮还需支付的总额。passbooks 按当前面值。下轮要付多少给 next_spend。"
           "第二只普通罐已确定可拿才写 second_price，免费是0，别把价格又算进 spend。",
           "纯收益用 at_least 比门槛。付款按 best 的开罐结果分段给下一步。普通余钱清零，玩偶不补本轮。只判资金，默认有可安全用道具的空装备位。"),
    Method("round_rewards", "lookup_round_rewards", ("机变", "奖励怪", "悬赏", "机密商店", "每轮收入", "基础收入", "第几轮给"),
           "第三轮六个悬赏怎么分？十一轮能领装备吗？",
           "只查几轮给 rounds。想看名单给 details。bounties 填选中轮次和敌人或面额，outcomes 按战斗顺序填击倒者。",
           "分开说卡面种数、实见种数、一屏六项和自己选的一项。只将本人确定的击倒计入下一轮，不推定权重。"),
    Method("round_budget", "plan_round_budget", ("先付", "再交", "只结转", "跨轮留钱", "逐轮预算", "下轮要付", "领完再", "免费手刷"),
           "两次免费手刷能带到下轮吗？下轮要付九块还得刷两次。",
           "budget 已含当前收入，initial_free 写现有免费次数。steps 逐轮给 income 覆盖值、额外 extra、首付 due、后领 late、另外消费 spend、必刷 rolls、保留 reserve。",
           "分别查 spend_now 与 extra_rolls。不要合计两项。奖励分支只认揭晓前相同的动作。"),
    Method("collection", "plan_collection", ("尽快拿到", "最快拿齐", "尽快拿齐", "尽快集齐", "逐轮凑齐", "碰对子", "补战力"),
           "尽快拿齐多人，哪几轮补战力和碰对子？",
           "全员留池后给 targets 和 upgrades。对比快升和补战力，fighters 从首轮逐轮填过渡预算。bounties 按选择和本人击倒分情景。",
           "按轮比较累计集齐率。先扣过渡与碰精开销，赏金下一轮入账。碰精按当时本数高一阶三选一免费补缺。"),
    Method("round_hunt", "plan_round_hunt", ("两轮追", "跨轮补位", "下轮买齐", "轮结束前买齐", "几刷收手", "没货", "一直没出", "跨轮买", "刷不到就", "下轮结束前买到", "轮前买下", "先买人", "买完还得", "最多能另花", "最多还能先花", "最多能占", "还能再拿几张", "按平均得分", "按期望分", "选谁成组", "领奖后补位", "碰精后选谁", "晋升三选一是", "碰精还是", "碰精赌", "闲牌什么时候卖", "两张闲牌", "哪张该先留着", "先卖谁", "只许卖一张", "见到人钱不够才卖", "现在就卖", "升本再碰", "先碰完再升", "轮内买到"),
           "两轮追一张，第几刷收手，升本前后机会差多少？",
           "单张给完整对局和 operator，或题设 row_chance 和 buy_price。多人 routes 组内都要，组间任选。也可用 owned、targets 补位。steps 写必付与保留，caps 限手刷。单张要提前买下填 buy_by，deadline 保留后续核账期限。只缺一人时用 occupancy_limit 反推同池占用上限。两组各有分值用 route_scores 比期望分。晋升三选一已亮，传 promotion 比先领谁再补位。还在考虑买一张碰精或直接找，传 merge_now。固定本数追人时比较一张闲牌何时卖，传 spare 和卖前总占用 taken，不预加卖价。两张闲牌先卖谁用 spares，最多卖几张用 max_sales。锁店前是否买走一张杂牌用 clear_offer，传原排和可用手牌格。两张比先后用 clear_offers，传各自买卖价和共用空位。比较优先早成组或优先最终成组，用 compare_timing 填较早轮次。几轮共用付费刷上限用 paid_limit，免刷仍占 caps。反推达标最少要允许付费刷几次用 paid_confidence。下轮现金或免刷二选一、可等本轮买完再选，用 choose_next。另比先升本再碰时加 compare_upgrade 和当前升本面板价。",
           "first 比首步。单张看 miss_route，组合看 dry_route 及 next_row。锁店只补已售和空位，说明购买上限与获得时效果。"),
    Method("level_route", "plan_level_route", ("升本", "上六本", "上五本", "冲六本", "到六本", "留几块", "哪轮升", "还能刷几", "第几轮能"),
           "第9轮开店想上六本还得买人，今天还能刷几次？",
           "给当前轮次、本数、现钱，deadline 填目标轮，开店前必须升好填 by_opening。已知升一级面板价填 upgrade_price。"
           "各轮必付和额外收入放 commitments。默认普通经济，利滚利必须全程有效。",
           "按 spend_now 报本轮额外可花，keep 是过轮至少留钱。最快到本看 earliest、rush_spend_now 和 rush。"
           "升本不重抽已有商店，买牌保证仅指资金。"),
    Method("shop_freeze", "plan_shop_freeze", ("锁店", "锁牌", "锁住", "锁到", "冻结", "留五", "利息", "利滚利", "追精锐", "下轮买齐"),
           "差两张追精锐，店里有一张，买下再刷还是留五块锁到下轮？",
           "固定本数和整局。round_no、budget 是当前回合和余额，need 是还缺几张，shown 是本排能买的目标张数。"
           "empty_slots 填已空干员格，taken 填全队已占的普通份数，别扣展示牌。economy 默认普通，利滚利仅在对应指令生效时用。",
           "best 以两轮买齐为先，rush 优先当轮。对比 options 和 save_five，说明不锁时整排刷新、锁店只补空格。"),
    Method("joint_shops", "plan_joint_shops", ("谁先刷", "谁先买", "都拿到", "都买到", "让给", "让牌", "两个人", "两人共池", "互相卡", "卖给池子", "见牌再卖",
           "共用刷新", "换人刷", "提前分好排数", "让队友先刷", "等队友", "两边都亮", "我店里", "都看到了"),
           "两人都要同一张，我有替补，谁先刷更容易两人都买到？",
           "a、b 各填 level、budget 和 alternatives，按同排时的个人优先级列出。比较已亮牌或等队友刷时给各自 offers，没有传空列表，不与卖牌同算。知道几份剩余直接填 remaining，同名不再报占用。taken 填目前全队已占的总份数。可给 a、b 各一张愿卖的 spare，含 name、elite 和可选面板卖价 sell_price。one_away 填各自还差一张升精的目标。两人合计限刷给 shared_refreshes，含免刷，已刷空给 missed，预算和免刷都填开刷前的值。",
           "报 first.a 和 first.b 的 both_buy、两者相差 gap_pp 个百分点。有 offers 先比较本排付款与等待，看 pick 和 by_purchase 的 wait_rows。给了 spare 时与都不卖、先卖和换手再卖比，按步骤说明谁卖哪张、等见到谁再卖。"),
    Method("shop_finish", "plan_shop_finish", ("买齐一组", "两格", "两张补", "先买谁", "刷掉", "跳过", "两张都", "先拿谁", "成型率", "先刷", "先升再刷", "刷完再升"),
           "六本剩十块，补两格开约，这排先拿谁还是刷掉？",
           "同一人本轮买齐。给 upgrade_price 比较先刷还是先升，省略固定本数。routes 列还缺的不同名组合，任选一组，或用 owned、slots、targets 枚举。offers 列已展示的相关牌。"
           "budget 包含 reserve，taken 是已占总份数，场上默认初始一份、合成精锐三份。只买补位牌，不卖、不升精锐、不转职。",
           "有升本时 options 只固定第一步，fixed 指立即升至某本后不再升级。固定本数时 one_less 多留一块，one_more 多花一块。"),
    Method("shop_budget", "plan_shop_budget", ("预算", "留多少", "任一", "任意", "买得起", "几成", "八成", "够不够", "刷到几块", "首选", "收替补", "只追几排", "接受替补", "最少接受", "最少还要收", "最少加谁"),
           "最后一格四选一，剩十块够不够八成？",
           "已知整局和固定本数。alternatives 可用 plan_lineup 的 last_card_choices。budget 含买价，从下一排算，"
           "taken 按人填本人与队友共占几份，free_refreshes 填免费整排。比较库存时保留其他条件。"
           "手刷总上限用 max_refreshes，免刷也占次数。先追首选时 alternatives 包含首选，preferred 只列首选，offers 列本排相关牌。",
           "普通预算看 current.buy_probability 和 threshold。问何时收替补看 priority 的推荐、继续多追一排和空手风险。问最少收谁用 minimum_backups=true，看 shortlist 的并列名单和少一位时的上限。"),
    Method("equipment_shop", "lookup_ban_pool", ("刷装备", "刷到装备", "找装备", "装备出现", "装备概率"),
           "四本刷装备，找到精准狙击镜平均几刷，多少刷有九成把握？",
           "query.equipment_shop 填 target、level、rows，已连续未出填 missed_rows。", "分清每刷与累计，标明权重是假设。"),
    Method("item_draw", "lookup_ban_pool", ("电话", "通讯机", "人事部记录", "人事录", "寻呼", "紧急调度券", "信标", "拟态物质"),
           "人事部记录刷一页和简易通讯机直接给，哪种更容易拿到目标？",
           "用 query.item_draw 指定 item、carrier、target、level，逐个比较，奇迹百层设 miracle_100。",
           "保底、单次命中和留池分开。金电话可否同名列为假设。"),
    Method("pool", "lookup_ban_pool", ("ban", "禁用", "留池", "常驻池", "还剩谁"),
           "禁掉两个盟约后四本和五本还剩谁？",
           "按模式和已知禁用枚举。多阶名单用 tiers 和 banned_covenants，复杂事件另用 query。", "列各阶剩余名单或条件分子分母，不能推出商店命中率。"),
    Method("shop", "calculate_shop_odds", ("几刷", "刷几", "d几", "商店", "没中", "复奏", "刷新", "没出", "下一排", "抓到", "见到"),
           "四本连续没出，下一排见到目标的概率？",
           "传 operator、level、banned_covenants，目标已拿走份数填 taken_copies，过去未中填 missed_rows，未来排数填 rows。",
           "分开报告普通格和晋升概率。已拿牌只算普通格，按禁用状态加权，其他卡默认满库存。"),
    Method("refresh_income", "plan_refresh_income", ("期望经济", "每轮经济", "基础收入", "免费刷", "连免", "奥斯塔", "每回合收入"),
           "后六轮铃兰对着奥斯塔，每轮刷五次能省多少？奇迹叠起来呢？",
           "start、end 是起止轮。每组给 label 和 rolls 手刷上限或刷完，reserve 是要留的钱。aosta 给每轮铃兰能触发的张数，"
           "prior 是之前累计触发次数。奇迹、投资人已开才填各自层数，缺条件给假设分支。",
           "按实际用掉的免费次数算节省，没用完留到下一轮。现金和节省分开列。手刷达标率看 reach。"),
    Method("plan_sale", "plan_sale", ("卖谁", "卖哪个", "能卖", "至少卖", "买得起", "腾格", "留五", "不掉档", "换上"),
           "只剩一块，卖谁能换上店里这张锏，还能留五块、开六谢三卡？",
           "owned 场上，hand 可参与的手牌，other_hand 其余占格数。offer 给眼前新牌，budget 是现钱，reserve 是买后要留的钱。"
           "elite 列精锐，keep 不准卖，fixed 不准下场，targets 是最终在场人数下限。宴和海沫可卖要给当前售价。",
           "按 best.steps 执行，核对每步钱和占格。保护精锐看 protect_elite。不留钱看 without_reserve。额外下轮钱不能提前用。"),
    Method("sale", "calculate_shop_odds", ("精锐卖", "卖掉", "单卖", "回池", "保底格", "买卖", "库存", "后卖"),
           "同阶保底格，凑精锐后卖还是拿一张就卖？",
           "指定阶的保底格传 tier_draws，未给种数省略 tier_size。读取 stock 和 sale.layers。",
           "按固定局内池逐抽更新持牌再加权。空 layers 须补核特质，普通格不能照搬。"),
    Method("skill_axis", BATTLE_NAME, ("技能轴", "对轴", "技能时间", "技能覆盖", "技能重叠", "错开", "空窗"),
           "两个辅助的技能轴能覆盖主力多久，会重叠吗？",
           "顶层 skill_axis=[主力slot,辅助slot,...]，matrix.elite_slots 可交叉精锐档位，站位方向用 plans 并列。",
           "区分首轮、全窗、多人重复覆盖、实际鼓舞和未开技。按主力实际技能时间求并集占比。"),
    Method("timing", "compare_skill_timing", ("对轴", "覆盖多久", "弹药窗", "鼓舞", "红蒂"),
           "不同弹药时长下哪种鼓舞覆盖更长？",
           "仅克莱门莎S3配红蒂S2/S3或魔王S2，改变 ammo_duration_s 并固定轮次。", "列每轮覆盖秒数与面板增益，不能当作全场伤害。"),
    Method("stack", "calculate_skill_stacks", ("开几次", "开技", "叠满", "教官", "叠层损失", "下掉"),
           "换教官后开几次技能能叠满？", "同一受益者按 cases 改品质、转职或授予来源。",
           "分列各条特质的触发次数、上限与末次，休整期单算。"),
    Method("threshold", "compare_secondary_conversion", ("转职", "转谢", "转维", "挂冷", "不融冰", "寒冷覆盖"),
           "转职需要多高寒冷覆盖才能持平？", "核对装备档位、激活与免疫，cold_damage_share 按基线伤害加权。",
           "区分挂冷概率与有效伤害占比，整场收益另做战斗实测。"),
    Method("sweep", BATTLE_NAME, ("反超", "交点", "追平", "超过", "等伤", "差不多", "扫描", "曲线"),
           "不同主盟约层数下，副盟约多少层反超？", "固定条件用 matrix.layers 展开，变化轴用 sweep。同时重算双方。",
           "按目标和固定层数分别查差值变号，汇报命中区间或测试边界。"),
    Method("hit_limit", BATTLE_NAME, ("限伤", "单段上限", "单次上限", "伤害上限"),
           "打领袖时一刀会触发限伤吗？", "区分单段和多段，按领袖状态核对 hit_cap_cancellations。"
           "需要时用同面板固定靶分开测 target.hit_limit 开关。",
           "取消次数为全场多种子合计，不能直接归给某人。单段数值还要核对面板、倍率和防抗。"),
    Method("hammer_rewards", "plan_hammer_rewards", ("领锤", "送锤", "锤", "补领", "金锤", "合走", "维多利亚奖励"),
           "维多利亚24层，有普通慕斯，准备后加速锤会被合走吗？",
           "layers 填现有固定层，paid 是此前已领几档。gain 填休整中实得，end_gain 仅填点准备时除慕斯外的实得。"
           "将场上普通或精锐慕斯单填 mousse，worn 和 reserve 列己方各款锤的实际品质。",
           "分别看立即发放和延迟合成，补发与普通新增分开。标清社区引擎假设和电流锤占用，不把凑齐当成已经穿上。"),
    Method("gear_recovery", "plan_gear_recovery", ("对调", "互换", "交换装备", "装备换人", "装备区满", "取回装备", "转给", "卸下", "不用卖", "不卖人", "拟态先给", "补穿顺序"),
           "锏和角峰都有对子，我不想卖人，拟态先给谁能把装备对调？",
           "wearers 按人给 equipped 和换完的整套 want。另有同名手牌才填 hand，副本空装填 []。shown 是最后一张已经亮出。mimics 报份数，occupied 不含拟态和 reserve。",
           "看 best.steps 的拟态、购买、暂存和补穿顺序。升精奖励先点稍后。不能直接脱装，不能把假设先腾格当成可直接做。"),
    Method("pair_promotion", "plan_pair_promotion", ("投影", "对子", "第三张", "拟态", "三合一", "手牌满", "晋升奖励"),
           "锏有对子，手牌满了，买第三张还是用拟态或投影？",
           "只适用于同名初始场上和手里各一张。board、hand 列两张现装，devices 列可比较的用具，已挂投影填到现装。"
           "只有商店已见第三张才填 shown。手满填 hand_full。仅明确允许销毁某件时才填 replace_board 或 replace_hand。",
           "先看哪条能保装立即在场精锐。三合一会退装，要补穿。直接升一张不发合并奖励，手牌里的精锐不会自己上场。"),
    Method("smith_upgrades", "plan_smith_upgrades", ("白铁", "升金", "升装", "返还装备", "装备区", "暂存"),
           "白铁戴着球，镜子和怀表要几轮能借给主力？",
           "equipped 是白铁穿的，reserve 按优先顺序填闲置，occupied 是其他占格。pending 只算本次准备结束时确定或假设发的基础件。"
           "round_no 为常规当前轮次，preps 可指定还能进入几次休整。",
           "点准备时还没升金。进入下轮先自动合，白铁在场才升装。说明每轮新穿、退回、留身和需处理的暂存。"),
    Method("coupon", "plan_coupon", ("一次性促销券", "促销券", "几本开", "开券", "金券", "六选二", "6选2"),
           "四本差狙击镜或可靠怀表，普通促销券现在开还是升到六本开？",
           "levels 列要比较的本数。grade 普通、金或对比。targets 每组一两件，满足任一组即可。"
           "有合成或保装要求改用 wearers，另给 reserve 和其他 occupied。全程不许脱装的人列入 keep_on。已亮出未点时填 shown。",
           "按本数内可售基础件不重复抽，普通三选一，金券六选二。核对已拿空、自动合成和二次取件前的空格。"),
    Method("gear_picks", "plan_equipment_picks", ("合掉", "合成", "合并", "先拿", "备用", "散件", "保住", "补穿", "同名装备"),
           "已经戴着盔，怎么拿枪才不会把盔合掉？",
           "wearers 按人填 equipped 和 want，省略 want 即保住现装。reserve 填闲置，offers 列每一件可拿的装备。"
           "必须三选一用 min_take=max_take=1，不能调序用 fixed_order=true。金件加金字。",
           "对照各首选能否穿齐。交代被消耗的原件和最后补穿，区分原件一直在与拿回同款。"),
    Method("gear_moves", BATTLE_NAME, ("挪一件", "挪几件", "挪装备", "换人穿", "动一件", "动几件", "保留原伤害",
                                      "挪给", "对调装备", "换给副手", "重分装备", "装备给谁", "移一件"),
           "只挪一件装备，保留原伤害的九成，给谁能让全队多打最多？",
           "用 run_battle_experiment 的 matrix.allocation，空栏模板，slots 填可调配者。items 和 owners 按件一一对应填装备与原持有人 slot。"
           "max_moves 限最终换持有人的件数，不给则不限。keep_pct 按 slot 填个人原伤害的百分数。team_min 填全队平均累计伤害目标。"
           "固定站位和技能，给所有参与者安排实际可输出的位置。不要为挪动把物品添加两次。",
           "读 movement.by_target 各状态对照 baseline、best、best_change 和 minimum_to_goal，按 changes 说清谁给谁。"
           "对调两件算两件，确认原装备、个人降幅和全队过线。这里算平均伤害，不是每局过线概率。"),
    Method("gear", BATTLE_NAME, ("配装", "装备", "前几", "前十", "排行", "排名", "狙击镜"),
           "每个领袖上哪两件装备伤害最高？", "空栏模板加 matrix.equipment，填 slot、pool、choose、top。",
           "核对合成、同穿、可用件数、覆盖及完整排名，注明受测干员和技能。"),
    Method("transfer", BATTLE_NAME, ("转职", "转谢", "转维", "同构体", "转哪", "转谁"),
           "同一个主力转哪种副盟约更合算？", "plans 并列不转与转职，require_bonds 验人数，转职两件都入栏。",
           "保持同窗同目标同种子，比较占槽后净收益。"),
    Method("time_to_goal", BATTLE_NAME, ("打死", "击杀时间", "打够", "打满", "打掉", "能杀", "斩杀线", "多久能杀", "限时达标", "达标率", "打穿"),
           "领袖还剩 120 万血，这队多久能打掉？",
           "damage_goal 传明确目标伤害点数，time_s 为战斗秒，real_time_s 为现实秒。按目标状态分别读 goal 的 focus 与 team，避免重复相加。",
           "以首次累计扣血达标为准，未达标种子保留在分母。固定状态仅是输出门槛，不能承诺实际击杀或按均值 DPS 外推。"),
    Method("gear_budget", PYTHON_NAME, ("性价比", "预算", "多花", "多买", "多一块", "几块钱", "材料成本", "块钱"),
           "双装备预算 4、6、8，哪套性价比高？",
           "用完整 matrix.equipment，逐目标算每档预算内累计伤害最高的配装。按普通商店材料费用合计，未计折扣和刷新。",
           "同档看实付和较上档多打多少。无购买路径的组合单列数量，无可行组合保留空值，不将特殊装备当免费。",
           '{"budgets":[4,6,8]}'),
    Method("marginal_layers", PYTHON_NAME, ("再叠", "多叠", "边际", "收益递减", "叠到多少", "叠多少", "收益饱和", "停止叠", "再追", "再加十层"),
           "只看伤害，再叠灵巧的边际收益是多少？",
           "变化轴用 sweep，包括当前层数与备选档。逐目标比较相邻实测档增量、折算每十层、实测最高和接近最高的最低档。",
           "按真实步长归一化，列出达标后又跌出的档。未测点不可外推，未给容忍度时说明按低于峰值不超过5%示例。",
           '{"tolerance_pct":5}'),
    Method("overtime", PYTHON_NAME, ("加时生命", "加时血", "几血", "留多少血", "保多少血", "留几血", "几滴血", "加时要", "多留几"),
           "领袖轮锏想开出第七次技能，至少留几血？",
           "用 run_battle_experiment 跑领袖轮，按待比较的最高加时档设 remaining_lp，未指定先用默认主窗。"
           "开技传 record_skill_times=true，统计填 slot 和 casts。扣血传 damage_goal，统计填 side 为 team 或 focus。"
           "都填时同一种子要都达到。success_pct 为要求的整数样本百分比，默认 100。check_lp 列想对照的生命。",
           "给各状态 min_lp 和少一血、刚达标的成功数，分母 n 包括未达标种子。若为空只报上限和成功数，必要时加长复测。"
           "按原轨迹截窗，开出不等于打完。不要把样本比例当保证或把主目标扣血说成实际通关。",
           '{"slot":"锏","casts":7,"check_lp":[35,36]}'),
    Method("damage_risk", PYTHON_NAME, ("稳不稳", "稳定性", "翻车", "下限", "达标率", "几成", "波动", "保底伤害", "低roll"),
           "打领袖伤害波动大吗，限时达标率有几成？",
           "单次战斗多种子，建议 trials 至少32，指定目标时传 damage_goal。side 选 focus 或 team。",
           "分列伤害 P10、P50、P90。达标率分母含未达标种子，Wilson 区间仅反映抽样误差，P10 不是最低保证。",
           '{"side":"team"}'),
    Method("paired_plans", PYTHON_NAME, ("还是", "提升", "对比", "更高", "差多少", "换装", "比较", "两套", "基准", "损失多少伤害"),
           "换一件装备，输出差多少？", "同一次实验按两个精确方案名逐目标比较，取主输出 focus，左为基准。",
           "检查每个扫描点的右减左、相对提升与变号区间，基准为零时百分比无定义。",
           '{"plans":["基准","备选"]}'),
    Method("team_share", PYTHON_NAME, ("同队", "占比", "反超", "交点", "追平", "超过", "等伤", "同场"),
           "同队两人输出占比随层数变化，何时反超？", "同一阵容指定两个不同 slot，共用同场全队分母。按方案及目标分别找交点。",
           "占比单位为百分比。按 sweep 实测点判变号，全队为零时占比无定义。",
           '{"slots":["A","B"]}'),
    Method("gear_regret", PYTHON_NAME, ("通用", "最稳", "损失", "不换", "一套", "全能", "兼顾", "泛用"),
           "只带一套装备打所有领袖，哪套最稳？", "使用完整 matrix.equipment，按每个状态相对最优的百分比损失取最大值，越低越稳。",
           "返回最差状态和损失，逐状态基准全零时停止。此指标不等于平均伤害。",
           '{"top":5}'),
)
PROGRAMS = {m.key: m for m in METHODS if m.tool == PYTHON_NAME}


def compatible(version, engine=None):
    if (not isinstance(version, dict) or version.get("patch") != PATCH or version.get("sequence") != SEQUENCE
            or version.get("season") != "卫戍协议·规程" or version.get("calculator_baseline_matches") is False):
        return False
    return (engine is None or (ENGINE_PATCH == PATCH and ENGINE_COMMIT == COMMIT and RULE_REVISION == REVISION
                                and getattr(engine, "commit", None) == COMMIT))


def recommend(question, version, tools, engine=None, required=()):
    """Local retrieval only. Never turn a suggestion into a route or a required tool."""
    if not compatible(version):
        return []
    battle = BATTLE_NAME in tools and engine is not None and compatible(version, engine)
    text = re.sub(r"\s+", "", question.casefold())
    ranked = []
    for m in METHODS:
        if m.tool not in tools or (m.tool in (BATTLE_NAME, PYTHON_NAME) and not battle):
            continue
        hits = sum(term in text for term in m.terms)
        if not hits:
            continue
        if m.tool == PYTHON_NAME and m.key != "overtime" and BATTLE_NAME not in required and not re.search(
                r"装备|配装|套装|穿戴|狙击镜|伤害|输出|反超|dps|领袖|boss|作战|全队|同队|打够|打掉|达标率|再叠|叠多少", text):
            continue
        if m.key in ("gear_regret", "gear_budget") and not re.search(r"装备|配装|套装|穿戴|狙击镜", text):
            continue
        specialized = m.key in ("gear_budget", "marginal_layers", "damage_risk", "overtime")
        ranked.append((hits + int(m.tool in required) + int(specialized), m))
    ranked.sort(key=lambda item: -item[0])
    # At most one optional reducer, plus two plans for actual measurements.
    selected = []
    for _, m in ranked:
        if sum(x.tool == PYTHON_NAME for x in selected) >= 1 and m.tool == PYTHON_NAME:
            continue
        if sum(x.tool != PYTHON_NAME for x in selected) >= 2 and m.tool != PYTHON_NAME:
            continue
        selected.append(m)
    return selected


def run_program(params, experiments, version, engine):
    """Resolve a closed method ID. Code, paths and measured rows never come from parameters."""
    from pathlib import Path
    from .battle_archive import battle_rows
    from .local_execution import calculate_python

    key = params.get("method")
    if not isinstance(key, str) or key not in PROGRAMS or set(params) - {"method", "inputs"}:
        raise ValueError("请选择已审核的 method，不能同时提供 code。")
    if not engine or not compatible(version, engine):
        raise ValueError("本次规程或引擎与方法版本不一致，请重新核验。")
    args = params.get("inputs", {})
    allowed = ({"slot", "casts", "check_lp", "side", "success_pct"} if key == "overtime" else
               {"plans", "slots", "top", "budgets", "tolerance_pct", "side"})
    if not isinstance(args, dict) or set(args) - allowed:
        raise ValueError("仅允许方法参数，实测行由当前任务提供。")
    if not experiments:
        raise ValueError("请传本题 battle_result_ids 或同轮 include_current_wave。")
    for r in experiments:
        progress = r.get("batch_progress") or {}
        if (progress.get("failed") or progress.get("completed") != progress.get("total")
                or progress.get("planned_simulations") != progress.get("completed_simulations")
                or "partial_blocks" in r or "error" in r):
            raise ValueError("分批仿真尚未全部完成，不能比较。")
        if (r.get("complete") is not True or r.get("warnings") or r.get("rules_revision") != REVISION
                or r.get("engine_commit") != COMMIT or not r.get("targets") or not r.get("plans")):
            raise ValueError("实测未完成、含警告或版本不匹配，请核对后补测。")
        seeds = r.get("seeds", [])
        if not seeds or len(set(seeds)) != len(seeds):
            raise ValueError("种子缺失或重复，不能做配对统计。")
        simulations = 0
        for plan in r["plans"]:
            if not plan.get("points"):
                raise ValueError("没有可供统计的测量点。")
            for p in plan["points"]:
                fights = p.get("fights", [])
                if (p.get("complete") is False or len(fights) != len(r["targets"])
                        or {f["target"] for f in fights} != set(r["targets"])):
                    raise ValueError("实测目标不完整，不能用缺项参与比较。")
                simulations += len(fights) * len(seeds)
        if simulations != r.get("simulations"):
            raise ValueError("实际场次与实验设计不符，请补齐后再统计。")
    inputs = {"method": key, "parameters": args}
    script = "battle_methods.py"
    if key == "overtime":
        from .battle_clock import BOSS_FPS, BOSS_SPEED, COUNTDOWN
        inputs["leader_clock"] = [COUNTDOWN, BOSS_FPS, BOSS_SPEED]
        script = "overtime.py"
    source = Path(__file__).with_name(script).read_text(encoding="utf-8")
    return calculate_python({"code": source + "\nresult = summarize(inputs)\n", "inputs": inputs},
                            measured_rows=battle_rows(experiments))
