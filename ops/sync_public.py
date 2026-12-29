"""Export a verified running release to the public mirror. Default is a local audit."""
import argparse
import fcntl
import http.client
import json
import os
from pathlib import Path
import re
import sqlite3
import subprocess
import tempfile
from zipfile import ZipFile

from dotenv import dotenv_values

ROOT = Path(__file__).resolve().parents[1]
STATE = ROOT / "private/github"
MIRROR = ROOT.with_name("StrongholdProtocolBot-public")
REMOTE = "git@github.com:RabbitEG/StrongholdProtocolBot.git"
RELEASE = ("stronghold/*.py", "stronghold/report_theme.css", "stronghold/data/*.json",
           "tools/*.py", "tools/*.mjs", ".agents/skills/**/*.md", ".agents/skills/**/*.json",
           "CHANGELOG.md", "requirements.txt")
EXTRAS = ("README.md", "AGENTS.md", "LICENSE", "THIRD_PARTY_NOTICES.md", ".gitignore", ".env.example",
          "docs/*.md", "docs/config-prompt.txt", "docs/equipment-odds.html", "docs/design/README.md",
          "docs/design/*.py", "docs/design/theme.css", "tests/*.py", "tests/*.mjs", "tests/luna_complex.json",
          "tests/model_questions.json", "tests/standard_questions.md", "ops/README.md",
          "ops/repair_watch.py", "ops/test_repair_watch.py", "ops/repair_delivery.py", "ops/test_repair_delivery.py", "ops/stronghold-repair.service",
          "ops/sync_public.py", "ops/test_sync_public.py", "ops/stronghold-public-sync.service",
          "ops/stronghold-public-sync.timer",
          "web/index.html", "web/README.md", "web/*.js", "web/*.css", "web/logo.svg", "web/terminal.svg",
          "web/*.py", "web/py/*.py", "web/py/*.js")
SECRET = re.compile(r"sk-[\w-]{42,}|gh[pousr]_[\w]{32,}|github_pat_\w{30,}|"
                    r"-----BEGIN [A-Z ]*PRIVATE KEY-----|https?://(?!test-user:test-password@127\.0\.0\.1)[^\s/]+:[^\s/]+@|"
                    r"[?&](?:token|key|api_key)=[^\s&'\"]{16,}", re.I)
SENSITIVE = re.compile(r"KEY|TOKEN|SECRET|_IDS?$|PASSWORD|PROXY", re.I)


def require(ok, reason):
    if not ok:
        raise RuntimeError(reason)


def read_files(root, patterns):
    files = {}
    for pattern in patterns:
        for path in root.glob(pattern):
            name = path.relative_to(root).as_posix()
            require(path.resolve() == path and path.is_file() and path.stat().st_size <= 2_000_000
                    and re.fullmatch(r"[A-Za-z0-9_./-]+", name) and ".git" not in path.parts,
                    f"非法文件或链接 {name}")
            files[name] = path.read_bytes()
    return files


def private_values(root):
    protected = {str(root), str(Path.home())}
    for key, value in dotenv_values(root / ".env", interpolate=False).items():
        if value and SENSITIVE.search(key):
            protected.update(x for x in re.split(r"[,\s]+", value) if len(x) >= 5)
    db = root / "data/group_memory.sqlite3"
    with sqlite3.connect(db.as_uri() + "?mode=ro", uri=True) as con:
        for row in con.execute("SELECT group_id,author_id,question,answer FROM exchanges UNION ALL "
                               "SELECT group_id,author,question,NULL FROM answer_tasks UNION ALL "
                               "SELECT NULL,author_id,text,NULL FROM answer_feedback"):
            for val, minimum in zip(row, (5, 5, 12, 25)):
                if val and len(str(val).strip()) >= minimum:
                    protected.add(str(val).strip())
    return protected


def audit(files, replacements, protected):
    paths = sorted(files)
    for name in paths:
        text = files[name].decode("utf-8")
        if name.startswith("tests/"):
            for src, dst in replacements.items():
                text = text.replace(src, dst)
            files[name] = text.encode()
        require("\0" not in text and not SECRET.search(text), f"疑似凭据或二进制文件 {name}")
        if name == ".env.example":
            from io import StringIO
            for key, val in dotenv_values(stream=StringIO(text), interpolate=False).items():
                require(not val or not SENSITIVE.search(key), "配置模板含敏感值")
    combined = b"\0".join(files.values())
    for value in protected:
        encoded = value.encode()
        if encoded in combined:
            hits = [p for p in paths if encoded in files[p]]
            raise RuntimeError(f"检测到本机私有内容 {hits[:5]}")


def collect(version):
    files = read_files(ROOT, RELEASE)
    with ZipFile(ROOT / "private/releases" / version / "source.zip") as z:
        require(set(z.namelist()) == set(files) and all(z.read(k) == v for k, v in files.items()),
                "待发布代码与已上线版本不同")
    files.update(read_files(ROOT, EXTRAS))
    rules = STATE / "rewrites.json"
    audit(files, json.loads(rules.read_text()) if rules.exists() else {}, private_values(ROOT))
    return files


