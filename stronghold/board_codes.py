"""Portable placements for a single regular lane. No player identity or saved keys."""
from base64 import b32encode, b32decode
from binascii import crc_hqx
import re

from . import board_loadout as kit, team_codes
from .reinforcements import REINFORCEMENTS


PARTY_CONTEXT = "普通轮按以下座次各守一路，计入联防。"
ASSAULT_CONTEXT = {
    2: "领袖战已知配对，甲左乙右，共享生命。",
    3: "领袖战已知配对，第一场甲左乙右，第二场丙独守，共享生命。",
    4: "领袖战已知配对，第一场甲左乙右，第二场丙左丁右，共享生命。",
}

PAIRING_CONTEXT = {
    n: f"领袖战配对未揭晓，遍历{n}队的全部分场和左右侧，共享生命。" for n in (2, 3, 4)
}

# Normal prep, unmodified terrain. Top to bottom, left to right within the
# player's 4 x 9 region. Compared with Match.deployMap and _legal on every map
# at 8c3c669, regulation-1.0.1-r10, for each ordinary operator in both forms.
# H = high tile. Placement takes traits into account, not just profession.
TILES = {
    2: ("-......--", "-......--", "-....----", "-....--.-"),
    3: ("---....--", "----.HH--", "-HH....--", "-.......-"),
    4: ("---------", "-......--", "-......--", "-..---..-"),
    5: ("--H...---", "--H...---", "--H.-.---", "-...-...-"),
    6: ("----H..--", "---H...--", "--H....--", "-.......-"),
    9: ("-......--", "-.....---", "-.-.H.---", "-...-...-"),
    10: ("-H.....--", "-H.....--", "-H.....--", "-.....-.-"),
    11: ("-......--", "-......--", "-.H-...--", "-.....---"),
    12: ("-.....---", "-...-..--", "-...-.---", "-.......-"),
}
_GROUND_ONLY = frozenset("""
乌尔比安 云迹 仇白 伊桑 余 佩佩 克莱门莎 凛御银灰 凯瑟琳 历阵锐枪芬 史尔特尔 塔露拉
塞雷娅 奥尔佳 宴 山 帕拉斯 幽灵鲨 归溟幽灵鲨 忍冬 怒潮凛冬 慕斯 折桠 拉普兰德
拜松 摆渡人 斥罪 斯卡蒂 星极 机械师 杰克 极光 棘刺 森蚺 水月 泡泡
海沫 涤火杰西卡 深巡 烈夏 焰尾 玛恩纳 瑕光 白铁 砾 维娜·维多利亚 罗比菈塔 耀骑士临光
老鲤 艾丝黛尔 艾丽妮 薇薇安娜 蛇屠箱 角峰 诗怀雅 贝洛内 赫德雷 赫拉格 车尔尼 野鬃
铸铁 锏 镜匠 隐德来希 霜叶 青枳 风丸 黍
""".split())
_TWO_SKILLS = frozenset("""
Miss.Christine 乌啾 云迹 伊桑 凯瑟琳 初雪 华法琳 卡达 历阵锐枪芬 吉星 哈洛德 地灵
复奏 夏栎 奥尔佳 奥斯塔 安哲拉 宴 寒檀 幽灵鲨 慕斯 截云 承曦格雷伊 折光
折桠 拉普兰德 拜松 摆渡人 旅骨 星极 星源 杰克 极光 水灯心 泡泡 波登可
海沫 深巡 深靛 渡桥 灰喉 烈夏 瑰盐 真理 砾 罗比菈塔 耶拉 至简
艾丝黛尔 莎草 蓝毒 蛇屠箱 褐果 角峰 诗怀雅 车尔尼 野鬃 铸铁 锡人 镜匠
阿米娅 陨星 雪猎 霜叶 青枳 风丸 风絮
""".split())
_DIR = ("RIGHT", "DOWN", "LEFT", "UP")
_FACE = "右下左上"
_BAD = "棋盘码有误或版本不支持，请原样复制 B1. 或 B2. 开头的整段。"
_CELL = re.compile(r"([A-D])([1-9])([上下左右↑↓←→]?)([*精]?)(?:S([1-3]))?", re.I | re.ASCII)


