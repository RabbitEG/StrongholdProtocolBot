"""Search the current Ban alphabets."""

from functools import lru_cache
from itertools import product
import re
import unicodedata

from pypinyin import lazy_pinyin

from .ban_codes import NAME_VERSION, MatchBans, decode, han_book


@lru_cache(maxsize=1)
def _indexes():
    indexes = []
    for side in han_book()[0]:
        by_text = {}
        for letters, part in side.items():
            reading = lazy_pinyin(part.char)[0]
            for key in (part.char, reading):
                by_text.setdefault(key, []).append((part.char, letters, reading))
        indexes.append(by_text)
    return indexes


def _tokens(text):
    if not isinstance(text, str) or not 1 <= len(text) <= 48:
        raise ValueError("请给出一至两个音节，可以固定其中一个汉字。")
    # Keep ü distinct from u even when tone marks are present.
    plain = unicodedata.normalize("NFD", text.lower().replace("u:", "v")).replace("u\u0308", "v")
    plain = re.sub("[\u0300\u0301\u0304\u030c]", "", plain)
    plain = re.sub(r"(?<=[a-z])[0-5]", " ", plain)
    if re.search(r"[^a-z一-鿿\s'’-]", plain):
        raise ValueError("只支持汉字和全拼，可用空格或隔音符分开。")
    tokens = re.findall(r"[a-z]+|[一-鿿]", plain)
    if len(tokens) not in (1, 2):
        raise ValueError("请给出一至两个音节。")
    return tokens


def lookup(text: str, position: str = "auto") -> dict:
    tokens = _tokens(text)
    if position not in ("auto", "first", "second", "pair") or (
        position in ("first", "second") and len(tokens) != 1
    ):
        raise ValueError("首字 first 或次字 second 各查一个音节，两字连查用 pair。")
    first, second = _indexes()
    matches = []
    if len(tokens) == 1 and position != "pair":
        for label, index in (("first", first), ("second", second)):
            if position in ("auto", label):
                for char, letters, reading in index.get(tokens[0], ()):
                    matches.append({"position": label, "han": char, "letters": letters, "pinyin": reading})
    if position in ("pair", "auto"):
        word = tokens[0]
        splits = [tokens] if len(tokens) == 2 else [(word[:i], word[i:]) for i in range(1, len(word))]
        for left, right in splits:
            for a, b in product(first.get(left, ()), second.get(right, ())):
                match = decode(a[1] + b[1])
                matches.append({"position": "pair", "han": match.han, "code": match.code,
                                "number": match.number, "pinyin": a[2] + " " + b[2]})
    return {"input": text, "position": position, "count": len(matches), "matches": matches,
            "scope": f"本 Bot 现行代号表 v{NAME_VERSION}，只按字典单字首选读音匹配，不分声调。汉字按原字固定，只查出池版。"}


def resolve_command(text: str) -> tuple[MatchBans, str]:
    """Prefer current names for /ban searches. Never guess when binding a game."""
    han_pair = bool(re.fullmatch(r"[一-鿿]{2}", text))
    try:
        return decode(text), ""
    except ValueError:
        if not han_pair and not re.search(r"[a-zA-ZüÜ]", text):
            raise
        query = " ".join(lazy_pinyin(c)[0] for c in text) if han_pair else text
        matches = lookup(query, "pair")["matches"]
        if not matches:
            raise
        first = matches[0]
        return decode(first["code"]), f"按同音「{first['pinyin']}」匹配，共 {len(matches)} 组，显示第一组。"
