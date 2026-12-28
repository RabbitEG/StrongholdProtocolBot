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
from .operator_profile import ProfileError, STAT_NAMES, profile_at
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
                "json_extract(g.profile,'$.rarity') AS rarity,json_array_length(g.profile,'$.skills') AS slots,"
                "json_array_length(g.profile,'$.phases')-1 AS elite_cap,"
                "json_extract(g.profile,'$.phases[' || (json_array_length(g.profile,'$.phases')-1) || '].maxLevel') "
                "AS level_cap,"
                "json_extract(g.profile,'$.phases[' || (json_array_length(g.profile,'$.phases')-1) || "
                "'].attributesKeyFrames[1].data.atk') AS max_atk,"
                "json_extract(g.profile,'$.favorKeyFrames[1].data.atk') AS full_atk "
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
        for ident, row in self.rows.items():
            if len(self.names[key(row["name"])]) > 1:
                self.other[key(self.short(ident))].append(ident)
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
        # Only join exact, playable templates. Many regular pieces use a
        # different actor's prototype, which is not a valid name match.
        self.roster_templates = {row["name"].partition("(")[0]: row for row in self.rows.values()
                                 if row["kind"] == "template" and membership(row)["kind"] == "常驻"}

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

    def form_index(self, question, previous, aliases):
        """Expose actual form IDs and caps without treating a substring as a selection."""
        current = self.hints(question, aliases)
        if not current:
            current = self.matches(_SINGLE.sub("", question), aliases)
        prior = []
        for old in reversed(previous):
            prior = self.hints(old, aliases) or self.matches(_SINGLE.sub("", old), aliases)
            if prior:
                break
        found = dict.fromkeys([*current, *prior])
        if re.search(r"形态|职业|版|异格|分支|转职|常驻", question):
            for i in tuple(found):
                for alt in self.families[self.rows[i]["family"]]:
                    found.setdefault(alt)
        result = []
        for i in list(found)[:12]:
            r = self.rows[i]
            info = dict(id=i, 名称=self.short(i), 职业=r["profession"], 分支=r["branch"],
                        来源="题中候选" if i in current else "上文候选" if i in prior else "关联形态",
                        最高练度=f"精{r['elite_cap']} {r['level_cap']}级", 技能数=r["slots"])
            if re.search(r"满级|满练|基础攻击|面板攻击|比刚才|比之前", question):
                info["最高等级基础攻击（未加信赖）"] = r["max_atk"]
                if r["kind"] != "mode":
                    info["满信赖攻击加成"] = r["full_atk"]
            if r["kind"] == "mode":
                info["临时角色"] = "信赖填 null，不套用普通信赖"
            if _MODE.search(question) or "形态" in question or "版" in question:
                info["卫戍身份"] = membership(r)
            result.append(info)
        return result

    def choose(self, term, aliases=None):
        choices = self.matches(term, aliases)
        if len(choices) == 1:
            return choices[0]
        if not choices and len(key(term)) >= 2:
            choices = [i for n, ids in self.names.items() if key(term) in n for i in ids]
        if choices:
            return {"clarify": "用题目或追问中的限定选 id。仍有多个可能时，候选信息已经核实，"
                               "直接列候选请玩家选，不先查某张卡。",
                    "candidates": [dict(label=self.short(i), id=i, branch=self.rows[i]["branch"],
                                        profession=self.rows[i]["profession"], skills=self.rows[i]["slots"],
                                        stars=int(self.rows[i]["rarity"][-1])) for i in choices[:8]]}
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
        phases = form["profile"]["phases"]
        view["level_caps"] = {f"精{n}": stage["maxLevel"] for n, stage in enumerate(phases)}
        if form["kind"] != "mode":
            view["effective_trust_percent"] = min(view["trust"], 100) // 2 * 2
            view["full_trust_bonus"] = {
                k: form["profile"]["favorKeyFrames"][-1]["data"][k] for k in view["stats"]["trust"]
            }
        rev = db.execute("SELECT revision FROM cn_version").fetchone() if db.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='cn_version'").fetchone() else None
        view["source"] = "国服资料" + (" " + rev[0][:9] if rev else "")
        row = db.execute("SELECT data FROM attack_ranges WHERE range_id=?", (view["range_id"],)).fetchone()
        view["range"] = [[g["row"], g["col"]] for g in json.loads(row[0])["grids"]] if row else []
    view["form_label"] = book.short(ident)
    view["potential_by_rank"] = {str(n): text for n, text in enumerate(view["potential_steps"], 2)}
    view["aliases"] = book.nicknames.get(ident, [])[:6]
    view["variants"] = [book.short(x) for x in book.families[form["family"]] if x != ident]
    view["stronghold"] = membership(form)
    return view


