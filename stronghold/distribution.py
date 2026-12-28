"""Compare finite, fixed inventories using actual recipients and same-fight damage."""
from collections import Counter, defaultdict
from dataclasses import dataclass
from itertools import chain
import json
from math import isfinite
from pathlib import Path
import re

from .battle_delivery import measurement_gap
from .battle_standings import MeasuredTables, _table
from .experiment_matrix import allocation_variants


def _valid(x):
    return type(x) in (float, int) and isfinite(x) and x >= 0


def _participants(question, names):
    if len(names) < 2:
        return ()
    pattern = "|".join(map(re.escape, sorted(names, key=len, reverse=True)))
    for clause in re.split(r"[。；！？?!;，,]", question):
        if not re.search(r"分配|分给|配发|分开|分散|集中|之间分|怎么分|之间选", clause):
            continue
        hits = tuple(dict.fromkeys(re.findall(pattern, clause)))
        if 2 <= len(hits) <= 4:
            return hits
    return tuple(sorted(names, key=question.find)) if len(names) == 2 and all(n in question for n in names) else ()


def _inventory(question, catalog):
    # Resolve explicit stock only. No grade is inferred from an unspecific nickname.
    choices = defaultdict(list)
    for key, item in catalog.items():
        if item.get("itemType") == "EQUIP":
            choices[item["name"], bool(item.get("isGolden"))].append(key)
    titles = sorted({n for n, _ in choices}, key=len, reverse=True)
    if not titles:
        return ()
    pattern = r"([一二两三四五六1-6])?件?(基础|普通|精锐|进阶|金色|金)(?:的)?(" + "|".join(map(re.escape, titles)) + ")"
    result = []
    for qty, grade, name in re.findall(pattern, question):
        keys = choices[name, grade not in ("普通", "基础")]
        if len(keys) != 1:
            return ()
        n = int(qty or 1) if not qty or qty.isdigit() else "零一二三四五六".index(qty.replace("两","二"))
        result.extend(keys * n)
    return tuple(sorted(result)) if 2 <= len(result) <= 6 else ()


