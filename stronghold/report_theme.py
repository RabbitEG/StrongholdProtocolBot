"""Shared terminal styling and local artwork for QQ reports and Help."""

from functools import cache
from pathlib import Path
from random import choice


CHASSIS = "#0c0b20"
PAPER = "#efeff3"
INK = "#17162a"
MUTED = "#4b4966"
RULE = "#c1bddb"
COBALT = "#3128b7"
CYAN = "#40e4fb"
YELLOW = "#ffe16b"
SERIES_COLORS = (COBALT, "#8b5900", "#00746f", "#8039a5", "#aa315b", "#526727")

TERMINAL_STYLE = Path(__file__).with_suffix(".css").read_text(encoding="utf-8")

_CLOSURE_ART = Path(__file__).resolve().parents[1] / "data" / "design-reference" / "closure-terminal"
_CLOSURE_FILES = ("closure-pet-avatar.png", "closure-pet-idle-avatar.png", "closure-pet-thinking-avatar.png")


@cache
def _closure_avatars() -> tuple[bytes, ...]:
    avatars = []
    for filename in _CLOSURE_FILES:
        try:
            avatars.append((_CLOSURE_ART / filename).read_bytes())
        except FileNotFoundError:
            continue
    return tuple(avatars)


def choose_closure_avatar() -> bytes:
    """Choose one locally installed expression per reply."""
    avatars = _closure_avatars()
    return choice(avatars) if avatars else b""
