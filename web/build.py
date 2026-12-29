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

ASSETS = ("index.html", "logo.svg", "terminal.svg", "art.js", "app.js", "samples.js",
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
        if not path.is_symlink():
            copyfile(path, out / "data" / path.name)
    version = re.search(r"^## v([0-9.]+) ", (ROOT / "CHANGELOG.md").read_text(encoding="utf-8"), re.M)[1]
    (out / "meta.json").write_text(json.dumps(dict(version=version, aliases=ALIASES), ensure_ascii=False),
                                   encoding="utf-8")
    copyfile(ROOT / "LICENSE", out / "LICENSE.txt")
    copyfile(ROOT / "THIRD_PARTY_NOTICES.md", out / "THIRD_PARTY_NOTICES.txt")
    (out / ".nojekyll").touch()
    subprocess.run([sys.executable, str(HERE / "py/build.py"), str(out)], check=True)
    print(f"卫戍协议数值终端 · v{version} · {out}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, default=ROOT / "dist")
    build(parser.parse_args().out)
