"""Reviewed reducer for leader-round deadlines. Runs in the numerical sandbox."""

from collections import Counter
from itertools import groupby
from math import isfinite


def _request(args):
    skill = "slot" in args or "casts" in args
    damage = "side" in args
    if (set(args) - {"slot", "casts", "side", "success_pct", "check_lp"} or not (skill or damage)
            or (skill and (not isinstance(args.get("slot"), str) or not args["slot"].strip()
                           or type(args.get("casts")) is not int or args["casts"] < 1))
            or (damage and args["side"] not in ("focus", "team"))):
        raise ValueError("开技目标请给 slot 和正整数 casts，扣血目标请给 side 为 focus 或 team。可同时给。")
    pct = args.get("success_pct", 100)
    checks = args.get("check_lp", [])
    if type(pct) is not int or not 1 <= pct <= 100:
        raise ValueError("success_pct 需要 1 至 100 的整数，按实测种子占比判断。")
    if (not isinstance(checks, list) or len(checks) > 12
            or any(type(lp) is not int or lp < 0 for lp in checks)):
        raise ValueError("check_lp 至多列 12 个非负整数加时生命。")
    return pct, sorted(set(checks))


def _events(row, args, n, fps, window):
    def frame(t):
        if (type(t) not in (int, float) or not isfinite(t) or not 0 <= t < window
                or abs(t*fps - round(t*fps)) > 1e-6):
            raise ValueError("事件时刻不在本次领袖轮实测帧内。")
        return round(t*fps)

    frames = [0]*n
    if "slot" in args:
        unit = row["units"].get(args["slot"], {})
        samples = unit.get("skill_times_by_seed")
        if not isinstance(samples, list) or len(samples) != n:
            raise ValueError("请核对各方案的 slot，战斗需设置 record_skill_times=true 并保留全部种子。")
        for i, sample in enumerate(samples):
            starts = sample.get("start")
            if not isinstance(starts, list) or any(t is None for t in starts):
                raise ValueError("开技记录缺失。")
            ticks = [frame(t) for t in starts]
            if ticks != sorted(ticks):
                raise ValueError("开技记录顺序有误。")
            frames[i] = ticks[args["casts"]-1] if len(ticks) >= args["casts"] else None
    amount = None
    if "side" in args:
        rules = row["comparison_scope"]["rules"] or {}
        amount = rules.get("damage_goal")
        stats = row.get("goal", {}).get(args["side"], {})
        times = stats.get("first_s_by_seed")
        if (type(amount) is not int or amount < 1 or rules.get("skill_timing_only")
                or not isinstance(times, list) or len(times) != n or stats.get("trials") != n
                or stats.get("reached") != n-times.count(None)):
            raise ValueError("扣血目标需要带 damage_goal 的完整战斗和逐种子首次达标记录。")
        for i, t in enumerate(times):
            reached = frame(t) if t is not None else None
            # Both events must occur in the same seed, in either order.
            frames[i] = max(frames[i], reached) if frames[i] is not None and reached is not None else None
    return frames, amount


def summarize(inputs):
    args = inputs["parameters"]
    pct, checks = _request(args)
    countdown, fps, speed = inputs["leader_clock"]
    ticks_per_lp = int(speed*fps)
    experiments = []
    for ident, rows in groupby(inputs["battle_rows"], key=lambda r: r["id"]):
        points, scope = [], None
        for row in rows:
            clock = row["comparison_scope"].get("clock") or {}
            window, seeds = row["window_s"], row["seeds"]
            if (clock.get("boss_round") is not True or clock.get("fps") != fps or clock.get("speed") != speed
                    or clock.get("battle_s") != window or window < countdown*speed):
                raise ValueError("请实测领袖轮并覆盖完整倒计时，按要比较的最高加时生命设置 remaining_lp。")
            current = (window, seeds, row["model"])
            if scope is not None and scope != current:
                raise ValueError("同一实验的时窗、种子或战斗模型不一致。")
            scope = current
            n = len(seeds)
            needed = (pct*n + 99)//100
            cap = int(window*fps // ticks_per_lp) - countdown
            if checks and checks[-1] > cap:
                raise ValueError(f"只完整测到加时生命 {cap}，请按最高待查档重测。")
            frames, amount = _events(row, args, n, fps, window)
            # Events stamped at t resolve in [t, t+dt). A window ending
            # exactly at t has not executed that frame. Use whole ticks.
            observed = sorted(t for t in frames if t is not None and t < (countdown+cap)*ticks_per_lp)
            costs = Counter(max(0, t//ticks_per_lp+1-countdown) for t in observed)
            total, minimum, below, at = 0, None, None, None
            for life, count in sorted(costs.items()):
                total += count
                if total >= needed:
                    minimum, below, at = life, total-count if life else None, total
                    break
            meta = row["comparison_scope"].get("target") or {}
            points.append(dict(target=row["target"], target_label=meta.get("label"), plan=row["plan"],
                               x=row["x"], damage_goal=amount,
                               min_lp=minimum, reached_one_less=below, reached_at_min=at,
                               decisive_battle_s=observed[needed-1]/fps if minimum is not None else None,
                               reached_at_cap=len(observed),
                               checks=[dict(lp=lp, reached=sum(c for l, c in costs.items() if l <= lp))
                                       for lp in checks]))
        experiments.append(dict(id=ident, window_s=window, model=row["model"], n=n,
                                required=needed, max_tested_lp=cap, rows=points))
    if not experiments:
        raise ValueError("没有实测行。")
    return dict(method="overtime", goal={**args, "success_pct": pct}, experiments=experiments,
                note="按各方案原战斗轨迹截窗，两个目标需同一种子都达到。开技只看启动，不保证技能打完。"
                     "min_lp 为空表示测到上限仍未满足。达标数除以 n 是样本比例，不能保证实战。")
