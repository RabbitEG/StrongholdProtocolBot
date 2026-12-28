// Stop at the actual round-14 eligibility snapshot. Never start a battle here.
import { hiddenEligible } from '/engine/server/match/finalAssault.js';

function snapshot(ps) {
  const active = {}, inactive = {};
  for (const [id, state] of Object.entries(ps.bonds)) {
    const name = ps.gd.bond(id).name;
    if (state.active) active[name] = state.layers;
    else if (state.layers) inactive[name] = state.layers;
  }
  return {active, inactive};
}

export function planHidden(input, {withRound, prepare, prepareHand, check}) {
  let scene;
  const attempt = (move) => withRound(input.wave_seed, (m, ids) => {
    const gd = m.gd;
    check(!gd.isSolo && m.round === gd.bossRound && gd.hiddenCore.difficulties.includes(gd.difficulty),
      '本场不满足联合终极领袖轮条件');
    const required = {layers: gd.hiddenCore.multi + 1, life: gd.hiddenCore.minTeamLpExclusive + 1};
    scene ??= {stage: m.stage.name, stage_id: m.stageId, required};
    check(scene.stage_id === m.stageId, '换人前后地图不一致');
    // Match.deployFieldOf reads the planned groups, not the round number.
    // No boss combat is started. The template only establishes the deployment field.
    m.bossId = Object.keys(gd.roundCfg(m.round).bossTemplates)[0];
    m.bossPairs = input.pairs.map(pair => [...pair]);
    m.bossPairsRound = m.round;
    m._planBossWaves();
    check(m.order.every(ps => {
      const group = input.pairs.find(pair => pair.includes(ps.playerId));
      return m.deployFieldOf(ps) === (group[0] === ps.playerId ? 'bossL' : 'bossR');
    }), '领袖配对或左右场地与给定座次不符');
    const boards = {}, hands = {}, before = {}, after = {};
    for (const ps of m.order) {
      const k = ps.playerId;
      boards[k] = prepare(ps, input.boards[k], ids);
      hands[k] = prepareHand(ps, input.hands[k], ids);
      for (const [name, value] of Object.entries(input.layers[k] ?? {})) {
        const id = gd.bondIds.find(b => gd.bond(b).name === name);
        check(id && !gd.bond(id).noStack, name + '无法叠层，请核对盟约全名');
        ps.layers[id] = value;
      }
      ps.recompute();
    }
    if (move) {
      const {side, out, enter} = move, ps = m.order.find(p => p.playerId === side);
      const {piece} = hands[side].find(p => p.u.name === enter);
      const target = boards[side].find(u => u.name === out);
      const {row, col, dir} = target, key = row + ',' + col;
      const off = ps.board.get(key), index = ps.hand.indexOf(piece);
      check(index >= 0 && off && gd.chess(off.id).name === out, '替补或要换下的人与原盘不符');
      if (!ps._legal(piece, row, col)) return {move, blocked: '替补不能站在原格'};
      check(ps.move(piece.uid, {area: 'board', row, col}, dir).ok && ps.board.get(key) === piece &&
        ps.hand[index] === off, '手牌换人未按原格完成');
    }
    const placements = new Map();
    for (const ps of m.order) {
      const k = ps.playerId;
      before[k] = snapshot(ps);
      placements.set(ps, [...ps.board.entries(), ...ps.hand.map((p, i) => [i,p])]
        .filter(([,p]) => p?.kind === 'chess')
        .map(([pos,p]) => [pos, p.uid, p.id, p.items.map(i => i.id).join(',')]));
    }
    let seen = false;
    m.startFinalAssault = hidden => { seen = !hidden; };
    m.endPrep();
    check(seen && !m.errorCount, '未进入联合终极领袖轮');
    for (const ps of m.order) {
      after[ps.playerId] = snapshot(ps);
      for (const [pos, uid, id, items] of placements.get(ps)) {
        const p = typeof pos === 'number' ? ps.hand[pos] : ps.board.get(pos);
        check(p?.uid === uid && p.id === id && p.items.map(i => i.id).join(',') === items,
          '准备结束时阵容、手牌或装备发生变化，无法按给定棋盘比较');
      }
    }
    const total = m.hiddenLayerSum + (input.other_layers ?? 0);
    const enough = hiddenEligible(gd, {layerSum: total, teamLp: required.life});
    check(enough === (total >= required.layers) &&
      !hiddenEligible(gd, {layerSum: total, teamLp: required.life - 1}), '隐秘核心门槛与引擎不符');
    if (!move) {
      for (const units of Object.values(boards)) for (const u of units) delete u.itemIds;
      scene.boards = boards;
    }
    return {move, before, after, total, enough};
  });
  const baseline = attempt(null);
  const choices = input.moves.map(attempt);
  return {...scene, baseline, choices};
}
