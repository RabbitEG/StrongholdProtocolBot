"""Numerical tools for 卫戍协议·规程 (序列Ⅰ)."""

from __future__ import annotations

from dataclasses import dataclass, replace
from decimal import Decimal
from math import ceil, floor, fsum, inf, isfinite, sqrt
from random import Random
from statistics import fmean, mean, stdev
from urllib.parse import quote

from .battle_clock import BOSS_FPS, NORMAL_FPS
from .simulation_pool import run_simulation_batches


def _source(title: str, revision: int) -> dict:
    return {
        "title": title,
        "url": f"https://prts.wiki/w/{quote(title)}",
        "revision": revision,
        "revision_url": f"https://prts.wiki/index.php?oldid={revision}",
    }


RULESET = "卫戍协议·规程 · 序列Ⅰ"
MODE = _source("卫戍协议·规程", 458404)
EQUIPMENT = _source("卫戍协议·规程/PRTS盟约记录/装备数据库", 458387)
COVENANTS = _source("卫戍协议·规程/PRTS盟约记录/盟约报告", 457327)
TRAITS = _source("卫戍协议·规程/PRTS盟约记录/干员数据库", 456741)
CLEMENTIA = _source("克莱门莎", 451712)
SKADI = _source("浊心斯卡蒂", 450422)
AMIYA = _source("魔王", 446570)
EROSION = _source("侵蚀损伤", 455907)
DAMAGE = _source("游戏数据基础", 455974)


@dataclass(frozen=True)
class Skill:
    initial_sp: int
    cost: int
    duration_s: float | None = None
    inspiration: float = 0


# Each pair contains the Rank 4 and Rank 7 skill definitions in that order.
SKILLS = {
    "克莱门莎 S3": (Skill(27, 58), Skill(28, 45)),
    "浊心斯卡蒂 S2": (Skill(0, 66, inf, 0.30), Skill(0, 64, inf, 0.45)),
    "浊心斯卡蒂 S3": (Skill(15, 39, 20, 0.65), Skill(15, 38, 20, 0.80)),
    "魔王 S2": (Skill(5, 35, 35, 0.65), Skill(10, 35, 35, 0.80)),
}

# Additional natural SP/s and initial SP per matching operator (including wearer).
SP_EQUIPMENT = {
    "none": (0, 0),
    "tea": (0.15, 0),
    "elite_tea": (0.25, 0),
    "rations": (0, 3),
    "elite_rations": (0, 6),
}


def _schema(kind: str, description: str, **constraints) -> dict:
    return {"type": kind, "description": description, **constraints}


def _number(description: str, maximum: int, minimum: float = 0) -> dict:
    return _schema("number", description, minimum=minimum, maximum=maximum)


def _integer(description: str, maximum: int, minimum: int = 0) -> dict:
    return _schema("integer", description, minimum=minimum, maximum=maximum)


def _choice(description: str, choices) -> dict:
    return _schema("string", description, enum=list(choices))


def _tool(name: str, description: str, required: list[str], **properties) -> dict:
    return {
        "type": "function",
        "name": name,
        "description": description,
        "strict": False,
        "parameters": {
            "type": "object",
            "properties": properties,
            "required": required,
            "additionalProperties": False,
        },
    }


