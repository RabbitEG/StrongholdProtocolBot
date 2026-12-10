// Original JSON adapter for a separately installed Stronghold-Protocol checkout.
import { readFileSync } from 'node:fs';

const VERSION = 'act3autochess@V3_1_1';
const MODE = 'mode_multi_abyss';
const ROUND = 15;
const ROOT = '/engine';
const fromEngine = (path) => import(ROOT + '/' + path);

const { getVersionData, setData } = await fromEngine('server/data.js');
const raw = getVersionData(VERSION);
if (raw.config?.version?.id !== VERSION) throw Error('战斗引擎缺少规程 1.0.1 数据');
setData(raw);
const { Battle } = await fromEngine('server/sim/Battle.js');
const { skillSpecSource } = await fromEngine('server/sim/content/index.js');
const { battleEffectOf, hasBattleEffect, itemGrants } = await fromEngine('server/sim/content/items/battle.js');
const { DataSource } = await fromEngine('server/sim/simdata.js');
const { GameData } = await fromEngine('server/match/gamedata.js');
const { computeBonds, pieceBonds } = await fromEngine('server/match/bondsMeta.js');
const { buildBossWave, setupMatchWaves } = await fromEngine('server/match/waves.js');
const { bossLayerGainsEnabled, SharedBossPool } = await fromEngine('server/match/finalAssault.js');
const { createRng } = await fromEngine('server/sim/rng.js');
const { equipmentCapacity } = await fromEngine('shared/itemRules.js');
const { GEO } = await fromEngine('shared/constants.js');
const { Grid } = await fromEngine('server/sim/grid.js');
const { absoluteRangeKeys } = await fromEngine('server/sim/targeting.js');
const { bodyInRange, normHitArea } = await fromEngine('server/sim/body.js');

const game = new GameData(raw, MODE);
const data = new DataSource(raw);
const boardOperators = Object.values(raw.chess).filter((op) => op.visible && !op.isHidden && !op.isDiy);
const bossIds = Object.keys(game.roundCfg(ROUND).bossTemplates);
const scopeItems = new Map(Object.values(raw.items).filter((item) => battleEffectOf(item.id) === 'eff_acarm063')
  .map((item) => [item.id, item.params]));
const logger = { log() {}, warn() {}, error() {} };

function fail(message) { throw new RangeError(message); }

function object(value, fields, label) {
  if (!value || typeof value !== 'object' || Array.isArray(value)) fail(label + '应为对象');
  for (const key of Object.keys(value)) if (!fields.includes(key)) fail(`未知${label}字段 ${key}`);
  return value;
}

function list(value, min, max, label) {
  if (!Array.isArray(value) || value.length < min || value.length > max) {
    fail(`${label}需要 ${min}–${max} 项`);
  }
  return value;
}

function bounded(value, min, max, label, integer = true) {
  if (!Number.isFinite(value) || (integer && !Number.isInteger(value)) || value < min || value > max) {
    fail(`${label}需要为 ${min}–${max} ${integer ? '的整数' : '之间的数'}`);
  }
  return value;
}

function label(value) {
  if (typeof value !== 'string' || !value.trim() || value.length > 50) fail('名称需为 1–50 字的文本');
  return value;
}

function resolve(records, key, kind, predicate = () => true) {
  label(key);
  const matches = Object.entries(records).filter(([id, row]) => predicate(row) && (id === key || row.name === key));
  if (matches.length !== 1) fail(`${kind} ${key} ${matches.length ? '有多条记录，请使用 ID' : '找不到'}`);
  return matches[0][0];
}

function resolveChess(name, elite) {
  if (elite != null && typeof elite !== 'boolean') fail('elite 需为布尔值');
  if (Object.hasOwn(raw.chess, name) && raw.chess[name].visible && !raw.chess[name].isDiy && !raw.chess[name].isHidden) {
    if (elite != null && Boolean(raw.chess[name].isGolden) !== elite) fail(`${name} 的精锐状态和 elite 冲突`);
    return name;
  }
  return resolve(raw.chess, name, '干员', (op) => op.visible && !op.isDiy && !op.isHidden && Boolean(op.isGolden) === (elite ?? true));
}

function resolveItem(key) {
  const checked = label(key);
  const isItem = (item) => item.itemType === 'EQUIP';
  const isBase = (item) => isItem(item) && (!item.isGolden || item.baseId === item.id);
  if (Object.hasOwn(raw.items, checked) || Object.values(raw.items).some((item) => isItem(item) && item.name === checked)) {
    return resolve(raw.items, checked, '装备', (item) => isBase(item) || (isItem(item) && item.id === checked));
  }
  const elite = /^(精锐|进阶)/.test(checked);
  const name = checked.replace(/^(精锐|进阶|普通|基础)[ ·：:]*/, '');
  const id = resolve(raw.items, name, '装备', (item) => isBase(item) || (isItem(item) && item.id === name));
  if (raw.items[id].isGolden) {
    if (!elite) fail(`${name}没有基础装备记录`);
    return id;
  }
  if (!elite) return id;
  const upgrade = raw.items[id].upgradeChessId;
  if (!upgrade || !raw.items[upgrade]) fail(`${name}没有进阶装备记录`);
  return upgrade;
}

function statsOf(stat) {
  return { attack: stat.atk, defense: stat.def, resistance: stat.res, max_hp: stat.maxHp,
    attack_speed: stat.aspd, base_interval_s: stat.bat, block: stat.blockCnt };
}

function skillOf(def) {
  const s = def.skill;
  if (!s) return null;
  return { number: s.index + 1, id: s.id, name: s.name, level: def.raw?.skill?.level ?? (def.golden ? 7 : 4),
    sp_type: s.spType, initial_sp: s.initSp, cost_sp: s.spCost, duration_s: s.duration,
    duration_type: s.durationType, trigger: s.trigger?.rule ?? null, implementation: skillSpecSource(def) };
}

function operatorMeta(key) {
  const op = raw.chess[key];
  const def = data.getChess(key);
  return {
    id: key, name: op.name, elite: op.isGolden, bonds: op.bonds, position: def.position, base: statsOf(def.stats),
    default_skill: def.skill ? def.skill.index + 1 : null, default_module: def.loadout?.moduleId ?? null,
    skills: (op.skills ?? []).map((entry) => skillOf(data.getChess(key, { skillIndex: entry.index }))),
    modules: (op.modules ?? []).map((mod) => ({ id: mod.uniEquipId, level: mod.level ?? mod.stage ?? null })),
    equipment_slots: equipmentCapacity(op, game.equipPerChess), range: def.rangeGrid,
    garrisons: (op.garrisonIds ?? []).map((id) => {
      const g = raw.garrisons[id];
      return { id, name: g?.name, desc: (g?.desc ?? '').slice(0, 280) };
    }),
  };
}

function bossMeta(id) {
  const boss = raw.bosses[id];
  const enemy = data.getEnemy(boss.enemyKey);
  return {
    id, name: boss.name, enemy_id: boss.enemyKey, team_pool_hp: game.bossPoolHp(id, 4),
    unscaled: statsOf(enemy), immunities: [...enemy.immune], hit_area: enemy.hitArea ?? null,
    template: game.roundCfg(ROUND).bossTemplates[id],
  };
}

function operatorCandidates(input) {
  const filter = object(input, ['position', 'bond', 'min_forward_range', 'limit'], '候选条件');
  if (filter.position != null && !['MELEE', 'RANGED'].includes(filter.position)) fail('站位类型使用 MELEE 或 RANGED');
  const bond = filter.bond ? resolve(raw.bonds, filter.bond, '盟约') : null;
  const minimum = bounded(filter.min_forward_range ?? 0, 0, 8, '最小前向范围');
  const limit = bounded(filter.limit ?? 8, 1, 12, '候选数量');
  return boardOperators.filter((op) => op.isGolden && (!bond || op.bonds.includes(bond)))
    .filter((op) => !filter.position || op.position === filter.position)
    .map((op) => ({ op, forward: Math.max(0, ...(op.rangeGrid ?? []).map((point) => point[1])) }))
    .filter(({ forward }) => forward >= minimum)
    .sort((a, b) => b.op.tier - a.op.tier || b.forward - a.forward)
    .slice(0, limit)
    .map(({ op, forward }) => ({
      name: op.name, id: op.chessId, tier: op.tier, bonds: op.bonds, position: op.position,
      default_skill: op.skill ? op.skill.index + 1 : null, base_forward_range: forward,
    }));
}

