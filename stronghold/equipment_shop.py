"""Ordinary equipment refreshes, separate from equipment-triggered operator draws."""
from collections import Counter
import json
from math import exp, expm1, fsum, isfinite, log, log1p, prod
import re

from . import item_draws
from .operator_aliases import EQUIPMENT_ALIASES
from .chart_requests import chart_preference
from .pool_state import snapshot
from .store import normalize


SCHEMA = {
    "type": "object", "additionalProperties": False, "required": ["target", "level"],
    "description": "普通调度中心刷新找装备。问出现次数、等待分布、期望、几刷能出。不是装备使用后的获牌。",
    "properties": {
        "target": {"type": "string", "description": "装备基础件名称"},
        "level": {"type": "integer", "minimum": 1, "maximum": 6},
        "rows": {"type": "array", "maxItems": 100, "items": {"type": "integer", "minimum": 0, "maximum": 1000000},
                 "description": "未来刷新次数，给各点累计概率和恰好该次达标概率"},
        "missed_rows": {"type": "integer", "minimum": 0, "maximum": 1000000, "description": "同一本数此前连续没出现的刷新次数"},
        "copies": {"type": "integer", "minimum": 1, "maximum": 8, "description": "还需买几件基础件，默认1，进阶通常需2"},
        "item_taken": {"type": "object","additionalProperties": {"type": "integer", "minimum": 0},
                       "description": "各装备当前占用基础件总数，进阶算两件"},
        "operator_taken": {"type": "object","additionalProperties": {"type": "integer", "minimum": 0},
                           "description": "已占用干员张数，已折算为初始干员"},
        "p_override": {"type": "number", "minimum": 0, "maximum": 1,
                       "description": "仅当玩家明确给出每刷出现目标的概率时用，小数"},
        "plot": {"type": "string", "enum": ["cdf", "pmf", "both", "off"],
                 "description": "需要图时选累计达标 cdf、恰好该刷达标 pmf 或两图 both。仅供试算的方案选 off。"},
        "table": {"type": "string", "enum": ["cdf", "pmf", "both"],
                  "description": "只需表格时选累计 cdf、恰好该刷 pmf 或两者 both。只列 rows 的刷数。"},
    },
}
GUIDE = """
普通商店刷新找装备（含电话、寻呼等装备本身）用 lookup_ban_pool，例 {"query":{"equipment_shop":{"target":"精准狙击镜","level":4,"rows":[5,10,20]}}}。
每个本数分别算，问最优本数比较所有可刷本数。未告知 Ban 时留空；已知禁用或未禁放外层 known_banned / known_active。问进阶填基础名和还差的 copies 数。missed_rows 只填此前同池未中次数。p_override 只用玩家明确给的概率。
明确这是假设库存固定的社区模型估算，不能说是官服掉率。报单刷、平均还要几刷、50%/90%分位和指定刷数累计概率。平均刷数不等于保底。只计算刷出机会，多件按每次出现都买走、不回池，实际买得起还要另核预算。按 distribution 说明分布，不能把未知 Ban 的平均概率再取倒数。p_range 是不同可能开局之间的差异，同一局空刷不消耗库存。问首次在哪一刷出现时展示 pmf，可同时给累计 cdf，勿只写平均或给别的本数。需画图时各档用同一 plot，rows 含玩家关心的刷数。程序按本题实算生成图表，无需手抄。遇到刷不到的情况说明 reason。与使用装备获得干员的 item_draw 区分。
"""
_SOURCE = "https://github.com/sganggs/Stronghold-Protocol/blob/8c3c6696019b86a3c2340ff0382a557762913ea2/"
SHOP_CONFIG_SOURCE = {
    "title": "规程 1.0.1 调度中心配置", "url": _SOURCE + "data/versions/act3autochess-v3_1_1/config.json",
}
SOURCES = [
    {"title": "普通商店装备等阶权重 · 社区假设", "url": _SOURCE + "docs/research/04-items.md#L476"},
    {"title": "装备格抽样与库存", "url": _SOURCE + "server/match/pool.js#L168-L201"},
    SHOP_CONFIG_SOURCE,
]
_SHOP = re.compile(r"刷|商店|调度中心|几本|[1-6一二两三四五六]本|库存|[dD]几")
_STATISTIC = re.compile(r"期望|分布|几次|出率|概率|几率|出货")
_GRAB_COUNT = re.compile(
    r"抓(?:取)?(?:(?:几|多少)(?:次|张)[\w·]{1,12}?(?=才|就|能|可|[^\w·]|$)"
    r"|[\w·]{1,12}?(?:次数|多少次|几次))"
)
GIFT_GUIDE = ("按抓取干员的次数计，核对获得时的特质、晋升时的触发次数和装备合并规则。"
              "商店刷新率和留池率不能代替赠装概率。未给权重且无偏向依据时默认等概率，直接算出期望并注明假设。若晋升触发顺序有歧义，可并列两种结果。")


