"""Mechanics that can be answered from a verified regulation snapshot."""

import re

from .calculator import COVENANTS
from .operator_aliases import normalize


DEVOUR_RAID_PATCH = "1.0.1"

_EGIR_DEVOUR = re.compile(r"阿戈尔|吞噬")
_BUFF_PERSISTS = re.compile(
    r"能不能吃到|能否吃到|还能(?:吃|享受|拿到|获得)|还吃得到|吃得到吗|"
    r"(?:会|是否|能否)(?:保留|继承|重算|消失|清空)|"
    r"保留|还在吗|还算吗|会掉吗|会没吗|丢(?:吗|了吗|失)|(?:加成|吞噬).{0,8}(?:还在|还有效|会掉)"
)
_REQUESTS_VALUES = re.compile(
    r"仿真|模拟|数值对比|dps|秒伤|累计伤害|伤害占比|(?:多少|几点|几秒|几层|几格)(?:攻|伤害|阻挡|秒)?",
    re.I,
)
_OTHER_VERSION = re.compile(r"序列\s*(?:ii+|iv|[二三四2-4])|旧版本|上一版本|前一版本", re.I)
_EXPLICIT_PATCH = re.compile(r"(?<![\d.])\d+\.\d+\.\d+(?![\d.])")


def asks_about_devour_after_raid(question: str) -> bool:
    """Recognize carryover questions while leaving quantitative comparisons to the engine."""
    text = normalize(question)
    return bool(
        "突袭" in text
        and _EGIR_DEVOUR.search(text)
        and _BUFF_PERSISTS.search(text)
        and not (_REQUESTS_VALUES.search(text) or _OTHER_VERSION.search(text))
        and all(version == DEVOUR_RAID_PATCH for version in _EXPLICIT_PATCH.findall(text))
    )


def devour_raid_evidence(patch: str | None) -> dict | None:
    if patch != DEVOUR_RAID_PATCH:
        return None
    return {
        "patch": DEVOUR_RAID_PATCH,
        "sources": [COVENANTS],
        "devour": {
            "时机": "战斗开始",
            "选取依据": "当时的格位、朝向和标记传播",
            "取得属性": ["被标记单位的基础攻击力（最终加算）", "被标记单位的阻挡数"],
        },
        "raid": {"处理方式": "保留技力再部署", "固有增益": "突袭自身的攻击力和生命值增幅另结算"},
        "interaction": {
            "保留开战吞噬攻击力": True,
            "保留开战吞噬阻挡数": True,
            "按落点重算吞噬": False,
            "范围": "灵巧光环、部署特质等独立增益各按范围、持续时间及再部署规则结算",
        },
        "verification": {
            "方法": "规程 1.0.1 锁定版本引擎复测",
            "确实触发突袭换位": True,
            "位移前后吞噬攻击增量": [700, 700],
            "位移前后吞噬阻挡增量": [2, 2],
        },
    }
