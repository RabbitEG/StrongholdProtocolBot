"""Recognize self-contained Ban queries that can go straight to the local tool."""

import re
from collections.abc import Sequence
from dataclasses import dataclass

from .ban_pool import OTHER_MODE, parse_covenant_names
from . import equipment_shop, item_draws
from .operator_aliases import STRATEGY_PREFIX, OperatorAliases
from .shop_history import COUNTED_REWARD, promotion_window
from .store import normalize


_BAN = r"(?:ban|禁用|封禁)"
_BAN_SLOTS = rf"{_BAN}\s*[位池]"
_EXEMPT_QUERY = rf"哪些(?:小|附加)?盟约(?:免|不会被|不能被)\s*{_BAN}"
_TIER = r"(?:[1-6一二三四五六]\s*[本阶费]|(?:iii|ii|iv|vi|i|v)\s*阶|t[1-6])"
_TIERS = rf"{_TIER}(?:[\s、，,/和及与]*{_TIER})*"
_MANUAL_POOL = re.compile(r"(?:\d+|[一二三四五六七八九十两]+)\s*(?:个|种)?候选")
_CODE_QUERY = re.compile(
    r"(?:ban|代号).{0,48}(?:首字|次字|第[一二12]个?字|拼音|发音|读音)"
    r"|(?:首字|次字|第[一二12]个?字|拼音|发音|读音).{0,48}(?:ban|代号)|[a-z]{2,}的?ban位"
    r"|代号字|短码|(?:ban|禁用|盟约).{0,45}(?:代号|编号|对应.{0,4}字)|(?:代号|编号).{0,45}(?:ban|禁|盟约)", re.I)


def is_ban_code_query(question: str) -> bool:
    return bool(_CODE_QUERY.search(question))


_BAN_TOPIC = re.compile(
    rf"{_BAN}\s*[位池]|(?:大|小|核心|附加)?盟约.{{0,16}}{_BAN}|"
    rf"{_BAN}.{{0,50}}(?:盟约|调配池|概率|几率|{_TIER})"
)
_POOL_TOPIC = re.compile(r"调配池|常驻池|禁用组合|封禁组合|受限池|可刷名单|剩余干员")
_PRESENCE = re.compile(
    r"都(?:还)?在|全部(?:在|存在|缺席)|存在|缺席|留(?:在|下|了)|[进入出]池|池里|卡池|牌池|(?:还)?剩|被保留|刷(?:到|不出)"
)
_POPULATION = re.compile(r"干员|叠层位|叠加|成员")
_STATISTIC = re.compile(r"概率|机率|几率|期望|分布|至少|至多|恰好|排序|最多|最少")
_INTRO = r"(?:卫戍协议[里中]?\s*|(?:联合(?:模拟)?\s*)?终极模拟[里中]?\s*|帮我\s*|查一下\s*|告诉我\s*)*"
_ROSTER_QUERY = re.compile(
    rf"{_INTRO}(?:(?:假设|这把|这局)\s*)?{_BAN}(?:掉|了)?\s*[:：]?\s*"
    rf"(?P<banned>[a-z\u3400-\u9fff\s、，,/+·【】()]{{1,90}}?)"
    rf"[\s，,、]*(?:之后|以后|后)?[\s，,、]*(?P<tiers>{_TIERS})\s*(?:的?(?:调配池|池子))?"
    r"\s*(?:的)?(?:各自|分别|各)?(?:还?剩|还能刷到|还能刷|还有|有|留下|保留)(?:下)?(?:哪些|哪几[个位]|谁|什么|多少)"
    r"(?:干员|人)?[\s。？?!！]*"
)
_TIER_FOLLOWUP = re.compile(rf"(?:(?:那|换成|改成)\s*)?(?P<tiers>{_TIERS})\s*呢?[\s。？?!！]*")
_RULE_QUERY = re.compile(
    rf"{_INTRO}(?:(?:查|看)?{_BAN_SLOTS}(?:的?(?:规则|机制))?(?:怎么[抽选算]|是多少|有哪些|是什么|是啥)?|"
    rf"怎么[抽选算]\s*{_BAN_SLOTS}|"
    rf"(?:大|小|大小|核心和附加)?盟约怎么\s*{_BAN}|"
    rf"(?:大|小|大小|核心|附加)盟约(?:分别|各)?\s*{_BAN}\s*(?:几个|多少个)|"
    rf"{_EXEMPT_QUERY}|{_BAN_SLOTS}怎么[抽选算][，,]\s*{_EXEMPT_QUERY})[\s。？?!！]*"
)
_TARGET_QUERY = re.compile(
    rf"{_INTRO}(?P<targets>[\u3400-\u9fff、，,\s]{{1,60}}?)\s*"
    rf"(?:能不能被|会不会被|是否会被|不会被|不能被|能被|会被|会不会|被)\s*{_BAN}(?:掉)?"
    r"(?:的吗|吗|(?:的)?(?:概率|几率)(?:有多大|多大|是多少|多少)?)?[\s。？?!！]*"
)
_TIER_NUMBER = {alias: tier for tier, aliases in enumerate(("1 一 i", "2 二 ii", "3 三 iii", "4 四 iv", "5 五 v", "6 六 vi"), 1)
                for alias in aliases.split()}

