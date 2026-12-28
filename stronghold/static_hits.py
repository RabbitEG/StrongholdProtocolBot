"""Conditional attack and per-packet arithmetic, independent of battle timelines."""

from decimal import Decimal
import json
import math
import re

from . import hit_math, hit_tiers
from .battle_engine import ENGINE_COMMIT, ENGINE_PATCH
from .case_conditions import condition_key
from .covenants import ACTIVATION_COUNTS, evaluate_covenant
from .equipment_rules import (BASE_PARTNERS, _COVENANT_PARTNERS, _EQUIPMENT_PROPERTIES, _OWN_STATS,
                              MORPH_RULE, resolve_loadout, slot_capacity)
from .round15_bosses import _BOSSES, _HIT_DAMAGE_CAP
from .static_loadouts import describe as describe_loadout
from .loadout_evidence import _ranks
from .packet_evidence import (PacketGrid, compares_limits, repeats_fixed_limit, repeats_limit_pair,
                              replay_question, stated_limit)
from .skill_modifiers import repeated_hits, repeated_hit_issue


_DYNAMIC = re.compile(
    r"dps|秒伤|总伤|总共|累计|全场|整场|一整?局|一整?轮|一整?套|持续输出|输出占比|转火|覆盖率|时间轴|"
    r"攻速收益|打死|击杀时间|多久|几秒|[0-9]+秒|伤害占比|仿真|模拟一次|跑模拟|多少次|几次|多少发|几发|"
    r"触发频率|概率|损失多少|溢出率|期望伤害|更强|更好|哪[个种]好|收益更高|排名|前[0-9十]+|实战输出|多少刀|几刀|攻击次数|全程|时间窗|每秒|一共|l[12]对比"
)
_CAP = re.compile(r"限伤|伤害上限|单段上限|(?:打到|达到|超过|碰到|触发|破)(?:单段)?(?:30[万w]|300000)")
_CAP_BOUNDARY = re.compile(r"几层|多少层|阈值|门槛|临界|多少攻|多高|扫层|曲线|哪层|从哪|"
                     r"(?:限伤|伤害上限)(?:的)?(?:起始|最低|所需)?层数|层数(?:为|要|是|到)?多少")
_PACKET = re.compile(r"单(?:次|段|刀|击|发|跳|下)|每(?:段|击|刀|发|跳|一下)|一[刀击发]|(?:攻击|打|砍)一下|平[砍a]|普攻")
_PANEL = re.compile(r"最终攻击|面板攻击|攻击力面板|多少攻(?!击?速)|攻击力(?:为|是|有|能到|达到|能加到|加到|到)?(?:多少|几|多高)|"
                    r"面板(?:是多少|多少|能到|有多高)|攻击力曲线|(?:层|普攻|开技).{0,20}攻击力|攻击力.{0,10}层数")


def explicit_packet(question):
    """A fixed packet stays a packet even when sampled at several layer counts."""
    text = re.sub(r"\s+", "", question.lower())
    text = re.sub(r"(?:无需|不用|不需要|不要|不算|不考虑|不看|不问)(?:跑)?(?:仿真|模拟|整场|总伤|dps)", "", text)
    if _DYNAMIC.search(text) or re.search(
            r"反超|追平|覆盖|首开|何时|击杀|几个目标|触发几|几[轮下]|整段技能|一轮|技能期间|开技能期间|开技能多久|"
            r"在场|时间内|上一[问题]|上次|复核|模拟|上个|上面|原来|为什么|原因|机制|几率|概率|几成", text):
        return None
    if not re.search(r"单[段刀发跳击下]|每[段刀发跳击]|[一两二三四\d]段(?:物理|法术|真伤|元素)|"
                     r"分[两二三四\d]段|一刀|一击|一发|第[一二三四\d]段|倍率后|攻击一下", text):
        return None
    if _CAP.search(text) and _CAP_BOUNDARY.search(text):
        return "cap"
    if re.search(r"多少|扣血|伤害值|打几万|能打几|实伤|打出|会不会|是否|会触发", text) and re.search(
            r"伤害|实伤|限伤|扣血|打多少|物伤|物理|法伤|真伤", text) and not re.search(
                r"加多少攻|倍率(?:有多[少高]|是多少)|伤害类型|几倍|叠多少层|给多少层", text):
        return "hit"
    return None


def metric(question, *, actor=False):
    text = re.sub(r"\s+", "", question.lower())
    text = re.sub(r"(?:无需|不用|不需要|不要|不算|不考虑)(?:跑)?(?:仿真|模拟|整场|总伤|dps)", "", text)
    if _DYNAMIC.search(text):
        return None
    if _CAP.search(text) and (actor or re.search(r"层|面板|攻击力|倍率|多少攻|转职|单段.{0,5}\d", text)):
        if re.search(r"限伤(?:规则|机制|怎么判|是多少)|为什么.{0,4}限伤", text) and not re.search(r"层|面板|攻击力", text):
            return None
        # A layer count can be an input. Only an explicit boundary request needs a scan.
        if _CAP_BOUNDARY.search(text):
            return "cap"
        if not _PACKET.search(text) and re.search(r"考虑|算上|计入|计及|纳入|对比|比较|输出", text):
            return None
        return "hit"
    if _PACKET.search(text) and re.search(r"伤害|打多少|砍多少|打几万|几万|倍率后", text):
        return "hit"
    if _PANEL.search(text) and not re.search(r"伤害|能打|输出|攻速|攻击速度|技能次数|概率|倍率是多少|叠满要", text):
        return "panel"
    return None


def repeat_packet(question, previous):
    """Only the immediately preceding fixed hit can supply an omitted setup."""
    if not previous or not (repeats_limit_pair(question, previous[-1]) or repeats_fixed_limit(question)):
        return False
    prior = previous[-1]
    if re.search(r"旧表|上份|上次|报告|关没关", prior):
        return False
    if re.search(r"规则|机制|怎么判|如何判", prior) and not re.search(r"\d+层|实伤|实扣|扣血", prior):
        return False
    return (explicit_packet(prior) == "hit" or
            metric(prior) == "hit" and bool(re.search(r"每段|单段|一段|扣血|实伤|\d+层", prior)))


def skill_excerpt(skill):
    sections = re.split(r"(?m)(?=^## )", skill)
    return "\n".join(s.strip() for s in sections if s.startswith(("## 只按现行规程计算", "## 满练的口径")))


OBJECTIVES = {
    "panel": "本题求攻击面板。列出条件及面板值。用 Python 时每行 metric 填 panel。",
    "hit": "本题求固定单段。直接代入已知条件，不传 max_x 或步长，报告判定值与取消后实伤。用 Python 时每行 metric 填 hit。",
    "cap": "本题求首次限伤。扫描须指定 max_x，并用 attack_step、bonus_step_pct 或 factor_step 让伤害随输入实际变化。求临界层未指定范围时取0至999层，max_x=999。未达到就给上界值，不外推。工具已核对临界两侧。用 Python 时每行 metric 填 cap，并提供 before 和 at。",
}


