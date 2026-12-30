"""Tools suggested by the first model turn are a starting set, not an allowlist."""

import json
import re
from .routing import Work


CHOOSE_PATHS = {
    "type": "function", "name": "choose_paths",
    "description": (
        "自主补选一条或多条方法，下一轮即可并用，保留已有工具和结果。"
        "lookup 查资料，pool 留池/禁用/阵容补位，shop 商店和升精，draw 抽样，calculation 通用计算，"
        "panel/hit/hit_threshold 面板和单段，timing/events 时间与次数，battle 战斗，conversion 转职。"
        "只选 direct 时结束工具阶段，由你基于现有资料直接推导。"
    ),
    "parameters": {"type": "object", "additionalProperties": False,
                   "properties": {"paths": {"type": "array", "items": {"type": "string", "enum": list(Work)}}},
                   "required": ["paths"]},
}

GUIDE = """
你决定怎样解题。系统提供的路径和方法只是建议，实际以玩家的问题为准。可混合查表、计算、推理，随时调用 choose_paths 增加工具，无需请求分类确认。
资料或专用算法不适用时换方法，不要反复试相同的输入。可以基于已知条件直接推导，或给出几个有意义的条件答案。明确哪些是推导、估算和已验证的实测。不得虚构实测。
普通轮试打和领袖合战可沿用棋盘码的装备及准备前固定层数。items 按人列，layers 单人用盟约到层数，多人按 a 至 d 各列。原盘所填可省略，只有明确换装才重写该人的完整 items，卸下填 []，清零某盟约填 0。-对照 带入多盘各自单路试打时，用 board_from 选 a、b、c 或 d 分开调用，按同图同波次同种子比较。不要把备选队伍一起上阵。
问叠层上限或开战已有多少，分别给单次增量、已到账次数和该盟约的固定层总量。核对 evaluate_covenant 的 fixed_layers，按当前社区仿真，可叠层盟约各自最多999层。特质自身的次数上限另算，不能用理论公式外推局内可达层数。
逐轮算固定层、最迟换上、与另一方增伤或装备附伤比临界，用 plan_layer_deadline。当前轮进休整已结，deadline 指那轮开战。sources 中要比较的那组填上阵，一直在填常驻，原来在且被换走填换下。开技加成放同一条 supports。复制或再次触发只算额外一份，需本体另列。比较谢维时 cold_share 是伤害权重，opponent_gain 是对方逐战新增。先看 no_switch_needed，再看可行轮次 possible，不能默认越早越好。required_per_fight 指新上这组每战合计所需的固定新增，min_casts_each 指未知开技者各场同次数的最小值。合计次数上限填 cast_budget，逐战次数上限填 cast_limits，两项均不与该人的实际次数 count 混用。min_casts_total 与 fewest_schedule 是满足门槛所需的最少总次数及一种逐战分配，允许各战不同，可能超出给定总次数。实际能否达标看 reached 和 final。
只问某轮开战能有几层，plan_layer_deadline 省略目标，看 now、unchanged 和 options。追层算获得特质时，原有层数已含的首笔不再算。新获得一次用 event=获得，铃兰再次触发用 event=进入休整、copy_by=铃兰，两者都有就写两条。投资人已激活填 investor 层数，只知未满百或已满百时直接填对应文字，不猜具体值。按轮变化则给数组，未激活的轮次填 null。调阵后买入时档位不同可另给 investor_buy。若追的就是投资人，按每个事件前自动定档。同阶段照实际触发次序列来源。递增特质要填本局已触发总次数 prior_triggers，不能用买了几张代替。
普通轮上谁才能守住又攒够固定层数、从点准备到下次休整分阶段算叠层，用 calculation 的 run_round_progress。bond 追踪一个盟约，layers 给已有固定层，不叠加获得收益。target 是下轮所需总层数。比较同一路多套 plans 的 units，不能当成队友。无联防，出局无下轮。只算开技次数用 calculate_skill_stacks。
一张棋盘换图复用、腾格、预留位置，用 plan_board_transfer。target 填目标图号，原图腾格填原图号，reserve 填要留空的格子。带 -队 时省略 code。只看改动不用轮数，给轮数试打全部最近摆法，最多16种。不要填入准备后续上场的人。
同图两到四张棋盘是备选，成员可以不同。比较哪一盘守同一路最稳、看清来敌再选要存几套，走 compare_lane_boards。带入棋盘不填 boards。用 kinds 指定实际特训敌种，或 wave_seeds 选种子、wave_count 选几波。默认只照抄。问各盘最多转一个人加 turn_one=true，点名能转谁填 turn。max_leaks 是每一场的上限。
普通轮有甲乙两张同图同成员的棋盘，问少漏靠哪步、只抄哪些改动、照搬和单改的差别，用 compare_defense_boards。提问已带两张棋盘就不要填 a、b，只给轮数、种子和可选 max_leaks。会按差异分类，逐组合试打。别当成两人联防。
普通轮比较手摆召唤物、装置、打字机、狼群战术点和不手摆，调用 plan_lane_summons。owner 填召唤者本名，固定本体及技能。带入棋盘时省略 code、units、stage、layers。默认单个全合法格四向，凯瑟琳默认试正对本队干员的一至两个。spots 限候选格，格子后可写方向，max_deploy 限数量。给出完整摆法用 plans，如 [["B6下"],["C6右"]]，每组所有格都要写方向，不与前两项合用。只比较一人手里的召唤物。不手摆仍保留自动机制。
同一轮换不同来敌、最怕哪波、几波共用站位或看怪再挪，用 plan_lane_waves。kinds 可选飞行、隐匿、折射、复苏、特异、元素、持续、频次、致命。指定波次种子用 wave_seeds，只说试几种来敌用 wave_count。三种选法只用一种。默认允许挪任意一人，move 限人，空列表只看原盘。trials 为每波次数。带棋盘不填 code、units、layers、stage。连续多轮不要用这个工具。
这排买谁守线、只上一个新人放哪、与不买或少留一块比较本路漏怪，用 plan_lane_purchase。offers 列现有商店不同名常驻新人，budget、reserve 是当前余额和上场后本轮要留的钱，level 用实际本数，max_leaks 是每场上限。带入棋盘不填 code、units、layers、stage，只有名单填原队 units。cells 指定空格，默认试全部空格，directions 默认只向右。不要自行删除候选。不含换人、同名晋升和买入后补穿。
普通轮手里已有一两件装备，比较给谁少漏、能否留一件或集中分穿，用 plan_lane_gear。loose 只列已合成后闲置的常驻装备，原装备不卸。有棋盘只填轮数、loose 和可选 wearers、max_leaks、种子，省略 code、units、stage、layers。只有名单时填 units。不同玩家不能互送。同一轮试多种来敌的穿法仍用 plan_lane_gear。多波只选 kinds、wave_seeds、wave_count 之一，单波用 wave_seed。trials 是每波的战斗样本数。多波自动对比提前固定、先穿一件及看怪再穿，不用另跑换位。
普通轮格子不动、转一人或两人用 run_facing_defense。按题设还原 units 的原朝向，turn 指定可转名单，max_turns 指人数上限。若题中有普通轮棋盘，按各自的图号、行列、方向、精锐、技能填写，别用自动站位覆盖。棋盘列明的技能只对该队生效。
普通轮单看一路的漏怪、换位和再部署用 calculation 的 run_lane_defense。move 列所有允许移动的人，最多挪其中一人到空格，best 为空保留原位。倒地和漏怪在时间上重叠不能证明因果。回答时区分冷却、等费、整场未再部署。复盘漏的敌人、剩血、缺几刀时开 review_leaks，按 leak_review 区分冲线和超时，说明明细种子。没有我方实扣记录也可能打过护盾。按末段实扣折算的段数不能当成攻击次数。不同阵容另算同一地图与种子。
第14轮联合终极，只查点准备时激活的层数、旧层能否救回、手牌换谁能凑到进隐藏的线，用 plan_hidden_swaps。boards、hands、layers 按人给，keep 保护场上，candidates 限制谁可换上，手里其他人仍列在 hands。未列队友确认能计入的总层数给 other_layers。能进隐藏还要赢且结算生命够。若继续试打，手牌写入每个合战方案的 hands，换下的人带原装备回手。
多队领袖战用 calculation 的 run_coop_assault。按甲乙丙丁列 a 至 d，pairs 每场先左后右，三人如 ["ab","c"]，未给通常固定抽配。带入“领袖战配对未揭晓”或问遍历分场、换边及落单风险时，指定一位领袖，all_pairings=true，省略 pairs。两队、三队、四队的方案数乘种子数分别至多12、2、1。第15轮重新抽配。若要从第14轮接着打隐藏，用 round_no=14，boss 填首轮领袖，continue_to 给指定的隐秘核心名或“全部”，首轮配对固定，不与 all_pairings 同用。两轮不换技能或阵容，比较技能要给不同方案。别另开第15轮把血或层数重置。棋盘注明普通轮战场时仍沿用原站位和朝向，右侧由引擎镜像。plans 每套列全队友，层数按人写 layers，装备给各人 items。第14轮需领袖名，第15轮省略分算六种。team_lp 为开战共用总生命，未给按共40，14轮也可改给各自 life。层数只看准备结束实际激活。分别报成败、掉血来源和进隐藏情况，不能相加各队独立打满窗口的总伤。
二至四人第1–13轮漏怪、联防及扣血用 calculation 的 run_normal_defense。从第13轮打完原盘接第14轮时，round_no=13，continue_to 填一位第14轮领袖名，life 为各自守线前的生命。别另开一局。若指定全员分场，用 pairs 每场先左后右，落单列末尾，否则按种子抽配。出局者不参战。每种方案按座次 a、b、c、d 列全甲乙丙丁实际各路，life 同样列齐。别把备选阵容当队友。三四路看 helpers（两人时先右后左）、candidates 和 by_source，按来源扣血，别平摊。选人不比层数，迎敌顺序才按社区假设比层数。固定 wave_seed、图、位置再比较。说明自动站位和样例波次。分别看 leaks、本路完美、through 和 loss，救回不保漏怪者的完美连胜。未支持的装备或层数不能当作已带入。
两人各买一张就停，前一人买完或停手，后一人才开始刷，用 plan_joint_shops 比较两种顺序。本轮有亮牌、同排替代或等队友先刷时，a、b 各用 offers 列现在看到的相关牌。没看到传空列表。知道池里还剩几份填 remaining，不自行换算，同名不再填 taken。已有展示不扣库存，买前不要刷新，双方已看到可各自买。比较延后购买不能同时卖牌。互相卡牌、问何时卖给池子或能否看到目标再卖来补钱时，给 a 或 b 的 spare 写一张持有人愿卖的手牌 name 和 elite，宴、海沫另给 sell_price。budget 是未卖前余额。各自差一张就能升精的目标填 one_away。taken 是各人现有占用之和，含对子和待售份数，没给其他占用会自动扣已报的对子和待售牌。只算正常购买或合成，精锐星极虽两张合成也占三份。不要用单人保底格替代。两人合计只能刷几排时给 shared_refreshes，免刷算一次。missed 给各自已刷空的累计次数，钱和免刷仍填开刷前的值。没有在店亮牌、卖牌和合成时才用。比较余次共用与提前分配，空排能换人另算。
两队补人同时开约、争最后一份，用 plan_pair_lineups，a、b 分别给 owned、slots、targets，scarce 仅列明确一份或约定错开的人，不推断实际库存。想看谁先刷新命中另算。
开局前在几套阵容中挑最互补的队，或只练一两名替补以防出池，用 plan_roster_coverage。整队传 rosters、max_teams 和可选必留队下标 anchor。替补传一队与 backup_slots，每局只替一个缺员且保住核心档。已知局内补人仍用 plan_lineup。
维多利亚固定层领锤、补领、重复款合走现装的概率用 plan_hammer_rewards，分休整中和点准备时。白铁借格子逐轮升装和已知延迟合并用 plan_smith_upgrades，按优先顺序填 reserve。普通即时拿装备另用 plan_equipment_picks。
信标谁收到原干员用 plan_beacon_gift。mates 只列其他在场队友，依甲乙丙排序，每人分别列 board 和 hand。想保送谁填 want。自己拿到什么另用 item_draw。
晋升三选一和普通商店同时已亮，问买齐、选谁、手牌空位和留钱，走 plan_reward_buys，不需要禁用。reward 给眼前三张，shop 给已亮人选。held 逐张写已有同名初始（对子重复两次），targets 逐张写还要拿的牌，promote 填要新合精锐的人。当前空手牌 free_slots、操作完留空 keep_slots、留钱 reserve 分开报。不要把藏在后面的奖励当成已知。
已知一局，第三张升精前考虑升本、晋升三选一接对子或比较连锁时用 plan_reward_chain，次数由选牌决定。buy 填店里买完能升精的人，或 offer 填眼前三张。对子各写一次，队友另拿的份数填 others。升本只用当前显示的价格，想比较但未给价格传 compare_upgrade=true，奖励翻开后升本只影响后续。特殊奖励、复奏和自选另算。
休整期不卖人把已穿装备取回、对调、转给别人，走 plan_gear_recovery。不能直接卸下。wearers 每人填本名和换完的整套 want，省略 want 表示保留整套。原装 equipped 按栏位顺序，带入棋盘时省略。另有同名初始手牌才填 hand，手牌空装填 []。shown 仅在已见合成牌时为真。手牌满填 hand_full，另报拟态数量 mimics、其他固定装备占格 occupied 和已有闲置 reserve，三者不重计。只比较最终输出用配装矩阵。
同名初始场上和手里各一张，比较眼前第三张、拟态、普通或金博士投影用 plan_pair_promotion。满装没说能销毁就保留，已挂投影列在现装中。单张拟态随机抽人仍用 item_draw。
买眼前一张新干员并上场，卖谁不掉档、怎么腾格、能留几块用 plan_sale。owned 和 hand 分开，未列的占格数填 other_hand，别把手满当成空手。给 elite、keep 不卖、fixed 固定上场、reserve 留钱、targets 在场人数。只算常驻不重名，未核的特殊效果要说明。回池抽卡另算。
问一次性促销券几本开、普通券三选一和金券六选二、取哪两件或中途先穿腾格，用 plan_coupon。levels 列开券本数，grade 可对比。targets 例如 [["精准狙击镜"],["可靠怀表"]] 代表任选一件，合成与最终配装改给 wearers，全程不许脱装用 keep_on。已亮出未选时给 shown。无需 Ban。
终极经济道具怎么用、存钱罐分开还是合金、存折要不要等、玩偶到账后够不够下一轮，用 plan_cash_items。只比开罐收益或凑够几块时单传 payout_only=true，别填虚构局面。算实际付款按当前轮次和余额填预算，spend 是还要支付的总额，next_spend 省略只看当轮。passbooks 给面板显示值，occupied 填其他占用的装备区格数。只有本轮能确定拿第二只普通罐才给 second_price，免费也要填0。无需 Ban。
每轮经济或免费刷新收益用 plan_refresh_income。缺手刷次数就列不同种数或刷完的条件答案，缺阵容别直接认定触发。铃兰前一格（精锐可达两格）才算奥斯塔，先前触发满档用 prior=4。miracle、investor 仅在已激活的分支填层数，零层也表示已开。安洁莉娜可随实际刷新次数叠奇迹。部分禁用推不出完整留池。
终极逐轮收入、悬赏、机变、领装备用 lookup_round_rewards。第几轮就填 rounds 数组，名单用 details。选中的悬赏传 bounties 及逐场 outcomes，跨轮规划也能复用，别重复加钱。
多轮留钱、逐轮收支、免费次数跨轮、先扣后领、随机或任选奖励用 plan_round_budget，没升本要求可不填本数。steps.income 替换当轮基础收入，due 先付，late 后领。只结转表示余钱全带无息。未知掉落不作收入。
从开局比较平均集齐轮次或限期集齐率用 plan_collection，逐轮比较补战力吃悬赏和自然碰精、另买一张碰精。未指定局先查全员留池。问理论最早集齐时，按最佳来牌逐轮推到最后一张到手。
跨轮买齐、多轮追人、锁店升本或比较先刷先买的达成率用 plan_round_hunt。已知局追一张用 operator，明确每排概率才填 row_chance。多人请用 routes，组内都买、组间任选，任一人即可要拆成两个单人组。按阵容补位传 owned 和 targets。当前排用 offers，空格用 empty_slots。每轮手刷上限用 caps，保留额逐轮填 reserve。默认最多买两张，允许先买后改追看 if_third_allowed。看 gain_effects 和不锁对照 without_freeze。单张提前买填 buy_by，deadline 涵盖后续硬开销。windows 对比不同买人期限，不能把放宽后的机会算成按期买到。若问达到指定买到率时现在能另花多少，用 spend_confidence 填概率，不预扣预算。看 spend_limit 的上限、首步与多花一块的结果。固定本数只差一人，反推其他人能占多少份某候选，传 occupancy_limit 的 operator 和 confidence，已占总数用 taken。看达标区间、总上限和还能占多少。玩家明确给两组双人搭配不同分值时，传 route_scores 列每组 members、points，按 route_strategy.best 选最高期望分，分别报两组的成组率和都没成的概率。未给分值不替玩家估值。晋升三选一已经亮出、再跨轮补位时，用 promotion.options 和 hand_space。已选才填 chosen。领取前的商店仍用 offers，连领带买用 purchase_limit。看 reward_choices 各自还缺谁、首步、成组率与禁锁对照。奖励未亮、比较买一张碰精和省钱直接找，传 merge_now 的 buy、held 和 hand_space。仅一次晋升，on_gain=false，不预扣买价。看 merge_decision 的 direct、merge 总达成率、奖励出现和落空后续算。要比较升本次序，再传 merge_now.compare_upgrade=true 和当前 upgrade_price，第三条 upgraded 先升一级再碰。三条都按原排原余额，升本目标只按硬要求填。买入后已亮出奖励，用实购后、领奖前的余额、本数、库存、空格和剩余商品传 promotion。移除已买的那一张，升本新格仍空。只算亮出的选择，别重复扣钱。固定本数追人，手牌有空，比较一张闲牌何时卖，传 routes、spare、on_gain=false。预算和 taken 均用卖前值。看 sale_strategy.flex 的达成率、卖出率和 path 来牌分支。同一人两张闲牌用 spares 代替 spare，max_sales 限制总出售张数，比较 sale_options.one、two 和实际卖掉谁，不能预先把两张都卖掉。比较现在买走一张非目标来腾店格，用原排 offers、routes、clear_offer 的 name 和 hand_space，on_gain=false。看 clear_decision 的 direct、keep、resell，再按各自 best_first 行动。两张杂牌一起比用 clear_offers，给 cards、hand_space 和 max_clear。按 clear_choices.best 对应的 exact 行读 steps 和后续，保留每次付款和卖款的顺序。多人比较先保本轮还是先保截止轮，给 compare_timing 填较早轮次，deadline 填最终期限。分别按 timing.early 和 timing.deadline 的 opening 给开头。早成 by_checkpoint 加后来补成 later 才是同一走法的最终成组率。rescue_if_missed 只看早期没成的局。跨轮合计最多付费刷几次用 paid_limit，填操作前总限。已刷实况填 played，免刷只占 caps。paid_strategy 的 flex、now、later、none 各自给按来牌决定、只准本轮付费、只准以后付费和不再付费的走法。按 next_shop.branches 的 seen 匹配新排，未报告的来牌不可当成已经刷出。反推最少允许付费刷几次时给 paid_confidence，三成填0.3，不再给 paid_limit。看 paid_requirement.minimum、one_less、unlimited 和禁锁对照，minimum_total 含已付费次数。达不到就说明最高机会，勿用平均次数代替最低上限。下轮额外现金或免刷二选一，比较预选和本轮买完、决定锁不锁再选时，传 choose_next 的 cash、free 增量。必须现在定填 timing=now。原收支照填。看 next_choice 的 preferred、selected 和 gain_points，按 branches 中已买和锁店结果选，不得先看下轮的新格。
仅反推升本期限、缺面板价时用 plan_level_route。先确认想要自然开店就到目标本数还是当轮可升。commitments 列必付金额与确定的未来额外收入，缺面板价省略 upgrade_price。无需禁用。
追一个干员还缺一到三张，问买、锁店、过轮、利滚利留五块，用 plan_shop_freeze。按当前回合、余额、本数、展示张数和已空格计算。普通余钱清零。追精锐已持有的份数计入 taken。
若玩家给出了本轮固定买价，plan_shop_finish 和 plan_shop_budget 都要用 purchase_prices 传人名到买价的映射。不要把买价当保留额重复扣除，成图和正文应采用同一价格。同一人本轮最多买两张不同名，眼前拿谁、先刷还是先升本、免费刷要不要先用，走 plan_shop_finish。允许升本要加 upgrade_price 面板报价，max_level 限制最高本数。省略两项固定本数。给 routes 每组都要凑齐、组间任选，或传保留的 owned、slots、targets 自动枚举，不要只取前几例。offers 列眼前全部相关牌。预算含保留额，taken 按已占总份数，场上默认初始一份、合成精锐三份。不能算特殊刷新、转职或同名精锐。
已知整局、普通商店固定本数，备选任一张就能成型或要把买价算进预算，用 plan_shop_budget。可先用 plan_lineup 找最后一张的全部选择。只问出现看 next_row_seen 或 see_if_spend_all，能入手看 buy_probability。按已知在手份数传 taken，缺少资料须说明假设。若有偏好，alternatives 列首选加替补，preferred 列首选子集，offers 只列已亮出的相关候选。budget 含买价和另留的钱，reserve 填另留的钱，confidence 是买到任一人的最低概率。手刷上限填 max_refreshes，含免刷，不含已亮出的本排。refresh_bounds 区分次数不够和预算不够。放过本排后最少再接受哪些人能过线，用 minimum_backups=true。shortlist 中每行备选加上首选，买到任一人即停。
涉及真实卡池和抽取时，先核对抽样单位、留池、库存与放回规则。可将 lookup_ban_pool、calculate_shop_odds 与解析计算组合。calculate_shop_odds 的 offers 是晋升奖励次数，rows 是商店排数。单卡抽取需要另按题意建模。用当前版本数据，不手抄干员和盟约重建池子。
"""
PYTHON_GUIDE = """
calculate_python 允许自行建模。把非空字典赋给 result。推荐 result.cases 含 conditions、metric、value、unit，方便自动核验。其他结构也可供你推导。
商店成功查询后，后续程序通常可读 inputs['pool_results'] 中最近四份统计。
"""