function lookup(query, skillPreferences) {
  object(query, ['operators', 'bonds', 'items', 'round15', 'stage', 'candidates'], '查询');
  const missing = [];
  const response = { version: VERSION, mode: MODE, missing };
  const each = (values, max, kind, project) => list(values, 1, max, kind).flatMap((key) => {
    try { return project(key); }
    catch (error) { missing.push(String(error.message).slice(0, 120)); return []; }
  });
  if (query.operators != null) {
    response.operators = each(query.operators, 8, '干员', (name) => {
      label(name);
      if (Object.hasOwn(raw.chess, name)) return [operatorMeta(resolveChess(name))];
      const matches = [false, true].map((elite) => boardOperators.find((op) => op.name === name && Boolean(op.isGolden) === elite));
      if (!matches.some(Boolean)) fail(`找不到干员 ${name}，请先用本地 PRTS 查实名`);
      return matches.filter(Boolean).map((op) => operatorMeta(op.chessId));
    });
  }
  if (query.candidates != null || response.operators?.length === 0) {
    response.candidates = operatorCandidates(query.candidates ?? {});
  }
  for (const row of [...(response.operators ?? []), ...(response.candidates ?? [])]) {
    if (skillPreferences.has(row.name)) {
      const [primary, ...alternatives] = skillPreferences.get(row.name);
      row.group_skill_preference = { default: primary, alternatives };
    }
  }
  if (query.bonds != null) {
    response.bonds = each(query.bonds, 6, '盟约', (key) => {
      const id = resolve(raw.bonds, key, '盟约');
      const bond = raw.bonds[id];
      return {
        id, name: bond.name, thresholds: bond.thresholds, layer_max: bond.maxLayer ?? null, no_layers: !!bond.noStack,
        effects: Object.fromEntries(Object.entries(bond).filter(([key]) => /desc|effect/i.test(key) && key.length < 28)),
        members: boardOperators.filter((op) => !op.isGolden && op.bonds.includes(id)).map((op) => op.name),
      };
    });
  }
  if (query.items != null) {
    response.items = each(query.items, 8, '装备', (key) => {
      const item = raw.items[resolveItem(key)];
      return {
        id: item.id, name: item.name, elite: item.isGolden, desc: item.desc, parameters: item.params,
        combine_count: item.mergeable ? item.upgradeNum : null, upgraded_id: item.mergeable ? item.upgradeChessId : null,
        transform_bond: item.giveBondId, can_transform: Boolean(item.canGiveBond),
        battle_effect: hasBattleEffect(item), note: item.note ?? null,
      };
    });
  }
  if (query.round15 === true) {
    response.round15 = bossIds.map((id) => ({ ...bossMeta(id),
      fixed_states: leaderStates(id).map(([key, state, mechanics]) => ({ id: `${id}:${key}`, state, mechanics })),
    }));
    response.allowed_stages = game.mode.stages;
  }
  if (query.stage != null) {
    let stageId = stageKey();
    try { stageId = stageKey(query.stage); }
    catch (error) { missing.push(String(error.message).slice(0, 120)); }
    const stage = data.getStage(stageId);
    const grid = new Grid(stage, GEO.BOSS_RECT);
    const deployTiles = {};
    for (const [key, ranged] of [['melee', false], ['ranged', true]]) {
      deployTiles[key] = Array.from({ length: 4 }, (_, i) => {
        const row = i + 2;
        return [row, Array.from({ length: 9 }, (_, j) => j + 2).filter((col) => grid.canStand(row, col, { ranged }))];
      });
    }
    response.stage = { id: stageId, layout_bottom_first: stage.rows.slice(0, 6), deploy_tiles: deployTiles };
  }
  return response;
}

function stageKey(value) {
  if (value == null || value === '默认') return game.mode.stages[0];
  const alternate = typeof value === 'string' ? /^战场#?(\d\d?)(?:\(规程\))?$/.exec(value.trim()) : null;
  const key = alternate ? `act3autochess_m${alternate[1].padStart(2, '0')}` : value;
  if (!game.mode.stages.includes(key) || !data.getStage(key)) fail('地图 ID 不在终极模拟地图中');
  return key;
}

function objectPairs(value, records, field, max) {
  if (value == null) return {};
  if (!value || typeof value !== 'object' || Array.isArray(value) || Object.keys(value).length > 18) {
    fail(`${field}需要以名称或 ID 为键的对象`);
  }
  const entries = Object.entries(value).map(([key, n]) => [resolve(records, key, '盟约'), bounded(n, 0, max, field)]);
  if (new Set(entries.map(([key]) => key)).size !== entries.length) fail(`${field}同一个盟约只能指定一次`);
  return Object.fromEntries(entries);
}

function prepareUnits(input, controlled, time, skillPreferences) {
  const occupied = new Set();
  const slots = new Set();
  const pieces = [];
  for (const unit of list(input, 1, game.deployCap, '出战干员')) {
    object(unit, ['name', 'slot', 'row', 'col', 'dir', 'elite', 'skill', 'module', 'potential', 'cultivate', 'items', 'deploy_s'], '干员');
    if (unit.deploy_s != null && controlled) fail('实际部署时序适用于 L3');
    const deployment = bounded(unit.deploy_s ?? 0, 0, time, '部署时间', false);
    const chessId = resolveChess(unit.name, unit.elite);
    const op = raw.chess[chessId];
    const slot = label(unit.slot ?? op.name);
    if (slots.has(slot)) fail(`出战编号 ${slot} 重复`);
    slots.add(slot);
    const automatic = controlled && unit.row == null && unit.col == null;
    const minRow = controlled ? 9 : 2;
    const row = automatic ? null : bounded(unit.row, minRow, minRow + 3, '站位行');
    const col = automatic ? null : bounded(unit.col, 2, 10, '站位列');
    if (!automatic) {
      const pos = row + ',' + col;
      if (occupied.has(pos)) fail(`重复站位 ${pos}`);
      occupied.add(pos);
    }
    const dir = unit.dir ?? (automatic ? null : 'RIGHT');
    if (dir != null && !['UP', 'RIGHT', 'DOWN', 'LEFT'].includes(dir)) fail('朝向使用 UP、RIGHT、DOWN、LEFT');
    const skill = unit.skill ?? skillPreferences.get(op.name)?.[0];
    const skillIndex = skill == null ? null : bounded(skill, 1, 3, '技能编号') - 1;
    if (skillIndex != null && !op.skills?.some((s) => s.index === skillIndex)) fail(`${op.name}没有所选技能`);
    const moduleId = unit.module ?? null;
    if (moduleId != null && (moduleId !== 'none' && !op.modules?.some((mod) => mod.uniEquipId === moduleId))) {
      fail(`${op.name}无法使用所选模组`);
    }
    const items = list(unit.items ?? [], 0, equipmentCapacity(op, game.equipPerChess), `${op.name}装备栏`).map(resolveItem);
    for (const id of items) {
      const item = raw.items[id];
      if (item.requiresBondId && !op.bonds.includes(item.requiresBondId)) fail(`${op.name}不满足${item.name}的装备要求`);
    }
    pieces.push({
      kind: 'chess', uid: slot, chessId, row, col, dir, skillIndex, moduleId,
      potential: bounded(unit.potential ?? 6, 1, 6, '潜能'),
      cultivate: bounded(unit.cultivate ?? 3, 0, 3, '持有练度'), items, deployment,
    });
  }
  const uncombined = new Map();
  for (const p of pieces) {
    for (const id of p.items) {
      const item = raw.items[id];
      const count = (uncombined.get(id) ?? 0) + 1;
      if (item.mergeable && item.upgradeNum > 0 && count >= item.upgradeNum) {
        fail(`${item.name}的普通副本会自动合成。请提交合成后的装备，使用 ${item.upgradeChessId}`);
      }
      uncombined.set(id, count);
    }
  }
  return pieces;
}