def live(version):
    conn = http.client.HTTPConnection("127.0.0.1", 8080, timeout=5)
    try:
        conn.request("GET", "/healthz")
        resp = conn.getresponse()
        require(resp.status == 204 and "v" + resp.getheader("X-Bot-Version", "") == version,
                "当前运行版本和更新记录不一致")
    finally:
        conn.close()


def git(repo, *args):
    env = dict(os.environ, GIT_TERMINAL_PROMPT="0",
               GIT_SSH_COMMAND="ssh -o BatchMode=yes -o StrictHostKeyChecking=yes -o ConnectTimeout=12")
    for key in list(env):
        if key.startswith(("GIT_AUTHOR_", "GIT_COMMITTER_")):
            del env[key]
    return subprocess.run(["git", "-C", str(repo), "-c", "core.hooksPath=/dev/null", *args],
                          check=True, env=env, stdout=subprocess.PIPE, text=True, timeout=90).stdout.strip()


def save(file, data):
    tmp = file.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, indent=2) + "\n")
    tmp.replace(file)


def refs(version):
    output = git(MIRROR, "ls-remote", REMOTE, "refs/heads/main", "refs/tags/" + version)
    return {ref: sha for sha, ref in (line.split() for line in output.splitlines())}


def clean():
    require(git(MIRROR, "branch", "--show-current") == "main" and
            not git(MIRROR, "status", "--porcelain"), "公开仓库有本地改动或分支不符")
    return git(MIRROR, "rev-parse", "HEAD")


def finish(pending, record):
    tag = "refs/tags/" + record["version"]
    main = "refs/heads/main"
    require(refs(record["version"]) == {main: record["commit"], tag: record["commit"]},
            "远程分支或标签与预期不符")
    git(MIRROR, "fetch", "-q", REMOTE, main + ":refs/remotes/origin/main", tag + ":" + tag)
    require(clean() in (record["base"], record["commit"]), "公开工作区已变化")
    git(MIRROR, "merge", "--ff-only", record["commit"])
    require(clean() == record["commit"], "公开工作区核对失败")
    pending.replace(STATE / "published.json")


def sync(publish):
    current = re.search(r"^## (v\d+\.\d+\.\d+) ·", (ROOT / "CHANGELOG.md").read_text(), re.M)[1]
    state = STATE / "published.json"
    pending = STATE / "pending.json"
    if publish and pending.exists():
        record = json.loads(pending.read_text())
        if refs(record["version"]) != {"refs/heads/main": record["base"]}:
            finish(pending, record)
            print("已核实上次推送", record["version"])
            return
    last = json.loads(state.read_text()) if state.exists() else {}
    if publish and last:
        def number(v):
            return tuple(map(int, v[1:].split(".")))
        if number(current) <= number(last["version"]):
            return
    live(current)
    files = collect(current)
    base = clean()
    require(base == last.get("commit", base), "公开仓库出现额外提交，请先复核")
    with tempfile.TemporaryDirectory(prefix="stronghold-public-") as temp:
        repo = Path(temp) / "checkout"
        git(temp, "clone", "-q", "--shared", "--single-branch", "-b", "main", str(MIRROR), str(repo))
        require(git(repo, "rev-parse", "HEAD") == base, "公开仓库已变化")
        removed = set(last.get("files", [])) - files.keys()
        if removed:
            git(repo, "rm", "-q", "--", *sorted(removed))
        for name, data in files.items():
            dst = repo / name
            require(dst.resolve() == dst, "目标包含链接")
            dst.parent.mkdir(parents=True, exist_ok=True)
            dst.write_bytes(data)
        git(repo, "add", "--", *sorted(files))
        changed = set(git(repo, "diff", "--cached", "--name-only", "--no-renames").splitlines())
        require(changed <= (files.keys() | removed), "暂存范围异常")
        print(current, "审核文件", len(files), "变更", len(changed), "移除", len(removed), flush=True)
        if not publish:
            return
        require(changed and refs(current) == {"refs/heads/main": base}, "远程已更新或标签已存在")
        git(repo, "-c", "user.name=RabbitEG", "-c", "user.email=RabbitEG@users.noreply.github.com",
            "commit", "-q", "-m", f"{current} 同步卫戍协议 Bot 源码、测试、文档和更新记录")
        commit = git(repo, "rev-parse", "HEAD")
        record = dict(version=current, commit=commit, base=base, files=sorted(files))
        require(clean() == base and files == collect(current), "发布过程中内容变化")
        live(current)
        save(pending, record)
        git(repo, "push", "--atomic", "--no-follow-tags", REMOTE, "HEAD:refs/heads/main", "HEAD:refs/tags/" + current)
        finish(pending, record)
        print("GitHub 已核对", current, commit)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--publish", action="store_true")
    os.umask(0o077)
    STATE.mkdir(exist_ok=True, parents=True, mode=0o700)
    with (STATE / "sync.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        sync(parser.parse_args().publish)