@dataclass
class Distribution:
    owners: tuple
    items: tuple
    catalog: dict
    capacity: dict
    metric: str
    all_team: bool
    no_extras: bool
    need_scope_sample: bool
    show_all: bool = False

    @classmethod
    def parse(cls, question, names, root):
        if (not root or not re.search(r"分配|配发|分给|怎么分|集中|分开|分散", question)
                or not re.search(r"所有分法|全部分法|所有分配|分法都|全排列|集中.{0,12}(?:分开|分散|分给)|(?:分开|分散).{0,12}集中",question)
                or re.search(r"不用穷举|不必穷举|不考虑集中|不考虑分开|只比较|只算这|仅比较|转职",question)):
            return None
        owners = _participants(question, names)
        if not owners:
            return None
        path = Path(root) / "data/versions/act3autochess-v3_1_1"
        try:
            catalog = json.loads((path / "items.json").read_text())
            stock = _inventory(question, catalog)
            if not stock:
                return None
            capacities = {k: row.get("equipSlotNum", 2) for k,row in json.loads((path / "chess.json").read_text()).items()}
        except (OSError, ValueError, KeyError):
            return None
        # Do not turn changing inventories or mixed metrics into one fixed grid.
        if re.search(r"分别试|每种库存|库存改变|分别假设|不同数量|(?:(?:单人|个人).{0,5}(?:排名|比较))|"
                     r"(?:只准|只能|至多|最多|只许|只|限)(?:换手|挪动?|移动?|改动|动|调|换给)[一二两三四五六0-6]件",question):
            return None
        scope_sample = bool(re.search(r"镜.{0,9}(?:触发|次数|命中)|(?:触发|命中).{0,6}镜", question)
                            and all(catalog[k]["name"] == "精准狙击镜" for k in stock)
                            and not re.search(r"(?:普攻|真伤|开技|暴击|技能).{0,6}(?:触发数|次数|几次)", question))
        return cls(owners, stock, catalog, capacities,
                   "damage" if re.search(r"全敌|含杂兵|包括杂兵",question) else "leader_damage",
                   bool(re.search(r"(?:全队|整个队伍|整队)(?:合计|总计|的|总|对|领袖|全敌|打|首领|boss){0,4}(?:伤害|输出|dps)",question,re.I)),
                   bool(re.search(r"(?:无|没有|不带|不穿|不戴)其[他它]装备",question)), scope_sample,
                   bool(re.search(r"(?:每种|各个|每个|逐个|逐一|所有|各)(?:分配|分法|方案).{0,8}(?:伤害|总伤|数值|明细)",question)))

    @property
    def brief(self):
        names = "、".join(self.owners)
        stock = "、".join(self.display(k) for k in self.items)
        focus = "全队" if self.all_team else "这些分配对象"
        return (f"固定库存为{stock}，分配对象为{names}。用一个阵容模板，保持分配对象装备栏为空，"
                f"focus 填{focus}的 slot。matrix.allocation.slots 填分配对象的 slot，items 按件列出库存。"
                "程序枚举合法分法、比较各状态的合计伤害和两类最优值。优先解释差异，勿重抄表格。")

    def display(self, k):
        return ("进阶" if self.catalog[k].get("isGolden") else "基础") + self.catalog[k]["name"]

    def _read(self, result, plan, cache):
        if len(plan["points"]) != 1:
            return None
        roster = plan["roster"]
        people = {u["name"]:u for u in roster}
        if len(people) != len(roster) or not set(self.owners) <= people.keys():
            return None
        selection = [people[n] for n in self.owners]
        choice = tuple(tuple(sorted(u["items"])) for u in selection)
        if tuple(sorted(chain.from_iterable(choice))) != self.items:
            return None
        if self.no_extras and any(u["items"] for u in roster if u["name"] not in self.owners):
            return None
        caps = [self.capacity.get(u["chessId"],2) for u in selection]
        key = tuple((u["chessId"],tuple(u.get("bonds",()))) for u in selection)
        if key not in cache:
            cache[key] = {v for v in allocation_variants(self.owners,self.items,caps)
                          if all(not (b := self.catalog[k].get("requiresBondId")) or b in u["bonds"]
                                 for u,group in zip(selection,v) for k in group)}
        expected = cache[key]
        if choice not in expected:
            return None
        point = plan["points"][0]
        fixed = json.dumps([
            [result.get(k) for k in ("model","metric","window_s","clock","seeds","rules_revision","engine_commit",
                                     "targets","stage","rules","lock_layers")],
            [plan.get(k) for k in ("layers","placements","output_windows_s","warmup_s","effective_output_s")],
            [dict(u,items=[]) if u["name"] in self.owners else u for u in roster], point["bonds"]
        ],sort_keys=True)
        scores = {}
        for fight in point["fights"]:
            units = [fight["units"][u["uid"]] for u in selection]
            if (fight.get("warnings") or any(u.get("first_deploy_s") is None or not _valid(u.get(self.metric))
                                             for u in units)):
                return None
            if any((fight["panels_first_seed"][u["uid"]].get("skill") or {}).get("number") != u["skillIndex"]+1
                   for u in selection if type(u.get("skillIndex")) is int):
                return None
            team = fight["team"][self.metric]
            subtotal = sum(u[self.metric] for u in units)
            if not _valid(team) or subtotal > team + .001*(len(units)+1):
                return None
            score = team if self.all_team else subtotal
            scores[fight["target"]] = (round(score,3), units)
        if set(scores) != set(result["targets"]):
            return None
        return fixed, choice, expected, scores

    def evaluate(self, results, model):
        groups = defaultdict(dict)
        cache = {}
        pending = "尚未按题设库存和分配对象测齐各方案。"
        best = 0
        for r in results:
            if (r.get("model") != model or r.get("metric") != self.metric or not r.get("_partial_verified")
                    or not r.get("complete") or r.get("warnings") or measurement_gap(r)):
                continue
            for plan in r["plans"]:
                try:
                    value = self._read(r,plan,cache)
                except (KeyError, TypeError, AttributeError, ValueError, IndexError):
                    value = None
                if not value:
                    continue
                fixed, choice, expected, scores = value
                group = groups[fixed]
                group[choice] = (scores, r.get("battle_result_id"))
                if set(group) == expected:
                    return self._tables(r, group)
                if len(group) > best:
                    best = len(group)
                    pending = f"在队友、技能、其他装备、时窗和种子一致时，只测了 {best}/{len(expected)} 种分配。"
        return None, pending

    def _tables(self, result, group):
        targets = result["targets"]
        # Use stable identifiers derived from the assignment, not model plan names.
        choices = sorted(group, key=lambda v: (sum(map(bool,v)), tuple(-len(x) for x in v),v))
        identifiers = {v: str(i+1) for i,v in enumerate(choices)}
        labels = {v: ["、".join(self.display(k) for k in items) or "—" for items in v] for v in choices}
        together = [v for v in choices if sum(map(bool,v)) == 1]
        split = [v for v in choices if v not in together]
        actors = "、".join(self.owners)
        metric = "对领袖伤害" if self.metric == "leader_damage" else "全敌伤害"
        title = ("全队" if self.all_team else actors + "合计") + metric
        base = (f"{result['model']}，{result['window_s']:g} 战斗秒，按 {len(result['seeds'])} 个种子取均值。"
                "编号按实际装备栏区分，物品顺序不影响分法。")
        tables = [_table("allocation", actors + "的装备分配", ["编号", *self.owners],
                         [[identifiers[v], *labels[v]] for v in choices],base)]

        rows, margins, tally, winners = [], [], Counter(), Counter()
        for t, meta in targets.items():
            name = meta.get("label", t).removeprefix("假想敌：")
            values = {v:group[v][0][t][0] for v in choices}
            def best(options):
                if not options:
                    return None, "不可行"
                high = max(values[v] for v in options)
                tied = "、".join(identifiers[v] for v in options if values[v] == high)
                return high, f"{tied}｜{high:,.1f}"
            a, left = best(together)
            b, right = best(split)
            if None in (a,b):
                label, diff = "仅一类可行", "—"
            elif a == b:
                label, diff = "持平", "0%"
            else:
                label = "集中" if a > b else "分开"
                if min(a,b) > 0:
                    margin = (max(a,b)/min(a,b)-1)*100
                    margins.append(margin)
                    diff = f"{margin:.2f}%" if margin >= .005 else "<0.01%"
                else:
                    diff = "基准为零"
            tally[label] += 1
            winners.update(v for v in choices if values[v] == max(values.values()))
            rows.append([name,left,right,label,diff])
        note = ("前两列数据为各类最佳分法的编号和伤害。增幅以另一类最佳伤害为分母。"
                "分开指至少两人佩戴，持平保留所有并列编号。")
        tables.append(_table("distribution", title, ["领袖／状态","集中最佳","分开最佳","胜出","多出"],rows,note))
        if self.show_all:
            for start in range(0,len(choices),4):
                chunk = choices[start:start+4]
                values = [[meta.get("label", t).removeprefix("假想敌："),
                           *(f"{group[v][0][t][0]:,.1f}" for v in chunk)] for t,meta in targets.items()]
                tables.append(_table("amounts-" + str(start), title + "明细",
                                     ["领袖／状态", *("编号"+identifiers[v] for v in chunk)], values, base))
        if self.need_scope_sample:
            t = next(iter(targets))
            sample = []
            for v in choices:
                line = [identifiers[v]]
                for keys,u in zip(v,group[v][0][t][1]):
                    if not keys:
                        line.append("未佩戴")
                        continue
                    met, total = u.get("scope_eligible_hits"), u.get("scope_hits")
                    if not _valid(met) or not _valid(total) or met > total:
                        return None, "缺少持镜扣血和距离判定的有效次数。"
                    line.append(f"{met:g} / {total:g}")
                sample.append(line)
            tables.append(_table("distance", targets[t].get("label", t)+"｜持镜场均次数",
                                ["编号",*self.owners],sample,
                                "满足距离条件的次数 / 持镜实际扣血事件数。按场均值计，同时戴两件只记一次。"
                                "包括所有敌人，仅代表本次仿真。"))
        lead = "，".join(f"{k}{n}个状态" if k == "持平" else f"{k}胜出{n}个状态" if k in ("分开","集中")
                        else f"{n}个状态仅一类可行" for k,n in tally.items()) + "。"
        if len(winners) == 1:
            win = next(iter(winners))
            lead = "、".join(f"{name}带{label}" for name,label,keys in zip(self.owners,labels[win],win) if keys) + "最优。" + lead
        if margins and len(margins) == len(rows) and len(tally) == 1:
            other = "分开" if "集中" in tally else "集中"
            interval = f"{min(margins):.2f}%" + (f"至{max(margins):.2f}%" if len(set(margins)) > 1 else "")
            lead += f"比{other}佩戴的最佳方案高{interval}。"
        return DistributionTables(tables, {r[1] for r in group.values()}, lead), ""