def _mentions_equipment(text):
    return ("装备" in text or any(name in text for name in snapshot()["ultimate_shop"]["equipment"])
            or any(name in text for name in EQUIPMENT_ALIASES if len(name) > 1)
            or bool(re.search(r"刷.{0,6}蛋|蛋.{0,6}(?:刷|概率|期望)", text)))


def operator_gift(text):
    """Count acquisitions of a separate target, not purchases of the item itself."""
    if "抓" not in text or _SHOP.search(text) or item_draws.relevant(text):
        return False
    match = _GRAB_COUNT.search(re.sub(r"\s+", "", text))
    return bool(match and not _mentions_equipment(match[0]) and _mentions_equipment(text))


def relevant(text):
    return bool((_SHOP.search(text) or _STATISTIC.search(text))
                and _mentions_equipment(text) and not operator_gift(text))


_TABLE = re.compile(
    r"(?P<off>(?:不用|不要|无需|不必|不需要|别|不想|不再)(?:再)?(?:看|给|列成?|整理成|做成)?表格?"
    r"|只(?:看|要|报|给)(?:均值|期望|数字|文字))"
    r"|(?:列成|整理成|做成|列|制|只看|只要|只需要|给我?|用|附上?)一?(?:个|张|份)?(?:对照|对比|数据|概率)?"
    r"表(?:格|$|[，,。！？!?]|比较|对比|展示|列出|就行)|表格?(?:即可|就行)"
)


def _distribution(q):
    exact = re.search(r"恰(?:好|在)|刚好|正好|每一刷才|(?:最后|最末|末)一?(?:刷|次|回)才|第[几哪一二三四五六七八九十百0-9]+(?:刷|次|回)才|pmf", q, re.I)
    cumulative = re.search(r"累计|累积|以内|[刷次回]内|cdf", q, re.I)
    if re.search(r"(?:首次|第一次|头一回).{0,12}第[几哪]|第[几哪].{0,8}(?:首次|第一次|头一回)", q):
        exact = True
    return ("both" if cumulative else "pmf") if exact else "cdf"


def with_plot(arguments, question):
    """Default the presentation only, never choose a target, level or probability."""
    try:
        args = json.loads(arguments)
        shop = args.get("query", {}).get("equipment_shop")
    except (AttributeError, TypeError, ValueError):
        return arguments  # Let normal argument validation explain the error.
    if not isinstance(shop, dict):
        return arguments
    q = re.sub(r"\s+", "", question)
    choice = chart_preference(q)
    table = None
    for match in _TABLE.finditer(q):
        table = match["off"] is None
    if table is False:
        shop.pop("table", None)
    skip_distribution = re.search(r"(?:不用|不要|无需|不必|不需要|别|不想|不再)(?:看|给)?分布", q)
    requested = _distribution(q)
    if choice is None and re.search(r"画出来|画一下|都画|也画", q) and not re.search(r"不画|别画|不用画|不要画", q):
        choice = True
    if choice is False or (choice is None and (table or skip_distribution)):
        if table:
            shop.setdefault("table", requested)
            if requested == "both" and shop["table"] in ("cdf", "pmf"):
                shop["table"] = "both"
        shop["plot"] = "off"
    elif choice or "分布" in q:
        shop.setdefault("plot", requested)
        if choice and requested == "both" and shop["plot"] in ("cdf", "pmf") and not table:
            shop["plot"] = "both"
    elif table is not False:
        return arguments
    return json.dumps(args, ensure_ascii=False)


