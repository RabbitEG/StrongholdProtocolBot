import { buffParams, effectRecord } from '/engine/server/sim/content/support/index.js';
import { SharedPool, bannedChessForBonds } from '/engine/server/match/pool.js';

// A single regular co-op field. Observe the engine's own deployment checks and leak ledger.
// Only observe the original board on request. Goal arrivals and timeouts share
// this ledger, while enemyLeak fires for arrivals only, after the unit leaves.
function observeLeaks(battle, ps, names, time, check) {
  const events = [], losses = new WeakMap();
  battle.on('hpChanged', ({target, credit, delta, kind}) => {
    if (target.side !== 'enemy' || !(delta < 0) || credit?.side !== 'ally') return;
    const prior = losses.get(target);
    losses.set(target, {count: (prior?.count ?? 0) + 1, at: time(battle.time),
      name: credit.name, kind, removed: -delta});
  }, {priority: Number.MAX_SAFE_INTEGER});
  const record = battle._recordLeak;
  battle._recordLeak = function(enemy, timeout) {
    const ledger = this._pp(ps.playerId).leaked, n = ledger.length;
    const value = record.call(this, enemy, timeout);
    check(ledger.length === n + 1 && ledger[n].enemyKey === enemy.defId, '漏怪目标与记账顺序不符');
    if (ledger[n].counted !== false) {
      const last = losses.get(enemy);
      check(enemy.alive && Number.isFinite(enemy.hp) && enemy.hp > 0 && enemy.s.maxHp > 0,
        '无法核实漏怪当时的状态');
      events.push({id: enemy.id, enemy: enemy.name, key: enemy.defId, at: time(this.time),
        cause: timeout ? 'timeout' : 'goal', hp: enemy.hp, max_hp: enemy.s.maxHp,
        down: this.allyUnits.filter(u => names.has(u.uid) && this.isDown(u)).map(u => names.get(u.uid)),
        last: last ? {...last, equivalent: Math.ceil(enemy.hp / last.removed)} : null});
    }
    return value;
  };
  return events;
}

export function trace(battle, ps, check, review) {
  const names = new Map([...ps.board.values()].filter(p => p.kind === 'chess').map(p => [p.uid, ps.gd.chess(p.id).name]));
  const active = new Map(), exits = [];
  const count = () => battle._pp(ps.playerId).leaked.filter(x => x && x.counted !== false).length;
  const time = value => Math.round(value * 1000) / 1000;

  const events = review && observeLeaks(battle, ps, names, time, check);
  function close(unit, returned) {
    const row = active.get(unit);
    if (!row) return;
    row.returned = returned ? time(battle.time) : null;
    row.leaks_during = count() - row.before;
    row.wait_dp = time(row.waitTicks * battle.dt);
    delete row.before;
    delete row.waitTicks;
    active.delete(unit);
  }
  battle.on('death', ({unit, reason}) => {
    if (unit.kind !== 'op' || unit.ownerId !== ps.playerId || !names.has(unit.uid) || !battle.isDown(unit)) return;
    const row = {name: names.get(unit.uid), reason, left: time(battle.time), ready: time(unit.respawnAt),
      waitTicks: 0, before: count()};
    active.set(unit, row);
    exits.push(row);
  });
  battle.on('deploy', ({unit}) => close(unit, true));
  // tick fires after the automatic redeploy pass, before advancing the battle clock.
  // Observe the payable cost with its actual multiplier, not the HUD's base-cost estimate.
  battle.on('tick', () => {
    for (const [u, row] of active) {
      if (!battle.isDown(u)) continue;
      row.ready = time(u.respawnAt);
      if (battle.time + 1e-9 < u.respawnAt) continue;
      const dp = battle.getPlayer(u.ownerId).dp;
      const cost = u.base.cost * u.s.costMul;
      if (dp + 1e-9 < cost) {
        row.waitTicks++;
        row.first_shortage ??= {at: time(battle.time), dp: time(dp), cost: time(cost)};
      }
    }
  });
  const limit = Math.ceil(battle.timeLimit / battle.dt) + 2;
  for (let frame = 0; !battle.finished && frame < limit; frame++) battle.step();
  check(battle.finished && !battle.errorCount && battle.reason !== 'forced', '本路模拟未正常完成');
  for (const u of active.keys()) close(u, false);
  const p = battle.result().perPlayer[ps.playerId];
  check(p && !battle.result().synthetic && p.leaked.filter(l => l && l.counted !== false).length === count(),
    '本路漏怪记录不完整');
  if (events) {
    const keys = p.leaked.filter(l => l && l.counted !== false).map(l => l.enemyKey);
    check(events.length === keys.length && events.every((e,i) => e.key === keys[i]), '复盘与本路结算不符');
  }
  return {...(events ? {events} : {}), leaks: count(), perfect: p.perfect !== false && count() === 0, seconds: time(battle.time), exits};
}