SUPPORT_TIERS = ("off", "normal", "elite")
_LEGACY_TRIAL_LIMIT = 3000
_TRIAL_BATCH_SIZE = 1000
DEFAULT_CLEMENTIA_TRIALS = 10_000
MAX_CLEMENTIA_TRIALS = 48_000
CALCULATOR_TOOLS = [
    _tool(
        "compare_skill_timing",
        "计算规程序列Ⅰ克莱门莎S3与红蒂S2/S3、魔王S2的技能轴和鼓舞覆盖。"
        "三种辅助分别对比。弹药持续时长是情景输入；未知时可用40秒演示并说明。",
        ["ammo_duration_s"],
        ammo_duration_s=_number("克莱门莎第一轮S3持续时间，秒。后续未指定的轮次沿用。", 300, 0.1),
        later_ammo_durations_s=_schema(
            "array",
            "按顺序指定克莱门莎第二轮和第三轮S3持续时间，秒。",
            maxItems=2,
            items=_number("本轮持续时间，秒。", 300, 0.1),
        ),
        rounds=_integer("克莱门莎开启几轮技能，默认1。", 3, 1),
        clementia_elite=_schema("boolean", "克莱门莎是否精锐，默认是。"),
        support_elite=_schema("boolean", "各辅助是否精锐，默认是。"),
        clementia_equipment=_choice("克莱门莎回技装备，默认 none。", SP_EQUIPMENT),
        support_equipment=_choice("各辅助回技装备，默认 none。", SP_EQUIPMENT),
        same_alliance_count=_integer("三个辅助情景采用的同盟约总人数，含装备者，默认1。", 24, 1),
        clementia_same_alliance_count=_integer("克莱门莎同盟约人数，含自身，默认沿用同盟约总人数。", 24, 1),
        clementia_initial_sp_bonus=_number("克莱门莎落地额外技力，装备另算，默认0。", 1000),
        support_initial_sp_bonus=_number("各辅助落地额外技力，装备另算，默认0。", 1000),
        clementia_deploy_s=_number("克莱门莎部署时间，默认0。", 300),
        support_deploy_s=_number("各辅助部署时间，默认0。", 300),
        clementia_hold_until_s=_number("克莱门莎第一轮最早手动释放的时间，默认0。", 600),
        support_hold_until_s=_number("辅助第一轮最早手动释放的时间，红蒂S2自动开启，不受影响。", 600),
        elite_sp_discount=_schema("boolean", "是否应用五精锐技力消耗减30%，默认否。"),
        support_attack=_number("各辅助对应情景的最终攻击力，填写后给出平均附加攻击力。", 100000),
        clementia_attack=_number("克莱门莎无鼓舞时的最终攻击力，填写双方攻击可计算平均面板增幅。", 100000, 1),
    ),
    _tool(
        "simulate_clementia_s3",
        "用给定面板和随机种子模拟克莱门莎S3打一名固定单格地面领袖，包含侵蚀、"
        "破甲、天赋、弹药和延迟炮击。用于对比输入明确的控变量情景；"
        "提供 battle_checkpoints_s 可按战斗时刻统计首轮累计伤害，需指定首轮开技时间。"
        "填写 battle_duration_s 可另算固定时窗内的首轮 S3 加技能外普攻，技能期结果仍单列。",
        ["base_attack", "defense"],
        base_attack=_number("克自身攻击力，未计算吞噬和乌尔比安特质。", 100000, 1),
        defense=_number("目标战斗中的初始防御力。", 100000),
        swallowed_attack=_number("吞噬最终加算攻击力，默认0。", 100000),
        elite=_schema("boolean", "克莱门莎是否精锐，默认是。"),
        aegir_layers=_integer("用于特质判定的阿戈尔层数，默认0。", 10000),
        agility_layers=_integer("填写即假设灵巧已激活且全程覆盖；省略视为未覆盖。", 10000),
        ulpi_an_tier=_choice("乌尔比安特质覆盖档位，默认 off。", SUPPORT_TIERS),
        deep_patroller_tier=_choice("深巡特质覆盖档位，默认 off。", SUPPORT_TIERS),
        buff_seconds=_number("两个部署特质距战斗开始的截止时间，默认30秒。", 300),
        attack_speed_bonus=_number("额外常驻攻速，默认0。", 10000, -1000),
        attack_percent_bonus=_number("除乌尔比安外的自身百分比加攻，默认0。", 1000),
        inspiration_attack=_number("已计算的常驻鼓舞最终加攻。", 100000),
        start_time_s=_number("技能在战斗开始后何时启动，默认0。", 300),
        boss_round=_schema("boolean", "默认领袖轮20帧，非领袖轮传false使用30帧。"),
        erosion_threshold=_number("目标侵蚀阈值，领袖默认2000。", 100000, 1),
        erosion_resistance_percent=_number("目标损伤抵抗百分比，默认0。", 100),
        elemental_resistance_percent=_number("目标元素抗性百分比，默认0。", 100),
        physical_evasion_percent=_number("目标全程固定物理闪避百分比，默认0。", 100),
        physical_reduction_percent=_number("目标全程固定物理减伤百分比，默认0。", 100),
        scope_damage_multiplier=_number("仅填已满足距离条件的精准狙击镜总乘数。基础1.3，进阶1.5，多件相乘。未覆盖填1。", 100, 1),
        upgraded_talent=_schema("boolean", "是否采用升级天赋150%倍率，默认否。"),
        max_duration_s=_integer("单次实验最长秒数，自技能启动起算，默认300。", 600, 1),
        trials=_integer(
            f"随机抽样次数，默认{DEFAULT_CLEMENTIA_TRIALS}。题目指定次数时按题设填。超过3000次采用固定批次抽样。",
            MAX_CLEMENTIA_TRIALS, 1,
        ),
        seed=_integer("随机种子，默认1。", 4294967295),
        battle_checkpoints_s=_schema(
            "array", "可选。按开战计时的取样秒数，统计指定时刻已命中的首轮 S3 伤害。",
            maxItems=150, items=_number("取样时刻，单位秒。", 600),
        ),
        battle_duration_s=_number("固定作战窗长度，单位秒。填写后计入首轮 S3 前后的普攻。", 600, 0.1),
        normal_first_hit_delay_s=_number("可选的普通攻击首击延迟，单位秒。默认按一整个当前攻击间隔。", 30),
    ),
]


def _skill_windows(
    skill: Skill,
    *,
    equipment: str,
    allies: int,
    elite_sp_discount: bool,
    bonus_sp: float,
    deploy_s: float,
    duration_s: float | tuple[float, ...],
    hold_until_s: float = 0,
    before_s: float | None = None,
    count: int | None = None,
) -> tuple[float, list[tuple[float, float]]]:
    sp_gain, sp_per_ally = SP_EQUIPMENT[equipment]
    rate = 1 + sp_gain
    cost = ceil(7 * skill.cost / 10) if elite_sp_discount else skill.cost
    ready_s = deploy_s + max(0, cost - skill.initial_sp - bonus_sp - sp_per_ally * allies) / rate
    time = max(ready_s, hold_until_s)
    windows = []
    while count is None or len(windows) < count:
        if windows and before_s is not None and time >= before_s:
            break
        duration = duration_s[len(windows)] if isinstance(duration_s, tuple) else duration_s
        end = time + duration
        windows.append((time, end))
        time = end + cost / rate
    return ready_s, windows


def _round_windows(windows: list[tuple[float, float]]) -> list[list[float | None]]:
    return [[round(start, 4), round(end, 4) if isfinite(end) else None] for start, end in windows]


