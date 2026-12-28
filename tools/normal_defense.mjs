// Two to four supplied boards. Run the pinned Match through normal combat, rescue and settlement.
import { readFileSync } from 'node:fs';
import { getVersionData, setData } from '/engine/server/data.js';
import { setGameData } from '/engine/server/sim/content/support/index.js';
import { Match } from '/engine/server/match/Match.js';
import { PHASE } from '/engine/shared/constants.js';
import { helperStats, uniteSurvivors } from '/engine/server/match/unite.js';
import { VirtualScheduler } from '/engine/server/match/scheduler.js';
import { buildNormalWave } from '/engine/server/match/waves.js';
import { createRegistry } from '/engine/server/match/effectsMeta.js';

const input = JSON.parse(readFileSync(0, 'utf8'));
const raw = getVersionData('act3autochess@V3_1_1');
setData(raw);
setGameData(raw);
const finish = input.final_assault && await (await import('/assault.mjs')).afterDefense(input, raw, check);
const players = input.progress ? 'a' : input.lane ? 'ab' : 'abcd'.slice(0, Object.keys(input.life).length);
const seats = [...players].map((playerId, seat) => ({ playerId, name: playerId, seat }));
const noop = () => {};
class InvalidBoard extends Error {}
function check(ok, message) {
  if (!ok) throw new InvalidBoard(message);
}

function stash(ps, name) {
  const matches = Object.values(raw.items).filter(it => it.itemType === 'EQUIP' &&
    !it.kind?.startsWith('consume_on_equip') &&
    (it.isGolden && it.baseId !== it.id ? '金' + it.name : it.name) === name);
  check(matches.length === 1, '请核对装备名称或品质，无法唯一识别' + name);
  const item = ps.newPiece('item', matches[0].id);
  check(ps.stow(item), '没有空位放置' + name);
  return item;
}

function equip(ps, pieces) {
  for (const p of pieces) {
    p.itemIds = (p.u.items ?? []).map(name => {
      const item = stash(ps, name);
      check(ps.equip(item.uid, p.piece.uid).ok, p.u.name + '无法穿戴' + name);
      return item.id;
    });
  }
}

// Reconstruct an already owned hand, preserving elite and attached items.
// Don't simulate buying: acquisition triggers and temporary slots are out of scope.
function prepareHand(ps, hand, ids) {
  const members = hand.map(u => {
    const base = ids.get(u.name);
    check(base && ps.gd.chess(base).charId, '请核对手牌常驻干员' + u.name);
    const id = u.elite ? ps.gd.goldenIdOf(base) : base;
    check(id, u.name + '没有该精锐形态');
    const piece = ps.newPiece('chess', id);
    check(ps.stow(piece) && ps.hand.includes(piece), '整备区放不下手牌，请核对人数及召唤物占格');
    return {piece, u};
  });
  equip(ps, members);
  ps.recompute();
  for (const {piece, itemIds, u} of members) {
    check(ps.hand.includes(piece) && JSON.stringify(piece.items.map(it => it.id)) === JSON.stringify(itemIds),
      u.name + '未按指定装备进入手牌');
  }
  return members;
}

