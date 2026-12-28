"""Explicit maintainer-only download of the CN data tables. No startup/network hook."""
from contextlib import contextmanager
import hashlib
import json
import os
from pathlib import Path
import re
from tempfile import TemporaryDirectory
from urllib.request import Request, urlopen

from .operator_data import REQUIRED

_API = "https://api.github.com/repos/Kengxxiao/ArknightsGameData/"
_EXCEL = "zh_CN/gamedata/excel"


def _fetch(suffix, limit, *, blob=False):
    req = Request(_API + suffix, headers={
        "User-Agent": "StrongholdProtocolBot/1 (private game data refresh)",
        "Accept": "application/vnd.github.raw+json" if blob else "application/vnd.github+json",
    })
    with urlopen(req, timeout=90) as response:
        if response.status != 200 or not response.geturl().startswith(_API):
            raise ValueError("国服资料下载地址或响应无效")
        value = response.read(limit + 1)
    if len(value) > limit:
        raise ValueError("资料大小超出清单，已取消更新")
    return value


def _git_blob(data):
    return hashlib.sha1(b"blob " + str(len(data)).encode() + b"\0" + data).hexdigest()


def _identity(sha):
    if not isinstance(sha, str) or not re.fullmatch("[0-9a-f]{40}", sha):
        raise ValueError("无效的国服表版本号")
    return sha


@contextmanager
def downloaded(cache: Path, *, revision=None):
    """Pin every file to one commit. A corrupt cache entry is never published."""
    commit = _identity(revision or json.loads(_fetch("commits?sha=master&per_page=1", 200_000))[0]["sha"])
    contents = json.loads(_fetch(f"contents/{_EXCEL}?ref={commit}", 4_000_000))
    files = {row["name"]: row for row in contents if row["type"] == "file"}
    cache.mkdir(mode=0o700, exist_ok=True, parents=True)
    with TemporaryDirectory(dir=cache, prefix="index-") as scratch:
        folder = Path(scratch)
        manifest = {"commit": commit, "files": {}}
        for stem in REQUIRED:
            name = stem + ".json"
            row = files.get(name)
            if not row or type(row["size"]) is not int or not 0 < row["size"] < 100_000_000:
                raise ValueError(f"国服资料清单异常，无法获取 {name}")
            sha, size = _identity(row["sha"]), row["size"]
            cached = cache / sha
            good = (cached.is_file() and not cached.is_symlink() and
                    cached.stat().st_size == size and _git_blob(cached.read_bytes()) == sha)
            if not good:
                raw = _fetch("git/blobs/" + sha, size, blob=True)
                if len(raw) != size or _git_blob(raw) != sha:
                    raise ValueError(f"国服资料版本校验失败，{name}")
                temp = folder / sha
                temp.write_bytes(raw)
                temp.chmod(0o600)
                os.replace(temp, cached)
            os.link(cached, folder / name, follow_symlinks=False)
            manifest["files"][name] = sha
        (folder / "source.json").write_text(json.dumps(manifest, sort_keys=True), encoding="utf-8")
        yield folder, commit