function compilePlan(plan, model, time, skillPreferences) {
  object(plan, ['label', 'units', 'focus', 'layers', 'require_bonds', 'agility_recipients', 'effective_output_s', 'warmup_s', 'output_windows_s'], '方案');
  if ((plan.effective_output_s != null || plan.output_windows_s != null) && model !== 'L2') fail('有效输出窗口适用于 L2');
  const effective = bounded(plan.effective_output_s ?? time, 0, time, '有效输出时间', false);
  const warmup = plan.warmup_s == null ? null : bounded(plan.warmup_s, 0, time, '暖机时间', false);
  const windows = plan.output_windows_s == null ? null : list(plan.output_windows_s, 1, 12, '有效输出窗口').map((pair) => {
    list(pair, 2, 2, '有效输出区间');
    const start = bounded(pair[0], 0, effective, '区间起点', false);
    const end = bounded(pair[1], 0, effective, '区间终点', false);
    if (start >= end) fail('区间起点须早于终点');
    return [start, end];
  });
  if (windows?.some(([start], i) => i > 0 && start < windows[i - 1][1])) fail('有效输出区间须按时序排列且互不重叠');
  const units = prepareUnits(plan.units, model !== 'L3', time, skillPreferences);
  const slots = units.map((unit) => unit.uid);
  const recipients = new Set();
  for (const name of list(plan.agility_recipients ?? [], 0, slots.length, '灵巧覆盖对象')) {
    const matched = units.filter((unit) => unit.uid === name || raw.chess[unit.chessId].name === name);
    if (!matched.length) fail(`灵巧覆盖对象 ${name} 未上场`);
    for (const unit of matched) recipients.add(unit.uid);
  }
  const focus = list(plan.focus ?? slots, 1, slots.length, '伤害归属').map(label);
  if (focus.some((slot) => !slots.includes(slot)) || new Set(focus).size !== focus.length) fail('focus 需填写本阵容的 slot，且不得重复');
  const layers = objectPairs(plan.layers, raw.bonds, '层数', 999);
  const required = objectPairs(plan.require_bonds, raw.bonds, '激活人数', 12);
  const board = new Map(units.map((unit) => [unit.uid, { kind: 'chess', id: unit.chessId, items: unit.items.map((id) => ({ id })) }]));
  return { label: label(plan.label), units, focus, recipients, layers, required, board, effective, warmup, windows };
}

function applyPlayerSkills(plans, preferences, playerSkills) {
  const corrections = new Map();
  if (playerSkills === null) return corrections;
  const entries = plans.flatMap((plan) => plan.units.map((unit) => ({ plan, unit })));
  const defaultCompared = new Set();
  for (const { unit } of entries) {
    const { name } = raw.chess[unit.chessId];
    if (unit.skillIndex != null && unit.skillIndex + 1 === preferences.get(name)?.[0]) {
      defaultCompared.add(name);
    }
  }
  for (const { plan, unit } of entries) {
    const op = raw.chess[unit.chessId];
    const choices = playerSkills.get(op.name) ?? [];
    const stored = preferences.get(op.name) ?? [];
    const proposed = unit.skillIndex == null ? null : unit.skillIndex + 1;
    let chosen = proposed;
    if (choices.length === 1) {
      chosen = choices[0];
    } else if (choices.length > 1) {
      if (!choices.includes(proposed)) fail(`${op.name}请按提问列出的技能分别填写方案`);
    } else if (stored.length && !(stored.includes(proposed) && defaultCompared.has(op.name))) {
      chosen = stored[0];
    }
    if (chosen != null && !op.skills?.some((skill) => skill.index === chosen - 1)) {
      fail(`${op.name}没有 S${chosen}`);
    }
    unit.skillIndex = chosen == null ? null : chosen - 1;
    if (chosen !== proposed) {
      const selections = corrections.get(plan) ?? [];
      selections.push(`${op.name} S${chosen}`);
      corrections.set(plan, selections);
    }
  }
  return corrections;
}

function correctSkillLabels(plans, pairs, corrections) {
  const used = new Set(plans.map((plan) => plan.label));
  const labels = new Map();
  for (const [index, plan] of plans.entries()) {
    if (!corrections.has(plan) || !/\bS[123]\b|[一二三123]\s*技/i.test(plan.label)) continue;
    const original = plan.label;
    let label = `方案 ${index + 1}（${corrections.get(plan).join('、')}）`;
    while (used.has(label)) label += '·';
    used.add(label);
    labels.set(original, label);
    plan.label = label;
  }
  return pairs.map((pair) => pair.map((label) => labels.get(label) ?? label));
}

function planBonds(plan, sweep, value) {
  const layers = { ...plan.layers, ...(sweep ? { [sweep]: value } : {}) };
  const all = computeBonds(game, { board: plan.board, hand: [], layers });
  for (const [id, count] of Object.entries(plan.required)) {
    if (!all[id]?.active || all[id].count !== count) fail(`${plan.label} 的${raw.bonds[id].name}实际 ${all[id]?.count ?? 0} 人，要求 ${count} 人且激活`);
  }
  for (const [id, count] of Object.entries(layers)) {
    if (count && (!all[id]?.active || (raw.bonds[id].noStack && !all[id]?.layers))) {
      fail(`${plan.label} 的${raw.bonds[id].name}未激活或不能叠层，请检查阵容`);
    }
  }
  return Object.fromEntries(Object.entries(all).filter(([_, entry]) => entry.count > 0));
}

function fixedTarget(input, profile = null) {
  object(input, ['kind', 'row', 'col', 'hp', 'defense', 'resistance', 'attack', 'attack_interval_s', 'attack_range',
    'immunities', 'element_resistance', 'element_damage_resistance', 'leader_threshold', 'hit_area'], '固定目标');
  const pos = [bounded(input.row ?? 10, 9, 12, '目标行', false), bounded(input.col ?? 8, 0, 10.49, '目标列', false)];
  const atk = bounded(input.attack ?? 0, 0, 100_000, '敌攻', false);
  const hp = bounded(input.hp ?? 100_000_000, 1, 1_000_000_000, '目标生命');
  const def = bounded(input.defense ?? 800, 0, 100_000, '敌防', false);
  const res = bounded(input.resistance ?? 30, -100, 100, '敌法抗', false);
  const immunities = list(input.immunities ?? [], 0, 12, '免疫列表').map(label);
  const hitArea = input.hit_area;
  if (hitArea != null && (!Array.isArray(hitArea) || hitArea.length !== 2 ||
      hitArea.some((size) => !Number.isFinite(size) || size <= 0 || size > 5))) fail('hit_area 需要宽、高两个 0–5 的数');
  const target = {
    name: profile?.name ?? '固定目标', rank: input.leader_threshold === false ? 'NORMAL' : 'BOSS', staticBody: true,
    stats: { maxHp: hp, def, res, atk, bat: bounded(input.attack_interval_s ?? 2, 0.1, 30, '敌攻间隔', false),
      rangeRadius: bounded(input.attack_range ?? 0, 0, 8, '敌攻击范围', false), moveSpeed: 0, immunities,
      elementRes: bounded(input.element_resistance ?? 0, 0, 100, '元素损伤抵抗', false),
      elementDmgRes: bounded(input.element_damage_resistance ?? 0, 0, 100, '元素伤害抵抗', false) },
  };
  if (profile) {
    const enemy = data.getEnemy(profile.enemy_id);
    target.applyWay = enemy.applyWay;
    target.tags = enemy.tags;
    Object.assign(target.stats, { massLevel: enemy.massLevel, motion: enemy.motion,
      rangeRadius: enemy.rangeRadius, dmgType: enemy.dmgType });
  } else if (atk === 0) target.applyWay = 'NONE';
  if (profile?.hit_area) target.hitArea = profile.hit_area;
  else if (hitArea) target.hitArea = { w: hitArea[0], h: hitArea[1] };
  const enemyKey = 'bot_fixed_target';
  const targetData = Object.create(data);
  const dummy = new DataSource({ ...raw, enemies: { [enemyKey]: target } });
  targetData.getEnemy = (key) => key === enemyKey ? dummy.getEnemy(key) : data.getEnemy(key);
  return {
    ids: ['fixed'], kind: 'fixed', meta: { fixed: { id: 'fixed', ...target, position: pos } },
    options: () => ({ kind: profile ? 'hidden' : 'normal', rect: GEO.NORMAL_RECT, stage: trainingStage, data: targetData,
      flags: profile ? { ...game.dp, layerGainsEnabled: bossLayerGainsEnabled(game) } : undefined,
      spawns: [{ time: 0, pos, enemyKey, tag: input.leader_threshold === false ? null : 'boss' }],
      routes: [{ motion: 'WALK', start: pos, end: [9, 1], checkpoints: [] }] }),
  };
}

const trainingStage = { id: 'fixed', rows: Array(19).fill('z'.repeat(21)),
  legend: { z: { height: 'LOW', build: 'ALL', passable: 'ALL', key: 'tile_road' } } };

