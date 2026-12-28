"""Personal named rosters. Expand only explicit requests before creating a ticket."""
from contextlib import closing
import json
import re

from . import board_codes, board_loadout, team_codes
from .operator_aliases import OperatorAliases
from .pool_state import snapshot
from .reinforcements import REINFORCEMENTS
from .store import KnowledgeStore


_KEY = re.compile(r"[a-z0-9\u3400-\u9fff_][a-z0-9\u3400-\u9fff_-]{0,15}")
_SEPARATOR = re.compile(r"[\s、,，]+")
_SCOPE = "account=? AND group_id=? AND author=?"
_MAX_SAVED = 20


def _label(value):
    if not _KEY.fullmatch(value.lower()):
        raise ValueError("队名用 1 至 16 个汉字、字母、数字或下划线，可在中间加短横线。")
    return value.lower()


def _operators():
    return {r["name"] for r in snapshot()["operators"] if not r["special"]} | REINFORCEMENTS.keys()


def _swapped(team, old, new):
    if old not in team:
        raise ValueError(f"队中没有{old}，当前是{'、'.join(team)}。")
    if new in team:
        raise ValueError(f"队中已有{new}，不能重复上阵。")
    return [new if n == old else n for n in team]


class SavedTeams:
    def __init__(self, memory, account, group):
        self.memory, self.account, self.group = memory, account, group

    def _aliases(self):
        # Persist only verified canonical names. A later alias edit must not
        # change an existing roster or introduce arbitrary text into a ticket.
        return OperatorAliases(_operators(), self.memory.local_operator_aliases(self.group),
                               global_aliases=self.memory.global_operator_aliases(),
                               covenant_aliases=KnowledgeStore().covenant_operator_aliases())

    def _names(self, raw):
        aliases = self._aliases()
        result = []
        for i, token in enumerate(raw, 1):
            matches = [n for n in aliases.exact(token) if aliases.kind(n) == "operator" and n in aliases.names.values()]
            if len(matches) != 1:
                raise ValueError(f"无法唯一确认第 {i} 个名字。请写常驻干员或已登记外援的全名。")
            result.append(matches[0])
        if len(result) != len(set(result)):
            raise ValueError("有重复干员，请按不同名填写。")
        return result

    def _key(self, user):
        if self.memory is None:
            raise ValueError("这个实例未配置个人队伍存储，请直接在问题中写出名单。")
        return self.account, self.group, user

    @staticmethod
    def _get(db, key, name, *, existence_only=False):
        row = db.execute(f"SELECT members FROM player_teams WHERE {_SCOPE} AND label=?", (*key, name)).fetchone()
        if not row:
            raise ValueError(f"你在本群还没有「{name}」这支队伍。")
        if existence_only:
            return None
        return SavedTeams._decode(name, row[0])

    @staticmethod
    def _decode(name, raw):
        try:
            members = json.loads(raw)
        except (ValueError, TypeError):
            members = None
        if (not isinstance(members, list) or not 1 <= len(members) <= 8
                or not all(isinstance(m, str) for m in members)
                or len(set(members)) != len(members) or not set(members) <= _operators()):
            raise ValueError(f"「{name}」含有当前无法确认的成员，请用 team set 更新名单或用 team del 删除。")
        return members

    def _resolve(self, db, key, value):
        if team_codes.is_code(value):
            return team_codes.decode(value, _operators())
        return self._get(db, key, _label(value))

    def expand(self, user, question, label, swap, second_team=""):
        key = self._key(user)
        with closing(self.memory._connect()) as db:
            # Resolve all seats at one read snapshot, including repeated labels.
            db.execute("BEGIN")
            def roster(value):
                if board_codes.is_board(value):
                    stage, units, layers = board_codes.read(value)
                    return [u["name"] for u in units], stage, units, layers
                return self._resolve(db, key, value), None, None, {}

            members, stage, board, layers = roster(label)
            extra = re.split("[、,，]", second_team) if second_team else []
            if len(extra) > 3 or not all(extra):
                raise ValueError("请按座次给二至四队，用逗号分开。")
            others = [roster(value) for value in extra]
            if len({s for _, s, _, _ in [(members, stage, board, layers), *others] if s is not None}) > 1:
                raise ValueError("棋盘的图号不同，请先统一普通轮地图。")
        if swap:
            parts = re.split("[=＝]", swap)
            if len(parts) != 2 or not all(parts):
                raise ValueError("临时换一人请写 -换 灵知=初雪。")
            old, new = self._names(parts)
            members = _swapped(members, old, new)
            if board:
                unit = board[members.index(new)]
                unit["name"] = new
                unit.pop("skill", None)  # Keep tile, direction and elite. Resolve the incoming operator's own skill.
        # Keep leading /follow references intact. The frozen plain question
        # already travels with edits, review proposals, retries and resumptions.
        if others:
            lines = [question]
            for seat, (names, game_map, units, stacks) in zip("甲乙丙丁", [(members, stage, board, layers), *others]):
                lines.append(board_codes.context(game_map, units, seat+"队", stacks) if units
                             else seat+"队干员为" + "、".join(names) + "。")
            return "\n".join(lines)
        if board:
            return question + "\n" + board_codes.context(stage, board, "本题", layers)
        return question + "\n本题已上阵干员为" + "、".join(members) + "。"

    def check(self, user, argument, code, render):
        from .team_check import MatchCheck
        key = self._key(user)
        parts = argument.split()[1:]
        if len(parts) > 2 or (len(parts) == 2 and not re.fullmatch("[1-6]本?", parts[1])):
            raise ValueError("查所有队用 " + render("/team check") + "，指定队伍及本数用 " + render("/team check 雪队 5"))
        with closing(self.memory._connect()) as db:
            if parts:
                members = self._resolve(db, key, parts[0])
                name = "分享队伍" if team_codes.is_code(parts[0]) else _label(parts[0])
            else:
                rows = db.execute(f"SELECT label,members FROM player_teams WHERE {_SCOPE} ORDER BY label", key).fetchall()
                if not rows:
                    return "本群还没有保存队伍。先用 " + render("/team save 雪队 角峰 锏 耶拉 灵知 野鬃")
        pool = MatchCheck(code, int(parts[1][0]) if len(parts) == 2 else 6)
        if parts:
            return pool.describe(name, members)
        listing = []
        for label, raw in rows:
            try:
                roster = self._decode(label, raw)
            except ValueError:
                listing.append((2, label, f"{label}　名单待更新"))
                continue
            missed = len(pool.blocked(roster))
            verdict = f"缺 {missed}/{len(roster)} 人" if missed else "全员可买"
            listing.append((int(bool(missed)), label, f"{label}　{verdict}"))
        first = next((label for state,label,_ in listing if state == 1), rows[0][0])
        return "\n".join([f"{pool.code} · 你的常用队伍 · 六本常驻商店",
                          *(text for _,_,text in sorted(listing)),
                          "不含自选与库存。查原因和补位用 " + render("/team check " + first)])

    def coverage(self, key, parts, render):
        from .roster_coverage import describe, plan_roster_coverage
        bench = parts[0].lower() == "bench"
        if bench:
            if not 2<=len(parts)<=3 or len(parts)==3 and parts[2] not in ("1","2"):
                raise ValueError("查替补用 " + render("/team bench 雪队 1") + "，末尾填打算练的一或两人。")
            with closing(self.memory._connect()) as db:
                members = self._resolve(db,key,parts[1])
            label = "分享队伍" if team_codes.is_code(parts[1]) else _label(parts[1])
            r = plan_roster_coverage(rosters=[members],backup_slots=int(parts[2]) if len(parts)==3 else 1)
            return describe(r,[label])
        if len(parts)>3 or len(parts)>=2 and parts[1] not in ("1","2","3"):
            raise ValueError("从你的存档中选队用 " + render("/team cover 2") + "，必留一队时在末尾加队名。")
        limit = int(parts[1]) if len(parts)>1 else 2
        fixed = _label(parts[2]) if len(parts)>2 else None
        with closing(self.memory._connect()) as db:
            rows = db.execute(f"SELECT label,members FROM player_teams WHERE {_SCOPE} ORDER BY label",key).fetchall()
        if fixed and fixed not in {name for name,_ in rows}:
            raise ValueError(f"你在本群还没有「{fixed}」这支队伍。")
        labels, teams, skipped = [], [], []
        for label,raw in rows:
            try:
                members = self._decode(label,raw)
                if set(members).intersection(REINFORCEMENTS):
                    raise ValueError("含自选外援")
            except ValueError:
                skipped.append(label)
                continue
            labels.append(label)
            teams.append(members)
        if fixed in skipped:
            raise ValueError("必留队含外援或名单待更新，请先核对 " + render("/team show "+fixed))
        if not teams:
            raise ValueError("还没有可统计的常驻队伍。先用 " + render("/team save 雪队 角峰 锏 耶拉 灵知 野鬃"))
        r = plan_roster_coverage(rosters=teams,max_teams=limit,anchor=labels.index(fixed)+1 if fixed else None)
        message = f"从你的 {len(teams)} 队里选，最多 {limit} 队\n" + describe(r,labels)
        if skipped:
            message += "\n含外援或待更新，未参与统计　" + "、".join(skipped)
        return message

    def command(self, user, argument, render):
        key = self._key(user)
        args = argument.split(maxsplit=2)
        action = args[0].lower() if args else "list"
        if action == "map":
            from .board_transfer import map_command
            return map_command(argument.split(),render)
        if action == "diff":
            from .board_contrast import diff_command
            return diff_command(argument.split(),render)
        if action == "board":
            parts = argument.split()
            if len(parts) >= 2 and board_codes.is_board(parts[1]):
                stage, units, layers = board_codes.read(parts[1])
                board_loadout.edit(units, layers, parts[2:], board_codes.cell)
                return board_codes.describe(stage, units, render, layers)
            if len(parts) < 2:
                return "查地形用 " + render("/team board 04") + "，查看棋盘用 " + render("/team board 棋盘码")
            stage = board_codes.stage_number(parts[1])
            if len(parts) == 2:
                return board_codes.guide(stage, render)
            with closing(self.memory._connect()) as db:
                members = self._resolve(db, key, parts[2])
            end = 3 + len(members)
            if any(not re.search("[=＝]", suffix) for suffix in parts[end:]):
                raise ValueError(f"名单有{len(members)}人，请按顺序写{len(members)}个格子，装备和层数放在格子后用等号填写。")
            units = board_codes.parse(stage, members, parts[3:end])
            layers = {}
            board_loadout.edit(units, layers, parts[end:], board_codes.cell)
            return board_codes.describe(stage, units, render, layers)
        if action in ("bench","cover"):
            return self.coverage(key,argument.split(),render)
        sample = render("/team save 雪队 角峰 锏 耶拉 灵知 野鬃")
        use = render("/ask -队 雪队 空两格，六谢三卡补谁？")
        if action == "list" and len(args) <= 1:
            with closing(self.memory._connect()) as db:
                labels = db.execute(f"SELECT label FROM player_teams WHERE {_SCOPE} ORDER BY label", key).fetchall()
            if not labels:
                return f"你在本群还没有保存队伍。\n{sample}\n{use}\n查看和提问的回复仍在群内可见。"
            return "你在本群保存的队伍　" + "、".join(r[0] for r in labels) + "\n查看名单用 " + render("/team show " + labels[0][0])
        if action == "share" and len(args) == 2:
            with closing(self.memory._connect()) as db:
                members = self._get(db, key, _label(args[1]))
            code = team_codes.encode(members)
            return "\n".join([code, "、".join(members), "队伍码只含这份名单，之后换人不影响它。",
                              render(f"/ask -队 {code} 还缺谁？"), render(f"/team save 新队 {code}")])
        if len(args) != {"save":3, "set":3, "swap":3, "show":2, "del":2}.get(action):
            raise ValueError(f"保存用 {sample}\n{use}\n查看、换人或删除用 " + render("/help -ask"))
        name = _label(args[1])
        incoming = None
        if len(args) == 3 and action == "save" and re.match(r"(?i)^t[0-9]+\.", args[2]):
            incoming = team_codes.decode(args[2], _operators())
        elif len(args) == 3:
            tokens = _SEPARATOR.split(args[2].strip(" 、,，"))
            if action == "swap" and len(tokens) != 2:
                raise ValueError("改动保存的名单用 " + render(f"/team swap {name} 灵知 初雪"))
            if not 1 <= len(tokens) <= 8 or not all(tokens):
                raise ValueError("每队请保存 1 至 8 个不同名的干员，用空格或顿号分隔。")
            incoming = self._names(tokens)
        with closing(self.memory._connect()) as db, db:
            if action != "show":
                db.execute("BEGIN IMMEDIATE")
            if action == "save":
                if db.execute(f"SELECT 1 FROM player_teams WHERE {_SCOPE} AND label=?", (*key, name)).fetchone():
                    raise ValueError("这支队伍已经有了。要整队替换请用 " + render(f"/team set {name} 新名单"))
                if db.execute(f"SELECT count(*) FROM player_teams WHERE {_SCOPE}", key).fetchone()[0] >= _MAX_SAVED:
                    raise ValueError(f"本群已存 {_MAX_SAVED} 支队伍，请先删除一支或修改已有队伍。")
                members = incoming
            else:
                members = self._get(db, key, name, existence_only=action in ("del", "set"))
                if action == "del":
                    db.execute(f"DELETE FROM player_teams WHERE {_SCOPE} AND label=?", (*key, name))
                    return f"已删除你在本群保存的「{name}」。已提交的问题不受影响。"
                if action == "swap":
                    members = _swapped(members, *incoming)
                if action == "set":
                    members = incoming
            if action != "show":
                db.execute("INSERT OR REPLACE INTO player_teams(account,group_id,author,label,members) VALUES(?,?,?,?,?)",
                           (*key, name, json.dumps(members, ensure_ascii=False)))
        status = "你在本群的" if action == "show" else "已保存" if action == "save" else "已更新"
        return f"{status}「{name}」　{'、'.join(members)}\n" + render(f"/ask -队 {name} 还差谁？")
