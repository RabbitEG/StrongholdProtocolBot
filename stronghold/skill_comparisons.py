"""Verify skill comparisons against complete same-condition battle grids."""
from dataclasses import dataclass
import json
from math import isfinite
import re

from .battle_delivery import measurement_gap
from .battle_standings import MeasuredTables, _table


def _finite(value):
    return type(value) in (int, float) and isfinite(value) and value >= 0


@dataclass(frozen=True)
class SkillComparison:
    summary: str
    actor: str
    skills: tuple
    axes: tuple
    targets: dict
    cells: dict
    growth: dict
    tables: MeasuredTables

    def _targets_in(self, text):
        matches = []
        for key, meta in self.targets.items():
            label = meta.get('label', '')
            state = meta.get('state', '')
            terms = {label, state}
            if '盾已解除' in label or '无盾' in label:
                terms.update(('无盾', '盾已解除', '盾解除'))
            elif '持有' in label and '盾' in label:
                terms.update(('有盾', '持盾'))
            if any(t and t in text for t in terms):
                matches.append(key)
        return matches

    def conflict(self, text):
        if not isinstance(text, str):
            return ''
        cleaned = text.replace('**', '').replace(',', '')
        pattern = re.compile(r'(S[123])(?:的?伤害|的?输出)?(?:都|均|全部|各档)?比(S[123])(?:的?伤害)?'
                             r'(?:都|均)?(?:更)?(?:高|低|多|少)(?:了|约|大约)?(\d+(?:\.\d+)?)?%?', re.I)
        for part in re.split(r'[。；;\n]', cleaned):
            compact = re.sub(r'\s+', '', part)
            matched_targets = self._targets_in(compact)
            matched_levels = [float(x) for x in re.findall(r'(\d+(?:\.\d+)?)层', compact)]
            if len(matched_targets) == len(matched_levels) == 1 and matched_levels[0] in self.axes:
                for claim in re.finditer(
                    r'(S[123])(?:的)?(?:对领袖)?(?:累计)?(?:伤害|输出)(?:为|是|约|达|[:：=])*'
                    r'(\d+(?:\.\d+)?)(万|亿)?(?![\d.%层秒])', compact, re.I
                ):
                    skill = claim.group(1).upper()
                    if skill not in self.skills:
                        continue
                    digits, unit = claim.group(2), claim.group(3) or ''
                    scale = {'万': 1e4, '亿': 1e8}.get(unit, 1)
                    tolerance = scale * 10**(-len(digits.partition('.')[2])) * .5 + .001
                    expected = self.cells[(skill, matched_levels[0], matched_targets[0])]
                    if abs(float(digits)*scale - expected) > tolerance:
                        return '技能伤害数值与对应目标状态、层数的实测不一致。'
            for found in pattern.finditer(re.sub(r'\s+', '', part)):
                a, b = found.group(1).upper(), found.group(2).upper()
                if a not in self.skills or b not in self.skills or a == b:
                    continue
                direction = re.search(r'(?:高|低|多|少)', found.group())
                if not direction:
                    continue
                sign = 1 if direction.group() in ('高', '多') else -1
                targets = self._targets_in(compact)
                levels = [float(x) for x in re.findall(r'(\d+(?:\.\d+)?)层', compact)]
                scope = [(x, t) for x in self.axes for t in self.targets
                         if (not targets or t in targets) and (not levels or x in levels)]
                all_scope = bool(re.search(r'各档|每档|三档|所有|全部|均|都|两种状态|两状态', compact))
                if not scope or not all_scope and (len(targets) != 1 or len(levels) != 1):
                    continue
                values = [(self.cells[(a,x,t)], self.cells[(b,x,t)]) for x,t in scope]
                if any((left-right)*sign <= 0 for left,right in values):
                    return '技能伤害领先方向与对应层数及目标状态的实测不一致。'
                if found.group(3):
                    claimed = float(found.group(3))
                    # Require percent syntax, and only compare when its scope
                    # identifies a single cell or is explicitly universal.
                    precision = len(found.group(3).partition('.')[2])
                    tolerance = .5 * 10**(-precision) + .001
                    if '%' in found.group() and any(right == 0 or abs(abs(left/right-1)*100-claimed) > tolerance
                                                    for left,right in values):
                        return '技能相对增幅与同状态、同层数实测及基准分母不一致。'
        # Relative change between endpoints is meaningful only in the same
        # target state, and no claim is made when either baseline is zero.
        for part in re.split(r'[。；;\n]', cleaned):
            compact = re.sub(r'\s+', '', part)
            if not re.search(r'增幅|提升幅度|相对提升|相对增', compact):
                continue
            match = re.search(r'(S[123]).{0,18}?(?:比|较|超过)(S[123]).{0,8}?(更大|更高|大|高|更小|更低|小|低)', compact, re.I)
            if not match:
                continue
            a,b = match.group(1).upper(), match.group(2).upper()
            if a not in self.skills or b not in self.skills or a == b:
                continue
            levels = [float(x) for x in re.findall(r'(\d+(?:\.\d+)?)层', compact)]
            if levels and (len(levels) < 2 or (levels[0], levels[-1]) != (self.axes[0], self.axes[-1])):
                continue
            targets = self._targets_in(compact)
            targets = targets or list(self.targets)
            sign = 1 if match.group(3) in ('更大', '更高', '大', '高') else -1
            differences = [self.growth.get((a,t)) - self.growth.get((b,t))
                           for t in targets if self.growth.get((a,t)) is not None and self.growth.get((b,t)) is not None]
            if len(differences) == len(targets) and any(d*sign <= 0 for d in differences):
                return '首末层的相对增幅比较与同目标实测不一致。'
        return ''