def evidence_count(completed, required, scope=None):
    def count(name):
        entries = completed.get(name, ())
        if name != NAME:
            return len(entries)
        parsed = []
        for entry in entries:
            try:
                parsed.append(json.loads(entry))
            except (TypeError, ValueError):
                parsed.append(entry)
        current_outputs = {
            json.dumps(item["output"], sort_keys=True, ensure_ascii=False)
            for item in parsed if isinstance(item, dict)
            and "static_hit_input" in item and "output" in item
        }
        # Older records lack input conditions. If their output matches a new
        # record, conservatively treat them as the same measurement.
        return sum(1 for item in parsed if not (
            isinstance(item, list) and
            json.dumps(item, sort_keys=True, ensure_ascii=False) in current_outputs
        ))
    # Named operators and skills can share one formula. This only counts
    # distinct subjects explicitly requested by the player.
    named = scope.covered_count() if scope else 0
    return max(named, max((count(name) for name in required), default=0))


def next_step(metric, completed, required, minimum, scope=None):
    if scope and (message := scope.reminder()):
        return "\n" + message
    count = evidence_count(completed, required, scope)
    if count >= minimum:
        return ("\n已取得计算结果。若题设各方案已覆盖，直接回答。只对改变结论的遗漏或错误集中补算，"
                "不要再查已核实的规则、重复确认临界层或扩展无关情景。")
    return (f"\n{OBJECTIVES[metric]} 已核实 {count}/{minimum} 组不同条件。"
            "本轮优先直接用 calculate_hit_scan，一次提交所有独立伤害段及条件分支。已有静态资料已查证，不必再次核对。"
            "仅当缺少会改变结果的字段时才补查，集中查齐。")


GUIDE = """默认联合终极模拟第15回合，精锐满练，使用本题指定或全局默认技能。只求固定条件的面板或单段伤害，直接用 calculate_hit_scan 一批计算。
同一段在多档层数下的实伤用 points 一次算出。还求临界层时同时传 max_x 和 points，max_x 覆盖完整求解区间。不同伤害段分别建 case，在 label 保留题目里的段名、档位和干员。只有同一次攻击的不同伤害段才能在各自判定后合计。
三维/3维指维多利亚盟约3人档。普通干员只有两个装备槽。只说带装备时不能推断件数、名称或品质。只说明已算的数值，不推测邻近层数的合计。
元素伤害用 elemental，独立于法术伤害和元素损伤。按本地引擎，直接来源的元素伤害能吃来源通用增伤，无来源元素爆发不能套用来源倍率，目标普通脆弱不作用于元素伤害。
默认领袖有30万限伤。普通训练靶、固定靶默认无此限制，填 hit_limit=false，求限伤时开启。求实际扣血先逐段判定再相加。
先用给出的资料，缺项才查。面板、倍率后的攻击值、扣防抗再乘增伤的单段伤害要分清。倍率后扣防抗前的固定附加用pre_mitigation_flat，不要误填进面板final_flat。
目标侧减防抗用target_flat_reduction及target_pct_reduction，攻击者穿透用ignore_flat及ignore_pct。两类效果可同时生效，先结算目标减值，再结算攻击者穿透。有效法抗最低为0。仅填写已核实在此段及此时生效的效果。达到30万整段取消，比较前不取整。
固定层数逐段判定，出现突然归零时优先用相邻两档解释原因。勿把概率乘到单段。
按当前题设和技能偏好，区分普攻、技能各段、天赋触发与未触发、独立附伤。多段不能合并判限伤。领袖可寒冷、免疫冻结。
自带盟约给定的层数按所问时点固定，不重复加部署层数。说明激活档位、装备与临时增益条件，不能把加攻上限直接当实际值。
涉及卡西米尔时按有效部署次数计算，未指定可举8次及叠满。已知鼓舞来源时优先在批次顶层填 inspiration，含 name、attack、bonus_parts（逐项 name、pct）、rate_pct，来源享受卡西米尔时再填 kazimierz_layers、deployments。final_flat 不重复填。固定目标下同一次命中且共享同一攻击面板的各段填相同 strike（简短写明干员、技能和状态），互斥条件分组。程序会逐次计算部署加攻至上限并按段合计实伤。只在给出的阵容和状态下解释变化，条件假设不能当作实战记录。
尽量用 bonus_parts 逐项传入百分比加攻，替代 bonus_pct。其他倍率来源在正文点明。程序按实际代入值排版计算过程，不要复述同一算式。""" + MORPH_RULE + """
只说转职也要从干员练度攻击、卫戍特质、技能和配装推算面板，不凭空假定最终攻击。多转用 transfer_loadout 填干员、目标盟约和维多利亚档位。单转维也可用 victoria_transfer。自动加攻部分不得重复填入 bonus_pct。另算条件效果、盟约倍率与附伤。已有实测最终面板时不再追加装备。
额外盟约独立比较，勿假设全员满档必定能成型。叙拉古六人真伤按独立伤害段，攻速不增加单段。
谢拉格常态与寒冷倍率二选一，固定谢拉格层数时用kjerag_layers和cold，amp只填其余增伤，严禁再乘1.25。
技能增伤只乘技能段。六叙独立真伤不吃技能倍率和技能模组，但继承来源的通用增伤（含谢拉格）和适用的命中天赋。天赋触发与未触发分开算。
满潜天赋参数已含潜能，括号是增量说明，不能再加一次。按天赋参数中的小数换算百分比。
提供分段数值和适用条件。复杂非线性公式可用隔离Python，输出带conditions、metric、value、unit的cases。
Python求限伤时另给每行before和at（前一层和首个取消层的判定值）；0层即取消则before=null，未达到则at=null且before给区间最大值。"""


# Hit callbacks confirmed against ENGINE_COMMIT. Independent of the question and build.
_PACKET_RULES = {
    "char_4116_blkkgt": "非元素伤害每段独立判天赋，含六叙真伤（引擎口径，未实机确认）。真伤也要算scale=1及天赋atk_scale两档。目标已有战栗才有穿透。"
}


def _transfer_mentions(text):
    # Use compact lists as retrieval hints only. The model distinguishes simultaneous and alternative builds.
    short = {bond[0]: bond for bond in BASE_PARTNERS}
    tokens = "|".join(sorted(BASE_PARTNERS, key=len, reverse=True)) + "|[" + "".join(short) + "]"
    for group in re.finditer(r"转(?:职)?(?:了|成|为|到)?\s*((?:" + tokens + ")+)", text):
        for token in re.findall(tokens, group[1]):
            yield short.get(token, token)


