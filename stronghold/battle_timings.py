"""Actual first-skill observations from validated battle experiments."""

from dataclasses import dataclass, field
from math import isfinite
import re


_OPEN = re.compile(
    r'首开|首次[^，。；！？?]{0,12}(?:开技|开技能|开启技能|释放技能)|'
    r'第一(?:次|轮)[^，。；！？?]{0,12}(?:开技|开技能|释放技能)|'
    r'(?:第几秒|多少秒|什么时候|何时)[^，。；！？?]{0,10}(?:首次|第一次|首轮|首开)[^，。；！？?]{0,8}(?:开技|开技能|释放技能)|'
    r'(?:首次|第一次)[^，。；！？?]{0,8}(?:多少秒|第几秒|什么时候|何时)(?:开技|开技能|释放技能)'
)


def _num(value):
    return type(value) in (int, float) and isfinite(value) and value >= 0


def _wanted(question, names):
    if not _OPEN.search(question) or re.search(r"回转|技能周期|技能持续多久|首次开技后多久|第二次开技", question):
        return set()
    names = {name for name in names if isinstance(name, str) and name and name in question}
    local = set()
    for part in re.split(r'[，,。；;！？?]', question):
        if _OPEN.search(part):
            local.update(n for n in names if n in part)
    return local or names


@dataclass(frozen=True)
class OpeningFacts:
    summary: str
    # Only values unambiguous across every validated scenario are checked.
    values: dict
    first_values: dict
    mean_values: dict
    seed: object
    skill_values: dict = field(default_factory=dict)
    skill_first_values: dict = field(default_factory=dict)
    skill_mean_values: dict = field(default_factory=dict)

    def conflict(self, text):
        if not isinstance(text, str):
            return ''
        text = text.replace('**', '')
        all_names = set(self.values) | set(self.first_values) | set(self.mean_values)
        all_names.update(name for name, _ in self.skill_values)
        all_names.update(name for name, _ in self.skill_first_values)
        all_names.update(name for name, _ in self.skill_mean_values)
        for name in all_names:
            key = re.escape(name)
            others = [re.escape(other) for other in all_names if other != name and other not in name]
            other = '(?:' + '|'.join(sorted(others, key=len, reverse=True)) + ')' if others else r'(?!)'
            # Don't transfer another operator's opening time to this operator.
            between = rf'(?:(?!{other})[^，。；！？?\d])'
            skill = r'(?:\s*(?:的\s*)?[Ss]([123]))?'
            marker = r'(?:首开|首次开技|第一次开技|首次开启技能|第一次开启技能)'
            after = rf'{key}{skill}{between}{{0,12}}{marker}{between}{{0,8}}(\d+(?:\.\d+)?)\s*(?:战斗)?秒'
            before = rf'{key}{skill}{between}{{0,12}}(\d+(?:\.\d+)?)\s*(?:战斗)?秒{between}{{0,8}}{marker}'
            for match in re.finditer(after + '|' + before, text):
                clause = re.split(r'[。；！？?]', text[:match.start()])[-1] + text[match.start():match.end()]
                scope = list(re.finditer(r'首(?:个)?种子|首个样本|种子\s*\d+|均值|平均', clause))
                chosen = scope[-1].group() if scope else ''
                if re.match(r'种子\s*\d+', chosen) and not re.fullmatch(r'种子\s*' + re.escape(str(self.seed)), chosen):
                    continue
                if re.search(r'首(?:个)?种子|首个样本|种子\s*\d+', chosen):
                    values, skill_values = self.first_values, self.skill_first_values
                elif re.search(r'均值|平均', chosen):
                    values, skill_values = self.mean_values, self.skill_mean_values
                else:
                    values, skill_values = self.values, self.skill_values
                skill_number = match.group(1) or match.group(3)
                selected = (name, int(skill_number)) if skill_number else name
                selected_values = skill_values if skill_number else values
                if selected not in selected_values:
                    continue
                expected = selected_values[selected]
                if expected is None:
                    return f'{name}在该口径下未观察到开技，不能给出首次开技时刻。'
                quoted = float(match.group(2) or match.group(4))
                # Only direct seconds values, rather than rounded minute units.
                if abs(quoted-expected) > max(.011, abs(expected)*.005):
                    return f'{name}的首次开技时间与同场实测不一致，请按提供的战斗秒及种子口径重写。'
        return ''