_ACQUIRE = re.compile(r"(?:抓|刷|抽|招|买|拿|找|看|领|搜)到")
_ACQUISITION_AMOUNT = re.compile(r"概率|几率|机率|平均|期望|多少(?:刷|下|次)")
_SHOP_AVERAGE = re.compile(r"(?:平均|期望).{0,12}(?:刷|搜|d|下|次)|(?:刷|搜|d)\s*多少(?:下|次)")
_SHOP_CONTEXT = re.compile(r"回合|商店|调度中心|晋升|策略|刷新|(?:[1-6一二三四五六]\s*本)")
_ROUND_QUERY = re.compile(r"(?:第\s*)?(?P<round>\d{1,2}|十[一二三四五]?|[一二三四五六七八九])\s*回合")
_SHOP_LEVEL = re.compile(r"(?:调度中心\s*)?(?P<level>[1-6一二三四五六])\s*本|调度中心\s*(?P<number>[1-6一二三四五六])\s*级")
_ROLLS = re.compile(r"(?:手动\s*)?(?:刷(?:新)?|d|搜)\s*了?\s*(?P<rolls>\d{1,3})\s*(?:下|次)")
_TARGET = re.compile(
    rf"{_ACQUIRE.pattern}\s*(?:至少\s*)?(?:一|1)?\s*(?:张|个|名)?\s*(?P<target>[^,，。?？!！;；]{{1,48}}?)"
    r"(?=的?(?:概率|几率|机率)|[,，。?？!！;；]|$)"
)
_STRATEGY = re.compile(r"策略(?:是|选|带|用|为|[:：])\s*(?P<strategy>[^,，。?？!！;；\s]+)")
_BAN_CONDITION = re.compile(
    rf"{_BAN}(?:掉|了)?\s*(?P<names>[^。?？!！;；]{{1,100}}?)(?=(?:这|的)?情况下|之后|以后|后)"
)
_BAN_LEADING = re.compile(
    rf"{_BAN}(?:掉|了)?\s*(?P<names>[^,，。?？!！;；]{{1,100}}?)"
    r"(?=[,，。?？!！;；]|$)"
)
TAKEN_PASSIVE = re.compile(r"(\d{1,3}|[零〇一二三四五六七八九十两百]+)\s*(?:张|份)(?:已|已经)?被"
                           r"(?:队友|别人|其他人|我|他)?(?:拿走|买走|抓走|占用|拿掉)")
# The single-target shortcut cannot plan when to switch targets, offers or levels.
_PLANNED_SHOP = re.compile(
    r"锁店|锁到|结转|利滚利|先付|付清|留钱|留款|买价|赠刷|免费刷|自然开店|自然排|下轮|下回合|跨轮"
    r"|(?:\d+|[零一二三四五六七八九十两]+)\s*(?:块|金币|轮.{0,6}(?:结束|开战|开店|休整))"
    r"|(?:每|一)(?:新)?排.{0,12}(?:%|％|成|独立)"
    r"|首选|备选|替补|次选|退而求其次|也(?:能用|能接受|能上|行)|(?:只追|先追).{0,18}(?:再|改|换|收)"
)
_SHOP_TURN = re.compile(r"(?:\d{1,2}|[一二三四五六七八九十]{1,2})\s*(?:轮|回合)")
_CHANGED_STOCK = re.compile(
    r"卡牌|同行|扣除|已经持有|有人买|锁牌|自选|专属刷新|特殊刷新|奇迹(?:二阶|二阶段)|(?:开|凑|激活)奇迹|"
    r"(?:拿掉|拿走|拿了|买走|买了|持有|占用|抓走|已有|(?:已经|已|队友|别人|我|他)拿到)"
    r"了?[^，,。！？]{0,16}?(?:\d+|[零〇一二三四五六七八九十两百]+)\s*(?:张|份)"
)


def known_shop_bans(text):
    """A partial list describes evidence about the draw, not the whole ban state."""
    condition = _BAN_CONDITION.search(text) or _BAN_LEADING.search(text)
    if condition and not re.search(r"(?:没|未|不|没有)$", text[:condition.start()]):
        try:
            return parse_covenant_names(condition["names"])
        except ValueError:
            pass
    return ()


@dataclass(frozen=True)
class ShopAcquisitionRequest:
    operator: str
    banned_covenants: tuple[str, ...] = ()
    round_number: int | None = None
    shop_level: int | None = None
    strategy: str | None = None
    paid_refreshes: int | None = None
    average: bool = False


