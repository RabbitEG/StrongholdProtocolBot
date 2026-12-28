"""Regulation overlay for 魔王 S2 and competing attack inspiration.

Sources: https://prts.wiki/w/魔王 (过往尘埃, 明日渺远不及 and 鼓舞);
values per rank from the pinned 规程 blackboards. Line numbers refer only
to the two hash-checked upstream modules in regulation_rules.
"""

# Keep competing sources available even while suppressed. A bard can move,
# lose coverage, or end a cast between two damage packets. HP and DEF are
# different attributes and remain under the corresponding upstream kit.
_ATTACK = """
function updateInspiration(battle, src, allies, ratio) {
  const next = new Set(allies.filter(a => a !== src && a.alive && a.deployed && !a.mem.noInspire));
  const prev = src.mem.inspiredAllies ?? [];
  src.mem.inspiredAllies = next;
  for (const a of new Set([...prev, ...next])) {
    const sources = a.mem.bardAttack ??= new Map();
    if (next.has(a)) sources.set(src, ratio);
    else sources.delete(src);
    const old = a.findBuff('inspire');
    let best = null, rate = 0;
    for (const [bard, r] of sources) {
      if (!bard.alive || !bard.deployed || !bard.skill?.active) continue;
      // Equal rates: keep the existing source (unverified tie-break).
      if (r > rate || (r === rate && old?.data?.src === bard.id)) {
        best = bard; rate = r;
      }
    }
    if (!a.alive || !a.deployed || !best) {
      if (old?.data?.bard) battle.removeBuff(a, old);
      continue;
    }
    const val = best.s.atk * rate;
    if (old?.data?.src === best.id && old.data.val === val) continue;
    battle.addBuff(a, {key: 'inspire', source: best, visible: true, duration: Infinity,
      mods: {atkFinal: val}, data: {bard: true, src: best.id, ratio: rate, val}});
  }
}
"""

# Motes keep fixed angular slots while on independent cooldown. Phase zero
# points right at deployment. Coordinates use rows increasing downwards.
_ORBIT = """
          let phase = 0, radius = num(t0.range_radius, 1.15), afterCast = false;
          const reset = () => {
            phase = 0; radius = num(t0.range_radius, 1.15); afterCast = false;
            unit.mem.motes = Array(baseCnt).fill(0);
          };
          battle.on('deploy', ev => {
            if (ev.unit === unit && !ev.move) reset();
          }, {owner: unit});
          unit.mem.resetAfterCast = () => {
            afterCast = true;
            unit.mem.motes = Array(baseCnt).fill(0);
          };
          battle.on('damageApplied', ({source, target}) => {
            if (source !== unit || target.side !== 'enemy' || !skillActive(unit)) return;
            const applied = battle.applyStatus(target, 'bind', {
              source: unit, duration: num(bb.unmoveable_duration, 3)
            });
            battle.emit('cetsyrBind', {unit, target, applied});
          }, {owner: unit});
          battle.on('tick', ({dt}) => {
            if (!unit.alive || !unit.deployed) return;
            const on = skillActive(unit);
            const goal = on ? num(bb.outside_radius, 2) : afterCast ? 1 : num(t0.range_radius, 1.15);
            radius += Math.max(-0.01, Math.min(0.01, goal - radius));
            const omega = on ? num(bb.dynamic_spd, 0.9)
              : afterCast ? 1 : num(t0.dynamic_spd, 30) * Math.PI / 180;
            phase = (phase + dt * omega) % (2 * Math.PI);
            const ready = unit.mem.motes;
            for (let i = 0; i < ready.length; i++) {
              if (ready[i] > battle.time + 1e-9) continue;
              const angle = phase + i * (2 * Math.PI / ready.length);
              const x = unit.x + radius * cos(angle), y = unit.y - radius * sin(angle);
              // Of simultaneous overlaps choose the closest body, then stable id.
              let hit = null, distance = Infinity;
              for (const t of on ? battle.enemies : battle.allyUnits) {
                if (!t.alive || !t.deployed || t.hidden) continue;
                if (on) {
                  if (t.s.flags.untargetable || t.s.flags.sleep) continue;
                } else if (t === unit || t.ownerId !== unit.ownerId || t.kind !== 'op'
                           || t.findBuff('cetsyr:mote:' + unit.id)) continue;
                const d = bodyDist(t, x, y);
                if (d <= 0.4 + 1e-9 && (d < distance || (d === distance && t.id < hit.id))) {
                  hit = t; distance = d;
                }
              }
              if (!hit) continue;
              ready[i] = battle.time + cooldown();
              if (on) {
                battle.emit('cetsyrContact', {unit, target: hit, slot: i, radius});
                battle.dealDamage(unit, hit, {amount: unit.s.atk * num(bb.atk_scale, 2.2),
                  type: 'true', isSkill: true, tags: ['skill', 'mote']});
              } else {
                battle.addBuff(hit, {key: 'cetsyr:mote:' + unit.id,
                  duration: num(t0.talent_duration, 6), visible: true, source: unit});
                const heal = unit.s.atk * num(t0.heal_scale, 0);
                if (heal > 0) battle.heal(unit, hit, heal, {tags: ['talent']});
              }
              if (!unit.alive || !unit.deployed || skillActive(unit) !== on) break;
            }
            if (on && battle.enemies.some(t => t.alive && t.deployed && !t.hidden)) {
              battle.emit('cetsyrOrbit', {unit});
            }
          }, {owner: unit});
"""


def patch_cetsyr(lines):
    lines[5] = ("import { bodyDist } from '../../../body.js';\n"
                "import { sin, cos } from '../../../detmath.js';\n" + _ATTACK)
    lines[41] = """
    const inspireAttack = (battle, unit) => updateInspiration(
      battle, unit, battle.alliesInGrid(unit), num(bb['attack@atk'], 0.65));
"""
    # Replace spans in descending order so earlier coordinates remain stable.
    # The alternative branch retains the original S1/S3 pulses.
    lines[108:124] = ["          if (S2) {\n" + _ORBIT + "          } else " + lines[108]]
    lines[56:68] = ["""
            unit.mem.motes = Array(num(bb.extra_cnt, baseCnt + 3)).fill(0);
            inspireAttack(battle, unit);
""" + lines[58] + lines[59] + """
          onTick({ battle, unit }) { inspireAttack(battle, unit); },
          onEnd({ battle, unit }) {
            updateInspiration(battle, unit, [], 0);
            unit.mem.resetAfterCast();
          },
"""]


def patch_skadi_inspiration(lines):
    lines[41] += _ATTACK
    lines[63] = """
  const refreshAttack = ({battle, unit}) => updateInspiration(
    battle, unit, covered(battle, unit, seaborns(battle, unit)), num(bb.atk));
  const stopAttack = ({battle, unit}) => updateInspiration(battle, unit, [], 0);
""" + lines[63]
    lines[75] = lines[75].replace("kind: 'toggle'", "kind: 'toggle', onStart: refreshAttack, onTick: refreshAttack, onEnd: stopAttack")
    lines[81] = "      onTick: refreshAttack,\n" + lines[81] + "        refreshAttack({battle, unit});\n"
    lines[89] += "        stopAttack({battle, unit});\n"
    lines[122] = lines[123] = ""
    lines[138] = "            const vd = unit.s.def * num(bb.def);\n"
    lines[139] = lines[139].replace("inspire(battle, a, va, unit); ", "")
