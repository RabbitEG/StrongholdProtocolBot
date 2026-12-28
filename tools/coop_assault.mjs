// Existing co-op boards, one boss round. Use the real Match runner and both shared pools.
import { PHASE } from '/engine/shared/constants.js';
import { TICK } from '/engine/server/sim/constants.js';
import { bossFieldPlacement, hiddenEligible } from '/engine/server/match/finalAssault.js';

const same = (a, b) => JSON.stringify(a) === JSON.stringify(b);
const title = s => s.replace(/^假想敌[：:]/, '').replace(/[“”]/g, '');

function observe(m, check, seed, settled) {
  const participants = m.alivePlayers(), dt = m.fields[0].battle.dt;
  const pool = m.bossPool, runner = m.runner;
  const result = {seed, fields: [], unassigned: 0, overtime: 0, countdown: null, kill_tick: null};
  const damage = pool.damage.bind(pool);
  pool.damage = (pid, n) => {
    const dealt = damage(pid, n);
    if (pid == null) result.unassigned += dealt;
    if (pool.hp === 0) result.kill_tick ??= runner.ticks;
    return dealt;
  };
  for (const f of m.fields) {
    const row = {players: f.players.join(''), damage: 0, loss: 0, leaks: 0, effects: 0};
    result.fields.push(row);
    const step = f.battle.step.bind(f.battle);
    // Only count actual HP changes, including a last overkill hit or LP clamped to zero.
    let before;
    const onDrain = key => () => {
      row[key] += before - m.teamLp;
      before = m.teamLp;
    };
    f.battle.on('enemyLeak', onDrain('leaks'), {priority: -1001, owner: 'meter'});
    f.battle.on('lpLoss', onDrain('effects'), {priority: -1001, owner: 'meter'});
    f.battle.step = () => {
      const hp = pool.hp, lp = m.teamLp;
      before = lp;
      const value = step();
      row.damage += hp - pool.hp;
      row.loss += lp - m.teamLp;
      return value;
    };
  }
  const tick = m._bossTick;
  m._bossTick = function(r) {
    const lp = this.teamLp;
    tick.call(this, r);
    result.overtime += lp - this.teamLp;
    if (r.ticks === Math.round(this.bossOvertimeStartReal * this.gd.combatTimeScale / dt))
      result.countdown = {hp: pool.hp, life: this.teamLp};
  };
  check(m.sched.runUntil(() => m.runner === null, {maxSteps: 20000}) && runner.done &&
    runner.time === runner.ticks * dt && !runner.crashes && !m.errorCount && m.lastResults.size === participants.length &&
    participants.every(ps => m.lastResults.has(ps.playerId) && !m.lastResults.get(ps.playerId).synthetic) && (pool.hp === 0 || m.teamLp === 0),
    '领袖战未正常结算，未采用样本');
  m._bossTick = tick;
  result.ticks = runner.ticks;
  result.hp = pool.hp;
  result.life = m.teamLp;
  result.won = pool.hp === 0;
  result.personal = Object.fromEntries(participants.map(ps => [ps.playerId, pool.byPlayer.get(ps.playerId) ?? 0]));
  if (m.round === m.gd.bossRound) {
    if (settled) result.settled = settled();
    result.hidden = result.won && hiddenEligible(m.gd, {layerSum: m.hiddenLayerSum, teamLp: result.life});
    check(m.sched.runUntil(() => m.hiddenReached || m.ended, {maxSteps: 100}) &&
      !!m.hiddenReached === result.hidden && !m.errorCount, '隐秘核心资格与结算不符');
  }
  return result;
}

function layerState(m, active = null) {
  return Object.fromEntries(m.alivePlayers().map(ps => [ps.playerId, Object.fromEntries(
    Object.entries(ps.bonds).filter(([,r]) => active === null ? r.active || r.layers :
      active ? r.active : !r.active && r.layers).map(([id,r]) => [m.gd.bond(id).name, r.layers])
  )]));
}

// Match owns the transition, including the new draw, onRoundStart and onPrepStart.
// The default room locks the loadout. Never reconstruct a fresh hidden match here.
function playHidden(m, check, seed, future, roster, previous) {
  check(m.sched.runUntil(() => m.ended || m.phase === PHASE.PREP, {maxSteps: 1000}) &&
    !m.ended && !m.errorCount && m.round === m.gd.hiddenRound && m.hiddenReached &&
    m.hiddenBossId === future.boss_id && m.order.every(p => !p.tempLayers), '未正常进入隐秘核心休整');
  const start = layerState(m);
  m.endPrep();
  const pairs = m.bossPairs.map(g => g.join(''));
  check(m.teamLp === previous.life && m.bossPool.hp === m.bossPool.maxHp &&
    same(m.fields.map(f => f.players.join('')), pairs) && same(roster, deployed(m)),
    '跨轮阵容、装备、技能或生命变化，未按原盘续战');
  const scene = {...future, stage_id: m.stageId, pairs, waves: m.bossWaves.map(w => w.wave.templateId),
    team_lp: m.teamLp, max_hp: m.bossPool.maxHp, start, active: layerState(m, true), inactive: layerState(m, false)};
  scene.sample = observe(m, check, seed);
  check(m.sched.runUntil(() => m.ended, {maxSteps: 1000}) && !m.errorCount && m.outcome.hiddenReached &&
    m.outcome.hiddenCleared === scene.sample.won, '通关记录与隐秘核心血量不符');
  scene.cleared = m.outcome.hiddenCleared;
  return scene;
}

