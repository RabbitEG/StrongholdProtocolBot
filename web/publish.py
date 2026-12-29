"""Publish a clean public checkout to a dedicated gh-pages branch, without force."""
import argparse
import json
from pathlib import Path
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
BRANCH = "refs/heads/gh-pages"


def git(folder, *args):
    return subprocess.run(
        ["git", "-C", str(folder), "-c", "core.hooksPath=/dev/null", *args],
        check=True, text=True, stdout=subprocess.PIPE, timeout=120,
    ).stdout.strip()


def publish(remote):
    if git(ROOT, "rev-parse", "--show-toplevel") != str(ROOT):
        raise SystemExit("请从公开仓库的工作区发布")
    source = git(ROOT, "rev-parse", "HEAD")
    if git(ROOT, "status", "--porcelain", "--untracked-files=all"):
        raise SystemExit("请先检查工作区，本命令只从已提交的版本构建")
    refs = git(ROOT, "ls-remote", "--heads", remote, "refs/heads/main", BRANCH)
    tips = {ref: sha for sha, ref in (line.split() for line in refs.splitlines())}
    if source != tips.get("refs/heads/main"):
        raise SystemExit("当前检出版本与远端 main 不一致")
    prior = tips.get(BRANCH)
    with tempfile.TemporaryDirectory() as tmp:
        # Build in a fresh clone. Ignored deployment files never enter the site.
        checkout = Path(tmp) / "source"
        git(tmp, "clone", "--quiet", "--local", "--no-hardlinks", "--no-checkout", str(ROOT), str(checkout))
        git(checkout, "checkout", "--quiet", "--detach", source)
        site = Path(tmp) / "site"
        subprocess.run([sys.executable, str(checkout / "web/build.py"), "--out", str(site)],
                       cwd=checkout, check=True)
        meta = json.loads((site / "meta.json").read_text(encoding="utf-8"))
        (site / "meta.json").write_text(json.dumps({**meta, "source_commit": source}, ensure_ascii=False),
                                        encoding="utf-8")
        assets = sorted(path.relative_to(site).as_posix() for path in site.rglob("*") if path.is_file())
        git(site, "init", "--quiet", "-b", "gh-pages")
        if prior:
            git(site, "fetch", "--quiet", "--depth=1", remote, BRANCH)
            if git(site, "rev-parse", "FETCH_HEAD") != prior:
                raise SystemExit("gh-pages 已有新提交，请复核后重试")
            previous = json.loads(git(site, "show", "FETCH_HEAD:meta.json"))
            if not previous.get("source_commit"):
                raise SystemExit("gh-pages 已用于其他内容，停止发布")
            if previous["source_commit"] == source:
                print("gh-pages 已是当前版本", prior)
                return
            git(site, "reset", "--soft", prior)
        git(site, "add", "--", *assets)
        if sorted(git(site, "ls-files").splitlines()) != assets:
            raise SystemExit("构建清单和待发布文件不一致")
        git(site, "-c", "user.name=Stronghold Pages", "-c", "user.email=pages@users.noreply.github.com",
            "commit", "--quiet", "-m", f"发布数值终端 · {source[:10]}")
        commit = git(site, "rev-parse", "HEAD")
        git(site, "push", "--no-follow-tags", remote, "HEAD:" + BRANCH)
        if git(site, "ls-remote", remote, BRANCH) != commit + "\t" + BRANCH:
            raise SystemExit("远端分支未核对通过，请检查推送记录")
        print("gh-pages", commit, "main", source)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--remote", help="完整 Git 远端地址，默认采用 origin 的推送地址")
    args = parser.parse_args()
    publish(args.remote or git(ROOT, "remote", "get-url", "--push", "origin"))
