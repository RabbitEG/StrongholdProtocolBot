"""Independent local tools. No credentials, chat text, arbitrary paths or commands."""

from functools import lru_cache
import hashlib
import json
import os
from pathlib import Path
import signal
import subprocess
import sys
from threading import BoundedSemaphore

from .cancellation import check_cancelled, isolated_child
from .level_route import _integer
from .pool_state import snapshot, shop_price

ROOT = Path(__file__).resolve().parents[1] / "private/calculators"
SHOP = "project_shop_actions"
DPS = "check_terminal_dps"
_GATE = BoundedSemaphore(2)
_BINARY = "f50db7166dff3752c60b50a553a9a62e35b428323921079d22e761243a30bad1"
_DATA = "262cbc5f58a4643003de872d86050c81b6035caa33862b50d58e54c904a1f493"
_TEXT = {"type": "string"}
_NUM = {"type": "integer"}
_NAMES = {"type": "array", "items": _TEXT}


def _object(fields, required):
    return dict(type="object", properties=fields, required=required, additionalProperties=False)


def _tool(name, description, params):
    return dict(type="function", name=name, strict=False, description=description, parameters=params)


SHOP_TOOL = _tool(
    SHOP,
    "Rust 同局操作推演。给当前轮次、本数、实际余额、当前升本价、普通手牌和眼前干员，有免费刷填剩余次数 free_refreshes。"
    "每行是同一起点的独立首步。仅普通经济空场，不预知新牌，不验证连续操作或特殊策略收益。",
    _object(
        dict(
            round_no=_NUM,
            level=dict(_NUM, minimum=1, maximum=6),
            funds=_NUM,
            upgrade_price=dict(_NUM, minimum=0, maximum=13,
                               description="一至五本填实际面板价，未知时不要猜。六本填0。"),
            hand=dict(_NAMES, description="手里的初始干员正式名，重复逐张列，不含精锐、装备或召唤物。"),
            shop=dict(_NAMES, description="只列眼前普通商店的干员正式名，不含装备和晋升候选。"),
            frozen={"type": "boolean"},
            free_refreshes=_NUM,
        ),
        ["round_no", "level", "funds", "upgrade_price", "hand", "shop"],
    ),
)

_DPS_FIELDS = dict(
    operator=_TEXT,
    skill=_NUM,
    boss=dict(_TEXT, enum=list("胄铳管械茧鳍")),
    seconds=_NUM,
    elite={"type": "boolean"},
    potential=_NUM,
    players=_NUM,
    items=dict(_NAMES, maxItems=2, description="正式名加基础或进阶，例如精准狙击镜·进阶"),
    bonds=dict(
        type="array",
        maxItems=6,
        description="仅填已核实作用于本人的盟约，0层仍已激活。",
        items=_object(dict(name=_TEXT, members=_NUM, layers=_NUM), ["name", "members", "layers"]),
    ),
)
DPS_TOOL = _tool(
    DPS,
    "黑蓑流形终端 2.0.27 离线单人预设。批量验算单体技能、盟约、装备。终极普通形态，默认精锐满潜、预设模组和附加条件、1人。"
    "不核验阵容、转职、辅助、站位。每行读取实际指标，周期、理论、击杀下界不可混比。遇到不支持的预设改用本地战斗。",
    _object(
        {
            "cases": dict(
                type="array",
                minItems=1,
                maxItems=12,
                items=_object(_DPS_FIELDS, ["operator", "skill", "boss", "seconds"]),
            )
        },
        ["cases"],
    ),
)
TOOLS = {SHOP: SHOP_TOOL, DPS: DPS_TOOL}


def available(name):
    if name == DPS:
        return (ROOT / "app.zip").is_file()
    return (
        (ROOT / "simcore").is_file()
        and (ROOT / "data/season/chess.json").is_file()
        and Path("/usr/bin/bwrap").is_file()
    )