def facts(engine, names, text, preferences, choices):
    """Read only the pinned operator data, not an earlier result or an opened battle."""
    if getattr(engine, "commit", None) != ENGINE_COMMIT or not getattr(engine, "root", None):
        return {}
    folder = engine.root / "data/versions/act3autochess-v3_1_1"
    if not (folder / "chess.json").is_file():
        return {}
    def read(key):
        return json.loads((folder / (key + ".json")).read_text(encoding="utf8"))

    bonds, units = read("bonds"), []
    related = {name for name in ACTIVATION_COUNTS if name in text}
    if "转" in text:
        related.update(_transfer_mentions(text))
        related.update(name for name in ACTIVATION_COUNTS if re.search(
            r"(?:转|和|与|还是|或|、|/)" + re.escape(name[0]) + r"(?=和|与|或|、|/|分别|各|都|均|多少|几|能|在|\d|[？?，,。]|$)", text))
    transfers = related.copy()
    roster = read("chess").values()
    garrisons = read("garrisons") if (folder / "garrisons.json").is_file() else {}
    all_names = {u["name"] for u in roster}
    for u in roster:
        if u["name"] not in names or u.get("isDiy") or len(units) >= 8:
            continue
        if u.get("isHidden") and (u.get("equipSlotNum") or 2) <= 2:
            continue
        ranks = _ranks(re.sub(r"\s+", "", text), u["name"], len(names)==1)
        if ranks and u["isGolden"] not in ranks:
            continue
        if not ranks and not u["isGolden"] and not re.search(r"初始|普通(?!靶|攻击|轮|回合|敌|怪|目标|固定靶|木桩|装备)|未精锐|非精锐|不精锐|不进阶|白板", text):
            continue
        own = [bonds[k]["name"] for k in u["bonds"] if k in bonds]
        related.update(own)
        loadout = describe_loadout(u, text, folder, roster=all_names)
        if loadout.get("潜能") == 6:
            loadout.pop("当前潜能天赋及已计潜能参数", None)
        units.append(dict(
            干员=u["name"], 精锐=u["isGolden"], 自带盟约=own,
            装备格=u.get("equipSlotNum") or 2,
            卫戍特质=[garrisons[k]["desc"] for k in u.get("garrisonIds", []) if k in garrisons],
            首选技能=choices.get(u["name"]) or preferences.get(u["name"], ())[:1],
            附伤说明=_PACKET_RULES.get(u["charId"]),
            技能=[(s["index"] + 1, s["name"], s["desc"]) for s in (u.get("skills") or [])],
            **loadout,
        ))
        for key in u.get("garrisonIds") or []:
            g = garrisons.get(key, {})
            if g.get("battleRuneKey") == "char_attribute_mul" and (factor := g.get("bb", {}).get("atk")):
                attack = loadout.get("当前练度攻击未计局内加成")
                if attack is not None:
                    units[-1]["计入卫戍特质的起算攻击"] = round(attack * factor, 6)
                    units[-1]["卫戍特质计入方式"] = (
                        f"引擎按练度攻击×{factor}。用此起算攻击填 attack，不在 bonus_pct 重复加特质。")
        if repeats := {s["index"]+1:hint for s in u.get("skills",[]) if (hint:=repeated_hits(s["desc"]))}:
            units[-1]["同一次攻击的多段结算"] = repeats
    layers = re.search(r"(?:各|均|都)(?:为|有)?(\d{1,4})", text)
    levels = set(re.findall(r"(\d{1,4})层", text))
    sample = int(layers[1]) if layers else int(next(iter(levels))) if len(levels) == 1 else 0
    rules = {}
    for name in sorted(related & ACTIVATION_COUNTS.keys())[:10]:
        try:
            result = evaluate_covenant(covenant=name, layers=sample, member_count=6)
        except (ValueError, KeyError):
            continue
        rules[name] = {k: result[k] for k in ("minimum_members", "base", "threshold") if k in result}
    gear = {}
    if "转" in text:
        items = list(read("items").values())
        for item in items:
            partner = _COVENANT_PARTNERS.get(item["name"])
            if partner in transfers and (item["name"] in text or
                                         (partner not in gear and item["name"] == BASE_PARTNERS[partner])):
                gear[partner] = item["name"]
        gear = {n: [(i["isGolden"], i["desc"]) for i in items if i["name"] == n]
                for n in gear.values()}
    if "谢拉格" in rules:
        rules["谢拉格"]["状态"] = "寒冷时替换常态倍率，二者互斥。"
    if "叙拉古" in rules:
        rules["叙拉古"]["六人独立真伤"] = (
            "kind=true, attack=5000, attack_step=50，继承来源通用增伤与适用的命中天赋。"
            "谢拉格生效时此段同样填kjerag_layers和cold，分冷与常态。")
    if "维多利亚" in rules:
        rules["维多利亚"]["转职"] = "携带装备时factor=1.25，factor_step=0.008。六人档按实际穿戴逐件加攻，基础+40%、进阶+80%。"
    return dict(版本=ENGINE_PATCH, 干员=units, 盟约示例层数=sample, 盟约=rules,
                档位说明="base 按盟约的 minimum_members 激活，threshold 按其自身的 minimum_members 判断。"
                         "示例按六人查表，实际人数按本题阵容计算。",
                转职搭档普通与进阶=gear, 转职说明=MORPH_RULE,
                转职基础搭档={k:v for k,v in BASE_PARTNERS.items() if k in transfers and gear},
                领袖="按已命中求值，默认自动逐个计算。械外甲仅指受减半的来源。其他减伤状态仅影响物法。",
                防御和法抗={b.alias:[b.defense,b.arts_resistance] for b in _BOSSES})


