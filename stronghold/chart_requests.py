"""Recognize presentation choices independently of the calculation method."""

import re
import unicodedata


_KIND = r"(?:折线图|曲线图?|图表|(?:累计|概率|等待)?分布图|(?:概率|累计|伤害|收益)曲线|(?:概率|函数|对比)图)"
_FIGURE = rf"(?:{_KIND}|图(?!鉴|标|片|像|纸|层|案|中|上显示))"
_VERB = r"(?:画|绘制?|做|出|给(?:我)?|附(?:上)?|加|补|来|生成|发)"
_COUNT = r"(?:一|两|1|2|这|那)?(?:个|张|幅|条)?"
_JOINT = (r"(?:(?:放|画|绘制|合并)(?:在|到|成)(?:同)?一张图(?:里|上)?"
          r"|(?:同|用)一张图(?:里|上)?(?:做个)?(?:比较|对比|看|展示)|(?:两|几|多)条线画到一起)")
_ASK = rf"(?:{_VERB}|只要|想要|想看|需要|要看){_COUNT}{_FIGURE}|{_KIND}(?:呢|也要|都要|也画|也给)|{_JOINT}"
_DESCRIBED = rf"(?:画|绘制?|生成|做|补|给出)[^，,。；;！？!?不别]{{0,10}}?(?:{_KIND}|的图)"
_NO = r"(?:不要|不用|无需|不必|不需要|不想|不再|(?<!分)别|省略|取消|不)(?:再)?(?:给我|帮我)?"
_OFF = (rf"{_NO}(?:{_VERB}|看)?{_COUNT}{_FIGURE}"
        rf"|(?:{_VERB})?{_COUNT}{_FIGURE}(?:就|也)?(?:算了|不用了?|免了|不要了?|先不画)"
        r"|(?:不画|(?<!分)别画)(?:了|$)|只(?:需要|要|看|给|用)(?:文字|数字|均值|期望|表格?(?!面)|数据|结果|数值)|纯文字")
_CHOICE = re.compile(rf"(?P<off>{_OFF}|{_NO}(?:{_DESCRIBED}|{_JOINT}))|{_ASK}|{_DESCRIBED}")
_SHORT = re.compile(rf"(?:那|再|顺便|请|帮我|给我)*(?:{_ASK}|{_OFF}|{_KIND})(?:看看|看下|对比|吧|呢|就行)?[。.!！?？]*")


def _text(question):
    return re.sub(r"\s+", "", unicodedata.normalize("NFKC", question))


def chart_preference(question: str) -> bool | None:
    """Last explicit choice wins. A mention of an old chart need not request a new one."""
    text = _text(question)
    choice = None
    for match in _CHOICE.finditer(text):
        choice = match["off"] is None
    if choice is None and re.fullmatch(rf"{_KIND}[。.!！?？]*", text):
        return True
    return choice


def chart_followup(question: str) -> bool:
    text = _text(question)
    return bool(_SHORT.fullmatch(text) and re.search(r"图|曲线|条线", text))