function deployed(m) {
  return m.alivePlayers().map(p => p.battleInput().units.map(u =>
    [u.uid, u.chessId, u.row, u.col, u.dir, u.skillIndex, u.moduleId, [...u.items]]));
}

function selectBoss(gd, round, target, check) {
  const allowed = Object.keys(gd.roundCfg(round).bossTemplates);
  const id = allowed.find(k => k === target || title(gd.boss(k).name) === title(target));
  check(id, '本轮领袖请填' + allowed.map(k => title(gd.boss(k).name)).join('、'));
  return id;
}

export function runAssault(input, context) {
  const {withRound, prepare, prepareHand, check} = context;
  if (input.pairings) {
    check(input.targets.length === 1 && !input.pairs && input.pairings.length > 0 &&
      input.pairings.length * input.plans.length * input.trials * input.pairings[0].length <= 24,
      '同批试打的配对数、方案数或领袖数不符');
    return {encounters: input.pairings.flatMap(pairs =>
      runAssault({...input, pairings: null, pairs}, context).encounters)};
  }
  function play(target, plan, seed) {
    return withRound(seed, (m, ids) => {
      const gd = m.gd, hidden = m.round === gd.hiddenRound;
      // Bot rules use the leader clock for this match instance only.
      Object.defineProperty(gd, 'combatTimeScale', {value: input.speed});
      const id = selectBoss(gd, m.round, target, check);
      if (hidden) m.hiddenBossId = id;
      else m.bossId = id;
      let future;
      if (input.continue_to) {
        const next = Object.keys(gd.roundCfg(gd.hiddenRound).bossTemplates)
          .find(k => k === input.continue_to || title(gd.boss(k).name) === title(input.continue_to));
        check(!hidden && next, '续战请填一位隐秘核心名或全部');
        m.hiddenBossId = next;
        future = {boss: gd.boss(next).name, boss_id: next};
      }
      if (input.pairs) {
        m.bossPairs = input.pairs.map(pair => [...pair]);
        m.bossPairsRound = m.round;
      }
      m._planBossWaves();
      const pairs = m.bossPairs.map(g => g.join(''));
      check(!input.pairs || same(input.pairs, pairs), '领袖战配对或左右侧与输入不符');
      const boards = {}, active = {}, inactive = {};
      for (const ps of m.order) {
        const k = ps.playerId;
        ps.lp = input.life[k];
        boards[k] = prepare(ps, plan[k], ids);
        if (plan.hands?.[k]?.length) prepareHand(ps, plan.hands[k], ids);
        for (const [name, amount] of Object.entries(input.layers[k] ?? {})) {
          const bond = gd.bondIds.find(b => gd.bond(b).name === name);
          check(bond && !gd.bond(bond).noStack, name + '无法叠层，请核对盟约全名');
          ps.layers[bond] = amount;
        }
        ps.recompute();
      }
      if (hidden) {
        m._openTeamLp();
        m.teamLp = input.team_lp;
      }
      m.seed = seed;
      m.endPrep();
      check(m.teamLp === input.team_lp && m.bossPool.hp === m.bossPool.maxHp &&
        same(m.fields.map(f => f.players.join('')), pairs) && m.bossOvertimeStartReal === input.countdown &&
        TICK === 1 / input.fps && gd.bossOvertimeDrainReal === 1, '领袖战开局条件不符');
      for (const ps of m.order) {
        const k = ps.playerId, group = pairs.find(g => g.includes(k));
        const side = group[0] === k ? 'L' : 'R';
        const actual = ps.battleInput().units;
        check(actual.length === boards[k].length, '准备结束时实际人数变化，请核对');
        for (const u of boards[k]) {
          check(actual.some(v => gd.chess(v.chessId).name === u.name && !!gd.chess(v.chessId).isGolden === u.elite &&
            v.row === u.row && v.col === u.col && v.dir === u.dir && v.skillIndex + 1 === u.skill &&
            (v.moduleId ?? null) === u.module && same(v.items, u.itemIds)), u.name + '准备结束后条件变化，请核对');
          u.field = bossFieldPlacement(side, u.row, u.col, u.dir);
          delete u.itemIds;
        }
        active[k] = {};
        inactive[k] = {};
        for (const [b, rec] of Object.entries(ps.bonds)) {
          if (rec.active) active[k][gd.bond(b).name] = rec.layers;
          else if (rec.layers) inactive[k][gd.bond(b).name] = rec.layers;
        }
      }
      const scene = {stage: m.stage.name, stage_id: m.stageId, boss: gd.boss(id).name, boss_id: id, pairs,
        waves: m.bossWaves.map(w => w.wave.templateId), max_hp: m.bossPool.maxHp};
      const layers = {active, inactive};
      if (!hidden) {
        check(m.hiddenBossId && gd.hiddenCore.difficulties.includes(gd.difficulty), '本场没有隐秘核心条件');
        scene.required = {layers: gd.hiddenCore.multi + 1, life: gd.hiddenCore.minTeamLpExclusive + 1};
        layers.eligible_layers = m.hiddenLayerSum;
      }
      const roster = future && deployed(m);
      const sample = observe(m, check, seed, future && (() => layerState(m)));
      if (future) {
        scene.future = future;
        sample.followup = sample.hidden ? playHidden(m, check, seed, future, roster, sample) : null;
      }
      return {scene, layout: {boards, ...layers}, sample};
    });
  }

  return {encounters: input.targets.map(target => {
    let scene;
    const plans = input.plans.map(plan => {
      let layout;
      const samples = [];
      for (let i = 0; i < input.trials; i++) {
        const run = play(target, plan, input.seed + i);
        scene ??= run.scene;
        layout ??= run.layout;
        check(same(run.scene, scene) && same(run.layout, layout), '配对、波次、站位或开战条件变化，未合并样本');
        samples.push(run.sample);
      }
      return {label: plan.label, ...layout, ...(plan.hands ? {hands: plan.hands} : {}), samples};
    });
    return {...scene, plans};
  })};
}