function prepare(ps, board, ids, kit = null) {
  ps.shop.level = 6; // Give the supplied board its ordinary maximum seat capacity.
  ps.invalidateDeployMap();
  ps.recompute();
  const fixed = new Set(board.filter(u => u.row != null).map(u => u.row + ',' + u.col));
  const slots = [6, 5, 4, 3, 2, 7, 8, 9, 10].flatMap(col => [9, 10, 11, 12].map(row => ({row, col})))
    .filter(({row, col}) => !fixed.has(row + ',' + col));
  const pieces = board.map(u => {
    const base = ids.get(u.name);
    check(base && ps.gd.chess(base).charId, '需要可直接上场的干员本名，请核对' + u.name);
    const id = u.elite ? ps.gd.goldenIdOf(base) : base;
    check(id, u.name + '没有该精锐形态');
    const piece = ps.newPiece('chess', id);
    ps.stow(piece);
    const choices = u.row == null ? slots : [u];
    const at = choices.find(({row, col}) => !ps.board.has(row + ',' + col) &&
      ps.move(piece.uid, {area: 'board', row, col}, u.dir).ok);
    check(at, u.name + '在这张图上无法按要求落位，请核对行列、地形和人数');
    return {base, piece, u, row: at.row, col: at.col};
  });
  equip(ps, pieces);
  if (kit) {
    // The original gear stays on. Put the whole reserve in the item row before
    // trying the chosen actions, and keep unused copies in the match.
    const loose = input.loose.map(name => ({name, item: stash(ps, name)}));
    ps.checkItemMerges();
    for (const [target, name] of kit.give) {
      const i = loose.findIndex(x => x.name === name);
      const p = pieces.find(x => x.u.name === target);
      check(i >= 0 && p && p.itemIds.length < ps.gd.equipSlots(p.piece.id), '闲置装备或空位不足');
      const [{item}] = loose.splice(i, 1);
      check(ps.equip(item.uid, p.piece.uid).ok, target + '无法穿戴' + name);
      p.itemIds.push(item.id);
      p.u = {...p.u, items: [...(p.u.items ?? []), name]};
    }
    check(loose.every(x => ps.itemCards().includes(x.item)) &&
      JSON.stringify(loose.map(x => x.name)) === JSON.stringify(kit.keep), '闲置装备发生合成或变化');
  }
  if (!input.progress && !input.assault) {
    const initial = input.lane ? input.layers : input.layers?.[ps.playerId];
    for (const [name, value] of Object.entries(initial ?? {})) {
      const id = ps.gd.bondIds.find(k => ps.gd.bond(k).name === name);
      check(id && !ps.gd.bond(id).noStack, name + '无法叠层，请核对盟约全名');
      ps.layers[id] = value;
    }
    if (initial && Object.keys(initial).length) ps.recompute();
  }
  const cores = Object.keys(ps.bonds).filter(id => ps.gd.bond(id)?.isCore && ps.bonds[id].active).length;
  for (const p of pieces) {
    const rule = input.lineup_skills[p.u.name];
    p.skill = p.u.skill ?? (rule && (cores >= 2 ? rule.multiple : rule.single));
    if (p.skill != null) {
      check(ps.setLoadout({[p.base]: {skill: p.skill - 1}}, undefined, {merge: true}),
        p.u.name + '的技能档位不可用');
    }
  }
  if (input.summons) {
    // Mirror the preparation loadout handler after setting actual board skills.
    for (const {piece} of pieces) ps._reconcileTokensFor(piece);
    ps.recompute();
  }
  const deployed = ps.battleInput().units;
  return pieces.map(({piece, u, row, col, skill, itemIds = []}) => {
    const actor = deployed.find(v => v.uid === piece.uid);
    check(actor && actor.chessId === piece.id && actor.row === row && actor.col === col &&
      actor.dir === u.dir && !actor.standIn && !actor.diy && JSON.stringify(actor.items) === JSON.stringify(itemIds),
      u.name + '未按指定条件上场，请检查装备是否会自动合成或被替换');
    check(Number.isInteger(actor.skillIndex) && (skill == null || actor.skillIndex + 1 === skill),
      u.name + '的技能档位不符，请核对');
    return {name: u.name, row, col, dir: actor.dir, auto: u.row == null, elite: u.elite,
      skill: actor.skillIndex + 1, module: actor.moduleId ?? null, ...(input.assault || itemIds.length ? {items: u.items ?? []} : {}),
      itemIds};
  });
}