def is_board(value):
    return bool(re.match(r"^B[0-9]+\.", value, re.I | re.ASCII))


def stage_number(token):
    if not re.fullmatch("[0-9]{1,2}", token) or int(token) not in TILES:
        raise ValueError("普通轮图号可填 02、03、04、05、06、09、10、11 或 12。")
    return int(token)


def cell(u):
    return "ABCD"[12 - u["row"]] + str(u["col"] - 1)


def _validate(stage, units):
    if type(stage) is not int or stage not in TILES or not 1 <= len(units) <= 8:
        raise ValueError("请给普通轮图号和 1 至 8 名干员的站位。")
    seen, taken = set(), set()
    for u in units:
        if "items" in u and kit.equipment(u["items"]) != u["items"]:
            raise ValueError("请核对常驻装备名称和品质。")
        name, r, c = u["name"], u["row"], u["col"]
        if name not in team_codes._IDS or name in REINFORCEMENTS or name in seen:
            raise ValueError("棋盘只支持不重名的常驻干员，不含自选外援。")
        if (type(r) is not int or type(c) is not int or not 9 <= r <= 12 or not 2 <= c <= 10
                or u["dir"] not in _DIR or type(u["elite"]) is not bool
                or ("skill" in u and (type(u["skill"]) is not int or not 1 <= u["skill"] <= 3))):
            raise ValueError("请检查格子、方向、精锐和技能。")
        if u.get("skill") == 3 and name in _TWO_SKILLS:
            raise ValueError(f"{name}没有三技能，请选 S1 或 S2。")
        pos = cell(u)
        if pos in taken:
            raise ValueError(f"{pos} 已经有人了，请给{name}换一格。")
        kind = TILES[stage][12-r][c-2]
        if kind == "-":
            raise ValueError(f"图{stage:02} 的 {pos} 不能站人，请核对{name}的位置。")
        if kind == "H" and name in _GROUND_ONLY:
            raise ValueError(f"{pos} 是高台，{name}不能站这里。")
        seen.add(name)
        taken.add(pos)
    kit.validate_gear(units)


def parse(stage, members, tokens):
    if len(members) != len(tokens):
        raise ValueError(f"名单有{len(members)}人，请按顺序写{len(members)}个格子，用空格分隔。")
    units = []
    for name, token in zip(members, tokens):
        match = _CELL.fullmatch(token)
        if not match:
            raise ValueError(f"请核对{name}的格子，例如 B4左 或 B4左*S2，技能紧跟格子。")
        row, col, face, elite, skill = match.groups()
        face = face.translate(str.maketrans("→↓←↑", _FACE)) or "右"
        unit = dict(name=name, row=12-"ABCD".index(row.upper()), col=int(col)+1,
                    dir=_DIR[_FACE.index(face)], elite=bool(elite))
        if skill:
            unit["skill"] = int(skill)
        units.append(unit)
    _validate(stage, units)
    return units


def encode(stage, units, layers=None):
    _validate(stage, units)
    layers = kit.validate_layers({} if layers is None else layers)
    fields = [(i, layers[n]) for i, n in enumerate(kit.BONDS) if layers.get(n)]
    extended = bool(fields or any(u.get("items") for u in units))
    raw = bytearray([stage, len(units)] if extended else [stage])
    for u in units:
        pos = (12 - u["row"]) * 9 + u["col"] - 2
        flags = _DIR.index(u["dir"]) | (int(u["elite"]) << 2) | (u.get("skill", 0) << 3)
        raw.extend([team_codes._IDS[u["name"]], pos, flags])
        if extended:
            ids = [kit.ITEMS.index(name) for name in u.get("items", [])]
            raw.extend(ids + [0] * (2-len(ids)))
    for i, n in fields:
        raw.extend(((i << 10) | n).to_bytes(2, "big"))
    raw.extend(crc_hqx(raw, 0xffff).to_bytes(2, "big"))
    if len(raw) > 60:
        raise ValueError(f"这队的棋盘码最多带 {(56 - 5*len(units))//2} 条非零层数，其余可在提问时补充。")
    return ("B2." if extended else "B1.") + b32encode(raw).decode("ascii").rstrip("=")