def _int(x, low, high, label):
    if type(x) is not int or not low <= x <= high:
        raise ValueError(f"{label} 应为 {low} 到 {high} 的整数")
    return x


def _rates(level, tier, choices, compiler, states, config, taken):
    """Group worlds by numerator and denominator before evaluating the waiting law."""
    # A depleted tier drops to the next stocked lower tier. The simulator also
    # searches upward when none is lower. Never promise above-level equipment.
    source_tiers = set()
    for t in range(1, level + 1):
        order = [*range(t, 0, -1), *range(t + 1, level + 1)]
        if next((i for i in order if choices[i]), None) == tier:
            source_tiers.add(t)
    if not isinstance(taken, dict) or len(taken) > len(compiler.operators):
        raise ValueError("operator_taken 应列出干员及其已占库存")
    required = 0
    used = Counter()
    for name, count in taken.items():
        bit = compiler._resolve_names(name)
        row = compiler.operators[bit.bit_length() - 1]
        t = row["tier"]
        if row["acquisition"] != "常驻":
            raise ValueError("装备等阶权重仅使用常驻干员，不能扣自选占用")
        if required & bit:
            raise ValueError("同一干员的库存只填一次")
        count = _int(count, 0, row.get("shop_copies", config["pool_copies"][str(t)]), name)
        if count:
            required |= bit
            used[t] += count

    # Personal picks join ordinary chess rolls separately. SharedPool.tierShares
    # uses only visible preset entries, not the extra DIY roll entries.
    masks = Counter()
    for i, op in enumerate(compiler.operators):
        t = op["tier"]
        if t <= level and op["acquisition"] == "常驻":
            weight = op.get("shop_copies", config["pool_copies"][str(t)])
            masks[t in source_tiers, weight] |= 1 << i
    yes, no = ([(bits, w) for (flag, w), bits in masks.items() if flag == active] for active in (True, False))
    offset = sum(used[t] for t in source_tiers)
    total_taken = sum(used[t] for t in range(1,level + 1))
    rates = Counter()
    worlds = 0
    for state in states:
        if state.present & required != required:
            continue
        worlds += 1
        num = sum((state.present & bits).bit_count() * w for bits, w in yes) - offset
        total = num + sum((state.present & bits).bit_count() * w for bits, w in no) - (total_taken - offset)
        # Community fallback when no eligible operator copies remain.
        rate = (num / total if total else len(source_tiers) / level) / choices[tier]
        rates[rate] += state.weight
    if not worlds:
        raise ValueError("干员占用与已知禁用条件冲突，条件概率未定义")
    return rates, worlds


def _posterior(rates, missed):
    # Log-space weights remain useful even after a long run of misses.
    logs = [(p, log(w) + (missed * log1p(-p) if missed else 0))
            for p, w in rates.items() if not (missed and p == 1)]
    if not logs:
        raise ValueError("本题单刷必出，与此前未中记录冲突")
    peak = max(v for _, v in logs)
    weights = [(p, exp(v - peak)) for p, v in logs]
    mass = fsum(w for _, w in weights)
    return [(p, w / mass, log1p(-p) if p < 1 else None) for p, w in weights]