class DistributionTables(MeasuredTables):
    def review_draft(self, text, fields):
        if not isinstance(fields.get("blocks"), list) or not isinstance(fields.get("conclusion"), str):
            return text
        # The renderer owns the quantitative verdict. Retain interpretation,
        # assumptions and any explanation of additional requested objectives.
        data = dict(fields)
        data["conclusion"] = self.lead
        if not re.search(r"集中|分开|分散|分给|胜出|领先|最优|最佳|平局|更好|全胜|占优",fields["conclusion"]):
            data["blocks"] = [*fields["blocks"], {"note":fields["conclusion"]}]
        return json.dumps(data,ensure_ascii=False)

    def conflict(self, text):
        rows = self.tables[1]["rows"]
        n = len(rows)
        wins = Counter(row[3] for row in rows)
        for m in re.finditer(r"(集中|分开|分散)(?:方案)?(?:在)?(\d+)(?:个|种)?状态(?:中)?(?:胜出|领先|占优)", text):
            if wins["分开" if m[1]=="分散" else m[1]] != int(m[2]):
                return "两类分配的胜出状态数与逐状态实测不符。"
        for m in re.finditer(r"(集中|分开|分散)(?:方案)?(?:全部|全都|始终|均|都)(?:胜出|领先|占优|更好)", text):
            if wins["分开" if m[1]=="分散" else m[1]] != n:
                return "有状态下分配优劣与结论不符。"
        return ""