def skill_comparison(results, question):
    if not isinstance(question, str) or not isinstance(results, (tuple, list)):
        return None
    valid = [r for r in results if isinstance(r, dict) and r.get('_partial_verified') and r.get('complete') and not r.get('warnings')]
    if len(valid) != 1:
        return None
    r = valid[0]
    try:
        matrix, sweep = r.get('matrix') or {}, r.get('sweep') or {}
        layers = matrix.get('layers') or {}
        if (matrix.get('equipment') or not r.get('rules_revision') or measurement_gap(r)
                or not r.get('targets') or r.get('metric') not in ('leader_damage','damage')
                or len(layers) != 1 and not (not layers and sweep)
                or layers and sweep):
            return None
        axis = next(iter(layers)) if layers else sweep['name']
        ids = {name:key for key,name in r.get('layer_names',{}).items()}
        axis_key = ids[axis] if layers else sweep['id']
        requested = layers[axis] if layers else sweep['points']
        if (not isinstance(requested, list) or len(requested) < 2 or len(set(requested)) != len(requested)
                or not all(_finite(x) for x in requested)):
            return None
        axes = tuple(sorted(requested))
        actor, skills, cells, baseline = None, set(), {}, None
        targets = r['targets']
        for plan in r['plans']:
            focus = plan.get('focus', [])
            roster = {u['uid']:u for u in plan['roster']}
            if len(focus) != 1 or focus[0] not in roster:
                return None
            main = roster[focus[0]]
            if type(main.get('skillIndex')) is not int or main['skillIndex'] not in (0,1,2):
                return None
            if actor is None:
                actor = main['name']
            if main['name'] != actor:
                return None
            skill = f"S{main['skillIndex']+1}"
            skills.add(skill)
            stable_roster = [{k:v for k,v in u.items() if not (u['uid']==focus[0] and k=='skillIndex')}
                             for u in sorted(plan['roster'], key=lambda u:u['uid'])]
            for point in plan['points']:
                if not point.get('complete'):
                    return None
                x = point['bonds'][axis_key]['layers'] if layers else point['x']
                if x not in axes:
                    return None
                stable = json.dumps({'roster':stable_roster,
                    'layers':{k:v for k,v in plan.get('layers',{}).items() if k!=axis_key},
                    'bonds':{k:v for k,v in point.get('bonds',{}).items() if k!=axis_key},
                    'activation':{k:v for k,v in point['bonds'].get(axis_key,{}).items() if k!='layers'},
                    'effective':plan.get('effective_output_s'), 'warmup':plan.get('warmup_s'),
                    'windows':plan.get('output_windows_s')},sort_keys=True,ensure_ascii=False)
                if baseline is None:
                    baseline = stable
                elif baseline != stable:
                    return None
                for f in point['fights']:
                    key = skill,x,f['target']
                    u = f.get('units',{}).get(focus[0],{})
                    value = u.get(r['metric'])
                    if (key in cells or f.get('warnings') or u.get('first_deploy_s') is None
                            or not _finite(value) or abs(value-f['focus'][r['metric']]) > .0011):
                        return None
                    cells[key] = value
        if len(skills)!=2 or actor not in question or len(cells)>36:
            return None
        skills = tuple(sorted(skills))
        if re.search(r"S[123](?:相对|相较于?|相比|比)" + skills[1], re.sub(r"\s+", "", question), re.I):
            skills = skills[::-1]
        # Both skills must grammatically belong to the same named actor.
        clauses = [c for c in re.split(r'[，。；;！？?]', question) if actor in c]
        alternatives = []
        for a, b in (skills, skills[::-1]):
            alternatives.append(re.escape(actor) + r'\s*(?:的|分别|使用|用|带|技能|选择|考虑|采用|是|为|\s)*'
                                + a + r'\s*(?:和|与|及|、|/|或|还是|换成|换|对比|比较|vs\.?)\s*'
                                + '(?:' + re.escape(actor) + r'\s*)?' + b + r'(?!\d)')
        if not any(re.search('|'.join(alternatives), c, re.I) for c in clauses):
            return None
        if set(cells) != {(skill,x,t) for skill in skills for x in axes for t in targets}:
            return None
        metric_name = '领袖伤害' if r['metric'] == 'leader_damage' else '全敌伤害'
        lines = [f'{actor} 两技能同条件逐目标{metric_name}，{r["window_s"]:g} 战斗秒，{len(r["seeds"])} 个种子均值。']
        growth, tables, wins = {}, [], dict.fromkeys(skills, 0)
        for target, meta in targets.items():
            label = meta.get('label',meta.get('name',target))
            rows = []
            for x in axes:
                low, high = (cells[(s,x,target)] for s in skills)
                ratio = f'{(high/low-1)*100:+.2f}%' if low else '基准为零，提升率未定义'
                if low != high:
                    wins[skills[int(high > low)]] += 1
                rows.append([f'{x:g}', f'{low:,.2f}', f'{high:,.2f}', ratio if low else '无定义'])
                lines.append(f'{label} · {axis}{x:g}层：{skills[0]} {low:,.3f}，{skills[1]} {high:,.3f}，后者相对前者 {ratio}。')
            for s in skills:
                lo, hi = cells[(s,axes[0],target)],cells[(s,axes[-1],target)]
                growth[(s,target)] = (hi/lo-1)*100 if lo else None
            growth_text = '，'.join(f'{s} {growth[(s,target)]:+.2f}%' if growth[(s,target)] is not None
                                    else f'{s} 基准为零，增幅未定义' for s in skills)
            lines.append(f'{label} · {axis}{axes[0]:g}→{axes[-1]:g}层，相对增幅 {growth_text}。')
            tables.append(_table('skill-' + str(len(tables)), f'{actor}｜{label}｜{metric_name}',
                                 [axis+'层数', *skills, skills[1]+' 相对 '+skills[0]], rows,
                                 f'{r["window_s"]:g} 战斗秒，{len(r["seeds"])} 个种子均值。'
                                 f'{axis}从 {axes[0]:g} 到 {axes[-1]:g} 层，{growth_text}。'))
        summary = '\n'.join(lines)
        ties = len(cells)//2 - sum(wins.values())
        lead = f'{actor} 在各档各状态下，' + '，'.join(f'{s} 领先 {n} 组' for s,n in wins.items()) + f'，持平 {ties} 组。'
        grids = MeasuredTables(tables, {r.get("battle_result_id")}, lead)
        return SkillComparison(summary, actor, skills, axes, targets, cells, growth, grids) if len(summary)<=10000 else None
    except (AttributeError, KeyError, TypeError, ValueError, IndexError, OverflowError, ZeroDivisionError):
        return None