def _execute(cmd, payload, timeout):
    check_cancelled()
    with _GATE:
        check_cancelled()
        env = {k: os.environ[k] for k in ("HOME", "PLAYWRIGHT_BROWSERS_PATH", "LANG") if k in os.environ}
        with subprocess.Popen(
            cmd,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            cwd=ROOT,
            env=dict(env, PATH="/usr/bin:/bin"),
            start_new_session=True,
        ) as proc:
            with isolated_child(proc):
                try:
                    output = proc.communicate(payload.encode(), timeout=timeout)[0]
                except subprocess.TimeoutExpired:
                    try:
                        os.killpg(proc.pid, signal.SIGKILL)
                    except ProcessLookupError:
                        pass
                    proc.communicate()
                    raise ValueError("离线校验超时，改用原有工具。") from None
                if proc.returncode:
                    raise ValueError("独立计算器启动或执行失败，未取得结果。")
    return [json.loads(line) for line in output.splitlines()]


@lru_cache(maxsize=1)
def _roster(root, binary_stat, data_stat):
    if hashlib.sha256((root / "simcore").read_bytes()).hexdigest() != _BINARY:
        raise ValueError("Rust 引擎与审核版本不符。")
    h = hashlib.sha256()
    data = root / "data"
    for f in sorted(data.rglob("*.json")):
        h.update(f.relative_to(data).as_posix().encode() + b"\0")
        h.update(hashlib.sha256(f.read_bytes()).digest())
    if h.hexdigest() != _DATA:
        raise ValueError("Rust 赛季表与 r6 不符。")
    return {
        r["name"]: r
        for r in json.loads((data / "season/chess.json").read_bytes()).values()
        if not r["isGolden"] and not r["isDiy"] and not r["isHidden"]
    }