// R13 uses the ordinary simulation and runner. Only the next fight uses the
// leader clock. Both Battle and FieldRunner close over their module's TICK,
// so switch their entry points together, leaving the live Match in charge.
export async function afterDefense(input, raw, check) {
  const {Battle} = await import('/boss/server/sim/Battle.js');
  const {MatchBoss} = await import('/boss/server/match/match/bossRounds.js');
  const {setData} = await import('/boss/server/data.js');
  const {setGameData} = await import('/boss/server/sim/content/support/index.js');
  setData(raw);
  setGameData(raw);
  const settings = input.final_assault;
  return (m, seed) => {
    const gd = m.gd, id = selectBoss(gd, gd.bossRound, input.continue_to, check);
    check(m.round + 1 === gd.bossRound && m.fields.every(f => f.battle.dt === 1 / settings.normal_fps)
      && TICK === 1 / settings.normal_fps, '须从最后一轮普通战接领袖战');
    const before = deployed(m);
    return () => {
      const alive = m.alivePlayers();
      const life = Object.fromEntries(alive.map(p => [p.playerId, p.lp]));
      const settled = layerState(m);
      const roster = before.filter((_, i) => m.order[i].alive);
      m.bossId = id;
      if (input.pairs) m.bossPairs = input.pairs.map(pair => [...pair]);
      Object.defineProperty(gd, 'combatTimeScale', {value: settings.speed});
      m.BattleClass = Battle;
      m.startFinalAssault = MatchBoss.prototype.startFinalAssault;
      check(m.sched.runUntil(() => m.ended || m.phase === PHASE.PREP, {maxSteps: 1000}) &&
        !m.errorCount, '守线后未正常结算');
      if (!alive.length) {
        check(m.ended && m.outcome.reason === 'eliminated', '全员出局后流程不符');
        return null;
      }
      check(!m.ended && m.round === gd.bossRound && m.bossId === id && m.hiddenBossId &&
        gd.hiddenCore.difficulties.includes(gd.difficulty) && alive.every(p => p.alive && !p.tempLayers),
        '守线后未正常进入领袖战休整');
      const start = layerState(m);
      m.endPrep();
      const pairs = m.bossPairs.map(g => g.join(''));
      check(same(roster, deployed(m)) && m.teamLp === Object.values(life).reduce((s,n) => s+n, 0) &&
        same(m.fields.map(f => f.players.join('')), pairs) && m.bossPool.hp === m.bossPool.maxHp &&
        m.bossOvertimeStartReal === settings.countdown && gd.bossOvertimeDrainReal === 1 &&
        m.fields.every(f => f.battle.dt === 1 / settings.fps), '转场时阵容、装备、生命或领袖时钟与原盘续战条件不符');
      const scene = {boss: gd.boss(id).name, boss_id: id, stage_id: m.stageId, pairs,
        waves: m.bossWaves.map(w => w.wave.templateId), max_hp: m.bossPool.maxHp, life, team_lp: m.teamLp,
        settled, start, active: layerState(m, true), inactive: layerState(m, false), eligible_layers: m.hiddenLayerSum,
        required: {layers: gd.hiddenCore.multi + 1, life: gd.hiddenCore.minTeamLpExclusive + 1}};
      scene.sample = observe(m, check, seed);
      return scene;
    };
  };
}
