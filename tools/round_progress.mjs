// One existing co-op board. No partner, rescue, purchases or draft choices are simulated.
export function runProgress(input, {withRound, prepare, check, PHASE}) {
  let scene;
  function play(plan, seed) {
    return withRound(seed, (m, ids, ctx) => {
      scene ??= ctx;
      check(JSON.stringify(scene) === JSON.stringify(ctx), '地图或波次变化，未采用样本');
      const ps = m.order[0], gd = m.gd;
      const bond = name => {
        const id = gd.bondIds.find(k => gd.bond(k).name === name);
        check(id && !gd.bond(id).noStack, name + '没有可核对的叠层记录，请用可叠层盟约全名');
        return id;
      };
      const id = bond(input.bond);
      const value = () => ps.layers[id] ?? 0;
      ps.lp = input.life;
      // Start with an existing board. Placing it must not repeat acquisition effects.
      const board = prepare(ps, plan.units, ids);
      for (const [name, amount] of Object.entries(input.layers)) ps.layers[bond(name)] = amount;
      ps.recompute();
      const initial = value();
      const active = !!ps.bonds[id].active;
      check(initial === (input.layers[input.bond] ?? 0), '战前层数与已给条件不符');
      m.seed = seed;
      m.endPrep();
      const ready = value();
      const field = ps.battleInput().units;
      check(field.length === board.length && field.every(u => board.some(v =>
        gd.chess(u.chessId).name === v.name && u.row === v.row && u.col === v.col && u.dir === v.dir &&
        u.skillIndex + 1 === v.skill && (u.moduleId ?? null) === v.module && JSON.stringify(u.items) === JSON.stringify(v.itemIds))),
        '休整结束时实际阵容变化，请核对条件');
      for (const u of board) delete u.itemIds;
      m.sched.runUntil(() => m.phase === PHASE.SETTLE, {maxSteps: 20000});
      const r = m.lastResults.get(ps.playerId);
      check(m.phase === PHASE.SETTLE && r && !m.errorCount && !m.uniteResultView &&
        Array.isArray(r.unitsEnd) && Array.isArray(r.leaked) && !ps.pendingLayerGains,
        '本路未正常结算，未采用样本');
      const battle = r.layerGains?.[id] ?? 0;
      const temporary = r.tempLayerGains?.[id] ?? 0;
      const settled = value();
      const leaks = r.leaked.filter(l => l && l.counted !== false).length;
      const loss = ps.stats.lpLost;
      check(leaks === ps.stats.leaks && loss === Math.min(leaks, ctx.cap) &&
        ps.lp === Math.max(0, input.life - loss) && ps.alive === (ps.lp > 0), '缺少本路结算或生命记录');
      const sample = {seed, active, initial, ready, battle, temporary, settled, leaks, loss, life: ps.lp,
        round_start: null, next: null, next_active: null};
      if (ps.alive) {
        // Keep the own-field balance until onPrepStart. No optional card or strategy is picked.
        check(temporary === (ps.tempLayers?.[id] ?? 0), '临时层与结算记录不符');
        m._startRoundAfterOffers(input.round_no + 1);
        sample.round_start = value();
        m.enterPrep();
        check(m.phase === PHASE.PREP && !ps.tempLayers && !m.errorCount, '下轮休整未正常开始');
        sample.next = value();
        sample.next_active = !!ps.bonds[id].active;
      }
      return {sample, board};
    });
  }
  const plans = input.plans.map(plan => {
    let board;
    const samples = [];
    for (let i = 0; i < input.trials; i++) {
      const run = play(plan, input.seed + i);
      board ??= run.board;
      check(JSON.stringify(board) === JSON.stringify(run.board), '同方案的上场条件不一致');
      samples.push(run.sample);
    }
    return {label: plan.label, board, samples};
  });
  return {...scene, plans};
}