def _wait(rates, missed, k, rows, *, plot=False):
    """Mix P(T > n | p) = P(Binomial(n,p) < k), never the one-roll hazards."""
    distribution = _posterior(rates, missed)
    fixed = len(distribution) == 1
    cache = {}

    def chance(n, p, lq):
        if lq is None:
            return 1.0
        if k == 1:
            return -expm1(n * lq)
        if n * p < k / 2:
            # Subtracting the lower tail from one would erase rare events.
            # From k hits onward (n-j)*p/((j+1)*(1-p)) < 1/2 here.
            term = prod((n-i)*p/(i+1) for i in range(k)) * exp((n-k)*lq)
            total = term
            j = k
            while j < n and term > total * 1e-16:
                term *= (n-j)*p / ((j+1)*(1-p))
                total += term
                j += 1
            return total
        return 1 - fsum(prod((n-i)*p/(i+1) for i in range(j)) * exp((n-j)*lq) for j in range(k))

    def cdf(n):
        if n < k:
            return 0.0
        if n not in cache:
            cache[n] = min(1.0, max(0.0, fsum(w * chance(n, p, lq) for p, w, lq in distribution)))
        return cache[n]

    def quantile(q):
        if never >= 1 - q - 1e-14:
            return None
        lo, hi = k - 1, k
        while cdf(hi) < q - 1e-14:
            hi *= 2
            if hi.bit_length() > 1023:
                raise ValueError("分位数超过浮点数精度")
        while hi - lo > 1:
            mid = (lo + hi) // 2
            if cdf(mid) >= q - 1e-14:
                hi = mid
            else:
                lo = mid
        return hi

    never = fsum(w for p,w,_ in distribution if p == 0)
    mean = None if 0 in rates else fsum(w*k/p for p,w,_ in distribution)
    name = "几何分布" if k == 1 else "负二项分布"

    def sample(n):
        # The kth success occurs here iff the previous n-1 rolls had k-1
        # successes and this roll hits. Adjacent rounded CDFs can both be 1.
        mass = 0.0 if n < k else fsum(
            w * (p * prod((n-i)*p/i for i in range(1, k)) * exp((n-k)*lq)
                 if lq is not None else float(n == k))
            for p, w, lq in distribution
        )
        return {"n": n, "cdf": cdf(n), "pmf": min(1.0, mass)}

    result = {
        "distribution": name if fixed else "混合" + name,
        "per_refresh": fsum(p * w for p, w, _ in distribution),
        "expected_refreshes": mean, "never": never,
        "quantiles": {str(q):quantile(q/100) for q in (50,80,90,95,99)},
        "rows": [sample(n) for n in rows],
        "p_range": [min(rates),max(rates)],
    }
    if plot:
        # Keep requested rows intact. Use the same posterior and CDF cache for
        # bounded local plot samples, even when the model asks for just one row.
        end = max(rows, default=0)
        if len(rows) < 2:
            end = max(end, min(result["quantiles"]["95"] or 100, 1_000_000))
        points = {*range(min(end, k) + 1), *(round(i * end / 16) for i in range(1, 17))}
        result["plot_rows"] = [sample(n) for n in sorted(points.difference(rows))]
    return result


