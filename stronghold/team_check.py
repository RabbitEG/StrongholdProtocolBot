"""Check a planned roster against a new match before buying any of its members."""
from .ban_codes import CORE
from .lineup_search import _counts, _solve
from .match_pool import match_pool
from .pool_state import shop_price
from .reinforcements import REINFORCEMENTS


class MatchCheck:
    def __init__(self, code, level):
        pool = match_pool(None, code, None, level, None)
        self.code, self.level = pool.code, level
        self.bonds = {r["name"]: frozenset(r["covenants"]) for r in pool.rows}
        self.prices = {r["name"]: shop_price(pool.data["ultimate_shop"], r["name"], r["tier"]) for r in pool.rows}
        self.reason = {r["name"]: pool.blocked(r) for r in pool.rows}
        for name, profile in REINFORCEMENTS.items():
            self.bonds[name] = frozenset([profile["covenant"]])
            self.reason[name] = "自选外援，另核配置"

    def blocked(self, names):
        return {n: self.reason[n] for n in names if self.reason[n]}

    def inspect(self, names):
        blocked = self.blocked(names)
        keep = tuple(n for n in names if n not in blocked)
        # All ten Regulation I cores have BOARD thresholds [3, 6]. Only
        # replace unavailable names, so preserved tiers cannot drop further.
        original = _counts(names, CORE, self.bonds)
        remaining = _counts(keep, CORE, self.bonds)
        tiers = {k: 6 if n >= 6 else 3 for k,n in original.items() if n >= 3}
        lost = {k:n for k,n in tiers.items() if remaining[k] < n}
        result = dict(blocked=blocked, keep=keep, original=original, tiers=tiers, lost=lost, remaining=remaining)
        if lost:
            available = tuple(n for n in self.prices if n not in keep and not self.reason[n])
            result["repair"] = _solve(keep, available, lost, len(blocked), self.bonds, self.prices, None, 2)
        return result

    def describe(self, label, names):
        result = self.inspect(names)
        blocked, tiers, lost = result["blocked"], result["tiers"], result["lost"]
        lines = [f"{self.code} · {label} · {self.level} 本常驻商店"]
        if not blocked:
            lines.append(f"原队 {len(names)} 人都在可买范围内。")
        else:
            groups = {}
            for name, why in blocked.items():
                groups.setdefault(why, []).append(name)
            lines.extend(f"{reason}　{'、'.join(group)}" for reason,group in groups.items())
        if lost:
            lines.append("原队核心档位　" + "、".join(f"{k} {n}" for k,n in tiers.items()))
            lines.append("暂缺的核心档位　" + "，".join(
                f"{k} {result['remaining'][k]}/{n}" for k,n in lost.items()))
            repair = result["repair"]
            if repair["feasible"]:
                for i, option in enumerate(repair["plans"]):
                    choice = "也可补" if i else "保留其余人，补"
                    lines.append(f"{choice}{'、'.join(option['buy'])}，新增买价 {option['cost']}。")
                lines.append("可恢复原队的全部核心档位。" + (
                    f"还能空 {repair['seats_left']} 格。" if repair["seats_left"] else ""))
            else:
                lines.append("只替换上述人选，保不住全部核心档位。")
                if gap := repair.get("missing"):
                    lines.append("不计空位也凑不齐。一组最小缺口为" + "，".join(f"{k}还差{n}人" for k,n in gap.items() if n))
                else:
                    lines.append(repair["reason"])
        elif tiers:
            caption = "其余人仍能保住" if blocked else "核心档位"
            lines.append(caption + "　" + "、".join(f"{k} {n}" for k,n in tiers.items()))
        else:
            lines.append("原队没有达到 3 人档的核心盟约。")
        lines.append("按从零组队、不同名和调和计算，不含转职、自选、库存及刷新。存档不变。")
        return "\n".join(lines)
