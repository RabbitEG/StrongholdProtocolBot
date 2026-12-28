"""Whole counts used in Chinese questions about casts and shop observations."""

_DIGITS = {**{s: i for i, s in enumerate("零一二三四五六七八九")}, "两": 2}
HAN_COUNT = r"(?:[一二两三四五六七八九]?十[一二三四五六七八九]?|[零一二两三四五六七八九])"


def count_value(token: str) -> int:
    """Read a matched integer or a Chinese count through ninety-nine."""
    if token.isdecimal():
        return int(token)
    if "十" in token:
        tens, ones = token.split("十")
        return 10 * _DIGITS.get(tens, 1) + _DIGITS.get(ones, 0)
    return _DIGITS[token]