// Recreate the shown row and the owner's state, then let Match charge the
// actual price, acquire the card, apply onGain and deploy it on this tile.
function shopTurn(match, ps, ids, board, choice, input, check) {
  const gd = match.gd;
  match.disabledBonds = input.bans.map(n => gd.bondIds.find(k => gd.bond(k).name === n));
  check(match.disabledBonds.every(Boolean), '本局禁用名称不符');
  match.bannedChess = bannedChessForBonds(gd, match.disabledBonds, [...gd.modeInactiveBonds]);
  match.pool = new SharedPool(gd, {banned: match.bannedChess});
  for (const u of board) {
    const id = ids.get(u.name);
    if (match.pool.has(id)) match.pool.take(id, u.elite ? gd.goldenCopies : 1, {overdraw: true});
  }
  // The player has already collected prior milestones. Without their counters
  // the first buy can grant old rewards and merge away worn equipment.
  for (const [id, key, counter] of [
    ['kjeragShip', 'bond_layer_added_reward_equip', 'bond:kjerag:ice'],
    ['victoriaShip', 'bond_layer_added_reward_equip', 'bond:victoria:hammers'],
    ['visiShip', 'bond_layer_gain_coin', 'bondaddon:visi:paid']
  ]) {
    const rec = gd.bond(id);
    const buff = buffParams(rec, key) ?? buffParams(effectRecord(rec.effectId), key);
    check(buff?.layer > 0, '既有层数奖励周期不符');
    ps.counters[counter] = Math.floor((ps.layers[id] ?? 0) / buff.layer);
  }
  const discount = buffParams(gd.bond('visiShip'), 'bond_goods_disc_tier2');
  check(discount?.layer_list, '远见折扣档位不符');
  ps.counters['bondaddon:visi:disc'] = discount.layer_list.split(',').filter(k => (ps.layers.visiShip ?? 0) >= +k).length;
  ps.shop.level = input.level;
  ps.funds = input.budget;
  ps.shop.slots = input.offers.map(offer => {
    const id = ids.get(offer.name);
    check(id && !match.chessExcluded(gd.chess(id)) && gd.tierOf(id) <= input.level,
      '普通商店没有这位候选，请核对本数和禁用');
    return {id, kind: 'chess', basePrice: gd.chessPrice(id), frozen: false, sold: false};
  });
  ps.recompute();
  const prices = ps.shop.slots.map(slot => ps.priceOf(slot));
  if (!choice) return {prices, purchase:null};
  const before = new Set(ps.itemCards().map(p => p.uid));
  const idx = input.offers.findIndex(v => v.name === choice.name);
  const offer = input.offers[idx];
  check(offer && ps.buy(idx).ok && ps.shop.slots[idx].sold, '无法实际买入' + choice.name);
  const base = ids.get(choice.name);
  const piece = ps.hand.find(p => p?.kind === 'chess' && p.id === base);
  check(piece && ps.move(piece.uid, {area:'board', row:choice.row, col:choice.col}, choice.dir).ok,
    choice.name + '买入后无法落在指定空格');
  const rule = input.lineup_skills[choice.name];
  const cores = Object.keys(ps.bonds).filter(k => gd.bond(k)?.isCore && ps.bonds[k].active).length;
  const skill = offer.skill ?? (rule && (cores >= 2 ? rule.multiple : rule.single));
  if (skill != null) check(ps.setLoadout({[base]: {skill: skill - 1}}, undefined, {merge: true}), '新人技能不可用');
  const field = ps.battleInput().units;
  const actor = field.find(u => u.uid === piece.uid);
  check(actor && !actor.diy && !actor.standIn && actor.chessId === base && !actor.items.length &&
    actor.row === choice.row && actor.col === choice.col && actor.dir === choice.dir &&
    Number.isInteger(actor.skillIndex) && (skill == null || skill === actor.skillIndex + 1), '新人的上场信息不符');
  const unit = {...choice, auto:false, elite:false, skill:actor.skillIndex + 1, module:actor.moduleId ?? null};
  board.push({...unit, itemIds:[]});
  // Auto-merges with existing equipment can remove worn items. Do not put
  // them back on, nor equip new gifts on the player's behalf.
  const removed = [];
  for (const u of board) {
    const current = field.find(v => gd.chess(v.chessId).name === u.name);
    check(current && current.items.every(id => u.itemIds.includes(id)), '有额外装备变化，无法复原棋盘');
    if (current.items.length !== u.itemIds.length) {
      const rest = [...current.items], worn = [];
      for (let i = 0; i < u.itemIds.length; i++) {
        if (rest.length && rest[0] === u.itemIds[i]) { rest.shift(); worn.push(u.items[i]); }
        else removed.push([u.name, u.items[i]]);
      }
      check(!rest.length, '原装备顺序改变');
      u.itemIds = [...current.items];
      u.items = worn;
    }
  }
  const layers = Object.fromEntries(Object.entries(ps.layers).filter(([, v]) => v).map(([k, v]) => [gd.bond(k).name, v]));
  const gifts = ps.itemCards().filter(item => !before.has(item.uid)).map(item => {
    const r = gd.item(item.id);
    return (r.isGolden && r.baseId !== r.id ? '金' : '') + r.name;
  });
  return {prices, purchase:{unit, layers, gifts, removed, cash:ps.funds}};
}

