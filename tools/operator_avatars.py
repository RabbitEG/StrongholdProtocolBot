"""Audit the optional local PNG cache. Only explicit maintenance actions use the network."""
import argparse
from hashlib import sha1
import json
from pathlib import Path
import sys
from tempfile import NamedTemporaryFile
import time
from urllib.parse import unquote, urlsplit

import httpx

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from stronghold import avatars
from stronghold.pool_state import snapshot
from stronghold.reinforcements import REINFORCEMENTS


def targets(all_forms=False):
    if all_forms:
        return [avatars.resolve(None, key) for key in sorted(avatars.checksums())]
    names = [row["name"] for row in snapshot()["operators"]] + list(REINFORCEMENTS)
    return list(dict.fromkeys(avatars.resolve(name) for name in names))


def sources(client, group):
    titles = ["文件:头像 " + op.name + ".png" for op in group]
    response = client.get("https://prts.wiki/api.php", params={
        "action": "query", "format": "json", "prop": "imageinfo", "titles": "|".join(titles),
        "iiprop": "url|size|sha1|timestamp|mime",
    })
    response.raise_for_status()
    return {item["title"]: item["imageinfo"][0] for item in response.json()["query"]["pages"].values()
            if item.get("imageinfo") and item["title"] in titles}


def download(client, op, info):
    addr = urlsplit(info["url"])
    if (addr.scheme != "https" or addr.netloc != "media.prts.wiki" or addr.query or addr.fragment
            or unquote(addr.path).split("/")[-1] != "头像_" + op.name.replace(" ", "_") + ".png"
            or info["mime"] != "image/png" or info["width"] != info["height"]
            or info["width"] not in {180, 256} or not 0 < info["size"] <= avatars.MAX_BYTES):
        raise ValueError("来源或尺寸不符")
    body = bytearray()
    with client.stream("GET", info["url"]) as response:
        response.raise_for_status()
        for chunk in response.iter_bytes(16384):
            body.extend(chunk)
            if len(body) > info["size"]:
                raise ValueError("文件过大")
    if (len(body) != info["size"] or sha1(body).hexdigest() != info["sha1"]
            or not avatars.validate(body, avatars.checksums()[op.char_id])):
        raise ValueError("版本或内容不符")
    return body


def install(op, body):
    root = avatars.PACK
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    if root.resolve() != root:
        raise ValueError("缓存目录不可经过链接")
    dest = root / (op.char_id + ".png")
    if dest.is_symlink() or (dest.exists() and not dest.is_file()):
        raise ValueError("目标不是普通文件")
    with NamedTemporaryFile(dir=root, delete=False) as tmp:
        tmp.write(body)
    Path(tmp.name).replace(dest)


def refresh(client, items, fetch):
    problems = 0
    for start in range(0, len(items), 30):
        group = items[start:start + 30]
        info = sources(client, group)
        for op in group:
            current = avatars.avatar_bytes(op)
            remote = info.get("文件:头像 " + op.name + ".png")
            if current and remote and sha1(current).hexdigest() == remote["sha1"]:
                continue
            if fetch and remote and not current:
                time.sleep(.2)
                try:
                    install(op, download(client, op, remote))
                    continue
                except (OSError, ValueError, httpx.HTTPError):
                    pass
            print("需复核", op.name, op.char_id, remote["timestamp"] if remote else "来源缺失")
            problems += 1
        time.sleep(.35)
    return problems


def main():
    parser = argparse.ArgumentParser(description="离线核验本地干员头像。默认检查常驻、特殊和自选。")
    parser.add_argument("--all", action="store_true", help="包括有核验记录的池外干员")
    action = parser.add_mutually_exclusive_group()
    action.add_argument("--updates", action="store_true", help="联网比对 PRTS 文件版本，不写入")
    action.add_argument("--fetch", action="store_true", help="仅在有权使用的环境下载缺失或损坏的固定版本")
    parser.add_argument("--authorized", action="store_true", help="确认部署环境和使用方式已有素材使用权")
    args = parser.parse_args()
    if args.fetch and not args.authorized:
        parser.error("请先核实素材使用权，再以 --authorized 确认")
    items = targets(args.all)
    if None in items or any(i.char_id not in avatars.checksums() for i in items):
        parser.error("身份或校验清单不完整")
    problems = 0
    if args.fetch or args.updates:
        with httpx.Client(timeout=15, headers={"User-Agent": "Stronghold-Operator-Index/1.0"}) as client:
            try:
                problems = refresh(client, items, args.fetch)
            except (OSError, httpx.HTTPError, ValueError, KeyError, TypeError):
                print("未能完成来源核对，保留已核验缓存。", file=sys.stderr)
                problems += 1
    missing = [op for op in items if not avatars.avatar_bytes(op)]
    for op in missing:
        print("缺失或不符", op.char_id, op.name)
    print(f"可用 {len(items) - len(missing)} / {len(items)} 张")
    return int(bool(problems or missing))


if __name__ == "__main__":
    sys.exit(main())
