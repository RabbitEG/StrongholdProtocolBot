"""Local corrections for act3autochess-v3_1_1, with no edits to the external checkout.

Line coordinates below are one-based in the hash-verified upstream files. The
temporary overlays exist only while the isolated process is running. Review
each change against the cited rule before updating a source pin.
"""

import hashlib
import tempfile
from contextlib import contextmanager
from pathlib import Path

from .battle_clock import BOSS_FPS, NORMAL_FPS
from .cetsyr_rule import patch_cetsyr, patch_skadi_inspiration
from .siracusa_rule import patch_siracusa
from .ursus_rule import patch_ursus


RULE_REVISION = "regulation-1.0.1-r10"
# Per-frame poll or minimum interval. Durations specified in seconds, such
# as 明断's 1.0333 s counter, stay on the battle clock unchanged.
_FRAME_INTERVALS = {
    "kits/ops/chess_char_4_23-gvial2.js": "2200818ca93fd3014c7c7c2d073084333e72197e2af41ea213f1330206f4a253",
    "kits/ops/chess_char_4_10-aroma.js": "feeddb351b43dd284c39eeffd6ee81b736c33a9127786dbb7b7878a02f2c2842",
    "kits/ops/ver-christ.js": "053ae9918cc060f6971c3a7b2f6bf653d737b2b6231462f8d4c5cb84954e3a62",
}
_HASHES = {
    "kits/ops/chess_char_4_25-cetsyr.js": "6699eed4a2e1e314b3261b725f7c440ac5da94f6e0c9ce7fd15c57c87df2cd6e",
    "kits/ops/chess_char_6_04-skadi2.js": "7b508a2f7c6573a491ec98fc237bbfcfde73fc9ee6264805bc80f27743c6582d",
    **_FRAME_INTERVALS,
    "constants.js": "86fca2c202df17a44df982902d519d4f90a10ee2405e4abfaa451cc5b9ec377c",
    "skills.js": "211bb1ab4ec904b8ad528b44f68d764f1e552aa8214e9d50448a4335ee1a2bb3",
    "kits/ops/op-tocka.js": "6af6922dec1546410547df49562be1429ca115618af712e90e6d576124d51ac2",
    "kits/ops/op-chyue.js": "b72b6b6ae413c5d09edcd415249db6ea61b74154c93605b3e252c411f2cb2b23",
    "kits/ops/op-judge.js": "a88ccc04936a6d4344df47cf83e2a84a313cb5dc9bd16745598a6583104c9f7a",
    "kits/ops/op-chen2.js": "763bf272e9a3ff3f95ea53ce84a8449be5b9f474e1db8a42f62d8600ce2f4aca",
    "kits/ops/chess_char_4_24-billro.js": "46200523204e7069025bba071629d2870fa160c582cab4ff92126ad52eac2a15",
    "kits/ops/chess_char_4_13-gnosis.js": "054d17f071601e17d28dca09144d9b1d70c6b1fd10ed906d2fad51ffdf578a97",
    "kits/ops/chess_char_6_14-lumen.js": "004fea06202a9e1a5252fa730a53ca8c2b3abbf5da9377f65e545e589cd534c5",
    "attack/health.js": "bf8303dbd84ca03fc95bbacbdcea746a7ca679bd889826312157ea92e1fd3bd6",
    "battle/status.js": "64790339a4d26f0fd792bfe02de15e9dde6506a7e5350b542d30f7fb9d84c8c3",
    "bosses.js": "0996d71dabee14f76b0ac1f73626fad3ca80ce1d253aa702d9c8a38a72c0eb54",
    "regulation-bosses.js": "6a918a857836ffd92e0a0e24cb2bb70aaad5d1be74e9dd31aae00114cf33f0f6",
    "bonds/regulation.js": "be22279215fe5821ba7b967a1dfe0fa519017584e73caad8fa50d1db476df4f9",
    "bonds/core.js": "87525c9daab7621b94724e20e820352d08cc9aa2683e3329176a15405989fbb4",
    "bonds/addon/battle.js": "745516c01c5a5bec5ba456566d1f83f97da156721a3bd0ca9b5615aa6d3d3596",
    "items/battle.js": "88b9b99587fe15a7c30fa5c92dba68f3848ce4c79d7cdde2dff42a31dee2fb76",
    "kits/ops/op-clemnt.js": "ef8ef8d8e2fafd52079f9b76182865c6055e5cbd172d15b52d2034c42c748fb8",
}


