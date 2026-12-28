"""Portable ordered rosters. A code contains only public catalog numbers."""
from base64 import b32decode, b32encode
from binascii import crc_hqx
import re


# Immutable wire IDs for T1. Never renumber an entry, including retired names.
_V1 = tuple("""
Miss.Christine Mon3tr W 乌啾 乌尔比安 云迹 仇白 伊桑 伺夜 余 佩佩 克莱门莎
冻河 凛御银灰 凯瑟琳 初雪 华法琳 卡涅利安 卡达 历阵锐枪芬 可露希尔 史尔特尔 吉星 哈洛德
圣聆初雪 地灵 塔露拉 塞雷娅 复奏 夏栎 夕 夜莺 奥尔佳 奥斯塔 妮芙 安哲拉
安洁莉娜 宴 寒檀 山 帕拉斯 幽灵鲨 异客 引星棘刺 归溟幽灵鲨 忍冬 怒潮凛冬 慕斯
截云 承曦格雷伊 折光 折桠 拉普兰德 拜松 摆渡人 斥罪 斯卡蒂 旅骨 星极 星源
机械师 杰克 极光 棘刺 森蚺 歌蕾蒂娅 水月 水灯心 泡泡 波登可 流明 浊心斯卡蒂
海沫 涤火杰西卡 淬羽赫默 深巡 深靛 渡桥 温蒂 溯光星源 灰喉 灵知 烈夏 烛煌
焰尾 玛恩纳 瑕光 瑰盐 白铁 真理 真言 砾 空弦 纯烬艾雅法拉 维什戴尔 维伊
维娜·维多利亚 缪尔赛思 罗比菈塔 耀骑士临光 老鲤 耶拉 至简 艾丝黛尔 艾丽妮 艾雅法拉 荒芜拉普兰德 莎草
莫菲丝 蓝毒 蕾缪安 薇薇安娜 蛇屠箱 褐果 角峰 诗怀雅 贝洛内 赤刃明霄陈 赫德雷 赫拉格
车尔尼 远牙 迷迭香 逻各斯 遥 酒神 重岳 野鬃 铃兰 铸铁 锏 锡人
镜匠 阿米娅 陨星 隐德来希 雪猎 霍尔海雅 霜叶 青枳 风丸 风絮 魔王 鸿雪
黍 黑键
""".split())
_IDS = {name: i for i, name in enumerate(_V1)}
_BAD = "队伍码不完整或版本不支持，请原样复制包括 T1. 在内的整段。"


def encode(members):
    if not 1 <= len(members) <= 8 or len(set(members)) != len(members) or set(members) - _IDS.keys():
        raise ValueError("这份名单无法生成队伍码，请确认干员姓名与版本。")
    raw = bytes(_IDS[name] for name in members)
    # Two bytes detect copy errors. No author, timestamp, group or database key.
    data = raw + crc_hqx(raw, 0xffff).to_bytes(2, "big")
    return "T1." + b32encode(data).decode("ascii").rstrip("=")


def is_code(value):
    return "." in value


def decode(value, allowed):
    if not re.fullmatch(r"T1\.[A-Z2-7]{5,16}", value, flags=re.ASCII | re.I):
        raise ValueError(_BAD)
    body = value[3:].upper()
    try:
        data = b32decode(body + "=" * (-len(body) % 8))
        members = [_V1[i] for i in data[:-2]]
    except (IndexError, ValueError) as exc:
        raise ValueError(_BAD) from exc
    if (not members or len(set(members)) != len(members) or set(members) - allowed
            or encode(members) != value.upper()):
        raise ValueError(_BAD)
    return members