def decode(value):
    """Legacy two-part reader. Refuse to discard a B2 board's layer data."""
    if not value.upper().startswith("B1."):
        raise ValueError(_BAD)
    stage, units, _ = read(value)
    return stage, units


def read(value):
    if not re.fullmatch(r"B(?:1\.[A-Z2-7]{10,44}|2\.[A-Z2-7]{15,96})", value, re.ASCII | re.I):
        raise ValueError(_BAD)
    body = value[3:].upper()
    extended = value[1] == "2"
    try:
        data = b32decode(body + "=" * (-len(body) % 8))
        stage, units = data[0], []
        start, width = (2, 5) if extended else (1, 3)
        end = start+width*data[1] if extended else len(data)-2
        if extended and (not 1 <= data[1] <= 8 or end > len(data)-2 or (len(data)-2-end) % 2):
            raise ValueError(_BAD)
        for i in range(start, end, width):
            index, pos, flags = data[i:i+3]
            u = dict(name=team_codes._V1[index], row=12-pos//9, col=2+pos%9,
                     dir=_DIR[flags & 3], elite=bool(flags & 4))
            if flags >> 3:
                u["skill"] = flags >> 3
            if extended and data[i+3]:
                u["items"] = [kit.ITEMS[n] for n in data[i+3:i+5] if n]
            units.append(u)
        layers = {}
        for i in range(end, len(data)-2, 2):
            field = int.from_bytes(data[i:i+2], "big")
            layers[kit.BONDS[field >> 10]] = field & 1023
        if encode(stage, units, layers) != value.upper():
            raise ValueError(_BAD)
    except (IndexError, ValueError) as error:
        raise ValueError(_BAD) from error
    return stage, units, layers


def _detail(u, compact):
    skill = f" S{u['skill']}" if "skill" in u else ""
    face = _FACE[_DIR.index(u["dir"])]
    quality = "精锐" if u["elite"] else "初始"
    where = cell(u) if compact else f"第{u['row']}行第{u['col']}列"
    gear = "佩戴" + "+".join(u["items"]) if u.get("items") else ""
    return f"{quality}{u['name']}{skill}在{where}朝{face}{gear}"


def _layers(layers):
    text = "、".join(f"{n}{layers[n]}" for n in kit.BONDS if layers.get(n))
    return "准备前已有层数为" + text + "。" if text else ""


def context(stage, units, label, layers=None):
    _validate(stage, units)
    text = f"{label}普通轮战场{stage:02}，按引擎行列，" + "，".join(_detail(u, False) for u in units) + "。"
    return text + _layers(kit.validate_layers(layers or {}))


def describe(stage, units, render, layers=None):
    token = encode(stage, units, layers)
    details = [_layers(layers)] if layers else []
    return "\n".join([token, f"普通轮图{stage:02}，按队伍顺序", *(_detail(u, True) for u in units), *details,
                      "可在码后加 格子=装备 或 盟约=层数 生成新码。未写技能按提问时的设置。",
                      render(f"/ask -队 {token} 第5轮只转一人，谁朝哪能少漏？")])


def guide(stage, render):
    rows = [f"图{stage:02} · 普通轮初始地形，A 到 D 从上往下，1 到 9 从左往右"]
    for letter, line in zip("ABCD", TILES[stage]):
        available = [str(i) + ("高" if v == "H" else "") for i, v in enumerate(line, 1) if v != "-"]
        rows.append(letter + " 行　" + ("、".join(available) or "没有可用格"))
    rows += ["高为高台。按名单顺序，每人一格，默认初始朝右，* 表示精锐，可加 S1 到 S3。",
             "例如 B4左*S2 表示 B 行第 4 格朝左，精锐二技能。", render("/team board 04 雪队 C5 B4左*S3 D2 B2 C7")]
    return "\n".join(rows)