function leaderStates(id) {
  const meta = bossMeta(id);
  const rawEnemy = raw.enemies[meta.enemy_id];
  const bb = rawEnemy.talents?.bb ?? {};
  const skill = (key) => rawEnemy.skills?.find((s) => s.prefabKey === key)?.bb ?? {};
  switch (id) {
    case 'boss_8': return [
      ['base', '生命 ≥20%', { hp_ratio: 1, unblockable: true }],
      ['guard', '生命 <20%｜物法减伤', { hp_ratio: bb['1.hp_ratio'] / 2, phys_arts: bb['1.damage_scale'], unblockable: true }],
    ];
    case 'boss_9': return [
      ['base', '无铳或簧协护', { unblockable: true }],
      ['protected', '有其他铳或碎铳之簧', { phys_arts: bb['4.damage_scale'], unblockable: true }],
    ];
    case 'boss_10': return [
      ['base', '生命 ≥50%', { unblockable: true }],
      ['evade', '生命 <50%｜物法闪避', { hp_ratio: bb['1.hp_ratio'] / 2, dodge: bb['1.prob'], unblockable: true }],
    ];
    case 'boss_14': return [
      ['base', '无护甲', { unblockable: true }],
      ['armor', '有甲｜优先内侧', { armor: bb['Armor.damage_scale'], armor_offset: 2, unblockable: true }],
      ['armor_flank', '有甲｜优先外侧', { armor: bb['Armor.damage_scale'], armor_offset: 2, flank: true, unblockable: true }],
    ];
    case 'boss_15': {
      const evasion = { dodge: bb['Evade.prob'], hp_ratio: 1 - bb['Evade.hp_ratio'] - 0.01, unblockable: true };
      const rain = { ally_aspd: skill('AcidRain').attack_speed, unblockable: true };
      return [
        ['base', '常态', { unblockable: true }],
        ['evade', '阶段物法闪避', evasion],
        ['rain', '悲惨之雨覆盖', rain],
        ['evade_rain', '物法闪避且悲惨之雨覆盖', { ...evasion, ...rain }],
      ];
    }
    case 'boss_16': return [
      ['base', '鳍盾已解除', {}],
      // PRTS records 75% for the hidden-core form; the upstream battle kit reads 70% from its data.
      ['shield', '持有鳍盾', { phys_arts: 0.25, unblockable: true }],
    ];
    default: fail(`缺少 ${id} 的固定状态`);
  }
}

function profileTargets(ids, stateIds) {
  const chosen = stateIds == null ? null : new Set(list(stateIds, 1, 15, '固定状态'));
  const profiles = [];
  for (const id of ids) {
    const meta = bossMeta(id);
    const enemy = data.getEnemy(meta.enemy_id);
    for (const [key, state, mechanics] of leaderStates(id)) {
      const profileId = `${id}:${key}`;
      if (chosen && !chosen.delete(profileId)) continue;
      const profile = { ...meta, id: profileId, boss_id: id, state, mechanics, label: `${meta.name} · ${state}` };
      const dummy = fixedTarget({ kind: 'fixed', hp: game.bossPoolHp(id, 1),
        defense: enemy.def, resistance: enemy.res, immunities: [...enemy.immune],
        element_resistance: enemy.epResistance, element_damage_resistance: enemy.epDamageResistance }, profile);
      profiles.push([profileId, { ...profile, stats: dummy.meta.fixed.stats, position: dummy.meta.fixed.position }, dummy]);
    }
  }
  if (!profiles.length || chosen?.size) fail('state_ids 需填写所选领袖的固定状态 ID，可先查询战斗目录');
  return {
    ids: profiles.map(([id]) => id), kind: 'round15_profile',
    meta: Object.fromEntries(profiles.map(([id, profile]) => [id, profile])),
    options: (id) => profiles.find(([key]) => id === key)[2].options(),
  };
}

function targetsFor(input, model) {
  if (input?.kind === 'fixed' && model !== 'L3') return fixedTarget(input);
  const controlled = model !== 'L3';
  const kind = controlled ? 'round15_profile' : 'round15';
  if (input?.kind != null && input.kind !== kind) fail(`${model} 的领袖场景使用 ${kind}`);
  const spec = object(input ?? {}, controlled ? ['kind', 'boss_ids', 'state_ids'] : ['kind', 'boss_ids', 'stage', 'team_size'], '领袖场景');
  const ids = list(spec.boss_ids ?? bossIds, 1, bossIds.length, '领袖').map((id) =>
    bossIds.find((key) => id === raw.bosses[key].name.split('：').at(-1)) ?? resolve(raw.bosses, id, '领袖'));
  if (ids.some((id) => !bossIds.includes(id)) || new Set(ids).size !== ids.length) fail('仅支持本版本第 15 回合的不同领袖');
  if (controlled) return profileTargets(ids, spec.state_ids);
  const stageId = stageKey(spec.stage);
  const teamSize = bounded(spec.team_size ?? 4, 1, 4, '存活玩家人数');
  return {
    ids, kind: 'round15', stage: stageId,
    meta: Object.fromEntries(ids.map((id) => [id, { ...bossMeta(id), pool_hp: game.bossPoolHp(id, teamSize) }])),
    options(id, seed) {
      const factions = setupMatchWaves(game, createRng(seed)).factions;
      const wave = buildBossWave(game, createRng(seed), factions, ROUND, { bossId: id, solo: true });
      if (!wave.spawns.some((spawn) => spawn.tag === 'boss')) fail(`指定波次未生成领袖 ${id}`);
      return {
        kind: 'hidden', stageId, bossId: id, waveId: wave.templateId, sharedBoss: new SharedBossPool(game.bossPoolHp(id, teamSize)),
        flags: { ...game.dp, layerGainsEnabled: bossLayerGainsEnabled(game), enemyScale: game.enemyScale(ROUND) },
        data, spawns: wave.spawns, routes: wave.routes, enemyOverrides: wave.overrides,
      };
    },
  };
}

const emptyDamage = () => ({ damage: 0, leader_damage: 0, types: {}, leader_types: {}, triggers: {}, element_gauge: 0, hits: 0,
  cold_damage: 0, scope_hits: 0, scope_eligible_hits: 0 });
const add = (object, key, value) => { object[key] = (object[key] ?? 0) + value; };

function ownerSlot(unit) {
  let owner = unit;
  while (owner?.ownerUnit && !owner.uid) owner = owner.ownerUnit;
  return owner?.uid;
}

function placeUnits(plan, profile) {
  const [y, x] = profile.position;
  const dummy = { x, y, hitArea: normHitArea(profile.hit_area ?? profile.hitArea) };
  const occupied = new Set(plan.units.filter((unit) => unit.row != null).map((unit) => `${unit.row},${unit.col}`));
  const placements = new Map();
  const positions = new Map(plan.units.filter((u) => u.row != null).map((u) => [u.uid, u]));
  const emitters = new Set();
  if (plan.recipients.size) {
    for (const unit of plan.units) {
      if (pieceBonds(game, plan.board.get(unit.uid)).includes('skillfulShip')) emitters.add(unit.uid);
    }
  }
  const neighbors = (a, b) => a && b && Math.abs(a.row - b.row) + Math.abs(a.col - b.col) <= 1;
  const alreadyCovered = (uid) => emitters.has(uid)
    || [...emitters].some((source) => neighbors(positions.get(uid), positions.get(source)));
  const priority = (unit) => plan.recipients.has(unit.uid) ? 0 : emitters.has(unit.uid) ? 1 : 2;
  // Roster order determines first choice of training tiles. Damage attribution is observational.
  const order = plan.recipients.size ? [...plan.units].sort((a,b) => priority(a) - priority(b)) : plan.units;
  for (const unit of order) {
    if (unit.row != null) continue;
    const def = data.getChess(unit.chessId, { skillIndex: unit.skillIndex, moduleId: unit.moduleId, potential: unit.potential });
    const scope = Math.max(0, ...unit.items.map((id) => scopeItems.get(id)?.radius ?? 0));
    const melee = def.position === 'MELEE';
    const anchors = emitters.has(unit.uid)
      ? [...plan.recipients].filter((uid) => !alreadyCovered(uid)).map((uid) => positions.get(uid)).filter(Boolean)
      : plan.recipients.has(unit.uid) ? [...emitters].map((uid) => positions.get(uid)).filter(Boolean) : [];
    const candidates = [];
    for (let row = 9; row <= 12; row++) {
      for (let col = 2; col <= 10; col++) {
        if (occupied.has(`${row},${col}`) || (row === y && col === x)) continue;
        const distance = Math.hypot(y - row, x - col);
        const overlaps = anchors.filter((anchor) => neighbors(anchor, { row, col })).length;
        for (const dir of unit.dir ? [unit.dir] : ['RIGHT', 'UP', 'DOWN', 'LEFT']) {
          const inRange = bodyInRange(dummy, absoluteRangeKeys(def.rangeGrid, row, col, dir));
          const armor = profile.mechanics?.armor_offset;
          const wrongSide = armor && (Math.abs(col - x) >= armor) !== Boolean(profile.mechanics.flank);
          const score = -1000 * overlaps + (!inRange ? 200 : 0) + (scope && distance <= scope ? 50 : 0) + (wrongSide ? 60 : 0)
            + Math.abs(distance - (melee ? 1 : 2)) + (col > x ? 0.01 : 0);
          candidates.push({ row, col, dir, score });
        }
      }
    }
    candidates.sort((a, b) => a.score - b.score);
    const { row, col, dir } = candidates[0] ?? {};
    if (row == null) fail(`${unit.uid}没有可用的训练格`);
    occupied.add(`${row},${col}`);
    positions.set(unit.uid, { row, col });
    placements.set(unit.uid, { row, col, dir });
  }
  return plan.units.map((unit) => ({ ...unit, ...placements.get(unit.uid) }));
}

