"""Verify explicit all-team assumptions in the actual simulated roster."""
import re

from .covenants import ACTIVATION_COUNTS


_TEAM = re.compile(r"全部干员|所有干员|每个干员|所有人|全体|全队|全员|全(?:部)?(?=精锐|进阶|满潜|满练|无装备|不带装备)")
_OTHER_ZERO = re.compile(r"(?:其余|其他|别的)(?:所有|全部|的|盟约|[^，。；]{0,3}){0,3}层数(?:全部|均|都|统统|一律)?(?:锁定|锁|固定|为|等于|是|保持)?(?:为|在)?[0零](?!\d)")


def _team_conditions(question):
    requested = set()
    # Restrict scope to the clause carrying the explicit all-team subject.
    for clause in re.split(r"[，,。；;！？!?\n]", question):
        matches = list(_TEAM.finditer(clause))
        for match in matches:
            prefix, body = clause[:match.start()], clause[match.end():]
            if re.search(r"(?:不要求|不需要|不用|不必|不一定|未要求|无需|不是|并非)$", prefix):
                continue
            if re.match(r"(?:均|都)?(?:不必|无需|不用|不要求|不需要|不一定)", body):
                continue
            if re.search(r"除.{0,12}外|除了|唯独|只有.{0,8}普通", clause):
                continue
            choices = (("elite", r"精锐|进阶", r"普通|未精锐|不进阶|白板"),
                       ("potential", r"满潜能?|六潜", r"一潜|低潜|[1-5]潜"),
                       ("cultivate", r"满练|练度拉满", r"低练|未满练|不满练"),
                       ("items", r"(?:无|不带|没有|不携带|均不带)(?:任何)?装备", r"有装备|带装备"))
            for field, wanted, alternative in choices:
                m = re.search(wanted, body)
                if not m:
                    continue
                if re.search(r"(?:并非|不必|无需|不用|不是|未|不|没|没有|不要求|不需要|不一定)$", body[:m.start()]):
                    continue
                tail = body[m.end():]
                if re.search(r"(?:还是|或者|或|对比|比较|与|和).{0,8}(?:" + alternative + ")", tail):
                    continue
                # A paired explicit comparison must not become a global rule.
                if re.search(r"(?:对比|比较|分别).{0,5}$", prefix):
                    continue
                requested.add(field)
    return requested


def _allowed_layers(question, result):
    names = result.get("layer_names", {})
    allowed = {key for key, name in names.items() if isinstance(name, str) and name in question}
    # Very common abbreviated covenant notation is recognized only in the
    # presence of a numeric layer/member cue, never as a bare character.
    short = {name[0]: name for name in ACTIVATION_COUNTS if name[0] in "叙维谢炎乌阿奥灵迅"}
    for key, name in names.items():
        if name not in short.values():
            continue
        ch = re.escape(name[0])
        if re.search(r"(?:\d{1,4}|[二两三四六])\s*(?:层\s*)?" + ch +
                     r"|(?<![\u3400-\u9fff])" + ch + r"\s*\d{1,4}(?:层|[、/，,]|$)", question):
            allowed.add(key)
    return allowed


def _team_revocations(clause):
    if not _TEAM.search(clause):
        return set()
    neg = r'不(?:再)?要求|不(?:再)?需要|不(?:再)?限制|不用|无需|不必|不一定|取消|放开|允许|可以|随意|任意|不限|不固定'
    fields = (("elite", r'精锐|进阶|普通|白板', r'精锐|进阶', r'普通|白板'),
              ("potential", r'潜能|满潜|[一二三四五六1-6]潜', r'满潜|六潜', r'一潜|低潜|[1-5]潜'),
              ("cultivate", r'满练|练度', r'满练', r'低练|未满练|不满练'),
              ("items", r'装备|配装', r'无装备|不带装备', r'有装备|带装备'))
    revoked = set()
    for field, pattern, wanted, alternative in fields:
        cancellation = (re.search(r'(?:' + neg + r').{0,14}(?:' + pattern + r')', clause)
                        or re.search(r'(?:' + pattern + r').{0,5}(?:已取消|取消了|不限制了|不要求了|不需要了|不限)$', clause))
        comparison = re.search(r'(?:' + wanted + r').{0,8}(?:还是|或者|或|对比|比较|与|和).{0,8}(?:' + alternative + r')', clause)
        if cancellation or comparison:
            revoked.add(field)
    return revoked


