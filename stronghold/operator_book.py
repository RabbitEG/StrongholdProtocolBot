"""Main-game identity lookup, separate from in-mode aliases, traits and battle coverage."""
from collections import defaultdict
from contextlib import closing
from functools import lru_cache
from pathlib import Path
import json
import re
import sqlite3

from .operator_aliases import ALIASES, normalize
from .operator_data import read_form
from .operator_profile import ProfileError, profile_at
from .reinforcements import reinforcement_profile

# Never add these spellings to the combat simulation or the regular shop.
_NICKS = {
    **ALIASES, "阿能": "能天使", "苹果派": "能天使", "新能": "新约能天使",
    "水陈": "假日威龙陈", "假陈": "假日威龙陈", "叔叔": "玛恩纳", "银老板": "银灰",
    "42": "史尔特尔", "剑兔": "阿米娅(近卫)", "近卫兔": "阿米娅(近卫)",
    "奶兔": "阿米娅(医疗)", "医兔": "阿米娅(医疗)", "术兔": "阿米娅",
    "异德": "缄默德克萨斯", "异格德狗": "缄默德克萨斯", "德狗": "德克萨斯",
    "白咕咕": "白面鸮", "小火龙": "伊芙利特", "肥鸭": "菲亚梅塔", "小刻": "刻俄柏",
    "奶蒂": "浊心斯卡蒂", "异棘": "引星棘刺", "异w": "维什戴尔",
    "异格克洛丝": "寒芒克洛丝", "大克洛丝": "寒芒克洛丝", "m3": "Mon3tr",
}
_SEPARATORS = re.compile(r"[\s·._()\-'’“”\"「」【】]+")
_VARIANT = re.compile(r"^(?:异格|另一个|异)(.+)$")


def key(s):
    return _SEPARATORS.sub("", normalize(s))


def _connect(path):
    return sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)


class Catalog:
    def __init__(self, db):
        self.names = defaultdict(list)
        self.other = defaultdict(list)
        self.rows = {}
        self.families = defaultdict(list)
        self.nicknames = defaultdict(list)
        db.row_factory = sqlite3.Row
        # This query runs only on the first lookup of a new database generation.
        for item in db.execute(
                "SELECT f.*,json_extract(g.profile,'$.appellation') AS en,"
                "json_extract(g.profile,'$.rarity') AS rarity,json_array_length(g.profile,'$.skills') AS slots "
                "FROM forms f JOIN game_data g USING(char_id) ORDER BY char_id"):
            row = dict(item)
            name = row["name"]
            ident = row["char_id"]
            self.rows[ident] = row
            self.names[key(name)].append(ident)
            self.families[row["family"]].append(ident)
            base = name.partition("(")[0]
            for spelling in (row["en"], row["profession"] + base, base + row["profession"]):
                self.other[key(spelling)].append(ident)
            if row["kind"] == "mode":
                self.other[key(f"{name}{row['slots']}技能版")].append(ident)
        for family, members in self.families.items():
            if len(members) > 1 and family in self.rows:
                aliases = [i for i in members if i != family and self.rows[i]["kind"] == "normal"]
                if aliases:
                    self.other[key("异格" + self.rows[family]["name"])].extend(aliases)
        for alias, names in _NICKS.items():
            for name in names.split("/"):
                for ident in self.names.get(key(name), ()):
                    if key(alias) not in self.names:
                        self.other[key(alias)].append(ident)
                        self.nicknames[ident].append(alias)
        self.tokens = sorted(self.names.keys() | self.other.keys(), key=len, reverse=True)

    def matches(self, term, aliases=None):
        if term in self.rows:
            return [term]
        k = key(term)
        if k in self.names:
            return list(self.names[k])
        for custom in (getattr(aliases, "overrides", {}), getattr(aliases, "global_aliases", {})):
            if target := custom.get(normalize(term.strip())):
                return list(dict.fromkeys(i for n in target.split("/") for i in self.names.get(key(n), ())))
        if k in self.other:
            return list(dict.fromkeys(self.other[k]))
        if m := _VARIANT.fullmatch(k):
            ids = self.names.get(m[1], ())
            return list(dict.fromkeys(i for x in ids for i in self.families[self.rows[x]["family"]]
                                      if i != x and self.rows[i]["kind"] == "normal"))
        return []

    def short(self, ident):
        row = self.rows[ident]
        text = row["name"]
        if len(self.names[key(text)]) > 1:
            text += f"（{'临时' if row['kind']=='mode' else '本篇'}，{row['slots']}个技能）"
        return text

    def hints(self, question, aliases=None):
        text = key(question)
        found = []
        for token in self.tokens:
            if token not in text or len(token) < 2 or token.isdecimal():
                continue
            if token.isascii() and re.search(r"[a-z]", token) and not re.search(
                    rf"(?<![a-z]){re.escape(token)}(?![a-z])", text):
                continue
            found.extend(self.matches(token, aliases))
            text = text.replace(token, " ")
            if len(found) >= 8:
                break
        return list(dict.fromkeys(found))[:8]

    def choose(self, term, aliases=None):
        choices = self.matches(term, aliases)
        if len(choices) == 1:
            return choices[0]
        if not choices and len(key(term)) >= 2:
            choices = [i for n, ids in self.names.items() if key(term) in n for i in ids]
        if choices:
            return {"clarify": "请确认具体形态或版本。", "candidates": [
                {"label": self.short(i), "id": i, "branch": self.rows[i]["branch"]} for i in choices[:8]]}
        raise ProfileError("未查到这个干员名或简称，请补充国服全名或职业。")


