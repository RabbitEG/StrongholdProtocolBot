# 卫戍协议计算引擎评估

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

默认用 L1 建立第 15 回合固定领袖基线，分别返回六领袖的 15 个固定状态。Bot 会主动评估一两个可能改变结论的合理条件，适合时用 L2 补测，即使用户只问输出、配置或反超条件。明确要求真实地图或空间试验时启用 L3。跨领袖聚合由用户明确请求，并标明领袖与状态的权重。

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

比较工具以阵容和目标为输入。校验 `require_bonds`、站位、当地地图、角色技能和装备栏。结果使用 `focus` 归并指定干员及归属到他们的召唤物，另列全队伤害。结算分为物理、法术、真实、元素伤害和生命流失。元素损伤进度单列。扫层数时每个点重跑同一组目标，返回区间和已算最大差距。曲线用实际采样点。局内层数默认锁定，需要模拟实战增长时可显式设 `lock_layers=false`。

逐帧仿真在隔离的 Node 进程内读取适配器和锁定签出。一次可提交 32 个方案、16 个扫描点，每个条件可用 1–128 个种子。超过两个目标状态时默认用 2 个种子，其余默认用 4 个。程序先核对阵容、站位和层数，再按每批最多 192 场及 18,000 模拟秒拆分。批次使用现有仿真进程池，受 `/config -workers` 设置和 CPU 配额约束。程序按原始种子顺序合并样本，重新计算各状态、权重和反超区间。隔离 Python 从 JSON 接收参数并返回字典。两个执行环境均隔离网络并限制 CPU、内存和输出。

大题按需往返查资料、计算、复核和汇总。每题最多 36 轮模型交互，48 次本地检索单独计数，96 次计算工具调用中最多 48 次主要战斗实验，另留 2 次条件复核。引擎自动拆出的子批次共占一次实验。无效输入在预检阶段退回，允许修正。模型可按题设说明省略补测的依据，也可报告已完成的部分、仍缺的证据及原因。条件会改变结论时，使用 L2 复核；需要杂兵、移动或地图波次时可补做 L3。

同队占比以同一场战斗的各干员贡献和全队伤害计算。每题的原始战斗输入、种子和明细保存在私有群数据库旁的 `battle-runs/`。模型可以根据本题的结果编号用 `read_battle_result` 查看具体场景，或将 `battle_result_ids` 交给隔离 Python，从 `inputs["battle_rows"]` 读取成对样本。

## 输出模型与验收口径

| 模型 | 工具输入 | 输出口径 |
| --- | --- | --- |
| L1 | 缺省目标或 `round15_profile`，题设面板用 `fixed` | 固定血线和受击状态。省略坐标时按局内射程寻找可攻击的训练格。按伤害事件统计技能期、完整循环、指定暖机后的 DPS 和累计伤害。 |
| L2 | 受控目标及方案级 `effective_output_s`、`output_windows_s`、`warmup_s` | 从共同开场截取各自的有效时长。分段窗口按事件时间计量。辅助或装备效果可用可实现的配置试跑后，对实算分段速率做敏感性分析。 |
| L3 | `round15`、地图及各干员站位、朝向，可填 `deploy_s` | 第15回合单边实际波次、共用领袖血池和敌人行动。 |

固定领袖的防抗、受击范围和异常免疫来自规程 1.0.1 快照。领袖单段限伤走原引擎流程。胄分血线，铳分协护，管分血线及闪避，械分无甲和有甲的内外侧，茧分闪避与酸雨攻速状态，鳍分鳍盾。鳍盾固定状态按 PRTS 的物法减伤 75% 结算，锁定上游的 L3 波次配置为 70%。械的无来源减伤与外侧判定按 PRTS 口径，L3 沿用上游实现。 [械的阶段机制](https://prts.wiki/w/假想敌：械) · [茧的阶段机制](https://prts.wiki/w/假想敌：茧) · [鳍的阶段机制](https://prts.wiki/w/假想敌：鳍)

训练靶维持选定血线，结果度量持续施加的伤害。领袖行动、附属敌人与通过受击或击杀取得的收益需要对应输入或实际波次实验。酸雨状态固定攻速修正。L2 分段计量保留原先的技能、触发和暖机轴。间断会改变这些机制时，使用对应的独立事件场景复核。部分技能和召唤物攻击时序沿用上游近似。

验收复用一组六叙 400 层的拉普兰德与贝洛内阵容，分别比较固定六领袖、三档可输出时长及明确地图 #03 三种提问。奥术示例取 0、250、500 层，按目标状态检查领先方与换领先区间。其他算例覆盖转职装备、狙击镜分配、克莱门莎的灵巧覆盖及题设固定靶。