def _team_history(question, previous):
    flags, zero, lock = set(), False, False
    history = [turn for turn in (*previous, question) if isinstance(turn, str)]
    for turn in history:
        for clause in re.split(r'[，,。；;！？!?\n]', turn):
            flags.update(_team_conditions(clause))
            flags.difference_update(_team_revocations(clause))
            release = bool(re.search(r'(?:其余|其他|别的).{0,12}层数.{0,10}'
                                     r'(?:不(?:再)?限制|不限|不(?:再)?固定|取消|放开|随意|任意)', clause))
            release |= bool(re.search(r'(?:取消|放开|不(?:再)?要求).{0,12}'
                                      r'(?:其余|其他|别的).{0,8}层数', clause))
            if release:
                zero = lock = False
            elif _OTHER_ZERO.search(clause):
                zero = True
                lock = lock or bool(re.search(r'(?:其余|其他|别的)[^，。；]{0,12}层数(?:全部|均|都)?锁', clause))
    return flags, zero, lock, '。'.join(history)


def roster_gap(question, result, *, previous=()):
    """Return a precise mismatch; unspecified, conditional or alternative inputs stay free."""
    if not isinstance(question, str) or not isinstance(result, dict):
        return ""
    flags, zero, lock, history = _team_history(question, previous)
    if not flags and not zero:
        return ""
    plans = result.get("plans")
    if not isinstance(plans, list) or not plans:
        return "缺少阵容记录，无法核对题设全队条件。"
    allowed = _allowed_layers(history, result) if zero else set()
    if zero and lock:
        if result.get("lock_layers") is not True:
            return "题设要求其余层数锁定为0，但实验未锁定层数。"
    for plan in plans:
        roster = plan.get("roster")
        if not isinstance(roster, list) or not roster:
            return "缺少阵容记录，无法核对题设全队条件。"
        for unit in roster:
            name = unit.get("name", unit.get("uid", "干员"))
            if "potential" in flags and unit.get("potential") != 6:
                return f"{name}未按题设满潜计算。"
            if "cultivate" in flags and unit.get("cultivate") != 3:
                return f"{name}未按题设满练计算。"
            if "items" in flags and unit.get("items") != []:
                return f"{name}未按题设无装备计算。"
        if zero:
            for key, level in (plan.get("layers") or {}).items():
                if key not in allowed and level != 0:
                    return f"题设要求其他层数为0，但{result.get('layer_names', {}).get(key, key)}设置为{level}层。"
        points = plan.get("points")
        if not isinstance(points, list) or not points:
            return "缺少战斗场景，无法核对题设全队条件。"
        for point in points:
            if zero:
                for key, bond in (point.get("bonds") or {}).items():
                    if key not in allowed and isinstance(bond, dict) and bond.get("layers", 0) != 0:
                        return f"题设要求其他层数为0，但{result.get('layer_names', {}).get(key, key)}实测不为0。"
            if "elite" not in flags:
                continue
            fights = point.get("fights")
            if not isinstance(fights, list) or not fights:
                return "缺少战斗面板，无法核对全员精锐。"
            for fight in fights:
                panels = fight.get("panels_first_seed") or {}
                for unit in roster:
                    panel = panels.get(unit.get("uid"), {})
                    if panel.get("elite") is not True:
                        name = unit.get("name", unit.get("uid", "干员"))
                        return f"{name}未按题设精锐计算，或缺少精锐状态记录。"
    return ""