@lru_cache(maxsize=3)
def _load(path, generation):
    with closing(_connect(path)) as db:
        if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='forms'").fetchone():
            return Catalog(db)
    return None


def catalog(path):
    try:
        stamp = path.stat()
        return _load(path, (stamp.st_dev, stamp.st_ino, stamp.st_size, stamp.st_mtime_ns))
    except (OSError, sqlite3.Error):
        return None


def membership(form):
    # Several deployed units reuse temporary actors. Only the shop name identifies
    # a regular piece. Where a playable template is specified, check its ID too.
    from .pool_state import snapshot
    pool = snapshot()
    name = form["name"].partition("(")[0]
    for piece in pool["operators"]:
        if piece["name"] != name or piece["special"] != (form["kind"] == "mode"):
            continue
        if form["kind"] == "template" or piece["branch"] != form["branch"]:
            if piece["prototype_id"] != form["char_id"]:
                continue
        return dict(version=pool["version"], kind="特殊" if piece["special"] else "常驻",
                    tier=piece["tier"], covenants=piece["covenants"])
    extra = reinforcement_profile(form["name"]) if form["kind"] == "normal" else None
    if extra:
        return dict(version=pool["version"], kind="已登记自选", tiers=extra["available_tiers"],
                    covenants=extra["covenants"])
    return dict(version=pool["version"], kind="非常驻")


def lookup(path: Path, aliases, name, **settings):
    if not isinstance(name, str) or not 1 <= len(name.strip()) <= 80:
        raise ProfileError("请提供干员全名或昵称。")
    if settings.get("module") is not None and (not isinstance(settings["module"], str)
                                              or not 1 <= len(settings["module"].strip()) <= 80):
        raise ProfileError("请提供模组代号或名称。")
    book = catalog(path)
    if book is None:
        raise ProfileError("国服干员资料暂不可用。")
    ident = book.choose(name.strip(), aliases)
    if isinstance(ident, dict):
        return ident
    with closing(_connect(path)) as db:
        form = read_form(db, ident)
        if not form or form["name"] != book.rows[ident]["name"]:
            raise ProfileError("资料更新中，请重试。")
        view = profile_at(form, **settings)
        rev = db.execute("SELECT revision FROM cn_version").fetchone() if db.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='cn_version'").fetchone() else None
        view["source"] = "国服资料" + (" " + rev[0][:9] if rev else "")
        row = db.execute("SELECT data FROM attack_ranges WHERE range_id=?", (view["range_id"],)).fetchone()
        view["range"] = [[g["row"], g["col"]] for g in json.loads(row[0])["grids"]] if row else []
    view["aliases"] = book.nicknames.get(ident, [])[:6]
    view["variants"] = [book.short(x) for x in book.families[form["family"]] if x != ident]
    view["stronghold"] = membership(form)
    return view