def corrected_source(name: str, data: bytes, *, boss_round: bool = False) -> str:
    if hashlib.sha256(data).hexdigest() != _HASHES[name]:
        raise ValueError(f"锁定的战斗文件 {name} 已变化，须复核规程规则后再算。")
    lines = ["", *data.decode("utf8").splitlines(keepends=True)]
    fps = BOSS_FPS if boss_round else NORMAL_FPS
    if name == "constants.js":
        lines[7] = f"export const TICK = 1 / {fps};\n"
    elif name in _FRAME_INTERVALS:
        return data.decode("utf8").replace("1 / 30", f"1 / {fps}")
    elif name == "attack/health.js":
        # Keep the custom training target's limit independent of its rank.
        lines[19] = "  if (target?.defId !== 'enemy_bot_fixed_target' || !battle.flags?.trainingHitLimit) {\n" + lines[19] + "  }\n"
        # Audited rule 05: compare the unrounded number, including linked losses.
        for n in (20, 21):
            lines[n] = lines[n].replace("Math.ceil(amount)", "amount")
    elif name == "skills.js":
        # PRTS 蓄力 and individual skill notes. Store the pre-payment state
        # for onStart AND skillStart (including Carnelian's healing talent).
        lines[1] = """const allSpSkills = new Set([
  'skchr_judge_1', 'skchr_chen2_2', 'skchr_gnosis_2', 'skchr_lumen_2',
  'skchr_billro_1', 'skchr_billro_2', 'skchr_billro_3',
]);
export function botChargeMode(id) {
  if (allSpSkills.has(id)) return 'all_sp';
  if (id === 'skchr_chyue_1') return 'full_burst';
  if (id === 'skchr_vvana_1') return 'full_only';
  return 'stock';
}
""" + lines[1]
        lines[550] += """    this.botChargeCast = this.maxCharges > 1 ? {
      full: this.charges >= this.maxCharges, before: this.charges, spBefore: this.spTotal, free
    } : null;
"""
        lines[554] += """      if (this.botChargeCast && botChargeMode(this.id) === 'all_sp') {
        this.charges = 0;
        this.sp = 0;
      }
"""
        # 规程盟约报告 oldid 457327, 绝技. Do not quantize unrelated SP effects.
        lines[217] = """    if (this.baseSpCost > 0 && this.unit.mem?.['bond:suntShip'] && this.spCostMul < 1) {
      const cost = this.baseSpCost * this.spCostMul + (this.unit.s?.spCostFlat ?? 0);
      if (Number.isFinite(cost)) return Math.max(1, Math.ceil(cost - 1e-9));
    }
""" + lines[217]
        # Deployment and policy-triggered casts use the same provisional operation
        # cooldown. A manual skill opened by a buff is still a manual skill.
        for n in (404, 559):
            lines[n] = lines[n].replace("+ AUTO_OP_COOLDOWN", "+ (this.battle.flags.manualCooldown ?? AUTO_OP_COOLDOWN)")
        # PRTS 作战机制/Sandbox oldid 451267: the controller opens at most
        # one skill per 0.2 s. Keep attack-bound trigger checks, approximating
        # the scan by a per-player spacing rather than dropping off-grid hits.
        lines[434] = """  _opCooling() {
    return this.manual && (this.battle.time < this.opReadyAt - 1e-9 ||
      this.battle.time < (this.battle.botNextManual?.get(this.unit.ownerId) ?? -Infinity) - 1e-9);
  }
"""
        lines[559] += """    if (this.manual && reason !== 'tocka_s2' && !free && reason !== 'deploy') {
      (b.botNextManual ??= new Map()).set(u.ownerId, b.time + 0.2);
    }
"""
    elif name == "kits/ops/op-judge.js":
        lines[105:109] = ["", "            const charged = !!skill.botChargeCast?.full;\n", "", ""]
    elif name == "kits/ops/op-chen2.js":
        lines[221] = lines[225] = lines[226] = ""
        lines[222] = "            const charged = !!skill.botChargeCast?.full;\n"
    elif name == "kits/ops/chess_char_4_13-gnosis.js":
        lines[76] = "          const charged = !!skill.botChargeCast?.full;\n"
    elif name == "kits/ops/chess_char_6_14-lumen.js":
        lines[45] = "        const full = !!skill.botChargeCast?.full;\n"
    elif name == "kits/ops/chess_char_4_24-billro.js":
        lines[33] = "    const isCharged = skill => !!skill.botChargeCast?.full;\n"
    elif name == "kits/ops/chess_char_4_25-cetsyr.js":
        patch_cetsyr(lines)
    elif name == "kits/ops/chess_char_6_04-skadi2.js":
        patch_skadi_inspiration(lines)
    elif name == "kits/ops/op-chyue.js":
        # After transformation S3 becomes automatic. The upstream forceAttack
        # on every tick can fire 30 times/s on instant refunds. Approximate
        # recovery by the transformed operator's own attack interval.
        lines[101] += "      unit.skill.manual = false;\n"
        lines[189] += "          if (picked === S3 && unit.skill) unit.skill.manual = true;\n"
        lines[202] += "          if (unit.atkCd > 1e-9) return;\n"
    elif name == "kits/ops/op-tocka.js":
        # PRTS 冻河 S2: attempt a manual cast every six frames, independently
        # of the mode's auto-operation. Keep special kit / damage triggers intact.
        lines[86] = f"const S2_POLL = 6 / {fps};\n"
        lines[166:183] = [""] * 17
        lines[190] = lines[274] = ""
        lines[272] = """
          interval: S2_POLL,
          onTick: ({ unit, battle }) => {
            const sk = unit.skill;
            if (!sk?.manual || !castable(unit) || sk.pending || !unit.deployed) return;
            if (sk.rule === 'NEVER' || sk.rule === 'TAKE_DAMAGE') return;
            if (battle.time - sk.lastStart < S2_POLL - 1e-9 || !targetMet(unit)) return;
            const cooling = battle.time < sk.opReadyAt - 1e-9;
            if (battle.flags?.respectOpCooldown && cooling) return;
            if (sk.activate('tocka_s2') && cooling) battle.emit('tockaBypass', { unit });
          },
"""
    elif name == "battle/status.js":
        # A freeze derived from two cold timers already includes their duration modifiers.
        lines[191] = lines[191].replace("{ source:", "{ resistApplied: !!opts.resistApplied, source:")
        # Observe same-tick changes as well as status expiration and removal.
        for n in (31, 40, 44, 56, 81):
            lines[n] += lines[n].replace("unit.markDirty()", "unit.mem?.observeSira?.()")
    elif name == "bosses.js":
        # Regulation uses normal erosion accumulation, including on leaders.
        lines[322] = ""
        lines.append(f"\nexport const botRules = {RULE_REVISION!r};\n")
        lines[323] = ""
        # PRTS 规程/敌方资料, 胄: a drone's share is also subject to the hit limit.
        lines[497] = lines[497].replace(", noHitLimit: true", "")
    elif name == "regulation-bosses.js":
        # Hidden 鳍 only. Expose the discrepancy between the wiki and the
        # mode data independently of whether this is a fixed state or a map.
        lines[522] = lines[522].replace("1 - dr", "scale")
        lines[520] = ("""          const scale = e2.defId === EEL_2 ? (100 - (b.flags.finShieldPercent ?? 70)) / 100 : 1 - dr;
""" + lines[520])
        # PRTS 假想敌：茧. Cross each threshold strictly once. Keep the data
        # duration as an estimate even on repeated ticks and after healing.
        lines[379] = """
  let steps = 0;
  for (const n of [1, 2, 3]) if (e.hpRatio < 1 - n * ratio) steps = n;
  if (steps <= (e.mem.crossedEvadeBands ?? 0)) return;
  e.mem.crossedEvadeBands = steps;
"""
        # PRTS 假想敌：械. Use actual armor columns, after DEF/RES,
        # including damage without a source. Damage credit is not a source.
        lines[142] = "    const x = boss.x + 2 * dir;\n"
        lines[291] += """
        b.on('damageApplying', event => {
          if (event.target !== e) return;
          const outside = livingOf(b, ARMOR, e.id).some(part => !event.source ||
            (event.source.x - part.x) * part.mem.regDir >= 0);
          if (outside) event.amount *= cut;
        }, { owner: e });
"""
        lines[294] = """
        if (a.armed || b.time + 1e-9 < (a.nextHpCheck ?? 0.5)) return;
        a.nextHpCheck = (a.nextHpCheck ?? 0.5) + 0.5;
        if (e.hpRatio >= (halfRatio || 0.5)) return;
        killArmors(b, e.id);
"""
        del lines[298:306]  # superseded pre-mitigation hitIn hook
    elif name == "bonds/core.js":
        # Record the targets that actually passed mark ordering and duplicate checks.
        lines[459] += """    m.mem.devourTargets = mine.map(t => ({slot:t.uid, name:t.name, attack:num(t.base.atk,0)}));
"""
        patch_siracusa(lines)
    elif name == "bonds/addon/battle.js":
        # PRTS 规程盟约报告. Tier 2 精准 covers all-position operators too.
        lines[143] = lines[143].replace("wide && u.def?.position === 'RANGED'",
                                        "wide && ['RANGED', 'ALL'].includes(u.def?.position)")
        # Only Swift's skill-end grants bypass SP suppression.
        lines[558] += "      const spBeforeSwift = u.skill.spTotal;\n"
        lines[561] += """      if (gained > 0) battle.emit('swiftRefund', {
        unit: u, requested: gained, credited: Math.max(0, u.skill.spTotal - spBeforeSwift),
      });
"""
        for n in (559, 560):
            lines[n] = lines[n].replace("'bond')", "'bond', false, {ignoreLock:true})")
    elif name == "bonds/regulation.js":
        # PRTS 盟约报告/乌萨斯. A credited self defeat counts. Only six
        # members unlock conversion, and gauge gain is not HP damage.
        lines[777] = lines[777].replace("who === dead || ", "")
        patch_ursus(lines)
    elif name == "items/battle.js":
        # PRTS 规程装备数据库. Catalogue statuses represented by the engine.
        # The proc list and buffs affected by resistance are distinct.
        lines[472:483] = ["""
const extendable = new Set(['stun', 'cold', 'freeze', 'fear', 'attract', 'groundbind']);
const RIOT = new Set([...extendable, 'palsy']);
function hardControl(unit) {
  return unit?.buffs?.some(buff => extendable.has(buff.status ?? buff.key));
}
"""] + [""] * 10
        lines[746] = lines[746].replace("!RIOT.has", "c.resistApplied || c.gasExtended || !extendable.has")
        lines[749] = "      c.gasExtended = true;\n" + lines[749]
        # This equipment's immunity is a hook, not an entry on the unit definition.
        for n in (871, 1072):
            lines[n] += """    const protections = u.mem.siraProtection ??= [];
    if (!protections.some(entry => entry.scope === S)) protections.push({scope:S,threshold:thr});
"""
        # Only a successful application by the active carrier rolls. The
        # recipient is selected by centre distance, including outside attack range.
        lines[882] = lines[882].replace("!c.entered", "c.source !== u || c.riotRolled")
        lines[883] = lines[883].replace(" || !inAttackRange(u, c.target)", "") + "      c.riotRolled = true;\n"
        lines[885] = lines[885].replace("1.5)", "1, true)")
        lines[889] = """      try {
        const copy = c.status === 'freeze' ? 'cold' : c.status;
        battle.applyStatus(t, copy, copy === 'palsy' ? { value: 1, source: u } : { duration: dur, source: u });
      }
"""
        # PRTS 装备数据库/动能轰击弩. Start the CD only after a valid pick.
        lines[784] += lines[781]
        lines[781] = ""
    elif name == "kits/ops/op-clemnt.js":
        # PRTS 克莱门莎 S3. The nearest eligible tile wins. Clear marks
        # for all occupants, even if someone leaves that tile next frame.
        lines[202] = """
            const dist2 = enemy => {
              const [row, col] = tile(enemy);
              return (row - unit.y) ** 2 + (col - unit.x) ** 2;
            };
"""
        lines[204] = """
            for (const candidate of choices) {
              if (!bombard(battle, unit, candidate, m, skill)) continue;
              const [r,c] = tile(candidate);
              for (const marked of m.marks.keys()) {
                const [rr,cc] = tile(marked);
                if (rr === r && cc === c) m.marks.delete(marked);
              }
              break;
            }
"""
    return "".join(lines)


@contextmanager
def regulation_mounts(root: Path, *, boss_round: bool = False):
    """Mount the reviewed modules over the immutable engine just for one invocation."""
    with tempfile.TemporaryDirectory(prefix="stronghold-regulation-") as tmp:
        mounts = {}
        for name in _HASHES:
            relative = "server/sim/" + (name if name in {"skills.js", "constants.js"} or name.startswith(("attack/", "battle/")) else "content/" + name)
            file = Path(tmp) / name
            file.parent.mkdir(exist_ok=True, parents=True)
            try:
                file.write_text(corrected_source(name, (root / relative).read_bytes(), boss_round=boss_round), encoding="utf8")
            except OSError as exc:
                raise ValueError(f"无法加载规程战斗修正文件 {name}") from exc
            mounts[f"/engine/{relative}"] = file
        yield mounts
