# 卫戍协议 QQ 数值助手

[网页数值终端](https://rabbiteg.github.io/StrongholdProtocolBot/) · [免费部署网页](web/README.md#免费部署到-github-pages) · [更新记录](CHANGELOG.md) · [版本标签](https://github.com/RabbitEG/StrongholdProtocolBot/tags) · [本地运行](#本地使用) · [接入 QQ](#小号接入步骤) · [群指令](#群指令速查)

查 Ban 后的卡池、算跨轮追牌概率、比较装备和六种领袖下的伤害。群里用 QQ 的 @ 功能选中机器人，再发 `/ask` 提问。也可以单独运行本地计算器，无需 QQ 或模型密钥。

| 想做什么 | 从这里开始 |
| --- | --- |
| 直接选人填数、查 Ban 位或查看商店概率 | [网页数值终端](https://rabbiteg.github.io/StrongholdProtocolBot/) · [浏览器版与本机扩展](web/README.md) |
| 看完整问法和追问 | [群聊验收题库](tests/standard_questions.md) · [复杂算例](docs/luna-complex.md) · [报告示例](docs/design/README.md) |
| 查机制和计算依据 | [Ban 位组合与条件概率](docs/ban-pool.md) · [计算方法](docs/calculation-methods.md) · [计算覆盖](#计算覆盖) · [战斗仿真](#通用战斗仿真) |
| 配置模型和管理群聊 | [群内运行配置](#群内运行配置) · [配置生成提示词](docs/config-prompt.txt) · [答复反馈](#答复反馈和人工审阅) |
| 开发与维护 | [模型验收](docs/model-acceptance.md) · [故障恢复与回滚](docs/reliability.md) · [发布与同步](ops/README.md#公开仓库同步) · [路线图](docs/roadmap.md) |

计算基准为国服《卫戍协议·规程》序列Ⅰ的 1.0.1 平衡调整。[鹰角维护公告](https://ak.hypergryph.com/news/6239) · [PRTS 更新记录](https://prts.wiki/w/卫戍协议·规程/更新记录)

## Bot 版本与更新通知

[更新记录](CHANGELOG.md) 单独管理 Bot 的版本。游戏补丁号和战斗引擎提交号保持独立。用以下命令查看版本、通知回执和源码状态，或记录下一次发布。

```bash
.venv/bin/python -m stronghold --version
.venv/bin/python -m stronghold release
.venv/bin/python -m stronghold release patch "修复装备排名中的重复项"
```

每次上线前记录一条简短的中文说明。修复和优化用 `patch`，新增功能用 `minor`，不兼容更新用 `major`。升版命令只写入更新记录。服务启动后可用 `/healthz` 的 `X-Bot-Version` 响应头核对运行版本。

只在负责发布的部署机上设置 `QQ_RELEASE_USER_ID`，填写一个已在 `QQ_BOT_ADMIN_IDS` 中的账号。留空关闭通知。启动后，Bot 核对登录账号、收件人和全局开关，只向指定账号发私信。首次发送时锁定双方账号，后续更改群配置不会改变收件人。全局暂停时暂缓通知。旧群通知配置已停用，历史版本不会补发，私信失败也不会改发群消息。

程序按版本去重。同版重启、回退和发送结果不明时不会重复发送。状态为“发送结果待核实”时先查目标私信和服务日志。私信回执存入 `bot_private_releases`，旧群回执留在 `bot_releases`。发布实例在 `private/releases/v版本号/source.zip` 保存首次启动时的程序源码，不含部署配置、群数据库或外部引擎。请勿公开私有归档。

## QQ 接入选择

| 路线 | 群里的发言身份 | 怎么跑 |
| --- | --- | --- |
| 现有小号 + LuckyLillia OneBot 11 | 已有小号 | 本仓库已实现签名事件接收和同群回复。第三方个人号接入的前提是腾讯授权。QQ 协议对未经授权的第三方登录和自动化设有限制，存在账号限制风险。 |
| 腾讯官方 QQ 机器人 | 平台创建的机器人身份 | 开放平台用沙箱群验证 `GROUP_AT_MESSAGE_CREATE` 和被动回复。正式群的添加范围以控制台权限为准。本仓库的 QQ 适配器采用 OneBot 11。 |

[QQ 软件许可及服务协议，第 8 节](https://ti.qq.com/agreement/index.html) · [LuckyLillia 协议文档](https://luckylillia.com/guide/develop) · [QQ 官方机器人开发文档](https://bot.q.qq.com/wiki/develop/api-v2/) · [腾讯官方群聊回复样例](https://github.com/tencent-connect/botpy/blob/master/examples/demo_group_reply_text.py) · [腾讯云沙箱群操作](https://cloud.tencent.com/document/product/1759/128832)

## 本地使用

需要 Python 3.11 或更新版本，以及带 FTS5 的 SQLite。以下命令在项目目录执行。

```bash
python3.11 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
python -m stronghold calc compare_skill_timing '{"ammo_duration_s":40,"rounds":3}'
# 以下两个命令联网建立本地资料库
python -m stronghold.ingest --all-operators
python -m stronghold.operator_index --sync-cn

python -m stronghold status
python -m stronghold coverage
python -m stronghold operator 红蒂 --skill 3
python -m stronghold search '克莱门莎 阿戈尔 灵巧'
python -m stronghold search '假想敌：鳍 隐秘核心 规程等级12'
python -m unittest discover -s tests -v
```

完整测试会读取本地知识库和[干员目录](#干员目录和两字代号)。运行战斗集成测试还需按[通用战斗仿真](#通用战斗仿真)安装上游引擎，并在运行测试的终端导出 `STRONGHOLD_ENGINE_ROOT`。公开仓库保留导入工具、结构化数据和测试用例，群聊历史、原图、账单和运行数据库留在部署机。

`ingest` 从 PRTS 初始化本地 `data/knowledge.sqlite3`。数值计算器和大部分测试可直接运行，检索、完整集成测试和 Bot 服务需要这一快照。`status` 输出适用版本、来源修订号和覆盖情况。部署目录可以通过 `STRONGHOLD_DB` 指定其他快照。刷新成功后原子替换数据库。新快照缺失旧快照已有来源、干员覆盖范围降级或结构化名册条目减少时，程序会保留旧库并报出覆盖变化。此检查不能保证内容正确或所有规则完整。

仓库内附 [规程序列Ⅰ结构化名册和来源索引](stronghold/data/reference-regulation-i-1.0.1.json)，可按页面名和修订号核查从 PRTS 导入的资料。卡池计算使用 [卡池快照](stronghold/data/pool-regulation-i-1.0.1.json)。刷新本地资料后可重新导出只含事实字段和来源链接的索引。

```bash
python tools/export_reference_index.py data/knowledge.sqlite3 \
  stronghold/data/reference-regulation-i-1.0.1.json
```

```bash
python -m stronghold.ingest --all-operators
python -m stronghold status
```

新建只含核心资料和常用干员的资料库时，可以省略 `--all-operators`。如果已有资料库覆盖了完整名册，精简刷新不会覆盖它。版本更新导致来源或名册确有删减时，可用 `ingest --db` 写入另一个路径并人工核对，再决定使用哪个快照。自定义资料库路径时，将同一个路径传给 `ingest --db` 并填入 `.env` 的 `STRONGHOLD_DB`。

`python -m stronghold.ingest --refresh-reinforcements` 可单独刷新已登记的外援及召唤物。维什戴尔、赤刃明霄陈、重岳和莫菲丝默认按Ⅴ阶自选，提供查表数据。重岳为炎盟约近卫斗士。卡池查询在 `personal.picks` 点名后会带入默认阶级和盟约，每阶自选人数按所选玩法校验。

SQLite 保留每条命中的标题、章节、修订和来源 URL，中文关键词索引支持常见群聊简称。资料源主要是 PRTS 的规程干员数据库、盟约与特质、装备、策略、敌方资料、玩法帮助和专题干员页。引用应保留出处及原页面许可。 [PRTS 盟约记录](https://prts.wiki/w/卫戍协议·规程/PRTS盟约记录) · [干员数据库](https://prts.wiki/w/卫戍协议·规程/PRTS盟约记录/干员数据库) · [敌方资料](https://prts.wiki/w/卫戍协议·规程/PRTS盟约记录/敌方资料) · [PRTS 使用帮助](https://prts.wiki/w/PRTS:使用帮助)

接到别的应用时，可直接调用 `KnowledgeStore(path).search(query, limit=5)`。本项目的模型通过 `search_reference` 取证，再用本地函数算数值。资料版本与内置计算参数不一致时，群机器人依然能查资料，涉及固定技能参数的计算会提示版本差异。

`coverage` 分别统计资料库和计算代码的覆盖。`operator` 和模型的 `lookup_operator` 按名字返回模式名册的盟约、初始和精锐特质，也可取指定本体技能的等级 4、7 属性。PRTS 未单独列出精锐文案时，对应字段保留空值。局外自选干员的可选范围及局内盟约按模式规则确定，固定预设名册覆盖与自选池覆盖分别核对。 [PRTS 干员数据库](https://prts.wiki/w/卫戍协议·规程/PRTS盟约记录/干员数据库) · [玩法帮助](https://prts.wiki/w/卫戍协议/帮助v2)

## 底层规则和联网资料

计算工具覆盖属性的四个运算区和符文、单包物法真元素伤害及元素损伤、穿透算法、攻速和名义帧数、同类效果叠加、Buff 衰减、技能技力门槛。每次计算给出对应修订与中间量。单个效果的乘区、生效对象、快照时点和事件先后需要来源支持。 [PRTS 机制与数据导航](https://prts.wiki/w/模板:机制与数据导航) · [PRTS 属性公式](https://prts.wiki/w/游戏数据基础#属性基本公式)

```bash
python -m stronghold calc calculate_combat_attribute \
  '{"attribute":"attack","base":1000,"direct_percent":[200,-40],"final_flat":[500],"final_multipliers":[0.6]}'
python -m stronghold live-status
```

默认启用 `STRONGHOLD_SAFE_MODE=true`。群机器人与 `ask` 使用本地资料和计算工具，网页检索与 `research` 停用。回答模型 API 用于生成回复。默认国服卫戍协议·规程序列Ⅰ、终极模拟，自持有干员的养成加成按满档计算。缺参时给条件对照，缺本地资料时说明能核实到哪里。

将 `STRONGHOLD_SAFE_MODE` 设为 `false` 后，`PRTS_LIVE_SEARCH` 和 `MODEL_PUBLIC_SEARCH` 分别控制 PRTS 与模型供应商的公开网页检索。只有直接抓取且带 PRTS 修订号的原文自动写入 `data/live_reference.sqlite3`。补充资料默认标记为适用赛季待核验。管理员可显式运行 `python -m stronghold.ingest --refresh-mechanics` 更新本地快照，此命令会联网。 [OpenAI 网页搜索](https://developers.openai.com/api/docs/guides/tools-web-search) · [DeepSeek Search API](https://api-docs.deepseek.com/guides/search/)

### 通用战斗仿真

在部署机单独安装固定提交的 Stronghold-Protocol 后，将签出路径填入 `STRONGHOLD_ENGINE_ROOT`。设有 Node.js 与 Bubblewrap 时可在现有问答链路启用结构化战斗查表、逐帧仿真和同条件参数扫描。开启 `STRONGHOLD_PYTHON_TOOL=true` 可补充隔离计算。安装、复跑和当前覆盖见 [计算引擎评估与验收](docs/calculation-engines.md)。

## 主模型分流和卫戍技能

| 类别 | 回复方式 |
| --- | --- |
| 卫戍协议（`stronghold`） | 只查现成数值或规则时用 [事实查询技能](.agents/skills/stronghold-reference/SKILL.md)。机制和计算用 [卫戍协议数值技能](.agents/skills/stronghold-protocol/SKILL.md)，按版本取数、运行本地计算、对缺参做情景比较。遇缺项才用已启用的联网工具。 |
| 本篇干员资料与数值（`arknights_numeric`） | 使用国服干员库、本地本体资料和通用数值工具。可查资料卡、指定练度或比较多个形态。程序不向这一路开放联网和联网补充库。 |
| 方舟非数值（`arknights_other`） | 用短回复提示本机器人回答范围。 |
| 无关（`off_topic`） | 分流后直接回复当前服务范围。 |

阵容取舍、换装、转职和运营决策还会加载[领域决策技能](.agents/skills/stronghold-decision-analysis/SKILL.md)。主模型根据当局条件构造基准与备选，自行选择计算工具，按需要扩展到事件仿真。完整领袖战需要对应的技能时间轴、伤害分项和换装数据。

Bot 生成文字答复和图片报告说明时会加载 [QQ 写作技能](.agents/skills/readable-ai-writing/SKILL.md)。改好规则后，下一条由模型生成的答复就会使用新版本。

数值报告把关键对照放在结论附近。面板与单段伤害可逐步核对输入、倍率、防抗和实际扣血。装备排名、技能覆盖、抽样和商店等待各用对应的实测表或计算过程。多方案只展开代表性计算，完整表格仍可从报告提供的明细入口查看。

使用 `calculate_hit_scan` 时，`bonus_parts` 可按来源列出百分比加攻，替代 `bonus_pct`。已知同一名鼓舞来源的面板构成时，用批次参数 `inspiration` 代替各段的 `final_flat`。来源享受卡西米尔加成时，同时提供盟约层数和有效部署次数。指定敌方防抗、固定其他条件、同一次命中共享面板的各段填写同一个 `strike`，即可对照部署次数变化。不同配装、开技状态和互斥分支要分开。缺少鼓舞来源时，仅按实际输入展开，不能从最终加攻反推部署历史。

群内回答默认要求本地计算结果。直接查询已列出的技力、特质或规则时，需从本地取得对应资料。整场比较超出已有战斗模型时，Bot 尽量先算能确认的盟约数值、列出相关干员或领袖资料，再说明比较还缺的条件。

部署者可在本机 `data/domain-priors.local.json` 维护按群号、赛季和补丁标记的个人实战经验，或用 `STRONGHOLD_DOMAIN_PRIORS` 指向该文件。模型只接收当前问题命中的少量摘要。来源和实验取值分别标识，公开默认先验随技能提供。

每条提问先由当前主模型判断话题、是否承接上一题、需要查表还是实算，以及选用哪种计算方法。分流是一次简短的结构化请求，会将当前问题、同一成员的上一条问答或明确引用的问答交给主模型。为识别玩家明确提到的其他群友问答，也提供近期候选问题和答复编号。请求失败时提示重试。本地程序负责查资料、执行计算、保存原始结果和提示可能的缺项。

模型自主决定何时查表、补算和交付。未给权重且没有偏向依据时，默认按等概率估算并注明假设。条件估算、区间和多种机制下的结果均可作为正常答复。程序检查回复是否可读、是否成功发送，保留工具结果供查阅。终稿交付后不会因模型自评、措辞或数值差异强制重写。要换个条件可用 `/follow`，要纠错可引用答复并用 `/feedback`。遇到处理或发送故障时用 `/resume -task T号` 恢复。

在 `.env` 用 `JEV_MODE` 选择分流方式，安全模式继续控制网页检索。另设 `JEV_SKILL_INTENT=true` 可让 Jev 辅助判断玩家在本次提问中指定的干员技能，包括在本地分流模式下。这个开关默认关闭，也可由管理员用 `/config -jev_skill_intent on` 开启或用 `/config -jev_skill_intent off` 关闭。

只有本地已找到候选干员和技能、仍需判断两者如何对应时，Bot 才会请求 Jev。该请求使用问题短文本和本地资料里的候选干员、技能名称。无法确定时沿用本地判断及保存的默认技能。

| 设置 | 行为 |
| --- | --- |
| `model` | 默认。当前主模型决定分流，卡池和商店等查询也先经过主模型，再调用本地计算。 |
| `local` | 用本地规则分流。 |
| `shadow` | 对照 Jev 和本地分类，记录分类标签和可信度，按本地分类回复。 |
| `jev` | 优先用 Jev 决定话题和任务类型。Jev 不可用或结果不可信时，OpenAI 部署用 GPT-6.1 Terra，DeepSeek 部署用 DeepSeek V4.1 Flash，回退模型最多等待八秒。显式玩法范围按本地规则约束。 |

卫戍事实查询加载短查询技能和查询工具。需要实际计算或阵容取舍时，按题加载完整数值和领域决策技能。答复页脚显示模型、耗时、API 请求总数和费用。`in` 和 `out` 分别表示输入和输出 Token，主模型与 Jev 有共同用量时，`+` 前后分别显示各自的用量。

```bash
python -m stronghold set-secret JEV_API_KEY
JEV_MODE=shadow python -m stronghold probe-jev
python -m stronghold route '700 阿还是拆点灵巧？'
```

运行 `set-secret` 后，等提示出现再粘贴密钥并按 Enter。输入时终端不会显示字符或星号。切到 `JEV_MODE=shadow` 或 `jev` 后可以执行 `probe-jev`。按 Ctrl+C 会取消录入，配置保持原值。

`probe-jev` 直接请求所选服务商，便于核对密钥和分类。`route` 检查机器人分流，允许本地回退。保存密钥后重启 `stronghold serve`。答复所需的技能在提问时从文件读取，编辑正文后下次使用对应技能即可读取新内容。

`JEV_ANALYSIS_FOCUS=true` 可在验证环境试用分阶段计算，默认关闭。Jev 根据本题和必要的上一条提问推荐排名、击杀时间、单段限伤或收益对照所需字段。第一轮集中查缺项，随后按同一口径批量计算，实测后可针对缺项补查和补算。完整证据可用 `read_battle_result` 的 `view=full` 取得。实验沿用现有模型档位、仿真预算和场景验收条件。

通过 OpenRouter 使用 Jev 时，在 `.env` 设置 `JEV_PROVIDER=openrouter`，用 `OPENROUTER_API_KEY_FILE` 指向权限为 `0600` 的单行密钥文件，也可用 `set-secret OPENROUTER_API_KEY` 隐藏输入。`JEV_MODEL` 留空会选择 `jev-1.14`。先验证 `probe-jev` 有真实分类，再切换服务分流模式。 [OpenRouter Jev 接入说明](https://openrouter.ai/docs/guides/community/typesafe-sdk)

TypeSafe 返回 HTTP 451 时，机器人在接下来的 5 分钟内使用本地分流，其间仍可运行 `probe-jev` 手动复测。若有可用的 HTTP(S) 代理，在 `.env` 填写 `JEV_PROXY_URL` 即可让 Jev 走该代理。先用 `probe-jev` 确认实际分类成功，再重启机器人。留空时 Jev 直连。OpenAI 可通过 `OPENAI_PROXY_URL` 设置专用 HTTP(S) 代理，留空时沿用部署机的代理环境变量。

## 切换模型或密钥

OpenAI 可在 `.env` 中设置 `OPENAI_FALLBACK_PROXY_URL`。主线路因连接错误用尽五次重试后，Bot 会使用同一个模型尝试备用代理继续当前请求。后续计算继续走备用代理，下一道题会优先试主线路。最终答复会说明线路切换情况。配置项留空时不启用。认证错误、限流、服务端 HTTP 错误和模型生成超时沿用各自的处理方式。

```bash
# 新部署且尚未有 .env 时，先执行 cp .env.example .env
chmod 600 .env
python -m stronghold probe
python -m stronghold ask '普通和精锐的红蒂 S3 对克莱门莎 S3 怎么对轴？假设每轮弹药用 40 秒。'
```

| 操作 | `.env` 中修改的变量 |
| --- | --- |
| 使用个人模型 | `MODEL_PROVIDER=personal`，通过 `python -m stronghold personal login` 授权 |
| 使用 OpenAI | `MODEL_PROVIDER=openai`，通过 `python -m stronghold set-secret OPENAI_API_KEY` 保存项目密钥 |
| 轮换 OpenAI 项目密钥 | 重跑 `set-secret OPENAI_API_KEY` |
| 改用 DeepSeek | `MODEL_PROVIDER=deepseek`，通过 `set-secret DEEPSEEK_API_KEY` 保存密钥，模型可选择 `deepseek-flash` 或 `deepseek-v4-pro` |

保存 `.env` 后用 `probe` 核实模型，再重启机器人服务加载新配置。默认 OpenAI 请求使用 `gpt-6.2-sol`、`default` 标准档位和 `max` 推理。`probe` 显示实际档位、推理强度及 token 用量。服务日志记录每轮接口、检索命中数、计算次数和答复是否因缺少结果而停下。个人订阅和 API 账单分别管理。 [OpenAI 推理设置](https://developers.openai.com/api/docs/guides/deployment-checklist#set-up-reasoningeffort) · [DeepSeek 模型](https://api-docs.deepseek.com/api/create-chat-completion/)

部署配置集中在权限为 `0600` 的 `.env`。字段见 [.env.example](.env.example)。QQ 密码仅在配置中保存，小号登录仍由本人在 LuckyLillia 面板扫码完成。`bridge-start` 将面板密码和授权令牌同步到 LuckyLillia 要求的本地运行文件，并启动桥接。

## 个人模型

以下两条规则适用于所有开发者、维护者、AI 助手和自动化任务。

1. **与 OpenAI 同等对待。** `personal` 与 `openai` 共用 Bot 的群权限、模型选择、推理和服务档位、路由、资料检索、工具调用、超时及重试规则。不得因使用 `personal` 额外设限、降级、优待或绕过通用规则。调整 OpenAI 的使用规则时，必须同步应用到 `personal`。
2. **严禁查看封装内部。** 只能通过公开的命令和接口使用 `personal`。即使为了开发、测试、排错或审查，也不得打开、搜索或分析封装内部的源码、凭据或运行时状态，不得通过反射、抓包、日志、历史版本或委托他人探查内部实现。排查问题时只核对公开文档、接口输入输出和外层调用逻辑。

登录只建立授权，不会切换任何群的模型。可用型号、服务档位和额度以所选账号实际支持为准。

```bash
python -m stronghold personal login
python -m stronghold personal models
# 将 MODEL 替换为上一步列出的模型标识
python -m stronghold personal probe --model MODEL
python -m stronghold personal ask --model MODEL "10 张里有 2 张目标牌，不放回抽 3 张，至少中一张的概率是多少？"
python -m stronghold personal logout
```

登录时用浏览器打开终端给出的本机地址。远程使用时先以 `ssh -L 1455:127.0.0.1:1455 用户名@主机` 连接本人控制的服务器，再在该终端运行登录命令。端口冲突时可用 `login --port 1456` 并相应调整转发端口。请勿转发登录链接或回调地址。

授权后，服务方会收到本次提问、相关资料和工具结果。凭据保存在 `~/.config/stronghold-protocol-bot/personal/`，仅当前用户可读写。可用 `personal --profile 名称 login` 保存不同工作区的授权，在其他子命令前指定同一配置名。退出会尝试撤销会话并清除本地令牌。用量和连接权限可在账号设置中查看。

`personal ask` 和 `personal probe` 使用常规问答和检测流程，可用 `--model`、`--effort`、`--tier` 临时覆盖。服务器设 `MODEL_PROVIDER=personal` 后，普通 `ask`、`probe`、`route` 和群服务都能使用这份授权。模型、推理和服务档位缺省沿用 OpenAI 的配置，也可单独设置 `PERSONAL_MODEL`、`PERSONAL_REASONING_EFFORT` 和 `PERSONAL_SERVICE_TIER`。`PERSONAL_PROFILE` 指定服务器使用的登录配置，默认 `default`。联网由已有资料模式控制。

完成授权后，用 `/config preset personal` 预览并回复「保存」，即可使用 GPT-6.3 Astra High 标准档。只改本题可用 `/ask -preset personal 你的问题`。

也可以用 `/config model` 选择个人模型，或用 `/ask -provider personal -model sol -reason high 问题` 只切换本题。使用个人模型时，选择 Sol、Astra 或同系列型号会保留当前授权。可用 `-provider openai` 明确选择 API。Python 调用可用 `async with open_personal(PersonalSession(), model) as provider` 获取与现有 `ModelProvider` 兼容的实例，两个名称均可从 `stronghold.personal` 导入。

## 小号接入步骤

1. 在获准使用个人号桥接的环境，把 LuckyLillia 发行包解压到项目的 `.luckylillia`。从授权站获取签名 Token，用 `python -m stronghold set-secret LUCKYLILLIA_AUTH_TOKEN` 隐藏录入。在 `.env` 设置 `QQ_BOT_ID` 后运行 `python -m stronghold bridge-start`。首次登录时，用手机 QQ 小号扫描桥接终端里的二维码。也可以用 `.env` 里的 `LUCKYLILLIA_WEBUI_PASSWORD` 登录 `http://127.0.0.1:3080`，在 NTQQ 面板完成扫码。 [签名授权站](https://auth.luckylillia.com/) · [Linux 安装说明](https://luckylillia.com/guide/choice_install) · [命令行参数](https://luckylillia.com/guide/config)
2. `bridge-start` 安装并启用 LuckyLillia 的 OneBot 11 插件，并从 `.env` 配置 HTTP 服务和 HTTP 上报。手工接入时可按下表核对。 [LuckyLillia 配置说明](https://luckylillia.com/guide/config) · [OneBot HTTP 对接与签名](https://luckylillia.com/guide/develop)

   | 适配器 | 配置 | `.env` |
   | --- | --- | --- |
   | HTTP 服务 | `127.0.0.1:3000`，设置 Token | `ONEBOT_API_URL`、`ONEBOT_API_TOKEN` |
   | HTTP 上报 | `http://127.0.0.1:8080/onebot/v11/events`，设置 Token，消息格式选数组 `array` | `ONEBOT_POST_SECRET` |

3. 把 `.env` 中的 `QQ_GROUP_IDS` 设为允许的数字群号。留空时忽略所有群消息。使用一个上报地址和一个服务进程，每群独立排队。

   ```bash
   tmux -L stronghold-bot new-session -d -s stronghold -c "$PWD" 'exec .venv/bin/python -m stronghold serve --port 8080'
   curl --noproxy '*' -i http://127.0.0.1:8080/healthz
   ```

4. 用群里的另一个账号测试 `@小号 /help` 或 `@小号 /ask 普通克莱门莎 S3 无装备什么时候启动？`。使用 QQ 自带的 @ 功能。普通 @、私聊和其他群消息会直接忽略。有效请求按到达顺序处理。直接开始时发送确认消息，排队时发送排队提示并以此代替开始确认，完成后发送结果。处理期间可用任务编号查询状态。

### 添加独立群

保留原群在 `QQ_GROUP_IDS` 首位。新增群先在私有 `.env` 配置以下两项，将 `G` 替换为群号，`U` 替换为唯一获准调模型的账号。配置后没有接入权限。需要启用时才把新群号追加到 `QQ_GROUP_IDS`，逗号分隔，并在队列空闲时重启。发布私信收件人独立配置。

```dotenv
QQ_GROUP_G_CONFIG_USER_ID=U
QQ_GROUP_G_PRESET=deepseek
```

独立群默认要求真实 @ 和斜杠指令，使用本地资料。默认使用 DeepSeek Flash High。指定账号可用 `/config` 修改本群设置，也可在单题中临时指定模型。其余账号包括群主、群管理员和其他 Bot 管理员均不能调整本群的模型或推理参数。群友可以单题切换引用，查看配置，提交反馈，操作自己的任务。各群共用默认技能和全局别名。独立群仅指定账号可以修改这两项或设置本群别名，原群沿用原管理权限。

每群同时处理一项模型任务，群与群之间可并行。帮助、查状态、配置、别名、切换讨论和重发已存报告等本地操作不占模型队列，队列满时仍然可用。队列、配置对话、计费、任务、反馈和讨论按群隔离。供应商凭据和主机资源共用，各群的配置覆盖分别写入 `QQ_GROUP_G_` 前缀的字段。多个群并行仿真时要按总负载分配各群进程数。服务开关、任务审阅和方法审阅支持 `--group-id G`。可在服务器执行 `bot-control group off --group-id G`、`quality --group-id G`、`methods --pending --group-id G` 或 `feedback list --group-id G`，各命令前加 `.venv/bin/python -m stronghold`。使用前请告知成员，发给 Bot 的问题、答复和反馈会在部署机留存，供后续核查。

默认的 `/ask` 由模型判断是否接续讨论。能独立回答的新题按当前消息和默认设置计算。省略主语、只改条件时，模型会参考当前讨论中的候选问答。需要明确控制范围时，用 `/ask -new` 或 `/follow`。别名、技能偏好和群知识仍然可用。Bot 重启后可继续从 `data/group_memory.sqlite3` 读取问答、任务状态和群知识，路径可由 `STRONGHOLD_GROUP_MEMORY_DB` 覆盖。普通群聊和 QQ 引用原文不采集。群号、QQ 号和答复存档仅保存在本机的私有目录。发送给群成员的 PDF 也会留在 QQ 群文件中。

### 群指令速查

| 指令 | 用途 |
| --- | --- |
| `@小号 /ask 问题` | 查询卫戍资料、计算，或接着本群已有条件追问。 |
| `@小号 /ask 阿能什么情况？` | 看能天使的国服资料卡。池外干员也可查。可接着问 `@小号 /follow 只换成精二60级，攻击差多少？` |
| `@小号 /ask 医疗阿米娅和近卫阿米娅的满级基础攻击、信赖加成都是多少？` | 区分本篇不同形态。查卫戍协议时请写明要看卫戍的阶级、盟约、特质或战斗数值。 |
| `@小号 /ask 三到六本刷到奥术法阵要几次？画张分布图` | 按社区模型比较各本累计出现概率、平均刷数和达到五成、九成把握的刷数。可追问恰好第几刷首次出现，或用 `/appendix` 查指定刷数的数值。 |
| `@小号 /ban` | 同一条消息带一张「确认本局信息」截图，只查禁用。也可等提示后 2 分钟内单发一张图。保留三排图标，可裁掉地图。 |
| `@小号 /ban use` 加一张截图 | 把指令和图放在同一条消息里，识别成功就为自己选局。失败时保留此前的选择。 |
| `@小号 /ban random` | 也可用 `/ban 随机`。从联合终极模拟的 116,424 种组合中等概率抽一局，大小盟约各禁 5 个。每次独立抽取，无需截图，不调用 AI。 |
| `@小号 /ban 抽卡` | 默认十连。也可发 `/ban 抽卡 5`、`/ban 随机 5` 或 `/ban random 5`，一次 1 到 30 组。独立抽取，可能重复。每组只列固定编号、两字代号、四字母短码和角色，不显示禁用名单，不写入最近记录。 |
| `@小号 /ban 101980` | 按编号查询完整禁用名单。编号可带 # 或省略前导零。`#101980`、`莱淬`、`MATK` 对应同一组，提问和追问时也可用 `-ban 101980`。 |
| `@小号 /ban list` | 查本群最近识别或抽到的五组。`/ban 莱淬` 和 `/ban MATK` 可查同一局，`/ban cancel` 取消等图。 |
| `@小号 /ban use MATK` | 为自己在本群选局或换局。也可以引用 Bot 的单局 Ban 结果发 `/ban use`。`/ban current` 查看，`/ban clear` 清除。 |
| `@小号 /ask -局 已有角峰和锏，空六格，能开哪些六加三？` | 加 `-局` 才使用个人选择。可问 `/follow -局 想开六谢三卡，没拿到魔王怎么办？`。需要独立问题可和 `-new` 一起用。 |
| `@小号 /team save 雪队 角峰 锏 耶拉 灵知 野鬃` | 在本群为自己保存名单。用 `/team list` 查队名，`/team show 雪队` 看成员。命令和回复在群内可见。 |
| `@小号 /ask -队 雪队 -对照 炎队 第五轮各守一路，联防后各扣几血？` | 一次带入自己的两份存档。顺序为甲、乙，也可以只比较两套阵容。`-换` 只改本题甲队。 |
| `@小号 /ask -队 雪队 第14轮，队友能算780层，我手上有初雪和魔王，只换一人还差几层进隐藏？` | 报准备前各盟约层数或带棋盘码。可以指定保留谁，比较[能计入的层数](docs/calculation-methods.md#领袖前只换一人能凑够层数吗)。 |
| `@小号 /ask -合战 乌,炎队 第14轮矩兽接胄，共3血，塔露拉带哪个技能能两轮都过？` | 带入剩余生命和跨轮层数，同一局从首战接着打。也可分算六种隐藏。[查看两轮结果](docs/calculation-methods.md#打完矩兽还够打穿隐藏吗) |
| `@小号 /ask -配对 雪,火,盾 第14轮矩兽，共24血，谁落单最危险？` | 配对还没揭晓时，列二至四队和一位领袖，试遍分场和左右。[查看落单和换边结果](docs/calculation-methods.md#配对还没揭晓谁落单最危险) |
| `@小号 /ask -合战 雪,火/盾 第14轮矩兽，共40血，两场各扣几血，能进隐藏吗？` | 按已知配对填，逗号分左右，斜杠分场。二至四队可带队名或短码。[查看技能选择与隐藏门槛](docs/calculation-methods.md#两个人各剩一血能进隐藏吗) |
| `@小号 /ask -联防 乌,炎队 第13轮各剩3血，守完原盘接着打矩兽。甲左乙右，能进隐藏吗？` | 同一局从守线打到领袖战，只有存活的队伍带着余血接着打。[用两份棋盘码试算](docs/calculation-methods.md#守完第13轮接着打领袖) |
| `@小号 /ask -联防 雪,火,盾,火 第5轮图04，甲和丙各2血。丁多上折桠能保住两人吗？` | 按座次填二至四队。可混用自己的队名、队伍码和同图棋盘码。[查看试打条件与结果](docs/calculation-methods.md#四人联防谁先接怪) |
| `@小号 /ask 第3轮图04，烈夏赫拉格第三个带折桠还是乌啾？乌萨斯30层，想零漏又追到37层。` | 同一路换人试打，核对战中、结算和下次休整的层数。也可以用 `-队` 和 `-对照` 直接带入存档。 |
| `@小号 /ask 晋升三选一锏、逻各斯、夕，店里锏、真理、魔王。真理对子，手牌空1格，6块留1块，锏和魔王都要，先领还是先买？` | [晋升奖励先领还是先买](docs/calculation-methods.md#晋升奖励先领还是先买)，看手牌空位、合成和留钱。 |
| `@小号 /ask -队 棋盘码 锏和角峰各有一张空装手牌，店里都有第三张。手牌满，一份拟态，怎么对调装备最省？` | [不卖人怎么对调装备](docs/calculation-methods.md#不卖人怎么对调装备)，看拟态给谁、买哪张、暂存的装备何时能穿。 |
| `@小号 /ask -队 棋盘码 第5轮凯瑟琳两个支援装置朝谁？来得及放一个先放哪个？` | [试召唤物的位置和方向](docs/calculation-methods.md#召唤物放哪格朝哪边)，跟不手摆比较。也能只试你点名的摆法。 |
| `@小号 /ask -队 棋盘码 第5轮飞行、隐匿、复苏各试2场，只动锏，每场最多漏7只。提前放哪？` | 比较[几种来敌能不能共用一套站位](docs/calculation-methods.md#几种来敌能不能共用一套站位)。还可以只看原位，或看清来敌后另选位置。 |
| `@小号 /ask -队 棋盘码 第5轮6块想留3块，店里初雪、哈洛德、真理和魔王，买谁放哪？` | 比较不买和[买一个新人上空格](docs/calculation-methods.md#这一排买谁能守住)。可指定朝向、每场最多漏几只和本轮要留的钱。 |
| `@小号 /ask -队 棋盘码 第5轮，炎国短刀和可靠怀表分给谁？试3场，每场最多漏9只，能留一件吗？` | 只穿空位，保留原装。对比[集中、分穿和只穿一件](docs/calculation-methods.md#手里的装备给谁能少漏)，可指定人选。 |
| `@小号 /ask -队 棋盘码 第5轮复苏、特异、折射各试2场，金炎国短刀和金可靠怀表先穿一件，看怪再穿另一件，每场能压到8漏以内吗？` | [不知道来敌时先穿哪件](docs/calculation-methods.md#不知道来敌时先穿哪件)，比较提前定好、先穿一件和看清来敌再穿。 |
| `@小号 /team map 05 棋盘码 C4` | 把原盘搬到图 05，给 C4 留空。先少挪人，再少挪格。末尾加 `第2种` 可换一个并列摆法，不调用 AI。 |
| `@小号 /ask -队 棋盘码 换到图06，最近的摆法里，第四轮哪种漏得少？` | 带原码，比较换图或原图腾格后的全部最近摆法。[查看可复制的换图和腾格示例](docs/calculation-methods.md#换图或腾格后怎么摆) |
| `@小号 /team diff 甲棋盘码 乙棋盘码` | 看同图同队两盘的差异。末尾加 `装备` 就只把乙盘的装备抄到甲盘，生成新码，不调用 AI。 |
| `@小号 /ask -队 甲棋盘码 -对照 乙棋盘码,丙棋盘码 第5轮飞行、隐匿、复苏，照抄哪盘最稳？每场最多漏9只，至少存几张盘？` | [几张盘怎么选](docs/calculation-methods.md#几张盘怎么选)。同图能比不同阵容，也能试每盘只转一人。 |
| `@小号 /ask -队 甲棋盘码 -对照 乙棋盘码 第五轮，换装和转向只抄哪项就能少漏？` | 同一批种子试遍各类改动。[查看两盘对照和可复制的码](docs/calculation-methods.md#两张棋盘只抄哪项就够) |
| `@小号 /team board 04 雪队 C5 B4左*S3 D2 B2 C7` | 按雪队的名单顺序生成[棋盘码](docs/ban-pool.md#分享站位)。只发 `/team board 04` 就能查可用格。 |
| `@小号 /team board B1.ARZBMAECBQPGKHAAKEFAA7YYADHXK 锏=金精准狙击镜+可靠怀表 谢拉格=190` | 给原盘[加装备和层数](docs/ban-pool.md#带装备和层数分享棋盘)。新码后加 `B4.1=炎国短刀` 只换第一件。 |
| `@小号 /ask -队 B1.ARZBMEECBQPGKHAQKEFBA7YYCDTSY 第4轮只转锏，种子1到3，怎么不漏？` | 这盘把 B4 的精锐锏从朝左改朝下，三场都守住。也可以指定最多两人[一起转向](docs/calculation-methods.md#不挪格子只改朝向)。 |
| `@小号 /team share 雪队` | 生成只含干员名单的队伍码，其他人能用它算题或另存。原队之后换人不会影响这份名单。 |
| `@小号 /ask -队 T1.OJSU6NY -对照 T1.B57YESI 乙手里有魔王，给精锐锏装信标，怎么让乙收到？` | 甲乙各 2 分。让乙先上魔王，计数变成 4 分。装信标后可换回。见[分享队伍和信标](docs/ban-pool.md#分享队伍和信标)。 |
| `@小号 /ask -局 -队 雪队 -对照 雪队 两边都要六谢三卡，甲空两格乙空三格，最后一张魔王让给谁？` | 两队一起算补位。两人的已有名单不同也可以用不同队名或队伍码。 |
| `@小号 /team cover 2 雪队` | 开局前保留雪队，从自己的存档里找一支不容易一起被禁的备队。省略队名就从所有常驻队伍选。 |
| `@小号 /team bench 雪队 1` | 只练一个替补，看谁能补回最多开局，并保住原来的核心盟约档位。 |
| `@小号 /team check` | 选局后看哪些常用队能从零买齐。用 `/team check 雪队 5` 看五本缺谁、能否换人保住核心盟约档位。 |
| `@小号 /ask -队 雪队 -换 灵知=初雪 -局 六谢三卡空两格补谁？` | 这次按初雪算，保存的队伍仍有灵知。要改存档用 `/team swap 雪队 灵知 初雪`。详见[个人队伍](docs/ban-pool.md#个人队伍)。 |
| `@小号 /ask -局 三本12块，升本3块，还有一次免费刷。初雪和灵知都要，先升还是先刷？` | 可以报眼前的牌、最多升到几本和要留的钱。[比较先刷、先买和先升本](docs/calculation-methods.md#先刷还是先升本)。 |
| `@小号 /ask -局 -队 雪队 六本十块，两格开六谢三卡，这排有初雪，先买还是刷掉？` | 自动找出能开约的搭配，比较买下和跳过后本轮买齐的机会。 |
| `@小号 /ask -局 六本十块，初雪和哈洛德能买到任一张就停，够八成吗？` | 计算刷新和买牌的合计预算。可追加免费刷新次数和队友已拿的份数。 |
| `@小号 /ask -局 六本10块首选初雪，哈洛德、雪猎、极光也行。想八成能买到一个，第几排开始收替补？` | [先追首选还是收替补](docs/ban-pool.md#第几排开始收替补)，也可以报眼前已经亮出的牌，比较拿首选、拿替补和空手的机会。 |
| `@小号 /ask -局 我有角峰对子和一张野鬃，队友反过来。都是一本各4块，互相卡着的牌什么时候卖？` | 比较先卖、等先手买完再卖和看到牌再卖补钱。[查看两人都升精的机会](docs/ban-pool.md#互相卡牌什么时候卖) |
| `@小号 /ask -局 双方六本都要魔王，还剩1份，我有4块已经看到了，队友10块没见到，要等他刷吗？` | [最后一张等不等队友](docs/ban-pool.md#最后一张等不等队友)。可直接报剩余份数、当前商店人选和两个人的替代选择。 |
| `@小号 /ask -局 我收初雪或哈洛德，队友只收初雪。都是六本十块，谁先刷更容易都买到？` | 比较两种先后顺序，给出同排刷到两张时的选择。双方分别买到一张就停。 |
| `@小号 /ask 终极第6轮四本10块，升本要7块。第9轮开店要到六本再买4费，现在能刷几次？` | 本轮先升五本，还能刷3次。第8轮花11块到六本。也能问[有利滚利时能不能晚升](docs/calculation-methods.md#哪轮升本)。 |
| `@小号 /ask 场上初始锏戴金镜和怀表，手里还有一张空装初始锏。手牌满了，买第三张还是用拟态物质？` | 给手里的锏用拟态，三合一后把金镜、怀表穿回去。还可以比较[普通和金博士投影](docs/calculation-methods.md#对子怎么升精锐)。 |
| `@小号 /ask 维多利亚已激活24层，普通慕斯在场。点准备会合走身上的加速锤吗？` | 这场还能戴。按社区引擎五款均可发估算，进入下轮有 20% 的机会合走，记得重穿。 |
| `@小号 /ask 第13轮白铁戴球，狙击镜和可靠怀表都想升金，镜子急用。怎么排？` | 这轮穿镜子，第14轮取回金镜再穿怀表，第15轮取回金怀表。也能问[装备满了要腾几格](docs/calculation-methods.md#白铁和维多利亚的装备)。 |
| `@小号 /ask 角峰戴天马之盔，另有一盔一枪可拿。怎么给锏天马之耀，角峰还不用补穿？` | 先拿备用盔再拿枪，按社区引擎优先消耗闲置件。也可以指定必选一件、允许跳过或固定顺序。 |
| `@小号 /ask -ban 莱淬 四本还剩哪些人？` | 首字代表核心禁用，次字代表附加禁用。例如“莱淬”对应出池的克莱门莎、淬羽赫默。借字组会单列实际出池示例。 |
| `@小号 /follow -ban MATK 五本呢` | 两字代号和四字母短码可以互换。代号随任务续算保留。省略时由模型按上下文判断，不自动选最近的记录。 |
| `@小号 /ask -new 雪猎400谢400精准会限伤吗` | 只处理这道新题，忽略引用和旧问答，不切换群讨论，也不会停掉正在算的题。 |
| `@小号 /follow 那只降精准呢` | 默认接自己在本次讨论的上一题。上一题还在排队、计算或发送时，按收到追问时已有的题设重新计算。指定任务号或引用时，优先接指定的题目。 |
| `@小号 /follow T82 同一局，那五本呢？` | 用任务号接着问同一讨论里的群友。已答任务和直接引用答复一样能找回前题条件，并按本轮要求重算。任务号和引用指向不同题时会先请你选一道。 |
| `@小号 /follow 答复 #47 防御改成500呢` | 追问指定的答复。也可直接引用群内 Bot 答复并输入 `/follow 防御改成500呢`。 |
| `@小号 /ask 问题 -reason high` | 本次提问的主模型用指定推理强度。参数也可放在问题前。 |
| `@小号 /alias 雅雅` | 查简称对应的干员。省略关键词列出别名及作用范围。 |
| `@小号 /alias -set 雅雅 霍尔海雅` | 群主、群管理员或 Bot 管理员可添加、覆盖全局映射。 |
| `@小号 /aliasset 雅雅 霍尔海雅` | 全局别名设置的快捷写法，同样支持 `-group`。 |
| `@小号 /alias -set -group 雅雅 霍尔海雅` | 设置仅在本群生效的映射。 |
| `@小号 /yes` | 确认自己五分钟内发起的别名更新。 |
| `@小号 /yes 2`、`@小号 /no` | 选第二项或取消本次别名更新。编号从 1 开始。 |
| `@小号 /alias -del 雅雅` | 删除全局设置。 |
| `@小号 /alias -del -group 雅雅` | 删除本群设置，恢复全局或内置映射。 |
| `@小号 /skill 红蒂` | 查看干员的全局默认技能与备选。省略干员时列出共享设置。 |
| `@小号 /skill -set 红蒂 S3 S2` | 群主、群管理员或 Bot 管理员可设置。第一项是默认，其余是备选。 |
| `@小号 /skill -del 红蒂` | 清除该干员的全局技能偏好。 |
| `@小号 /feedback -id 答复编号 评价` | 为指定答复提交一条待人工审阅的反馈，也可直接引用该答复。 |
| `@小号 /memory 知识、条件和来源` | 整理并写入本群知识库。群贡献带原文、来源和待核验状态，供后续查阅。 |
| `@小号 /memory -list` | 看最近的群知识，可附关键词或 `-id 编号`。 |
| `@小号 /memory -forget 编号` | 提交人或群主、管理员可以删除对应条目。 |
| `@小号 /new` | 群主或管理员开启新的共享讨论，旧问答留档，所有群知识继续可检索。 |
| `@小号 /sessions` | 查看当前讨论及各段的编号和首题。用 `-before 编号` 查看更早的讨论。 |
| `@小号 /resume -id 编号` | 群主或管理员切回指定讨论。之后全群的 `/ask` 沿用所选讨论的问答。 |
| `@小号 /cancel` | 停止当前请求。引用原提问或确认消息可指定任务。 |
| `@小号 /cancel T82` | 取消运行中或排队中的指定任务，也可写成 `/cancel -task T82`。 |
| `@小号 /status -task T82` | 查看指定任务的状态和累计估算费用。 |
| `@小号 /resume -task T82` | 继续处理指定任务，可能再次调用模型并产生费用。 |
| `@小号 /resend -task T82` | 重发该任务已保存的答复，适用于答复发送失败或需要再次查看。 |
| `@小号 /appendix -task T82 -v 1` | 调阅第 1 版的实验明细，不重算、不调用模型。答复带有明细入口时，即使整理结论超时，也可以查已存的表。 |
| `@小号 /appendix -task T82 -v 1 -p 2` | 取第 1 版长试算表的第 2 份。引用原答复时可只写 `/appendix -p 2`。 |
| `@小号 /config` | 查看生效的模型、模式和仿真进程数。群主、Bot 管理员及 `QQ_CONFIG_USER_IDS` 内的账号可修改。 |
| `@小号 /status` | 查看队列和工作模式。群内戳一戳 Bot 也可查看任务进度。 |
| `@小号 /help` | 打开一张入门图，查看提问示例、常用指令和分类入口。 |
| `@小号 /help -task`、`@小号 /help cancel` 或 `@小号 /help -cancel` | 查看排队规则和取消、查进度、续算、重发的用法。 |
| `@小号 /help -ask`、`-feedback`、`-memory`、`-alias`、`-skill`、`-session` | 查看各功能的用法和权限。 |
| `@小号 /help -admin`、`@小号 /help -all` | 查看管理配置或完整指令手册。 |

帮助用当前群的 `command_scheme` 生成，推荐用 `-` 开头标出选项。旧的指令写法仍可使用。提问和反馈中若要原样写选项名，可写在独立的 `--` 后面。管理员手册由命令登记表生成，任何群成员可查阅。

任务编号以 `T` 开头。查看状态、续算和重发也可省略编号，用 QQ 回复功能引用原提问、开始处理消息或答复。任务仅限发起人在本群操作，管理员可操作本群任务。继续处理与重发答复是不同操作，前者重新安排分析并可能增加费用，后者使用已保存的答复。重发前可先查看任务状态，避免重复发送。`/resume -id` 管理共享讨论，继续按原方式使用。

群友可以引用共享答复发送 `/appendix`。长试算表每份最多 128 项，按提示取下一份。旧答复只提供当时已存的明细。图片或文件明确发不出时，Bot 会尽量把所选的试算表改用文字发出。

也可以直接引用带消息号的明细。发 `/appendix -p 2` 会调出同一版的第二份。发 `/ask 只把预算改成 59 点呢？` 会接着原题重新研究，按已确认的更正处理，可能产生模型费用。文件没有返回消息号时，用文件中的完整指令或引用原答复。

试算表按条件列出指标、数值和单位。同一条件下同一指标和单位出现不同结果时会略去争议项。试算取决于采用的假设，战斗实测另按引擎记录核验。

同群的提问和需要模型整理的群知识按 QQ 消息发送时间排队。缺少有效时间时使用 Bot 收到消息的时间，相同时间按接收顺序处理。迟到的消息只影响等待中的顺序。重启保留队列顺序，手动续算按续算指令的发送时间排队。

普通群员可以取消自己的任务，有本群任务管理权限的账号也可以取消其他人的任务。取消不会撤回已经发出的消息或退回已产生的费用，进入答复发送阶段后不能取消。已取消的提问不会在重启后自动继续，需要时用 `/resume -task T82` 手动续算。

在群里戳一戳机器人，可以查看自己正在进行或排队的任务。如果自己没有在途任务，可以查看本群当前运行任务的进度，回复不会包含他人的题目。状态包括阶段、当前轮次、已完成轮数、工具调用次数以及本轮和总耗时。没有在途任务时会提示空闲。同一人 5 秒内连续戳只回复一次。总耗时含本次排队时间，续算从本次提交起计。

任务数据库和任务文件均包含私有群数据。默认群会话和任务记录存放在 `data/group_memory.sqlite3`，任务文件存放在其旁的 `data/group_memory.sqlite3.tasks/`。自定义群记忆数据库路径时，任务目录也随之位于数据库旁边。备份或迁移需同时保存数据库及任务目录，并保证两者取自一致状态。建议停止 Bot 后复制，或使用 SQLite 的一致性备份方式并核对对应任务文件。备份不得发布到公开仓库或其他公开位置。

在允许的群内，`QQ_BOT_ADMIN_IDS` 中的账号可以用 `/bot -status` 查看服务状态，用 `/bot -group off` 或 `/bot -group on` 控制本群，用 `/bot -all off` 或 `/bot -all on` 控制整个 Bot。这些指令也会跟随当前指令方案。暂停后管理员仍能查询和恢复服务。已开始的请求可以完成，排队和暂停期间的新请求会跳过。

部署者也能在服务器终端执行 `.venv/bin/python -m stronghold bot-control status` 查看状态。将 `status` 换成 `group off`、`group on`、`all off` 或 `all on` 即可切换对应开关。QQ群和终端使用同一份持久化状态，修改立即生效。恢复全局开关后，本群仍按自己的开关接收指令。

别名存在 `data/group_memory.sqlite3`。默认设置全局生效，显式加 `-group` 才仅在本群生效，本群设置优先。程序按别名查表和建模，主模型也可调用 `lookup_operator_alias`。别名可指向资料库中的干员、装备、盟约和策略。`/alias -set 海雅 雅雅` 直接保存正式名「霍尔海雅」，写成 `/alias -set 海雅 霍尔海娅` 时先回复 `/yes` 确认。

`/alias -set 申请 二重奏` 将「申请」指向二重奏（头像复奏）。策略默认支持按指令名或头像名查询，也可明确写「复奏策略」。目标只填「复奏」时，会分别列出同名干员和策略供选择。

默认技能存在群记忆数据库，所有服务群共用。升级时自动迁移旧设置，有冲突时优先采用首个服务群的设置。若仅其他群之间存在冲突，则在旧表保留原始数据，待重新设置。卫戍查表和战斗实验会在省略技能时采用这项设置，点名技能的提问和追问优先使用玩家指定的技能。干员名可用已有别名。像 `/ask 红蒂只带 S2，能覆盖克莱门莎多久？` 这样的单次指定适用于当前分析。

维护别名可用正式名、已有别名、名称片段、同音、单处错漏字、全拼或拼音首字母。目标为盟约且有只带该盟约的干员时，将同时列出盟约与干员。一个待确认候选时，发起人五分钟内回复 `/yes` 保存。多个候选时用 `/yes 2` 等指令按编号选择，用 `/no` 取消。用 `/alias 帕拉` 可以查看候选和匹配依据。提问也能使用唯一匹配的全拼或拼音首字母，如 `/ask yxjc带几技能？`。拼音由本机 Python 生成。 [pypinyin](https://pypi.org/project/pypinyin/0.55.0/)

提问时可以连写干员的盟约，例如 `/ask 不屈乌萨斯的特质是什么？` 指折桠。用 `/alias 不屈乌萨斯` 可看当前版本的候选。多个干员拥有同一组合时，填正式名或给出足以区分的条件。

单次提问支持 `-preset`、`-provider`、`-model`、`-reason`、`-thinking`、`-tier` 和 `-citations`，可放在正文前后。单项参数覆盖预设。显式设置会随任务续算保留，下条新问题恢复群默认配置。要把参数原样写进问题，用 `--` 分隔。

| 示例 | 本题使用的设置 |
|---|---|
| `/ask -preset astra 比较两套阵容的累计伤害` | 本题用 GPT-6.3 Astra High，费用高于 Sol |
| `/ask -preset ds 四本还有哪些人？` | 本题用 DeepSeek Flash High |
| `/ask -model sol -reason high -citations on 空弦的伤害怎么算？` | Sol High 并显示引用 |
| `/ask 比一下两种装备 -model pro -thinking off` | DeepSeek V4 Pro 关闭思考 |
| `/ask -provider openai -tier default 比一下两种装备` | 使用已配置的 OpenAI 型号及标准服务档 |

型号可写 `astra`、`sol`、`terra`、`luna`、`flash`、`pro` 或对应的完整 ID，会自动选供应商。只改型号会保留原来的 Jev 设置。切换整条请求的供应商可用下方预设。

### 答复反馈和人工审阅

[错题本](docs/mistake-notebook.md)记录容易漏查的机制和复核方法。用 `.venv/bin/python -m stronghold lessons` 查看正式条目，用 `lessons --match "哪些人可以叠奇迹"` 离线预览。

从答复底部取编号，例如 `@小号 /feedback -id 42 这题默认应该比较 6 叙＋3 副盟约`。也可以用 QQ 的回复功能引用机器人那条答复，再输入 `@小号 /feedback 评价`。省略编号和引用时，反馈会绑定当前讨论中你最近一次收到的答复。

反馈和原问答保存在部署机的群会话数据库。提交后 48 小时内，仍待处理的反馈可作为同一讨论中相关追问的待核线索。反馈命令只登记原文，不调用模型。正式资料库、技能和领域经验库由维护者手动更新。

在部署机上用与 Bot 相同的环境和数据库路径审阅。列表中的 `id` 是反馈编号，`exchange_id` 是答复编号。

```bash
.venv/bin/python -m stronghold feedback list
.venv/bin/python -m stronghold feedback list --status all --limit 30 --before 100
.venv/bin/python -m stronghold feedback show 7
.venv/bin/python -m stronghold feedback resolve 7 --note '已人工补进领域经验库，保留适用条件'
.venv/bin/python -m stronghold feedback dismiss 8 --note '该条反馈与本题版本不符'
```

`list` 默认显示待处理反馈，`show` 显示原问题、答复和评价。核实后，可以把有适用条件的实战经验手动补入本机的 `data/domain-priors.local.json`，再将待办标记为已处理。关闭或结案后，审阅备注留在本机，反馈停止进入后续追问的上下文。

### 群内运行配置

#### 预设和 JSON

发 `/config preset` 选择预设，或直接用下表中的指令预览。回复「保存」后从下一次请求生效。只改一道题可用 `/ask -preset ds 你的问题`，也可用 `sol`、`deepseek`、`astra` 或 `personal`。`/config` 显示当前模型档位，单独修改参数后若不匹配任何一档则显示「自定义」。

| 档位 | 预览指令 | 预设名 | 主模型 | 推理 | 服务档 |
|---|---|---|---|---|---|
| Sol | `/config sol` | `sol` | GPT-6.2 Sol | High | 标准 |
| 全 DeepSeek | `/config ds` | `deepseek` | DeepSeek Flash | High，开启思考 | 不适用 |
| Astra | `/config astra` | `astra` | GPT-6.3 Astra | High | 标准 |
| 个人模型 | `/config personal` | `personal` | GPT-6.3 Astra | High | 标准 |

选择预设后，分流与答题使用同一模型，关闭 Jev 技能识别。资料模式、仿真进程数、引用、图片上限和群指令方案保持原值。所有预设都支持临时覆盖，例如 `/ask -preset sol -reason max 你的问题`。其他模型仍可通过 `-model` 单独指定。


1. 发 `/config export` 备份当前生效的菜单设置。导出内容不包含凭据。
2. 发 `/config prompt` 复制[配置提示词](docs/config-prompt.txt)，填入需求后交给 AI 生成 JSON。可附上导出的配置供参考。
3. 发 `/config import`，再粘贴 JSON，核对后回复「保存」。也能用 `/config {"preset":"openai","citations":"on"}` 直接预览。
4. 确定要直接生效时，用 `/config apply {"preset":"deepseek","workers":4,"image_limit":2}`。未指定的字段沿用原值。同一批设置一起校验、保存，失败时沿用旧设置。

#### 逐项修改

发 `/config` 查看当前设置并选择要改的项目，或发 `/config model` 直接设置主模型。按提示依次选供应商、完整型号和推理档位。例如依次回复 `OpenAI`、`GPT-6.2 Sol`、`high`，每步也能用编号。预览无误后回复「保存」一起生效。可随时回复「返回」或「取消」，5 分钟无操作自动退出。需要 @ 的群请引用最新菜单回复或 @Bot 后输入选项。

也可以发 `/config openai/gpt/6.2/sol/high` 直接预览，或发 `/config -reasoning` 只选推理档位。DeepSeek 在模型向导里选择档位时会开启思考。用 `/help -config` 查看操作示例和常用型号，用 `/help -admin` 查看全部参数、可选值和默认值。下表中带值的单项指令会直接保存。

指令按 `QQ_COMMAND_SCHEME` 写法发送。上表使用默认的 `slash_mention` 方案示例。修改配置不用等模型回答。正在处理的请求沿用原设置，之后开始的请求使用新设置。配置写入本机 `.env`。收到切换成功的回复后，按新方案发送后续指令。凭据继续用部署机的 `set-secret` 管理。由启动环境固定的字段应在部署端变更。

在 `.env` 的 `QQ_BOT_ADMIN_IDS` 填入用逗号分隔的数字 QQ 号并重启 Bot。这些账号可用 `/config` 修改配置，用 `/new` 和 `/resume` 管理讨论，也可通过 `/memory -forget` 删除本群投稿。`QQ_CONFIG_USER_IDS` 用于单独委派配置修改权限。

| 示例 | 配置内容 |
| --- | --- |
| `/config -workers 32` | 仿真进程数，范围 1–64，受 CPU 配额限制。1 为串行。 |
| `/config -provider deepseek` | 切换至已有密钥的 OpenAI 或 DeepSeek。 |
| `/config -model gpt-6.2-sol` | 修改当前供应商的模型。 |
| `/config -reasoning high` | 修改推理档位。 |
| `/config -tier default`、`/config -thinking on` | 设置 OpenAI 服务档位或 DeepSeek 思考开关。 |
| `/config -mode local` | 选择本地资料模式。用 `online` 开启部署允许的联网资料工具。 |
| `/config -jev shadow` | 选择 `model`、`local`、`shadow` 或 `jev` 分流。 |
| `/config -image_limit 2` | 设置单条消息的报告图片上限，范围 1–6，默认 2。超过上限改发 PDF。 |
| `/config -citations on` | 显示数值答复的来源，默认关闭。用 `off` 隐藏。资料检索和计算继续保留来源。 |
| `/config -command_scheme slash_direct` | 切换指令前缀和 @ 要求，用下表中的方案名。用切换前的方案发送。 |

| 方案 | 场景 | 提问示例 |
| --- | --- | --- |
| `slash_direct` | 小群 | `/ask 问题` |
| `slash_mention` | 大群或默认部署 | `@小号 /ask 问题` |
| `hash_direct` | 已有斜杠机器人 | `#ask 问题` |
| `hash_mention` | 多机器人且需要点名 | `@小号 #ask 问题` |

直接输入的方案也接受 @ 本 Bot。群里明确 @ 其他账号时，Bot 等待自己的 @。四套方案只在配置的一个群里处理已识别的指令。用当前方案的帮助指令查看完整参数。

报告先给结论，最后一页底部显示耗时和费用。指标、图表、对照表和引用取自本地计算结果或资料。模型可以安排组件顺序并撰写说明。数值报告和帮助使用相同的投递规则。

- 默认 1–2 页合成一条普通图片消息，图片合计不超过 4 MiB。管理员可用 `/config -image_limit 2` 调整页数，也可在部署时设置 `QQ_REPORT_IMAGE_LIMIT`。
- 3 页起或图片合计超出大小限制，直接上传一份 PDF。使用 QQ 群文件功能，需允许机器人上传且群空间充足。正常生成的 PDF 可选中文字。若 QQ 明确拒收图片，或回查发现少图且已成功撤回，任务会改发原图片组成的 PDF。
- 上传前先保存任务报告。QQ 发送超时后先在后台核对回执，约两分钟后仍未确认才提示，期间不重复发送。送达情况不明确时，`/resume -task T1` 会先核对消息记录，避免重复发送。确认需要新副本时用 `/resend -task T1`。把 T1 换成自己的任务号。已存的报告可以直接重发，无需再调用模型。

数值报告逻辑宽度为 650px。固定 HTML 模板转义模型文字后，Playwright 使用离线 Chromium 以两倍分辨率截图，或按页面实际高度打印 PDF。部署机需安装系统简体中文字体（例如 Noto Sans CJK SC）和提供 `/usr/bin/pdfunite` 的 `poppler-utils`，用 `python -m playwright install --only-shell chromium` 安装浏览器。详见 [Playwright 截图](https://playwright.dev/python/docs/screenshots) 和 [LuckyLillia 群文件上传](https://api.luckylillia.com/api-391181762)。

整题所有主模型请求累计等待上限为三十分钟。查库、仿真、排队和排版在模型计时范围外。群回复末尾汇总本条耗时、模型 API 请求次数和已返回的 token 用量。`gpt-6.3-astra`、`gpt-6.2-sol`、`gpt-6.1-terra` 和 `gpt-6-luna` 的标准档与 Fast 档按公开费率估算美元模型费用，缓存命中、缓存写入按返回的用量计价，推理 token 已包含在输出内。发生超时、API 错误或缺少用量时，页脚标明原因与已计入费用的小计。项目实扣金额以 OpenAI 平台的 Spend 为准。 [OpenAI 计价](https://developers.openai.com/api/docs/pricing) · [Astra 模型规格](https://developers.openai.com/api/docs/models/gpt-6.3-astra) · [Sol 模型价格](https://developers.openai.com/api/docs/models/gpt-6.2-sol) · [Terra 模型价格](https://developers.openai.com/api/docs/models/gpt-6.1-terra) · [API 账单](https://help.openai.com/en/articles/10478918-reviewing-api-usage-and-costs)

OpenAI 每轮最多允许 271,999 个输入 Token。短文本请求先在本地按完整 UTF-8 字节数筛查，包含提示词、上下文、工具定义和回传结果。加上格式余量后超过上限的四分之三，或包含非文本输入、内置工具等内容时，调用官方接口精确计数。超过上限时报告这一轮的实际输入量，并保留已完成的计算。Sol 的单轮主回答输出最多 64,000 Token。DeepSeek 单轮先允许 98,304 Token，因输出额度截断时可重试至 196,608 Token。输出额度包含推理 Token。 [OpenAI 输入计数](https://developers.openai.com/api/docs/guides/token-counting) · [Sol 模型规格](https://developers.openai.com/api/docs/models/gpt-6.2-sol) · [DeepSeek 模型规格](https://api-docs.deepseek.com/api/list-models/)

OpenAI 和 DeepSeek 遇到连接异常、限流或服务端临时错误时，每次主模型调用最多重试五次。DeepSeek 非流式对话即使返回 HTTP 200，空白响应或残缺 JSON 也纳入同一个重试额度。重试也使用整题的模型等待预算，记入 API 尝试次数。费用按已返回的用量估算。DeepSeek 按账号结算币种、北京时间峰谷时段，以及缓存命中、未命中和输出 Token 分别计价。`DEEPSEEK_BILLING_CURRENCY` 可设为 `CNY` 或 `USD`，默认为 `USD`。 [DeepSeek 官方定价](https://api-docs.deepseek.com/zh-cn/quick_start/pricing/)

页脚按群分别列出 OpenAI 美元估算、DeepSeek 人民币折算及已计价的 Jev 美元估算。更换 OpenAI 付费账号时，停服后可用 GroupMemory.archive_openai 传入唯一的非敏感账期名称，归档各群 OpenAI 累计并从零开始，保留其他供应商金额、历史调用统计和任务明细。账本保存在群记忆 SQLite 中，Bot 重启或切换讨论后继续累计。Jev 优先使用 OpenRouter 随响应返回的扣费金额，也可以用已知模型的公开费率和计费用量估算。Jev 1.13 和 1.14 的公开费率为每百万输入 Token US$0.042，输出免费。缺少用量或价格的调用仍计入调用次数，不能计入已知金额。 [TypeSafe 模型费率](https://docs.typesafe.ai/models) · [OpenRouter 用量说明](https://openrouter.ai/docs/guides/features/decisions)

逐笔核对费用时，把 `STRONGHOLD_BILLING_DB` 指向独立的私有 SQLite 文件。配置生效后，Bot、探测和使用本项目客户端的付费验收都会记录每次尝试，包括取消、重试和失败。记录只含计费信息、任务号和响应标识，不存问题、答复和密钥。群累计只计该群的请求。群外测试和其他群分开汇总。OpenAI 内置搜索另计成功搜索次数，DeepSeek 独立文本搜索按成功请求计费。只有日账单而没有逐次用量时，保留待核次数，不能由日总额推断某个请求的扣款。

本机运行 `.venv/bin/python -m stronghold.billing` 查看各群合计、群外费用和最近已导入的服务商账单。导入时追加 `--openai <费用CSV>` 或 `--deepseek <用量ZIP>`。使用同一账号完整的自然日导出，OpenAI 用 UTC 美元日账单，DeepSeek 用北京时间人民币账单。DeepSeek 会交叉核对单价乘用量和扣款。重复导入相同日期会覆盖该日金额，不会重复累计。导出表和私有账本请放在 `private/billing/` 下。导入不修改群内金额。比较两个数字前请核对覆盖日期和付费账号。

页脚的美元和人民币费用都保留两位小数。需要折算时采用 2026 年 12 月 10 日的参考中间价 6.7053，按原始金额折算后再四舍五入到分。 [国家外汇管理局人民币汇率中间价](https://www.safe.gov.cn/AppStructured/hlw/RMBQuery.do?COLLCC=1275801109)

QQ 提问默认发送开始确认和最终结果。需要排队时，排队提示代替开始确认。开始回答后，每 3 分钟自动发送一次与戳一戳相同的文字进度，直到进入结果发送阶段。排队、空闲和服务关闭期间不自动播报。处理中可发送 `/status -task T82` 查看任务状态，也可引用任务提问或确认消息并省略编号。进度播报不调用模型。问题分流仍按当前配置运行，可能调用模型并产生费用。

群记忆 SQLite 中的 `group_answer_traces` 保留每群最近 100 条提问的分流、模型轮次、工具结果状态和模型用量。执行记录包含耗时和回复编号，无提问正文、工具参数或资料原文。

数值和分流用 [标准测试题](tests/standard_questions.md) 核对。测试题附有预期结果和复算条件。

把 WebUI、OneBot 接口和日志留在部署机侧。LuckyLillia 的 HTTP 服务在默认日志级别可能记录令牌或消息，可在其 `settings.json` 中将 `logLevel` 设为 `warn`。 [LuckyLillia 配置文件说明](https://luckylillia.com/guide/config_file) · [OneBot HTTP 实现](https://github.com/LuckyLilliaDev/lucky-lillia-plugin-onebot11/blob/main/src/connect/http.ts)

若协议数据库刷盘过慢，容器部署可以使用 `LUCKYLILLIA_DATABASE_DIR`。先停止桥接，把 `.luckylillia/bin/llbot/data/plugin-data/@luckylillia-dev+plugin-nt-protocol/database` 整个目录复制到私有持久化快盘，核验数据库完整性后再设置该目录的绝对路径。启动后只有这个挂载目录是活动数据库。切回时先停桥接并同步最新数据库，避免使用迁移前的旧状态。群记忆路径及任务目录可单独迁移。

宿主机的 glibc 过旧时，可用 `LUCKYLILLIA_CONTAINER_IMAGE` 指定当前用户 rootless Docker 中已有的兼容镜像。容器用宿主机回环连接本地 OneBot 上报，桥接状态继续保存在 `.luckylillia`。 [Rootless Docker 网络文档](https://docs.docker.com/engine/security/rootless/troubleshoot/)

## 计算覆盖

相似问题可复用[计算方法库](docs/calculation-methods.md)中的实验设计与统计程序，每次提问都会按本题条件重算。运行 `.venv/bin/python -m stronghold methods` 查看目录。

| 算例 | 本地工具 | 如何理解结果 |
| --- | --- | --- |
| Ban 位、卡池组合、条件概率、分布与排序 | `lookup_ban_pool` | 用 `query` 组合干员筛选、已知条件和事件，对战前禁用状态精确枚举。联合终极按规程序列Ⅰ 1.0.1。 [规则、查询格式与验收](docs/ban-pool.md) |
| [最后一张让给谁](docs/ban-pool.md#两队补人最后一张让给谁) | `plan_pair_lineups` | 在同一局里按两队的空位、预算和目标一起找补员。分别算甲拿、乙拿和都不拿。 |
| [备队与替补](docs/ban-pool.md#开局前练哪队和练谁替补) | `plan_roster_coverage` | 算多套阵容至少一队全员留池的比例。也可指定必须保留的人和替补范围，比较新增能组齐的开局。 |
| [选局、补位与转阵](docs/ban-pool.md#选局和阵容补位) | `plan_lineup` | 指定已有干员和空位，求同时凑约的最少补员，逐张比较商店选项，也能保留指定队员并求最少换人。 |
| [晋升奖励和商店一起拿](docs/calculation-methods.md#晋升奖励先领还是先买) | `plan_reward_buys` | 比较立刻领和先买后领。按格买入，能要求操作完留手牌空位。 |
| [两格成型先买谁](docs/ban-pool.md#两格成型先买谁) | `plan_shop_finish` | 本轮任选一组凑齐。可带入存队，或直接报不同名的组合。比较本排买谁、跳过和多留一块。报升本价还能按来牌决定哪时升本。 |
| [买任一替补](docs/ban-pool.md#最后一张要留多少钱) | `plan_shop_budget` | 已知本数、备选和剩余库存，算买到一张的概率和达到指定概率需要的预算。 |
| [卖谁能买进眼前这张](docs/calculation-methods.md#卖谁能买进眼前这张) | `plan_sale` | 逐步列出卖人、腾格、买牌和换人，比较保精锐和买后留钱。 |
| [促销券几本开](docs/calculation-methods.md#促销券几本开) | `plan_coupon` | 比较升本前后的取件机会。已开券可按格号找顺序，检查能否保住现装、先穿一件再领另一件。 |
| [储蓄罐和存折先用哪个](docs/calculation-methods.md#储蓄罐和存折先用哪个) | `plan_cash_items` | 比较分开和合金各能开出多少钱。有具体预算时，再看要不要拿第二只、要不要兑存折，能否留够下一轮的买牌钱。 |
| [免费刷新实际省多少](docs/calculation-methods.md#免费刷新实际省多少) | `plan_refresh_income` | 分开算现金和省下的刷新费。按铃兰站位、奥斯塔进度、投资人与奇迹比较每轮收益。 |
| [升本和连合](docs/ban-pool.md#升本和连合) | `plan_reward_chain` | 买第三张之前比较升本时机，奖励已经翻开也能逐张看连合后取得目标的把握。 |
| [每轮领多少钱](docs/calculation-methods.md#每轮领多少钱) | `lookup_round_rewards` | 联合终极的逐轮收入、悬赏敌人和机变装备，按自己和队友的击倒情况算到账。 |
| [这轮能刷几次](docs/calculation-methods.md#现在刷几次才不耽误下轮) | `plan_round_budget` | 比较升本、必付金额、免费刷新和奖励到账顺序。随机奖励揭晓前先算能稳住的花费。 |
| [追层最晚哪轮上场](docs/calculation-methods.md#追层最晚哪轮上场) | `plan_layer_deadline` | 按开战时点比较现在上、晚一轮和不换。可反推每战或全程最少开技次数，按逐场上限分配次数，或比较单次附伤与增伤倍率。 |
| [跨轮买齐和补位](docs/calculation-methods.md#跨轮买齐和补位) | `plan_round_hunt` | 两人都要、二选一或两套任选。可带入存队和本局，算先买、先刷、升本、留钱锁店的买齐率。 |
| [跨轮追一张](docs/calculation-methods.md#跨轮追一张) | `plan_round_hunt` | 先刷还是先升，刷到却买不起时锁几轮。要提前买下，后面还得升本或付钱，算最多刷几排和按时买到的机会。 |
| [追精锐时买还是锁](docs/ban-pool.md#追精锐时买还是锁) | `plan_shop_freeze` | 同一人还缺一至三张，比较买下、锁店或再刷。也能算利滚利留五块的取舍。 |
| [守线还能追到几层](docs/calculation-methods.md#守线还能追到几层) | `run_round_progress` | 让几套队伍轮流守同一路，比较漏怪和下一轮留下的固定层数，单独列出临时层。 |
| [最后一只漏怪还差多少血](docs/calculation-methods.md#最后一只漏怪还差多少血) | `run_lane_defense` | 区分冲线和超时。查哪种怪总漏、出门剩血、谁打掉了最后一段血。 |
| [一个人换位减少漏怪](docs/calculation-methods.md#只挪一人能少漏几只) | `run_lane_defense` | 一个队就能测本路。比较合法位置、画出落点，还能查倒地后等费多久、有没有赶上回场。 |
| [两路能不能守住](docs/calculation-methods.md#两路能不能守住) | `run_normal_defense` | 联合终极模拟第 1 至 13 轮，给二至四路阵容、装备和已有层数，比较本路漏怪、联防人选和剩余生命。第 13 轮可加 `continue_to` 指定第 14 轮领袖。 |
| [两人谁先刷](docs/ban-pool.md#两人谁先刷) | `plan_joint_shops` | 可报当前亮牌和剩余份数，比较现在买、等队友刷或拿替代。也能另算出售手牌和对子升精。 |
| [全队过线最少挪几件装备](docs/calculation-methods.md#全队过线最少挪几件装备) | `run_battle_experiment` | 给出当前穿法和主力至少要保留的伤害，比较只动一件、两件等各自能打多少。 |
| 红蒂二、三技能对克莱门莎三技能，分普通、精锐，前 1–3 轮，带粮或茶 | `compare_skill_timing` | 用资料表的技力与持续时间算交集。每轮克莱门莎弹药消耗时间是输入，可以逐轮给不同值。 |
| 克莱门莎比较阿戈尔和灵巧，观察 30 秒特质、随机增伤与侵蚀 | `simulate_clementia_s3` | 固定单格地面目标。`battle_checkpoints_s` 给出首轮 S3 累计伤害，填写 `battle_duration_s` 可同时计算包含首轮 S3 前后普攻的统一时窗。技能期和时窗内的平均 DPS、标准误各自报告。 |
| 比较局内输出、层数成长和反超条件 | `run_battle_experiment` | 默认用 L1 固定领袖。需要验证群攻、溅射、转火等影响时才用 L2 加入波次和召唤。 |
| [领袖战想多开一次技能，至少留几血](docs/calculation-methods.md#领袖战至少要留几血) | `run_battle_experiment` 和 `overtime` | 比较几套装备需要的加时生命。也可要求同一场既开够次数、又打够主目标伤害，核对少一点生命时还有几场能做到。 |
| 比较两套克莱门莎的首轮 S3 与前后普攻 | `compare_round15_clementia_bosses` | 逐领袖列固定状态下的伤害，可显式指定减伤和狙击镜覆盖。用户要求平均时才另列汇总及权重。 |
| 装备栏位、自动合成、转职和精准狙击镜 | `evaluate_equipment` | 结合穿戴、库存、新获取顺序、盟约及中心距，返回配方产物、重新穿戴要求、转职搭档的效果和适用的增伤倍率。 |
| 吞噬攻击力是否改变拿牌优先级 | `calculate_swallow_sensitivity` | 两个方案共用吞噬采样点。分别报告一次非暴击打满侵蚀条的理论门槛、技能期与作战窗的实算差，以及观察到均值领先方发生变化的采样区间。 |
| 26 个盟约的层数收益与生效条件 | `evaluate_covenant` | 20 个支持层数公式，另 6 个返回固定或阈值参数。召唤、叠层、随机触发和经济动作等事件另列规则说明。 |
| 贝贝、斥罪、异拉的两格输出时间，以及 `40:16:13` 实战对照 | `compare_damage_windows` | 把过第一格、被第二格阻挡、暖机等拆成区间，再乘各段给定 DPS。实战比值作为对照。 |
| 同一口径的条件对比及单参数扫描 | `scan_scenarios` | 调用允许的本地计算器，比较基准与情景的绝对、相对差，并用采样点标出有证据的跨越区间。 |
| 已知候选池的命中概率 | `calculate_draw_probability` | 根据题设的等权无放回规则进行精确计算。 |

QQ Bot 和命令行的仿真使用进程池。`.env` 中的 `STRONGHOLD_SIM_WORKERS` 可配置为 `1` 到 `64`，并受当前 CPU 配额限制。一个 Bot 内的所有答复共享这个上限，进程按需启动。配置默认值为 `2`，高配部署可设 `64`，设 `1` 使用串行计算。普通单情景、拿牌算例和情景扫描默认每种条件仿真 10,000 次。单情景可指定至 48,000 次。群回复内直接仿真最多 96,000 次，情景扫描每次另有 96,000 次的总上限。

多进程模式下，大型战斗实验会在同一次实验内复用隔离的 Node 进程。装备组合等多组实验最多同时处理 8 组，样本通过内存管道传递，按原始种子顺序汇总。任务运行期间仍保存已完成组的检查点，便于中断后继续。实验结束后释放进程和内存。单组汇总数据超过 160 MB 或内存汇总失败时，会将已有样本转存为临时文件继续汇总。

单情景在 3,000 次以内沿用原有随机序列。更大的仿真拆成固定的 1,000 次批次，每批种子由题设种子派生，工作进程返回局部统计，结果按批次顺序汇总。因此使用相同输入和种子时，改变进程数仍得到相同的结果。拿牌算例也可把独立情景分给工作进程。

固定窗口的算例设第一格 3 秒、第二格 12 秒，脆弱加成 34% 全程覆盖。按下方输入，三组相对伤害约为 `40:14.48:12.84`。调整停留时间或分段 DPS 即可复算。

技能轴也可以逐轮填值。比如 `{"ammo_duration_s":40,"rounds":3,"later_ammo_durations_s":[35,30]}` 会分别按 40、35、30 秒计算覆盖，再按总输出时长加权。

```bash
python -m stronghold calc compare_damage_windows \
  '{"baseline":40,"combatants":[{"name":"贝贝","windows":[{"start_s":3,"end_s":15,"dps":320400,"multiplier":1.34}]},{"name":"斥罪","windows":[{"start_s":3,"end_s":15,"dps":116000,"multiplier":1.34}]},{"name":"异拉","windows":[{"start_s":0,"end_s":15,"dps":82300,"multiplier":1.34}]}]}'
```

输出题未指定目标时，默认分别比较终极模拟第 15 回合胄、铳、管、械、茧、鳍的固定状态。第 15 回合默认省略时长。120 现实秒加假设 40 点剩余生命（每秒扣 1 点）共 160 现实秒，按 1.5 倍为 240 战斗秒。连续取 180、210、240、270 战斗秒，主结果用 240。领袖轮每战斗秒 20 帧，非领袖轮 30 帧、2 倍。克莱门莎专项算例默认 240 战斗秒固定单体，包含一次 S3 及技能前后的普攻，每头每套方案默认 10,000 次。完整技能循环和阶段对照用通用固定靶工具。两层均不推演地图、路径或玩家布阵。吞噬敏感性可指定吞噬取值复算。

## 许可与本地数据

原创代码采用 [MIT 许可](LICENSE)。第三方文本、游戏名称和资料按各自权利声明处理。仓库包括导入器、结构化游戏数据、测试、配置样例及用固定算例生成的报告和帮助示例。完整 PRTS 资料库由本地导入器生成。QQ 群记录、任务数据库及任务文件、反馈、用量、个人经验、生产报告、凭据和桥接登录状态保存在部署机，备份同样属于私有数据。 [第三方资料说明](THIRD_PARTY_NOTICES.md) · [视觉示例和生成方法](docs/design/README.md)

### 干员小头像

QQ 报告在多人伤害、留池名单、站位和装备归属等结构化位置标出干员，国服资料卡显示所选形态。默认只用姓名和项目自绘的职业图标。同一原型可以对应多名干员，因此按角色 ID 区分，只有姓名时才匹配全名或已收录的别名。同名无法判断时只显示文字。卫戍中的阿米娅按医疗形态显示，本篇资料按查询结果中的角色 ID 显示。

本地小图可选。使用前请确认素材许可覆盖你的用途，包括向 QQ 收件人展示。公开仓库只有身份索引和校验值，报告渲染不会联网取图。把有权使用的对应版本 PNG 放在 `data/operator-avatars/` 下，用角色 ID 命名，例如 `char_332_archet.png`。单张最大 128 KiB。只接受与[校验清单](stronghold/data/avatar-checksums.json)一致的图片。缺图、文件损坏或图与人不符时仍可使用报告。

```bash
# 离线检查 142 名常驻、2 名特殊和 4 名自选干员。缺图时列出角色 ID 并返回非零状态
.venv/bin/python tools/operator_avatars.py
# 加上池外干员，核对清单中的全部 448 张
.venv/bin/python tools/operator_avatars.py --all
# 联网比对 PRTS 的文件版本，不修改本地文件
.venv/bin/python tools/operator_avatars.py --all --updates
# 仅在已获相应用途授权时运行，补齐缺失或损坏的小图
.venv/bin/python tools/operator_avatars.py --all --fetch --authorized
```

上游文件变化时需人工核对角色、形态、版本与许可。工具不会自动接受新指纹。浏览器的[本地头像选择](web/README.md#干员小头像)独立于 QQ 部署。

### 干员目录和两字代号

`.venv/bin/python -m stronghold.operator_index --sync-cn` 从 [PRTS 干员一览](https://prts.wiki/w/干员一览)和 [ArknightsGameData 国服表](https://github.com/Kengxxiao/ArknightsGameData/tree/master/zh_CN/gamedata/excel)构建 `data/operators.sqlite3`。这是一条显式维护命令。角色、转职、技能、天赋、潜能、模组和攻击范围按同一份国服提交校验，再比对 PRTS 名单和旧库覆盖，全部通过后才替换。快照和缓存留在部署机。可用 `--db` 指定独立目标文件，`--game-dir` 指定缓存的父目录。`--refresh` 仍可更新目录或导入已有的本地表，旧格式无法覆盖已具备完整模组和转职数据的新库。

用 `--name 银灰` 或 `--faction 谢拉格` 查记录，`--details` 附原始档案。本篇工具 `lookup_cn_operator` 接受全名、昵称、转职和异格名。未写练度时展示最高等级、一潜、信赖 100%、未装模组的局外面板，各技能列出该阶段可达到的最高等级。指定某个技能时可查对应的技能等级、技力、持续时间和效果。面板与入场天赋分开列。特殊模式角色只列资料值。卡片列明同形态在卫戍常驻池的身份，是否支持局内仿真还需查对应的引擎资料。群内资料查询从本地读取，无需开启联网。

组合编号按原有四字母短码顺序排列。大盟约和小盟约各从第 1 组开始计数，编号等于（大盟约序号 − 1）× 462 + 小盟约序号，范围为 #000001 到 #116424。

出池版字表固定在 `stronghold/data/ban-han-v1.json`。刷新干员库不会重新编号。旧版汉字映射已停用，相同的两字在新版中可能指向另一局。查询历史对局请用原四字母短码或编号。

- 首字表示大盟约禁用组合。252 组中有 177 个字取自常驻池里实际出池的干员。另 75 个字取自被禁阵营的池外干员，按 PRTS 所属势力匹配。
- 次字表示小盟约禁用组合。462 组中有 54 个字直接取自实际出池干员，另外 236 个字借自池外干员名，172 个字借自其他作品角色名。角色词表仅在本机提供姓名和作品信息，缺少词表时仍可查询。
- 两侧的汉字和取字干员均不重复。借字只用于记忆，每组另配实际出池示例。拥有多个大盟约的干员须所有大盟约都被禁才出池。无大盟约的干员须所有小盟约都被禁才出池。免禁特质不算作被禁。
- `/ban` 可以按拼音搜索现行代号。用 `-ban` 指定一局时只接受现行两字、四字母短码或编号的精确匹配。

### 装备选取与自动合成

`plan_equipment_picks` 按玩家给出的装备反推拿取方案。可先分别列出当前佩戴和想保住的装备，再说最多能拿几件。比如角峰戴天马之盔、锏戴基础精准狙击镜，在天马之枪、基础精准狙击镜、奥术法阵中必选一件。只有奥术法阵同时保住两人原装。拿枪会合成天马之耀，拿镜会合成进阶镜，成品都要重新穿。

```bash
.venv/bin/python -m stronghold calc plan_equipment_picks '{"wearers":[{"name":"角峰","equipped":["天马之盔"]},{"name":"锏","want":["天马之耀"]}],"offers":["天马之枪","天马之盔"]}'
```

`equipped` 是原有装备，`want` 是最终需要的具体品质。省略 `want` 默认保住现有同款，空列表表示不限制。基础装备写全名，进阶件加“金”，具名合成品直接写成品名。闲置件写入 `reserve`。候选 `offers` 最多六件，必选一件设 `min_take`、`max_take` 都为 1。只能按给定顺序拿或跳过时加 `fixed_order=true`。

默认可自由决定顺序，优先少拿，再尽量避免合掉原有佩戴。按规程序列Ⅰ 1.0.1 的普通两格、即时合成、装备及成品可获得计算，拿完再穿，不主动销毁或拆借。闲置件优先来自社区引擎。多人佩戴相同散件且无法确认消耗哪件时会标记不确定。消耗品、延迟合成、商店出货与伤害对比另算。
