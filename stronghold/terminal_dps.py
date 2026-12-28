"""Black-box, offline UI driver. Only a verified local release can serve assets."""

import hashlib
import json
import mimetypes
from pathlib import Path
import re
import sys
from urllib.parse import unquote, urlsplit
import zipfile

_VERSION = "流形终端 2.0.27"
_SHA = "b3fd841228bdadad85c375835d67f86f08e7243b60b2a6415b4d5aff9b7db1dd"
_BONDS = dict(
    zip(
        "炎 萨尔贡 维多利亚 谢拉格 阿戈尔 叙拉古 卡西米尔 乌萨斯 伊比利亚 莱塔尼亚 精准 迅捷 灵巧 坚守 助力 远见 奇迹 投资人 突袭 不屈 聚合 奥术".split(),
        "yan sargon victoria kjerag egir siracusa kazimierz ursus iberia lethania preci swift skillful stead deput visi mira invest raid indom doc arcane".split(),
        strict=True,
    )
)
_NEED_THREE = frozenset(
    "炎 萨尔贡 维多利亚 谢拉格 阿戈尔 叙拉古 卡西米尔 乌萨斯 伊比利亚 莱塔尼亚 投资人".split()
)
BOSSES = dict(zip("胄铳管械茧鳍", ("zhou", "chong", "guan", "xie", "jian", "qi"), strict=True))
OPERATORS = "赤刃明霄陈 圣聆初雪 空弦 艾丽妮 逻各斯 艾雅法拉 耶拉 至简 新约能天使 黑键 赫拉格 维伊 薇薇安娜 维娜·维多利亚 维什戴尔 雪猎 佩佩 鸿雪 真言 蓝毒 荒芜拉普兰德 塔露拉 奥尔佳 锏 霍尔海雅 仇白 “暴躁铁皮” 克莱门莎 贝洛内 玛恩纳 老鲤 莫菲丝 斥罪 蕾缪安 烛煌".split()


def validate(cases):
    if not isinstance(cases, list) or not 1 <= len(cases) <= 12:
        raise ValueError("一次可核对1至12个流形终端预设。")
    for c in cases:
        limits = {"skill": (1, 3), "seconds": (1, 3600), "potential": (1, 6), "players": (1, 4)}
        if (
            not isinstance(c, dict)
            or set(c) - set(limits) - {"operator", "boss", "items", "bonds", "elite"}
            or c.get("operator") not in OPERATORS
            or not isinstance(c.get("boss"), str)
            or c.get("boss") not in BOSSES
            or type(c.get("elite", True)) != bool
        ):
            raise ValueError("流形终端仅支持指定预设、常规领袖、装备和盟约，其他条件用本地引擎。")
        for k, (lo, hi) in limits.items():
            n = c.get(k, {"potential": 6, "players": 1}.get(k))
            if type(n) != int or not lo <= n <= hi:
                raise ValueError(f"请核对流形终端参数 {k}。")
        items, bonds = c.get("items", []), c.get("bonds", [])
        if (
            not isinstance(items, list)
            or len(items) > 2
            or any(
                not isinstance(i, str) or not re.fullmatch(r"[\u3400-\u9fffA-Za-z0-9· ]{1,30}", i)
                for i in items
            )
        ):
            raise ValueError("至多两件，填写游戏正式名称及基础或进阶。")
        if not isinstance(bonds, list) or len(bonds) > 6:
            raise ValueError("每项最多六个盟约。")
        seen = set()
        for b in bonds:
            if (
                not isinstance(b, dict)
                or set(b) != {"name", "members", "layers"}
                or not isinstance(b["name"], str)
                or b["name"] not in _BONDS
                or b["name"] in seen
                or type(b["members"]) != int
                or not 1 <= b["members"] <= 12
                or type(b["layers"]) != int
                or not 0 <= b["layers"] <= 999
            ):
                raise ValueError("请核对盟约、人数和层数，不能重复。")
            if b["members"] < (3 if b["name"] in _NEED_THREE else 2):
                raise ValueError("人数不足，不能强行启用盟约。未激活时请从该组移除。")
            seen.add(b["name"])
    return cases


def metric(title, seconds):
    # Do not collapse a kill-time bound into a full-window DPS.
    if re.fullmatch(f"前 {seconds}s 周期 DPS", title):
        return "周期"
    if title.startswith(f"前 {seconds}s 理论 DPS"):
        return "理论"
    if "至击杀 DPS 下界" in title:
        return "击杀下界"
    if "至击杀 DPS" in title:
        return "击杀"
    raise ValueError("未识别流形终端的结算窗口，不能比较。")