def compare_skill_timing(
    *,
    ammo_duration_s: float,
    later_ammo_durations_s: list[float] | None = None,
    rounds: int = 1,
    clementia_elite: bool = True,
    support_elite: bool = True,
    clementia_equipment: str = "none",
    support_equipment: str = "none",
    same_alliance_count: int = 1,
    clementia_same_alliance_count: int | None = None,
    clementia_initial_sp_bonus: float = 0,
    support_initial_sp_bonus: float = 0,
    clementia_deploy_s: float = 0,
    support_deploy_s: float = 0,
    clementia_hold_until_s: float = 0,
    support_hold_until_s: float = 0,
    elite_sp_discount: bool = False,
    support_attack: float | None = None,
    clementia_attack: float | None = None,
) -> dict:
    """Compare separate support timelines against fixed, hypothetical ammo windows."""
    later_durations = tuple(later_ammo_durations_s or ())
    if len(later_durations) >= rounds:
        raise ValueError("Later duration count must be smaller than the number of rounds.")
    durations = (ammo_duration_s, *later_durations)
    durations += (ammo_duration_s,) * (rounds - len(durations))
    clementia_ready_s, output_windows = _skill_windows(
        SKILLS["克莱门莎 S3"][clementia_elite],
        equipment=clementia_equipment,
        allies=clementia_same_alliance_count or same_alliance_count,
        elite_sp_discount=elite_sp_discount and clementia_elite,
        bonus_sp=clementia_initial_sp_bonus,
        deploy_s=clementia_deploy_s,
        duration_s=durations,
        hold_until_s=clementia_hold_until_s,
        count=rounds,
    )
    supports = {}
    for name in ("浊心斯卡蒂 S2", "浊心斯卡蒂 S3", "魔王 S2"):
        skill = SKILLS[name][support_elite]
        ready_s, windows = _skill_windows(
            skill,
            equipment=support_equipment,
            allies=same_alliance_count,
            elite_sp_discount=elite_sp_discount and support_elite,
            bonus_sp=support_initial_sp_bonus,
            deploy_s=support_deploy_s,
            duration_s=skill.duration_s,
            hold_until_s=support_hold_until_s if isfinite(skill.duration_s) else 0,
            before_s=output_windows[-1][1],
        )
        coverage_seconds = [
            sum(max(0, min(end, buff_end) - max(start, buff_start)) for buff_start, buff_end in windows)
            for start, end in output_windows
        ]
        coverage = sum(coverage_seconds) / sum(durations)
        support = {
            "first_ready_s": round(ready_s, 4),
            "windows_s": _round_windows(windows),
            "coverage_seconds_by_round": [round(value, 4) for value in coverage_seconds],
            "coverage_fraction": round(coverage, 6),
            "active_inspiration_multiplier": skill.inspiration,
            "mean_inspiration_multiplier": round(coverage * skill.inspiration, 6),
        }
        if support_attack is not None:
            attack_gain = coverage * skill.inspiration * support_attack
            support["mean_flat_attack_gain"] = round(attack_gain, 4)
            if clementia_attack is not None:
                support["mean_attack_increase_percent"] = round(100 * attack_gain / clementia_attack, 4)
        supports[name] = support
    return {
        "ruleset": RULESET,
        "model": "固定弹药时长的技能覆盖",
        "clementia_first_ready_s": round(clementia_ready_s, 4),
        "clementia_ammo_durations_s": list(durations),
        "clementia_windows_s": _round_windows(output_windows),
        "support": supports,
        "assumptions": [
            "弹药持续时长使用输入值，克莱门莎开启技能时即有可攻击目标。",
            "双方满技力并达到设定的首轮释放时间后开技能。技能期间停止自然回技；自然回技采用连续时间。",
            "支持者有技能时克莱门莎始终在有效范围。每个辅助单独计算；null 表示永续。",
            "鼓舞取时间加权平均，只代表面板加攻，实际输出还受攻击与爆条时点影响。",
        ],
        "sources": [MODE, EQUIPMENT, COVENANTS, CLEMENTIA, SKADI, AMIYA],
    }


FPS = BOSS_FPS
AMMO = 10
EROSION_COOLDOWN_S = 8
EROSION_BURST_DAMAGE = 5000
EROSION_DEFENSE_LOSS = 120
_CLEMENTIA_DAMAGE_MULTIPLIERS = (
    {"attack_multiplier": 1.8, "shell_physical_multiplier": 2.5, "shell_elemental_multiplier": 1.8},
    {"attack_multiplier": 2, "shell_physical_multiplier": 2.7, "shell_elemental_multiplier": 2},
)
_DAMAGE_COMPONENTS = ("attack_physical", "shell_physical", "shell_elemental", "erosion_burst")


@dataclass(frozen=True)
class _Battle:
    attack_multiplier: float
    shell_physical_multiplier: float
    shell_elemental_multiplier: float
    attack_in_buff: float
    attack_out_of_buff: float
    interval_in_buff: int
    interval_out_of_buff: int
    buff_end: int
    limit: int
    base_defense: float
    erosion_threshold: float
    erosion_scale: float
    elemental_scale: float
    physical_hit_chance: float
    physical_scale: float
    scope_damage_multiplier: float
    crit_multiplier: float
    cooldown_frames: int
    fps: int = BOSS_FPS


@dataclass
class _Damage:
    attack_physical: float = 0
    shell_physical: float = 0
    shell_elemental: float = 0
    erosion_burst: float = 0

    @property
    def total(self) -> float:
        return self.attack_physical + self.shell_physical + self.shell_elemental + self.erosion_burst


@dataclass(frozen=True)
class _WindowSpec:
    origin_frame: int
    checkpoints: tuple[int, ...]
    skill_sample_indices: tuple[int, ...]
    first_hit_delay: int | None


@dataclass(frozen=True)
class _WindowDamage:
    before_s3: float
    after_s3: float
    incomplete_trials: int
    cumulative: tuple[float, ...]
    end_damage_stdev: float = 0.0


@dataclass(frozen=True)
class _Trial:
    elapsed_frames: int
    skill_end_frame: int | None
    rounds_fired: int
    bursts: int
    damage: _Damage
    completed: bool
    cumulative_samples: tuple[float, ...]
    window: _WindowDamage | None = None


@dataclass(frozen=True)
class _TrialStats:
    count: int
    completed: int
    dps: float
    dps_stdev: float
    damage: float
    frames: float
    bursts: float
    ammo: float
    cumulative: tuple[float, ...]
    components: dict[str, float]
    window: _WindowDamage | None = None


def _physical_damage(source: float, defense: float, battle: _Battle, rng: Random) -> float:
    crit_chance = 0.5 if defense < battle.base_defense else 0.25
    if rng.random() < crit_chance:
        source *= battle.crit_multiplier
    if battle.physical_hit_chance < 1 and rng.random() >= battle.physical_hit_chance:
        return 0
    return max(source * 0.05, source - defense) * battle.physical_scale


