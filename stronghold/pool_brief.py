"""Optional question outlines and numerical cross-checks for Ban pool replies."""
import re

from .ban_pool import BAN_POOL_TOOL, lookup_ban_pool, parse_covenant_names

LIST_STYLE = """
名单题用“共几名（含几本）”开头，本数各占一行，直接列名字。
只列所问范围。简单名单的 conclusion 只写总数，blocks 按阶列名字后结束，不展开激活效果、其他阶、其他概率或未问的规则。名单写一次即可。
"""
STYLE = """
Ban 位答复范式，供选用。按原问挑有用的行，每个事实只写一次。短题用一句就够。
结论示例  同时满足的概率为 P%（命中组合数 / 总组合数）。用工具给的 percentage，不再列约分结果。
条件示例  每项一行，空项省略。干员留池和盟约未禁分别写，盟约未禁不等于已激活。
干员｜甲、乙都留池，丙出池
盟约｜甲盟约未禁，乙盟约被禁
本数｜一、二本中，两个指定盟约各至少有两名不同干员留池
说明优先用工具“人数条件拆解”逐组写清已满足的人名、还差几名。只有同时出现在两组中的名字才算兼任。抽样方式一句带过。不复述条件、候选全表、通用规则或工具操作。
条件概率用“已知甲留池时，乙留池的概率为…”开头。比较多种方案时列方案、概率和相差的百分点。
问人数分布才列分布，按留池人数逐行引用 percentage，勿把出池人数当成留池人数。只问期望就给平均人数。
"""
GUIDE = """
玩家完整重述名单及限制时，以本轮为准。只在明确承接或省略条件时沿用历史。
“甲乙不禁且某盟约不禁”求联合概率，放进同一个 events 事件的 all 数组。给定事实才放 given、known_active 或 known_banned。
干员留池用 operators 的 relation=all，盟约至少一个未禁用 count.active_bonds 配 at_least=1。count.bonds 只数被禁项，切勿反写。并列人数条件共享前面的本数限制，直到出现新范围。“二本以下”含一、二本，两个选择器都要写 tier=[1,2]。不同干员在各集合内去重，未要求跨组不同则可兼任。“有两个”默认 at_least=2，“恰好”才用 exactly。
先核对当前题干再运行联合查询。不要把分别算出的边际概率相乘，也不要把上一题的概率当成本题分母。
"""

PAGER_GUIDE = """
寻呼模块。问必出、保底或稳定获取时，在 lookup_ban_pool 用 query.events，例如
{"events":{"本内":{"pager":{"target":"干员全名","shop_level":2}},"不限佩戴者等阶":{"pager":{"target":"干员全名","shop_level":2,"carriers":{}}}}}
shop_level 限制候选上限，carriers 单独筛佩戴者，省略时仅限本内，指定人用 {"names":["干员全名"]}。玩家强调“只考虑某本”时，优先回答佩戴者也限本内的结果。只提本数、没明确佩戴者范围时，若结果不同，正文必须并列列出本内和不限佩戴者等阶两组概率，见工具的“佩戴者范围对照”。按每个佩戴者第一盟约筛拥有它的全部候选，佩戴者同名可出，至多三名不重名。禁用不抹掉仍留池者的原始盟约。默认求首张，不靠目标当佩戴者。已有目标求重复可设 allow_target_carrier=true。已耗尽的候选用 exhausted 名单。
分前提分别用 given，保留所有比较项。事件总概率已去重，routes 分路线，名单为禁用前范围。与另一事件求并集用 any；分清在前提下二选一、全开局中（前提且保底）或其他事件。不要把保底资格当作实际抽到率。说明社区模拟器口径和库存假设。
"""

_NUMBER = dict(zip("一二三四五六七八九", range(1, 10)), 两=2)
_STATUS = re.compile(r"(.+?)(?:全都|都|均|全)?(不被ban|不ban|未禁|不禁|留池|被ban|被禁|出池)", re.I)
_COUNT = re.compile(
    r"(?:(?P<tier>[1-6一二两三四五六])(?:本|阶|费)(?P<bound>以下|以内|以上)?|(?P<all>全阶|不限阶|不限本数))?"
    r"的?(?:有|要有)?(?P<kind>至少|恰好|正好|至多)?(?P<n>[1-9一二两三四五六七八九])"
    r"(?:个|名|位)?(?:不同的?)?(?P<bond>[\u4e00-\u9fff]+?)(?:干员)?"
)


def tier_listing(text):
    return (re.search(r"[一二两三四五六1-6](?:本|阶|费)", text)
            and re.search(r"哪些|有谁|名单|都有谁", text)
            and not re.search(r"概率|几率|期望|分析|为什么|伤害|输出|对比|推荐", text))