function meanRate(events, intervals) {
  const duration = intervals.reduce((sum, [start, end]) => sum + (end - start), 0);
  if (!duration) return null;
  return events.reduce((sum, [t, hp]) => sum + (intervals.some(([start, end]) => start <= t && t < end) ? hp : 0), 0) / duration;
}

function damageRates(record, end, warmup) {
  const active = record.starts.map((start, i) => [start, record.ends[i] ?? end]).filter(([start, stop]) => stop > start);
  const cycle = record.starts.length > 1 ? [[record.starts[0], record.starts.at(-1)]] : [];
  return {
    skill_dps: meanRate(record.events, active),
    cycle_dps: meanRate(record.events, cycle),
    warmed_dps: warmup != null && warmup < end ? meanRate(record.events, [[warmup, end]]) : null,
  };
}

function sample(target, id, plan, bonds, seed, times, lockLayers, placed) {
  const end = plan.effective;
  const options = target.options(id, seed);
  const flags = { ...options.flags, ...(lockLayers ? { layerGainsEnabled: false } : {}) };
  const battle = new Battle({
    ...options, flags, seed, modeId: MODE, round: ROUND, timeLimit: end, autoFinish: false, recordEvents: false, logger,
    players: [{ playerId: 'analysis', coords: 'field', side: 'L', units: placed, bonds: structuredClone(bonds) }],
  });
  const appointments = [];
  const warnings = new Set();
  for (const unit of battle.allyUnits) {
    if (!battle.grid.canStand(unit.homeR, unit.homeC, { ranged: unit.def.position === 'RANGED' })) {
      fail(`${unit.name}无法部署在 ${unit.homeR},${unit.homeC}，请核对场地和站位`);
    }
    const deployment = placed.find((piece) => piece.uid === unit.uid)?.deployment;
    if (deployment > 0) {
      unit.deferDeploy = true;
      appointments.push([unit, deployment]);
    }
  }
  const all = new Map(placed.map((unit) => [unit.uid, {
    ...emptyDamage(), starts: [], ends: [], deployments: [], egirRevives: [], events: [], attempts: 0, first_deploy_s: null,
  }]));
  const opById = new Map(battle.allyUnits.filter((u) => all.has(u.uid)).map((u) => [u.id, u]));
  // The pinned S3 snapshots ATK when it locks a tile. A tile stays locked until all three delayed blasts resolve.
  const bombardments = new Map();
  for (const unit of opById.values()) {
    if (skillOf(unit.def)?.id === 'skchr_clemnt_3') {
      const launches = [];
      all.get(unit.uid).bombardments = launches;
      bombardments.set(unit.id, { unit, launches, byTile: new Map(), currentPulse: null });
    }
  }
  const team = emptyDamage();
  const focus = emptyDamage();
  const affected = new Map();
  const targetsSeen = new Map();
  const hasScopes = plan.units.some((unit) => unit.items.some((id) => scopeItems.has(id)));
  const scopesOf = (source) => hasScopes && source?.kind === 'op'
    ? itemGrants(battle, source).map((grant) => scopeItems.get(grant.id)).filter(Boolean) : [];
  const isLeader = (unit) => target.kind === 'fixed' || unit.isBoss;
  const state = target.meta[id].mechanics;
  const withinOutput = () => !plan.windows || plan.windows.some(([start, stop]) => start <= battle.time && battle.time < stop);
  let hitCapCancellations = 0;
  const fx = battle.fx.bind(battle);
  battle.fx = (kind, payload) => {
    if (kind === 'hitCap' && withinOutput()) hitCapCancellations++;
    if (kind === 'revive' && payload.src === 'bond:egirShip') {
      const revived = opById.get(payload.id);
      if (revived) all.get(revived.uid).egirRevives.push(battle.time);
    }
    if (kind === 'lock' && bombardments.has(payload.src)) {
      const observer = bombardments.get(payload.src);
      const buff = observer.unit.findBuff('inspire');
      const launch = { lock_s: round(battle.time), in_output_window: withinOutput(), attack: observer.unit.s.atk,
        inspiration: buff?.data?.val ?? 0, source: buff?.source?.uid ?? null, hits_s: [], leader_hits_s: [] };
      observer.launches.push(launch);
      observer.byTile.set(`${payload.x},${payload.y}`, launch);
    }
    if (kind === 'blast' && bombardments.has(payload.id)) {
      const observer = bombardments.get(payload.id);
      observer.currentPulse = { launch: observer.byTile.get(`${payload.x},${payload.y}`), hit: false, leaderHit: false };
    }
    return fx(kind, payload);
  };
  battle.on('hit', ({ source, credit, target: enemy }) => {
    if (enemy.side !== 'enemy' || !isLeader(enemy)) return;
    const record = all.get(ownerSlot(credit) ?? ownerSlot(source));
    if (record) record.attempts++;
  });
  if (state?.armor) {
    battle.on('damageApplying', (event) => {
      const { source, target: enemy } = event;
      if (isLeader(enemy) && (!source || Math.abs(source.x - enemy.x) >= state.armor_offset)) event.amount *= state.armor;
    });
  }
  let scopeBoundaryCorrections = 0;
  if (hasScopes) {
    battle.on('hit', ({ source, target: enemy, dmg }) => {
      if (enemy.side !== 'enemy' || dmg.type === 'element' || !source) return;
      const distance = Math.hypot(enemy.x - source.x, enemy.y - source.y);
      // The pinned implementation has already applied this multiplier here.
      // PRTS records a strict centre distance greater than the item radius.
      for (const scope of scopesOf(source)) {
        if (distance >= scope.radius - 1e-6 && distance <= scope.radius) {
          dmg.mul /= scope.damage_scale;
          scopeBoundaryCorrections++;
        }
      }
    }, { priority: -1000 });
  }
  battle.on('hpChanged', (event) => {
    const { source, credit, target: enemy, dmg, hpRemoved, kind } = event;
    if (!(hpRemoved > 0)) return;
    if (enemy.side !== 'enemy' || (credit?.side !== 'ally' && source?.side !== 'ally')) return;
    const slot = ownerSlot(credit) ?? ownerSlot(source);
    const leader = isLeader(enemy);
    if (state && leader) enemy.hp = enemy.s.maxHp * (state.hp_ratio ?? 1);
    if (!withinOutput()) return;
    const type = kind === 'hpLoss' ? 'hp_loss' : (dmg?.type ?? 'unclassified');
    const tags = Array.isArray(dmg?.tags) ? dmg.tags : [...(dmg?.tags ?? [])];
    if (tags.includes('clemnt:bomb')) {
      const pulse = bombardments.get(source?.id)?.currentPulse;
      if (pulse?.launch && !pulse.hit) {
        pulse.launch.hits_s.push(round(battle.time));
        pulse.hit = true;
      }
      if (pulse?.launch && leader && !pulse.leaderHit) {
        pulse.launch.leader_hits_s.push(round(battle.time));
        pulse.leaderHit = true;
      }
    }
    const triggers = tags.filter((tag) => typeof tag === 'string' && tag.startsWith('bond:'));
    const cold = enemy.s.flags.cold || enemy.s.flags.frozen;
    const scopes = kind === 'damage' ? scopesOf(source) : [];
    const distance = scopes.length ? Math.hypot(enemy.x - source.x, enemy.y - source.y) : null;
    const accumulators = [team, all.get(slot), ...(plan.focus.includes(slot) ? [focus] : [])];
    if (all.has(slot) && leader) all.get(slot).events.push([battle.time, hpRemoved]);
    for (const stats of accumulators) {
      if (!stats) continue;
      stats.damage += hpRemoved;
      stats.hits++;
      add(stats.types, type, hpRemoved);
      for (const tag of triggers) add(stats.triggers, tag, hpRemoved);
      if (cold) stats.cold_damage += hpRemoved;
      if (distance != null) {
        stats.scope_hits++;
        if (scopes.every((scope) => distance > scope.radius)) stats.scope_eligible_hits++;
      }
      if (leader) {
        stats.leader_damage += hpRemoved;
        add(stats.leader_types, type, hpRemoved);
      }
    }
  });
  battle.on('elementApplied', ({ source, credit, target: enemy, amount }) => {
    if (enemy.side !== 'enemy' || !withinOutput()) return;
    const slot = ownerSlot(credit) ?? ownerSlot(source);
    team.element_gauge += amount;
    if (all.has(slot)) all.get(slot).element_gauge += amount;
    if (plan.focus.includes(slot)) focus.element_gauge += amount;
  });
  for (const [hook, key] of [['skillStart', 'starts'], ['skillEnd', 'ends']]) {
    battle.on(hook, ({ unit }) => {
      const record = all.get(unit.uid);
      if (record) record[key].push(battle.time);
    });
  }
  battle.on('deploy', ({ unit }) => {
    const record = all.get(unit.uid);
    if (record) {
      record.first_deploy_s ??= battle.time;
      record.deployments.push(battle.time);
    }
  });
  battle.on('enemySpawn', ({ unit, enemy }) => {
    const spawned = enemy ?? unit;
    if (!spawned || !isLeader(spawned)) return;
    if (state) {
      spawned.profile.noAttack = true;
      const scale = state.phys_arts ?? 1;
      const dodge = state.dodge ?? 0;
      battle.addBuff(spawned, { key: 'bot:leader_profile', persist: true,
        mods: { physTakenMul: scale, artsTakenMul: scale, dodgePhys: dodge, dodgeArts: dodge },
        flags: { unblockable: Boolean(state.unblockable) } });
      spawned.hp = spawned.s.maxHp * (state.hp_ratio ?? 1);
    }
    targetsSeen.set(spawned.defId, statsOf(spawned.s));
  });
  battle.start();
  for (const [unit, time] of appointments) {
    battle.after(time, () => {
      unit.deferDeploy = false;
      if (!battle._deploy(unit)) warnings.add(`${unit.name}在 ${time} 秒部署失败`);
    });
  }
  if (state?.ally_aspd) {
    for (const unit of battle.allyUnits.filter((ally) => ally.kind === 'op')) {
      battle.addBuff(unit, { key: 'bot:acid_rain', persist: true, mods: { aspd: state.ally_aspd } });
    }
  }
  for (const unit of battle.allyUnits) {
    if (unit.kind !== 'op' || !all.has(unit.uid)) continue;
    const kit = skillOf(unit.def);
    if (kit && !['skills', 'kit'].includes(kit.implementation)) warnings.add(`${unit.name}使用通用技能近似`);
    affected.set(unit.uid, {
      id: unit.defId, name: unit.name, skill: kit, elite: unit.def.golden, base: statsOf(unit.def.stats),
      opening: statsOf(unit.s), module: unit.def.loadout?.moduleId ?? null,
      module_level: unit.def.raw?.module?.level ?? null,
      potential: unit.def.loadout?.potential ?? null, cultivation: unit.cultivate ?? 0,
      initially_deployed: unit.deployed, range: unit.rangeGrid,
      agility_covered: Boolean(unit.findBuff('bond:skillfulShip')),
      devour: unit.findBuff('bond:egir:devour')?.mods ?? null,
    });
    if (!unit.deployed && !unit.isDown && !unit.deferDeploy) warnings.add(`${unit.name}未完成初始部署，请检查地格和职业`);
  }

  const timeline = [];
  for (const time of times) {
    // A frame with timestamp t resolves in [t, t+1/30). t=0 is the pre-hit baseline.
    while (!battle.finished && battle.time < Math.min(time, end) - 1e-7) battle.step();
    timeline.push({ t: time, damage: focus.damage, leader_damage: focus.leader_damage,
      team_damage: team.damage, team_leader_damage: team.leader_damage,
      leader_hp: options.sharedBoss?.hp ?? null });
  }
  if (battle.errorCount || battle.contentFault) warnings.add(`引擎记录了 ${battle.errorCount || 1} 个异常`);
  if (end > 0 && !targetsSeen.size) warnings.add('战斗窗口内未观测到目标');
  const records = Object.fromEntries([...all].map(([slot, record]) => {
    const { events, ...rest } = record;
    return [slot, { ...rest, ...damageRates(record, Math.min(end, battle.time), plan.warmup) }];
  }));
  return {
    timeline, focus, team, units: records, panels: Object.fromEntries(affected),
    targets_seen: Object.fromEntries(targetsSeen), stopped_s: battle.time,
    end_reason: battle.reason ?? 'window', warnings: [...warnings], scope_boundary_corrections: scopeBoundaryCorrections,
    hit_cap_cancellations: hitCapCancellations,
  };
}

