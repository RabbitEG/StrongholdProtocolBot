"""Read single and multiple battle horizons consistently across follow-ups."""
import re


_SEP = r"(?:[/／、，,]|和|与|及|或者?)"
_NUMBER = r"\d{1,3}(?:\.\d+)?"
_SECONDS = r"(?:战斗|现实|实际|倒计时)?秒"
_WINDOWS = re.compile(r"(?<![\d.])" + _NUMBER +
                      rf"(?:(?:{_SECONDS}{_SEP}(?:打|测|测试)?|{_SEP}){_NUMBER})+" + _SECONDS)
_ASSIGN = r"(?:为|取|设为|分别为|分别取|改为|改成|换成|调整为|按|固定在|[:：=])?"
_CUE = (r"打到|打满|打至|撑到|拖到|拖至|短局|长局|[只仅][测算看]|改测|测到|测满|时长|窗口|打|"
        r"(?<![^，,。！？?!])(?:那|这次)?(?:改到|改为|改成|换成)")
_CUE_END = rf"(?:{_CUE})(?:为|是|按|第|[:：=])?"
_HORIZON = re.compile(rf"{_CUE_END}({_NUMBER})({_SECONDS})")
_BATTLE = rf"(?:{_CUE}|战斗|作战|时间窗|时窗|模拟)"
_NON_WINDOW = re.compile(r"(?:时|后)?(?:开技|开启|部署|结束|触发|命中|恢复|释放|倒地|复活|的技能|才|不能|无法|发生|一次|一个)|时开|后开|后再")
_SPAN = re.compile(rf"{_BATTLE}{_ASSIGN}{_NUMBER}[~～至到—-]{_NUMBER}{_SECONDS}")
_SHORT = re.compile(
    r"(?:(?:其余|其他|其它|别的)(?:条件)?(?:不变|照旧)[，,]?)?(?:那|那么|这次|如果是|换作)?"
    rf"(?P<values>{_NUMBER}(?:(?:秒)?{_SEP}{_NUMBER})*)秒(?:呢|的话呢|如何|怎么样)?[？?。！!]*")


def changed_window(text):
    """A continuous range supersedes old horizons without defining a grid of endpoints."""
    return bool(re.search(r"不限时|不再分时窗|换回默认时长", text) or _SPAN.search(text))


def window_turns(turns):
    """Resolve a bare duration follow-up only after an established battle horizon."""
    if len(turns) < 2:
        return turns
    clock = None
    result = []
    for text in turns:
        q = re.sub(r"\s+", "", text)
        short = _SHORT.fullmatch(q)
        if short and clock is not None:
            values = short["values"].replace("秒", "")
            text = q = "打" + values + ("现实秒" if clock else "战斗秒")
        times, real = requested_windows(q)
        if times:
            clock = real
        elif changed_window(q) or re.search(r"冷却|技能持续|开技|暖机|部署|覆盖|间隔|延迟|有效输出", q):
            clock = None
        result.append(text)
    return result


def _named_windows(q):
    """Mark explicit observation cues so a skill event cannot become a second horizon."""
    for m in _HORIZON.finditer(q):
        before = q[max(0, m.start()-10):m.start()]
        after = q[m.end():m.end()+12]
        if re.search(r"(?:原来|原先|不要|取消|不再|别|不|可|每|"
                     r"(?:技能|开技|控制|眩晕|有效输出|覆盖|冷却|暖机|部署)(?:持续|的)?)$", before):
            continue
        if _NON_WINDOW.match(after) or re.match(r"(?:到|至|[~～—-])\d|不算|不用|不要", after):
            continue
        if 5 <= float(m[1]) <= 600:
            yield m


def _compact_windows(q):
    for m in _WINDOWS.finditer(q):
        before = q[max(0,m.start()-14):m.start()]
        after = q[m.end():m.end()+12]
        if re.search(r"冷却|控制|暖机|开技|覆盖|部署|眩晕|空窗|出手|间隔|回技|延迟|有效输出|技能持续|不打|不测|不要",before[-7:]):
            continue
        if _NON_WINDOW.match(after):
            continue
        if not (re.search(rf"(?:{_BATTLE}|固定靶|领袖|持续输出|boss){_ASSIGN}$",before,re.I)
                or re.match(r"(?:时|内|分别|时分别|时的|的)?(?:累计|累积|总伤|输出|伤害|DPS)",after,re.I)
                or re.search(r"(?:累计伤害|总伤|窗口DPS|时长)(?:分别|各自)?(?:按|为|取|改成|改为|在|看)?$",before,re.I)
                or re.search(r"战斗秒|现实秒|倒计时秒",m[0])):
            continue
        units = set(re.findall(r"(战斗|现实|实际|倒计时)秒",m[0]))
        if '战斗' in units and len(units)>1:
            continue
        values = tuple(dict.fromkeys(map(float,re.findall(_NUMBER,m[0]))))
        if len(values)>1 and all(5 <= n <= 600 for n in values):
            return values, bool(units and '战斗' not in units)
    return (), False