def calculate(spec, compiler, states, data, mode):
    if mode != "mode_multi_abyss" or data["asset_version"] != "act3autochess@V3_1_1":
        raise ValueError("普通装备商店目前核对的是规程序列Ⅰ联合终极模拟")
    if not isinstance(spec, dict) or spec.keys() - SCHEMA["properties"].keys():
        raise ValueError("请核对 equipment_shop 参数，禁用条件放在 query 外层")
    if not states:
        raise ValueError("没有符合已知条件的禁用组合")
    config = data["ultimate_shop"]
    items = config["equipment"]

    names = {normalize(x):x for x in items}

    def resolve(name):
        if isinstance(name, str):
            value = names.get(normalize(EQUIPMENT_ALIASES.get(name, name)))
            if value:
                return value
        raise ValueError("请给出普通商店装备基础件名，进阶件填基础名和所需 copies，合成专属装备请分查原料")

    target = resolve(spec.get("target"))
    item = items[target]
    tier = item["tier"]
    level = _int(spec.get("level"), 1, 6, "level")
    if config["item_slots"][str(level)] != 1:
        raise ValueError("当前装备格数量变化，请重新核实单刷规则")
    k = _int(spec.get("copies", 1), 1, 8, "copies")
    missed = _int(spec.get("missed_rows", 0), 0, 1000000, "missed_rows")
    plot = spec.get("plot", "off")
    if plot not in ("cdf", "pmf", "both", "off"):
        raise ValueError("plot 应为 cdf、pmf、both 或 off")
    if "table" in spec and spec["table"] not in ("cdf", "pmf", "both"):
        raise ValueError("table 应为 cdf、pmf 或 both")
    present = plot != "off" or "table" in spec
    rows = spec.get("rows", [1,5,10,20,30,50,100])
    if not isinstance(rows, list) or len(rows)>100:
        raise ValueError("rows 请给出不超过100个未来刷新次数")
    rows = sorted({_int(n,0,1000000,"rows") for n in rows})
    taken = spec.get("item_taken", {})
    if not isinstance(taken, dict) or len(taken)>len(items):
        raise ValueError("item_taken 请填装备到已占基础件数的映射")
    held = {}
    for key, value in taken.items():
        name = resolve(key)
        if name in held or items[name].get("excluded"):
            raise ValueError("请核对可售装备的已占库存，每件只填一次")
        held[name] = _int(value,0,1000000,name)
    choices = Counter(i["tier"] for name,i in items.items() if i.get("copies",0)>held.get(name,0))
    left = max(0,item.get("copies",0)-held.get(target,0))
    result = dict(target=target, level=level, item_slots=1, tier=tier, copies=k, missed_rows=missed,
                  stock_left=left, stock_cap=item.get("copies"), same_tier_names=choices[tier],
                  assumptions=("普通整页刷新，一次一个新装备格。从下一刷起算，含命中那次。"
                               "同局禁用、本数和其他库存固定，空刷不扣库存。"
                               + ("每次刷出目标都买走且不返还。" if k > 1 else "首次出现即停止。")
                               + "未核购买预算。"))
    if present:
        result["item_taken"] = {name: n for name, n in held.items() if n}
        if plot != "off":
            result["plot"] = plot
        if "table" in spec:
            result["table"] = spec["table"]
    reason = None
    if item.get("excluded"):
        reason = "普通商店不出售，仅来自" + item["excluded"]
    elif level < tier:
        reason = f"目标为{tier}阶，当前只有{level}本"
    elif k > left:
        reason = f"只剩{left}件，每次刷出都买走且库存不回补时，无法再刷出{k}件"
    override = spec.get("p_override")
    if reason:
        result.update(reason=reason, possible=False, expected_refreshes=None, never=1.0,
                      rows=[dict(n=n, cdf=0.0, pmf=0.0) for n in rows])
        if not left or tier>level:
            result["per_refresh"] = 0.0
        return result
    if override is not None:
        if type(override) not in (float, int) or not 0 <= override <= 1 or not isfinite(override):
            raise ValueError("p_override 请给出玩家指定的单刷概率，范围 0 至 1")
        if override and not isfinite(k / override):
            raise ValueError("指定的单刷概率过小，超过浮点数精度")
        rates = {override:1}
        if present:
            result["p_override"] = override
        result["model"] = "按玩家给定的固定单刷概率计算"
    else:
        rates, worlds = _rates(level,tier,choices,compiler,states,config,spec.get("operator_taken",{}))
        if present and spec.get("operator_taken"):
            result["operator_taken"] = {name: n for name, n in spec["operator_taken"].items() if n}
        result.update(states=worlds,model="社区模拟器假设，非官服实测。按可抽干员剩余张数决定等阶，再在该阶有库存的装备名称中等概率选一件。")
    result.update(_wait(rates, missed, k, rows, plot=plot != "off"))
    if len(rates) > 1:
        result["p_range_scope"] = "不同可行禁用局之间的单刷概率范围。局内空刷不会改变该局概率，禁用未知时按各局条件加权。"
    result["possible"] = result["never"] < 1
    if result["never"]:
        result["reason"] = "部分或全部可能开局的目标概率为零，无有限的无条件等待期望"
    return result