const round = (n) => Math.round(n * 1000) / 1000;
const mean = (values) => round(values.reduce((total, n) => total + n, 0) / values.length);

function averageStats(rows) {
  const result = {};
  for (const key of Object.keys(emptyDamage())) {
    if (typeof rows[0][key] === 'object') {
      const names = new Set(rows.flatMap((row) => Object.keys(row[key])));
      result[key] = Object.fromEntries([...names].map((name) => [name, mean(rows.map((row) => row[key][name] ?? 0))]));
    } else result[key] = mean(rows.map((row) => row[key]));
  }
  return result;
}

function summarize(rows, metric) {
  const { panels, targets_seen } = rows[0];
  const values = rows.map((row) => row.focus[metric]);
  const teamValues = rows.map((row) => row.team[metric]);
  const teamTotal = teamValues.reduce((sum, damage) => sum + damage, 0);
  const units = {};
  for (const slot of Object.keys(rows[0].units)) {
    const combat = rows.map((row) => row.units[slot]);
    const starts = combat.flatMap((entry) => entry.starts.length ? [entry.starts[0]] : []);
    const deploys = combat.map((entry) => entry.first_deploy_s).filter((time) => time != null);
    const damage = combat.map((entry) => entry[metric]);
    units[slot] = { ...averageStats(combat), first_start_s: starts.length ? mean(starts) : null,
      seed_values: damage.map(round),
      team_share: teamTotal > 0 ? damage.reduce((sum, amount) => sum + amount, 0) / teamTotal : null,
      first_deploy_s: deploys.length ? mean(deploys) : null,
      starts_seen: starts.length, attempts: combat.reduce((sum, record) => sum + record.attempts + record.hits, 0),
      times_first_seed: { start: combat[0].starts.map(round), end: combat[0].ends.map(round) } };
    units[slot].deployments_first_seed = combat[0].deployments.map(round);
    if (combat.some((r) => r.egirRevives.length)) {
      units[slot].egir_revives_s_by_seed = combat.map((r) => r.egirRevives.map(round));
    }
    if (combat[0].bombardments) {
      units[slot].bombardments_first_seed = combat[0].bombardments;
      units[slot].bombardment_counts_by_seed = combat.map((r) => {
        const locks = r.bombardments.filter((b) => b.in_output_window);
        const hits = (shots) => shots.reduce((n, b) => n + b.leader_hits_s.length, 0);
        return { locks: locks.length, inspired_locks: locks.filter((b) => b.inspiration > 0).length,
          leader_hit_pulses: hits(r.bombardments),
          inspired_leader_hit_pulses: hits(r.bombardments.filter((b) => b.inspiration > 0)) };
      });
    }
    for (const rate of ['skill_dps', 'cycle_dps', 'warmed_dps']) {
      const measured = combat.map((entry) => entry[rate]).filter((entry) => entry != null);
      units[slot][rate] = measured.length ? mean(measured) : null;
    }
  }
  const timeline = rows[0].timeline.map((point, i) => Object.fromEntries(
    Object.entries(point).map(([key, value]) => [key, value == null ? null : mean(rows.map((row) => row.timeline[i][key]))]),
  ));
  return {
    focus: averageStats(rows.map((row) => row.focus)), team: averageStats(rows.map((row) => row.team)), units, timeline,
    panels_first_seed: panels, targets_first_seed: targets_seen,
    seed_values: values.map(round), team_seed_values: teamValues.map(round), range: [round(Math.min(...values)), round(Math.max(...values))],
    actual_span_s: [round(Math.min(...rows.map((row) => row.stopped_s))), round(Math.max(...rows.map((row) => row.stopped_s)))],
    end_reasons: [...new Set(rows.map((row) => row.end_reason))],
    warnings: [...new Set(rows.flatMap((row) => row.warnings))],
    hit_cap_cancellations: rows.reduce((sum, row) => sum + row.hit_cap_cancellations, 0),
    scope_boundary_corrections: rows.reduce((n, row) => n + row.scope_boundary_corrections, 0),
  };
}