def _single_window(text, named):
    # Two explicit windows joined together must not collapse to the first.
    # Require an observation cue before the first value so a seed or a skill
    # duration adjacent to the window is not mistaken for another horizon.
    number = rf"(?<![\d.]){_NUMBER}(?![\d.])"
    join = r"(?:[/、,，~～至到-]|和|与|及|或)"
    pairs = number + _SECONDS + join + r"(?:打|测|测试)?" + number + _SECONDS
    for pair in re.finditer(pairs, text):
        before_pair = text[:pair.start()]
        if (re.search(_BATTLE + r"(?:为|是|设为|设成|固定为|等于|[:：=])?$", before_pair)
                and not re.search(r"(?:技能|覆盖|冷却|暖机|部署)(?:持续|的)?$", before_pair)):
            return None
    # A skill duration or an output interval is not the observation horizon.
    values = []
    for m in re.finditer(r"(?<![\d.])(\d{1,3}(?:\.\d+)?)(战斗|现实|实际|倒计时)?秒", text):
        if m.start() in named:
            values.append(named[m.start()])
            continue
        before = text[:m.start()]
        if re.search(_CUE_END + "$", before):
            # This explicit cue was rejected by _named_windows (e.g. 不打到 or 技能窗口).
            continue
        clause = re.split(r"[，,。；;！？!?]", before)[-1]
        continuous_battle = bool(re.search(r"(?<!技能)(?:持续|连续)(?:战斗|作战)$", clause))
        if not continuous_battle and re.search(r"持续|覆盖|冷却|暖机|开技|部署|眩晕|空窗|出手|开场|开始|间隔|攻速|回技|延迟|有效输出", clause[-5:]):
            continue
        if re.search(r"(?:不算|不打|不用|不是|不取|不测|不要|第|每|不足|不到|至少|超过|多于|低于|少于)$", before):
            continue
        if _NON_WINDOW.match(text[m.end():]):
            continue
        explicit_horizon = re.search(
            r"(?:(?:战斗|作战|总|总计|观察|输出)(?:的)?(?:时长|时间|时间窗|时窗|窗口)|时长|时间窗|时窗|窗口|"
            r"(?<!技能)(?<!回技)(?<!开技)(?<!覆盖)(?<!释放)时间)"
            r"(?:为|是|设为|设成|固定为|等于|改成|改为|换成|[:：=])?$", before)
        if not m[2] and not (explicit_horizon or re.search(r"(?<!可)(?:打|打满|战斗|作战|时长|时间窗|时窗|固定靶|领袖|总共|共|窗口|模拟|持续输出|boss)$", before, re.I)):
            continue
        if re.search(r"\d[/、~～至到-]$", before):
            return None
        value = float(m[1])
        if 5 <= value <= 600:
            values.append((value, m[2] in ("现实", "实际", "倒计时")))
    return values[0] if len(set(values)) == 1 else None


def requested_windows(text):
    """Return observed durations and their shared clock. Never convert mixed clocks here."""
    named = {}
    offset = 0
    for m in _named_windows(text):
        if re.search(r"(?:改成|改为|换成|调整为|改到)$", text[:m.start()]) or re.search(
                r"(?:改成|改为|换成|改到)$", text[m.start():m.start(1)]):
            named.clear()
            offset = m.start()
        named[m.start(1)-offset] = float(m[1]), m[2] in ("现实秒", "实际秒", "倒计时秒")
    text = text[offset:]
    times, real = _compact_windows(text)
    if times:
        return times, real
    if len(set(named.values())) > 1:
        clocks = {clock for _, clock in named.values()}
        if len(clocks) == 1:
            return tuple(sorted({t for t, _ in named.values()})), clocks.pop()
        return (), False
    single = _single_window(text, named)
    return ((single[0],), single[1]) if single else ((), False)
