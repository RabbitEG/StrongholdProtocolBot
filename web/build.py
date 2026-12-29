"""Build the static site. Only public assets are copied into the output."""
import argparse
import json
import re
import subprocess
import sys
from pathlib import Path
from shutil import copyfile

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(ROOT))
from stronghold.operator_aliases import ALIASES
from stronghold import avatars

ASSETS = ("index.html", "logo.svg", "terminal.svg", "art.js", "app.js", "avatars.js", "avatars.css", "samples.js",
          "labels.js", "summary.js", "theme.css", "roster.js", "roster.css", "shop.js", "shop.css", "ban.js",
          "ban.css", "forms.js", "forms.css", "py/client.js", "py/worker.js")


def build(out):
    out = out.resolve()
    if out.exists() and any(out.iterdir()):
        raise SystemExit("请指定空目录，以免发布无关文件")
    out.mkdir(parents=True, exist_ok=True)
    for name in ASSETS:
        dest = out / name
        dest.parent.mkdir(parents=True, exist_ok=True)
        copyfile(HERE / name, dest)
    (out / "data").mkdir()
    for path in (ROOT / "stronghold/data").glob("*.json"):
        if not path.is_symlink() and path.name != "operator-identities.json":
            copyfile(path, out / "data" / path.name)
    version = re.search(r"^## v([0-9.]+) ", (ROOT / "CHANGELOG.md").read_text(encoding="utf-8"), re.M)[1]
    identities = json.loads((avatars.DATA / "operator-identities.json").read_bytes())
    meta = dict(version=version, aliases=ALIASES, forms=identities["forms"],
                avatarAliases=avatars.ALIASES, roleIcons=avatars.ROLE_ICONS,
                poolForms={o["name"]: avatars.resolve(o["name"]).char_id
                           for o in json.loads((out / "data/pool-regulation-i-1.0.1.json").read_bytes())["operators"]
                           if avatars.resolve(o["name"]) != avatars.resolve(o["name"], pool=False)})
    (out / "meta.json").write_text(json.dumps(meta, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    copyfile(ROOT / "LICENSE", out / "LICENSE.txt")
    copyfile(ROOT / "THIRD_PARTY_NOTICES.md", out / "THIRD_PARTY_NOTICES.txt")
    (out / ".nojekyll").touch()
    subprocess.run([sys.executable, str(HERE / "py/build.py"), str(out)], check=True)
    print(f"卫戍协议数值终端 · v{version} · {out}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, default=ROOT / "dist")
    build(parser.parse_args().out)
