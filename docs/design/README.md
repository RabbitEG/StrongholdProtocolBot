# 「“全能的”可露希尔」数值分析终端 · 视觉原型

## 本地复现

示例使用固定算例。对照题每种配置仿真 500 次，报告包含 300 层和 500 层阿戈尔两种情况。安装 Playwright 的 Chromium 后，在仓库根目录生成当前版报告和 Help。

```bash
python -m playwright install chromium
python docs/design/fixtures.py
```

图片和 HTML 写入 `data/render-preview/production/`。仅需 HTML 时加 `--html-only`。运行 `python docs/design/render_prototype.py` 生成历史原型与 390 像素宽缩略图。

## 和原版画面的对照

| 官方主题 | 数值终端里的对应设计 |
| --- | --- |
| 模拟开始的窗体错位叠放，钴蓝标题栏与浅灰内面夹着细紫边。 | 报告、续页和 Help 共用一套错位窗口。左上露出次层窗体，标题以切角浅灰面呈现，粉、青只在边沿出现。 |
| 回合弹窗用灰底大字标明结果，回合数字与黄色收益读数分开。 | 结论独占第一屏。技能时间装进带扫线的计数器，提前的秒数落在小块黄色面板里，提示色和数据颜色分开。 |
| 商店卡片有斜肩、嵌入式级别标签和明暗分明的货架。 | 方案表标题用短切角标签，行面使用冷灰分隔。Help 的查询入口采用窄黄色操作块，示例和指令使用稳定的行列栅格。 |
| 倒计时装在斜置 CRT 中；可露希尔占据前景挂载位，给读数留下空间。 | 原创 CRT 放在标题右侧的前景位置，正文区域保持空白。图表用深色仪表壳包住浅色绘图区，保留坐标、单位和标记。 |
| 结算首读关键结果，HUD 小条读运行状态。 | 正文末尾把处理耗时、模型与费用放进一次收尾的暗色状态条；Help 无处理费用条。 |

[官方主题公告与实机演示](https://www.taptap.cn/moment/867730044699545227?group_id=53933) · [游戏内终端预览](https://prts.wiki/w/卫戍协议/终端主题一览) · [作战结束动效实录](https://www.bilibili.com/video/BV1NnWs6uEbU/?t=20)

Stronghold-Protocol 的 `ac_s_closur` 按 HUD、倒计时、准备和商店预制体分别渲染。窗口使用不对称九宫格，计数器使用主题位图数字，角色从独立层叠到窗口边缘。本原型用自己绘制的几何和系统字体实现对应层级。 [上游主题格式](https://github.com/sganggs/Stronghold-Protocol/blob/8c3c6696019b86a3c2340ff0382a557762913ea2/docs/THEMES.md) · [HUD 组件实现](https://github.com/sganggs/Stronghold-Protocol/blob/8c3c6696019b86a3c2340ff0382a557762913ea2/public/js/ui/prefab/hud.js#L139) · [窗口和数值字体实现](https://github.com/sganggs/Stronghold-Protocol/blob/8c3c6696019b86a3c2340ff0382a557762913ea2/public/js/ui/prefab/view.js#L635)

## 原型自检

- 标题区、结论、计数器、表格、图、正文、页脚和 Help 均已用真实尺寸查看。主报告表格的数字、单位和列标题在 390 像素宽度下可辨认。
- 默认 Help 保持一张，缩至手机宽度时高约 722 像素。管理员 Help 在完整说明的边界分页。
- 图例搭配颜色和点形，共用纵轴的图保留对应刻度。结论和正文使用实心底，网格限在页头和外壳。
- 官方截图只在本地研究中查看。交付的原型图不嵌入游戏贴图、角色、商标图稿、预制体或主题字体。

## 发布预览

- [数值报告首页](previews/report.png) · [对比图表](previews/report-chart.png)
- [快捷 Help](previews/help.png)