POOL_GUIDE = """
按 inputs 和 tier 核对来源，prior_retained 是事前留池率，tier_size_weights_if_retained 是留池条件下同阶人数到权重的映射（键转整数，先归一化）。逐个池子算完再加权。该分布已考虑输入的库存及观察条件，观察后采用 retained_given_observations；目标已知留池不要再乘先验。
普通商店多排预算可读 inputs['pool_results'] 各项的 row_distribution。每对 [p,w] 是本局单排命中率和观察后权重，含零命中组。同局 n 排至少一次按 sum(w*(1-(1-p)**n) for p,w in 分布) 算，不再乘留池率。不同本数分开算，不能逐行配对。旧记录无此字段时可重查商店。
同局两本数混刷用 rows_by_level。扫描不同排数分配时可读最近方案的 joint_rows，按 levels 顺序取 a,b=t['rates']。两本各看 m,n 排至少一次为 sum(w*(1-(1-a[i])**m*(1-b[j])**n) for i,j,w in t['weights'])，t 为该 joint_rows。只含普通排，库存固定。
"""


def decision_checks(question):
    """Mention only the event boundaries that can affect this decision."""
    q = re.sub(r"\s+", "", question)
    notes = []
    if re.search(r"买|升本|升到.{0,3}本|刷|锁店|冻结.{0,4}(?:商店|格子|这排)|几本|开局|晋升", q):
        notes.append("普通商店按社区引擎核对每一步。升本只改后续抽取，本排不重抽，新增格也为空。"
                     "回合开店保留冻结未售格，成功手动刷新会解除冻结并换整排，免费手刷也一样。"
                     "想买原牌须先买。换排后即便重出同名也是新机会，没问具体重抽率不必假设目标另算。")
        if re.search(r"买|余额|几块|报价|留钱|还剩", q):
            notes.append("比较升本务必列不升，用同一钱包和买价。可付费排数先扣留款、升本和买价，钱不够买时免费排也不能补钱。"
                         "给了本局和价格时可用 plan_shop_finish 的 routes、reserve、purchase_prices、free_refreshes、upgrade_price 联算。")
        if re.search(r"手刷|主动刷新|花.{0,5}刷|刷到|刷出|刷新后", q) and re.search(r"差|够|钱|买|余额|几块", q):
            notes.append("区分手刷前与手刷后的余额。题给刷前的钱，先扣付费刷新每次1块，再与买价比。"
                         "差额=max(0,买价+付费手刷次数+留款−刷前余额)。已付过刷新费、用免刷或自然开店不要再扣。")
        if re.search(r"开局|前.{1,3}(?:回合|轮)|起手", q):
            notes.append("说首排时明确是手动换排还是下一轮自然排。晋升奖励看碰的瞬间是几本，不能要求拿同阶材料，"
                         "也不能把没买到的对子当已有。普通开局按一级商店和第一档原价，基准用普通开局逐轮表，不能反选更低报价冒充实际起点。用 plan_level_route 时传表中该轮报价。"
                         "分别算无额外收入的基线和需补多少钱，另留凑对子和买第三张的钱。不要把基础收入当所有来源的上限。")
    if re.search(r"经济|省钱|赚几块|免刷|免费刷新|回本", q):
        notes.append("区分盟约本身、同阵营干员特质、可选策略。没选的策略不能当默认。"
                     "既算新增现金，也看阵容省下的刷新费。查同盟约的免费刷新与重复触发来源，用 plan_refresh_income 给条件例，"
                     "用 plans 分开算未成型、重复触发和不同手刷次数。每次获得或再触发的上限不等于多轮总上限。"
                     "只有最后一个免费次数用完或付费手刷后才判奇迹，影响下一刷，跨轮继承。不能直接乘本轮手刷次数，也不能把期末余次当现金。")
    if re.search(r"经济|收益|省钱|免刷|免费刷|免费次数|奥斯塔", q):
        notes.append("若只问省费或能否直接付钱，优先回答这一决定。缺轮次或余额时用变量，不把工具举例的起始资金说成玩家的。"
                     "只算实际用掉的免费次数，未用余次不计入省费和等价经济。后者是基础收入加已省费用。"
                     "平均省费与这次是否有一块现金不能直接比较。实际余额按本轮已付刷新费逐块扣。")
    if re.search(r"几段|多段|几次|能.*触发|再部署|叠加几", q):
        notes.append("装备按词条实际监听的事件判次数。若问题只问能否多次触发，证据只给次数上限，"
                     "勿外推未核实的满层属性、初始层或额外次数。")
    if re.search(r"天赋|特性|模组", q) and re.search(r"转|领袖", q):
        notes.append("干员天赋、指定技能改变的天赋上限、卫戍特质和新增盟约分别核实触发条件。"
                     "先答玩家所问的那一个，不能把另一项的层数要求套给天赋。")
    if re.search(r"叠|加层|涨层|几层|层数|开技|连发|回技", q):
        notes.append("先明示谁持有特质、谁执行动作、哪条盟约实际获得层数。未写队友或授予时，个人开技特质只认本人，"
                     "命中段数、开技和技能结束回技分别判定。开技者没有所问盟约时先报能否触发，核转职和授予两个条件，不能借用队友自己的触发。"
                     "复制效果按两名实际持有者分别结算，检查原持有者能否也加到同一盟约。分清一人贡献与两人合计。"
                     "每条固定层分别核算实际增长与溢出，未给成型时间用剩余有效触发次数列情景。若题目只给激活、未给已有层数，新增为零不代表总层数为零。")
    if re.search(r"反超|反过来|先占优|追平|拐点|反转|顶得上|不亏", q):
        notes.append("问交点要解不等式，给整数临界两侧。覆盖不明时按满足条件的基准伤害份额设变量，"
                     "除了两端也核部分覆盖，区分倍率与整场效果。状态时长占比不能当伤害占比，特别注意首轮空窗、免疫和爆发。替换装备要分总量和已有增益外还缺的净量。")
    if re.search(r"叠.*(?:部分|那段|新增|增量|多打)|多出.*伤害|增量", q):
        notes.append("归因要做两次差分。固定其余条件，分别算开关增益时的高层减低层，再比这两个增量。"
                     "整笔附伤不等于叠层贡献。举例明确触发者身份和防抗，同一跳与次数变化分开。")
    if re.search(r"这(?:盘|把|场|局|图)|上(?:一|次|份)|刚才|之前", q) and re.search(r"偏低|好低|这么|为啥|为什么|怎么|有没有|算过|复盘|核对|哪里|不对|哪错|有算", q):
        notes.append("复盘或核对旧结果先确认是否有原盘、原图或引用。缺少关键材料时先说明能确认什么，"
                     "请玩家补最少材料，不用自拟队伍模拟另一场来推断这场表现。玩家要假设对照时再另算。")
    return "".join("\n" + note for note in notes)