def is_shop_acquisition_query(question: str) -> bool:
    text = normalize(question)
    return bool(promotion_window(text) or
                (_ACQUIRE.search(text) and _ACQUISITION_AMOUNT.search(text) and _SHOP_CONTEXT.search(text)))


def shop_acquisition_request(question: str, aliases: OperatorAliases) -> ShopAcquisitionRequest | None:
    text = normalize(question)
    if (item_draws.relevant(text) or equipment_shop.relevant(text) or not is_shop_acquisition_query(text) or OTHER_MODE.search(text) or _CHANGED_STOCK.search(text)
            or TAKEN_PASSIVE.search(text) or COUNTED_REWARD.search(text)):
        return None
    if _PLANNED_SHOP.search(text) or len(set(_SHOP_TURN.findall(text))) > 1:
        return None
    target = _TARGET.search(text)
    if target is None:
        return None
    try:
        operator = aliases.name_for_tool(target["target"].strip(), kind="operator")
        # Unknown text may be returned verbatim, including a question about
        # the rate itself. Only a resolved name belongs on the direct path.
        if not aliases.exact(operator):
            return None
        banned = ()
        if re.search(_BAN, text):
            banned = known_shop_bans(text)
            if not banned:
                return None
        if choice := _STRATEGY.search(text):
            strategy = aliases.name_for_tool(choice["strategy"], kind="strategy").removeprefix(STRATEGY_PREFIX)
        else:
            strategies = {name.removeprefix(STRATEGY_PREFIX) for name in aliases.mentioned(text)
                          if aliases.kind(name) == "strategy"}
            if len(strategies) > 1:
                return None
            strategy = next(iter(strategies), None)
    except ValueError:
        return None
    round_number = None
    if round_match := _ROUND_QUERY.search(text):
        token = round_match["round"]
        if token.isdecimal():
            round_number = int(token)
        else:
            remainder = token.removeprefix("十")
            round_number = (10 if token.startswith("十") else 0) + ("一二三四五六七八九".index(remainder) + 1 if remainder else 0)
    level_match = _SHOP_LEVEL.search(text)
    rolls_match = _ROLLS.search(text)
    return ShopAcquisitionRequest(
        operator, banned, round_number,
        _TIER_NUMBER[level_match["level"] or level_match["number"]] if level_match else None,
        strategy, int(rolls_match["rolls"]) if rolls_match else None, bool(_SHOP_AVERAGE.search(text)),
    )


def is_ban_query(question: str, *, operators: bool = False) -> bool:
    text = normalize(question)
    if is_shop_acquisition_query(text):
        return False
    return bool(is_ban_code_query(text) or _BAN_TOPIC.search(text) or _POOL_TOPIC.search(text) or (
        (operators or _POPULATION.search(text)) and _PRESENCE.search(text) and _STATISTIC.search(text)
    ))


def uses_hypothetical_pool(question: str) -> bool:
    return bool(_MANUAL_POOL.search(normalize(question)))


def _tier_number(value: str) -> int:
    return _TIER_NUMBER[value.removeprefix("t").rstrip("本阶费").strip()]


def _roster_arguments(tiers: str, banned: str) -> dict:
    numbers = list(dict.fromkeys(_tier_number(token) for token in re.findall(_TIER, tiers)))
    scope = {"tier": numbers[0]} if len(numbers) == 1 else {"tiers": numbers}
    return {**scope, "banned_covenants": [banned.strip(" 、,，")]}


def ban_arguments(question: str, previous_questions: Sequence[str] = ()) -> dict | None:
    text = normalize(question).strip()
    if item_draws.relevant(text) or equipment_shop.relevant(text) or OTHER_MODE.search(text) or is_shop_acquisition_query(text):
        return None
    if match := _ROSTER_QUERY.fullmatch(text):
        return _roster_arguments(match["tiers"], match["banned"])
    if followup := _TIER_FOLLOWUP.fullmatch(text):
        for earlier in reversed(previous_questions):
            earlier = normalize(earlier).strip()
            if match := _ROSTER_QUERY.fullmatch(earlier):
                return _roster_arguments(followup["tiers"], match["banned"])
            if not _TIER_FOLLOWUP.fullmatch(earlier):
                break
    if _RULE_QUERY.fullmatch(text):
        return {}
    if match := _TARGET_QUERY.fullmatch(text):
        # The legacy formatter reports the probability of being banned.
        # A negative statement or requested complement has the opposite
        # meaning and needs an explicit event in the general pool workflow.
        # Keep interrogative 能不能 / 会不会 distinct from negative 不能 / 不会.
        if re.search(r"(?<!能)不能被|(?<!会)不会被", text):
            return None
        try:
            return {"covenants": list(parse_covenant_names(match["targets"]))}
        except ValueError:
            return None
    return None
