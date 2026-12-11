# 卫戍协议 QQ 数值助手

群成员用 QQ 的 @ 功能选中机器人，再输入 `/ask` 发起查询和计算。项目提供命令、排队、群会话、模型分流和图片报告，卫戍协议数值是其中的计算场景。计算器基准为国服《卫戍协议·规程》序列Ⅰ的 1.0.1 平衡调整。可先离线计算，再接模型和 QQ。 [鹰角维护公告](https://ak.hypergryph.com/news/6239) · [PRTS 更新记录](https://prts.wiki/w/卫戍协议·规程/更新记录)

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
python -m stronghold.ingest --all-operators

python -m stronghold status
python -m stronghold coverage
python -m stronghold operator 红蒂 --skill 3
python -m stronghold search '克莱门莎 阿戈尔 灵巧'
python -m stronghold search '假想敌：鳍 隐秘核心 规程等级12'
python -m stronghold calc compare_skill_timing '{"ammo_duration_s":40,"rounds":3}'
python -m unittest discover -s tests -v
```

`ingest` 从 PRTS 初始化本地 `data/knowledge.sqlite3`。数值计算器和大部分测试可直接运行，检索、完整集成测试和 Bot 服务需要这一快照。`status` 输出适用版本、来源修订号和覆盖情况。部署目录可以通过 `STRONGHOLD_DB` 指定其他快照。刷新时使用同一条导入命令，成功后原子替换数据库。

仓库内附 [规程序列Ⅰ结构化名册和来源索引](stronghold/data/reference-regulation-i-1.0.1.json)，可按页面名和修订号核查从 PRTS 导入的资料。卡池计算使用 [卡池快照](stronghold/data/pool-regulation-i-1.0.1.json)。刷新本地资料后可重新导出只含事实字段和来源链接的索引。

```bash
python tools/export_reference_index.py data/knowledge.sqlite3 \
  stronghold/data/reference-regulation-i-1.0.1.json
```

```bash
python -m stronghold.ingest --all-operators
python -m stronghold status
```

只刷新核心资料和对话里的常用干员时，可以省略 `--all-operators`。自定义资料库路径时，将同一个路径传给 `ingest --db` 并填入 `.env` 的 `STRONGHOLD_DB`。

`python -m stronghold.ingest --refresh-reinforcements` 可单独刷新已登记的外援及召唤物。维什戴尔、赤刃明霄陈和莫菲丝默认按Ⅴ阶自选，提供查表数据。卡池查询在 `personal.picks` 点名后会带入默认阶级和盟约，每阶自选人数按所选玩法校验。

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

## Jev 分流和卫戍技能

| 类别 | 回复方式 |
| --- | --- |
| 卫戍协议（`stronghold`） | 只查现成数值或规则时用 [事实查询技能](.agents/skills/stronghold-reference/SKILL.md)。机制和计算用 [卫戍协议数值技能](.agents/skills/stronghold-protocol/SKILL.md)，按版本取数、运行本地计算、对缺参做情景比较。遇缺项才用已启用的联网工具。 |
| 普通方舟数值（`arknights_numeric`） | 只用本地本体资料和通用数值工具，较短回复并加「仅供参考」。程序不向这一路开放联网和联网补充库。 |
| 方舟非数值（`arknights_other`） | 用短回复提示本机器人回答范围。 |
| 无关（`off_topic`） | 直接回复当前服务范围，跳过回答模型。 |

阵容取舍、换装、转职和运营决策还会加载[领域决策技能](.agents/skills/stronghold-decision-analysis/SKILL.md)。主模型根据当局条件构造基准与备选，自行选择计算工具，按需要扩展到事件仿真。完整领袖战需要对应的技能时间轴、伤害分项和换装数据。

Bot 生成文字答复和图片报告说明时会加载 [QQ 写作技能](.agents/skills/readable-ai-writing/SKILL.md)。改好规则后，下一条由模型生成的答复就会使用新版本。

群内回答默认要求本地计算结果。直接查询已列出的技力、特质或规则时，需从本地取得对应资料。整场比较超出已有战斗模型时，Bot 尽量先算能确认的盟约数值、列出相关干员或领袖资料，再说明比较还缺的条件。

部署者可在本机 `data/domain-priors.local.json` 维护按群号、赛季和补丁标记的个人实战经验，或用 `STRONGHOLD_DOMAIN_PRIORS` 指向该文件。模型只接收当前问题命中的少量摘要。来源和实验取值分别标识，公开默认先验随技能提供。

Jev 在 `/ask` 入口可以判断话题和任务类型，帮助 Bot 选择资料、工具和技能。断连、限流或临时服务错误时最多重试五次，整次分流默认最多等待三秒，到时由本地规则分流。材料检索、参数核对、计算、写入群知识和生成正式答复由本地程序与主模型处理。问题分流时，Jev 只接收当前问题的短文本和明确追问时必要的上一条同成员问题。群号、QQ 号、其他成员的问答和已保存的群知识留在这一步之外。 [TypeSafe 快速入门](https://docs.typesafe.ai/introduction/quickstart) · [Choice 文档](https://docs.typesafe.ai/primitives/choice)

在 `.env` 用 `JEV_MODE` 选择分流方式，安全模式继续控制网页检索。另设 `JEV_SKILL_INTENT=true` 可让 Jev 辅助判断玩家在本次提问中指定的干员技能，包括在本地分流模式下。这个开关默认关闭，也可由管理员用 `/config -jev_skill_intent on` 开启或用 `/config -jev_skill_intent off` 关闭。

只有本地已找到候选干员和技能、仍需判断两者如何对应时，Bot 才会请求 Jev。该请求使用问题短文本和本地资料里的候选干员、技能名称。无法确定时沿用本地判断及保存的默认技能。

| 设置 | 行为 |
| --- | --- |
| `local` | 用本地规则分流。 |
| `shadow` | 对照 Jev 和本地分类，记录分类标签和可信度，按本地分类回复。 |
| `jev` | 默认。优先用 Jev 决定话题和任务类型。Jev 不可用或结果不可信时，OpenAI 部署用 GPT-6.1 Terra，DeepSeek 部署用 DeepSeek V4.1 Flash，回退模型最多等待八秒。显式玩法范围按本地规则约束。 |

明确无关、明确的普通方舟数值题以及能由固定工具直接处理的 Ban 查询可以本地分流。确认是卫戍查询后，可信的事实标签只加载短查询技能和查询工具。需要实际计算或阵容取舍时，按题加载完整数值和领域决策技能。答复页脚显示模型、耗时、API 请求总数和费用。`in` 和 `out` 分别表示输入和输出 Token，主模型与 Jev 有共同用量时，`+` 前后分别显示各自的用量。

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

OpenAI 可在 `.env` 中设置 `OPENAI_FALLBACK_PROXY_URL`。主线路因连接错误用尽五次重试后，Bot 会提示正在尝试备用代理，使用同一个模型继续当前请求。后续计算继续走备用代理，下一道题会优先试主线路。答复底部会注明连接结果。配置项留空时不启用。认证错误、限流、服务端 HTTP 错误和模型生成超时沿用各自的处理方式。

```bash
# 新部署且尚未有 .env 时，先执行 cp .env.example .env
chmod 600 .env
python -m stronghold probe
python -m stronghold ask '普通和精锐的红蒂 S3 对克莱门莎 S3 怎么对轴？假设每轮弹药用 40 秒。'
```

| 操作 | `.env` 中修改的变量 |
| --- | --- |
| 使用 OpenAI | `MODEL_PROVIDER=openai`，通过 `python -m stronghold set-secret OPENAI_API_KEY` 保存项目密钥 |
| 轮换 OpenAI 项目密钥 | 重跑 `set-secret OPENAI_API_KEY` |
| 改用 DeepSeek | `MODEL_PROVIDER=deepseek`，通过 `set-secret DEEPSEEK_API_KEY` 保存密钥，模型可选择 `deepseek-flash` 或 `deepseek-v4-pro` |

保存 `.env` 后用 `probe` 核实模型，再重启机器人服务加载新配置。默认 OpenAI 请求使用 `gpt-6.2-sol`、`default` 标准档位和 `max` 推理。`probe` 显示实际档位、推理强度及 token 用量。服务日志记录每轮接口、检索命中数、计算次数和答复是否因缺少结果而停下。ChatGPT 订阅和 API 账单分别管理。 [OpenAI 推理设置](https://developers.openai.com/api/docs/guides/deployment-checklist#set-up-reasoningeffort) · [OpenAI API 账单说明](https://help.openai.com/en/articles/9039756-managing-billing-for-chatgpt-and-the-api-platform) · [DeepSeek 模型](https://api-docs.deepseek.com/api/create-chat-completion/)

部署配置集中在权限为 `0600` 的 `.env`。字段见 [.env.example](.env.example)。QQ 密码仅在配置中保存，小号登录仍由本人在 LuckyLillia 面板扫码完成。`bridge-start` 将面板密码和授权令牌同步到 LuckyLillia 要求的本地运行文件，并启动桥接。

## 小号接入步骤

1. 在获准使用个人号桥接的环境，把 LuckyLillia 发行包解压到项目的 `.luckylillia`。从授权站获取签名 Token，用 `python -m stronghold set-secret LUCKYLILLIA_AUTH_TOKEN` 隐藏录入。在 `.env` 设置 `QQ_BOT_ID` 后运行 `python -m stronghold bridge-start`。首次登录时，用手机 QQ 小号扫描桥接终端里的二维码。也可以用 `.env` 里的 `LUCKYLILLIA_WEBUI_PASSWORD` 登录 `http://127.0.0.1:3080`，在 NTQQ 面板完成扫码。 [签名授权站](https://auth.luckylillia.com/) · [Linux 安装说明](https://luckylillia.com/guide/choice_install) · [命令行参数](https://luckylillia.com/guide/config)
2. `bridge-start` 安装并启用 LuckyLillia 的 OneBot 11 插件，并从 `.env` 配置 HTTP 服务和 HTTP 上报。手工接入时可按下表核对。 [LuckyLillia 配置说明](https://luckylillia.com/guide/config) · [OneBot HTTP 对接与签名](https://luckylillia.com/guide/develop)

   | 适配器 | 配置 | `.env` |
   | --- | --- | --- |
   | HTTP 服务 | `127.0.0.1:3000`，设置 Token | `ONEBOT_API_URL`、`ONEBOT_API_TOKEN` |
   | HTTP 上报 | `http://127.0.0.1:8080/onebot/v11/events`，设置 Token，消息格式选数组 `array` | `ONEBOT_POST_SECRET` |

3. 把 `.env` 中的 `QQ_GROUP_IDS` 设为唯一允许的数字群号。留空时机器人忽略所有群消息。机器人仅向指定群发送回复。用单进程接收上报，确保连续提问和重复事件由同一个进程处理。

   ```bash
   tmux -L stronghold-bot new-session -d -s stronghold -c "$PWD" 'exec .venv/bin/python -m stronghold serve --port 8080'
   curl --noproxy '*' -i http://127.0.0.1:8080/healthz
   ```

4. 用群里的另一个账号测试 `@小号 /help` 或 `@小号 /ask 普通克莱门莎 S3 无装备什么时候启动？`。使用 QQ 自带的 @ 功能。普通 @、私聊和其他群消息会直接忽略。有效请求按到达顺序处理，排队时回报前面还有几条，开始时提示模型、推理强度和工作模式，必要时继续提示计算和渲染阶段。

`/ask` 会检索同一讨论中的相关问答。省略了对象或条件的追问优先承接本人上一次相关提问。接着别人的问题时，可以引用 Bot 的答复、引用近期已保存的 `/ask`，或写明答复编号，例如 `/ask 按答复 #47，防御改成 500 呢？`。说清干员和是哪道旧题也可以，能唯一匹配时会接续那条问答。主模型会看到答复编号和提问者是否为本轮玩家。Bot 重启后可继续从 `data/group_memory.sqlite3` 读取问答和群知识，路径可由 `STRONGHOLD_GROUP_MEMORY_DB` 覆盖。备份或迁移时保留这个 SQLite 文件。普通群聊和 QQ 引用原文不采集。群号、QQ 号和答复图片留在本机。

| 指令 | 用途 |
| --- | --- |
| `@小号 /ask 问题` | 查询卫戍资料、计算，或接着本群已有条件追问。 |
| `@小号 /ask 问题 -reason high` | 本次提问的主模型用指定推理强度。参数也可放在问题前。 |
| `@小号 /alias 雅雅` | 查简称对应的干员。省略关键词列出别名及作用范围。 |
| `@小号 /alias -set 雅雅 霍尔海雅` | 群主、群管理员或 Bot 管理员可添加、覆盖全局映射。 |
| `@小号 /aliasset 雅雅 霍尔海雅` | 全局别名设置的快捷写法，同样支持 `-group`。 |
| `@小号 /alias -set -group 雅雅 霍尔海雅` | 设置仅在本群生效的映射。 |
| `@小号 /yes` | 确认自己五分钟内发起的别名更新。 |
| `@小号 /yes 2`、`@小号 /no` | 选第二项或取消本次别名更新。编号从 1 开始。 |
| `@小号 /alias -del 雅雅` | 删除全局设置。 |
| `@小号 /alias -del -group 雅雅` | 删除本群设置，恢复全局或内置映射。 |
| `@小号 /skill 红蒂` | 查看干员的本群默认技能与备选。省略干员时列出本群设置。 |
| `@小号 /skill -set 红蒂 S3 S2` | 群主、群管理员或 Bot 管理员可设置。第一项是默认，其余是备选。 |
| `@小号 /skill -del 红蒂` | 清除该干员的本群技能偏好。 |
| `@小号 /feedback -id 答复编号 评价` | 为指定答复提交一条待人工审阅的反馈，也可直接引用该答复。 |
| `@小号 /memory 知识、条件和来源` | 整理并写入本群知识库。群贡献带原文、来源和待核验状态，供后续查阅。 |
| `@小号 /memory -list` | 看最近的群知识，可附关键词或 `-id 编号`。 |
| `@小号 /memory -forget 编号` | 提交人或群主、管理员可以删除对应条目。 |
| `@小号 /new` | 群主或管理员开启新的共享讨论，旧问答留档，所有群知识继续可检索。 |
| `@小号 /sessions` | 查看当前讨论及各段的编号和首题。用 `-before 编号` 查看更早的讨论。 |
| `@小号 /resume -id 编号` | 群主或管理员切回指定讨论。之后全群的 `/ask` 沿用所选讨论的问答。 |
| `@小号 /config` | 查看生效的模型、模式和仿真进程数。群主、Bot 管理员及 `QQ_CONFIG_USER_IDS` 内的账号可修改。 |
| `@小号 /status` | 查看队列和工作模式。 |
| `@小号 /help` | 打开一张入门图，查看提问示例、常用指令和分类入口。 |
| `@小号 /help -ask`、`-feedback`、`-memory`、`-alias`、`-skill`、`-session` | 查看各功能的用法和权限。 |
| `@小号 /help -admin`、`@小号 /help -all` | 查看管理配置或完整指令手册。 |

帮助用当前群的 `command_scheme` 生成，推荐用 `-` 开头标出选项。旧的指令写法仍可使用。提问和反馈中若要原样写选项名，可写在独立的 `--` 后面。管理员手册由命令登记表生成，任何群成员可查阅。

在允许的群内，`QQ_BOT_ADMIN_IDS` 中的账号可以用 `/bot -status` 查看服务状态，用 `/bot -group off` 或 `/bot -group on` 控制本群，用 `/bot -all off` 或 `/bot -all on` 控制整个 Bot。这些指令也会跟随当前指令方案。暂停后管理员仍能查询和恢复服务。已开始的请求可以完成，排队和暂停期间的新请求会跳过。

部署者也能在服务器终端执行 `.venv/bin/python -m stronghold bot-control status` 查看状态。将 `status` 换成 `group off`、`group on`、`all off` 或 `all on` 即可切换对应开关。QQ群和终端使用同一份持久化状态，修改立即生效。恢复全局开关后，本群仍按自己的开关接收指令。

别名存在 `data/group_memory.sqlite3`。默认设置全局生效，显式加 `-group` 才仅在本群生效，本群设置优先。程序按别名查表和建模，主模型也可调用 `lookup_operator_alias`。别名可指向资料库中的干员、装备、盟约和策略。`/alias -set 海雅 雅雅` 直接保存正式名「霍尔海雅」，写成 `/alias -set 海雅 霍尔海娅` 时先回复 `/yes` 确认。

`/alias -set 申请 二重奏` 将「申请」指向二重奏（头像复奏）。策略默认支持按指令名或头像名查询，也可明确写「复奏策略」。目标只填「复奏」时，会分别列出同名干员和策略供选择。

本群默认技能也存在群记忆数据库，跨讨论生效。卫戍查表和战斗实验会在省略技能时采用这项设置，点名技能的提问和追问优先使用玩家指定的技能。干员名可用已有别名。像 `/ask 红蒂只带 S2，能覆盖克莱门莎多久？` 这样的单次指定适用于当前分析。

维护别名可用正式名、已有别名、名称片段、同音、单处错漏字、全拼或拼音首字母。目标为盟约且有只带该盟约的干员时，将同时列出盟约与干员。一个待确认候选时，发起人五分钟内回复 `/yes` 保存。多个候选时用 `/yes 2` 等指令按编号选择，用 `/no` 取消。用 `/alias 帕拉` 可以查看候选和匹配依据。提问也能使用唯一匹配的全拼或拼音首字母，如 `/ask yxjc带几技能？`。拼音由本机 Python 生成。 [pypinyin](https://pypi.org/project/pypinyin/0.55.0/)

提问时可以连写干员的盟约，例如 `/ask 不屈乌萨斯的特质是什么？` 指折桠。用 `/alias 不屈乌萨斯` 可看当前版本的候选。多个干员拥有同一组合时，填正式名或给出足以区分的条件。

`/ask -reason high 问题` 的设置只沿用到这条答复结束。下条提问继续按其自己的参数或默认配置运行，仍能接着当前讨论追问。

### 答复反馈和人工审阅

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

指令按 `QQ_COMMAND_SCHEME` 写法发送。上表使用默认的 `slash_mention` 方案示例。修改和提问共用队列，配置写入本机 `.env`。收到切换成功的回复后，按新方案发送后续指令。凭据继续用部署机的 `set-secret` 管理。由启动环境固定的字段应在部署端变更。

在 `.env` 的 `QQ_BOT_ADMIN_IDS` 填入用逗号分隔的数字 QQ 号并重启 Bot。这些账号可用 `/config` 修改配置，用 `/new` 和 `/resume` 管理讨论，也可通过 `/memory -forget` 删除本群投稿。`QQ_CONFIG_USER_IDS` 用于单独委派配置修改权限。

| 示例 | 配置内容 |
| --- | --- |
| `/config -workers 32` | 仿真进程数，范围 1–64，受 CPU 配额限制。1 为串行。 |
| `/config -provider deepseek` | 切换至已有密钥的 OpenAI 或 DeepSeek。 |
| `/config -model gpt-6.2-sol` | 修改当前供应商的模型。 |
| `/config -reasoning high` | 修改推理档位。 |
| `/config -tier default`、`/config -thinking on` | 设置 OpenAI 服务档位或 DeepSeek 思考开关。 |
| `/config -mode local` | 选择本地资料模式。用 `online` 开启部署允许的联网资料工具。 |
| `/config -jev shadow` | 选择 `local`、`shadow` 或 `jev` 分流。 |
| `/config -citations on` | 显示数值答复的来源，默认关闭。用 `off` 隐藏。资料检索和计算继续保留来源。 |
| `/config -command_scheme slash_direct` | 切换指令前缀和 @ 要求，用下表中的方案名。用切换前的方案发送。 |

| 方案 | 场景 | 提问示例 |
| --- | --- | --- |
| `slash_direct` | 小群 | `/ask 问题` |
| `slash_mention` | 大群或默认部署 | `@小号 /ask 问题` |
| `hash_direct` | 已有斜杠机器人 | `#ask 问题` |
| `hash_mention` | 多机器人且需要点名 | `@小号 #ask 问题` |

直接输入的方案也接受 @ 本 Bot。群里明确 @ 其他账号时，Bot 等待自己的 @。四套方案只在配置的一个群里处理已识别的指令。用当前方案的帮助指令查看完整参数。

报告的指标、对照表、图表和引用由本地计算结果或资料生成。回答模型可在同一轮结构化答复里为已存在的组件排序，并写结论和解释。固定 HTML 模板转义模型文字后，由 Playwright 的本地 Chromium 在离线模式以 2 倍分辨率截图。数值报告逻辑宽度为 650px。报告在第一页展示结论，耗时和费用显示在最后一页底部。六页以内按页序通过一条普通图片消息发送。三至六张的消息发送后回查群消息的图片数量。桥接明确拒绝，或回查发现缺页且原消息已成功撤回时，按每批最多两张重发。发送超时或残缺消息无法撤回时，提示未确认的页码及用量。报告超过六页时，机器人先逐张暂存给自己，准备好后在群内发一张结论图，再通过 OneBot 合并转发完整报告。合并转发失败时，机器人会尝试撤回已发送的结论图或不完整的转发，并按原页序分批发送完整报告。累计伤害图使用实际采样时点。需要系统简体中文字体，例如 Noto Sans CJK SC。新部署机可用 `python -m playwright install --only-shell chromium` 安装浏览器。数值报告的 HTML 截图失败时回退到静态长图，图片无法发送时发带页脚的文字。帮助图失败时发同一分类的帮助文字。 [Playwright 截图](https://playwright.dev/python/docs/screenshots) · [OneBot 图片消息](https://github.com/botuniverse/onebot-11/blob/master/message/segment.md#图片)

整题所有主模型请求累计等待上限为三十分钟。查库、仿真、排队和排版在模型计时范围外。群回复末尾汇总本条耗时、模型 API 请求次数和已返回的 token 用量。`gpt-6.2-sol` 和 `gpt-6.1-terra` 标准档按公开费率估算美元模型费用，缓存命中、缓存写入按返回的用量计价，推理 token 已包含在输出内。发生超时、API 错误或缺少用量时，页脚标明原因与已计入费用的小计。项目实扣金额以 OpenAI 平台的 Spend 为准。 [Sol 模型价格](https://developers.openai.com/api/docs/models/gpt-6.2-sol) · [Terra 模型价格](https://developers.openai.com/api/docs/models/gpt-6.1-terra) · [API 账单](https://help.openai.com/en/articles/10478918-reviewing-api-usage-and-costs)

OpenAI 每轮生成前用官方接口统计完整输入，包括提示词、上下文、工具定义和已有工具结果，最多允许 271,999 个输入 Token。超过上限时报告这一轮的实际输入量，并保留已完成的计算。Sol 的单轮主回答输出最多 64,000 Token。DeepSeek 单轮先允许 98,304 Token，因输出额度截断时可重试至 196,608 Token。输出额度包含推理 Token。 [OpenAI 输入计数](https://developers.openai.com/api/docs/guides/token-counting) · [Sol 模型规格](https://developers.openai.com/api/docs/models/gpt-6.2-sol) · [DeepSeek 模型规格](https://api-docs.deepseek.com/api/list-models/)

OpenAI 和 DeepSeek 遇到连接异常、限流或服务端临时错误时，每次主模型调用最多重试五次。重试也使用整题的模型等待预算，记入 API 尝试次数。费用按已返回的用量估算。DeepSeek 按账号结算币种、北京时间峰谷时段，以及缓存命中、未命中和输出 Token 分别计价。`DEEPSEEK_BILLING_CURRENCY` 可设为 `CNY` 或 `USD`，默认为 `USD`。 [DeepSeek 官方定价](https://api-docs.deepseek.com/zh-cn/quick_start/pricing/)

页脚的本群累计以 `$… + ￥…` 显示 OpenAI 和 DeepSeek 的费用，两者分别入账。Jev 费用计入本次费用，本地账本也单独记录。账本保存在群记忆 SQLite 中，Bot 重启或切换讨论后继续累计。Jev 优先使用 OpenRouter 随响应返回的扣费金额，也可以用已知模型的公开费率和计费用量估算。Jev 1.13 和 1.14 的公开费率为每百万输入 Token US$0.042，输出免费。缺少用量明细的调用仍计入调用次数。 [TypeSafe 模型费率](https://docs.typesafe.ai/models) · [OpenRouter 用量说明](https://openrouter.ai/docs/guides/features/decisions)

页脚的美元和人民币费用都保留两位小数。需要折算时采用 2026 年 12 月 10 日的参考中间价 6.7053，按原始金额折算后再四舍五入到分。 [国家外汇管理局人民币汇率中间价](https://www.safe.gov.cn/AppStructured/hlw/RMBQuery.do?COLLCC=1275801109)

群记忆 SQLite 中的 `group_answer_traces` 保留每群最近 100 条提问的分流、模型轮次、工具结果状态和模型用量。执行记录包含耗时和回复编号，无提问正文、工具参数或资料原文。

数值和分流用 [标准测试题](tests/standard_questions.md) 核对。测试题附有预期结果和复算条件。

把 WebUI、OneBot 接口和日志留在部署机侧。LuckyLillia 的 HTTP 服务在默认日志级别可能记录令牌或消息，可在其 `settings.json` 中将 `logLevel` 设为 `warn`。 [LuckyLillia 配置文件说明](https://luckylillia.com/guide/config_file) · [OneBot HTTP 实现](https://github.com/LuckyLilliaDev/lucky-lillia-plugin-onebot11/blob/main/src/connect/http.ts)

宿主机的 glibc 过旧时，可用 `LUCKYLILLIA_CONTAINER_IMAGE` 指定当前用户 rootless Docker 中已有的兼容镜像。容器用宿主机回环连接本地 OneBot 上报，桥接状态继续保存在 `.luckylillia`。 [Rootless Docker 网络文档](https://docs.docker.com/engine/security/rootless/troubleshoot/)

## 计算覆盖

| 算例 | 本地工具 | 如何理解结果 |
| --- | --- | --- |
| Ban 位、卡池组合、条件概率、分布与排序 | `lookup_ban_pool` | 用 `query` 组合干员筛选、已知条件和事件，对战前禁用状态精确枚举。联合终极按规程序列Ⅰ 1.0.1。 [规则、查询格式与验收](docs/ban-pool.md) |
| 红蒂二、三技能对克莱门莎三技能，分普通、精锐，前 1–3 轮，带粮或茶 | `compare_skill_timing` | 用资料表的技力与持续时间算交集。每轮克莱门莎弹药消耗时间是输入，可以逐轮给不同值。 |
| 克莱门莎比较阿戈尔和灵巧，观察 30 秒特质、随机增伤与侵蚀 | `simulate_clementia_s3` | 固定单格地面目标。`battle_checkpoints_s` 给出首轮 S3 累计伤害，填写 `battle_duration_s` 可同时计算包含首轮 S3 前后普攻的统一时窗。技能期和时窗内的平均 DPS、标准误各自报告。 |
| 比较局内输出、层数成长和反超条件 | `run_battle_experiment` | 默认先算 L1 固定领袖基线，再用 L2 补测可能改变结论的条件。明确要求实战地图时用 L3。 |
| 比较两套克莱门莎的首轮 S3 与前后普攻 | `compare_round15_clementia_bosses` | 逐领袖列固定状态下的伤害，可显式指定减伤和狙击镜覆盖。用户要求平均时才另列汇总及权重。 |
| 装备栏位、自动合成、转职和精准狙击镜 | `evaluate_equipment` | 结合穿戴、库存、新获取顺序、盟约及中心距，返回配方产物、重新穿戴要求、转职搭档的效果和适用的增伤倍率。 |
| 吞噬攻击力是否改变拿牌优先级 | `calculate_swallow_sensitivity` | 两个方案共用吞噬采样点。分别报告一次非暴击打满侵蚀条的理论门槛、技能期与作战窗的实算差，以及观察到均值领先方发生变化的采样区间。 |
| 26 个盟约的层数收益与生效条件 | `evaluate_covenant` | 20 个支持层数公式，另 6 个返回固定或阈值参数。召唤、叠层、随机触发和经济动作等事件另列规则说明。 |
| 贝贝、斥罪、异拉的两格输出时间，以及 `40:16:13` 实战对照 | `compare_damage_windows` | 把过第一格、被第二格阻挡、暖机等拆成区间，再乘各段给定 DPS。实战比值作为对照。 |
| 同一口径的条件对比及单参数扫描 | `scan_scenarios` | 调用允许的本地计算器，比较基准与情景的绝对、相对差，并用采样点标出有证据的跨越区间。 |
| 已知候选池的命中概率 | `calculate_draw_probability` | 根据题设的等权无放回规则进行精确计算。 |

QQ Bot 和命令行的仿真使用进程池。`.env` 中的 `STRONGHOLD_SIM_WORKERS` 可配置为 `1` 到 `64`，并受当前 CPU 配额限制。一个 Bot 内的所有答复共享这个上限，进程按需启动。配置默认值为 `2`，高配部署可设 `32`，设 `1` 使用串行计算。普通单情景、拿牌算例和情景扫描默认每种条件仿真 10,000 次。单情景可指定至 48,000 次。群回复内直接仿真最多 96,000 次，情景扫描每次另有 96,000 次的总上限。

单情景在 3,000 次以内沿用原有随机序列。更大的仿真拆成固定的 1,000 次批次，每批种子由题设种子派生，工作进程返回局部统计，结果按批次顺序汇总。因此使用相同输入和种子时，改变进程数仍得到相同的结果。拿牌算例也可把独立情景分给工作进程。

固定窗口的算例设第一格 3 秒、第二格 12 秒，脆弱加成 34% 全程覆盖。按下方输入，三组相对伤害约为 `40:14.48:12.84`。调整停留时间或分段 DPS 即可复算。

技能轴也可以逐轮填值。比如 `{"ammo_duration_s":40,"rounds":3,"later_ammo_durations_s":[35,30]}` 会分别按 40、35、30 秒计算覆盖，再按总输出时长加权。

```bash
python -m stronghold calc compare_damage_windows \
  '{"baseline":40,"combatants":[{"name":"贝贝","windows":[{"start_s":3,"end_s":15,"dps":320400,"multiplier":1.34}]},{"name":"斥罪","windows":[{"start_s":3,"end_s":15,"dps":116000,"multiplier":1.34}]},{"name":"异拉","windows":[{"start_s":0,"end_s":15,"dps":82300,"multiplier":1.34}]}]}'
```

输出题未指定目标时，默认分别比较终极模拟第 15 回合胄、铳、管、械、茧、鳍的固定状态。克莱门莎专项算例为 120 秒固定单体，包含一次 S3 及技能前后的普攻，每头每套方案默认 10,000 次。完整技能循环和阶段对照用通用固定靶工具。指定实际地图、路径和部署时用 L3。吞噬敏感性可指定吞噬取值复算。

## 许可与本地数据

原创代码采用 [MIT 许可](LICENSE)。第三方文本、游戏名称和资料按各自权利声明处理。仓库包括导入器、结构化游戏数据、测试、配置样例及用固定算例生成的报告和帮助示例。完整 PRTS 资料库由本地导入器生成。QQ 群记录、反馈、用量、个人经验、生产报告、凭据和桥接登录状态保存在部署机。 [第三方资料说明](THIRD_PARTY_NOTICES.md) · [视觉示例和生成方法](docs/design/README.md)
