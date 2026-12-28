"""Regulation model. Game mechanics and observation windows use battle seconds."""
from math import isfinite

BOSS_FPS = 20
NORMAL_FPS = 30
COUNTDOWN = 120
DEFAULT_LP = 40
BOSS_SPEED = 1.5
DEFAULT_WINDOW = int((COUNTDOWN + DEFAULT_LP) * BOSS_SPEED)
CHECKPOINTS = (180, 210, DEFAULT_WINDOW, 270)
MAX_WINDOW = 600


def clock_for(args: dict) -> dict:
    target = args.get("target") or {}
    if not isinstance(target, dict):
        raise ValueError("目标须为对象")
    profile = target.get("kind") != "fixed"
    boss = args.get("boss_round", profile or target.get("leader_threshold") is not False)
    if type(boss) is not bool or (profile and not boss):
        raise ValueError("非领袖轮请使用 fixed 和 boss_round=false")
    speed = BOSS_SPEED if boss else 2
    supplied = [k for k in ("time_s", "real_time_s", "remaining_lp") if k in args]
    if len(supplied) > 1:
        raise ValueError("战斗秒 time_s、现实秒 real_time_s、加时生命 remaining_lp 仅填一项")
    source = supplied[0] if supplied else "default"
    value = args.get(source, DEFAULT_WINDOW if boss else 120)
    if type(value) not in (int, float) or not 0 <= value <= MAX_WINDOW or not isfinite(value):
        raise ValueError("时窗或目标生命超出范围")
    lp = None
    if source == "remaining_lp":
        if not boss or type(value) is not int:
            raise ValueError("加时目标生命仅适用于领袖轮，需为非负整数")
        lp = value
        value = (COUNTDOWN + lp) * speed
    elif source == "real_time_s":
        value *= speed
    elif boss and source == "default":
        lp = DEFAULT_LP
    if not 5 <= value <= MAX_WINDOW:
        raise ValueError(f"换算后时窗需要为 5–{MAX_WINDOW} 战斗秒")
    # Keep the main result at 240. A continuation only supplies sensitivity samples.
    checkpoints = list(CHECKPOINTS) if boss and source == "default" else []
    return dict(boss_round=boss, fps=BOSS_FPS if boss else NORMAL_FPS, speed=speed,
                battle_s=value, real_s=round(value / speed, 6), source=source,
                remaining_lp=lp, checkpoints_s=checkpoints, run_s=max([value, *checkpoints]))


def clock_label(result: dict) -> str:
    c = result.get("clock")
    if not c:
        return f"{result['window_s']:g} 秒"
    extra = f"，加时按 {c['remaining_lp']} 点生命" if c.get('remaining_lp') is not None else ""
    target = ""
    if result.get("target_kind") == "fixed":
        rank = next(iter(result.get("targets", {}).values()), {}).get("rank")
        target = {"NORMAL":"普通敌人固定靶，", "BOSS":"领袖固定靶，"}.get(rank, "")
    return (f"{target}{c['battle_s']:g} 战斗秒（约 {c['real_s']:g} 现实秒，{c['speed']:g} 倍，"
            f"每战斗秒 {c['fps']} 帧{extra}），DPS 按战斗秒计")
