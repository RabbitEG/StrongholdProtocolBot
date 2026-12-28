"""Bounded, text-only decisions for the server renderer and plain QQ replies."""

import re


def fork(when, left, right, after=""):
    return dict(when=when, choices=[list(left), list(right)], after=after)


def as_text(tree):
    rows = [tree["title"]]
    for node in tree["nodes"]:
        rows.append(node["when"])
        rows.extend(f"{label} → {action}" for label, action in node["choices"])
        if node.get("after"):
            rows.append(node["after"])
    return "\n".join(rows)


def from_prose(value, clean):
    """A model may organise prose, never supply markup, component metadata or evidence."""
    if not isinstance(value, list) or not 1 <= len(value) <= 4:
        return None

    def field(text, limit):
        if not isinstance(text, str):
            raise ValueError
        text = " ".join(clean(text).split())
        if not 1 <= len(text) <= limit or re.search(r"https?://|\[CQ:|[<>]", text, re.I):
            raise ValueError
        return text

    nodes = []
    try:
        for node in value:
            if (not isinstance(node, dict) or set(node) - {"when", "choices", "after"}
                    or not isinstance(node.get("after", ""), str)):
                return None
            options = node.get("choices")
            if not isinstance(options, list) or len(options) != 2:
                return None
            if any(not isinstance(c, list) or len(c) != 2 for c in options):
                return None
            left, right = [(field(c[0], 14), field(c[1], 38)) for c in options]
            if left[0] == right[0]:
                return None
            nodes.append(fork(field(node.get("when"), 26), left, right,
                              field(node["after"], 42) if node.get("after") else ""))
    except ValueError:
        return None
    return dict(id="decision-prose", kind="decision_tree", title="操作建议", nodes=nodes, spotlight=True)


def _path(dates, start):
    return "，".join(f"第{day}轮升{'一二三四五六'[level-1]}本" for level, day in enumerate(dates, start))


def _funding(plain, paid, budgets, prices):
    """Only splice two verified continuations at a currently observable cash threshold."""
    from .round_rewards import base_income
    a, b = plain["earliest"], paid["earliest"]
    changed = next((i for i, (x, y) in enumerate(zip(a, b)) if x != y), None)
    if changed is None or changed < 2 or b[changed] >= a[changed]:
        return None
    r = b[changed]
    cost = prices[changed] - (r - b[changed-1])
    need = cost + budgets[r-1]
    if not base_income(r) < need <= base_income(r) + paid["credits"].get(r, 0):
        return None
    # Do not promise a follow-up which needs another, as yet unseen payment.
    if any(prices[i] - (b[i]-b[i-1]) + budgets[b[i]-1] > base_income(b[i])
           for i in range(changed+1, len(b))):
        return None
    if any(v > base_income(t) for t, v in enumerate(budgets, 1) if t != r):
        return None
    return changed, r, need


def recruitment(groups, budgets, economy, market, pursue):
    """Make a playable flow only when measurements support its branches."""
    if not groups or not groups[0].get("earliest"):
        return None
    plain = groups[0]
    path = plain["earliest"]
    paid = groups[1] if len(groups) > 1 and groups[1].get("earliest") else None
    split = _funding(plain, paid, budgets, market.prices) if paid and economy == "普通" else None
    offer = plain.get("on_offer")
    if split and offer:
        other = paid.get("on_offer")
        if not other or any(offer[k][:split[0]] != other[k][:split[0]] for k in ("early","late")):
            offer = None
    # Never foreground a rule that clearly underperforms a verified alternative.
    for group in ([plain, paid] if split else [plain]):
        best = min(group["verified"], key=lambda x: x["loss"])
        trial = group["on_offer"] if offer and offer["farm"] else next(
            v for v in group["verified"] if v["upgrades"] == group["earliest"])
        if trial["loss"] - best["loss"] > 2 * (trial["se"] + best["se"]):
            return None
    nodes = []
    stop = split[0] if split else len(path)
    if offer and offer["farm"] and offer["early"] == path:
        early, late = offer["early"][0], offer["late"][0]
        if split and paid["on_offer"]["early"] != paid["earliest"]:
            return None
        follow = _path(path[1:stop], 3)
        if split and early <= 3 and split[1] in (4, 5):
            follow = "第3轮优先选自己能击倒的悬赏。" + follow
        nodes.append(fork(f"第{early}轮 · 商店首排有手上干员的同名牌吗？",
                          ("有同名牌", f"可先留对子，第{late}轮升二本"),
                          ("没有同名牌", f"第{early}轮升二本，不必等对子"),
                          follow))
    if split:
        i, turn, need = split
        first = "" if nodes else _path(path[:i], 2) + "。"
        nodes.append(fork(f"{first}第{turn}轮 · 看实际到账后的余额",
                          (f"至少{need}块", _path(paid["earliest"][i:], i+2)),
                          (f"不足{need}块", _path(path[i:], i+2)),
                          "只算自己已领的赏金。升本不会自动换掉当前排。"))
    if not nodes:
        return None
    if pursue and market.tier[market.ids].max() > 1:
        nodes.append(fork("碰精前 · 奖励那一阶还缺人吗？",
                          ("还缺人", "留够升本费，再买最后一张，三选一优先补缺"),
                          ("已经齐了", "不追最后一张，升本再看"),
                          ("复奏每轮首次晋升多一次三选一。" if market.duet else "")
                          + "晋升奖励比当前商店高一阶，最高六阶。"))
    nodes.append(fork("商店刷到缺少的目标怎么办？",
                      ("留款后买得起", "直接买下，优先补高阶，拿到后移出缺牌名单"),
                      ("暂时买不起", "先锁店，下轮钱够了再买"),
                      f"到{'一二三四五六'[len(path)]}本后不再升本，按余钱刷新，集齐就收手。"))
    return dict(title="看牌和余额做决定", nodes=nodes)