def _measure(p, c):
    checks = {}

    def control(k):
        return p.locator("#spcalc-" + k)

    def select(k, v):
        control(k).select_option(value=str(v))
        checks[k] = str(v)

    def number(k, v):
        control(k).fill(str(v))
        control(k).press("Tab")
        checks[k] = str(v)

    def label(k, name):
        options = control(k).locator("option").evaluate_all("es=>es.map(e=>[e.value,e.textContent])")
        matches = [v for v, s in options if s.replace(" ", "") == name.replace(" ", "")]
        if len(matches) != 1:
            raise ValueError("无法匹配流形终端的干员或装备，请核对名称与品阶。")
        select(k, matches[0])

    label("operator", "火陈（赤刃明霄陈）" if c["operator"] == "赤刃明霄陈" else c["operator"])
    select("operator-form", "elite" if c.get("elite", True) else "normal")
    select("potential", c.get("potential", 6))
    select("skill", c["skill"] - 1)
    select("boss", BOSSES[c["boss"]])
    select("boss-mode", "abyss")
    select("boss-player-count", c.get("players", 1))
    number("window", c["seconds"])
    for i, item in enumerate(c.get("items", []), 1):
        label(f"equipment-{i}", item)
    for b in c.get("bonds", []):
        key = "bond-" + _BONDS[b["name"]] + "Ship-"
        if not control(key + "members").count():
            p.get_by_role("button", name=b["name"], exact=True).click()
        number(key + "members", b["members"])
        number(key + "layers", b["layers"])
        control(key + "applies").check()
        checks[key + "applies"] = True
        if b["name"] == "叙拉古":
            select(key + "version", "stealth")
            control(key + "triggerWindow").check()
            checks[key + "triggerWindow"] = True

    def read():
        text = p.locator("body").inner_text().rsplit("重置\n", 1)[-1]
        m = re.match(r"([^\n]*DPS[^\n]*)\n([0-9,.]+)\n", text)
        if not m:
            raise ValueError("流形终端缺少明确的指标或读数。")
        return m[1], float(m[2].replace(",", "")), text

    p.wait_for_timeout(260)
    title, value, text = read()
    p.wait_for_timeout(120)
    if read()[:2] != (title, value):
        raise ValueError("流形终端结算尚未稳定。")
    settings = p.locator("select,input").evaluate_all(
        """es=>Object.fromEntries(es.filter(e=>e.id.startsWith('spcalc-')).map(e=>[e.id.slice(7),[e.type==='checkbox'?e.checked:e.value,e.selectedOptions?.[0]?.textContent]]))"""
    )
    if any(settings[k][0] != v for k, v in checks.items()) or not settings["skill"][1].startswith(
        "技能" + str(c["skill"])
    ):
        raise ValueError("界面回读与请求不符，结果已舍弃。")
    extra = {
        k: (desc or v) for k, (v, desc) in settings.items() if k.startswith("bond-") and k not in checks and v
    }
    return dict(
        case=c,
        metric=metric(title, c["seconds"]),
        title=title,
        dps=value,
        skill=settings["skill"][1],
        form=settings["operator-form"][1],
        module=settings["module"][1],
        conditions=extra,
        defense=settings["enemy-def"][0],
        resistance=settings["enemy-res"][0],
        notes=text.partition("增益结算\n")[2].partition("\n")[0][:240],
    )


def measure(cases):
    from playwright.sync_api import sync_playwright, Error

    archive = Path("app.zip")
    if hashlib.sha256(archive.read_bytes()).hexdigest() != _SHA:
        raise ValueError("流形终端发行包与校验版本不符。")
    rows = []
    with zipfile.ZipFile(archive) as z, sync_playwright() as pw:

        def intercept(route):
            u = urlsplit(route.request.url)
            name = "流形终端/app/" + unquote(u.path).lstrip("/")
            if (
                u.scheme == "https"
                and u.netloc == "test.invalid"
                and route.request.method == "GET"
                and name in z.NameToInfo
                and name.endswith(
                    (".png", ".html", ".css", ".js", ".json", ".webp", ".svg", ".woff2", ".jpg")
                )
            ):
                route.fulfill(
                    body=z.read(name),
                    content_type=mimetypes.guess_type(name)[0] or "application/octet-stream",
                )
            else:
                route.abort()

        browser = pw.chromium.launch(headless=True, chromium_sandbox=True, timeout=10000)
        for c in cases:
            ctx = browser.new_context(
                offline=True,
                locale="zh-CN",
                service_workers="block",
                accept_downloads=False,
                viewport={"width": 1440, "height": 900},
            )
            ctx.route("**/*", intercept)
            try:
                p = ctx.new_page()
                p.set_default_timeout(2600)
                p.goto("https://test.invalid/index.html", wait_until="domcontentloaded", timeout=9000)
                rows.append(_measure(p, c))
            except Error:
                raise ValueError("流形终端不支持该组合或界面未就绪，改用本地引擎。") from None
            finally:
                ctx.close()
        browser.close()
    same = (
        len(
            {
                (r["case"]["boss"], r["case"]["seconds"], r["case"].get("players", 1), r["metric"])
                for r in rows
            }
        )
        == 1
    )
    return dict(
        source=_VERSION,
        rows=rows,
        consistent_window=same and rows[0]["metric"] == "周期",
        scope="独立预设估算，使用界面默认条件和模组。未验证阵容合法性、站位、辅助或整队触发。仅同目标同时间周期DPS可直接对照，禁止混比击杀和理论值。",
    )


if __name__ == "__main__":
    try:
        print(json.dumps(measure(validate(json.load(sys.stdin))), ensure_ascii=False))
    except ValueError as exc:
        print(json.dumps({"error": str(exc)}))
