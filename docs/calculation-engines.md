# 卫戍协议计算引擎评估

## 独立验算工具（2026-12-28）

| 来源 | 已接入 | 不能据此判断 |
| --- | --- | --- |
| [黑蓑影卫攻略组流形终端 2.0.27](https://gitee.com/rhine-life_2/popular-devices-releases) | `check_terminal_dps` 离线驱动 35 名干员预设，每批 1 至 12 组。逐组重开页面，回读技能、潜能、模组、装备、领袖、盟约和结算指标。 | 至击杀下界、理论值和整窗周期 DPS 不能混排。盟约需确认实际受益人。整队站位、生命阶段和伤害归属继续用逐帧战斗。 |
| [Arknights-Stronghold-Rust v0.3.3](https://github.com/134820134820/Arknights-Stronghold-Rust/tree/9fc8a15ffef0a74477b93eaacc7a063046d8aba9) | `project_shop_actions` 用 simcore live 的同一份局面分别推演买、卖、升本、刷新、锁店。使用 r6 数据与本地实付价格。 | 只接普通经济、普通手牌、空场首步。新牌未知，不能用一次操作证明整局最优。整局采样由本地工具执行，复奏每轮首次晋升额外奖励一次，连锁时更新库存。 |
| [影语集配队数据](https://arkrog.com/api/gamedata/autochess) | 本次核对返回 112 名干员和 23 个盟约。 | 缺乌萨斯等当前盟约，未引入自动更新。 |

用终极单人、管、180 秒、精锐满潜、无装备和无盟约试算荒芜拉普兰德 S2，流形终端周期 DPS 为 1,033，本地基准状态种子 42 为 1,014.49。双方没有逐项对齐战斗时序、模组和随机事件，不能据此确定哪一方更准确。按来源分别展示，禁止把两者取均值。

第三方程序和数据由部署者另备，本仓库仅发布适配代码。流形终端使用 `private/calculators/app.zip`、Playwright 和启用沙箱的 Chromium。Rust 使用 `private/calculators/simcore`、同目录 `data/` 和 bubblewrap。缺包时隐藏相应模型工具。每次变更发行包或编译产物需审查版本、散列和数据，复跑 `python -m unittest tests.test_peer_tools`，确认实机用例没有跳过。工具只接受结构化游戏参数，禁止传入聊天记录、凭据或用户指定的执行路径。

## 首轮引擎评估

核对截至 2026-12-09。提交号指实际审阅的版本。PRTS 和官方公告用于核对游戏事实，上游测试用于核对实现及其回归稳定性。

| 项目和锁定提交 | 实际能力 | 采用方式 |
| --- | --- | --- |
| [Stronghold-Protocol 8c3c669](https://github.com/sganggs/Stronghold-Protocol/tree/8c3c6696019b86a3c2340ff0382a557762913ea2) | 30 Hz、种子可复现的无界面战斗。规程 1.0.1 版本数据、召唤、站位、装备、共享随机、领袖和伤害上限。个别技能及机制有近似。 | 接入独立部署的固定提交，由本项目的 JSON 适配器读取事件。GPL-3.0-or-later 源码。游戏数据和美术另适用原权利人的条款。 |
| [arkdps 6fd5404](https://github.com/Ray144165154/arkdps/tree/6fd5404df2a97dce3f08340b5059684a933a89da) | Python 标准库即可运行，含逐击伤害、技能循环及 PRTS 数据解析。说明记录 659/1005 完成解析，216 需复核。实际跑通银灰对 800 防的 JSON 查询。MIT。 | 参考解析公式和数据来源追踪。当前基础公式已有对应能力，暂不引入其数据集。 |
| [ArknightsDpsCompare 78df03a](https://github.com/WhoAteMyCQQkie/ArknightsDpsCompare/tree/78df03a122aee2988d4cc7f4c456e961c6497929) | Python 按干员手写公式，技能循环允许分数攻击次数，带固定开技衔接假设。还依赖 Discord、图表和序列化数据。未找到项目许可证。 | 参考对比输出和图轴。 |
| [myrtle 1d629c7](https://github.com/Eltik/myrtle/tree/1d629c74541b57e8b90cb7df62613e68bd670513) | Rust/Axum 和 PostgreSQL。将上一项目的部分 DPS/HPS 公式迁移到 Rust，有跨实现一致性检查。README 许可为 TBD。 | 参考跨实现回归检查。 |
| [calc-framework 7410705](https://github.com/wxhwwla/calc-framework/tree/7410705fb3dad9279cc8f6c12367cc2171f49c17) | 通用 DAG、参数作用域和明日方舟公式适配，适合解析伤害及扫描。框架使用 AGPL v3 系列或商业许可，数据另有条款。 | 参考可追踪中间量和参数扫描。现有解析与概率实现已能承接本轮任务。 |
| [ArknightsDamageCurve da2362f](https://github.com/FallCicada/ArknightsDamageCurve/tree/da2362f89cff9ca1813b2230f6403f1fd4f675f0) | 较早版本的期望累计伤害曲线，部分干员和攻击时序硬编码。未找到项目许可证。 | 参考累计曲线和击杀血量线的展现方法。 |

## Stronghold-Protocol 复核

- [Battle.js](https://github.com/sganggs/Stronghold-Protocol/blob/8c3c6696019b86a3c2340ff0382a557762913ea2/server/sim/Battle.js) 和 [SIM.md](https://github.com/sganggs/Stronghold-Protocol/blob/8c3c6696019b86a3c2340ff0382a557762913ea2/docs/SIM.md) 定义战斗输入、固定节拍和事件。默认 BattleResult 是汇总，伤害类型、首轮技能、累计窗口等需订阅事件统计。全队伤害与按来源归因的主输出需要分别统计。实际扣血与伤害计算值在溢出、限伤等情况可能不同。
- [干员实现](https://github.com/sganggs/Stronghold-Protocol/tree/8c3c6696019b86a3c2340ff0382a557762913ea2/server/sim/content/kits)、[盟约](https://github.com/sganggs/Stronghold-Protocol/tree/8c3c6696019b86a3c2340ff0382a557762913ea2/server/sim/content/bonds)、[特质](https://github.com/sganggs/Stronghold-Protocol/tree/8c3c6696019b86a3c2340ff0382a557762913ea2/server/sim/content/garrisons) 分工清楚。荒芜拉普兰德、贝洛内、斥罪、克莱门莎有定制实现。荒芜拉普兰德浮游单元、贝洛内弹道和克莱门莎轰炸时点均能找到上游的近似或待验证说明。落到通用技能实现的单位需标明覆盖不足。
- [规程 1.0.1 数据](https://github.com/sganggs/Stronghold-Protocol/tree/8c3c6696019b86a3c2340ff0382a557762913ea2/data/versions/act3autochess-v3_1_1) 应显式加载。跑通了 [simrun.mjs](https://github.com/sganggs/Stronghold-Protocol/blob/8c3c6696019b86a3c2340ff0382a557762913ea2/tools/simrun.mjs) 的 JSON 命令，源码使用的默认数据集是 act2autochess，无法凭该命令的默认结果证明规程 1.0.1。使用 Battle API 加载版本后同时固定局内模式，避免普通技能或旧参数混入。
- 跑过 157 项[机制测试](https://github.com/sganggs/Stronghold-Protocol/tree/8c3c6696019b86a3c2340ff0382a557762913ea2/test)及 [Golden](https://github.com/sganggs/Stronghold-Protocol/blob/8c3c6696019b86a3c2340ff0382a557762913ea2/tools/golden.mjs) 的规程 1.0.1 快速组合（72 项），均通过。包含规程盟约、叙拉古计数、奥术、上述干员和装备。其中部分旧赛季测试只核对触发架构，应从规程数据读取当前倍率。Golden 对照的是上游固化输出。
- 精准狙击镜上游此提交用距离至少 3 格，PRTS 的当前核验记录是中心距离严格大于 3 格。适配器在命中事件中校正边界，并以实际站位、移动和目标中心统计覆盖。固定靶回归检查普通、精锐两档在正好 3 格的伤害，并检查超过 3 格后正常增伤。 [PRTS 装备记录](https://prts.wiki/w/卫戍协议·规程/PRTS盟约记录/装备数据库)
- 独立安装路径仅用于部署，仓库继续用 MIT 发布原创代码。上游不随本项目复制发布。若要把两者打包分发，应重新核对组合发布义务及游戏资源的使用条款。 [上游 NOTICE](https://github.com/sganggs/Stronghold-Protocol/blob/8c3c6696019b86a3c2340ff0382a557762913ea2/NOTICE.md)

## 接入决定

SQLite/PRTS 仍是规则查询入口。现有解析、卡池、概率和已核对的专项程序继续服务相应任务。事件模拟采用选装的固定版本 Node 进程。输入是阵容、技能、版本、层数、装备、敌人、站位、时窗和种子。输出保留激活档位、实际出场面板、技能时间轴、分伤害类型、累计值与覆盖缺口。数学补充可在限制资源且不接触宿主资料的 Python 进程执行，其计算结果不能替代未运行的战斗。

默认用 L1 建立第 15 回合固定领袖基线，分别返回六领袖的 15 个固定状态。L2 仅在需要检验溅射、转火、群攻或多目标触发时用。同一固定领袖状态加入波次和可定时的召唤物。分别看领袖伤害和全敌伤害，写明同格、出怪即接敌和杂兵可被攻击的时长假设。跨领袖聚合需用户明确要求，并标明领袖与状态的权重。

## 含狙击镜的装备比较

装备池有精准狙击镜时，预检用空栏模板选定受测位，按目标状态检查普攻范围、技能及启动范围、体型偏移、护甲侧和灵巧邻接。每个状态只生成一套坐标与朝向，所有装备批次复用，伤害和触发仍逐场实算。伤害归属 `focus` 不影响站位。用 `scope_layout` 核对示例组合的距离、命中和开场增益。

无指定坐标时，大体型训练靶留出上方和两侧的攻击格。小体型假设逻辑坐标在第三格内偏外 0.25 格，自动回技且有足够时间开技时可选择仅技能打得到的位置。以攻击者到目标逻辑坐标的距离判断狙击镜，受击区只用于射程判定。显式行列和自定义靶坐标优先。这是理想定点对照，不预测移动覆盖率或全图最优部署。

## 使用及复跑

需要 Linux、可用的 Bubblewrap 用户命名空间以及 Node.js。本机验证使用 Node 24.22.3。使用独立 Git 签出，上游不需要启动 web 服务。

```bash
git clone https://github.com/sganggs/Stronghold-Protocol.git data/engines/Stronghold-Protocol
git -C data/engines/Stronghold-Protocol checkout --detach 8c3c6696019b86a3c2340ff0382a557762913ea2
```

本地 `.env` 填写 `STRONGHOLD_ENGINE_ROOT` 的绝对路径。Node 路径依次使用 `STRONGHOLD_ENGINE_NODE`、`LUCKYLILLIA_NODE` 或 PATH。需要受限 Python 时启用 `STRONGHOLD_PYTHON_TOOL=true`。升资料版本时先核对新引擎与机制回归。当前版本不匹配时暂停逐帧工具。

```bash
python -m stronghold coverage
python -m stronghold calc lookup_battle_catalog '{"operators":["克莱门莎"],"bonds":["阿戈尔","灵巧"],"round15":true}'
python -m tests.run_engine_acceptance
```

[验收输入](../tests/run_engine_acceptance.py) 只由测试程序导入。可将具体问题另行传给 `ask`。本地验收脚本把每批输入、引擎提交、时序、分伤害、种子和运行时间写入 `data/engine-validation`。可用名称单独复算，例如 `python -m tests.run_engine_acceptance arcane_2`。

无指定属性的固定靶默认按 800 防御、30 法抗计算。题目指定属性时沿用题设。用下面的四组实验检查这两种情况。两组分别在同一 100 战斗秒窗口内测试全程输出和半程有效输出，每个技能各用 12 个种子。验收按输入匹配实算结果，检查正文和图表。这里的模型选参由测试脚本控制，自由提问的效果需另测。

```bash
python -m tests.run_engine_acceptance held_out_default held_out_default_half held_out held_out_half
```

比较工具以阵容和目标为输入。校验 `require_bonds`、训练格相对距离、角色技能和装备栏。结果使用 `focus` 归并指定干员及归属到他们的召唤物，另列全队伤害。结算分为物理、法术、真实、元素伤害和生命流失。元素损伤进度单列。扫层数时每个点重跑同一组目标，返回区间和已算最大差距。曲线用实际采样点。局内层数默认锁定，需要模拟实战增长时可显式设 `lock_layers=false`。

逐帧仿真在隔离的 Node 进程内读取适配器和锁定签出。一次可提交 32 个方案、16 个扫描点，每个条件可用 1–128 个种子。超过两个目标状态时默认用 2 个种子，其余默认用 4 个。程序先核对阵容、站位和层数，再按每批最多 96 场及 9,000 模拟秒拆分。批次使用现有仿真进程池，受 `/config -workers` 设置和 CPU 配额约束。程序按原始种子顺序合并样本，重新计算各状态、权重和反超区间。隔离 Python 从 JSON 接收参数并返回字典。两个执行环境均隔离网络并限制 CPU、内存和输出。

大题按需往返查资料、计算、复核和汇总。每题最多 36 轮模型交互，48 次本地检索单独计数，96 次计算工具调用中最多 48 次主要战斗实验，另留 2 次条件复核。引擎自动拆出的子批次共占一次实验。无效输入在预检阶段退回，允许修正。模型可按题设说明省略补测的依据，也可报告已完成的部分、仍缺的证据及原因。时长、暖机和装备条件可直接用 L1 对照。

同队占比以同一场战斗的各干员贡献和全队伤害计算。每题的原始战斗输入、种子和明细保存在私有群数据库旁的 `battle-runs/`。模型可以根据本题的结果编号用 `read_battle_result` 查看具体场景，或将 `battle_result_ids` 交给隔离 Python，从 `inputs["battle_rows"]` 读取成对样本。

## 输出模型与验收口径

| 模型 | 工具输入 | 输出口径 |
| --- | --- | --- |
| L1 | 缺省目标或 `round15_profile`，题设面板用 `fixed` | 固定血线和受击状态。省略坐标时按局内射程寻找可攻击的训练格。按伤害事件统计技能期、完整循环、指定暖机后的 DPS 和累计伤害。 |
| L2 | 同一 `round15_profile`，`wave_side` 默认 paired 双人单侧，可选 solo | 固定状态下投放波次、部件和定时召唤物，默认同格停留最多 5 战斗秒，可用 `add_duration_s` 调整。保留受击属性、飞行与转火。 |

第 15 回合默认省略时长。120 现实秒加假设 40 点剩余生命（每秒扣 1 点）共 160 现实秒，按 1.5 倍为 240 战斗秒。连续取 180、210、240、270 战斗秒，主结果用 240。领袖轮每战斗秒 20 帧，非领袖轮 30 帧、2 倍。40 点为场景假设，未作统计估计。DPS 分母使用战斗秒。明确指定 `time_s`（战斗秒）、`real_time_s`（现实秒）或 `remaining_lp`（加时生命）之一时，只计算指定时窗，换算后范围为 5 至 600 战斗秒。非领袖轮用 `fixed` 和 `boss_round=false`，默认 120 战斗秒。目标元素条由 `leader_threshold` 单独设置。

两层均只使用训练格表达相对距离、方向和相邻效果。省略坐标时自动寻找射程内的训练格。方案级 `effective_output_s` 或 `output_windows_s` 筛选计伤事件，全程保留技能和冷却进度。`warmup_s` 用于暖机后速率。窗口 DPS 按完整时长计算，有效 DPS 按计伤时长计算。

固定领袖的防抗、受击范围和异常免疫来自规程 1.0.1 快照。领袖单段限伤走原引擎流程。胄分血线，铳分协护，管分血线及闪避，械分无甲和有甲的内外侧，茧分闪避与酸雨攻速状态，鳍分鳍盾。鳍盾默认按数据表减伤 70%，可指定 75% 做对照。械的无来源减伤与外侧判定按 PRTS 口径。 [械的阶段机制](https://prts.wiki/w/假想敌：械) · [茧的阶段机制](https://prts.wiki/w/假想敌：茧) · [鳍的阶段机制](https://prts.wiki/w/假想敌：鳍)

训练靶维持选定血线。酸雨状态采用固定攻速修正。L2 把生成时刻作为接敌时刻，不模拟地图、移动、接触召唤、杂兵技能或部件死亡驱动的阶段切换。部分技能和召唤物攻击时序沿用上游近似。估计溅射收益时建议对照不同停留时长。

验收复用一组六叙 400 层的拉普兰德与贝洛内阵容，分别比较固定六领袖、三档可输出时长及加入波次和召唤物 三种提问。奥术示例取 0、250、500 层，按目标状态检查领先方与换领先区间。其他算例覆盖转职装备、狙击镜分配、克莱门莎的灵巧覆盖及题设固定靶。

## 按轮提交实验

每轮可以并列提交多个独立的 `run_battle_experiment`。模型只负责定义实验条件和分析指标。程序按调用顺序执行，各次实验内部复用现有并行池。即使把统计调用排在前面，`calculate_python` 的 `include_current_wave: true` 也会等同轮所有战斗通过后才执行。未通过时会跳过这次联合统计，可以补齐后用 `battle_result_ids` 一起处理。

层数实验可在常规 `plans` 上增加以下字段。三个主盟约档位会逐个搭配四个副盟约档位。模板只写固定层数，两个变化轴不可重叠。多方案时保留各自的激活要求，程序不会自动凑人。

```json
{
  "matrix": {"layers": {"叙拉古": [300, 400, 500]}},
  "sweep": {"bond": "奥术", "values": [0, 100, 200, 300]}
}
```

装备实验使用一个模板，留空被测干员的装备栏，指定穿戴者的 slot 和计伤 focus。下面展示全装备池双件枚举。也可以把 all 换成具体名称或 ID 数组。程序按可穿戴成品枚举，不判断这局能否买齐。变形同构体等条件效果仍需核对引擎实现。

```json
{"matrix": {"equipment": {"slot": "C", "pool": "all", "choose": 2, "top": 30}}}
```

每个固定状态分别按 focus 在主窗口的平均伤害除以战斗秒排序。默认保留原始排名。若传入 `equivalent` 装备组，每组都要写 `items` 和 `reason`。它们是模型提出的、适用于本批所有状态的机制假设。每组降序取第一名，再按 `tolerance_pct` 限制相对该代表的损失，不逐名串联合并。若等效条件随领袖改变，应在 Python 里逐状态分析。

单次矩阵最多 5000 个方案、160000 场战斗。装备矩阵最多 72000 个方案与目标状态组合，层数矩阵最多 2400 个方案、扫描点与目标状态组合。超限时在仿真前返回预计规模。大批原始结果按当前任务、版本和有效参数保存在本机，恢复同一任务时才读回，普通新问题重新计算。超过一万行的 `inputs["battle_rows"]` 支持 len 和重复迭代，避免一次加载整个数据集。
