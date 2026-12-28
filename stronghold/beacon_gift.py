"""Recipient of a Regulation I beacon, including reversible lineup changes."""
from dataclasses import dataclass
from fractions import Fraction
from itertools import product

from .ban_codes import VERSION
from .lineup_search import CAP, _counts
from .match_pool import NAMES
from .pool_state import snapshot
from .store import normalize

NAME = "plan_beacon_gift"
_LABELS = ("甲", "乙", "丙")
_BENCH = {"远见", "奇迹", "投资人"}
TOOL = {
    "type": "function", "name": NAME, "strict": False,
    "description": "同盟模拟信标把原干员送给哪位队友。按装备时各人的场上、手牌和调和算同分概率，"
                   "还能找一次上阵、撤回或互换能否让指定人收。只看已持有常驻，不要求 Ban。自己的刷新另算。",
    "parameters": {
        "type": "object", "additionalProperties": False, "required": ["carrier", "mates"],
        "properties": {
            "carrier": {"type": "string", "description": "装备信标的原干员，不支持自选、转职或替身。"},
            "elite": {"type": "boolean", "description": "原干员是否精锐，默认初始。"},
            "round_no": {"type": "integer", "minimum": 1, "maximum": 15},
            "mates": {"type": "array", "maxItems": 3, "description": "按甲、乙、丙依次列所有仍在场的队友，不含送出者。"
                      "没有队友填空列表。只用持有的常驻，手牌不填按空。",
                      "items": {"type": "object", "additionalProperties": False, "required": ["board"],
                                "properties": {
                                    "board": dict(NAMES, maxItems=8, description="已上阵的不同名干员。"),
                                    "hand": {"type": "array", "maxItems": 10, "items": {"type": "string"},
                                             "description": "手牌区的干员，按张列。暂存不计。"},
                                    "keep": dict(NAMES, maxItems=8, description="不能暂时下场的干员。"),
                                    "fixed": {"type": "boolean", "description": "该队不参与临时调整，默认允许。"},
                                }}},
            "want": {"type": "string", "enum": list(_LABELS), "description": "想指定谁收，给出后比较装备前只动一人的方案。"},
            "eliminated": {"type": "array", "items": {"enum": list(_LABELS)}, "uniqueItems": True,
                           "description": "本轮结束淘汰的队友。按其余人阵容不变估计改送，单列假设。"},
        },
    },
}


@dataclass(frozen=True)
class Mate:
    name: str
    board: tuple
    hand: tuple
    keep: tuple
    fixed: bool

    def changes(self):
        if self.fixed:
            return
        # A swap reuses the source hand slot. A simple withdrawal needs a free slot.
        drops = [k for k in self.board if k not in self.keep]
        adds = sorted(set(self.hand) - set(self.board))
        if len(self.board) < CAP:
            drops.insert(0, None)
        if len(self.hand) < 10:
            adds.insert(0, None)
        for drop, add in product(drops, adds):
            if not drop and not add:
                continue
            board, hand = list(self.board), list(self.hand)
            if drop:
                board.remove(drop)
                hand.append(drop)
            if add:
                hand.remove(add)
                board.append(add)
            yield drop, add, Mate(self.name, tuple(board), tuple(hand), self.keep, self.fixed)


def _score(team, relevant, bonds):
    counts = _counts(team.board, relevant, bonds)
    owned = set(team.board) | set(team.hand)
    for bond in _BENCH.intersection(relevant):
        counts[bond] = sum(bond in bonds[n] for n in owned)
    return dict(name=team.name, board=list(team.board), hand=list(team.hand), counts=counts, score=sum(counts.values()))


def _winners(scores):
    top = max(scores.values(), default=None)
    return [k for k,v in scores.items() if v == top]


def _chances(scores):
    winners = _winners(scores)
    return {k: Fraction(1,len(winners)) if k in winners else Fraction(0) for k in scores}


