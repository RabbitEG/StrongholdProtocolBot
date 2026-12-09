"""Remove displayed links and citation-only lines from QQ reply prose."""

import re


_SCHEME = r"(?:https?://|www\.)"
_DESTINATION = _SCHEME + r"(?:[^\s<>\[\]()\"'`。，“”！？、；：（）【】]|\([^()\s]*\))+"
_MARKDOWN_LINK = re.compile(
    r"\[([^\]\n]+)\]\(\s*<?" + _DESTINATION + r">?(?:[ \t]+[\"'][^\n]*?[\"'])?[ \t]*\)", re.I,
)
_URL = re.compile(r"<?" + _DESTINATION + r">?", re.I)
_MARKER = re.compile(r"\ue200cite[^\ue201\n]*\ue201|【\d+†[^】\n]+】|\[\^[\w-]+\]")
_FOOTNOTE = re.compile(r"^\s*\[\^[\w-]+\]:")
_SOURCE_LINE = re.compile(
    r"^\s*(?:[#>+*-]+\s*)?(?:\*{1,3}|__|【)?\s*"
    r"(?:参考(?:资料|来源|链接|文献)?|引用(?:来源|资料|链接)?|资料(?:来源|出处)|数据来源|数值资料|来源(?:链接)?|"
    r"出处|sources?|references?|citations?)"
    r"\s*(?:\*{1,3}|__|】)?\s*(?:[:：](?P<detail>.*?))?\s*(?:\*{1,3}|__)?\s*$", re.I,
)
_NAMED_SOURCE = re.compile(r"\s*(?:PRTS(?:\s*Wiki)?|鹰角(?:网络|公告)?|维基(?:百科)?)\s*", re.I)
_EMPTY_LINE = re.compile(r"\s*(?:\d+[.)、])?[\s#*+>\-·、.｜|，。!?！？:：;；<>()（）【】`]*")
_EMPTY_PAIR = re.compile(r"\([ \t]*\)|（[ \t]*）")
_CITATION_LIST = re.compile(r"\s*(?:[-+*]\s+|\d+[.)、]\s*)")


def _without_url(match: re.Match) -> str:
    value = match[0].rstrip(">")
    return value[len(value.rstrip(".,;:!?")):]


def without_citations(text: str) -> str:
    """Keep labels used in sentences and drop separate provenance lines."""
    lines = []
    source_list = False
    for line in text.splitlines():
        source_heading = _SOURCE_LINE.fullmatch(line)
        detail = (source_heading["detail"] or "").strip() if source_heading else ""
        if _FOOTNOTE.match(line) or (source_heading and (not detail or _URL.search(detail) or _NAMED_SOURCE.fullmatch(detail))):
            source_list = True
            continue
        if not line.strip():
            if lines and lines[-1]:
                lines.append("")
            continue
        if _EMPTY_LINE.fullmatch(_URL.sub("", _MARKDOWN_LINK.sub("", _MARKER.sub("", line)))):
            # A standalone link, marker, or source list item has no surrounding prose.
            if _URL.search(line) or _MARKER.search(line):
                continue
        if source_list:
            labels = _MARKDOWN_LINK.sub("", line)
            if _CITATION_LIST.match(line) and (_URL.search(line) or labels != line):
                continue
            source_list = False
        clean = _URL.sub(_without_url, _MARKDOWN_LINK.sub(r"\1", _MARKER.sub("", line)))
        if clean != line:
            clean = _EMPTY_PAIR.sub("", clean).rstrip()
        if clean.strip():
            lines.append(clean)
    return "\n".join(lines).strip()