// A round's announced special can be missing from the actual spawn actions.
// Compare the enemies that really spawn, and never count a repeated roster twice.
function roster(match, seed) {
  const totals = new Map();
  for (const s of match.wave.spawns) {
    totals.set(s.enemyKey, (totals.get(s.enemyKey) ?? 0) + s.count);
  }
  const {gd, wave} = match;
  const foes = [...totals].map(([key, count]) => ({key, count, name: gd.enemy(key)?.name ?? key}));
  const picked = totals.has(wave.pick?.key);
  const kind = picked ? gd.factions.types[wave.pick.type]?.name?.split('·').at(-1) : null;
  return {wave_seed: seed, template: wave.templateId, seconds: wave.timeLimit, foes,
    kind, featured: picked ? gd.enemy(wave.pick.key)?.name ?? wave.pick.key : null};
}

function findWaves(input, withRound, check) {
  const {kinds, seeds, count} = input.find_waves;
  const seen = new Set();
  const waves = [];
  const candidates = seeds ?? Array.from({length: 96}, (_, i) => i + 1);
  for (const seed of candidates) {
    const scene = withRound(input.seed, match => {
      check(!match.errorCount, '无法核对普通轮出怪');
      return {...roster(match, seed), map: Number(match.stageId.split('_m').at(-1))};
    }, seed);
    if (kinds && (!kinds.includes(scene.kind) || waves.some(w => w.kind === scene.kind))) continue;
    const key = JSON.stringify(scene.foes.map(f => [f.key, f.count]).sort());
    if (seen.has(key)) {
      check(!seeds, '波次种子' + seed + '与之前的实际出怪种类和数量相同，请换一个种子。');
      continue;
    }
    seen.add(key);
    waves.push(scene);
    if (waves.length === count) break;
  }
  if (kinds) {
    const missing = kinds.filter(k => !waves.some(w => w.kind === k));
    check(!missing.length, '本轮种子1至96没找到实际出场的' + missing.join('、') + '特训敌人。可改为按实际出怪选几波。');
    waves.sort((a,b) => kinds.indexOf(a.kind) - kinds.indexOf(b.kind));
  }
  check(waves.length === count, '没有找到足够多的不同来敌，请减少波数。');
  const stage = input.stage ?? waves[0].map;
  for (const w of waves) delete w.map;
  return {stage, waves};
}