NAME = "calculate_hit_scan"
_NUM = {"type": "number", "minimum": 0, "maximum": 1e9}
_FIELDS = {
    "bonus_parts": dict(hit_math.PARTS, description="替代bonus_pct，逐项填百分数，不含配装自动计算的加攻。"),
    "strike": dict(type="string", maxLength=36, description="指定目标下同一次命中共享的组名。互斥配置、不同状态分开。"),
    "transfer_loadout": {"type": "object", "additionalProperties": False,
        "description": "同人转职配装。自动加入装备固定加攻及六维逐件加攻，排除这两项后填bonus_pct。另算有条件的加成、倍率和附伤。",
        "properties": {**{k: _EQUIPMENT_PROPERTIES[k] for k in ("wearer", "elite", "equipped", "transfer_covenants")},
                       "victoria_members": {"type": "integer", "enum": [0, 3, 6], "description": "维多利亚未激活填0，激活填3或6。"}}},
    "victoria_transfer": {"type": "string", "enum": ["3基础", "3进阶", "6基础", "6进阶"],
                          "description": "标准维式重锤转职：人数档位+重锤品质。自动加入两件装备和六人档的加攻，bonus_pct排除这两项。"},
    "label": {"type": "string"}, "kind": {"type": "string", "enum": ["panel", "physical", "arts", "true","elemental"]},
    "attack": _NUM, "attack_step": _NUM, "bonus_pct": dict(_NUM, minimum=-100), "bonus_step_pct": _NUM,
    "final_flat": _NUM, "scale": _NUM, "amp": _NUM, "factor": _NUM, "factor_step": _NUM,
    "kjerag_layers": {"type": "integer", "minimum": 0, "maximum": 1000000},
    "cold": {"type": "boolean"}, "ignore_pct": dict(_NUM, maximum=100), "ignore_flat": _NUM,
    "sourceless": {"type":"boolean","description":"仅元素伤害使用。元素爆发等无直接来源的扣血填 true，不套用攻击者加成。"},
    "target_flat_reduction": dict(_NUM, description="目标已确认的固定减防/减抗；与攻击者穿透分开。"),
    "target_pct_reduction": dict(_NUM, maximum=100, description="目标已确认的百分比减防/减抗，50表示50%；在目标固定减值后、攻击者穿透前结算。"),
    "pre_mitigation_flat": dict(_NUM, description="本伤害段攻击倍率后、扣防抗前的已确认固定附加值；不是面板加攻。"),
}
TOOL = {
    "type": "function", "name": NAME, "strict": False,
    "description": "解析计算固定状态面板、每段伤害与首次限伤层。每组一个独立段，label写方案与条件。"
    "x为层数或待反解的整数。攻击面板=(attack+attack_step*x)×(1+(bonus_pct+bonus_step_pct*x)/100)+final_flat。"
    "已有最终面板直接填attack。kind=panel返回面板及乘scale后的出手攻击，points可给采样层数。单段先算面板×scale+pre_mitigation_flat，"
    "再扣防抗、乘amp(固定增伤含技能模组)×(factor+factor_step*x)×目标状态倍率。倍率默认1，加成和步长默认0。"
    "目标基础防抗先减target_flat_reduction，再乘(1-target_pct_reduction/100)；其后才减攻击者ignore_flat、乘(1-ignore_pct/100)。百分数用50表示50%。"
    "各项只填同一伤害段、此时确已生效的值；同名效果先按机制合并，不能把目标减抗当成所有攻击者的穿透。"
    "不填defense/resistance默认六领袖各状态；训练靶填对应防抗。指定max_x求0到该值的临界两侧，省略只算x=0。"
    "固定谢拉格用kjerag_layers和cold(是否寒冷或冻结)，自动选择唯一倍率，amp不含谢拉格。"
    "维增伤factor=1.25,factor_step=0.008。六叙独立真伤attack=5000,attack_step=50。禁止合并各段。"
    "points 逐档返回每段的判定值和实际扣血，达到30万扣血为零。elemental 为已确认的元素伤害，默认元素抗性0。",
    "parameters": {"type": "object", "additionalProperties": False, "required": ["cases"],
        "properties": {"inspiration": hit_math.SUPPORT, "max_x": {"type": "integer", "minimum": 1, "maximum": 10000000},
                       "points": {"type": "array", "items": {"type":"integer", "minimum":0}, "maxItems":32},
                       "defense": _NUM, "resistance": dict(_NUM, minimum=-100),
                       "hit_limit": {"type":"boolean","description":"领袖限伤或专门求临界时为 true，明确普通靶时为 false。"},
                       "elemental_resistance": dict(_NUM,maximum=100,description="指定靶的元素抗性百分数，与法抗独立。"),
                       "cases": {"type": "array", "minItems": 1, "maxItems": 48, "items": {
                           "type": "object", "additionalProperties": False, "required": ["label", "kind", "attack"],
                           "properties": _FIELDS}}}},
}


def _targets(kind, defense, resistance, elemental_resistance=None):
    if kind == "panel":
        yield "面板", 0, 1
        return
    if defense is not None or resistance is not None or elemental_resistance is not None:
        stat = {"physical": defense, "arts": resistance, "true": 0, "elemental":elemental_resistance or 0}[kind]
        if stat is None:
            raise ValueError("请补齐指定目标的防御或法抗。")
        yield "指定目标", stat, 1
        return
    # Group states equivalent on a landed hit. Armor also affects true damage.
    for boss in _BOSSES:
        stat = {"physical": boss.defense, "arts": boss.arts_resistance, "true": 0, "elemental":0}[kind]
        yield boss.alias, stat, 1
        if boss.alias == "械":
            yield "械外甲", stat, "0.5"
        elif kind in ("physical","arts"):
            reductions = {"胄": ("胄残血", "0.5"), "铳": ("铳协护", "0.2"), "鳍": ("鳍盾", "0.3")}
            if boss.alias in reductions:
                label, ratio = reductions[boss.alias]
                yield label, stat, ratio


_TRANSFER_LABEL = re.compile(r"(?<!不)(?:转职|变形同构体|转[" + "".join(sorted({n[0] for n in _COVENANT_PARTNERS.values()})) + "])")
_TWO_GOLD = re.compile(r"双金|两金|[两二2]件(?:装备)?(?:都|均|全)?(?:进阶|金)")
_GOLD_MORPH = re.compile(r"(?:进阶|金色?|升级)[ ·：:]*(?:变形同构体|转职器|转职球)|(?:变形同构体|转职器|转职球)(?:为|已|是)?(?:进阶|金色?)")


def _illegal_transfer(case):
    label = case.get("label")
    if not isinstance(label, str):
        return False
    loadout = case.get("transfer_loadout")
    if isinstance(loadout, dict) and slot_capacity(loadout.get("wearer")) > 2:
        return bool(_GOLD_MORPH.search(label))
    return bool(_GOLD_MORPH.search(label) or
                (_TWO_GOLD.search(label) and ("victoria_transfer" in case or _TRANSFER_LABEL.search(label))))