def _trial(battle: _Battle, rng: Random, checkpoint_frames: tuple[int, ...] = ()) -> _Trial:
    attack_frame = 0
    shell_frame = inf
    shell_available_frame = 0
    pending_shell_frame = inf
    shell_hits_remaining = 0
    shell_attack = 0.0
    fired = 0
    bursts = 0
    defense = battle.base_defense
    erosion = 0.0
    erosion_ready_frame = 0
    damage = _Damage()
    samples = []
    elapsed_frames = battle.limit
    completed = False
    skill_end_frame = None

    while (frame := min(attack_frame, shell_frame, pending_shell_frame)) <= battle.limit:
        # Checkpoints at the current frame include every damage event on that frame.
        while len(samples) < len(checkpoint_frames) and checkpoint_frames[len(samples)] < frame:
            samples.append(damage.total)
        buff_active = frame < battle.buff_end
        attack = battle.attack_in_buff if buff_active else battle.attack_out_of_buff
        interval = battle.interval_in_buff if buff_active else battle.interval_out_of_buff

        if frame == shell_frame:
            damage.shell_physical += _physical_damage(shell_attack * battle.shell_physical_multiplier, defense, battle, rng)
            damage.shell_elemental += (
                shell_attack * battle.shell_elemental_multiplier * battle.elemental_scale * battle.scope_damage_multiplier
            )
            shell_hits_remaining -= 1
            shell_frame = frame + battle.fps if shell_hits_remaining else inf
            if not shell_hits_remaining and fired == AMMO:
                elapsed_frames = frame
                completed = True
                break

        if frame == attack_frame:
            attack_frame = frame + interval
            hit = _physical_damage(attack * battle.attack_multiplier, defense, battle, rng)
            damage.attack_physical += hit
            if frame >= erosion_ready_frame:
                erosion += hit * battle.erosion_scale
                if erosion >= battle.erosion_threshold:
                    bursts += 1
                    defense = max(0, defense - EROSION_DEFENSE_LOSS)
                    damage.erosion_burst += EROSION_BURST_DAMAGE * battle.elemental_scale
                    erosion = 0
                    erosion_ready_frame = frame + battle.cooldown_frames
                    can_fire_frame = max(frame, shell_available_frame)
                    # The event engine retains the mark through its expiry frame.
                    if can_fire_frame - frame <= battle.fps:
                        pending_shell_frame = can_fire_frame

        if frame == pending_shell_frame:
            fired += 1
            shell_frame = frame + battle.fps // 2
            # The event engine snapshots attack when the projectile is launched.
            shell_attack = attack
            shell_available_frame = frame + 7 * battle.fps // 2
            shell_hits_remaining = 3
            pending_shell_frame = inf
            if fired == AMMO:
                skill_end_frame = frame
                attack_frame = inf

    if checkpoint_frames:
        samples.extend([damage.total] * (len(checkpoint_frames) - len(samples)))
    return _Trial(elapsed_frames, skill_end_frame, fired, bursts, damage, completed, tuple(samples))


def _support_steps(tier: str, layers: int) -> int:
    if tier == "off":
        return 0
    return layers // (10 if tier == "elite" else 20)


def _attack_interval(attack_speed: float, fps: int) -> int:
    return floor(1.2 * fps * 100 / min(600, max(20, attack_speed)) + 0.5)


def _normal_timeline(
    battle: _Battle, rng: Random, *, active_from: int, active_through: int, defense: float, spec: _WindowSpec,
) -> tuple[float, ...]:
    initial_interval = battle.interval_in_buff if active_from < battle.buff_end else battle.interval_out_of_buff
    delay = initial_interval if spec.first_hit_delay is None else spec.first_hit_delay
    frame = active_from + delay
    total = 0.0
    samples = []
    while frame <= active_through:
        while len(samples) < len(spec.checkpoints) and spec.checkpoints[len(samples)] < frame:
            samples.append(total)
        buff_active = frame < battle.buff_end
        attack = battle.attack_in_buff if buff_active else battle.attack_out_of_buff
        interval = battle.interval_in_buff if buff_active else battle.interval_out_of_buff
        # With S3 equipped, out-of-skill hits do not apply their own erosion.
        total += _physical_damage(attack, defense, battle, rng)
        frame += interval
    samples.extend([total] * (len(spec.checkpoints) - len(samples)))
    return tuple(samples)


def _trial_with_window(battle: _Battle, trial: _Trial, rng: Random, spec: _WindowSpec) -> _Trial:
    end_frame = spec.checkpoints[-1]
    before = _normal_timeline(
        battle, rng, active_from=spec.origin_frame, active_through=min(-1, end_frame), defense=battle.base_defense,
        spec=spec,
    )
    after = (0.0,) * len(spec.checkpoints)
    if trial.skill_end_frame is not None and trial.skill_end_frame <= end_frame:
        defense = max(0, battle.base_defense - EROSION_DEFENSE_LOSS * trial.bursts)
        after = _normal_timeline(
            battle, rng, active_from=trial.skill_end_frame, active_through=end_frame, defense=defense, spec=spec,
        )
    cumulative = tuple(
        prior + trial.cumulative_samples[index] + later
        for prior, index, later in zip(before, spec.skill_sample_indices, after, strict=True)
    )
    incomplete = not trial.completed and trial.elapsed_frames < end_frame
    return replace(trial, window=_WindowDamage(before[-1], after[-1], int(incomplete), cumulative))


_TrialBatch = tuple[_Battle, int, int, tuple[int, ...], _WindowSpec | None]


def _run_trial_batch(batch: _TrialBatch) -> list[_Trial]:
    battle, count, seed, checkpoint_frames, window = batch
    rng = Random(seed)
    if window is None:
        return [_trial(battle, rng, checkpoint_frames) for _ in range(count)]

    # Do not consume first-S3 random draws for ordinary hits.
    normal_rng = Random(f"clementia-normal-{seed}")
    return [_trial_with_window(battle, _trial(battle, rng, checkpoint_frames), normal_rng, window) for _ in range(count)]


