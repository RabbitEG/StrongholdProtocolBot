"""Stable B2 equipment and permanent-layer fields. No free-form text in a token."""
from collections import Counter
import re

from . import gear_picks
from .ban_codes import ADDON, CORE
from .equipment_rules import _FUSIONS, _MERGEABLE

# Wire order is independent of live catalog iteration and group aliases.
# Ordinary non-consumable equipment IDs compared with 8c3c669, regulation r10.
BONDS = CORE + ADDON + ("投资人",)
ITEMS = ("", *"""
M3茧甲 不屈弹射器 不退者之盾 不退者力场 不退者卫护系统 乌萨斯呼吸器 伊比利亚骨刺刀 伪装服 佣兵名牌
加速维式重锤 动能加速器 动能单手弩 动能轰击弩 卡西米尔竞技旗 卫戍推荐信 双模机械臂 变形同构体 叙拉古正装 可靠怀表
坚固维式重锤 坚守盾牌 多功能补剂 天马之枪 天马之盔 天马之耀 奥术法阵 战栗维式重锤 护盾无人机 歌利亚头盔
汲取者之喙 汲取者之心 汲取者之镰 源石溶剂 灵巧涡轮手套 灼燃维式重锤 炎国短刀 瓶装烈性反应 电流维式重锤
突袭手雷 精准狙击镜 终极维式重锤 维式重锤 聚合急救箱 莱塔尼亚小鼓 萨尔贡浓茶 虹彩活血饮料 蜂鸣器 谢拉格不融冰
迅捷作战粮 金M3茧甲 金不屈弹射器 金乌萨斯呼吸器 金伊比利亚骨刺刀 金伪装服 金佣兵名牌 金加速维式重锤
金卡西米尔竞技旗 金卫戍推荐信 金双模机械臂 金叙拉古正装 金可靠怀表 金坚固维式重锤 金坚守盾牌 金多功能补剂
金奥术法阵 金战栗维式重锤 金护盾无人机 金歌利亚头盔 金源石溶剂 金灵巧涡轮手套 金灼燃维式重锤 金炎国短刀
金瓶装烈性反应 金电流维式重锤 金突袭手雷 金精准狙击镜 金维式重锤 金聚合急救箱 金莱塔尼亚小鼓 金萨尔贡浓茶
金虹彩活血饮料 金蜂鸣器 金谢拉格不融冰 金迅捷作战粮 金阿戈尔重刃 金雪祀之衣 阿戈尔重刃 雪祀之衣
驱逐者瓦斯 驱逐者警棍 驱逐者防暴装备
""".split())


def equipment(values):
    labels = [gear_picks._label(g) for g in gear_picks._read(values, 2)]
    if any(name not in ITEMS for name in labels):
        raise ValueError("请用已核对的常驻穿戴装备。")
    return labels


def validate_gear(units):
    counts = Counter(i for u in units for i in u.get("items", ()))
    for item, n in counts.items():
        if item in _MERGEABLE and n > 1:
            raise ValueError(f"两件基础{item}会自动合成，请填合成后的装备。")
    for pair, product in _FUSIONS.items():
        if pair <= counts.keys():
            raise ValueError(f"这两件装备会自动合成{product}，请填合成后的装备。")


def validate_layers(layers):
    if (not isinstance(layers, dict) or any(k not in BONDS or type(n) is not int or not 0 <= n <= 999
                                            for k, n in layers.items())):
        raise ValueError("该盟约无法叠层或层数有误，请按盟约全名给准备前的 0 至 999 层。")
    return layers


def edit(units, layers, changes, cell):
    """Mutate only a freshly decoded board. One expression per wearer or bond."""
    positions = {cell(u): u for u in units}
    members = {u["name"]:u for u in units}
    changed = set()
    for token in changes:
        match = re.fullmatch(r"([^=＝]{1,32}?)(?:\.([12]))?[=＝](.{1,72})", token)
        if not match:
            raise ValueError("装备写 锏=金精准狙击镜+可靠怀表，只改第一格写 锏.1=炎国短刀，层数写 谢拉格=190。")
        key, slot, value = match.groups()
        if key in BONDS:
            if slot or key in changed or not re.fullmatch(r"[0-9]{1,3}", value):
                raise ValueError("每个可叠盟约只填一次 0 至 999 的整数，填 0 清除。")
            changed.add(key)
            if int(value):
                layers[key] = int(value)
            else:
                layers.pop(key, None)
            continue
        unit = members.get(key) or positions.get(key.upper())
        if not unit:
            raise ValueError("请用棋盘中的干员全名、格子或可叠层盟约全名。")
        if unit["name"] in changed:
            raise ValueError("每人只改一次，同时换两件请用加号连接。")
        changed.add(unit["name"])
        values = [] if value == "无" else equipment(re.split("[+＋]", value))
        if slot:
            old = list(unit.get("items", []))
            i = int(slot)-1
            if len(values)>1 or i >= len(old):
                raise ValueError("只能按序号替换或卸下已穿的一件。要重填整套请用 干员名=第一件+第二件。")
            old[i:i+1] = values
            values = equipment(old)
        if values:
            unit["items"] = values
        else:
            unit.pop("items", None)
    validate_gear(units)