def packet_review(inputs, text):
    """Only check a repeated attack when one unambiguous skill applies."""
    operators = inputs.get("干员", [])
    if len({u["干员"] for u in operators}) == 1:
        descriptions = [desc for unit in operators for slot, _, desc in unit.get("技能",[])
                        if tuple(unit.get("首选技能") or ()) == (slot,)]
        if issue := repeated_hit_issue(descriptions, text):
            return issue
    for part in re.split(r'[。！？；;"\n]|\\n',text):
        if (re.search(r"穿透|无视.{0,4}(?:防御|法抗)", part)
                and re.search(r"减防|减抗|降低(?:防御|法抗)", part)
                and re.search(r"(?:不(?:能|可|会)?|无法)(?:与(?:目标)?减[防抗])?(?:同时生效|共存|叠加)|互斥", part)
                and not re.search(r"并非|不是|不代表|不等于|错误|误解|若|假设", part)):
            return "目标减防抗和攻击者穿透可以同时生效。先计算目标减值，再按攻击者穿透结算。"
        if re.search(r"不|无法|除外|非法|库存|全队|团队|合计携带|每人|分别|合成|获得|多名|多人|[两三四五六2-6]人共",part):
            continue
        worn = re.search(r"(?:穿戴|穿|携带|佩戴|装备了|带上|装上|身上有)(?:了|着)?\s*([三四五六3-6])\s*件(?:装备|维式重锤|金色|进阶|基础|普通|精准狙击镜)",part)
        if worn:
            capacity = max((u.get("装备格", 2) for u in operators), default=2)
            if int(worn[1].translate(str.maketrans("三四五六", "3456"))) > capacity:
                return f"本题干员最多有{capacity}个装备槽，盟约人数不等于装备件数。请核对实际配装。"
    return ""


def transfer_review(text):
    """Flag claims of an impossible loadout without penalizing an explanation of the rule."""
    for paragraph in re.split(r'[\n"]', text):
        converted = False
        for clause in re.split(r"[。！？；;]", paragraph):
            if re.search(r"不转|未转|原生|非转职|不带转职", clause):
                converted = False
            elif _TRANSFER_LABEL.search(clause):
                converted = True
            if not (_GOLD_MORPH.search(clause) or (converted and _TWO_GOLD.search(clause)
                    and not re.search("暴躁铁皮|大丑", text))):
                continue
            if re.search(r"不能|无法|不可能|不合法|不可|排除|不支持|不成立|不存在|不允许|不适用|错误|不计入|并非|不是", clause):
                continue
            return (MORPH_RULE + "修正上次写的配装。普通维式重锤转职在六人档合计+95%，进阶锤合计+145%。"
                    "若计算已按正确加成，只改文字；若算成双金，必须按合法组合重新计算。")
    return ""