TOOL_NAME = "lookup_cn_operator"
_FIELDS = {
    "name": {"type": "string", "description": "尽量保留原称呼。收到多个候选时按玩家限定选对应 id，无法区分时询问。"},
    "elite": {"type": ["integer", "null"], "description": "精英阶段 0、1、2。满练传 null，不猜上限。"},
    "level": {"type": ["integer", "null"], "description": "当前阶段内的干员等级。满级必须传 null，按形态查上限。"},
    "trust": {"type": ["integer", "null"], "description": "信赖百分比整数 0 至 200。临时角色和未指定时填 null。"},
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
    "skill 留空、card 传 true。工具成功返回 card=true 后，系统另附完整卡片；你只写一句定位和追问的要点。"
    "别声称已经发卡。卡上已有技能数值，不重复写，不引申没有核实的实战结论。"
    "单项查询、比较或推算传 false，分别查每种练度。默认数值与条件以工具为准。明确同一问题的追问只改指定条件。"
    "同名候选用 id 查，临时角色 trust=null。满级给 level=null；满练时 elite、level、rank 都留空，"
    "按各自上限核对。玩家要求的练度不存在时，解释原因和可达上限，查原对象可达最高档供参考，严禁自行改成异格。"
    "卫戍问形态要回答对应的本篇职业、分支，区分初始与精锐。连续比较沿用先前所问项目，包括是否常驻。"
    "资料工具自带国服昵称、异格与模式角色消歧。不得用全文检索相似段落猜人。"
    "若同名或异格有多个候选且没有充分线索，列候选请玩家选择。只列可区分版本的关键信息。"
    "有 correction 时按其中的实战边界解释，区分游戏文案。资料卡自带练度和数据，请将卡片的 conditions 留空，不要重复。"
    "stats.total 是局外面板，未计入天赋、技能或关卡，不叠加显示在括号内的潜能增量。"
    "stats.trust 已按当前信赖折算，满信赖加成见 full_trust_bonus，信赖加成每2%一档，100%达到上限，100%到200%的面板相同。"
    "module 为空表示没装，options 列可选模组。模组若标注 scope，专属效果只适用于所示范围。"
    "summons 按召唤物分别列出变化，持有上限与同时部署上限分开。只回答题目所问，不额外估算进场后数值。"
    "不要把基础值当卫戍数值，是否常驻和是否能模拟是不同问题。卫戍 tier 用‘阶’。"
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


def refers_to_actor(text):
    """A change of ruleset can start a new question about the same operator."""
    return bool(re.search(r"(?<!其)[他她它]|这位|那位|上个干员|上一位|同一(?:位|个)干员", text)
                and re.search(r"本篇|本体|普通关卡|常规关卡|形态|资料卡|干员卡|信赖|潜能|模组|精[一二12]", text))


def mixed(text):
    return bool(re.search(r"本篇|本体|国服干员|资料卡|干员卡|图鉴|干员资料|信赖|满级基础|"
                          r"(?:什么情况|啥情况).{0,12}(?:分支|职业|常驻)|(?:哪|什么|啥|对应|用).{0,4}形态", text))


def panel_differences(profiles):
    """Give the writer signed comparisons of two distinct out-of-battle panels."""
    builds = {}
    for r in profiles:
        if not r.get("stats"):
            continue
        m = r.get("module")
        tag = r.get("form_label", r["name"])
        label = f"{tag} 精{r['elite']} {r['level']}级 {r['potential']}潜 信赖{r['trust']}%"
        label += f" {m['code']}模组{m['level']}级" if m else " 无模组"
        builds[(r["id"], label)] = r["stats"]
    if len(builds) != 2:
        return {}
    (_, a), (_, b) = builds
    left, right = builds.values()
    changes = {}
    for field in ("atk","def","maxHp","magicResistance","cost","blockCnt","attackSpeed","respawnTime"):
        x, y = left["total"].get(field), right["total"].get(field)
        if x is None or y is None or x == y:
            continue
        changes[STAT_NAMES[field]] = dict(甲=x, 乙=y, 较高="甲" if x>y else "乙", 相差=abs(x-y))
    if not changes:
        return {}
    return dict(甲=a,乙=b,局外面板差异=changes,
                基础攻击=dict(甲=left["base"]["atk"],乙=right["base"]["atk"],
                          相差=abs(left["base"]["atk"]-right["base"]["atk"])))


def compares_previous(profiles, question, previous):
    """Two measurements of the new build need not include the old one."""
    return bool(previous and re.search(r"比(?:刚|上|前|先|改|升|之|原)|刚才|刚刚|原先|上一[轮问]",question)
                and len({r["id"] for r in profiles if r.get("stats")}) == 1)


def panel_note(results, question, previous):
    """Show the two queried values alongside the writer's conclusion."""
    if compares_previous([r for name,r in results if name == TOOL_NAME], question, previous):
        return ""
    if not re.search(r"差|高|低|比|分别|各自|前后", question):
        return ""
    fields = [k for k, term in (("atk", "攻击|面板攻"), ("def", "防御|面板防"),
                                ("maxHp", "生命|血量"), ("cost", "部署费|费用"))
              if re.search(term, question)]
    if not fields:
        return ""
    show_pool = any(re.search(r"常驻|卡池|刷到", t) for t in [question, *previous[-1:]])
    lines = {}
    panels = {}
    for name, r in results:
        if name != TOOL_NAME or not r.get("stats") or r.get("card"):
            continue
        m = r.get("module")
        info = r["form_label"] + f" · 精{r['elite']} {r['level']}级"
        if r["kind"] != "mode":
            info += f" · {r['potential']}潜 · 信赖{r['trust']}%"
        info += f" · {m['code']} {m['level']}级" if m else " · 无模组"
        if show_pool:
            info += " · 卫戍" + r["stronghold"]["kind"]
        values = []
        for k in fields:
            stats = r["stats"]
            bonuses = "".join(f" {stats[part][k]:+g}（{title}）"
                              for part,title in (("trust","信赖"),("potential","潜能"),("module","模组"))
                              if stats[part].get(k))
            values.append(f"{STAT_NAMES[k]}　基础{stats['base'][k]}{bonuses} = {stats['total'][k]}")
        panels[info] = r["stats"]["total"]
        lines[info] = info + "\n" + "\n".join(values)
    if len(lines) != 2 or len(set(s.split("\n",1)[1] for s in lines.values())) < 2:
        return ""
    a,b = panels.values()
    delta = "，".join(f"{STAT_NAMES[k]}相差{abs(a[k]-b[k])}" for k in fields)
    return "局外面板核对 · " + delta + "\n" + "\n".join(lines.values())


def panel_review(results, question, previous, conclusion):
    """Advise once when two measured values are quoted with a conflicting gap."""
    if isinstance(conclusion,str) and "\ufffd" in conclusion:
        return "结论里有缺损字符，请用完整的简体中文重新表述并核对资料。"
    if not isinstance(conclusion, str):
        return ""
    measured = [r for name,r in results if name == TOOL_NAME and r.get("stats")]
    if len(measured) == 1:
        r, = measured
        if (r.get("options") and all((r["elite"],r["level"]) < (m["elite"],m["level"]) for m in r["options"])
                and re.search(r"^(?:已[经可]?|能|可以|可装|可用|可开)", conclusion.strip())
                and re.search(r"模|解锁",question)):
            return "请查首句能否装备。当前精英阶段和等级低于全部可选模组的解锁要求。"
        if (previous and re.search(r"攻击|面板攻",question) and re.search(r"比|差|改成",question)
                and re.search(r"升到|降到|(?:攻击|面板)(?:力)?(?:为|是|变成)",conclusion)
                and str(r["stats"]["total"]["atk"]) not in conclusion):
            return f"核对首句和正文。本轮查询的局外攻击合计是{r['stats']['total']['atk']}，请区分调整前的数值。"
    if not re.search(r"攻击|面板攻", question):
        return ""
    if not panel_note(results,question,previous):
        return ""
    diff = panel_differences([r for name,r in results if name==TOOL_NAME])
    for row in (diff.get("局外面板差异",{}).get("攻击"),diff.get("基础攻击")):
        if not row or not all(re.search(rf"(?<![0-9]){row[k]}(?![0-9])",conclusion) for k in ("甲","乙")):
            continue
        gaps = re.findall(r"(?:高|低|相差|差距(?:是|为)?)\s*[出了]?\s*(\d+)(?![\d.%％级星秒])",conclusion)
        if gaps and all(int(n)!=row["相差"] for n in gaps):
            x,y = sorted((row["甲"],row["乙"]),reverse=True)
            return f"请复核结论所列两边的攻击差。查表为{x} − {y} = {x-y}，若比较其他指标请写清楚。"
    return ""


def answer_guide(results, question, previous):
    """Align the final answer with the actual sheet that will be delivered."""
    profiles = [r for name, r in results if name == TOOL_NAME]
    if not profiles:
        return ""
    cards = {r["id"] for r in profiles if r.get("card")}
    info = ""
    if len(cards) > 1:
        info = ("检索到了多个版本，没有单独附卡。若玩家未指定某个版本，直接列候选和区别，请他选择。"
                "若玩家明确要求多位，则并列回答所问各人的资料，不要让他选。")
    elif profiles[-1].get("candidates"):
        info = ("身份检索已完成。先看玩家有没有指定版本或技能数。有就用该 id 继续查。"
                "无法唯一确定时直接结束本轮，conclusion 只列关键区别并问选谁，"
                "conditions、blocks 均为空数组。等玩家选择，勿再检索、发卡或让玩家续算。"
                "只列返回的候选，不要补充相似名称、其他版本或资料网站上的信息。")
    elif len(cards) == 1:
        info = ("当前会自动附上完整资料卡。只在 conclusion 写定位或回答附带的问题，别说已发卡。"
                "卡片已含面板、练度和技能，conditions 与 blocks 均填空数组。若提问另要对比或机制，"
                "仅补充卡上没有的差别或适用范围。若该练度不存在，给出可达上限。"
                "档案未记载获取途径，别推断或补充。")
    else:
        info = ("只答题目要查的项目和必要对比，写清计算对象与结论，少写附带推论。"
                "不估算进场加成、周转时间，未问时不举其他潜能、模组和技能的例子。")
    if previous and re.search(r"基础|差多少|比刚才|对比|比较", question):
        info += ("跨轮面板对比时分别查询两边。前一张卡的面板总数已含信赖等加成，不能拿来当基础。"
                 "对比的两种形态都要用本轮 lookup_cn_operator 各自的 stats.base 和 stats.trust。")
    if previous and re.search(r"常驻|卡池|刷到", previous[-1]) and re.search(r"版|形态|那.{0,9}呢", question):
        info += "上一问包括常驻资格，这轮还要据 stronghold 明示新形态能否在卫戍常驻池刷到。"
    measured = [r for r in profiles if r.get("stats")]
    if measured and not cards and (re.search(r"攻击|面板|信赖|模组",question) or previous):
        rows = []
        for r in measured:
            s = r["stats"]
            tag = f"{r['form_label']} 精{r['elite']} {r['level']}级 {r['potential']}潜 信赖{r['trust']}%"
            tag += f" {r['module']['code']}模组{r['module']['level']}级" if r.get("module") else " 无模组"
            breakdown = (f"攻击 {s['total']['atk']} = 基础{s['base']['atk']} + 信赖{s['trust'].get('atk',0)}"
                         f" + 潜能{s['potential'].get('atk',0)} + 模组{s['module'].get('atk',0)}")
            rows.append(tag + "，" + breakdown)
            if "模" in question:
                for option in r["options"]:
                    if (r["elite"],r["level"]) < (option["elite"],option["level"]):
                        rows.append(f"{option['code']}尚不能装，要求精{option['elite']} {option['level']}级")
        info += "\n本轮实际查询值（逐项对照姓名及练度，首句按合计数作答）\n" + "\n".join(dict.fromkeys(rows))
        if "模" in question:
            info += "\n区分装备门槛和该阶段满级上限。只问门槛就答当前能否装备、还差多少级。"
    if compares_previous(profiles,question,previous):
        info += ("比较基准是上一问的实际面板和练度。改等级再装模组时，同等级卸下模组的试算不等于上一问。"
                 "只写起点、终点和差，别从相邻档猜每级成长公式。")
    elif len(cards) <= 1 and (diff := panel_differences(profiles)):
        info += ("\n按相同字段比较，开头结论与正文要用同一组名字和数字。只看基础值时用 stats.base。"
                 "以下差值是含信赖等加成的局外面板，非基础值。" + json.dumps(diff, ensure_ascii=False))
    if any((r.get("module") or {}).get("summons") for r in profiles):
        info += ("天赋中可使用数量、持有上限加成、同时部署上限分开列，不将持有上限的增加量加到天赋的可使用数量。"
                 "用原天赋和模组天赋的原文分别核对前后，每种召唤物只列它自己的变化。")
    if any(s.get("charges") for r in profiles for s in r.get("skills",[])):
        info += "逐档列初始、消耗、储存次数和效果。不把充满等同于放出，触发须满足技能条件。"
    if note := panel_note(results, question, previous):
        info += ("程序将另附下列面板拆分。conclusion 写明双方数值和相差多少，conditions 与 blocks 留空，"
                 "不要重复推导。若另问身份或状态也须回答。\n" + note)
    if any(r.get("stats") for r in profiles) and not cards:
        info += ("\n面板只作加法：基础 + 当前信赖加成 + 潜能固定值 + 模组，低于100%信赖时也有对应档位的加成。"
                 "列出所问数据即止，不再扩写无关属性或天赋。")
    return "\n" + info


def run(path, aliases, args):
    if set(args) - _FIELDS.keys() or type(args.get("card", False)) is not bool or "name" not in args:
        raise ProfileError("请核对干员姓名和练度参数。")
    result = lookup(path, aliases, **{k: v for k, v in args.items() if k != "card"})
    if result.get("id"):
        result["card"] = args.get("card", False)
    return result