def _trial_stats(trials: list[_Trial], fps: int, average=mean) -> _TrialStats:
    dps = [trial.damage.total * fps / trial.elapsed_frames for trial in trials]
    windows = [trial.window for trial in trials if trial.window is not None]
    return _TrialStats(
        count=len(trials),
        completed=sum(trial.completed for trial in trials),
        dps=average(dps),
        dps_stdev=stdev(dps) if len(dps) > 1 else 0,
        damage=average(trial.damage.total for trial in trials),
        frames=average(trial.elapsed_frames for trial in trials),
        bursts=average(trial.bursts for trial in trials),
        ammo=average(trial.rounds_fired for trial in trials),
        cumulative=tuple(average(column) for column in zip(*(trial.cumulative_samples for trial in trials))),
        components={name: average(getattr(trial.damage, name) for trial in trials) for name in _DAMAGE_COMPONENTS},
        window=_WindowDamage(
            before_s3=average(window.before_s3 for window in windows),
            after_s3=average(window.after_s3 for window in windows),
            incomplete_trials=sum(window.incomplete_trials for window in windows),
            cumulative=tuple(average(column) for column in zip(*(window.cumulative for window in windows))),
            end_damage_stdev=stdev(window.cumulative[-1] for window in windows) if len(windows) > 1 else 0.0,
        ) if windows else None,
    )


def _summarize_batch(batch: _TrialBatch) -> _TrialStats:
    return _trial_stats(_run_trial_batch(batch), batch[0].fps, average=fmean)


def _merge_trial_stats(batches: list[_TrialStats]) -> _TrialStats:
    counts = [batch.count for batch in batches]
    total = sum(counts)

    def weighted_mean(values) -> float:
        return fsum(count * value for count, value in zip(counts, values, strict=True)) / total

    dps = weighted_mean(batch.dps for batch in batches)
    # Combine variance within each batch and variation between the batch means.
    squared_deviations = fsum(
        (batch.count - 1) * batch.dps_stdev**2 + batch.count * (batch.dps - dps)**2 for batch in batches
    )
    windows = [batch.window for batch in batches if batch.window is not None]
    window_stats = None
    if windows:
        cumulative = tuple(weighted_mean(column) for column in zip(*(window.cumulative for window in windows)))
        end_damage_mean = cumulative[-1]
        window_squared_deviations = fsum(
            (count - 1) * window.end_damage_stdev**2 + count * (window.cumulative[-1] - end_damage_mean)**2
            for count, window in zip(counts, windows, strict=True)
        )
        window_stats = _WindowDamage(
            before_s3=weighted_mean(window.before_s3 for window in windows),
            after_s3=weighted_mean(window.after_s3 for window in windows),
            incomplete_trials=sum(window.incomplete_trials for window in windows),
            cumulative=cumulative,
            end_damage_stdev=sqrt(window_squared_deviations / (total - 1)),
        )
    return _TrialStats(
        count=total,
        completed=sum(batch.completed for batch in batches),
        dps=dps,
        dps_stdev=sqrt(squared_deviations / (total - 1)),
        damage=weighted_mean(batch.damage for batch in batches),
        frames=weighted_mean(batch.frames for batch in batches),
        bursts=weighted_mean(batch.bursts for batch in batches),
        ammo=weighted_mean(batch.ammo for batch in batches),
        cumulative=tuple(weighted_mean(column) for column in zip(*(batch.cumulative for batch in batches))),
        components={name: weighted_mean(batch.components[name] for batch in batches) for name in _DAMAGE_COMPONENTS},
        window=window_stats,
    )