def _row(case, max_x, defense, resistance, points, elemental_resistance=None, hit_limit=True, support=None):
    kind = case.get("kind")
    if (not isinstance(case.get("label"), str) or not case["label"].strip() or len(case["label"]) > 120
            or kind not in _FIELDS["kind"]["enum"] or "attack" not in case or case.keys() - _FIELDS.keys()):
        raise ValueError("每段需要 label、kind、attack，请核对字段。")
    if type(case.get("sourceless",False)) is not bool or ("sourceless" in case and kind!="elemental"):
        raise ValueError("sourceless 仅用于区分直接元素伤害和无来源元素爆发。")
    if case.get("sourceless") and (case.keys() & {"kjerag_layers","cold","victoria_transfer","transfer_loadout"}):
        raise ValueError("无来源元素爆发不能套用来源盟约和装备加成。")
    kjerag = Decimal(1)
    if "kjerag_layers" in case or "cold" in case:
        layers = case.get("kjerag_layers")
        if (kind == "panel" or type(layers) is not int or not 0 <= layers <= 1000000
                or type(case.get("cold")) is not bool):
            raise ValueError("谢拉格只影响伤害，需同时填写kjerag_layers及cold。")
        rule = evaluate_covenant(covenant="谢拉格", layers=layers, member_count=3)["base"]
        key = "damage_multiplier_against_cold_or_frozen_percent" if case["cold"] else "damage_multiplier_percent"
        kjerag = Decimal(str(rule[key])) / 100
    values = {}
    if "strike" in case and (not isinstance(case["strike"], str) or not 1 <= len(case["strike"].strip()) <= 36):
        raise ValueError("strike 必须是简短的同次命中组名")
    if support:
        if "final_flat" in case or case.get("sourceless"):
            raise ValueError("鼓舞与 final_flat 不重复计入，无来源伤害请分批")
        values["final_flat"] = hit_math.inspire(support)
    if "bonus_parts" in case:
        if "bonus_pct" in case:
            raise ValueError("bonus_parts 和 bonus_pct 任选一种")
        values["bonus_pct"] = hit_math.bonuses(case["bonus_parts"])
    for key, value in case.items():
        if key in ("strike", "bonus_parts"):
            continue
        if key in ("label", "kind", "kjerag_layers", "cold", "victoria_transfer", "transfer_loadout", "sourceless"):
            continue
        bounds = _FIELDS[key]
        if type(value) not in (float, int) or not bounds["minimum"] <= value <= bounds["maximum"]:
            raise ValueError("不合法的数值 " + key)
        values[key] = Decimal(str(value))
    if "transfer_loadout" in case:
        config = case["transfer_loadout"]
        if not isinstance(config, dict) or config.keys() - _FIELDS["transfer_loadout"]["properties"].keys():
            raise ValueError("请核对 transfer_loadout 字段。")
        if "victoria_transfer" in case:
            raise ValueError("transfer_loadout 已包含转职装备，不可再填 victoria_transfer。")
        worn = resolve_loadout(**{k:v for k,v in config.items() if k != "victoria_members"})
        grants = {_COVENANT_PARTNERS[g.name] for g in worn if g.name in _COVENANT_PARTNERS}
        if not grants or not any(g.name == "变形同构体" for g in worn):
            raise ValueError("转职需填 transfer_covenants 或同穿变形同构体和搭档。")
        members = config.get("victoria_members", None if "维多利亚" in grants else 0)
        if type(members) is not int or members not in (0, 3, 6):
            raise ValueError("请指定维多利亚档位 victoria_members，未激活填0，人数不确定可分3和6两档。")
        own_bonus = sum(_OWN_STATS.get(g.name, {}).get("attack_percent_add", (0, 0))[g.advanced] for g in worn)
        tier_bonus = 0
        if members == 6:
            rules = evaluate_covenant(covenant="维多利亚", layers=0, member_count=6)["threshold"]
            tier_bonus = sum(rules["attack_increase_per_elite_equipment_percent" if g.advanced
                                   else "attack_increase_per_equipment_percent"] for g in worn)
        values["bonus_pct"] = values.get("bonus_pct", Decimal(0)) + own_bonus + tier_bonus
    elif "victoria_transfer" in case:
        gear = case["victoria_transfer"]
        if gear not in _FIELDS["victoria_transfer"]["enum"]:
            raise ValueError(MORPH_RULE + "请填3基础、3进阶、6基础或6进阶。")
        gold = gear.endswith("进阶")
        gear_bonus = _OWN_STATS["维式重锤"]["attack_percent_add"][int(gold)]
        if gear.startswith("6"):
            rules = evaluate_covenant(covenant="维多利亚", layers=0, member_count=6)["threshold"]
            base = rules["attack_increase_per_equipment_percent"]
            gear_bonus += base + (rules["attack_increase_per_elite_equipment_percent"] if gold else base)
        values["bonus_pct"] = values.get("bonus_pct", Decimal(0)) + gear_bonus
    if kind in ("true", "panel", "elemental") and any(values.get(key) for key in (
            "ignore_pct", "ignore_flat", "target_flat_reduction", "target_pct_reduction")):
        raise ValueError("真伤或面板不适用目标减防抗或穿透，元素伤害请单独填元素抗性")
    if kind == "panel" and values.get("pre_mitigation_flat"):
        raise ValueError("面板不包含伤害段倍率后的固定附加")
    if not max_x and any(values.get(k) for k in ("attack_step", "bonus_step_pct", "factor_step")):
        raise ValueError("存在逐层增量，请指定 max_x。")

    def panel(x):
        return hit_math.panel(values, x)

    scale = values.get("scale", 1)
    out = {"label": case["label"], "panel": float(panel(0)), "raw_attack": float(panel(0) * scale)}
    for field in ("strike", "bonus_parts", "kjerag_layers", "cold"):
        if field in case:
            out[field] = case[field]
    # Preserve the numeric experiment, not its display label, for later
    # comparison. Different inputs can legitimately produce equal outputs.
    defaults = {"attack_step": 0, "bonus_pct": 0, "bonus_step_pct": 0,
                "final_flat": 0, "scale": 1, "amp": 1, "factor": 1,
                "factor_step": 0, "ignore_pct": 0, "ignore_flat": 0}
    canonical = {**defaults, **values}
    # Preserve identities from older saved tasks when new options are absent
    # or zero, so a renamed copy cannot count as a new scenario.
    for key in ("target_flat_reduction", "target_pct_reduction", "pre_mitigation_flat"):
        if not canonical.get(key):
            canonical.pop(key, None)
    out["calculation_inputs"] = {
        "kind": kind,
        "parameters": {key: str(Decimal(str(value)).normalize()) for key, value in sorted(canonical.items())},
        "kjerag_multiplier": str(kjerag.normalize()),
        "target_stat": (str(Decimal(str(defense)).normalize()) if kind == "physical" and defense is not None
                        else str(Decimal(str(resistance)).normalize()) if kind == "arts" and resistance is not None
                        else str(Decimal(str(elemental_resistance or 0)).normalize()) if kind == "elemental"
                        else None),
        "custom_target": defense is not None or resistance is not None or elemental_resistance is not None,
        "max_x": max_x,
    }
    if not hit_limit:
        out["calculation_inputs"]["hit_limit"] = False
    if case.get("sourceless"):
        out["calculation_inputs"]["sourceless"] = True
    if values.get("pre_mitigation_flat"):
        out["raw_after_pre_mitigation_flat"] = float(panel(0) * scale + values["pre_mitigation_flat"])
        if max_x:
            out["raw_after_pre_mitigation_flat_end"] = float(panel(max_x) * scale + values["pre_mitigation_flat"])
    if "transfer_loadout" in case:
        out["转职配装"] = "＋".join(g.quality + g.name for g in worn)
        out["装备固定加攻百分比"] = own_bonus
        out["装备加攻明细"] = [[g.name, amount] for g in worn
                               if (amount := _OWN_STATS.get(g.name, {}).get("attack_percent_add", (0, 0))[g.advanced])]
        if members == 6:
            out["六维件数"] = [sum(g.advanced for g in worn), len(worn) - sum(g.advanced for g in worn)]
            out["六维加攻档位"] = [rules["attack_increase_per_elite_equipment_percent"],
                                    rules["attack_increase_per_equipment_percent"]]
        out["六维逐件加攻百分比"] = tier_bonus
        out["转职装备合计加攻百分比"] = own_bonus + tier_bonus
        out["calculation_inputs"]["loadout"] = [out["转职配装"], members]
    elif "victoria_transfer" in case:
        out["victoria_transfer"] = gear
        out["转职装备合计加攻百分比"] = gear_bonus
        out["转职配装"] = "基础变形同构体＋" + gear[1:] + "维式重锤"
    if points:
        out["samples_x_panel_raw"] = [[x, float(panel(x)), float(panel(x) * scale)] for x in points]
        if values.get("pre_mitigation_flat"):
            out["samples_x_after_pre_mitigation_flat"] = [
                [x, float(panel(x) * scale + values["pre_mitigation_flat"])] for x in points
            ]
    if "kjerag_layers" in case:
        out["kjerag_multiplier"] = float(kjerag)
    if max_x:
        out["panel_end"] = float(panel(max_x))
        out["raw_attack_end"] = float(panel(max_x) * scale)
    if kind == "panel":
        if values.keys() & {"amp", "factor", "factor_step"}:
            raise ValueError("面板不含伤害倍率。求每段攻击与伤害时请指定伤害类型。")
        return out
    grouped = {}
    varies = False
    samples = {}
    for label, stat, ratio in _targets(kind, defense, resistance, elemental_resistance):
        target_stat, effective = hit_math.mitigation(values, stat)
        # The battle engine clamps RES to 100 when recalculating the target's
        # modified stats. Reject otherwise-unrepresentable base RES here rather
        # than quietly changing historical calculations with no target debuff.
        if (kind == "arts" and (values.get("target_flat_reduction") or values.get("target_pct_reduction"))
                and Decimal(str(stat)) > 100):
            raise ValueError("目标减抗计算要求传入-100至100的基础法抗。")
        if values.get("target_flat_reduction") or values.get("target_pct_reduction"):
            out.setdefault("mitigation_by_target", {})[label] = {
                "base": float(stat), "after_target_reduction": float(target_stat),
                "after_attacker_penetration": float(effective),
            }

        def amount(x):
            return hit_math.damage(values, x, kind, effective, kjerag, ratio)

        # Non-negative slopes and coefficients make this monotone before cancellation.
        ceiling = max_x or 0
        end = amount(ceiling)
        varies |= bool(ceiling and end != amount(0))
        if not hit_limit or end < _HIT_DAMAGE_CAP:
            key = (None, float(end), None)
        else:
            lo, hi = 0, ceiling
            while lo < hi:
                mid = (lo + hi) // 2
                if amount(mid) >= _HIT_DAMAGE_CAP:
                    hi = mid
                else:
                    lo = mid + 1
            key = (lo, float(amount(lo-1)) if lo else None, float(amount(lo)))
        grouped.setdefault(key, []).append(label)
        if points:
            # Group by the *entire* sampled series. The same first cancelled
            # layer need not imply the same damage before reaching it.
            scores = tuple((x, float(value), 0 if hit_limit and value >= _HIT_DAMAGE_CAP else float(value))
                           for x in points for value in [amount(x)])
            samples.setdefault(scores, []).append(label)
    if max_x:
        out["varies"] = varies
    out["rows"] = [["/".join(labels), *key] for key, labels in grouped.items()]
    if samples:
        out["samples_by_target"] = [
            {"target": "/".join(labels), "x_before_cap_actual": [list(s) for s in scores]}
            for scores, labels in samples.items()
        ]
    return out