def _number(value):
    return int(value) if value.isdigit() else _NUMBER[value]


def joint_query(text, operators):
    """Propose only fully parsed conjunctions. Leave ellipses and alternatives to the model."""
    text = re.sub(r"\s+", "", text).rstrip("。?？")
    match = re.fullmatch(r"(.+?)的?(?:概率|几率)(?:是?多少|有?多大)?", text)
    if not match:
        return None
    conditions = []
    tiers = None
    for clause in re.split(r"[,，]?(?:并且|且|同时)|[,，]", match[1]):
        if status := _STATUS.fullmatch(clause):
            names = list(dict.fromkeys(re.split(r"[、和与]", status[1])))
            retained = status[2].lower() not in ("被ban", "被禁", "出池")
            if set(names) <= operators:
                conditions.append(dict(count=dict(operators=dict(names=names)), relation="all" if retained else "none"))
            else:
                try:
                    bonds = [parse_covenant_names(n) for n in names]
                except ValueError:
                    return None
                if any(len(b) != 1 for b in bonds) or status[2] in ("留池", "出池"):
                    return None
                conditions.append(dict(count=dict(bonds=[b[0] for b in bonds]), relation="none" if retained else "all"))
            continue
        count = _COUNT.fullmatch(clause)
        if not count:
            return None
        try:
            bonds = parse_covenant_names(count["bond"])
        except ValueError:
            return None
        if len(bonds) != 1:
            return None
        if count["all"]:
            tiers = None
        elif count["tier"]:
            n = _number(count["tier"])
            tiers = (list(range(n, 7)) if count["bound"] == "以上"
                     else list(range(1, n + 1)) if count["bound"] else [n])
        selector = dict(covenants=list(bonds))
        if tiers:
            selector["tier"] = tiers
        key = {"恰好": "exactly", "正好": "exactly", "至多": "at_most"}.get(count["kind"], "at_least")
        conditions.append({"count": {"operators": selector}, key: _number(count["n"])})
    if not conditions or len(conditions) > 30:
        return None
    return {"events": {"本轮留池条件": {"all": conditions}}}


def _matches(number, probability):
    decimals = len(number.partition(".")[2])
    return abs(float(number) - probability * 100) <= .5 * 10**(-decimals) + 1e-9


def distribution_note(text, results):
    """Flag explicit row/value transcription mistakes, including a shifted decimal point."""
    metrics = [r["metric"] for name, r in results if name == BAN_POOL_TOOL["name"] and r.get("metric")
               and "operators" in r["metric"].get("definition", {})]
    if len(metrics) != 1:
        return ""
    rows = {r["count"]:r for r in metrics[0]["distribution"]}
    for m in re.finditer(r"留池\s*(\d+)\s*人(?:的?概率)?[约为是：:\s]*(\d+(?:\.\d+)?)\s*[%％]", text):
        row = rows.get(int(m[1]))
        if not row or not row.get("percentage"):
            continue
        if not _matches(m[2], row["probability"]):
            return f"请核对人数分布，留池{m[1]}人对应{row['mass_numerator']} / {row['mass_denominator']}，约{row['percentage']}。未问分布可省略。"
    return ""


def joint_note(store, proposal, results, text):
    """Offer an independent check when a draft appears to answer a different event."""
    if not proposal:
        return ""
    definition = next(iter(proposal["events"].values()))
    for name, result in results:
        if name != BAN_POOL_TOOL["name"] or result.get("error"):
            continue
        if any(result.get(k) for k in ("given", "known_active", "known_banned")):
            continue
        event = next((item for item in result.get("events", {}).values()
                      if item.get("definition") == definition and "percentage" in item), None)
        if event:
            break
    else:
        try:
            check = lookup_ban_pool(store, query=proposal)
        except ValueError:
            return ""
        event = next(iter(check["events"].values()))
    if event.get("probability") is None:
        return ""
    percentages = re.findall(r"(\d+(?:\.\d+)?)\s*[%％]", text)
    if any(_matches(number, event["probability"]) for number in percentages):
        return ""
    if not percentages and f"{event['mass_numerator']}/{event['mass_denominator']}" in re.sub(r"[,，\s]", "", text):
        return ""
    return (f"本轮联合条件独立枚举为 {event['mass_numerator']:,} / {event['mass_denominator']:,}"
            f"（{event['percentage']}）。请对照原问核实有无沿用多余的禁用条件、漏掉并列本数限制或误用条件概率。"
            "若采用其他解释，请说明差异。")