export function runLane(input, hooks) {
  if (!input.cross_wave) return onWave(input, hooks);
  // Share startup and immutable game data only. Every fight still starts a new Match.
  const run = (stage, part) => onWave({...input, ...part}, {...hooks,
    withRound: (seed, visit) => hooks.withRound(seed, visit, part.wave_seed, stage)});
  if (input.find_waves) {
    const {stage, waves} = findWaves(input, hooks.withRound, hooks.check);
    const layout = run(stage, {wave_seed: waves[0].wave_seed, layout_only: true});
    return {stage, waves, layout};
  }
  return {traces: input.cross_batch.map(part => run(input.stage, part))};
}

function onWave(input, {withRound, prepare, ready, check}) {
  const layout = withRound(input.seed, (match, ids, context) => {
    const ps = match.order[0];
    const board = prepare(ps, input.units, ids);
    const prices = input.offers ? shopTurn(match, ps, ids, board, null, input, check).prices : null;
    match.seed = input.seed;
    ready(match, {a: board});
    // A facing search supplies a batch of exact direction changes, including
    // the original case once across all batches. Relocation uses empty tiles.
    const moves = input.hires ?? input.kits ?? input.facing ?? [null];
    for (const u of board) {
      if (!input.move.includes(u.name)) continue;
      const piece = ps.board.get(u.row + ',' + u.col);
      for (const key of ps.deployMap().keys()) {
        if (ps.board.has(key)) continue;
        const [row, col] = key.split(',').map(Number);
        if (ps._legal(piece, row, col)) moves.push({name: u.name, row, col});
      }
    }
    check(!match.errorCount, '未能核对棋盘');
    if (input.cross_wave) context.roster = roster(match, input.wave_seed);
    return {...context, board, moves, ...(prices ? {prices} : {}), tiles: [...ps.deployMap().keys()]};
  });
  if (input.layout_only) return layout;
  check(layout.moves.length === input.expected, '合法站位数量改变，需重新核对');
  const batch = input.cross_wave ? layout.moves.slice(input.first, input.last) : layout.moves;
  const cases = batch.map(move => {
    const board = layout.board.map(u => {
      const edit = move?.turns ? move.turns.find(t => t.name === u.name) : move;
      return edit?.name === u.name ? {...u, ...edit} : u;
    });
    const runs = [];
    for (let i = 0; i < input.trials; i++) {
      const seed = input.seed + i;
      const game = withRound(seed, (match, ids, context) => {
        const ps = match.order[0];
        if (input.cross_wave) check(JSON.stringify(roster(match, input.wave_seed)) === JSON.stringify(layout.roster),
          '战斗的出怪清单与预览不符');
        const placed = prepare(ps, board, ids, input.kits ? move : null);
        const leftover = input.kits ? ps.itemCards() : [];
        check(context.stage_id === layout.stage_id && context.wave === layout.wave &&
          placed.every((u, i) => u.skill === board[i].skill && u.module === board[i].module),
          '换位后对照条件发生改变');
        const shop = input.hires ? shopTurn(match, ps, ids, placed, move, input, check) : null;
        if (shop) check(JSON.stringify(shop.prices) === JSON.stringify(layout.prices), '试打时商店价格改变');
        match.seed = seed;
        ready(match, {a: placed});
        check(leftover.every(item => ps.itemCards().includes(item)), '准备后闲置装备发生变化，不能保证留存');
        const sample = trace(match._normalBattle(ps), ps, check, input.review_leaks && !move);
        if (input.facing || input.kits || input.hires || input.cross_wave) delete sample.exits;
        if (shop) sample.purchase = shop.purchase;
        check(!match.errorCount, '本路引擎报错');
        return {seed, ...sample};
      });
      runs.push(game);
    }
    return {move, runs};
  });
  return {...layout, cases};
}