def simulate_clementia_s3(
    *,
    base_attack: float,
    defense: float,
    swallowed_attack: float = 0,
    elite: bool = True,
    aegir_layers: int = 0,
    agility_layers: int | None = None,
    ulpi_an_tier: str = "off",
    deep_patroller_tier: str = "off",
    buff_seconds: float = 30,
    attack_speed_bonus: float = 0,
    attack_percent_bonus: float = 0,
    inspiration_attack: float = 0,
    start_time_s: float = 0,
    boss_round: bool = True,
    erosion_threshold: float = 2000,
    erosion_resistance_percent: float = 0,
    elemental_resistance_percent: float = 0,
    physical_evasion_percent: float = 0,
    physical_reduction_percent: float = 0,
    scope_damage_multiplier: float = 1,
    upgraded_talent: bool = False,
    max_duration_s: int = 300,
    trials: int = DEFAULT_CLEMENTIA_TRIALS,
    seed: int = 1,
    battle_checkpoints_s: list[float] | None = None,
    battle_duration_s: float | None = None,
    normal_first_hit_delay_s: float | None = None,
) -> dict:
    """Measure first S3 and optionally a fixed window with out-of-skill normal hits."""
    if battle_duration_s is not None and not 0.1 <= battle_duration_s <= 600:
        raise ValueError("固定作战时间需要为 0.1–600 秒")
    if normal_first_hit_delay_s is not None and (battle_duration_s is None or not 0 <= normal_first_hit_delay_s <= 30):
        raise ValueError("普通攻击首击延迟需要在固定作战窗内设置，范围为 0–30 秒")
    attack = base_attack * (1 + attack_percent_bonus / 100) + swallowed_attack + inspiration_attack
    speed = 100 + attack_speed_bonus
    if agility_layers is not None:
        speed += 10 + agility_layers
    ulpi_bonus = base_attack * _support_steps(ulpi_an_tier, aegir_layers) / 100
    patroller_bonus = _support_steps(deep_patroller_tier, aegir_layers)
    erosion_speed = 1 + _support_steps("elite" if elite else "normal", aegir_layers) / 100
    fps = BOSS_FPS if boss_round else NORMAL_FPS
    battle = _Battle(
        fps=fps,
        **_CLEMENTIA_DAMAGE_MULTIPLIERS[bool(elite)],
        attack_in_buff=attack + ulpi_bonus,
        attack_out_of_buff=attack,
        interval_in_buff=_attack_interval(speed + patroller_bonus, fps),
        interval_out_of_buff=_attack_interval(speed, fps),
        buff_end=ceil((buff_seconds - start_time_s) * fps),
        limit=max_duration_s * fps,
        base_defense=defense,
        erosion_threshold=erosion_threshold,
        erosion_scale=0.20 * (1 - erosion_resistance_percent / 100),
        elemental_scale=max(0.05, 1 - elemental_resistance_percent / 100),
        physical_hit_chance=1 - physical_evasion_percent / 100,
        physical_scale=(1 - physical_reduction_percent / 100) * scope_damage_multiplier,
        scope_damage_multiplier=scope_damage_multiplier,
        crit_multiplier=1.50 if upgraded_talent else 1.35,
        cooldown_frames=ceil(EROSION_COOLDOWN_S * fps / erosion_speed),
    )
    checkpoints = sorted(battle_checkpoints_s or [])
    start = Decimal(str(start_time_s))
    checkpoint_frames = tuple(floor((Decimal(str(second)) - start) * fps) for second in checkpoints)
    skill_sample_indices = range(len(checkpoints))
    window = None
    window_times = []
    if battle_duration_s is not None:
        window_times = sorted({second for second in checkpoints if second <= battle_duration_s} | {battle_duration_s})
        window_frames = tuple(floor((Decimal(str(second)) - start) * fps) for second in window_times)
        sampled_frames = tuple(sorted(set(checkpoint_frames) | set(window_frames)))
        positions = {frame: index for index, frame in enumerate(sampled_frames)}
        skill_sample_indices = tuple(positions[frame] for frame in checkpoint_frames)
        checkpoint_frames = sampled_frames
        window = _WindowSpec(
            origin_frame=ceil(-start * fps), checkpoints=window_frames,
            skill_sample_indices=tuple(positions[frame] for frame in window_frames),
            first_hit_delay=(None if normal_first_hit_delay_s is None else ceil(Decimal(str(normal_first_hit_delay_s)) * fps)),
        )
    large_run = trials > _LEGACY_TRIAL_LIMIT
    if large_run:
        # The partition and seed order are independent of the number of CPU workers.
        seed_stream = Random(seed)
        batches = [
            (battle, min(_TRIAL_BATCH_SIZE, trials - offset), seed_stream.getrandbits(64), checkpoint_frames, window)
            for offset in range(0, trials, _TRIAL_BATCH_SIZE)
        ]
        stats = _merge_trial_stats(run_simulation_batches(_summarize_batch, batches))
    else:
        stats = _trial_stats(_run_trial_batch((battle, trials, seed, checkpoint_frames, window)), fps)
    battle_window = {}
    if stats.window is not None:
        window_stats = stats.window
        total = window_stats.cumulative[-1]
        battle_window = {"battle_window": {
            "duration_s": battle_duration_s,
            "mean_damage": round(total, 2),
            "mean_dps": round(total / battle_duration_s, 2),
            "dps_standard_error": round(window_stats.end_damage_stdev / (battle_duration_s * sqrt(trials)), 2) if trials > 1 else None,
            "mean_normal_damage_before_s3": round(window_stats.before_s3, 2),
            "mean_first_s3_damage": round(total - window_stats.before_s3 - window_stats.after_s3, 2),
            "mean_normal_damage_after_s3": round(window_stats.after_s3, 2),
            "incomplete_trials": window_stats.incomplete_trials,
            "timeline": [
                {"battle_time_s": second, "mean_cumulative_damage": round(damage, 2)}
                for second, damage in zip(window_times, window_stats.cumulative, strict=True)
            ],
            "assumptions": [
                "固定单体从开战即在范围内，零秒部署。只启用一次 S3，包含开技前和第十发发射后技能结束的普通攻击。",
                "部署和技能结束后按重新计时模拟普攻，默认首击延迟一个当时的攻击间隔，也可显式给定该延迟。"
                "技能开始时按首轮模型立即命中，该帧不叠加技能前普攻。",
                "技能外普攻只结算物理伤害与物理天赋，沿用场上已产生的防御降低，普攻本身不产生侵蚀损伤。",
                "技能外普攻使用独立随机流，因此炮击仍在飞行期间的随机判定不与普攻共用随机数序列。",
                "首轮未结束且达到技能仿真时限时，后续伤害缺失，该试次贡献的是已知伤害下界。",
            ],
        }}
    return {
        "ruleset": RULESET,
        "model": "克莱门莎 S3 单轮固定单体离散仿真", "fps": fps,
        "inputs": {
            "base_attack": base_attack, "boss_round": boss_round,
            "defense": defense,
            "swallowed_attack": swallowed_attack,
            "elite": elite,
            "aegir_layers": aegir_layers,
            **({"agility_layers": agility_layers} if agility_layers is not None else {}),
            "ulpi_an_tier": ulpi_an_tier,
            "deep_patroller_tier": deep_patroller_tier,
            "buff_seconds": buff_seconds,
            "attack_speed_bonus": attack_speed_bonus,
            "attack_percent_bonus": attack_percent_bonus,
            "inspiration_attack": inspiration_attack,
            "start_time_s": start_time_s,
            "erosion_threshold": erosion_threshold,
            "erosion_resistance_percent": erosion_resistance_percent,
            "elemental_resistance_percent": elemental_resistance_percent,
            "physical_evasion_percent": physical_evasion_percent,
            "physical_reduction_percent": physical_reduction_percent,
            **({"scope_damage_multiplier": scope_damage_multiplier} if scope_damage_multiplier != 1 else {}),
            "upgraded_talent": upgraded_talent,
            "max_duration_s": max_duration_s,
            "trials": trials,
            "seed": seed,
            **({"battle_checkpoints_s": checkpoints} if checkpoints else {}),
            **({"battle_duration_s": battle_duration_s} if battle_duration_s is not None else {}),
            **({"normal_first_hit_delay_s": normal_first_hit_delay_s} if normal_first_hit_delay_s is not None else {}),
        },
        "seed": seed,
        "trials": trials,
        **({"sampling": {"method": "固定批次随机流", "batch_trials": _TRIAL_BATCH_SIZE}} if large_run else {}),
        "completed_trials": stats.completed,
        "max_duration_s": max_duration_s,
        "mean_dps": round(stats.dps, 2),
        "dps_standard_error": round(stats.dps_stdev / trials**0.5, 2) if trials > 1 else None,
        "mean_damage": round(stats.damage, 2),
        "mean_seconds": round(stats.frames / fps, 3),
        "mean_erosion_bursts": round(stats.bursts, 3),
        "mean_ammo_fired": round(stats.ammo, 3),
        **({"first_s3_timeline": [
            {
                "battle_time_s": second,
                "mean_cumulative_damage": round(stats.cumulative[index], 2),
            }
            for second, index in zip(checkpoints, skill_sample_indices, strict=True)
        ]} if checkpoints else {}),
        **battle_window,
        "mean_damage_by_type": {name: round(damage, 2) for name, damage in stats.components.items()},
        "assumptions": [
            "固定单格地面领袖，无限血量，始终在攻击范围和炮区。爆条、炮击与普攻按同一个目标结算。",
            f"首击在技能启动时命中，每战斗秒按{fps}帧计算。炮击首段假设发射后0.5秒命中，后两段分别在1.5、2.5秒命中；首段时点尚未实机确认。",
            "炮击沿用主引擎的发射时攻击力快照假设，其他攻击使用命中时面板。攻速变化从下一次攻击间隔起算；概率天赋与固定物理闪避独立抽样。",
            "爆条标记有效1秒，同地格炮击占用3.5秒；发射时消耗一发弹药。",
            "第十发发射后技能结束，按主引擎假设已发射炮击继续落地，尚需实机确认；首轮 S3 伤害统计截至最后一段炮击。超时仍未完成的试次按截断时长统计。",
            "不含索敌、走位、附属敌人、血量阶段、战场减伤上限及再次充能。",
            *(["累计伤害按战斗时间采样，只统计截止该时刻已经命中的首轮 S3 伤害。"] if checkpoints else []),
            *(["按已确认中点距离超过3格乘入精准狙击镜。只提高克莱门莎造成的物伤和炮击元素伤，"
               "物理实伤影响其侵蚀损伤，无来源的侵蚀爆发伤害不吃狙击镜。"] if scope_damage_multiplier != 1 else []),
        ],
        "sources": [MODE, COVENANTS, TRAITS, CLEMENTIA, EROSION, DAMAGE,
                    *([EQUIPMENT] if scope_damage_multiplier != 1 else [])],
    }