def requested_limit(question):
    if compares_limits(question):
        return None
    focus = re.split(r"[，,。](?=只(?:算|看|测|开|关))", question)[-1]
    if (enabled := stated_limit(focus)) is not None:
        return enabled
    if focus != question and (enabled := stated_limit(question)) is not None:
        return enabled
    if _CAP.search(question.lower()):
        return True
    if re.search(r"(?:普通|固定|训练|普通训练|非领袖|普通固定)靶|木桩|普通敌人|小怪",question):
        return False
    return None


def calculate(*, cases, inspiration=None, max_x=None, defense=None, resistance=None, points=None, elemental_resistance=None, hit_limit=True):
    if type(hit_limit) is not bool:
        raise ValueError("hit_limit 需要 true 或 false。")
    if points is not None:
        if not isinstance(points, list) or len(points) > 32 or any(type(x) is not int or x < 0 for x in points):
            raise ValueError("最多32个非负整数采样点。")
        if points and max_x is None:
            max_x = max(points) or None
    if max_x is not None and (type(max_x) is not int or not 1 <= max_x <= 10_000_000):
        raise ValueError("max_x 需为1至10000000的整数")
    if points and max(points) > (max_x or 0):
        raise ValueError("采样层数不能超过max_x。")
    if any(v is not None and (type(v) not in (float, int) or not lower <= v <= 1e9)
           for v, lower in ((defense, 0), (resistance, -100))):
        raise ValueError("指定目标防抗无效")
    if elemental_resistance is not None and (type(elemental_resistance) not in (float,int) or not 0 <= elemental_resistance <= 100):
        raise ValueError("指定目标元素抗性需在0至100之间")
    if not isinstance(cases, list) or not 1 <= len(cases) <= 48 or not all(isinstance(c, dict) for c in cases):
        raise ValueError("请传1至48个待算情景")
    invalid = [c for c in cases if _illegal_transfer(c)]
    if len(invalid) == len(cases):
        raise ValueError(MORPH_RULE)
    support = hit_math.support_spec(inspiration) if inspiration is not None else None
    rows = [_row(c, max_x, defense, resistance, points, elemental_resistance, hit_limit, support)
            for c in cases if c not in invalid]
    series = (hit_math.deployments(support, rows, defense, resistance, elemental_resistance, hit_limit)
              if support and not max_x and not invalid else [])
    return {"max_x": max_x, "cap": _HIT_DAMAGE_CAP,"hit_limit":hit_limit,
            **({"说明":"本题未开启单段限伤，即使达到30万也按该段伤害扣血。"} if not hit_limit else {}),
            **({"已排除的非法转职": [c["label"] for c in invalid], "修正": MORPH_RULE} if invalid else {}),
            "columns": ["命中状态", "首个整段取消的x，null表示区间内未达到", "前一档伤害或未达到时的末档伤害", "临界段取消前数值，实伤为0"],
            **({"samples_guide":"x_before_cap_actual 依次为输入值、取消前判定伤害、实际扣血。各段独立判定。"} if points else {}),
            **({"inspiration": support} if support else {}),
            **({"deployment_series": series, "部署采样列": ["次数","鼓舞","各段实伤","合计实伤"]} if series else {}),
            "cases": rows}


def _bracket(row):
    before, at = row.get("before"), row.get("at")
    below = type(before) in (int, float) and 0 <= before < _HIT_DAMAGE_CAP
    if "at" not in row or "before" not in row:
        return False
    if "value" in row and (type(row["value"]) not in (int, float) or row["value"] < 0):
        return False
    if at is None:
        return below and row.get("value") != 0
    if row.get("value") == 0:
        below = before is None
    return below and type(at) in (int, float) and _HIT_DAMAGE_CAP <= at <= 1e100


def result_view(result):
    """Show all target crossings and representative proof; retain full precision in the task."""
    if not result.get("max_x") or result.get("error") or len(result.get("cases", [])) < 3:
        return result
    scenarios = []
    for case in result["cases"]:
        if not case.get("rows"):
            scenarios.append(case)
            continue
        row = {k: v for k, v in case.items() if k != "rows"}
        for field in ("panel", "raw_attack"):
            if row.get(field + "_end") == row[field]:
                row.pop(field + "_end")
        crossed = [r for r in case["rows"] if r[1] is not None]
        misses = [r for r in case["rows"] if r[1] is None]
        if crossed:
            row["首次取消层"] = {label: x for label, x, _, _ in crossed}
            row["最早触发验证"] = min(crossed, key=lambda r: r[1])
        if misses:
            row["未达标时末档伤害"] = {r[0]: r[2] for r in misses}
        scenarios.append(row)
    return dict(result, cases=scenarios, columns=["最早触发目标", "层数", "前一层伤害", "该层取消前伤害"])