// End prep through Match, including equipment and operator triggers. For an
// isolated lane stop at the combat boundary so the caller can trace one field.
function ready(match, boards, summons = []) {
  if (input.lane) match.startCombat = noop;
  match.endPrep();
  for (const ps of match.order) {
    const board = boards[ps.playerId];
    if (!board && input.lane && ps.playerId === 'b') continue;
    const actual = ps.battleInput().units;
    const field = actual.filter(u => u.kind === 'chess');
    const tokens = actual.filter(u => u.kind === 'token');
    check(tokens.length === summons.length && summons.every(t => tokens.some(u =>
      u.uid === t.uid && u.tokenId === t.tokenId && u.ownerUid === t.ownerUid &&
      u.row === t.row && u.col === t.col && u.dir === t.dir)), '休整结束后召唤物或位置发生变化');
    check(actual.length === field.length + tokens.length && field.length === board.length && board.every(v => field.some(u =>
      match.gd.chess(u.chessId).name === v.name && !!match.gd.chess(u.chessId).isGolden === v.elite &&
      u.row === v.row && u.col === v.col && u.dir === v.dir && u.skillIndex + 1 === v.skill &&
      (u.moduleId ?? null) === v.module && JSON.stringify(u.items) === JSON.stringify(v.itemIds))),
      '休整结束后实际棋盘或装备改变，请核对本轮效果');
    for (const v of board) delete v.itemIds;
  }
  check(!match.errorCount, '棋盘准备未正常结束');
}

function withRound(seed, visit, waveSeed = input.wave_seed, stage = input.stage) {
  const scheduler = new VirtualScheduler();
  const match = new Match({seats, mode: 'coop', modeId: 'mode_multi_abyss', data: raw, registry: createRegistry(),
    seed: waveSeed, scheduler, send: noop, broadcast: noop, onEnd: noop, clientCombat: false});
  try {
    const gd = match.gd;
    if (stage != null) {
      const id = 'act3autochess_m' + String(stage).padStart(2, '0');
      check(gd.mode.stages.includes(id) && gd.stage(id), '当前模式无此战场');
      match.stageId = id;
      match.stage = gd.stage(id);
    }
    match.phase = PHASE.PREP;
    match.round = input.round_no;
    const ids = new Map(gd.visibleChess.map(id => [gd.chess(id).name, id]));
    if (input.assault) {
      for (let n = 1; n < gd.bossRound; n++) match.wave = buildNormalWave(gd, match.rngWaves, match.factions, n);
      return visit(match, ids);
    }
    check(match.round < gd.bossRound, '仅支持领袖战之前的普通轮');
    for (let n = 1; n <= match.round; n++) match.wave = buildNormalWave(gd, match.rngWaves, match.factions, n);
    const wave = match.wave;
    check(wave.spawns.length && wave.timeLimit > 0 && wave.timeLimit <= 230, '普通轮波次或时限不符');
    const scene = {stage: match.stage.name, stage_id: match.stageId, wave: wave.templateId,
      enemy: gd.enemy(wave.pick?.key)?.name ?? wave.pick?.key, seconds: wave.timeLimit, cap: gd.lpCapPerRound};
    return visit(match, ids, scene);
  } finally {
    match.dispose();
  }
}

// SETTLE clears the fields and commits pending layers, and can remove boards
// on elimination. Observe the untouched inputs immediately before settlement.
function observeRescue(match) {
  const settle = match.settle;
  const record = {};
  match.settle = function(plan, result) {
    const candidates = {};
    for (const ps of this.order) {
      const own = this.lastResults.get(ps.playerId);
      check(own && !own.synthetic && Array.isArray(own.unitsEnd), '缺少本路终场记录');
      if (own.perfect === false || own.leaked.some(e => e && e.counted !== false)) continue;
      const data = helperStats(this, ps, this.lastResults);
      const pieces = new Map([...ps.board.values()].filter(p => p.kind === 'chess')
        .map(p => [p.uid, ps.gd.chess(p.id).name]));
      const down = own.unitsEnd.filter(u => pieces.has(u.uid) && !u.alive).map(u => pieces.get(u.uid));
      check(data.standing + down.length === data.units, '终场人数不符');
      candidates[ps.playerId] = {...data, down};
    }
    record.candidates = candidates;
    record.helpers = plan ? plan.helpers.map(ps => ps.playerId) : [];
    record.by_source = null;
    if (plan) {
      check(result && !result.synthetic && !result.errors, '缺少联防实际结算');
      const survivors = uniteSurvivors(plan, result);
      record.by_source = Object.fromEntries(plan.leakers.map(p => [p.playerId, survivors.get(p.playerId) ?? 0]));
    }
    return settle.call(this, plan, result);
  };
  return record;
}