def opening_facts(results, question, names):
    wanted = _wanted(question, names)
    if not wanted:
        return None
    for result in reversed(results or ()):
        if not result.get('_partial_verified') or not result.get('complete'):
            continue
        seeds = result.get('seeds')
        window = result.get('window_s')
        if not isinstance(seeds, list) or not seeds or not _num(window) or not window:
            continue
        samples = []
        complete = True
        for plan in result.get('plans', ()):
            roster = {u.get('name'): u.get('uid') for u in plan.get('roster', ())}
            skill_indices = {u.get('name'): u.get('skillIndex') for u in plan.get('roster', ())}
            if not wanted <= roster.keys() or not plan.get('points'):
                complete = False
                break
            for point in plan.get('points', ()):
                if not point.get('fights'):
                    complete = False
                    break
                for fight in point.get('fights', ()):
                    if fight.get('warnings'):
                        complete = False
                        break
                    measures = {}
                    for name in sorted(wanted):
                        unit = fight.get('units', {}).get(roster[name], {})
                        count, mean = unit.get('starts_seen'), unit.get('first_start_s')
                        times = unit.get('times_first_seed', {}).get('start')
                        if (type(count) is not int or not 0 <= count <= len(seeds)
                                or (count == 0 and mean is not None)
                                or (count > 0 and (not _num(mean) or mean > window))
                                or not isinstance(times, list)
                                or any(not _num(t) or t > window for t in times)
                                or times != sorted(times)
                                or bool(times) and not count
                                or not times and count == len(seeds)
                                or len(seeds) == 1 and count == 1 and abs(times[0]-mean) > .0011):
                            complete = False
                            break
                        first = times[0] if times else None
                        index = skill_indices.get(name)
                        panel = (fight.get('panels_first_seed', {}).get(roster[name], {}).get('skill') or {}).get('number')
                        skill = panel if type(index) is int and type(panel) is int and panel == index + 1 and panel in (1, 2, 3) else None
                        measures[name] = (first, mean, count, skill)
                    if not complete:
                        break
                    target = fight.get('target', '目标')
                    label = result.get('targets', {}).get(target, {}).get('label', target)
                    hits = {name: fight["units"][roster[name]].get("hits") for name in wanted}
                    samples.append((plan.get('label', '方案'), point.get('x'), label, measures, hits))
                if not complete:
                    break
            if not complete:
                break
        if not complete or not samples:
            continue
        values = {}
        first_values = {}
        mean_values = {}
        for name in wanted:
            observed = [s[3][name] for s in samples]
            if len(seeds) == 1 and all(n == 1 and first is not None for first, _, n, _ in observed):
                unique = {first for first, _, _, _ in observed}
                if len(unique) == 1:
                    values[name] = unique.pop()
            elif all(n == 0 for _, _, n, _ in observed):
                values[name] = None
            first = {a for a, _, _, _ in observed}
            if len(first) == 1:
                first_values[name] = first.pop()
            means = {b for _, b, _, _ in observed}
            if len(means) == 1:
                mean_values[name] = means.pop()
        skill_values, skill_first_values, skill_mean_values = {}, {}, {}
        for name in wanted:
            observed = [s[3][name] for s in samples]
            if any(skill is None for _, _, _, skill in observed):
                continue
            for skill in {skill for _, _, _, skill in observed}:
                selected = [(first, mean, count) for first, mean, count, s in observed if s == skill]
                if len(seeds) == 1 and all(count == 1 and first is not None for first, _, count in selected):
                    unique = {first for first, _, _ in selected}
                    if len(unique) == 1:
                        skill_values[name, skill] = unique.pop()
                elif all(count == 0 for _, _, count in selected):
                    skill_values[name, skill] = None
                first = {a for a, _, _ in selected}
                if len(first) == 1:
                    skill_first_values[name, skill] = first.pop()
                means = {b for _, b, _ in selected}
                if len(means) == 1:
                    skill_mean_values[name, skill] = means.pop()
        lines = []
        for plan, x, target, measures, hits in samples[:12]:
            fields = []
            for name, (first, mean, count, skill) in measures.items():
                seed = f'首种子首开 {first:g} 秒' if first is not None else '首种子观察窗内未开技'
                avg = f'已开技样本首开均值 {mean:g} 秒' if mean is not None else '全部样本均未开技'
                hit_note = (f'，平均命中 {hits[name]:g} 次' if _num(hits[name])
                            and re.search('命中|空打', question) else '')
                fields.append(f'{name}' + (f' S{skill}' if skill else '') + f' {seed}，{count}/{len(seeds)} 个样本开技，{avg}{hit_note}')
            point = f'、扫描点 {x}' if x is not None else ''
            lines.append(f'{plan}、{target}{point}。' + '。'.join(fields) + '。')
        tail = f'另有 {len(samples)-12} 组，请查看战斗结果明细。' if len(samples) > 12 else ''
        header = f'已核实首开，战斗秒，窗口 {window:g} 秒，首个种子 {seeds[0]}，共 {len(samples)} 组。'
        return OpeningFacts(header + '\n' + '\n'.join(lines) + ('\n' + tail if tail else ''),
                            values, first_values, mean_values, seeds[0],
                            skill_values, skill_first_values, skill_mean_values)
    return None