class ComparisonScope:
    """Accumulate only explicit subject/skill requirements selected by the caller."""

    @classmethod
    def requested(cls, question, names, skills, *, metric="hit", previous=()):
        if metric == "hit" and repeat_packet(question, previous):
            question = replay_question(question, previous[-1])
            previous = previous[:-1]
        # An ally providing a buff is not necessarily a second attacker.
        # Accept a parallel list of named subjects, not every actor in the text.
        actors = set()
        multiple = {name: values for name, values in skills.items() if len(values) > 1}
        if len(names) >= 2 and re.search(r"分别|各自|各打|各多少|对比|比较|谁|哪位|哪个", question):
            parts = sorted(names, key=len, reverse=True)
            token = "(?:" + "|".join(map(re.escape, parts)) + ")"
            unit = token + r"(?:\s*[Ss][123])?"
            for match in re.finditer(unit + r"(?:\s*(?:、|和|与|及|/|还是|对比|跟|vs)\s*" + unit + ")+", question, re.I):
                if re.match(r"\s*(?:给|拐|辅助|的鼓舞|的加成|的加攻|的辅助)", question[match.end():]):
                    continue
                actors.update(re.findall(token, match[0]))
        return cls(operators=actors, skills={name: numbers for name, numbers in skills.items()
                                           if name in actors or name in multiple}, question=question, metric=metric,
                   previous=previous)

    def missing_text(self):
        missing = self.missing()
        items = [(name + " " + "/".join(f"S{n}" for n in sorted(slots))).strip()
                 for name, slots in sorted(missing.items())]
        items.extend(f"{name} {gap}".strip() for name,grid in self.grids.items() if (gap:=grid.missing()))
        if self.tier_gap:
            items.append("人数档 " + self.tier_gap)
        return "、".join(items)

    def covered_count(self):
        people = sum(len(needed & self.seen[name]) if needed else int(name in self.subjects_seen)
                     for name, needed in self.required.items())
        return max(people, sum(len(g.seen) for g in self.grids.values()))

    def reminder(self):
        if self.tier_gap:
            return "缺少 " + self.tier_gap + " 的计算。" + self.tiers.guidance()
        if gaps := [f"{key} {g.reminder()}".strip() for key,g in self.grids.items() if g.missing()]:
            return " ".join(gaps)
        if not (subjects := self.missing_text()):
            return ""
        return ("还缺单独计算的" + subjects + "。每行 label 写干员全名和具体技能编号，"
                "用 Python 时在每行 conditions 填 operator 和 skill。请按真实面板与技能逐项计算。")

    def __init__(self, *, operators=(), skills=None, question="", metric="hit", previous=()):
        self.tiers = hit_tiers.Comparison.requested(question, previous)
        self.tier_gap = self.tiers.gap([]) if self.tiers else ""
        self.tier_results = []
        skills = skills or {}
        self.required = {name: set(skills.get(name, ())) for name in operators}
        for name, numbers in skills.items():
            self.required.setdefault(name, set()).update(numbers)
        self.seen = {name: set() for name in self.required}
        self.subjects_seen = set()
        self.grid = PacketGrid.requested(question, metric=metric)
        self.grids = {}
        if self.grid:
            self.grids = {f"{name} S{n}" if n else name:PacketGrid.requested(question, metric=metric)
                          for name, slots in self.required.items() for n in slots or (None,)}
            if not self.grids:
                self.grids[""] = self.grid

    def objective(self, metric):
        text = OBJECTIVES[metric]
        if metric == "hit" and self.grid.layers:
            text = (f"计算题中的指定档位，传 points={list(self.grid.layers)}，"
                    "按题设填入随层数变化的参数，逐段给出判定伤害和实际扣血。")
        if self.grid.limits:
            text += " 保持目标、面板、倍率和层数一致，分别传 hit_limit=false 和 true，逐项核对两次结果。"
        return text

    def observe(self, name, result, metric, cases):
        if self.tiers and name == NAME and not result.get("error"):
            self.tier_results.append(result)
            self.tier_gap = self.tiers.gap(self.tier_results)
        if not (self.required or self.grids) or result.get("error"):
            return
        if name == NAME:
            rows = result.get("cases", ())
        elif name == "calculate_python":
            rows = result.get("result", {}).get("cases", ())
        else:
            return
        if not isinstance(rows, (list, tuple)):
            return
        batch = set()

        def observe_packet(grid, row):
            grid.observe(row, python=name == "calculate_python", hit_limit=result.get("hit_limit", True), batch=batch)

        for row in rows:
            if not isinstance(row, dict):
                continue
            single = dict(result)
            if name == NAME:
                single["cases"] = [row]
            else:
                single["result"] = {"cases": [row]}
            if not checked_cases(metric, name, single, cases):
                continue
            if "" in self.grids:
                observe_packet(self.grid, row)
                continue
            conditions = row.get("conditions", {})
            if not isinstance(conditions, dict):
                conditions = {}
            label = str(row.get("label", ""))
            subject = conditions.get("干员", conditions.get("operator"))
            if subject is not None and (not isinstance(subject, str) or subject not in self.required):
                continue
            if subject not in self.required:
                matches = [actor for actor in self.required if actor in label]
                subject = matches[0] if len(matches) == 1 else None
            if subject is None and len(self.required) == 1:
                subject = next(iter(self.required))
            if subject is None:
                continue
            self.subjects_seen.add(subject)
            if subject in self.grids:
                observe_packet(self.grids[subject], row)
            skill = conditions.get("技能", conditions.get("skill"))
            if type(skill) is int and skill in (1, 2, 3):
                self.seen[subject].add(skill)
                if grid := self.grids.get(f"{subject} S{skill}"):
                    observe_packet(grid, row)
                continue
            text = str(skill) if skill is not None else label
            numbers = set(re.findall(r"(?i)(?<![a-z0-9])s\s*([123])(?!\d)|([一二三123])\s*技能", text))
            found = {int(token.translate(str.maketrans("一二三", "123")))
                     for group in numbers for token in group if token}
            if len(found) == 1:
                self.seen[subject].update(found)
                if grid := self.grids.get(f"{subject} S{next(iter(found))}"):
                    observe_packet(grid, row)

    def missing(self):
        return {name: needed - self.seen[name] for name, needed in self.required.items()
                if name not in self.subjects_seen or needed - self.seen[name]}


def checked_cases(metric, name, result, cases):
    if result.get("error"):
        return set()
    if name == NAME:
        def supports(row):
            if metric == "panel":
                return "panel" in row
            if not row.get("rows"):
                return False
            if metric == "cap":
                return bool(result.get("hit_limit",True) and result.get("max_x") and row.get("varies"))
            return metric == "hit" and (not result.get("max_x") or row.get("varies") is False or bool(row.get("samples_by_target")))

        def identity(row):
            if metric == "panel":
                output = [row.get(k) for k in ("panel", "raw_attack", "panel_end", "raw_attack_end")]
            else:
                output = [row["panel"], row["raw_attack"], row["rows"]]
            if isinstance(row.get("calculation_inputs"), dict):
                return {"static_hit_input": row["calculation_inputs"], "output": output}
            return output

        return {json.dumps(identity(row), sort_keys=True, ensure_ascii=False) for row in result["cases"] if supports(row)}
    if name == "calculate_python":
        rows = result.get("result", {}).get("cases", [])
        if not isinstance(rows, list):
            return set()
        def valid(row):
            if not isinstance(row, dict) or not isinstance(row.get("conditions"), dict) or not row["conditions"]:
                return False
            value, unit = row.get("value"), row.get("unit")
            if (row.get("metric") != metric or type(value) not in (int, float) or
                    not math.isfinite(value) or not 0 <= value <= 1e100 or
                    not isinstance(unit, str) or not unit.strip()):
                return False
            return metric != "cap" or _bracket(row)
        return {condition_key(row["conditions"])
                for row in rows if valid(row)} & cases
    if metric == "panel" and name == "calculate_combat_attribute" and result.get("attribute") == "attack":
        return cases
    return cases if metric == "hit" and name == "calculate_damage_packet" else set()