def _crossover_intervals(a_timeline: dict, b_timeline: dict) -> list[dict]:
    intervals = []
    previous_leader = None
    previous_time = None
    for second, a_damage in a_timeline.items():
        b_damage = b_timeline[second]
        if a_damage == b_damage:
            continue
        leader = "A" if a_damage > b_damage else "B"
        if previous_leader is not None and leader != previous_leader:
            intervals.append({"from_s": previous_time, "to_s": second, "new_leader": leader})
        previous_leader, previous_time = leader, second
    return intervals


def _simulate_scenario(arguments: dict) -> dict:
    return simulate_clementia_s3(**arguments)


def clementia_tradeoff_inputs() -> dict[str, dict]:
    normal, elite = SKILLS["克莱门莎 S3"]
    return {
        "A": dict(swallowed_attack=4700, erosion_threshold=2000, base_attack=840, elite=False,
                  start_time_s=normal.cost - normal.initial_sp, agility_layers=40),
        "B": dict(swallowed_attack=4700, erosion_threshold=2000, base_attack=954, elite=True,
                  start_time_s=elite.cost - elite.initial_sp),
    }


def clementia_agility_examples(
    aegir_scenarios: tuple[int, ...] = (), *, trials: int = DEFAULT_CLEMENTIA_TRIALS,
    battle_duration_s: float | None = None,
) -> dict:
    """Compare two mutually exclusive roster choices using fixed illustrative inputs."""
    seed = 42
    checkpoints_s = [0, 17, 30, 31, 45, 60, 75, 90, 105, 120]
    scan_seconds = list(range(checkpoints_s[-1] + 1))
    window_settings = {"battle_duration_s": battle_duration_s} if battle_duration_s is not None else {}
    if battle_duration_s is not None:
        if not 0.1 <= battle_duration_s <= 600:
            raise ValueError("固定作战时间需要为 0.1–600 秒")
        last_point = ceil(max(checkpoints_s[-1], battle_duration_s))
        step = ceil(last_point / 120)
        scan_seconds = sorted(set(range(0, last_point + 1, step)) | set(checkpoints_s))
    scenario_inputs = {side: dict(inputs, defense=800) for side, inputs in clementia_tradeoff_inputs().items()}
    skill_start_s = {side: inputs["start_time_s"] for side, inputs in scenario_inputs.items()}
    metrics = ("mean_damage", "mean_seconds", "mean_dps", "mean_erosion_bursts", "completed_trials")
    scenarios = [(aegir, agility) for aegir in aegir_scenarios for agility in (None, 20)]
    if not scenarios:
        scenarios = [(300, None), (700, None), (300, 39), (300, 20)]
    inputs = {}
    for aegir_layers, elite_agility_layers in scenarios:
        normal_inputs = dict(
            scenario_inputs["A"], aegir_layers=aegir_layers, trials=trials, seed=seed,
        )
        inputs[aegir_layers, None, "A"] = dict(
            normal_inputs, battle_checkpoints_s=scan_seconds, **window_settings,
        )
        inputs[aegir_layers, elite_agility_layers, "B"] = dict(
            scenario_inputs["B"], aegir_layers=aegir_layers, agility_layers=elite_agility_layers,
            trials=trials, seed=seed, battle_checkpoints_s=scan_seconds, **window_settings,
        )
        inputs[aegir_layers, elite_agility_layers, "original"] = dict(normal_inputs, agility_layers=elite_agility_layers)
    simulated = dict(zip(inputs, run_simulation_batches(_simulate_scenario, list(inputs.values())), strict=True))

    cases = []
    for aegir_layers, elite_agility_layers in scenarios:
        results = {
            "A": simulated[aegir_layers, None, "A"],
            "B": simulated[aegir_layers, elite_agility_layers, "B"],
        }
        original_normal = simulated[aegir_layers, elite_agility_layers, "original"]
        original_dps = original_normal["mean_dps"]
        forty_dps = results["A"]["mean_dps"]
        summaries = {}
        for choice, result in results.items():
            summaries[choice] = {key: result[key] for key in metrics}
            summaries[choice]["erosion_bursts_per_second"] = round(
                result["mean_erosion_bursts"] / result["mean_seconds"], 4,
            )
        timelines = {
            choice: {row["battle_time_s"]: row["mean_cumulative_damage"] for row in result["first_s3_timeline"]}
            for choice, result in results.items()
        }
        battle_window = {}
        if battle_duration_s is not None:
            windows = {choice: result["battle_window"] for choice, result in results.items()}
            window_lines = {
                choice: {row["battle_time_s"]: row["mean_cumulative_damage"] for row in window["timeline"]}
                for choice, window in windows.items()
            }
            window_crossovers = _crossover_intervals(window_lines["A"], window_lines["B"])
            if any(window["incomplete_trials"] for window in windows.values()):
                window_crossovers = None
            display_points = set(checkpoints_s) | {battle_duration_s}
            battle_window = {"battle_window": {
                **{
                    choice: {**window, "timeline": [row for row in window["timeline"] if row["battle_time_s"] in display_points]}
                    for choice, window in windows.items()
                },
                "crossover_intervals": window_crossovers,
            }}
        cases.append({
            "aegir_layers": aegir_layers,
            "elite_agility_layers": elite_agility_layers,
            **summaries,
            "relative_A_to_B_pct": {
                key: round(100 * (results["A"][key] / results["B"][key] - 1), 2)
                for key in ("mean_damage", "mean_dps")
            },
            "normal_rank_aura_gain": {
                "original_agility_layers": elite_agility_layers,
                "original_mean_dps": original_dps,
                "forty_mean_dps": forty_dps,
                "absolute_dps_gain": round(forty_dps - original_dps, 2),
                "relative_dps_gain_pct": round(100 * (forty_dps / original_dps - 1), 2),
            },
            "first_s3_cumulative_damage": {
                choice: [timeline[second] for second in checkpoints_s] for choice, timeline in timelines.items()
            },
            "crossover_intervals": _crossover_intervals(timelines["A"], timelines["B"]),
            **battle_window,
        })
    return {
        "options": {
            "A": "普通克莱门莎，激活的40层灵巧全程覆盖",
            "B": "精锐克莱门莎，按 elite_agility_layers 保留原本吃到的灵巧覆盖，null 表示未覆盖",
        },
        "assumptions": [
            "两边采用自持有养成满档的示例面板，普通攻击840、精锐攻击954，已经计入10%养成攻击加成，潜能按1。两边吞噬最终加攻4700。",
            "固定单格无限血量目标，防御800、侵蚀阈值2000，无闪避、额外减伤、元素抗性、损伤抵抗、辅助特质或装备。",
            "两边零秒部署、无额外回技时，普通31秒开 S3，精锐17秒开 S3。耗时与平均 DPS 仅从首轮开技算至末段炮击命中。",
            "累计伤害以开战秒数为横轴，统计采样时刻已命中的首轮 S3 伤害，结束后保持末值。排除开技前普攻、充能和后续技能。",
            "相对变化按 A/B−1 报百分数。交叉以相反领先方的逐秒采样时刻划定区间。",
            "同档灵巧收益固定普通克的所有参数，只对照原覆盖与达到40层后的覆盖。爆条频率为试次总爆条数除以试次总耗时。",
        ],
        "trials": trials,
        "seed": seed,
        "skill_start_s": skill_start_s,
        "damage_multipliers": {"A": dict(_CLEMENTIA_DAMAGE_MULTIPLIERS[0]), "B": dict(_CLEMENTIA_DAMAGE_MULTIPLIERS[1])},
        "checkpoints_s": checkpoints_s,
        **({
            "battle_duration_s": battle_duration_s,
            "scenario_inputs": {choice: {**inputs, **window_settings} for choice, inputs in scenario_inputs.items()},
        } if battle_duration_s is not None else {}),
        "sources": [{key: ref[key] for key in ("title", "revision_url")} for ref in (MODE, COVENANTS, TRAITS, CLEMENTIA, EROSION)],
        "cases": cases,
    }


