# 卫戍协议 · 数值终端

[打开网页](https://rabbiteg.github.io/StrongholdProtocolBot/) · [查看发布分支](https://github.com/RabbitEG/StrongholdProtocolBot/tree/gh-pages) · [数据来源](../THIRD_PARTY_NOTICES.md)

网页不调用大模型，也不用登录 QQ。点首页的搜索框或按 `/`，输入干员昵称、装备、盟约或工具名称。手机点左上角菜单，打开「全部工具」后勾选「只看可运行」即可按当前环境筛选。

## 先试一局

1. 打开「Ban 位分析」，输入 `MATK`，或选择「确认本局信息」截图。也可以手选核心与附加盟约各五个，或一次抽取 1 至 30 组。选中一局后，在留池名单把阶级设为 4，可看到 14 名常规干员。
2. 打开「商店招募」，选择目标、商店本数和查看排数。页面沿用本局禁用条件。清除侧栏代号后按未知 Ban 计算。详细计算可以填写库存等条件。
3. 在「全部工具」搜索「Ban 位与卡池」，点「算组合概率」。示例中的干员名和数量都能改，也可增加事件、填写已知条件。点「带入本局」后，条件概率会限定在该局。点「恢复示例」可重新开始。
4. 搜索「单次伤害」，改动攻击力、防御或法抗，按「开始计算」。展开「更多条件」调整减伤等参数，结果可以打印或存为 PDF。点星标收藏工具，「我的记录」能重新填入最近 30 组成功计算的参数。

## 功能和依赖

| 运行位置 | 可用内容 |
| --- | --- |
| GitHub Pages | Ban 截图识别、代号与随机抽取、商店概率曲线、回合速查、图鉴、别名、队伍保存与分享、收藏和计算记录。另有 43 项计算工具，含卡池、概率、伤害、技能、装备、阵容规划、跨轮经济和参数扫描 |
| 本机规程资料库 | 增加规程原文检索、特质全文筛选、技能叠层、追层时点计算 |
| 本机国服干员目录 | 增加按练度查询干员面板、技能、模组和天赋 |
| 规程资料库与独立战斗引擎 | 增加 15 项战斗查表、守线、阵容与逐帧实验工具 |
| 规程资料库与配套独立计算器 | 增加商店操作推演、理论输出校验。独立程序和数据需自行安装，公开仓库不分发。DPS 校验还需运行 `python -m playwright install chromium` |
| Linux 本机显式开启隔离环境 | 增加自定义 Python 数值计算，启动时检查隔离是否可用 |

以上覆盖当前 63 项命令行工具和两项本机资料查询。缺少依赖时仍可查看参数和示例。复杂的自定义对照、任意键值映射可用 JSON 填写。高级输入展开时以其中的 JSON 为准。每个示例都有自己的模拟条件，请先核对。游戏池、职业和特质分类采用规程序列 Ⅰ 1.0.1 快照。商店概率采用社区引擎库存模型，假设详见网页和[计算说明](../docs/calculation-methods.md)。

浏览器版初次运行计算或识图时会从 jsDelivr 下载 Pyodide 0.28.3 与所需组件。计算在浏览器工作线程执行，首次使用需联网，加载失败可重试。截图不会发给计算服务。个人队伍、别名、收藏、本局和计算记录保存在当前浏览器，清除站点数据后重置。分享队伍时链接包含所选干员。自定义脚本不写入计算记录。群管理、私有对话和模型配置留在 QQ 部署端。

## 干员小头像

图鉴、搜索、队伍、留池名单、商店目标和部分计算结果默认显示姓名与职业图标。点击「干员图鉴 → 本地头像」或「使用指南 → 选择本地头像」，可多选有权使用的 PNG。可以只选常用干员。成功导入会替换上一次选择，点「清除」或刷新页面即可恢复职业图标。图片只在当前页面使用，不会上传、写入收藏或带进分享链接。

文件名用角色 ID，例如空弦是 `char_332_archet.png`。请按[身份表](../stronghold/data/operator-identities.json)区分异格和转职形态。每张最多 128 KiB，内容须与该 ID 的[核验版本](../stronghold/data/avatar-checksums.json)一致。网页在选择时才读取本站校验清单，需使用 HTTPS 或本机回环地址。校验失败会提示，未匹配的角色仍可按姓名查找。[本地文件核验与维护](../README.md#干员小头像) · [来源与使用范围](../THIRD_PARTY_NOTICES.md)

## 免费部署到 GitHub Pages

预构建页面在 `gh-pages` 分支根目录。公开仓库可使用 GitHub Free 的 Pages。

1. 打开仓库的 [Settings → Pages](https://github.com/RabbitEG/StrongholdProtocolBot/settings/pages)。
2. 在 **Build and deployment** 下把 **Source** 设为 **Deploy from a branch**。
3. 选择 **gh-pages** 和 **/ (root)**，点 **Save**。等待 Pages 发布完成，点 **Visit site**。原仓库地址为 <https://rabbiteg.github.io/StrongholdProtocolBot/>。
4. 如果刚启用时显示 404，到仓库 **Actions** 检查 Pages 的构建结果。详见 [GitHub 官方发布源说明](https://docs.github.com/en/pages/getting-started-with-github-pages/configuring-a-publishing-source-for-your-github-pages-site)。

Fork 的仓库可使用自己的 `https://用户名.github.io/仓库名/`。如果只复制了主分支，先在自己仓库的干净检出目录按下节安装依赖，运行 `python web/publish.py` 创建发布分支。脚本仅从远端 main 对应的提交重新构建，发布前检查分支归属，使用本机 Git 凭据普通推送，不强推。将来更新主分支后再运行一次即可刷新站点。源码同步与静态网页发布相互独立。

## 本机运行

在项目根目录使用 Python 3.11。已经安装项目依赖时可直接构建。输出目录必须为空，重复构建可以换一个新的 `--out` 目录。

```bash
python3.11 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
python web/build.py --out dist
python web/server.py --site dist --port 8765
```

打开 <http://127.0.0.1:8765/>。仅预览静态版本可用 `python -m http.server 8765 --bind 127.0.0.1 --directory dist`。不要直接双击 HTML 文件。

需要本机扩展时先按需建立资料库，再重新启动服务。两项导入命令会联网获取游戏资料。

```bash
python -m stronghold.ingest --all-operators
python -m stronghold.operator_index --sync-cn
```

如已按[战斗仿真说明](../README.md#通用战斗仿真)安装引擎，可额外传入 `--engine-root /path/to/Stronghold-Protocol --engine-node /path/to/node`。本机服务只监听回环地址，拒绝跨站提交，使用同源的 `/api/status` 与 `/api/calc`。可选的 `--sandbox` 默认关闭，依赖项目的 Linux 隔离环境，仅运行自己确认过的脚本。本机计算停止等待后，已提交的子进程可能继续到结束或超时。

## 回归检查

```bash
python -m playwright install chromium
python -m unittest web.test_server web.py.test_adapter web.test_site
WEB_RUNTIME_TEST=1 python -m unittest web.test_site
```

最后一条会访问运行环境 CDN，并在模拟 GitHub Pages 子路径的 Chromium 页面逐一提交浏览器可运行的计算表单。测试使用合成输入，完整资料库与系统隔离测试会根据设备能力跳过。
