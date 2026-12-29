#!/usr/bin/env python3
"""Create the public, client-only calculation bundle from the checked-in sources."""
import ast
import json
import sys
from pathlib import Path
from zipfile import ZipFile, ZIP_DEFLATED
ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).parent))
from adapter import MODULES
import pypinyin
from stronghold.assistant import CLI_TOOLS

# Modules unrelated to local calculation are never bundled. Some pure tools import
# these only inside unsupported optional paths.
EXCLUDED = {
    "__main__", "_personal_auth", "personal", "session_provider", "settings",
    "providers", "billing", "invoices", "group_memory", "tasks", "assistant",
    "local_execution", "research", "battle_engine",
    "qq", "release", "runtime_config", "repair_notify",
}

def dependency_modules(source):
    modules = {path.stem: path for path in source.glob("*.py") if not path.is_symlink()}
    todo = {value[0] for value in MODULES.values()} | {"ban_scan", "ban_codes", "ban_readings", "pool_state", "store"}
    seen = set()
    while todo:
        name = todo.pop()
        if name in seen or name in EXCLUDED or name not in modules:
            continue
        seen.add(name)
        root = ast.parse(modules[name].read_text(encoding="utf-8"))
        for node in ast.walk(root):
            if isinstance(node, ast.ImportFrom) and node.level:
                todo.update([node.module.split(".")[0]] if node.module else [a.name for a in node.names])
            elif isinstance(node, ast.Import):
                todo.update(a.name.split(".")[1] for a in node.names if a.name.startswith("stronghold."))
    return sorted(modules[name] for name in seen)

def build(output):
    output = Path(output)
    output.mkdir(parents=True, exist_ok=True)
    source = ROOT / "stronghold"
    with ZipFile(output / "engine.zip", "w", ZIP_DEFLATED) as z:
        z.writestr("stronghold/__init__.py", '"""本地计算组件。"""\n')
        for path in dependency_modules(source):
            z.write(path, f"stronghold/{path.name}")
        for path in sorted((source / "data").glob("*.json")):
            if not path.is_symlink() and path.name not in {"avatar-checksums.json", "operator-identities.json"}:
                z.write(path, f"stronghold/data/{path.name}")
        z.write(ROOT / "web/py/adapter.py", "web_adapter.py")
        package = Path(pypinyin.__file__).parent
        for path in sorted(package.rglob("*")):
            if path.is_file() and not path.is_symlink() and path.suffix in {".py", ".json", ".txt"}:
                z.write(path, "pypinyin/" + path.relative_to(package).as_posix())
        for path in sorted(package.parent.glob("pypinyin-*.dist-info/licenses/*")):
            if path.is_file():
                z.write(path, "pypinyin-licenses/" + path.name)
    catalog = []
    for tool in CLI_TOOLS:
        name = tool["name"]
        entry = dict(name=name, description=tool.get("description", ""),
                     parameters=tool.get("parameters", {"type": "object", "properties": {}}),
                     available=name in MODULES)
        if not entry["available"]:
            entry["reason"] = "需要独立战斗引擎、系统沙箱或额外服务器数据，浏览器暂不可运行"
        catalog.append(entry)
    (output / "tools.json").write_text(json.dumps(catalog, ensure_ascii=False, indent=2), encoding="utf-8")
    return catalog

if __name__ == "__main__":
    if len(sys.argv) != 2:
        raise SystemExit("python web/py/build.py <输出目录>")
    tools = build(sys.argv[1])
    print(f"Generated {sum(t['available'] for t in tools)}/{len(tools)} available tools")