def plan_beacon_gift(*, carrier, mates, elite=False, want=None, round_no=None, eliminated=None):
    data = snapshot(VERSION)
    rows = {o["name"]:o for o in data["operators"] if not o["special"]}
    names = {normalize(n):n for n in rows}
    bonds = {n:row["covenants"] for n,row in rows.items()}

    def resolve(value):
        if not isinstance(value, str) or normalize(value) not in names:
            raise ValueError("请填写已持有的常驻干员全名。信标不能送自选，本计算不含替身和转职。")
        return names[normalize(value)]

    def roster(values, limit, repeated=False):
        if not isinstance(values, list) or len(values)>limit:
            raise ValueError(f"每份名单请用不超过 {limit} 名干员的列表。")
        result = tuple(map(resolve, values))
        if not repeated and len(set(result)) != len(result):
            raise ValueError("当前只支持上阵不同名干员，同名手牌另列。")
        return result

    if type(elite) is not bool:
        raise ValueError("精锐状态请填布尔值。")
    if round_no is not None and (type(round_no) is not int or not 1 <= round_no <= 15):
        raise ValueError("请给当前回合 1 至 15。")
    if not isinstance(mates, list) or len(mates)>3:
        raise ValueError("最多三名队友，请按甲、乙、丙列出，不含自己。")
    carrier = resolve(carrier)
    relevant = bonds[carrier]
    teams = []
    for i,item in enumerate(mates):
        if (not isinstance(item,dict) or "board" not in item or item.keys()-{"board","hand","keep","fixed"}
                or type(item.get("fixed",False)) is not bool):
            raise ValueError("请分别给队友的场上、手牌和必须保留的人，暂不计转职或额外人数。")
        board = roster(item["board"],CAP)
        hand = roster(item.get("hand",[]),10,True)
        keep = roster(item.get("keep",[]),CAP)
        if not set(keep) <= set(board):
            raise ValueError("指定保留的干员必须已在这一队场上。")
        teams.append(Mate(_LABELS[i],board,hand,keep,item.get("fixed",False)))
    details = [_score(t, relevant, bonds) for t in teams]
    scores = {t["name"]:t["score"] for t in details}
    if want is not None and want not in list(scores):
        raise ValueError("想让谁收，请填已列出的甲、乙或丙。")
    lost = [] if eliminated is None else eliminated
    if (not isinstance(lost,list) or any(n not in list(scores) for n in lost) or len(lost)!=len(set(lost))):
        raise ValueError("请只列出本轮之后淘汰的队友，不能重复。")
    chances = _chances(scores)
    for team in details:
        team["probability"] = float(chances[team["name"]])
    r = dict(version=data["version"], carrier=carrier, elite=elite, covenants=relevant, round_no=round_no,
             teams=details, leaders=_winners(scores), want=want,
             scope="终极模拟社区引擎推算。装备时按原干员各盟约的人数相加，最高同分均分。"
                   "远见、奇迹和投资人还计手牌，同盟约同名只算一次。调和给已有成员的核心各加一。"
                   "只看常驻原生盟约，未报的手牌按空，不含转职、额外人数、召唤物或暂存。"
                   "调整只核人数与空位，须有合法落点。")
    if not teams or round_no == 15:
        r["reason"] = "本局已到最后一轮，没有下个休整期可收件。" if round_no == 15 else "没有其他存活队友，信标不会送出原干员。"
        r["leaders"] = []
        for t in details:
            t["probability"] = 0.0
        return r
    r["delivery"] = ("下个休整期送出原干员，保留" + ("精锐" if elite else "初始") +
                     "状态。选中的人仍存活时，装备后换阵不会改变人选。")
    if lost:
        survivors = {k:v for k,v in scores.items() if k not in lost}
        reroll = _chances(survivors)
        lost_probability = sum(chances[k] for k in lost)
        r["after_elimination"] = dict(
            eliminated=lost, missed=float(lost_probability) if not survivors else 0.,
            probability={k:float(chances[k]+lost_probability*reroll[k]) if k in survivors else 0. for k in scores},
            scope="社区假设。只在原收件人淘汰时重选，按未调整的幸存阵容重新计分。无人存活则不送。")
    if not want:
        return r

    before = chances[want]
    best = before
    tried = 0
    moves = []
    for mate in teams:
        for drop, add, other in mate.changes():
            tried += 1
            change = _score(other, relevant, bonds)
            new = {**scores, mate.name:change["score"]}
            probability = _chances(new)[want]
            if probability <= before or probability < best:
                continue
            if probability > best:
                best = probability
                moves.clear()
            moves.append(dict(team=mate.name, drop=drop, add=add, score=change["score"], counts=change["counts"],
                              leaders=_winners(new)))
    moves.sort(key=lambda m:(bool(m["drop"] and m["add"]),m["team"]!=want,bool(m["drop"]),
                             m["team"],m["drop"] or "",m["add"] or ""))
    r["adjust"] = dict(before=float(before), best=float(best), tried=tried, count=len(moves), moves=moves[:12],
                       scope="装备前最多调整一位队友的一个位置，只比被选中的概率。选定后可以复原，不保证存活。")
    return r