def run_calculator(name: str, arguments: dict) -> dict:
    """Validate a tool invocation before forwarding its keyword arguments."""
    invocations = {
        "compare_skill_timing": compare_skill_timing,
        "simulate_clementia_s3": simulate_clementia_s3,
    }
    if name not in invocations:
        raise ValueError(f"Unknown calculator: {name}")
    if not isinstance(arguments, dict):
        raise ValueError("Calculator arguments must be an object.")
    schema = next(tool["parameters"] for tool in CALCULATOR_TOOLS if tool["name"] == name)
    unknown = arguments.keys() - schema["properties"].keys()
    missing = set(schema["required"]) - arguments.keys()
    if missing or unknown:
        raise ValueError(f"Missing calculator arguments: {sorted(missing)}. Unknown arguments: {sorted(unknown)}.")
    for key, value in arguments.items():
        _validate_argument(key, value, schema["properties"][key])
    return invocations[name](**arguments)


def _validate_argument(key: str, value, definition: dict) -> None:
    types = {"number": (float, int), "integer": (int,), "boolean": (bool,), "string": (str,), "array": (list,)}
    if type(value) not in types[definition["type"]]:
        raise ValueError(f"Invalid type for {key}.")
    if "enum" in definition and value not in definition["enum"]:
        raise ValueError(f"Invalid option for {key}.")
    if "minimum" in definition and not definition["minimum"] <= value <= definition["maximum"]:
        raise ValueError(f"Out of bounds for {key}.")
    if definition["type"] == "array":
        if len(value) > definition["maxItems"]:
            raise ValueError(f"Too many values for {key}.")
        for index, item in enumerate(value):
            _validate_argument(f"{key}[{index}]", item, definition["items"])
