# 第三方资料

PRTS Wiki 及各条目编辑者提供了本项目引用的公开游戏机制和数据。计算器及数据库检索结果保留对应页面与修订链接。公开的 [名册和来源索引](stronghold/data/reference-regulation-i-1.0.1.json) 记录页面、修订号和结构化名册字段。导入程序把所读取的正文按章节组织，供使用者本地生成可检索的 SQLite 资料库。

PRTS 的一般内容按 CC BY-NC-SA 4.0 授权，具体页面可另行声明。游戏原生文本、图片、动画和音频的权利归相应权利人。单独分发快照或摘录前，应核对涉及页面和材料的许可，保留来源、署名和许可信息。 [PRTS 使用帮助](https://prts.wiki/w/PRTS:使用帮助) · [PRTS 版权脚注](https://prts.wiki/w/MediaWiki:Copyright/zh) · [CC BY-NC-SA 4.0](https://creativecommons.org/licenses/by-nc-sa/4.0/)

[干员身份表](stronghold/data/operator-identities.json)仅列角色 ID、中文名和职业，依据 [PRTS 干员一览第 439147 版](https://prts.wiki/index.php?title=干员一览&oldid=439147)及[国服目录对应版本](https://github.com/Kengxxiao/ArknightsGameData/tree/947d8064edd40d0b0174d6cb87525d5153944d84/zh_CN/gamedata/excel)核对。[小图校验清单](stronghold/data/avatar-checksums.json)用于核验对应 ID 的文件，来源是 PRTS 各干员的头像文件页，例如[空弦](https://prts.wiki/w/文件:头像_空弦.png)。游戏头像不随源码和网页发布，使用者须自行确认所需权限。八种职业线条图标由本项目绘制。

QQ 报告和帮助界面参考了鹰角网络《明日方舟》卫戍协议终端主题「“全能的”可露希尔」。窗口层叠、计数器、表格及装饰用项目原创的几何样式实现，文字调用部署环境中的系统字体，图表由计算数据生成。设计参考包括官方展示、实机录屏和 Stronghold-Protocol 对 `ac_s_closur` 的实现说明。 [官方公告](https://ak.hypergryph.com/news/0787) · [官方主题演示](https://www.taptap.cn/moment/867730044699545227?group_id=53933) · [实机效果演示](https://www.bilibili.com/video/BV1NnWs6uEbU/?t=20) · [Stronghold-Protocol 主题指南](https://github.com/sganggs/Stronghold-Protocol/blob/master/docs/THEME-GUIDE.md)

官方截图、动图、游戏字体和角色贴图的权利归相应权利人。安装了 `data/design-reference/closure-terminal/` 下的本地透明图后，报告和帮助卡页头会从 `dsh-closure-pet` 的三张可露希尔表情图中随机选用一张。素材保存在本地数据目录，公开源码发行包不包含这些素材。 [PRTS 游戏内预览](https://prts.wiki/w/文件:卫戍主题_“全能的”可露希尔_预览.png) · [桌宠素材权利说明](https://github.com/fengshiyangrouguan/dsh-closure-pet/blob/6a8b77ff4918c0fb8df500d87fe138cd02687f31/NOTICE.md)

装备合成与携带规则还对照了 sganggs 的《卫戍协议：盟约》同人项目中的装备数据。该项目的自有代码采用 GPL-3.0-or-later，游戏数据适用原权利人的条款。本项目引用数据出处，发布包里保留自己的计算实现。 [装备数据来源](https://github.com/sganggs/Stronghold-Protocol/blob/master/data/versions/act3autochess-v3_1_1/items.json) · [上游项目许可说明](https://github.com/sganggs/Stronghold-Protocol#许可证)

部署方可单独安装固定提交的 Stronghold-Protocol，用本项目的 JSON 适配器运行逐帧仿真。Bot 发布包只包含适配器源码和独立编写的实验输入。上游代码、游戏数据和素材的适用条款见对应签出。 [固定提交的 LICENSE](https://github.com/sganggs/Stronghold-Protocol/blob/8c3c6696019b86a3c2340ff0382a557762913ea2/LICENSE) · [上游 NOTICE](https://github.com/sganggs/Stronghold-Protocol/blob/8c3c6696019b86a3c2340ff0382a557762913ea2/NOTICE.md)

QQ 写作技能改编自 starx237 的《自然语言写作规则》。本项目摘取并改写适合群聊和数值报告的规则，补充了工具、计算和报告格式的适用范围。改编版采用 CC BY 4.0 授权。 [Make AI-Writing More Readable](https://github.com/starx237/readable-ai-writing/tree/42b686c6d676f88743ee9827398db9492ed98e69) · [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/)

网页版的终端插画、界面图标和样式在本项目内绘制。浏览器计算使用 [Pyodide](https://pyodide.org/) 及其分发的 NumPy、Pillow、SQLite 组件，按需从 jsDelivr 加载。计算包内附 [pypinyin](https://github.com/mozillazg/python-pinyin) 及其许可证，见 `engine.zip` 中的 `pypinyin-licenses/`。各组件遵循其原许可。