def supplied(question):
    """Recover only the canonical, validated board lines in this ticket."""
    result = {}
    for line in question.splitlines():
        header = re.fullmatch(r"(本题|[甲乙丙丁]队)普通轮战场([0-9]{2})，按引擎行列，([^。]{1,700})。(?:准备前已有层数为([^。]{1,260})。)?", line)
        if not header:
            continue
        label, stage, detail, stacks = header.groups()
        units = []
        for part in detail.split("，"):
            match = re.fullmatch(r"(精锐|初始)([^ ，]{1,32})(?: S([123]))?在第(9|1[012])行第([2-9]|10)列朝([右下左上])(?:佩戴([^ ，]{1,72}))?", part)
            if not match:
                break
            quality, name, skill, row, col, face, items = match.groups()
            u = dict(name=name, row=int(row), col=int(col), dir=_DIR[_FACE.index(face)], elite=quality == "精锐")
            if skill:
                u["skill"] = int(skill)
            if items:
                u["items"] = items.split("+")
            units.append(u)
        try:
            layers = {k:int(v) for k, v in re.findall(r"([^、0-9]+)([0-9]{1,3})", stacks or "")}
            if context(int(stage), units, label, layers) == line:
                result[label] = (int(stage), {u["name"]:u for u in units}, layers)
        except ValueError:
            continue
    return result


def select_source(arguments, boards, question=""):
    """A single-lane experiment may use one of several alternatives on the ticket."""
    if "board_from" in arguments:
        seat = arguments.pop("board_from")
        if not isinstance(seat, str) or seat not in ("a","b","c","d"):
            raise ValueError("请用 a、b、c 或 d 选本次试打的棋盘。")
        label = "甲乙丙丁"["abcd".index(seat)] + "队"
        board = boards.get(label) or (boards.get("本题") if seat == "a" else None)
        if not board and boards and any(line.startswith(label+"干员为") for line in question.splitlines()):
            # A plain roster compared with a board shares the map only.
            return next(iter(boards.values()))[0], {}, {}
        if not board:
            raise ValueError(f"本题没有带入{label}的棋盘码，请核对所选座次。")
        return board
    if "本题" in boards:
        return boards["本题"]
    if any(layers or any(u.get("items") for u in team.values()) for _, team, layers in boards.values()):
        raise ValueError("本题有多队，单路试打请用 board_from 选 a、b、c 或 d，比较两盘须分别试打。")
    return None


def fill_defaults(arguments, groups, board, skills, *, seat=None):
    """Copy omitted fields by name. Explicit changes are left for the model and engine."""
    if not board:
        return skills
    stage, saved, layers = board
    arguments.setdefault("stage", stage)
    if layers:
        given = arguments.setdefault("layers", {})
        if isinstance(given, dict) and seat:
            given = given.setdefault(seat, {})
        if not isinstance(given, dict):
            raise ValueError("请按盟约名称填写准备前已有层数。")
        for key, n in layers.items():
            given.setdefault(key, n)
    resolved = dict(skills or {})
    for group in groups:
        for unit in group if isinstance(group, list) else ():
            if not isinstance(unit, dict) or not isinstance(unit.get("name"), str):
                continue
            original = saved.get(unit["name"])
            if not original:
                continue
            if "row" not in unit and "col" not in unit:
                unit.update(row=original["row"], col=original["col"])
            for key in ("dir", "elite"):
                unit.setdefault(key, original[key])
            if "items" in original:
                unit.setdefault("items", list(original["items"]))
            if "skill" in original and unit["name"] not in (skills or {}):
                unit.setdefault("skill", original["skill"])
                resolved[unit["name"]] = (original["skill"],)
    return resolved