def project(round_no, level, funds, hand, shop, upgrade_price=None, frozen=False, free_refreshes=0):
    _integer(round_no, 1, 14, "轮次")
    _integer(level, 1, 6, "本数")
    _integer(funds, 0, 999, "余额")
    _integer(free_refreshes, 0, 99, "免费次数")
    cfg = snapshot()["ultimate_shop"]
    if level < 6:
        if upgrade_price is None:
            raise ValueError("缺少当前升本价 upgrade_price。请填实际面板价，价格未知可用 plan_level_route 分档计算。")
        _integer(upgrade_price, 0, cfg["upgrade_prices"][level - 1], "当前升本价")
    elif upgrade_price not in (None, 0):
        raise ValueError("六本不能再升级。")
    if (
        type(frozen) is not bool
        or not isinstance(hand, list)
        or len(hand) > 10
        or not isinstance(shop, list)
        or len(shop) > cfg["slots"][str(level)]
    ):
        raise ValueError("检查手牌数量、商店格数和冻结状态。")
    root = ROOT
    binary, data = (root / "simcore").resolve(), (root / "data").resolve()
    roster = _roster(root, binary.stat(), tuple(f.stat() for f in sorted(data.rglob("*.json"))))
    for name in hand + shop:
        if not isinstance(name, str) or name not in roster:
            raise ValueError("只支持普通商店干员正式名称。")
        if hand.count(name) >= roster[name]["upgradeNum"]:
            raise ValueError("手牌已足够晋升，请改用晋升连锁工具。")
    if any(roster[n]["tier"] > level for n in shop):
        raise ValueError("商店有高于当前本数的棋子，特殊商店不适用。")
    names = {r["chessId"]: n for n, r in roster.items()}
    names.update({r["goldenId"]: "精锐" + n for n, r in roster.items()})
    slots = [
        dict(kind="chess", id=roster[n]["chessId"], price=shop_price(cfg, n, roster[n]["tier"])) for n in shop
    ]
    cards = [dict(kind="chess", id=roster[n]["chessId"], items=[], uid=i) for i, n in enumerate(hand, 1)]
    board = dict(
        lp=18,
        funds=funds,
        strategy=None,
        board=[],
        temp=[],
        hand=cards,
        shop=dict(
            level=level,
            slots=slots,
            frozen=frozen,
            freeRefreshes=free_refreshes,
            # live_view checks the fee for the next roll, including vouchers.
            refreshPrice=0 if free_refreshes else cfg["refresh_price"],
            upgradePrice=upgrade_price,
            offer=None,
        ),
    )
    requests = [
        dict(op="open", directory="/data", clock="device"),
        dict(
            op="live_view",
            game_id="g",
            mode="mode_multi_abyss",
            seats=1,
            seat=0,
            view=dict(round=round_no, map="act3autochess_m02", self=board),
        ),
    ]
    actions = [("升本", ["levelUp"]), ("解锁" if frozen else "锁店", ["freeze"]), ("刷新", ["refresh"])]
    actions.extend((f"买{n}", ["buy", i]) for i, n in enumerate(shop))
    actions.extend((f"卖{n}", ["sell", i]) for i, n in enumerate(hand, 1))
    requests.extend(dict(op="live_project", game_id="g", seat=0, decision_id=1, action=a) for _, a in actions)
    cmd = [
        "/usr/bin/bwrap",
        "--unshare-all",
        "--die-with-parent",
        "--new-session",
        "--ro-bind",
        "/usr",
        "/usr",
        "--symlink",
        "usr/lib64",
        "/lib64",
        "--symlink",
        "usr/lib",
        "/lib",
        "--symlink",
        "usr/bin",
        "/bin",
        "--dev",
        "/dev",
        "--proc",
        "/proc",
        "--tmpfs",
        "/tmp",
        "--ro-bind",
        str(data),
        "/data",
        "--ro-bind",
        str(binary),
        "/simcore",
        "--chdir",
        "/tmp",
        "--",
        "/simcore",
        "live",
    ]
    hdr, view, *answers = _execute(cmd, "".join(json.dumps(r) + "\n" for r in requests), 35)
    if (
        hdr.get("data", {}).get("version") != snapshot()["asset_version"]
        or view.get("data", {}).get("decision_id") != 1
        or len(answers) != len(actions)
    ):
        raise ValueError("Rust 未接受该局面或版本不符，请核对手牌和商店状态。")
    rows = []
    for (label, action), answer in zip(actions, answers):
        if action not in view["data"]["legal"] or any(row["action"] == label for row in rows):
            continue
        if not answer.get("ok"):
            raise ValueError("Rust 对合法操作的预测失败，不能判定分支。")
        after = answer["data"]["expected"]["self"]
        market = after["shop"]
        rows.append(
            dict(
                action=label,
                funds=after["funds"],
                level=market["level"],
                upgrade_price=market.get("upgradePrice"),
                frozen=market.get("frozen"),
                free_refreshes=market["freeRefreshes"],
                reward=(market.get("offer") or {}).get("source"),
                hand=[names[c["id"]] for c in after["hand"] if c],
                unknown=answer["data"]["readback"],
            )
        )
    if not rows:
        raise ValueError("没有可比较的商店操作。")
    return dict(
        source="Rust v0.3.3 · r6",
        round_no=round_no,
        level=level,
        funds=funds,
        free_refreshes=free_refreshes,
        hand=hand,
        shop=shop,
        rows=rows,
        scope="普通空场、无特殊策略，仅推演独立首步。刷新和晋升后的新牌未知，不代表后续收益。",
    )


def run(name, arguments):
    if name not in TOOLS or not available(name):
        raise ValueError("未安装对应的独立计算器。")
    try:
        if name == SHOP:
            return project(**arguments)
        from .terminal_dps import validate

        cases = validate(**arguments)
        (result,) = _execute(
            [sys.executable, "-I", str(Path(__file__).with_name("terminal_dps.py").resolve())],
            json.dumps(cases, ensure_ascii=False),
            25 + len(cases) * 6,
        )
        if result.get("error"):
            raise ValueError(result["error"])
        return result
    except (OSError, KeyError, IndexError, AttributeError, json.JSONDecodeError) as exc:
        raise ValueError("独立工具数据不可用，不能作为计算证据。") from exc