function zeroBrackets(differences, includeInitialZero) {
  const brackets = [];
  let previous = null;
  for (const [x, delta] of differences) {
    if (delta === 0) {
      if (previous || includeInitialZero) brackets.push([x, x]);
      previous = null;
    } else {
      if (previous && previous[1] * delta < 0) brackets.push([previous[0], x]);
      previous = [x, delta];
    }
  }
  return brackets;
}

function comparePoints(a, b, axis, times, target) {
  const read = (point) => target ? point.target_values[target] : point;
  const differences = a.points.map((point, index) => {
    const value = read(point).value;
    const base = read(b.points[index]).value;
    return [point.x, round(value - base), base ? round(100 * (value - base) / base) : null,
      value + base ? round(value / (value + base)) : null];
  });
  const timeDifferences = axis ? null : times.map((time, index) => [
    time, round(read(a.points[0]).timeline[index] - read(b.points[0]).timeline[index]),
  ]);
  return {
    differences, brackets: axis ? zeroBrackets(differences, true) : [],
    time_brackets_s: timeDifferences ? zeroBrackets(timeDifferences, false) : null,
    largest_gap: differences.reduce((best, row) => Math.abs(row[1]) > Math.abs(best[1]) ? row : best),
  };
}

function compare(series, pairs, axis, times, targets) {
  return pairs.map(([left, right]) => {
    const a = series.find((plan) => plan.label === left);
    const b = series.find((plan) => plan.label === right);
    return {
      left, right, targets: Object.fromEntries(targets.map((id) => [id, comparePoints(a, b, axis, times, id)])),
      ...(a.points[0].value != null ? comparePoints(a, b, axis, times, null) : {}),
    };
  });
}

function aggregationFor(input, target) {
  if ((input.aggregation == null || input.aggregation === false) && input.weights == null) return null;
  if (input.aggregation !== true) fail('加权汇总需要明确设置 aggregation=true');
  const weights = input.weights;
  const groups = target.ids.map((id) => target.meta[id].boss_id ?? id);
  const distinct = [...new Set(groups)];
  if (weights != null) {
    object(weights, target.ids, '目标状态权重');
    if (target.ids.some((id) => !Object.hasOwn(weights, id))) fail('权重必须覆盖每个选中的目标状态');
  }
  const mass = target.ids.map((id, i) => weights == null ? 1 / groups.filter((group) => group === groups[i]).length
    : bounded(weights[id], 0, 1e6, `${id}权重`, false));
  const sum = mass.reduce((a, b) => a + b, 0);
  if (!(sum > 0)) fail('目标权重之和须大于零');
  return {
    weights: Object.fromEntries(target.ids.map((id, i) => [id, mass[i] / sum])),
    method: weights ? '使用输入的目标状态权重并归一化' : `${distinct.length} 个领袖等权，同领袖所列状态等权`,
  };
}

const BATCH_MAX_SCENES = 96;
const BATCH_MAX_SECONDS = 9000;

// Each position is one (plan, sweep point, target, seed) in stable row-major order.
function splitScenes(cells, trials) {
  const ranges = [];
  let start = 0, scenes = 0, seconds = 0;
  for (const { plan } of cells) {
    for (let i = 0; i < trials; i++) {
      if (scenes === BATCH_MAX_SCENES || seconds + plan.effective > BATCH_MAX_SECONDS) {
        ranges.push([start, start + scenes]);
        start += scenes;
        scenes = 0;
        seconds = 0;
      }
      scenes++;
      seconds += plan.effective;
    }
  }
  ranges.push([start, start + scenes]);
  return ranges;
}

// Cells split at a seed boundary are summarized from the original sample rows so
// that conditional means, observed triggers and the first-seed panel stay exact.
function* storedFightSummaries(total, trials, metric) {
  const ranges = JSON.parse(readFileSync('/batches/index.json', 'utf8'));
  let next = 0;
  let samples = [];
  for (const [start, end] of ranges) {
    if (start !== next || end <= start || end > total) fail('分批结果的场次不连续');
    const part = JSON.parse(readFileSync(`/batches/${start}.json`, 'utf8'));
    for (const block of part.blocks) {
      if (block.start !== next) fail('分批结果的种子不连续');
      if (block.summary) {
        if (samples.length || next % trials) fail('整组种子与部分结果重叠');
        next += trials;
        yield block.summary;
      } else {
        samples.push(...block.samples);
        next += block.samples.length;
        if (samples.length > trials) fail('分批种子超过该组试次数');
        if (samples.length === trials) {
          yield summarize(samples, metric);
          samples = [];
        }
      }
    }
    if (next !== end) fail('分批缺少种子结果');
  }
  if (samples.length || next !== total) fail('分批结果未覆盖所有场次');
}

let failureStage = 'preflight';
let sampledScenes = 0;

function checkPlans(plans, check) {
  const valid = [];
  const rejected = [];
  for (const [index, plan] of plans.entries()) {
    try {
      valid.push(check(plan));
    } catch (error) {
      rejected.push({ plan: typeof plan?.label === 'string' ? plan.label : `#${index + 1}`,
        reason: String(error.message).slice(0, 220) });
    }
  }
  if (rejected.length) {
    const error = new RangeError(rejected.map(({ plan, reason }) => `${plan}（${reason}）`).join('、'));
    error.rejectedPlans = rejected;
    throw error;
  }
  return valid;
}