function simulate(plan, seed) {
  return withRound(seed, (match, ids, scene) => {
    const boards = {};
    for (const ps of match.order) {
      ps.lp = input.life[ps.playerId];
      boards[ps.playerId] = prepare(ps, plan[ps.playerId], ids);
    }
    match.seed = seed;
    const multi = seats.length > 2 ? observeRescue(match) : null;
    ready(match, boards);
    const follow = finish && finish(match, seed);
    match.sched.runUntil(() => match.phase === PHASE.SETTLE, {maxSteps: 20000});
    check(match.phase === PHASE.SETTLE && match.errorCount === 0, '普通轮未正常结算');
    const rescue = match.uniteResultView;
    const sample = {seed, through: rescue?.through ?? null};
    if (multi) {
      check(multi.helpers && JSON.stringify(multi.helpers) === JSON.stringify(rescue?.helpers ?? []),
        '联防参与人与结算画面不符');
      Object.assign(sample, multi);
    } else sample.helper = rescue?.helpers[0] ?? null;
    for (const ps of match.order) {
      const r = match.lastResults.get(ps.playerId);
      check(r && Array.isArray(r.leaked) && Array.isArray(r.unitsEnd) &&
        ps.lp === Math.max(0, input.life[ps.playerId] - ps.stats.lpLost), '缺少完整的本路结算记录');
      check((!rescue || rescue.losses[ps.playerId] === ps.stats.lpLost) &&
        r.leaked.filter(l => l && l.counted !== false).length === ps.stats.leaks, '每路结算记录不符');
      sample[ps.playerId] = {leaks: ps.stats.leaks, loss: ps.stats.lpLost, perfect: ps.stats.perfectRounds === 1,
        streak: ps.stats.perfectStreak === 1, kills: r.killed};
    }
    if (follow) sample.assault = follow();
    return {...scene, boards, sample};
  });
}

function run() {
  let scene;
  const plans = input.plans.map(plan => {
    let layout;
    const samples = [];
    for (let i = 0; i < input.trials; i++) {
      const {boards, sample, ...context} = simulate(plan, input.seed + i);
      scene ??= context;
      layout ??= boards;
      check(JSON.stringify(context) === JSON.stringify(scene) && JSON.stringify(layout) === JSON.stringify(boards),
        '对照条件发生变化，未合并样本');
      samples.push(sample);
    }
    return {label: plan.label, boards: layout, samples};
  });
  return {...scene, plans};
}
try {
  const result = input.hidden_swaps
    ? (await import('/hidden.mjs')).planHidden(input, {withRound, prepare, prepareHand, check})
    : input.assault
    ? (await import('/assault.mjs')).runAssault(input, {withRound, prepare, prepareHand, check})
    : input.progress
    ? (await import('/progress.mjs')).runProgress(input, {withRound, prepare, check, PHASE})
    : input.summons
    ? (await import('/summons.mjs')).trySummons(input, {withRound, prepare, ready, check})
    : input.lane
    ? (await import('/lane.mjs')).runLane(input, {withRound, prepare, ready, check})
    : run();
  process.stdout.write(JSON.stringify(result));
} catch (error) {
  if (!(error instanceof InvalidBoard)) throw error;
  process.stdout.write(JSON.stringify({error: error.message}));
}
