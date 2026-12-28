"""Current regulation only. Called after the upstream sources pass digest checks.

PRTS 盟约报告 / 叙拉古 and 随机数 / 伪随机分布. Buff and immunity transitions
belong to each operator. Only the failure counter belongs to the battle.
"""


def patch_siracusa(lines: list[str]) -> None:
    if "installSiracusa" not in lines[614] or "prdConstant" not in lines[630]:
        raise ValueError("叙拉古规则与锁定引擎不符")
    # The simulator also uses flags for internal bookkeeping. Exclude e.g.
    # hit counters and display-only buffs. Duration alone isn't a transition.
    lines[614] = """
const siraFlags = [
  'stun','freeze','sleep','silence','disarm','stealth','invulnerable','unblockable',
  'levitate','fear','cold','reveal','bind','noHeal','untargetable','noMove','noSp',
  'noBlock','tremble','attract','float','noDisplace','isolated','camou','liftoff',
  'selfBound','exile','groundbind'
];
function observeStealth(battle, unit, end) {
  let hidden = true, mask = 0, immunity = '';
  unit.mem.siraStealthEnd = Infinity;
  unit.mem.observeSira = () => {
    if (!unit.alive || !unit.deployed) return;
    const flags = unit.s.flags;
    if (flags.stealth) {
      hidden = true;
      unit.mem.siraStealthEnd = Infinity;
      return;
    }
    // A status change cannot revive a window that has already elapsed.
    if (!hidden && battle.time > unit.mem.siraStealthEnd + end + 1e-9) return;
    let next = 0;
    for (let i = 0; i < siraFlags.length; i++) if (flags[siraFlags[i]]) next |= 1 << i;
    if (unit.findBuff('palsy')) next |= 1 << siraFlags.length;
    const current = unit.def?.immune;
    const cc = unit.mem.siraProtection?.some(rule => !rule.scope.disposed && unit.hpRatio > rule.threshold);
    const key = (current?.size ? [...current].sort().join('|') : '') + (cc ? '/cc' : '');
    if (hidden || mask !== next || immunity !== key) {
      unit.mem.siraStealthEnd = battle.time;
      mask = next;
      immunity = key;
      hidden = false;
    }
  };
}
""" + lines[614]
    lines[603] += "  if (damageAttackType(dmg) !== 'NORMAL' || isHpLoss(dmg)) return false;\n"
    # Capture the actual end of *all* stealth, including multiple overlapping sources.
    lines[625] = ""
    lines[626] = ""
    lines[627] = lines[627].replace(", onExpire: off, onRemove: off", "") + (
        "    observeStealth(battle, unit, end);\n"
    )
    lines[630] = """  const c = 0.00139;
  battle.on('tick', () => {
    for (const u of members) u.mem.observeSira?.();
  });
"""
    lines[632] = "  const st = S.battleStore(battle, 'siracusa:normal:failures', () => ({ n: 0 }));\n"
    lines[636] = "    u.mem.observeSira?.();\n" + lines[636]
    lines[639] = """    const success = battle.rng() < Math.min(1, c * st.n);
    battle.emit('siracusaRoll', { unit: u, target: t, success });
    if (!success) return;
"""
