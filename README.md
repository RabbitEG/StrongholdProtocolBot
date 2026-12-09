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

```bash
python -m stronghold.ingest --all-operators
python -m stronghold status
```

只刷新核心资料和对话里的常用干员时，可以省略 `--all-operators`。自定义资料库路径时，将同一个路径传给 `ingest --db` 并填入 `.env` 的 `STRONGHOLD_DB`。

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

默认启用 `STRONGHOLD_SAFE_MODE=true`。群机器人与 `ask` 只用本地资料库和 Python 计算工具，网页检索与 `research` 停用。回答模型 API 用于生成回复。默认国服卫戍协议·规程序列Ⅰ、终极模拟，自持有干员的养成加成按满档计算。缺参时给条件对照，缺本地资料时说明能核实到哪里。

将 `STRONGHOLD_SAFE_MODE` 设为 `false` 后，`PRTS_LIVE_SEARCH` 和 `MODEL_PUBLIC_SEARCH` 分别控制 PRTS 与模型供应商的公开网页检索。只有直接抓取且带 PRTS 修订号的原文自动写入 `data/live_reference.sqlite3`。补充资料默认标记为适用赛季待核验。管理员可显式运行 `python -m stronghold.ingest --refresh-mechanics` 更新本地快照，此命令会联网。 [OpenAI 网页搜索](https://developers.openai.com/api/docs/guides/tools-web-search) · [DeepSeek Search API](https://api-docs.deepseek.com/guides/search/)

## Jev 分流和卫戍技能

| 类别 | 回复方式 |
| --- | --- |
| 卫戍协议（`stronghold`） | 每次读取 [.agents/skills/stronghold-protocol/SKILL.md](.agents/skills/stronghold-protocol/SKILL.md)，按版本取数、运行 Python 计算工具、对缺参做情景比较。遇缺项才用已启用的联网工具。 |
| 普通方舟数值（`arknights_numeric`） | 只用本地本体资料和通用数值工具，较短回复并加「仅供参考」。程序不向这一路开放联网和联网补充库。 |
| 方舟非数值（`arknights_other`） | 用短回复提示本机器人回答范围。 |
| 无关（`off_topic`） | 直接回复当前服务范围，跳过回答模型。 |

Jev 适合在 `/ask` 的入口快速区分话题。材料检索、参数核对、计算、写入群知识和生成正式答复由本地程序与主模型处理。Jev 只接收当前问题的短文本和明确追问时必要的上一条同成员问题。群号、QQ 号、其他成员的问答和已保存的群知识留在这一步之外。 [TypeSafe 快速入门](https://docs.typesafe.ai/introduction/quickstart) · [Choice 文档](https://docs.typesafe.ai/primitives/choice)

在 `.env` 用 `JEV_MODE` 独立选择分流方式，安全模式继续控制网页检索。

| 设置 | 行为 |
| --- | --- |
| `local` | 默认、本地分流。 |
| `shadow` | 对照 Jev 和本地分类，只记录标签与是否一致，按本地分类回复。 |
| `jev` | 采用可信的 Jev 分类，显式玩法范围按本地约束处理。无密钥、超时或异常时自动回退。 |

```bash
python -m stronghold set-secret JEV_API_KEY
python -m stronghold probe-jev
python -m stronghold route '700 阿还是拆点灵巧？'
```

运行 `set-secret` 后，等提示出现再粘贴密钥并按 Enter。输入时终端不会显示字符或星号。切到 `JEV_MODE=shadow` 或 `jev` 后可以执行 `probe-jev`。按 Ctrl+C 会取消录入，配置保持原值。

`probe-jev` 直接请求 TypeSafe，便于核对密钥和分类。`route` 检查机器人分流，允许本地回退。保存密钥后重启 `stronghold serve`。核心技能每轮从文件读取，编辑技能正文后，下一轮卫戍协议问题即可使用新内容。

TypeSafe 返回 HTTP 451 时，机器人在接下来的 5 分钟内使用本地分流，其间仍可运行 `probe-jev` 手动复测。若有可用的 HTTP(S) 代理，在 `.env` 填写 `JEV_PROXY_URL` 即可让 Jev 走该代理。先用 `probe-jev` 确认实际分类成功，再重启机器人。留空时 Jev 直连。OpenAI 继续使用部署机的代理环境变量。

## 切换模型或密钥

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

群内所有成员共享通过 `/ask` 形成的问答上下文。下次提问从同一讨论中检索最近及相关的问答，Bot 重启后可继续。保存的文本问答和群知识在 `data/group_memory.sqlite3`，由 `STRONGHOLD_GROUP_MEMORY_DB` 覆盖路径。备份或迁移时保留这个 SQLite 文件。普通群聊和 QQ 引用原文不采集。主模型可读到相关的问答和群知识摘录，群号、QQ 号、答复图片留在本机。

| 指令 | 用途 |
| --- | --- |
| `@小号 /ask 问题` | 查询卫戍资料、计算，或接着本群已有条件追问。 |
| `@小号 /memory 知识、条件和来源` | 整理并写入本群知识库。群贡献带原文、来源和待核验状态，供后续查阅。 |
| `@小号 /memory list` | 看最近的群知识与编号，可附关键词或 `#编号`。 |
| `@小号 /memory forget 编号` | 提交人或群主、管理员可以删除对应条目。 |
| `@小号 /new` | 群主或管理员开启新的共享讨论，旧问答留档，所有群知识继续可检索。 |
| `@小号 /sessions` | 查看当前讨论及各段的编号和首题。附编号可查看更早的讨论。 |
| `@小号 /resume 编号` | 群主或管理员切回指定讨论。之后全群的 `/ask` 沿用所选讨论的问答。 |
| `@小号 /config` | 查看生效的模型、模式和仿真进程数。群主及 `QQ_CONFIG_USER_IDS` 内的账号可修改。 |
| `@小号 /status` | 查看队列和工作模式。 |
| `@小号 /help` | 打开图文指令卡。 |

### 群内运行配置

每条指令前加 QQ 的真实 @。修改和提问共用队列，配置写入本机 `.env`，成功后对下一条请求生效。凭据继续用部署机的 `set-secret` 管理。由启动环境固定的字段应在部署端变更。

| 示例 | 配置内容 |
| --- | --- |
| `/config workers 32` | 仿真进程数，范围 1–64，受 CPU 配额限制。1 为串行。 |
| `/config provider deepseek` | 切换至已有密钥的 OpenAI 或 DeepSeek。 |
| `/config model gpt-6.2-sol` | 修改当前供应商的模型。 |
| `/config reasoning high` | 修改推理档位。 |
| `/config tier default`、`/config thinking on` | 设置 OpenAI 服务档位或 DeepSeek 思考开关。 |
| `/config mode local` | 选择本地资料模式。用 `online` 开启部署允许的联网资料工具。 |
| `/config jev shadow` | 选择 `local`、`shadow` 或 `jev` 分流。 |
| `/config citations on` | 显示数值答复的来源，默认关闭。用 `off` 隐藏。资料检索和计算继续保留来源。 |

报告的指标、对照表、图表和引用由本地计算结果或资料生成。回答模型可在同一轮结构化答复里为已存在的组件排序，并写结论和解释。固定 HTML 模板转义模型文字后，由 Playwright 的本地 Chromium 在离线模式以 2 倍分辨率截图。页面逻辑宽度 650px，长报告按组件分页，再以一条 OneBot 消息发送。累计伤害图使用实际采样时点。需要系统简体中文字体，例如 Noto Sans CJK SC。新部署机可用 `python -m playwright install --only-shell chromium` 安装浏览器。HTML 截图失败时回退到静态长图。图片渲染失败或桥接明确拒收时发带页脚的文字。 [Playwright 截图](https://playwright.dev/python/docs/screenshots) · [OneBot 图片消息](https://github.com/botuniverse/onebot-11/blob/master/message/segment.md#图片)

本轮所有主模型请求累计等待上限为五分钟。查库、仿真、排队和排版在模型计时范围外。群回复末尾汇总本条耗时、模型 API 请求次数和已返回的 token 用量。`gpt-6.2-sol` 标准档按公开费率估算美元模型费用，缓存命中、缓存写入按返回的用量计价，推理 token 已包含在输出内。发生超时、API 错误或缺少用量时，页脚标明原因与已计入费用的小计。项目实扣金额以 OpenAI 平台的 Spend 为准。 [模型价格](https://developers.openai.com/api/docs/models/gpt-6.2-sol) · [API 账单](https://help.openai.com/en/articles/10478918-reviewing-api-usage-and-costs)

数值和分流用 [标准测试题](tests/standard_questions.md) 核对。测试题附有预期结果和复算条件。

把 WebUI、OneBot 接口和日志留在部署机侧。LuckyLillia 的 HTTP 服务在默认日志级别可能记录令牌或消息，可在其 `settings.json` 中将 `logLevel` 设为 `warn`。 [LuckyLillia 配置文件说明](https://luckylillia.com/guide/config_file) · [OneBot HTTP 实现](https://github.com/LuckyLilliaDev/lucky-lillia-plugin-onebot11/blob/main/src/connect/http.ts)

宿主机的 glibc 过旧时，可用 `LUCKYLILLIA_CONTAINER_IMAGE` 指定当前用户 rootless Docker 中已有的兼容镜像。容器用宿主机回环连接本地 OneBot 上报，桥接状态继续保存在 `.luckylillia`。 [Rootless Docker 网络文档](https://docs.docker.com/engine/security/rootless/troubleshoot/)

## 计算覆盖

| 算例 | 本地工具 | 如何理解结果 |
| --- | --- | --- |
| 红蒂二、三技能对克莱门莎三技能，分普通、精锐，前 1–3 轮，带粮或茶 | `compare_skill_timing` | 用资料表的技力与持续时间算交集。每轮克莱门莎弹药消耗时间是输入，可以逐轮给不同值。 |
| 克莱门莎比较阿戈尔和灵巧，观察 30 秒特质、随机增伤与侵蚀 | `simulate_clementia_s3` | 固定单格地面目标。`battle_checkpoints_s` 给出首轮 S3 累计伤害，填写 `battle_duration_s` 可同时计算包含首轮 S3 前后普攻的统一时窗。技能期和时窗内的平均 DPS、标准误各自报告。 |
| 比较两套克莱门莎配置打第 15 回合领袖 | `compare_round15_clementia_bosses` | 用终极模拟六种隐秘核心的各自面板计算同一战斗时窗。主报告给六头等权均值，附录列各自结果，可显式指定固定减伤和狙击镜覆盖。 |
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

拿牌题未指定目标时，默认用终极模拟第 15 回合的胄、铳、管、械、茧、鳍。克莱门莎算例取 120 秒固定单体时窗，包含一次 S3 及技能前后的普攻，每头领袖每套方案默认 10,000 次。六头各占六分之一，逐头明细在附录。出手时间、首击前摇和末弹后恢复普通攻击仍是模型设定。多轮技能、站位、走位、阻挡、附属敌人、队友侵蚀联动及领袖阶段需要额外时间与目标信息。题目涉及吞噬敏感性时可指定吞噬点另算。新补丁的数值先核对来源与实测，再更新计算参数。

## 许可与本地数据

原创代码采用 [MIT 许可](LICENSE)。第三方文本、游戏名称和资料按各自权利声明处理，见 [第三方资料说明](THIRD_PARTY_NOTICES.md)。发行内容包含导入器、测试和配置样例。凭据、桥接登录状态、生成截图、群记忆和资料快照由部署者保存在本机。