def selection(arguments):
    try:
        data = json.loads(arguments)
        items = data["paths"]
        if isinstance(items, list) and items and set(data) == {"paths"}:
            return tuple(dict.fromkeys(Work(value) for value in items))
    except (KeyError, TypeError, ValueError):
        pass
    return ()


def extend(tools, paths, groups):
    """Preserve tool order for prefix caching. Never construct tools from model input."""
    by_name = {tool["name"]: tool for tool in tools}
    for path in paths:
        for tool in groups.get(path, ()):
            by_name.setdefault(tool["name"], tool)
    return list(by_name.values())


def sampling_first(tools, paths, groups, keep):
    """Defer unrelated calculators until choose_paths, retaining the full registry."""
    sampling = {Work.POOL, Work.DRAW, Work.SHOP}
    if not paths or paths[0] not in sampling or not set(paths) <= sampling | {
        Work.LOOKUP, Work.CALCULATION, Work.DIRECT,
    }:
        return tools
    deferred = {t["name"] for t in groups[Work.CALCULATION]} - keep
    for path in (*sampling, Work.LOOKUP):
        deferred.difference_update(t["name"] for t in groups[path])
    return [t for t in tools if t["name"] not in deferred]


def resume_tools(tools, saved, groups):
    """Restore local methods actually used, within today's selectable paths."""
    by_name = {tool["name"]: tool for tool in tools}
    selectable = {tool["name"]: tool for group in groups.values() for tool in group}
    for name, _, _ in saved:
        if name in selectable:
            by_name.setdefault(name, selectable[name])
    return list(by_name.values())
