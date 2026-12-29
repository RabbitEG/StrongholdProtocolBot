"""Resolve one structured operator field and read only pinned, local thumbnails."""
from dataclasses import dataclass
from functools import lru_cache
from hashlib import sha256
from io import BytesIO
import json
from pathlib import Path
import re
import stat
import unicodedata

from PIL import Image

from .operator_book import _NICKS

DATA = Path(__file__).with_name("data")
PACK = DATA.parents[1] / "data" / "operator-avatars"
MAX_BYTES = 128 * 1024
# Original line artwork, shared with the static site. Only constants enter SVG paths.
ROLE_ICONS = {
    "先锋": ("#7ff1ea", "M6 21V3m0 1h13l-4 5 4 5H6"),
    "近卫": ("#ffe16b", "m4 20 5-5m-4-3 7 7M8 13 17 4l4-1-1 5-9 8"),
    "重装": ("#ffd087", "m12 3 8 3v6q-1 6-8 9-7-3-8-9V6zM12 8v8"),
    "狙击": ("#82e6ff", "M12 2v5m0 10v5M2 12h5m10 0h5M4 12a8 8 0 1 0 16 0 8 8 0 1 0-16 0m8 0h.1"),
    "术师": ("#d7b8ff", "m12 2 7 9-7 11-7-11zM5 11h14m-7-9v20"),
    "医疗": ("#80f0ba", "M9 4h6v5h5v6h-5v5H9v-5H4V9h5z"),
    "辅助": ("#ffb9e8", "m12 7 5 5-5 5-5-5zM6 5q-8 7 0 14M18 5q8 7 0 14"),
    "特种": ("#ffaf95", "M4 7h10l-3-3m3 3-3 3m9 7H10l3 3m-3-3 3-3M4 13v4h2M20 11V7h-2"),
}
ALIASES = dict(_NICKS)
for role in ("近卫", "医疗", "术师"):
    for spelling in (role + "阿米娅", "阿米娅" + role, f"阿米娅({role})"):
        ALIASES[spelling] = "阿米娅" if role == "术师" else f"阿米娅({role})"


@dataclass(frozen=True)
class Identity:
    char_id: str
    name: str
    profession: str


def _key(text):
    return unicodedata.normalize("NFKC", text).strip().lower()


@lru_cache(maxsize=1)
def _directory():
    ids, names = {}, {}
    for row in json.loads((DATA / "operator-identities.json").read_bytes())["forms"]:
        identity = Identity(*row)
        if not re.fullmatch(r"char_[0-9]+_[a-z0-9]+", identity.char_id) or identity.char_id in ids:
            raise ValueError("干员编号异常")
        ids[identity.char_id] = identity
        key = _key(identity.name)
        names[key] = None if key in names else identity
    for alias, name in ALIASES.items():
        names.setdefault(_key(alias), names.get(_key(name)))
    return ids, names


def resolve(name, char_id=None, *, pool=True):
    """Never interpret a prototype, free text or a partial name as an identity."""
    ids, names = _directory()
    if char_id is not None:
        return ids.get(char_id) if isinstance(char_id, str) else None
    if not isinstance(name, str) or len(name) > 64:
        return None
    # The regulation uses the medic template. Explicit forms and IDs remain authoritative.
    if pool and _key(name) == "阿米娅":
        return ids["char_1037_amiya3"]
    return ids.get(name) or names.get(_key(name))


@lru_cache(maxsize=1)
def checksums():
    return json.loads((DATA / "avatar-checksums.json").read_bytes())


def validate(data, digest):
    """The deployment may install only the audited version for this particular ID."""
    if not digest or not 0 < len(data) <= MAX_BYTES or sha256(data).hexdigest() != digest:
        return False
    try:
        with Image.open(BytesIO(data), formats=["PNG"]) as im:
            if im.size not in {(180, 180), (256, 256)} or im.is_animated:
                return False
            im.load()
            return True
    except (OSError, ValueError, SyntaxError, Image.DecompressionBombError):
        return False


@lru_cache(maxsize=192)
def _checked(path, digest, signature):
    with path.open("rb") as stream:
        data = stream.read(MAX_BYTES + 1)
    return data if validate(data, digest) else None


def avatar_bytes(identity):
    if not isinstance(identity, Identity) or _directory()[0].get(identity.char_id) != identity:
        return None
    try:
        digest = checksums().get(identity.char_id)
        if not digest or PACK.is_symlink():
            return None
        path = PACK / (identity.char_id + ".png")
        meta = path.lstat()
        if stat.S_ISREG(meta.st_mode) and 0 < meta.st_size <= MAX_BYTES:
            return _checked(path, digest, (meta.st_ino, meta.st_ctime_ns, meta.st_size))
    except (OSError, ValueError):
        pass
    return None
