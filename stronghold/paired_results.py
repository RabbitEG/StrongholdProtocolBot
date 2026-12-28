"""Paired damage ranges for two plans with the same targets, focus and seeds."""
from dataclasses import dataclass
from math import fsum
import re

from .battle_methods import pair_summary


def _bounds(values):
    return (min(values), max(values)) if values else ()


def _span(bounds, unit):
    return ' 至 '.join(f'{n:,.2f}{unit}' for n in dict.fromkeys(bounds))


@dataclass(frozen=True)
class PairedResults:
    names: tuple
    level: int | None
    wins: tuple
    leads: tuple
    gains: tuple
    errors: tuple
    total: int
    means: tuple

    @classmethod
    def measure(cls, names, level, batch, sides, baseline):
        """The caller has already checked every fight, lineup and target."""
        seeds = batch['seeds']
        targets, metric = batch['targets'], batch['metric']
        wins, leads, gains = [[], []], [[], []], [[], []]
        pairs, groups = {}, {}
        for key, meta in targets.items():
            amounts = [fights[key]['focus'][metric] for fights in sides]
            base = baseline[key]['focus'][metric]
            for i, amount in enumerate(amounts):
                other = amounts[1-i]
                if amount > other + .0011:
                    wins[i].append(meta.get('label', meta.get('name', key)))
                    if other:
                        leads[i].append(100 * (amount/other-1))
                if base:
                    gains[i].append(100 * (amount/base-1))
            if meta.get('boss_id'):
                groups.setdefault(meta['boss_id'], []).append((base, *amounts))
            pairs[key, 'focus'] = {None: {
                i: (amounts[i], fights[key].get('seed_values') or [], None)
                for i, fights in enumerate(sides)}}
        errors, means = (), ()
        if len(seeds) > 1 and len(set(seeds)) == len(seeds) and all(
            len(row[1]) == len(seeds) for pair in pairs.values() for row in pair[None].values()
        ):
            errors = _bounds([entry['rows'][0][5] for entry in pair_summary(pairs)])
        if (len(groups) == 6 and sum(map(len,groups.values())) == len(targets)
                and not batch.get('aggregation') and not batch.get('weights')):
            means = tuple(fsum(fsum(row[i] for row in group)/len(group)
                               for group in groups.values())/len(groups) for i in range(3))
        return cls(names, level, tuple(map(tuple, wins)), tuple(map(_bounds, leads)),
                   tuple(map(_bounds, gains)), errors, len(targets), means)

    def summary(self):
        parts = []
        if self.means:
            means = '、'.join(f'{name} {v/10000:,.2f} 万' for name,v in zip(('不转', *self.names), self.means))
            parts.append(f'各领袖内所测状态等权，再对六领袖等权，{means}。')
        for i, name in enumerate(self.names):
            count = len(self.wins[i])
            line = f'{name}领先 {count}/{self.total} 个状态'
            if 0 < count <= 3:
                line += '（' + '、'.join(self.wins[i]) + '）'
            if self.leads[i]:
                line += f'，在领先状态中比{self.names[1-i]}高' + _span(self.leads[i], '%')
            if self.gains[i]:
                line += '，各状态相对不转变化' + _span(self.gains[i], '%')
            parts.append(line + '。')
        ties = self.total - sum(map(len,self.wins))
        if ties:
            parts.append(f'另有 {ties} 个状态持平。')
        parts.append('百分比以被比较方案为分母，分母为零的状态不计百分比。')
        if self.errors:
            parts.append('各状态伤害差的配对标准误为' + _span(self.errors, '点') + '。')
        return ''.join(parts)


def _consistent(numbers, bounds, scales=(1, 1)):
    return bool(bounds) and all(
        abs(float(n)*scale-v) <= scale*.5*10**(-len(n.partition('.')[2])) + .001
        for n,v,scale in zip(numbers, bounds, scales))


def range_conflict(text, comparisons):
    """Review identifiable whole ranges only. Subsets need their own measurement."""
    if not comparisons:
        return ''
    text = re.sub(r'[ \t]+|(?<=\d),(?=\d{3}(?!\d))', '', text.replace('％','%').replace('**',''))
    issues = []
    for part in re.split(r'[。；;\n]|\\n', text):
        if re.search(r'假设|若只|假如|样例|个别|仅看|只看|排除|去掉|剔除|部分状态|仅在|只在',part):
            continue
        levels = set(map(int, re.findall(r'(?<![\d.])(\d+)层', part)))
        candidates = [p for p in comparisons if p.level in levels] if levels else list(comparisons)
        if not candidates:
            continue
        if (not re.search(r'不转|基准|对照组|分别|两者相比',part)
                and all(sum(map(len,p.wins)) == p.total for p in candidates)):
            a,b = map(re.escape,candidates[0].names)
            if re.search(rf'(?:{a}[和与、]{b}|{b}[和与、]{a})(?:都|同时|共同)?领先的(?:只有|只是|仅有)',part):
                issues.append('两方案相互比较时不能同时领先。按表中各自领先的状态分别表述，避免重复结论。')
        # A claim about paired SE over all states must match one whole
        # measured stratum or the complete range across those strata.
        m = re.search(r'配对标准误(?:差)?(?:约为|约|为)?(\d+(?:\.\d+)?)(万|点)?[~～至—-](\d+(?:\.\d+)?)(万|点)',part)
        if m and all(p.errors for p in candidates) and not re.search(r'区间|单体|单人|DPS|相对不转|对不转',part,re.I):
            spans = [p.errors for p in candidates]
            spans.append(_bounds([n for span in spans for n in span]))
            scales = [10000 if u=='万' else 1 for u in (m[2] or m[4], m[4])]
            if not any(_consistent((m[1],m[3]), span, scales) for span in spans):
                issues.append('配对标准误范围与逐种子伤害差不符。请按对应档位表注引用，未明确统计范围时省略此数。')
        if len(candidates) != 1:
            continue
        p = candidates[0]
        for i,name in enumerate(p.names):
            # Require an explicit opponent or a count matching the winning subset.
            subject = re.escape(name)
            other = re.escape(p.names[1-i])
            count = len(p.wins[i])
            subset = rf'(?<!\d)(?:{p.total}个(?:领袖)?状态(?:中)?有{count}个|{count}个(?:领袖)?状态)'
            claim = (rf'(?:{subject}比(?:转)?{other}(?:高|多)|'
                     rf'{subset}(?:中|是|为|由)?(?:转)?{subject}(?:更高|领先|胜出)[（(，,]?高?)')
            m = re.search(claim+r'(?:约|约为)?(\d+(?:\.\d+)?)%?[~～至—-](\d+(?:\.\d+)?)%',part)
            if m and p.leads[i] and not _consistent(m.groups(),p.leads[i]):
                level = f'{p.level}层时，' if p.level is not None else ''
                issues.append(f'{level}{name}在领先状态中比{p.names[1-i]}高{_span(p.leads[i],"%")}，分母取{p.names[1-i]}。')
    return ' '.join(dict.fromkeys(issues))