function experiment(input, skillPreferences, playerSkills, batch) {
  object(input, ['plans', 'target', 'time_s', 'seed', 'trials', 'sample_every_s', 'sweep', 'compare', 'metric', 'lock_layers',
    'model', 'aggregation', 'weights'], '实验');
  const model = input.model ?? (input.target?.kind === 'round15' ? 'L3' : 'L1');
  if (!['L1', 'L2', 'L3'].includes(model)) fail('model 使用 L1、L2 或 L3');
  const target = targetsFor(input.target, model);
  const aggregation = aggregationFor(input, target);
  const time = bounded(input.time_s ?? 120, 5, 180, '时窗', false);
  const every = bounded(input.sample_every_s ?? 10, 1, 90, '采样间隔', false);
  const seed = bounded(input.seed ?? 42, 1, 4_294_967_000, '种子');
  const lockLayers = input.lock_layers ?? true;
  if (typeof lockLayers !== 'boolean') fail('lock_layers 需为布尔值');
  const plans = checkPlans(list(input.plans, 1, 32, '方案'), (p) => compilePlan(p, model, time, skillPreferences));
  if (new Set(plans.map((p) => p.label)).size !== plans.length) fail('方案名称不能重复');
  const axis = input.sweep == null ? null : object(input.sweep, ['bond', 'values'], '扫描');
  const sweep = axis ? resolve(raw.bonds, axis.bond, '扫描盟约') : null;
  const points = axis ? list(axis.values, 2, 16, '扫描点').map((x) => bounded(x, 0, 999, '扫描层数')) : [null];
  if (axis && points.some((x, i) => i > 0 && x <= points[i - 1])) fail('扫描层数需要严格递增');
  const pairs = list(input.compare ?? plans.slice(1).map((p) => [p.label, plans[0].label]), 0, 64, '比较对');
  for (const pair of pairs) {
    list(pair, 2, 2, '比较对');
    if (pair[0] === pair[1] || pair.some((key) => !plans.some((plan) => plan.label === key))) fail('比较对需要填写不同的方案名称');
  }
  const corrections = applyPlayerSkills(plans, skillPreferences, playerSkills);
  const resolvedPairs = correctSkillLabels(plans, pairs, corrections);
  const trials = bounded(input.trials ?? (target.ids.length > 2 ? 2 : 4), 1, 128, '每场种子数');
  const times = [0];
  for (let t = every; t < time - 1e-7; t += every) times.push(round(t));
  if (times.length > 45) fail('采样点过多，请增加 sample_every_s');
  times.push(time);
  const metric = input.metric ?? 'leader_damage';
  if (!['damage', 'leader_damage'].includes(metric)) fail('metric 使用 leader_damage 或 damage');
  const cells = [];
  const prepared = checkPlans(plans, (plan) => {
    const placements = Object.fromEntries(target.ids.map((id) => [id,
      model === 'L3' ? plan.units : placeUnits(plan, target.meta[id])]));
    const bondRows = points.map((x) => planBonds(plan, sweep, x));
    for (const bonds of bondRows) {
      for (const id of target.ids) cells.push({ id, plan, bonds, placed: placements[id] });
    }
    return { plan, placements, bondRows };
  });
  const total = cells.length * trials;
  const ranges = splitScenes(cells, trials);
  if ((!batch && ranges.length > 1) || batch?.mode === 'plan') return {
    batch_plan: { ranges, simulations: total,
      axes: { plans: plans.map((plan) => plan.label), points, targets: target.ids, seed, trials } },
  };

  function runSamples(cell, first, stop) {
    const samples = [];
    for (let i = first; i < stop; i++) {
      samples.push(sample(target, cell.id, cell.plan, cell.bonds, seed + i, times, lockLayers, cell.placed));
      sampledScenes++;
    }
    return samples;
  }

  if (batch?.mode === 'sample') {
    const start = bounded(batch.start, 0, total - 1, '分批起点');
    const end = bounded(batch.end, start + 1, total, '分批终点');
    if (!ranges.some(([low, high]) => start >= low && end <= high)) fail('分批超过单次仿真上限');
    failureStage = 'simulation';
    const blocks = [];
    for (let pos = start; pos < end;) {
      const index = Math.floor(pos / trials);
      const first = pos % trials;
      const stop = Math.min(trials, first + end - pos);
      const samples = runSamples(cells[index], first, stop);
      blocks.push(first === 0 && stop === trials ? { start: pos, summary: summarize(samples, metric) }
        : { start: pos, samples });
      pos += stop - first;
    }
    return { blocks };
  }

  failureStage = batch?.mode === 'assemble' ? 'assembly' : 'simulation';
  const saved = batch?.mode === 'assemble' ? storedFightSummaries(total, trials, metric) : null;
  let cellIndex = 0;
  const results = [];
  const warnings = new Set();
  for (const { plan, placements, bondRows } of prepared) {
    const exposure = plan.windows ? plan.windows.reduce((sum, [start, end]) => sum + end - start, 0) : plan.effective;
    const rows = [];
    for (const [pointIndex, x] of points.entries()) {
      const bonds = bondRows[pointIndex];
      const fights = target.ids.map((id) => {
        const cell = cells[cellIndex++];
        const summary = saved ? saved.next().value : summarize(runSamples(cell, 0, trials), metric);
        if (!summary) fail('分批缺少目标状态');
        if (model !== 'L3' && exposure > 0) {
          for (const slot of plan.focus) {
            if (!summary.units[slot].attempts) summary.warnings.push(`${plan.label} · ${target.meta[id].label ?? '固定目标'} · ${slot} 未观察到命中事件，请核对站位、朝向、部署及技能窗口`);
          }
        }
        for (const warning of summary.warnings) warnings.add(warning);
        const value = summary.focus[metric];
        const team = summary.team[metric];
        return { target: id, ...summary, window_dps: round(value / time), effective_dps: exposure ? round(value / exposure) : null,
          focus_share: team ? round(value / team) : null };
      });
      const targetValues = Object.fromEntries(fights.map((fight) => [fight.target, {
        value: fight.focus[metric], timeline: fight.timeline.map((p) => p[metric]),
      }]));
      const weighted = (values) => round(target.ids.reduce((sum, id) => sum + values(id) * aggregation.weights[id], 0));
      const summary = aggregation ? {
        value: weighted((id) => targetValues[id].value),
        timeline: times.map((_, i) => weighted((id) => targetValues[id].timeline[i])),
      } : (target.ids.length === 1 ? targetValues[target.ids[0]] : {});
      rows.push({
        x, bonds, fights, target_values: targetValues, ...summary,
        complete: fights.every((fight) => !fight.warnings.length),
      });
    }
    const roster = plan.units.map((unit) => ({
      ...unit, name: raw.chess[unit.chessId].name, bonds: pieceBonds(game, plan.board.get(unit.uid)),
    }));
    results.push({ label: plan.label, focus: plan.focus, roster, layers: plan.layers, points: rows,
      effective_output_s: plan.effective, warmup_s: plan.warmup, output_windows_s: plan.windows,
      placements: Object.fromEntries(target.ids.map((id) => [id, Object.fromEntries(placements[id].map(
        ({ uid, row, col, dir }) => [uid, [row, col, dir]]))])),
    });
  }
  if (saved && !saved.next().done) fail('分批含有额外目标状态');
  const layerIds = new Set([...plans.flatMap((plan) => Object.keys(plan.layers)), ...(sweep ? [sweep] : [])]);
  return {
    version: VERSION, mode: MODE, model, round: ROUND, targets: target.meta, target_kind: target.kind, stage: target.stage ?? 'fixed',
    layer_names: Object.fromEntries([...layerIds].map((id) => [id, raw.bonds[id].name])),
    ...(aggregation ? { aggregation } : {}),
    metric, seeds: Array.from({ length: trials }, (_, i) => seed + i), simulations: total, times,
    window_s: time, lock_layers: lockLayers, sweep: sweep ? { id: sweep, name: raw.bonds[sweep].name, points } : null,
    plans: results, comparisons: compare(results, resolvedPairs, sweep, times, target.ids),
    comparison_columns: ['layer', 'left_minus_right', 'difference_pct_of_right', 'left_share_of_pair'],
    warnings: [...warnings],
    complete: warnings.size === 0,
    conditions: [
      target.kind === 'round15' ? '终极模拟第 15 回合，单边出战；应用实际领袖及杂兵波次、领袖血池和限伤；无队友、无联防与前轮状态。' :
        target.kind === 'round15_profile' ? '第15回合固定领袖，固定血线与受击状态，沿用免疫、防抗及单段限伤。排除领袖行动和附属敌人，伤害为可持续施加量。' :
          '受控常驻目标，按输入面板。领袖型阈值可设置，固定自定义靶使用训练场结算。',
      '同一目标内各方案使用相同种子编号；闪避、暴击、装备和其他随机触发仍按种子抽样。狙击镜按中心距严格大于3格。',
      ...(model === 'L2' ? ['有效输出时间视为从同一开场起算的终止时间。分段窗口只统计窗口内伤害，未改变技力、随机及暖机轴。'] : []),
      ...(target.ids.includes('boss_16:shield') || target.ids.includes('boss_16') ?
        ['固定鳍盾按 PRTS 物法减伤 75%，锁定上游的地图模型配置为 70%。'] : []),
      ...(aggregation ? [aggregation.method] : []),
      lockLayers ? '固定开场盟约层数，关闭局内层数成长。' : '使用该场地的局内层数成长规则。',
      '战斗和部分技能时点来自同人引擎，游戏录像可能与之不同。局外合成和运营成本须作为共同对照另行核对。',
    ],
  };
}

try {
  const request = JSON.parse(readFileSync(0, 'utf-8'));
  const skillPreferences = new Map(Object.entries(request.skill_preferences ?? {}));
  const playerSkills = request.player_skills == null ? null : new Map(Object.entries(request.player_skills));
  const result = request.operation === 'lookup'
    ? lookup(request.input, skillPreferences) : experiment(request.input, skillPreferences, playerSkills, request.batch);
  process.stdout.write(JSON.stringify(result));
} catch (error) {
  process.stdout.write(JSON.stringify({ error: String(error?.message ?? error).slice(0, 280),
    failure_stage: failureStage, simulations: sampledScenes,
    ...(error.rejectedPlans ? { rejected_plans: error.rejectedPlans } : {}) }));
}