TOOL_NAME = "lookup_cn_operator"
_FIELDS = {
    "name": {"type": "string", "description": "尽量保留原称呼。收到多个候选时按玩家限定选对应 id，无法区分时询问。"},
    "elite": {"type": ["integer", "null"], "description": "精英阶段 0、1、2。"},
    "level": {"type": ["integer", "null"], "description": "当前阶段内的干员等级。"},
    "trust": {"type": ["integer", "null"], "description": "信赖百分比整数 0 至 200。"},
    "potential": {"type": ["integer", "null"], "description": "潜能 1 至 6，默认1。"},
    "skill": {"type": ["integer", "null"], "description": "技能序号 1 至 3，null 列所有技能。"},
    "rank": {"type": ["integer", "null"], "description": "技能等级 1 至 7，专一至专三分别为 8、9、10。"},
    "module": {"type": ["string", "null"], "description": "模组代码、末字母或名字，null 表示不装。"},
    "module_level": {"type": ["integer", "null"], "description": "模组等级 1 至 3，选中模组后默认3。"},
    "card": {"type": "boolean", "description": "玩家要资料卡、整体介绍或问某某什么情况时为 true。单项查数、对比计算传 false。"},
}
TOOL = {
    "type": "function", "name": TOOL_NAME, "strict": True,
    "description": "查国服干员本篇资料，含池外、异格、转职。每次一人一种练度，可同时多次。"
                   "未指定填 null，默认最高精英与等级、信赖100%、一潜、无模组、每个技能列可达最高档。"
                   "仅 stronghold 字段表示卫戍身份，其他均非卫戍面板。天赋特性列原效果，module.effects 另列装备后变化。",
    "parameters": {"type": "object", "properties": _FIELDS, "required": list(_FIELDS), "additionalProperties": False},
}
GUIDE = (
    "\n可以用 lookup_cn_operator 查国服干员资料。泛问一名干员什么情况、想看干员卡或整体介绍，请查完整资料，"
    "skill 留空、card 传 true。系统将展示所选卡片，回复只需一两句指出定位亮点，避免照抄。"
    "单项查询、比较或推算传 false，分别查每种练度。默认数值与条件以工具为准。明确同一问题的追问只改指定条件。"
    "资料工具自带国服昵称、异格与模式角色消歧。不得用全文检索相似段落猜人。"
    "若同名或异格有多个候选且没有充分线索，列候选请玩家选择。已核对的消歧提问用 answered，续算无法替玩家选人。"
    "有 correction 时按其中的实战边界解释，区分游戏文案。资料卡自带练度和数据，请将卡片的 conditions 留空，不要重复。"
    "stats.total 是局外面板，未计入天赋、技能或关卡，不叠加显示在括号内的潜能增量。"
    "模组若标注 scope，专属效果只适用于所示范围。summons 按召唤物分别列出变化，持有上限与同时部署上限分开。"
    "不要把基础值当卫戍数值，是否常驻和是否能模拟是不同问题。"
)
_SCOPE = re.compile(r"资料卡|干员卡|图鉴|干员档案|干员资料|干员介绍|什么情况|啥情况|什么定位|简单介绍|介绍一下|"
                    r"精[012零一二](?!锐)|精英[012零一二]|专[123一二三精]|潜能|[一二三四五六1-6满]潜|信赖|模组|"
                    r"干员面板|满级面板|[本主]篇|本体|普通关卡|常规关卡|初始面板")
_MODE = re.compile(r"卫[戍戌]|终极模拟|规程|盟约|合约层|叠层|领袖|商店|刷新|精锐|进阶|转职器|转职球|"
                   r"开局|上场|局内|补位|配队|装备|几阶|卡池|第[0-9一二三四五六七八九十]+轮|[0-9]层", re.I)
_SINGLE = re.compile(r"(?:请|帮我|想|能否|能不能|来|看|给|介绍|查|下|个|一张|干员|的|资料卡|资料|图鉴|"
                     r"情况|什么|啥|介绍|面板|本体|呢|啊|嘛|吧|吗|[？?！!。,.，\s])+")


_DOSSIER = re.compile(r"资料卡|干员卡|图鉴|干员档案|干员资料|干员介绍|本篇|本体|普通关卡|常规关卡")
_TRAINING_FIELD = re.compile(r"技能|技力|面板|攻击|防御|攻速|费用|生命|法抗|信赖|模组|潜能|特性|天赋|等级|专精|"
                             r"什么情况|啥情况|什么定位|介绍|再部署|阻挡|分支")
_MODE_DECISION = re.compile(r"适合|配装|选谁|选哪|哪队|带谁|怎么配|搭配|阵容|转职|层数|输出|伤害|打桩|仿真|模拟|dps", re.I)


def hint(book, question, aliases):
    """Add catalog context to routing only for a recognizable dossier question."""
    if book is None or len(question) > 500 or _MODE.search(question) or not _SCOPE.search(question):
        return ""
    if not _DOSSIER.search(question):
        if _MODE_DECISION.search(question) or not _TRAINING_FIELD.search(question):
            return ""
        if aliases is not None and any(aliases.kind(n) == "alliance" for n in aliases.mentioned(question)):
            return ""
    found = book.hints(question, aliases)
    if not found:
        term = _SINGLE.sub("", question)
        found = book.matches(term, aliases) if term else []
    if not found and not re.search(r"资料卡|干员卡|图鉴|干员资料|干员档案", question):
        return ""
    titles = "、".join(book.short(i) for i in found[:6])
    return "国服本篇干员资料" + (f"候选为{titles}" if titles else "")


def previous_forms(book, questions, aliases):
    """Take actor IDs from the selected thread. Never import its numeric settings."""
    if not book:
        return []
    for question in reversed(questions):
        if ids := book.hints(question, aliases):
            return [dict(name=book.short(i), branch=book.rows[i]["branch"],
                         related=[book.short(j) for j in book.families[book.rows[i]["family"]] if j != i])
                    for i in ids]
    return []


def mixed(text):
    return bool(re.search(r"本篇|本体|国服干员|资料卡|干员卡|图鉴|干员资料|信赖|满级基础|"
                          r"(?:什么情况|啥情况).{0,12}(?:分支|职业|常驻)", text))


def run(path, aliases, args):
    if set(args) - _FIELDS.keys() or type(args.get("card", False)) is not bool or "name" not in args:
        raise ProfileError("请核对干员姓名和练度参数。")
    result = lookup(path, aliases, **{k: v for k, v in args.items() if k != "card"})
    if result.get("id"):
        result["card"] = args.get("card", False)
    return result
