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
const { botChargeMode } = await fromEngine('server/sim/skills.js');
const { botRules } = await fromEngine('server/sim/content/bosses.js');
const { skillSpecSource } = await fromEngine('server/sim/content/index.js');
const { battleEffectOf, hasBattleEffect, itemGrants } = await fromEngine('server/sim/content/items/battle.js');
const { DataSource, isShopItem } = await fromEngine('server/sim/simdata.js');
const { GameData } = await fromEngine('server/match/gamedata.js');
const { computeBonds, pieceBonds } = await fromEngine('server/match/bondsMeta.js');
const { buildBossWave, setupMatchWaves } = await fromEngine('server/match/waves.js');
const { bossLayerGainsEnabled } = await fromEngine('server/match/finalAssault.js');
const { createRng } = await fromEngine('server/sim/rng.js');
const { equipmentCapacity, itemForbidsDiy } = await fromEngine('shared/itemRules.js');
const { GEO } = await fromEngine('shared/constants.js');
const { TICK, MIN_DAMAGE_RATIO } = await fromEngine('server/sim/constants.js');
const { mitigate, calculateBaseDamage } = await fromEngine('server/sim/attack/calculation.js');
const { absoluteRangeKeys } = await fromEngine('server/sim/targeting.js');
const { dirVec } = await fromEngine('server/sim/dir.js');
const { bodyInRange, normHitArea } = await fromEngine('server/sim/body.js');

const { diyPool, diyRecordOf, validateDiyPicks, isDiyModule, lockedSelection } = await fromEngine('shared/diy.js');
const { diyGameData } = await fromEngine('server/match/player/diy.js');
const { KITTED_CHARS } = await fromEngine('server/sim/content/kits/index.js');
const game = new GameData(raw, MODE);
const data = new DataSource(raw);
const boardOperators = Object.values(raw.chess).filter((op) => op.visible && !op.isHidden && !op.isDiy);
// Strategy rewards can fight when explicitly selected. Never enumerate them in the shop pool.
const playable = (op) => !op.isDiy && ((op.visible && !op.isHidden) || (op.isHidden && op.equipSlotNum > game.equipPerChess));
const selectableOperators = Object.values(raw.chess).filter(playable);
const bossIds = Object.keys(game.roundCfg(ROUND).bossTemplates);
const scopeItems = new Map(Object.values(raw.items).filter((item) => battleEffectOf(item.id) === 'eff_acarm063')
  .map((item) => [item.id, item.params]));
const scopeRadius = Math.max(0, ...[...scopeItems.values()].map(item => item.radius));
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
  if (Object.hasOwn(raw.chess, name) && playable(raw.chess[name])) {
    if (elite != null && Boolean(raw.chess[name].isGolden) !== elite) fail(`${name} 的精锐状态和 elite 冲突`);
    return name;
  }
  return resolve(raw.chess, name, '干员', (op) => playable(op) && Boolean(op.isGolden) === (elite ?? true));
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

function chargeInfo(s, cost = s.spCost) {
  const count = s.maxCharges ?? s.maxChargeTime ?? 1;
  if (count <= 1) return {};
  return {max_charges: count, full_sp: count * cost, charge_mode: botChargeMode(s.id ?? s.skillId)};
}

function skillOf(def) {
  const s = def.skill;
  if (!s) return null;
  return { number: s.index + 1, id: s.id, name: s.name, level: def.raw?.skill?.level ?? (def.golden ? 7 : 4),
    activation: s.skillType, sp_type: s.spType, initial_sp: s.initSp, cost_sp: s.spCost, duration_s: s.duration, ...chargeInfo(s),
    duration_type: s.durationType, trigger: s.trigger?.rule ?? null, implementation: skillSpecSource(def) };
}

function moduleMeta(mod) {
  const entry = { id: mod.uniEquipId ?? mod.id, level: mod.level ?? mod.stage ?? null,
    name: mod.name ?? null, type: mod.typeName ?? mod.type ?? null };
  const trait = mod.traitOverride;
  const text = [trait?.desc, trait?.moduleDesc].filter((s) => typeof s === 'string' && s.trim());
  if (text.length) entry.trait = [...new Set(text)].join('\n');
  return entry;
}

function resolveModuleSelection(value, mods, name) {
  if (value == null) return null;
  if (typeof value !== 'string') fail(`${name}的模组须填写名称、类型、ID或无模组`);
  const text = value.trim();
  if (!text || /^(?:none|无|无模组|不带模组|不携带模组|不装备模组|不使用模组)$/i.test(text)) return 'none';
  const normalize = (s) => String(s ?? '').trim().replace(/^[《「“"\s]+|[》」”"\s]+$/g, '')
    .replace(/Δ|δ/g, 'D').toUpperCase();
  const query = normalize(text).replace(/\s*模组$/, '').trim();
  const available = (mods ?? []).filter((m) => m?.uniEquipId);
  const exact = available.filter((m) => m.uniEquipId === text);
  const matches = exact.length ? exact : available.filter((m) => {
    const type = normalize(m.typeName);
    return normalize(m.name) === query || (type && (type === query || type.split('-').at(-1) === query));
  });
  if (matches.length === 1) return matches[0].uniEquipId;
  const choices = available.map((m) => [m.name, m.typeName, m.uniEquipId].filter(Boolean).join(' / ')).join('；');
  if (matches.length > 1) fail(`${name}的模组“${text}”有多个匹配，请使用完整名称或ID。可选：${choices}`);
  fail(`${name}没有模组“${text}”。可选：${choices || '无'}；不携带请填 none`);
}

// Resolve self-selected operators through the engine's native slots and loadouts.
// Each plan has an independent record map, even when two plans reuse slot #1.
const selfPicks = new Map([5, 6].map(tier => [tier,
  diyPool(tier, { data: raw, kitted: KITTED_CHARS })]));
const pickDefaults = new Map([['维什戴尔', 2], ['赤刃明霄陈', 3], ['莫菲丝', 3]]);
function pickId(name, tier) {
  if (!selfPicks.has(tier)) fail('自选干员等阶只能为5或6');
  const ids = selfPicks.get(tier).filter(id => id === name || raw.backups.units[id]?.name === name);
  if (ids.length > 1) fail('存在多个自选干员，请使用 charId');
  return ids[0];
}

function selfPick(charId, tier, elite, index, skill, moduleId, potential) {
  const slots = Object.entries(raw.backups.diy.slots).filter(([, slot]) => slot.tier === tier);
  if (!slots[index] || index >= raw.config.diyBringLimits[tier]) fail('超出本局同阶自选干员人数限制');
  const [base, slot] = slots[index];
  const name = raw.backups.units[charId].name;
  const locked = lockedSelection(raw, tier, charId);
  const skillIndex = skill == null ? (locked?.skillIndex ?? (pickDefaults.get(name) ?? 1) - 1)
    : bounded(skill, 1, 3, '技能编号') - 1;
  const pick = { charId, skillIndex, uniEquipId: moduleId };
  const gold = diyRecordOf(raw.chess[slot.goldenId], pick, raw, { potential });
  if (!gold) fail(name + '的自选技能或模组不合法，请核对原型锁定及可选模组');
  if (moduleId == null) pick.uniEquipId = locked ? locked.uniEquipId : (gold.modules?.find(isDiyModule)?.uniEquipId ?? null);
  if (pick.uniEquipId === 'none') pick.uniEquipId = null;
  const id = elite ? slot.goldenId : base;
  const op = diyRecordOf(raw.chess[id], pick, raw, { potential });
  if (!op) fail(name + '无法组成此自选形态');
  return { id, op, pick, base, locked };
}

function selfMeta(charId, tier, elite, preference) {
  const {id, op, pick, locked} = selfPick(charId, tier, elite, 0, preference, null, 6);
  const def = data.getDiy(id, pick);
  return { id: charId, name: op.name, elite, tier, self_selected: true, prototype: !!locked,
    bonds: op.bonds, position: def.position, base: statsOf(def.stats), range: def.rangeGrid,
    default_skill: pick.skillIndex + 1, default_module: elite ? pick.uniEquipId : null,
    skills: op.skills.filter(s => !locked || s.index === pick.skillIndex)
      .map(s => skillOf(data.getDiy(id, { ...pick, skillIndex: s.index }))),
    modules: (op.modules ?? []).filter(m => isDiyModule(m) && (!locked || m.uniEquipId === pick.uniEquipId))
      .map(moduleMeta),
    summons: op.tokens ?? [], garrisons: [], equipment_slots: equipmentCapacity(op, game.equipPerChess) };
}

function unitRecord(unit) {
  return unit.diy ? data.getDiy(unit.chessId, unit.diy, unit.potential).raw : raw.chess[unit.chessId];
}

function operatorMeta(key) {
  const op = raw.chess[key];
  const def = data.getChess(key);
  return {
    id: key, name: op.name, elite: op.isGolden, bonds: op.bonds, position: def.position, base: statsOf(def.stats),
    default_skill: def.skill ? def.skill.index + 1 : null, default_module: def.loadout?.moduleId ?? null,
    skills: (op.skills ?? []).map((entry) => skillOf(data.getChess(key, { skillIndex: entry.index }))),
    modules: (op.modules ?? []).map(moduleMeta),
    equipment_slots: equipmentCapacity(op, game.equipPerChess), range: def.rangeGrid,
    garrisons: (op.garrisonIds ?? []).map((id) => {
      const g = raw.garrisons[id];
      return { id, name: g?.name, desc: (g?.desc ?? '').slice(0, 280) };
    }),
  };
}

const defaultDiyModules = new Map();

function activeModuleInfo(unit, piece) {
  const actual = unit.def.raw?.module;
  if (!actual?.active || !actual.id || actual.id === 'none') return null;
  const mod = (unit.def.raw?.modules ?? []).find((m) => m.uniEquipId === actual.id);
  let defaultId = null;
  if (piece?.diy) {
    const tier = piece.self_tier ?? 5;
    const key = `${piece.diy.charId}:${tier}`;
    if (!defaultDiyModules.has(key))
      defaultDiyModules.set(key, selfPick(piece.diy.charId, tier, true, 0, null, null, piece.potential).pick.uniEquipId);
    defaultId = defaultDiyModules.get(key);
  } else if (piece?.chessId) {
    defaultId = data.getChess(piece.chessId)?.loadout?.moduleId ?? null;
  }
  return { ...moduleMeta(mod ?? actual), id: actual.id, level: actual.level ?? mod?.level ?? null,
    name: actual.name ?? mod?.name ?? null, type: actual.type ?? mod?.typeName ?? null,
    default: actual.id === defaultId };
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

function operatorCandidates(input, tier) {
  const filter = object(input, ['position', 'bond', 'min_forward_range', 'limit', 'offset',
    'activation', 'min_sp', 'max_sp', 'elite', 'include_self'], '候选条件');
  if (filter.position != null && !['MELEE', 'RANGED'].includes(filter.position)) fail('站位类型使用 MELEE 或 RANGED');
  const bond = filter.bond ? resolve(raw.bonds, filter.bond, '盟约') : null;
  const minimum = bounded(filter.min_forward_range ?? 0, 0, 8, '最小前向范围');
  const limit = bounded(filter.limit ?? 8, 1, 12, '候选数量');
  const offset = bounded(filter.offset ?? 0, 0, 1000, '候选起点');
  const elite = filter.elite ?? true;
  if (typeof elite !== 'boolean' || typeof (filter.include_self ?? false) !== 'boolean') fail('elite 和 include_self 应为布尔值');
  const lo = bounded(filter.min_sp ?? 0, 0, 999, '最低技力');
  const hi = bounded(filter.max_sp ?? 999, lo, 999, '最高技力');
  if (filter.activation != null && !['MANUAL','AUTO','PASSIVE'].includes(filter.activation)) fail('技能触发类型无效');
  const bySkill = filter.activation != null || filter.min_sp != null || filter.max_sp != null;
  const pool = boardOperators.filter(op => op.isGolden === elite);
  if (filter.include_self) {
    if (!selfPicks.has(tier)) fail('自选干员等阶只能为5或6');
    for (const id of selfPicks.get(tier)) {
      const {op, pick, locked} = selfPick(id, tier, elite, 0, null, null, 6);
      pool.push({...op, chessId: id, tier, self_selected: true,
        skills: op.skills.filter(s => !locked || s.index === pick.skillIndex)});
    }
  }
  const rows = pool.filter((op) => !bond || op.bonds.includes(bond))
    .filter((op) => !filter.position || op.position === filter.position)
    .map((op) => ({ op, forward: Math.max(0, ...(op.rangeGrid ?? []).map((point) => point[1])),
      matches: bySkill ? op.skills.filter(s => (!filter.activation || s.skillType === filter.activation)
        && s.spCost >= lo && s.spCost <= hi) : null }))
    .filter(({ forward, matches }) => forward >= minimum && (!matches || matches.length))
    .sort((a, b) => b.op.tier - a.op.tier || b.forward - a.forward)
    .map(({ op, forward, matches }) => ({
      name: op.name, id: op.chessId, tier: op.tier, bonds: op.bonds, position: op.position,
      elite, self_selected: !!op.self_selected,
      ...(matches ? {matching_skills: matches.map(s => ({number: s.index + 1, activation: s.skillType,
        cost_sp: s.spCost, duration_s: s.duration, trigger: s.trigger?.rule, ...chargeInfo(s)}))} : {}),
      default_skill: op.skill ? op.skill.index + 1 : null, base_forward_range: forward,
    }));
  return {candidates: rows.slice(offset, offset + limit), candidate_total: rows.length,
    next_offset: offset + limit < rows.length ? offset + limit : null};
}

function lookup(query, skillPreferences, lineupSkills) {
  object(query, ['operators', 'bonds', 'items', 'round15', 'candidates', 'self_tier'], '查询');
  const missing = [];
  const response = { version: VERSION, mode: MODE, missing };
  const each = (values, max, kind, project) => list(values, 1, max, kind).flatMap((key) => {
    try { return project(key); }
    catch (error) { missing.push(String(error.message).slice(0, 120)); return []; }
  });
  if (query.operators != null) {
    response.operators = each(query.operators, 8, '干员', (name) => {
      label(name);
      const tier = query.self_tier ?? 5;
      const pick = selectableOperators.some(op => op.name === name || op.chessId === name) ? null : pickId(name, tier);
      if (pick) return [false, true].map(elite => selfMeta(pick, tier, elite, skillPreferences.get(raw.backups.units[pick].name)?.[0]));
      if (Object.hasOwn(raw.chess, name)) return [operatorMeta(resolveChess(name))];
      const matches = [false, true].map((elite) => selectableOperators.find((op) => op.name === name && Boolean(op.isGolden) === elite));
      if (!matches.some(Boolean)) fail(`找不到干员 ${name}，请先用本地 PRTS 查实名`);
      return matches.filter(Boolean).map((op) => operatorMeta(op.chessId));
    });
  }
  if (query.candidates != null || response.operators?.length === 0) {
    Object.assign(response, operatorCandidates(query.candidates ?? {}, query.self_tier ?? 5));
  }
  for (const row of [...(response.operators ?? []), ...(response.candidates ?? [])]) {
    if (skillPreferences.has(row.name)) {
      const [primary, ...alternatives] = skillPreferences.get(row.name);
      row.group_skill_preference = { default: primary, alternatives };
    } else if (lineupSkills.has(row.name)) {
      row.lineup_skill_preference = lineupSkills.get(row.name);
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
  }
  return response;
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

function prepareUnits(input, skillPreferences) {
  const occupied = new Set();
  const slots = new Set();
  const pieces = [];
  const selected = new Map();
  for (const unit of list(input, 1, game.deployCap, '出战干员')) {
    object(unit, ['name', 'self_tier', 'slot', 'row', 'col', 'dir', 'elite', 'skill', 'module', 'potential', 'cultivate', 'items'], '干员');
    const name = label(unit.name);
    if (unit.elite != null && typeof unit.elite !== 'boolean') fail('elite 需为布尔值');
    const tier = unit.self_tier ?? 5;
    const charId = selectableOperators.some(op => op.name === name || op.chessId === name) ? null : pickId(name, tier);
    let selectedUnit;
    if (charId) {
      const previous = selected.get(charId);
      if (previous && previous.tier !== tier) fail('同一自选干员不能同时占用两个等阶');
      const index = previous?.index ?? [...selected.values()].filter(entry => entry.tier === tier).length;
      selected.set(charId, { tier, index });
      const requestedSkill = unit.skill ?? skillPreferences.get(raw.backups.units[charId].name)?.[0];
      let requestedModule = null;
      if (unit.module != null) {
        const candidate = selfPick(charId, tier, true, index, requestedSkill, null, unit.potential);
        const usable = (candidate.op.modules ?? []).filter(m => isDiyModule(m) &&
          (!candidate.locked || m.uniEquipId === candidate.pick.uniEquipId));
        requestedModule = resolveModuleSelection(unit.module, usable, candidate.op.name);
        if (unit.elite === false && requestedModule !== 'none')
          fail(`${candidate.op.name}的普通自选形态不能启用模组，请设为精锐或不携带模组`);
      }
      selectedUnit = selfPick(charId, tier, unit.elite ?? true, index,
        requestedSkill, requestedModule, unit.potential);
      if (selectedUnit.op.diyProto && unit.potential != null && unit.potential !== 6)
        fail(`${selectedUnit.op.name}是固定原型，无法使用指定潜能；引擎原型使用固定潜能6`);
    } else if (unit.self_tier != null) fail(name + '未找到可用的自选技能实现，常驻干员请省略 self_tier');
    const chessId = selectedUnit?.id ?? resolveChess(name, unit.elite);
    const op = selectedUnit?.op ?? raw.chess[chessId];
    const slot = label(unit.slot ?? op.name);
    if (slots.has(slot)) fail(`出战编号 ${slot} 重复`);
    slots.add(slot);
    const automatic = unit.row == null && unit.col == null;
    const minRow = 9;
    const row = automatic ? null : bounded(unit.row, minRow, minRow + 3, '站位行');
    const col = automatic ? null : bounded(unit.col, 2, 10, '站位列');
    if (!automatic) {
      const pos = row + ',' + col;
      if (occupied.has(pos)) fail(`重复站位 ${pos}`);
      occupied.add(pos);
    }
    const dir = unit.dir ?? (automatic ? null : 'RIGHT');
    if (dir != null && !['UP', 'RIGHT', 'DOWN', 'LEFT'].includes(dir)) fail('朝向使用 UP、RIGHT、DOWN、LEFT');
    const skill = selectedUnit ? selectedUnit.pick.skillIndex + 1 : unit.skill ?? skillPreferences.get(op.name)?.[0];
    const skillIndex = skill == null ? null : bounded(skill, 1, 3, '技能编号') - 1;
    if (skillIndex != null && !op.skills?.some((s) => s.index === skillIndex)) fail(`${op.name}没有所选技能`);
    const moduleId = selectedUnit ? (op.isGolden ? selectedUnit.pick.uniEquipId : null)
      : resolveModuleSelection(unit.module, op.modules, op.name);
    if (moduleId != null && (moduleId !== 'none' && !op.modules?.some((mod) => mod.uniEquipId === moduleId))) {
      fail(`${op.name}无法使用所选模组`);
    }
    const items = list(unit.items ?? [], 0, equipmentCapacity(op, game.equipPerChess), `${op.name}装备栏`).map(resolveItem);
    for (const id of items) {
      const item = raw.items[id];
      if (item.requiresBondId && !op.bonds.includes(item.requiresBondId)) fail(`${op.name}不满足${item.name}的装备要求`);
    }
    pieces.push({
      ...(selectedUnit ? { diy: selectedUnit.pick, self_tier: tier } : {}),
      kind: 'chess', uid: slot, chessId, row, col, dir, skillIndex, moduleId,
      potential: bounded(unit.potential ?? 6, 1, 6, '潜能'),
      cultivate: bounded(unit.cultivate ?? 3, 0, 3, '持有练度'), items,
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

// Resolve the same IDs, slots, and form-specific restrictions used by combat.
function equipmentPool({plan, slot, pool, groups}, preferences) {
  const pieces = prepareUnits(plan.units, preferences);
  const index = pieces.findIndex(piece => piece.uid === slot);
  if (index < 0 || pieces[index].items.length) fail('请用出战 slot 选择模板中装备栏留空的干员');
  const op = unitRecord(pieces[index]);
  const fixed = pieces.flatMap(piece => piece.items);
  const keys = pool === 'all' ? Object.keys(raw.items).filter(k => raw.items[k].itemType === 'EQUIP')
    : list(pool, 1, 128, '装备池').map(resolveItem);
  const inventory = {};
  for (const id of [...fixed, ...keys]) {
    const it = raw.items[id];
    inventory[id] = {
      name: it.name, display: (it.isGolden && it.baseId !== id && raw.items[it.baseId]?.name === it.name ? '进阶' : '') + it.name,
      golden: it.isGolden, combine: it.mergeable ? it.upgradeNum : null, consumed: !!it.kind?.startsWith('consume_on_equip'),
      forbidden: !!((it.requiresBondId && !op.bonds.includes(it.requiresBondId)) || (pieces[index].diy && itemForbidsDiy(it))),
    };
  }
  // Golden records have a nominal price even when only their ingredients are sold.
  const shop = Object.fromEntries(Object.values(raw.items).filter(isShopItem).map(it =>
    [it.name, {price: it.price, upgrade: it.mergeable ? it.upgradeChessId : null, copies: it.upgradeNum}]));
  return {index, capacity: equipmentCapacity(op, game.equipPerChess), fixed, inventory, shop, resolved_items: keys,
    scope_items: keys.filter(k => scopeItems.has(k)),
    items: Object.fromEntries(keys.map(k => [k, inventory[k]])),
    groups: groups.map(group => {
      object(group, ['items','reason'], '同机制组');
      if (typeof group.reason !== 'string' || !group.reason.trim() || group.reason.length > 240) fail('请提供同机制依据，最多240字');
      return list(group.items, 2, 128, '同机制装备').map(resolveItem);
    })};
}

function compilePlan(plan, model, time, skillPreferences) {
  object(plan, ['label', 'units', 'focus', 'layers', 'require_bonds', 'agility_recipients', 'effective_output_s', 'warmup_s', 'output_windows_s'], '方案');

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
  const units = prepareUnits(plan.units, skillPreferences);
  const slots = units.map((unit) => unit.uid);
  const recipients = new Set();
  for (const name of list(plan.agility_recipients ?? [], 0, slots.length, '灵巧覆盖对象')) {
    const matched = units.filter((unit) => unit.uid === name || unitRecord(unit).name === name);
    if (!matched.length) fail(`灵巧覆盖对象 ${name} 未上场`);
    for (const unit of matched) recipients.add(unit.uid);
  }
  const focus = list(plan.focus ?? slots, 1, slots.length, '伤害归属').map(label);
  if (focus.some((slot) => !slots.includes(slot)) || new Set(focus).size !== focus.length) fail('focus 需填写本阵容的 slot，且不得重复');
  const layers = objectPairs(plan.layers, raw.bonds, '层数', 999);
  const required = objectPairs(plan.require_bonds, raw.bonds, '激活人数', 12);
  const board = new Map(units.map((unit) => [unit.uid, { kind: 'chess', id: unit.chessId, items: unit.items.map((id) => ({ id })) }]));
  return { label: label(plan.label), units, focus, recipients, layers, required, board, effective, cutoff:plan.effective_output_s != null, warmup, windows };
}

function applyPlayerSkills(plans, preferences, playerSkills) {
  const corrections = new Map();
  if (playerSkills === null) return corrections;
  const entries = plans.flatMap((plan) => plan.units.map((unit) => ({ plan, unit })));
  const defaultCompared = new Set();
  for (const { unit } of entries) {
    const { name } = unitRecord(unit);
    if (unit.skillIndex != null && unit.skillIndex + 1 === preferences.get(name)?.[0]) {
      defaultCompared.add(name);
    }
  }
  for (const { plan, unit } of entries) {
    const op = unitRecord(unit);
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
    if (unit.diy) unit.diy.skillIndex = unit.skillIndex;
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

function planBonds(plan, sweep, value, disabled = false) {
  if (disabled) return {};
  const layers = { ...plan.layers, ...(sweep ? { [sweep]: value } : {}) };
  const all = computeBonds(plan.game ?? game, { board: plan.board, hand: [], layers });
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
    'immunities', 'element_resistance', 'element_damage_resistance', 'leader_threshold', 'hit_area',
    'hit_limit'], '固定目标');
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

// A legend override does not clear inherited terrain. 'r' is a neutral, deployable road.
const trainingStage = { id: 'fixed', rows: Array(19).fill('r'.repeat(21)) };

function leaderStates(id, finReduction = 70) {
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
      ['shield', '持有鳍盾', { phys_arts: (100 - finReduction) / 100, unblockable: true }],
    ];
    default: fail(`缺少 ${id} 的固定状态`);
  }
}

function profileTargets(ids, stateIds, finReduction, freeLayout) {
  const chosen = stateIds == null ? null : new Set(list(stateIds, 1, 15, '固定状态'));
  const profiles = [];
  for (const id of ids) {
    const meta = bossMeta(id);
    const enemy = data.getEnemy(meta.enemy_id);
    for (const [key, state, mechanics] of leaderStates(id, finReduction)) {
      const profileId = `${id}:${key}`;
      if (chosen && !chosen.delete(profileId)) continue;
      const profile = { ...meta, id: profileId, boss_id: id, state, mechanics, label: `${meta.name} · ${state}` };
      // The free training field has four rows. Leave three rows above a
      // rectangular body and room on both sides, including asymmetric bodies.
      // A point target a quarter tile beyond a centre can still be inside
      // the third attack tile. This is a conditional snapshot of a moving boss.
      const anchor = !freeLayout ? {} : meta.hit_area ? {row: 9, col: 6} : {row: 10, col: 8.25};
      const dummy = fixedTarget({ kind: 'fixed', ...anchor, hp: game.bossPoolHp(id, 1),
        defense: enemy.def, resistance: enemy.res, immunities: [...enemy.immune],
        element_resistance: enemy.epResistance, element_damage_resistance: enemy.epDamageResistance }, profile);
      profiles.push([profileId, { ...profile, stats: dummy.meta.fixed.stats, position: dummy.meta.fixed.position }, dummy]);
    }
  }
  if (!profiles.length || chosen?.size) fail('state_ids 需填写所选领袖的固定状态 ID，可先查询战斗目录');
  return {
    ids: profiles.map(([id]) => id), kind: 'round15_profile',
    requestedStates: stateIds ?? ids.flatMap(id => leaderStates(id, finReduction).map(([key]) => id + ':' + key)),
    meta: Object.fromEntries(profiles.map(([id, profile]) => [id, profile])),
    options: (id) => profiles.find(([key]) => id === key)[2].options(),
  };
}

function targetsFor(input, model, freeLayout = false) {
  if (input?.kind === 'fixed') {
    if (model === 'L2') fail('L2 需要 round15_profile 的领袖波次。自定义单靶及分段计伤请用 L1');
    return fixedTarget(input);
  }
  const spec = object(input ?? {}, ['kind', 'boss_ids', 'fin_shield_percent', 'state_ids'], '领袖场景');
  if (Object.hasOwn(spec, 'fin_shield_percent') && ![70, 75].includes(spec.fin_shield_percent))
    fail('鳍盾物法减伤只可选 70 或 75');
  const ids = list(spec.boss_ids ?? bossIds, 1, bossIds.length, '领袖').map((id) =>
    bossIds.find((key) => id === raw.bosses[key].name.split('：').at(-1)) ?? resolve(raw.bosses, id, '领袖'));
  if (ids.some((id) => !bossIds.includes(id)) || new Set(ids).size !== ids.length) fail('仅支持本版本第 15 回合的不同领袖');
  return profileTargets(ids, spec.state_ids, spec.fin_shield_percent, freeLayout);
}

// L2 projects the per-side spawn schedule onto a stationary damage experiment.
// Keep target stats, flight, immunity and HP, but never install map/AI scripts
// on the auxiliary targets. Expiration is a retreat, not a credited kill.
function projectedWave(profile, seed, rules, count, until, pos) {
  const factions = setupMatchWaves(game, createRng(seed)).factions;
  const solo = rules.wave_side === 'solo';
  const wave = buildBossWave(game, createRng(seed), factions, ROUND, { bossId: profile.boss_id, solo });
  const primary = wave.spawns.find(s => s.tag === 'boss');
  if (!primary) fail('波次缺少领袖 ' + profile.boss_id);
  const adds = [];
  const definitions = new Map();
  const leader = raw.enemies[profile.enemy_id];
  const baseMods = wave.spawns.find(s => !s.tag)?.mods ?? {};
  const links = new Map();
  function addEnemy(key, time, n, source, mods = baseMods, link = 0) {
    if (time >= until || n <= 0) return;
    const def = data.getEnemy(key);
    if (!def) fail('缺少附属目标数据 ' + key);
    const alias = 'enemy_projected_' + source + '_' + key;
    if (!definitions.has(alias)) {
      definitions.set(alias, { ...def, key:alias, id:alias, moveSpeed:0, atk:0, dmgType:'none',
        abilities:[], skills:[], talent:{}, raw:{}, staticBody:true });
    }
    if (link) links.set(alias, link);
    adds.push({ time, enemyKey:alias, count:n, tag:source, pos, mods, countInTotal:false,
      route:{motion:def.motion, start:pos, end:[pos[0],pos[1]-1], steps:[{t:'wait',s:until+1}]} });
  }
  for (const s of wave.spawns) {
    if (s.tag === 'boss') continue;
    const part = s.tag === 'part';
    if (part && profile.id === 'boss_9:base') continue;
    // Only the template's side identifier is used. No pathing or terrain.
    if (!solo && !part && wave.routes[s.routeIndex]?.end?.[1] > 10) continue;
    for (let i=0; i<s.count; i++) addEnemy(s.enemyKey, s.time+i*s.interval, 1, part?'part':'wave', s.mods);
  }
  function periodic(key, first, interval, n, mods, link) {
    if (!key || !(interval > 0)) fail('缺少周期召唤数据 ' + profile.boss_id);
    for (let t=primary.time+first; t<until; t+=interval) addEnemy(key,t,n,'summon',mods,link);
  }
  // Only time-driven, attackable targets. Fixed defensive states do not
  // transition when a projected add dies. Contact-triggered spawns are omitted.
  for (const sk of leader.skills) {
    const key = sk.bbStr.enemy_key;
    if (!key) continue;
    if (sk.bbStr.branch_id === 'boss_summon_enemy') {
      const hpMul = (baseMods.hpMul ?? 1) * (sk.bb['summon.hp_ratio'] ?? 1);
      periodic(key,sk.initCooldown,sk.cooldown,1,{...baseMods,hpMul},sk.bb.hp_ratio);
    } else if (sk.prefabKey === 'SommonSquad') {
      periodic(key,sk.initCooldown,sk.cooldown,sk.bb.cnt);
    } else if (sk.prefabKey === 'SkSummonArmor' && profile.mechanics.armor) {
      periodic(key,0,sk.spCost,2);
    } else if (sk.prefabKey === 'Net') {
      periodic(key,sk.initCooldown,sk.cooldown,Math.min(count,sk.bb.max_target));
    }
  }
  const echo = leader.talents.bbStr['1.enemy_key'];
  if (echo) {
    const band = (profile.mechanics.hp_ratio ?? 1) < leader.talents.bb['1.hp_ratio'] ? '[low_hp]' : '[high_hp]';
    for (const owner of [leader, ...wave.spawns.filter(s=>s.tag==='part').map(s=>raw.enemies[s.enemyKey])]) {
      const interval = Object.entries(owner.talents.bb).find(([k])=>k.endsWith(band+'.interval'))?.[1];
      if (interval) periodic(echo,interval,interval,1);
    }
  }
  return { adds, definitions, links, template:wave.templateId };
}

function waveNotes(model,rules) {
  if (model==='L1') return ['单目标，不加入杂兵和领袖召唤物。'];
  return [`L2 按${rules.wave_side==='solo'?'单人':'双人单侧'}模板，把出怪时刻视作接敌时刻，假定与领袖同格，最多停留${rules.add_duration_s}战斗秒。保留血量、防抗、飞行和转火。仅模拟表内波次、部件与可定时召唤的受击目标。未模拟杂兵技能、接触召唤或部件死亡引起的阶段变化。`];
}
const emptyDamage = () => ({ damage: 0, leader_damage: 0, types: {}, leader_types: {}, triggers: {}, siracusa: {}, element_gauge: 0, hits: 0,
  leader_bursts: {}, leader_elemental_sources: {},
  cold_damage: 0, scope_hits: 0, scope_eligible_hits: 0, leader_erosion_bursts: 0, leader_erosion_applied: 0 });
const add = (object, key, value) => { object[key] = (object[key] ?? 0) + value; };

function ownerSlot(unit) {
  let owner = unit;
  while (owner?.ownerUnit && !owner.uid) owner = owner.ownerUnit;
  return owner?.uid;
}

function placeUnits(plan, profile, preferred = new Set(), supportAxis = []) {
  const [y, x] = profile.position;
  const dummy = { x, y, hitArea: normHitArea(profile.hit_area ?? profile.hitArea) };
  const occupied = new Set(plan.units.filter((unit) => unit.row != null).map((unit) => `${unit.row},${unit.col}`));
  const placements = new Map();
  const positions = new Map(plan.units.filter((u) => u.row != null).map((u) => [u.uid, u]));
  const emitters = new Set();
  const devourers = new Set();
  if (preferred.size) {
    for (const unit of plan.units) {
      if (pieceBonds(plan.game ?? game, plan.board.get(unit.uid)).includes('egirShip')) devourers.add(unit.uid);
    }
  }
  const faces = (u, row, col) => {
    const [dr, dc] = dirVec(u.dir);
    return u.row + dr === row && u.col + dc === col;
  };
  if (plan.recipients.size) {
    for (const unit of plan.units) {
      if (pieceBonds(plan.game ?? game, plan.board.get(unit.uid)).includes('skillfulShip')) emitters.add(unit.uid);
    }
  }
  const neighbors = (a, b) => a && b && Math.abs(a.row - b.row) + Math.abs(a.col - b.col) <= 1;
  const alreadyCovered = (uid) => emitters.has(uid)
    || [...emitters].some((source) => neighbors(positions.get(uid), positions.get(source)));
  const [subject, ...helpers] = supportAxis;
  const inAura = (grid, src, dst) => bodyInRange(
    {x: dst.col, y: dst.row, hitArea: normHitArea(null)}, absoluteRangeKeys(grid, src.row, src.col, src.dir));
  const auras = new Map(plan.units.filter(u => helpers.includes(u.uid)).map(u =>
    [u.uid, data.getChess(u.chessId, {diy: u.diy, skillIndex: u.skillIndex, moduleId: u.moduleId, potential: u.potential}).rangeGrid]));
  const priority = (unit) => subject === unit.uid ? -3 : auras.has(unit.uid) ? -2 : preferred.has(unit.uid) ? -1
    : plan.recipients.has(unit.uid) ? 0 : emitters.has(unit.uid) ? 1 : 2;
  // Roster order determines first choice of training tiles. Damage attribution is observational.
  const order = preferred.size || plan.recipients.size || subject ? [...plan.units].sort((a,b) => priority(a) - priority(b)) : plan.units;
  for (const unit of order) {
    if (unit.row != null) continue;
    const def = data.getChess(unit.chessId, { diy: unit.diy, skillIndex: unit.skillIndex, moduleId: unit.moduleId, potential: unit.potential });
    const scope = preferred.has(unit.uid) ? scopeRadius : 0;
    const skillGrid = def.skill?.rangeGrid;
    const trigger = def.skill?.trigger;
    const triggerGrid = trigger?.rule === 'ACTIVE_RANGE' && !trigger.allies ? trigger.grid : null;
    const melee = def.position === 'MELEE';
    const anchors = emitters.has(unit.uid)
      ? [...plan.recipients].filter((uid) => !alreadyCovered(uid)).map((uid) => positions.get(uid)).filter(Boolean)
      : plan.recipients.has(unit.uid) ? [...emitters].map((uid) => positions.get(uid)).filter(Boolean) : [];
    const candidates = [];
    for (let row = 9; row <= 12; row++) {
      for (let col = 2; col <= 10; col++) {
        if (occupied.has(`${row},${col}`) || (row === y && col === (profile.boss_id ? Math.round(x) : x))) continue;
        const distance = Math.hypot(y - row, x - col);
        // Never choose a non-member as incidental devour fodder when a safe
        // support tile is available. Preserve explicit placements.
        const exposed = devourers.size >= 2 && !devourers.has(unit.uid) &&
          [...positions].some(([uid, pos]) => devourers.has(uid) && faces(pos, row, col));
        const overlaps = anchors.filter((anchor) => neighbors(anchor, { row, col })).length;
        for (const dir of unit.dir ? [unit.dir] : ['RIGHT', 'UP', 'DOWN', 'LEFT']) {
          // An explicitly requested controlled range, not an optimization of battle outcome.
          if (unit.uid === subject && helpers.some(s => positions.has(s) &&
              !inAura(auras.get(s), positions.get(s), {row, col}))) continue;
          if (auras.has(unit.uid) && !inAura(def.rangeGrid, {row, col, dir}, positions.get(subject))) continue;
          const inRange = bodyInRange(dummy, absoluteRangeKeys(def.rangeGrid, row, col, dir));
          const covers = (grid) => !grid?.length || bodyInRange(dummy, absoluteRangeKeys(grid, row, col, dir));
          const skillReach = !scope || (covers(skillGrid) && covers(triggerGrid));
          const armor = profile.mechanics?.armor_offset;
          const wrongSide = armor && (Math.abs(col - x) >= armor) !== Boolean(profile.mechanics.flank);
          // Prefer both ranges. For a conditional scope experiment allow a
          // time-charged skill to reach by itself, never an attack-charged one.
          const skillOnly = scope && profile.boss_id && skillReach && triggerGrid?.length &&
            skillGrid?.length && def.skill.spType === 'time' && distance > scope &&
            plan.effective > Math.max(0, def.skill.spCost - def.skill.initSp) + 1;
          const eatsSupport = devourers.size >= 2 && devourers.has(unit.uid) && [...positions].some(
            ([uid, pos]) => (!devourers.has(uid) || preferred.has(uid)) && faces({row,col,dir}, pos.row, pos.col));
          const separated = auras.has(unit.uid) && helpers.some(s => positions.has(s) &&
            (!inAura(def.rangeGrid, {row, col, dir}, positions.get(s)) ||
             !inAura(auras.get(s), positions.get(s), {row, col})));
          const score = (exposed || eatsSupport ? 20000 : 0) - 1000 * overlaps + (separated ? 10 : 0)
            + (inRange ? 0 : skillOnly ? 25 : 200) + (!skillReach ? 90 : 0)
            + (wrongSide ? 60 : 0) + (scope && distance <= scope ? 50 : 0)
            + Math.abs(distance - (melee ? 1 : 2)) + (col > x ? 0.01 : 0);
          candidates.push({ row, col, dir, score });
        }
      }
    }
    candidates.sort((a, b) => a.score - b.score);
    const { row, col, dir } = candidates[0] ?? {};
    if (row == null) fail(`${unit.uid}没有可用的训练格`);
    occupied.add(`${row},${col}`);
    positions.set(unit.uid, { row, col, dir });
    placements.set(unit.uid, { row, col, dir });
  }
  for (const s of helpers) {
    if (!inAura(auras.get(s), positions.get(s), positions.get(subject)))
      fail(`${subject}不在${s}的初始攻击范围内，请调整位置或省略手动坐标`);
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

// End-of-frame state describes [t,t+dt). A buff can outlast the cast or fail
// to reach its target. Count the two observations independently, once per tick.
function observeAxis(battle, slots, operators, end) {
  const [subject, ...sources] = slots.map(slot => operators.find(u => u.uid === slot));
  const rounds = [], gains = [], deaths = [];
  const active = u => u.deployed && u.alive && u.skill?.active;
  // Observe two different instants. HP removal can follow a projectile
  // snapshot by several seconds. Never label either bucket as *extra* damage.
  const buckets = new Map();
  const bucket = (uid, inspired) => {
    const key = inspired ? (uid ?? false) : null;
    if (!buckets.has(key)) buckets.set(key, {
      source: key || null, inspired, active_s: 0, damage: 0, leader_damage: 0,
      active_damage: 0, active_leader_damage: 0, locks: 0, pulses: 0,
      hit_pulses: 0, leader_hit_pulses: 0, bomb_damage: 0, leader_bomb_damage: 0,
    });
    return buckets.get(key);
  };
  const currentBuff = () => {
    const buff = subject.findBuff('inspire');
    return bucket(buff?.source?.uid ?? operators.find(u => u.id === buff?.data?.src)?.uid,
      (buff?.data?.val ?? 0) > 0);
  };
  const atLock = launch => bucket(launch.source, launch.inspiration > 0);
  const bomb = skillOf(subject.def)?.id === 'skchr_clemnt_3';
  let current = null;
  for (const unit of [subject, ...sources]) {
    if (!unit.skill) continue;
    const gain = unit.skill.gainSp;
    unit.skill.gainSp = function(amount, reason, ...rest) {
      if (reason !== 'garrison') return gain.call(this, amount, reason, ...rest);
      const before = this.spTotal;
      const result = gain.call(this, amount, reason, ...rest);
      gains.push([unit.uid, round(battle.time), amount, round(this.spTotal - before)]);
      return result;
    };
  }
  battle.on('death', ({unit, reason}) => {
    if (reason === 'killed' && slots.includes(unit.uid)) deaths.push([unit.uid, round(battle.time)]);
  });
  battle.on('tick', ({dt}) => {
    const t = battle.time;
    if (t >= end || !active(subject)) { current = null; return; }
    if (!current) {
      current = {start_s: round(t), end_s: null, active_s: 0, covered_s: 0, multi_s: 0, inspired_s: 0,
        by_support_s: sources.map(() => 0), gaps_s: []};
      rounds.push(current);
    }
    const stop = Math.min(t + dt, end), step = stop - t;
    current.end_s = round(stop);
    current.active_s += step;
    let n = 0;
    for (let i = 0; i < sources.length; i++) {
      if (active(sources[i])) { current.by_support_s[i] += step; n++; }
    }
    if (n > 0) current.covered_s += step;
    if (n > 1) current.multi_s += step;
    if (!n) {
      const last = current.gaps_s.at(-1);
      if (last && last[1] === round(t)) last[1] = round(stop);
      else current.gaps_s.push([round(t), round(stop)]);
    }
    const at = currentBuff();
    at.active_s += step;
    if (at.inspired && sources.some(u => u.uid === at.source))
      current.inspired_s += step;
  }, {priority: -1000});
  function finish() {
    return {rounds, garrison_sp: gains, deaths, bomb, sources: [...buckets.values()]};
  }
  return {
    finish,
    lock(unit, launch) {
      if (unit === subject && launch.in_output_window) atLock(launch).locks++;
    },
    blast(unit, launch) {
      if (unit === subject && launch) atLock(launch).pulses++;
    },
    removal(slot, leader, amount, pulse) {
      if (slot !== subject.uid) return;
      const at = currentBuff();
      at.damage += amount;
      if (leader) at.leader_damage += amount;
      if (active(subject)) {
        at.active_damage += amount;
        if (leader) at.active_leader_damage += amount;
      }
      if (pulse?.launch) {
        const origin = atLock(pulse.launch);
        if (!pulse.hit) origin.hit_pulses++;
        if (leader && !pulse.leaderHit) origin.leader_hit_pulses++;
        origin.bomb_damage += amount;
        if (leader) origin.leader_bomb_damage += amount;
      }
    },
  };
}

function summarizeAxis(rows) {
  function aggregate(groups) {
    const samples = groups.flat();
    const total = k => samples.reduce((s, r) => s + r[k], 0);
    const active = total('active_s'), covered = total('covered_s');
    return {observed: groups.filter(g => g.length).length, trials: groups.length,
      active_s: round(active / groups.length), covered_s: round(covered / groups.length),
      gap_s: round((active - covered) / groups.length), multi_s: round(total('multi_s') / groups.length),
      inspired_s: round(total('inspired_s') / groups.length),
      coverage_pct: active ? round(100 * covered / active) : null,
      inspired_pct: active ? round(100 * total('inspired_s') / active) : null};
  }
  const series = rows.map(r => r.skill_axis.rounds);
  const buckets = new Map();
  for (const {skill_axis: sample} of rows) for (const row of sample.sources) {
    const key = row.inspired ? row.source ?? false : null;
    if (!buckets.has(key)) buckets.set(key, {source: row.source, inspired: row.inspired});
    for (const [field, value] of Object.entries(row)) {
      if (typeof value === 'number') add(buckets.get(key), field, value);
    }
  }
  const bySource = [...buckets.values()];
  for (const group of bySource) for (const [field, value] of Object.entries(group)) {
    if (typeof value === 'number') group[field] = round(value / rows.length);
  }
  // A 30 Hz frame cannot be represented in millisecond precision. Round
  // only after summing frames, never subtract two rounded wall timestamps.
  const {sources, bomb, ...sample} = rows[0].skill_axis;
  const first_seed = {...sample, rounds: sample.rounds.map(row => ({
    ...row, active_s: round(row.active_s), covered_s: round(row.covered_s),
    multi_s: round(row.multi_s), inspired_s: round(row.inspired_s),
    by_support_s: row.by_support_s.map(round)
  }))};
  return {all: aggregate(series), first: aggregate(series.map(g => g.slice(0,1))),
    inspiration: {bomb, by_source: bySource}, first_seed};
}

// Capture at formula output, before shields, damage limits and on-damage
// effects. Only commit a snapshot for the very same, positive HP removal.
// Never reconstruct the target's defenses from its post-hit buffs.
function observeMitigation(battle) {
  const pending = new WeakMap();
  battle.on('damageOutput', ({ dmg, source, target, amount }) => {
    if (target.side !== 'enemy' || !['arts', 'phys'].includes(dmg.type)) return;
    // Re-entrancy or legacy object reuse makes the association ambiguous.
    if (pending.has(dmg) || dmg.calculation === 'resolved') {
      pending.set(dmg, null);
      return;
    }
    const arts = dmg.type === 'arts';
    const ss = source?.s, ts = target.s;
    const stat = arts ? 'res' : 'def';
    const flat = stat + 'IgnoreFlat', pct = stat + 'IgnorePct';
    const ignore = { [flat]: dmg[flat] + (ss?.[flat] ?? 0), [pct]: dmg[pct] + (ss?.[pct] ?? 0) };
    const fraction = Math.max(0, Math.min(1, ignore[pct]));
    const effective = Math.max(0, ts[stat] - ignore[flat]) * (1 - fraction);
    const after = mitigate(dmg.amount, dmg.type, ts, ignore);
    const input = {panel: ts[stat], ignore_flat: ignore[flat], ignore_pct: fraction * 100,
      effective, input: dmg.amount, ...(arts ? {arts_addition: ts.artsAttackAddition ?? 0} : {})};
    if (!Object.values(input).every(Number.isFinite) || !Number.isFinite(after)
        || calculateBaseDamage(dmg, dmg.type, ts, ss, target) !== amount) return;
    pending.set(dmg, {target, source, type: dmg.type, input,
      atFloor: dmg.amount > 0 && after === MIN_DAMAGE_RATIO * dmg.amount});
  }, {priority: Number.MAX_SAFE_INTEGER});
  return (record, event, leader) => {
    const {source, target, dmg, hpRemoved} = event;
    if (event.kind !== 'damage' || !['arts', 'phys'].includes(dmg?.type)) return;
    const key = (leader ? 'leader_' : 'other_') + dmg.type;
    const groups = record.mitigation ??= {};
    const row = groups[key] ??= {hits: 0, hp: 0, floor: 0, missing: 0, ranges: {}, byStat: {}};
    const shot = pending.get(dmg);
    pending.delete(dmg);
    if (!shot || shot.target !== target || shot.source !== source || shot.type !== dmg.type) {
      row.missing++;
      return;
    }
    row.hits++;
    row.hp += hpRemoved;
    if (shot.atFloor) row.floor++;
    if (row.byStat) {
      const bucket = row.byStat[round(shot.input.effective)] ??= [0, 0];
      bucket[0]++;
      bucket[1] += hpRemoved;
      if (Object.keys(row.byStat).length > 8) row.byStat = null;
    }
    for (const [field, value] of Object.entries(shot.input)) {
      const r = row.ranges[field] ??= [value, value];
      if (value < r[0]) r[0] = value;
      if (value > r[1]) r[1] = value;
    }
  };
}

// Seed means include seeds with no matching hits. Ranges are extrema over the
// measured hits, not extrema of seed means or a single combined sample.
function summarizeMitigation(combat) {
  const groups = new Set(combat.flatMap(u => Object.keys(u.mitigation ?? {})));
  return Object.fromEntries([...groups].map(key => {
    const rows = combat.map(u => u.mitigation?.[key]);
    const avg = k => mean(rows.map(r => r?.[k] ?? 0));
    const values = {hits: avg('hits'), hp: avg('hp'), floor_hits: avg('floor'), unmatched: avg('missing')};
    const fields = new Set(rows.flatMap(r => Object.keys(r?.ranges ?? {})));
    for (const f of fields) {
      const bounds = rows.flatMap(r => r?.ranges?.[f] ?? []);
      const lo = Math.min(...bounds), hi = Math.max(...bounds);
      values[f] = lo === hi ? round(lo) : [round(lo), round(hi)];
    }
    if (rows.every(r => !r || r.byStat)) {
      const levels = new Set(rows.flatMap(r => Object.keys(r?.byStat ?? {})));
      if (levels.size > 1 && levels.size <= 8) {
        const at = (level, i) => mean(rows.map(r => r?.byStat[level]?.[i] ?? 0));
        values.by_effective = [...levels].map(Number).sort((a, b) => a - b)
          .map(level => [level, at(level, 0), at(level, 1)]);
      }
    }
    return [key, values];
  }));
}

function sample(target, id, plan, bonds, seed, times, lockLayers, placed, metric) {
  const clock = target.clock;
  const end = clock.battle_s;
  const options = target.options(id, seed);
  const profile = target.meta[id];
  const wave = target.rules.wave_side && projectedWave(profile, seed, target.rules, placed.length, clock.run_s, profile.position);
  const counts = {wave:0, part:0, summon:0, expired:0};
  if (wave) {
    const old = options.data;
    options.data = Object.create(old);
    options.data.getEnemy = key => wave.definitions.get(key) ?? old.getEnemy(key);
    options.spawns.push(...wave.adds);
  }
  const flags = { ...options.flags, ...(lockLayers ? { layerGainsEnabled: false } : {}),
    finShieldPercent: target.rules.fin_shield_percent,
    startOpCooldown: target.rules.manual_cooldown_s, manualCooldown: target.rules.manual_cooldown_s,
    respectOpCooldown: target.rules.tocka_respects_cooldown,
    trainingHitLimit: target.kind === 'fixed' && target.rules.hit_limit };
  const battle = new Battle({
    ...options, flags, seed, modeId: MODE, round: clock.boss_round ? ROUND : 13, timeLimit: clock.run_s, autoFinish: false, recordEvents: false, logger,
    players: [{ playerId: 'analysis', coords: 'field', side: 'L', units: placed, bonds: structuredClone(bonds) }],
  });

  const warnings = new Set();
  for (const unit of battle.allyUnits) {
    if (!battle.grid.canStand(unit.homeR, unit.homeC, { ranged: unit.def.position === 'RANGED' })) {
      fail(`${unit.name}无法部署在 ${unit.homeR},${unit.homeC}，请核对场地和站位`);
    }
  }
  const all = new Map(placed.map((unit) => [unit.uid, {
    ...emptyDamage(), starts: [], ends: [], swiftSP: 0, swiftEvents: 0, autoOpen: 0, aspdCasts: 0,
    readyIdle: 0, readyCooling: 0, bypass: 0, deployments: [], egirRevives: [], events: [], attempts: 0, first_deploy_s: null,
    initial_deployment_observed: false,
  }]));
  const opById = new Map(battle.allyUnits.filter((u) => all.has(u.uid)).map((u) => [u.id, u]));
  // The pinned S3 snapshots ATK when it locks a tile. A tile stays locked until all three delayed blasts resolve.
  const bombardments = new Map();
  for (const unit of opById.values()) {
    if (skillOf(unit.def)?.id === 'skchr_cetsyr_2') {
      all.get(unit.uid).motes = {orbit_frames: 0, contacts: [], hits: 0, leader_hits: 0, damage: 0, leader_damage: 0,
        bind_attempts: 0, binds_applied: 0};
    }
    if (skillOf(unit.def)?.id === 'skchr_clemnt_3') {
      const launches = [];
      all.get(unit.uid).bombardments = launches;
      bombardments.set(unit.id, { unit, launches, byTile: new Map(), currentPulse: null });
    }
  }
  const team = emptyDamage();
  const focus = emptyDamage();
  const axisResult = target.rules.skill_axis &&
    observeAxis(battle, target.rules.skill_axis, [...opById.values()], end);
  if (target.rules.record_skill_times) {
    for (const unit of opById.values()) {
      if (!unit.skill) continue;
      const record = all.get(unit.uid);
      record.extraSP = {};
      record.openingExtraSP = {};
      const gain = unit.skill.gainSp;
      const gainFrames = [];
      unit.skill.gainSp = function(amount, reason = 'time', ...rest) {
        const before = this.spTotal;
        const beforeFirstCast = record.starts.length === 0;
        const frame = { nested: 0 };
        gainFrames.push(frame);
        let result;
        try {
          result = gain.call(this, amount, reason, ...rest);
        } finally {
          gainFrames.pop();
        }
        const net = this.spTotal - before;
        // A synchronous SP hook may grant more SP to this same unit. The
        // nested grant is recorded by its own call, so exclude it here.
        if (gainFrames.length && net > 0) gainFrames[gainFrames.length - 1].nested += net;
        const credited = net - frame.nested;
        // Engine reset restores native initial SP silently. Explicit 'init'
        // grants from items/kits are additional SP and must remain visible.
        const nativeInitialSP = reason === 'init' && rest[0] === true;
        if (battle.time < end && Number.isFinite(credited) && credited > 1e-9 && !nativeInitialSP &&
            typeof reason === 'string' && !['time', 'attack', 'hurt'].includes(reason)) {
          add(record.extraSP, reason, credited);
          if (beforeFirstCast) add(record.openingExtraSP, reason, credited);
        }
        return result;
      };
    }
  }
  const goal = target.rules.damage_goal;
  const reached = goal ? { focus: null, team: null } : null;
  const affected = new Map();
  const targetsSeen = new Map();
  const hasScopes = plan.units.some((unit) => unit.items.some((id) => scopeItems.has(id)));
  const scopesOf = (source) => hasScopes && source?.kind === 'op'
    ? itemGrants(battle, source).map((grant) => scopeItems.get(grant.id)).filter(Boolean) : [];
  const isLeader = (unit) => target.kind === 'fixed' ? unit.defId === 'enemy_bot_fixed_target' : unit.isBoss;
  const state = target.meta[id].mechanics;
  const withinOutput = () => (!plan.cutoff || battle.time < plan.effective) &&
    (!plan.windows || plan.windows.some(([start, stop]) => start <= battle.time && battle.time < stop));
  const recordHit = target.observeMitigation ? observeMitigation(battle) : null;
  let hitCapCancellations = 0;
  battle.on('cetsyrOrbit', ({unit}) => {
    const m = all.get(unit.uid)?.motes;
    if (m && withinOutput()) m.orbit_frames++;
  });
  battle.on('cetsyrContact', ({unit, target, slot, radius}) => {
    if (withinOutput()) all.get(unit.uid)?.motes?.contacts.push({
      t: round(battle.time), slot, radius: round(radius), target: target.id, leader: isLeader(target)
    });
  });
  battle.on('cetsyrBind', ({unit, applied}) => {
    const m = all.get(unit.uid)?.motes;
    if (!m || !withinOutput()) return;
    m.bind_attempts++;
    if (applied) m.binds_applied++;
  });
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
        inspiration: buff?.data?.val ?? 0, source: buff?.source?.uid ?? opById.get(buff?.data?.src)?.uid ?? null,
        hits_s: [], leader_hits_s: [], ...(axisResult ? {blasts_s: [], damage: 0, leader_damage: 0} : {}) };
      axisResult?.lock(observer.unit, launch);
      observer.launches.push(launch);
      observer.byTile.set(`${payload.x},${payload.y}`, launch);
    }
    if (kind === 'blast' && bombardments.has(payload.id)) {
      const observer = bombardments.get(payload.id);
      observer.currentPulse = { launch: observer.byTile.get(`${payload.x},${payload.y}`), hit: false, leaderHit: false };
      if (axisResult && withinOutput() && observer.currentPulse.launch) {
        observer.currentPulse.launch.blasts_s.push(round(battle.time));
        axisResult.blast(observer.unit, observer.currentPulse.launch);
      }
    }
    return fx(kind, payload);
  };
  battle.on('hit', ({ source, credit, target: enemy }) => {
    if (enemy.side !== 'enemy' || (!isLeader(enemy) && !wave) || !withinOutput()) return;
    const record = all.get(ownerSlot(credit) ?? ownerSlot(source));
    if (record) record.attempts++;
  });
  battle.on('siracusaRoll', ({unit, target: enemy, success}) => {
    if (!withinOutput()) return;
    const slot = ownerSlot(unit);
    for (const stats of [team, all.get(slot), plan.focus.includes(slot) && focus]) {
      if (!stats) continue;
      add(stats.siracusa, 'rolls', 1);
      add(stats.siracusa, 'procs', Number(success));
      if (isLeader(enemy)) {
        add(stats.siracusa, 'leader_rolls', 1);
        add(stats.siracusa, 'leader_procs', Number(success));
      }
    }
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
    if (recordHit && all.has(slot)) recordHit(all.get(slot), event, leader);
    const tags = Array.isArray(dmg?.tags) ? dmg.tags : [...(dmg?.tags ?? [])];
    if (tags.includes('mote') && all.get(source?.uid)?.motes) {
      const m = all.get(source.uid).motes;
      m.hits++;
      m.damage += hpRemoved;
      if (leader) { m.leader_hits++; m.leader_damage += hpRemoved; }
    }
    const pulse = tags.includes('clemnt:bomb') ? bombardments.get(source?.id)?.currentPulse : null;
    axisResult?.removal(slot, leader, hpRemoved, pulse);
    if (pulse) {
      if (axisResult && pulse.launch) {
        pulse.launch.damage += hpRemoved;
        if (leader) pulse.launch.leader_damage += hpRemoved;
      }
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
    const cold = enemy.s.flags.cold || enemy.s.flags.freeze;
    const scopes = kind === 'damage' ? scopesOf(source) : [];
    const distance = scopes.length ? Math.hypot(enemy.x - source.x, enemy.y - source.y) : null;
    const accumulators = [team, all.get(slot), ...(plan.focus.includes(slot) ? [focus] : [])];
    if (all.has(slot) && (metric === 'damage' || leader)) all.get(slot).events.push([battle.time, hpRemoved]);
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
        // A burst's own periodic damage and the operator's elemental
        // talent riders are separate HP events. Never infer burst counts
        // from the gauge sum (which can include overfill).
        if (type === 'elemental') {
          const origin = tags.includes('burst') ? 'burst'
            : tags.includes('talent') ? 'talent' : 'other';
          add(stats.leader_elemental_sources, origin, hpRemoved);
        }
      }
    }
    // Use actual credited HP loss before any display rounding. No interpolation between samples.
    if (goal && leader) {
      if (reached.focus === null && focus.leader_damage >= goal) reached.focus = round(battle.time);
      if (reached.team === null && team.leader_damage >= goal) reached.team = round(battle.time);
    }
  });
  function trackLeaderErosion(source, credit, field, amount) {
    const slot = ownerSlot(credit) ?? ownerSlot(source);
    team[field] += amount;
    if (all.has(slot)) all.get(slot)[field] += amount;
    if (plan.focus.includes(slot)) focus[field] += amount;
  }
  battle.on('elementBurst', ({source, credit, target: enemy, element}) => {
    if (enemy.side !== 'enemy' || !isLeader(enemy) || !withinOutput()) return;
    const slot = ownerSlot(credit) ?? ownerSlot(source);
    add(team.leader_bursts, element, 1);
    if (plan.focus.includes(slot)) add(focus.leader_bursts, element, 1);
    if (all.has(slot)) {
      const unit = all.get(slot);
      add(unit.leader_bursts, element, 1);
      const times = unit.first_leader_burst_s ??= {};
      times[element] ??= round(battle.time);
    }
    if (element === 'erosion') trackLeaderErosion(source, credit, 'leader_erosion_bursts', 1);
  });
  battle.on('elementApplied', ({ source, credit, target: enemy, dmg, amount }) => {
    if (enemy.side !== 'enemy') return;
    if (!withinOutput()) return;
    if (isLeader(enemy) && dmg.element === 'erosion')
      trackLeaderErosion(source, credit, 'leader_erosion_applied', amount);
    const slot = ownerSlot(credit) ?? ownerSlot(source);
    team.element_gauge += amount;
    if (all.has(slot)) all.get(slot).element_gauge += amount;
    if (plan.focus.includes(slot)) focus.element_gauge += amount;
  });
  battle.on('swiftRefund', ({unit, credited}) => {
    const record = all.get(unit.uid);
    if (record) {
      record.swiftSP += credited;
      record.swiftEvents++;
      if (credited > 0 && unit.skill.maxCharges > 1 && unit.skill.charges === unit.skill.maxCharges)
        record.swiftFilled = (record.swiftFilled ?? 0) + 1;
    }
  });
  battle.on('tockaBypass', ({unit}) => {
    const record = all.get(unit.uid);
    if (record) record.bypass++;
  });
  // End-of-frame state. A ready charge can coexist with a missing target,
  // an attack windup or another restriction. This measures overlap, not cause.
  battle.on('tick', ({dt}) => {
    for (const unit of battle.allyUnits) {
      const sk = unit.skill;
      if (!sk?.manual || !sk.ready || sk.active || sk.pending || !unit.alive ||
          !unit.deployed || !unit.canAct || unit.s.flags.silence) continue;
      const record = all.get(unit.uid);
      if (!record) continue;
      record.readyIdle += dt;
      if (battle.time < sk.opReadyAt - 1e-9) record.readyCooling += dt;
    }
  });
  battle.on('skillStart', ({unit, skill, reason}) => {
    const record = all.get(unit.uid);
    if (!record) return;
    const cast = skill?.botChargeCast;
    if (cast) {
      if (cast.full) record.fullCasts = (record.fullCasts ?? 0) + 1;
      if (!cast.free) {
        record.chargesSpent = (record.chargesSpent ?? 0) + cast.before - skill.charges;
        record.spSpent = (record.spSpent ?? 0) + cast.spBefore - skill.spTotal;
      }
    }
    if (reason === 'tocka_s2') record.autoOpen++;
    if (unit.buffs.some(b => b.key.startsWith('tocka:s2:aspd:'))) record.aspdCasts++;
  });
  for (const [hook, key] of [['skillStart', 'starts'], ['skillEnd', 'ends']]) {
    battle.on(hook, ({ unit }) => {
      const record = all.get(unit.uid);
      if (record) record[key].push(battle.time);
    });
  }
  battle.on('deploy', ({ unit, initial }) => {
    const record = all.get(unit.uid);
    if (record) {
      if (initial) record.initial_deployment_observed = true;
      record.first_deploy_s ??= battle.time;
      record.deployments.push(battle.time);
    }
  });
  battle.on('enemySpawn', ({ unit, enemy }) => {
    const spawned = enemy ?? unit;
    if (wave?.definitions.has(spawned?.defId)) {
      counts[spawned.tag]++;
      spawned.profile.noAttack = true;
      battle.after(target.rules.add_duration_s, () => {
        if (spawned.alive) { counts.expired++; battle._remove(spawned, 'expired'); }
      });
      return;
    }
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
  if (wave?.links.size) battle.on('death', ({unit, reason, killer}) => {
    const fraction = wave.links.get(unit.defId);
    if (reason !== 'killed' || !fraction || killer?.side !== 'ally') return;
    const boss = battle.enemies.find(e => e.alive && isLeader(e));
    if (boss) battle.loseHp(boss, boss.s.maxHp * fraction, {source:killer});
  });
  battle.start();
  if (state?.ally_aspd) {
    for (const unit of battle.allyUnits.filter((ally) => ally.kind === 'op')) {
      battle.addBuff(unit, { key: 'bot:acid_rain', persist: true, mods: { aspd: state.ally_aspd } });
    }
  }
  for (const unit of battle.allyUnits) {
    if (unit.kind !== 'op' || !all.has(unit.uid)) continue;
    const kit = skillOf(unit.def);
    if (kit && !['skills', 'kit'].includes(kit.implementation)) warnings.add(`${unit.name}使用通用技能近似`);
    const selectedModule = activeModuleInfo(unit, placed.find((p) => p.uid === unit.uid));
    affected.set(unit.uid, {
      id: unit.defId, name: unit.name, skill: kit, elite: unit.def.golden, base: statsOf(unit.def.stats),
      opening: statsOf(unit.s), module: unit.def.loadout?.moduleId ?? null,
      module_level: unit.def.raw?.module?.level ?? null,
      ...(selectedModule ? {module_info: selectedModule} : {}),
      potential: unit.def.loadout?.potential ?? null, cultivation: unit.cultivate ?? 0,
      initially_deployed: all.get(unit.uid).initial_deployment_observed, range: unit.rangeGrid,
      ...(target.rules.skill_timing_only && (unit.profile?.noAttack || unit.profile?.dmgType === 'heal')
        ? {non_attacking_support: true} : {}),
      agility_covered: Boolean(unit.findBuff('bond:skillfulShip')),
      devour: unit.findBuff('bond:egir:devour')?.mods ?? null,
      ...(unit.mem.devourTargets ? {devour_targets:unit.mem.devourTargets} : {}),
      effective_sp_cost: unit.skill?.spCost ?? null,
    });
    if (!all.get(unit.uid).initial_deployment_observed && !unit.deferDeploy) warnings.add(`${unit.name}未完成初始部署，请检查地格和职业`);
  }

  const timeline = [];
  for (const time of times) {
    // A frame with timestamp t resolves in [t, t+dt). t=0 is the pre-hit baseline.
    while (!battle.finished && battle.time < Math.min(time, end) - 1e-7) battle.step();
    timeline.push({ t: time, damage: focus.damage, leader_damage: focus.leader_damage,
      team_damage: team.damage, team_leader_damage: team.leader_damage,
      leader_hp: options.sharedBoss?.hp ?? null });
  }
  if (battle.time < end - 1e-7) warnings.add('战斗提前终止，未覆盖指定时窗');
  if (battle.errorCount || battle.contentFault) warnings.add(`引擎记录了 ${battle.errorCount || 1} 个异常`);
  if (end > 0 && !targetsSeen.size) warnings.add('战斗窗口内未观测到目标');
  const records = Object.fromEntries([...all].map(([slot, record]) => {
    const { events, ...rest } = record;
    return [slot, { ...rest, ...damageRates(record, Math.min(end, battle.time), plan.warmup) }];
  }));
  const main = {
    ...(reached ? { reached } : {}),
    ...(axisResult ? {skill_axis: axisResult.finish()} : {}),
    ...(wave ? {add_counts:counts,template:wave.template} : {}),
    ticks:battle.tickCount, timeline, focus, team, units: records, panels: Object.fromEntries(affected),
    targets_seen: Object.fromEntries(targetsSeen), stopped_s: battle.time,
    end_reason: battle.reason ?? 'window', warnings: [...warnings], scope_boundary_corrections: scopeBoundaryCorrections,
    hit_cap_cancellations: hitCapCancellations,
  };
  if (clock.run_s === end) return main;
  const saved = structuredClone(main);
  while (!battle.finished && battle.time < clock.run_s - 1e-7) battle.step();
  if (battle.time >= clock.run_s - 1e-7 && !battle.errorCount && !battle.contentFault) {
    saved.extended = {damage:focus.damage, leader_damage:focus.leader_damage,
      team_damage:team.damage, team_leader_damage:team.leader_damage};
  }
  return saved;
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

function goalSummary(rows, key) {
  const times = rows.map(r => r.reached[key]);
  const successes = times.filter(t => t !== null).sort((a, b) => a - b);
  // Unreached samples rank after all observed times. Never take a successes-only median.
  const percentile = p => successes[Math.ceil(times.length * p) - 1] ?? null;
  return { reached: successes.length, trials: times.length, p50_s: percentile(0.5),
    p90_s: percentile(0.9), first_s_by_seed: times };
}

function summarize(rows, metric, recordSkillTimes = false) {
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
    if (combat.some(r => r.mitigation)) units[slot].mitigation = summarizeMitigation(combat);
    if (combat[0].first_leader_burst_s)
      units[slot].first_leader_burst_s_first_seed = combat[0].first_leader_burst_s;
    if (recordSkillTimes) units[slot].skill_times_by_seed = combat.map((row) => ({
      start: row.starts.map(round), end: row.ends.map(round),
      extra_sp: Object.fromEntries(Object.entries(row.extraSP ?? {}).map(([k, v]) => [k, round(v)]).filter(([, v]) => v > 0)),
      opening_extra_sp: Object.fromEntries(Object.entries(row.openingExtraSP ?? {}).map(([k, v]) => [k, round(v)]).filter(([, v]) => v > 0)),
    }));
    const skill = panels[slot]?.skill;
    if (skill?.max_charges > 1 || skill?.activation === 'MANUAL' || combat.some(r => r.swiftEvents || r.aspdCasts || r.autoOpen)) {
      units[slot].skill_stats = {
        casts: mean(combat.map(r => r.starts.length)),
        swift_refund_events: mean(combat.map(r => r.swiftEvents)),
        swift_sp_credited: mean(combat.map(r => r.swiftSP)),
        tocka_s2_forced_casts: mean(combat.map(r => r.autoOpen)),
        casts_during_tocka_s2: mean(combat.map(r => r.aspdCasts)),
        tocka_s2_casts_during_cooldown: mean(combat.map(r => r.bypass)),
        manual_ready_idle_s: mean(combat.map(r => r.readyIdle)),
        manual_ready_cooling_s: mean(combat.map(r => r.readyCooling)),
      };
      if (skill?.max_charges > 1) units[slot].skill_stats.charge = {
        max_charges: skill.max_charges, charge_mode: skill.charge_mode,
        full_sp: skill.max_charges * panels[slot].effective_sp_cost,
        full_casts: mean(combat.map(r => r.fullCasts ?? 0)),
        charges_spent: mean(combat.map(r => r.chargesSpent ?? 0)),
        sp_spent: mean(combat.map(r => r.spSpent ?? 0)),
        swift_fills: mean(combat.map(r => r.swiftFilled ?? 0)),
      };
    }
    units[slot].deployments_first_seed = combat[0].deployments.map(round);
    if (combat.some((r) => r.egirRevives.length)) {
      units[slot].egir_revives_s_by_seed = combat.map((r) => r.egirRevives.map(round));
    }
    if (combat[0].motes) {
      units[slot].mote_contacts_first_seed = combat[0].motes.contacts;
      units[slot].mote_counts_by_seed = combat.map(({motes: m}) => ({
        ...m, contacts: m.contacts.length, damage: round(m.damage), leader_damage: round(m.leader_damage)
      }));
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
    units[slot].rate_metric = metric;
  }
  const timeline = rows[0].timeline.map((point, i) => Object.fromEntries(
    Object.entries(point).map(([key, value]) => [key, value == null ? null : mean(rows.map((row) => row.timeline[i][key]))]),
  ));
  return {
    focus: averageStats(rows.map((row) => row.focus)), team: averageStats(rows.map((row) => row.team)), units, timeline,
    ticks_first_seed:rows[0].ticks,
    ...(rows[0].skill_axis ? {skill_axis: summarizeAxis(rows)} : {}),
    ...(rows[0].reached ? {goal: {focus: goalSummary(rows, 'focus'), team: goalSummary(rows, 'team')}} : {}),
    ...(rows[0].add_counts ? {wave_template:rows[0].template, add_counts: Object.fromEntries(
      Object.keys(rows[0].add_counts).map(k=>[k,mean(rows.map(r=>r.add_counts[k]))]))} : {}),
    ...(rows.every(r=>r.extended) ? {extended: Object.fromEntries(Object.keys(rows[0].extended)
      .map(k=>[k,mean(rows.map(r=>r.extended[k]))]))} : {}),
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
function splitScenes(cells, trials, duration) {
  const ranges = [];
  let start = 0, scenes = 0, seconds = 0;
  for (const { plan } of cells) {
    for (let i = 0; i < trials; i++) {
      if (scenes === BATCH_MAX_SCENES || seconds + duration > BATCH_MAX_SECONDS) {
        ranges.push([start, start + scenes]);
        start += scenes;
        scenes = 0;
        seconds = 0;
      }
      scenes++;
      seconds += duration;
    }
  }
  ranges.push([start, start + scenes]);
  return ranges;
}

// Cells split at a seed boundary are summarized from the original sample rows so
// that conditional means, observed triggers and the first-seed panel stay exact.
function* storedFightSummaries(total, trials, metric, memory, recordSkillTimes = false) {
  const ranges = memory ?? JSON.parse(readFileSync('/batches/index.json', 'utf8'));
  let next = 0;
  let samples = [];
  for (const [start, end, resident] of ranges) {
    if (start !== next || end <= start || end > total) fail('分批结果的场次不连续');
    const part = resident ?? JSON.parse(readFileSync(`/batches/${start}.json`, 'utf8'));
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
          yield summarize(samples, metric, recordSkillTimes);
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

function experiment(input, skillPreferences, playerSkills, batch, clock, layout, lineupSkills, directBudget = Infinity) {
  object(input, ['plans', 'target', 'time_s', 'seed', 'trials', 'sample_every_s', 'sweep', 'compare', 'metric', 'lock_layers', 'damage_goal', 'skill_axis', 'record_skill_times', 'skill_timing_only',
    'model', 'aggregation', 'weights', 'manual_cooldown_s', 'tocka_respects_cooldown', 'real_time_s', 'boss_round', 'remaining_lp', 'wave_side', 'add_duration_s', 'disable_bonds', 'support_range'], '实验');
  if (input.disable_bonds != null && typeof input.disable_bonds !== 'boolean') fail('disable_bonds 需要布尔值');
  if (Object.hasOwn(input,'tocka_respects_cooldown') && typeof input.tocka_respects_cooldown !== 'boolean') fail('冻河操作冷却对照必须为布尔值');
  const model = input.model ?? 'L1';
  if (!['L1','L2'].includes(model)) fail('model 使用 L1 或 L2');
  if (!clock || Math.abs(TICK*clock.fps-1)>1e-9) fail('隔离引擎步长与请求不符');
  if (input.record_skill_times != null && typeof input.record_skill_times !== 'boolean') fail('record_skill_times 需要布尔值');
  if (input.skill_timing_only && input.record_skill_times !== true) fail('纯时序实验需要记录开关时间');
  if (input.target?.kind != null && !['fixed', 'round15_profile'].includes(input.target.kind))
    fail('领袖场景使用 round15_profile');
  const templates = list(input.plans, 1, 32, '方案');
  const plans = checkPlans(templates, (p) => compilePlan(p, model, clock.battle_s, skillPreferences));
  if (input.disable_bonds && (input.sweep != null || plans.some(p => Object.keys(p.layers).length || Object.keys(p.required).length || p.recipients.size)))
    fail('禁用盟约时不能指定盟约层数、激活人数、盟约扫描或灵巧覆盖对象');
  // Keep the same comparison geometry with and without a scope. The wearer
  // is determined by the experimental variable, never by damage attribution.
  const preferred = new Set(layout ? [layout.slot] : plans.flatMap(plan =>
    plan.units.filter(u => u.items.some(id => scopeItems.has(id))).map(u => u.uid)));
  const freeLayout = preferred.size > 0 && plans.every(p => p.units.every(u => u.row == null));
  const target = targetsFor(input.target, model, freeLayout);
  target.clock = clock;
  if (model==='L1' && (input.wave_side != null || input.add_duration_s != null)) fail('波次参数仅适用于 L2');
  if (input.wave_side != null && !['paired','solo'].includes(input.wave_side)) fail('波次模板需为 paired 或 solo');
  for (const field of ['leader_threshold', 'hit_limit']) {
    if (input.target && Object.hasOwn(input.target, field) && typeof input.target[field] !== 'boolean')
      fail(field + ' 需要布尔值');
  }
  if (Object.hasOwn(input, 'skill_axis')) {
    const slots = list(input.skill_axis, 2, 12, '技能轴').map(label);
    if (new Set(slots).size !== slots.length ||
        plans.some(plan => slots.some(slot => !plan.units.some(u => u.uid === slot))))
      fail('skill_axis 按主力、辅助顺序填各方案都有的不重复 slot');
  }
  if (input.support_range != null && typeof input.support_range !== 'boolean') fail('support_range 需要布尔值');
  if (input.support_range && !input.skill_axis) fail('指定辅助范围需填写 skill_axis=[主力,辅助,...]');
  const supportAxis = input.support_range ? input.skill_axis : [];
  target.rules = {
    ...(input.support_range ? {support_range: true} : {}),
    ...(input.disable_bonds === true ? {disable_bonds: true} : {}),
    ...(input.record_skill_times === true ? {record_skill_times: true} : {}),
    ...(input.skill_timing_only === true ? {skill_timing_only: true} : {}),
    ...(input.skill_axis ? {skill_axis: input.skill_axis} : {}),
    ...(Object.hasOwn(input, 'damage_goal') ? {damage_goal: bounded(input.damage_goal, 1, 1e12, '累计目标伤害')} : {}),
    ...(model==='L2' ? {wave_side:input.wave_side ?? 'paired',
      add_duration_s:bounded(input.add_duration_s ?? 5,0.05,60,'杂兵可攻击时间',false)} : {}),
    manual_cooldown_s: bounded(input.manual_cooldown_s ?? 2, 2, 3, '手动操作冷却'),
    tocka_respects_cooldown: input.tocka_respects_cooldown ?? false,
    element_threshold: input.target?.leader_threshold === false ? 1000 : 2000,
    hit_limit: target.kind !== 'fixed' || (input.target?.hit_limit ?? false),
    ...(target.ids.includes('boss_16:shield') || target.ids.includes('boss_16')
        ? { fin_shield_percent: input.target?.fin_shield_percent ?? 70 } : {}),
  };
  const aggregation = aggregationFor(input, target);
  const time = clock.battle_s;
  const every = bounded(input.sample_every_s ?? Math.max(10, Math.ceil(time / 44)), 1, 90, '采样间隔', false);
  const seed = bounded(input.seed ?? 42, 1, 4_294_967_000, '种子');
  const lockLayers = input.lock_layers ?? true;
  if (typeof lockLayers !== 'boolean') fail('lock_layers 需为布尔值');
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
  for (const plan of plans) {
    const picks = {}, records = new Map();
    for (const unit of plan.units.filter(u => u.diy)) {
      const base = raw.chess[unit.chessId].baseId;
      if (picks[base] && JSON.stringify(picks[base]) !== JSON.stringify(unit.diy)) fail('同一自选槽的技能和模组必须一致');
      picks[base] = unit.diy;
      const op = unitRecord(unit);
      if (!op) fail('自选干员与指定技能不兼容');
      records.set(unit.chessId, op);
    }
    if (records.size) {
      const check = validateDiyPicks(picks, { data: raw, kitted: KITTED_CHARS });
      if (!check.ok) fail('自选阵容无效：' + check.detail);
      plan.game = diyGameData(game, records);
    }
  }
  // Count active core bonds after conversions and self-selected allies, before placement.
  // Direct callers own explicit skills. In chat the model's guess is not a player choice.
  for (const plan of plans) {
    let coreCount;
    for (const unit of plan.units) {
      const op = unitRecord(unit);
      const rule = lineupSkills.get(op.name);
      if (!rule || skillPreferences.has(op.name) || playerSkills?.get(op.name)?.length ||
          (playerSkills === null && unit.skillIndex != null)) continue;
      if (coreCount == null) {
        const bonds = input.disable_bonds ? {} : computeBonds(plan.game ?? game, { board: plan.board, hand: [], layers: plan.layers });
        coreCount = Object.keys(bonds).filter(id => raw.bonds[id].isCore && bonds[id].active).length;
      }
      const skill = coreCount >= 2 ? rule.multiple : rule.single;
      if (!op.skills.some(s => s.index === skill - 1)) fail(`${op.name}没有 S${skill}`);
      if (unit.skillIndex != null && unit.skillIndex !== skill - 1) {
        corrections.set(plan, [...(corrections.get(plan) ?? []), `${op.name} S${skill}`]);
      }
      unit.skillIndex = skill - 1;
    }
  }
  const resolvedPairs = correctSkillLabels(plans, pairs, corrections);
  const trials = bounded(input.trials ?? (target.ids.length > 2 ? 2 : 4), 1, 128, '每场种子数');
  const times = [0];
  for (let t = every; t < time - 1e-7; t += every) times.push(round(t));
  if (times.length > 601) fail('采样点过多，请增加 sample_every_s');
  for (const t of clock.checkpoints_s) if (t < time && !times.includes(t)) times.push(t);
  times.push(time);
  times.sort((a,b)=>a-b);
  const metric = input.metric ?? 'leader_damage';
  if (!['damage', 'leader_damage'].includes(metric)) fail('metric 使用 leader_damage 或 damage');
  const cells = [];
  // An equipment matrix passes only coordinates between chunks. Never
  // reuse equipped units, battle state, trigger results or damage.
  function commonPositions() {
    const template = { ...plans[0], board: new Map(plans[0].board) };
    const base = template.board.get(layout.slot);
    if (!base) fail('装备模板缺少受测干员');
    // A conversion in the first pair must not dictate everyone else's layout.
    template.board.set(layout.slot, { ...base, items: [] });
    return Object.fromEntries(target.ids.map(id =>
      [id, placeUnits(template, target.meta[id], preferred, supportAxis).map(u => [u.row, u.col, u.dir])]));
  }
  const shared = layout ? (layout.positions ?? commonPositions()) : null;
  const prepared = checkPlans(plans, (plan) => {
    // Preflight validated the entire roster. A sample worker only needs
    // placements for plans intersecting its own seed interval.
    const skip = batch?.mode === 'sample' && (
      cells.length * trials >= batch.end || (cells.length + points.length * target.ids.length) * trials <= batch.start);
    const placements = skip ? {} : Object.fromEntries(target.ids.map((id) => [id,
      shared ? plan.units.map((u, i) => {
        const [row, col, dir] = shared[id][i];
        return { ...u, row, col, dir };
      }) : placeUnits(plan, target.meta[id], preferred, supportAxis)]));
    const bondRows = points.map((x) => planBonds(plan, sweep, x, input.disable_bonds));
    for (const bonds of bondRows) {
      for (const id of target.ids) cells.push({ id, plan, bonds, placed: placements[id] });
    }
    return { plan, placements, bondRows };
  });
  const total = cells.length * trials;
  // Estimate the output at two timestamps per tick and roster slot before
  // spending simulation time. Some instantaneous skills can fire more often.
  const skillTimeBound = cells.reduce((n, cell) => n + cell.plan.units.length, 0)
    * trials * Math.ceil(clock.run_s * clock.fps) * 2;
  if (input.record_skill_times && skillTimeBound > 2_000_000)
    fail('逐种子技能时间结果可能过大，请按方案、目标或种子拆批后重试');
  // Bound only this optional diagnostic. Rankings and large grids retain
  // their original experiment budgets, sampling, and compact result format.
  target.observeMitigation = !layout && !input.skill_timing_only &&
    cells.reduce((n, cell) => n + cell.plan.units.length, 0) <= 512;
  const ranges = splitScenes(cells, trials, clock.run_s);
  const needPlan = ranges.length > 1 || Math.trunc(total * clock.run_s) > directBudget;
  if ((!batch && needPlan) || batch?.mode === 'plan') return {
    batch_plan: { ranges, simulations: total, ...(shared && !layout.positions ? { positions: shared } : {}),
      axes: { plans: plans.map((plan) => plan.label), points, targets: target.ids, seed, trials } },
  };

  function runSamples(cell, first, stop) {
    const samples = [];
    for (let i = first; i < stop; i++) {
      samples.push(sample(target, cell.id, cell.plan, cell.bonds, seed + i, times, lockLayers, cell.placed, metric));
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
      blocks.push(first === 0 && stop === trials ? { start: pos, summary: summarize(samples, metric, input.record_skill_times === true) }
        : { start: pos, samples });
      pos += stop - first;
    }
    return { blocks };
  }

  failureStage = batch?.mode === 'assemble' ? 'assembly' : 'simulation';
  const saved = batch?.mode === 'assemble' ? storedFightSummaries(total, trials, metric, batch.memory, input.record_skill_times === true) : null;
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
        const summary = saved ? saved.next().value : summarize(runSamples(cell, 0, trials), metric, input.record_skill_times === true);
        if (!summary) fail('分批缺少目标状态');
        if (exposure > 0) {
          for (const slot of plan.focus) {
            // A measured orbit missing its target is a valid zero. An unobserved cast is not.
            const u = summary.units[slot];
            // A bard or healer can have a complete skill trace without ever hitting an enemy.
            const panel = summary.panels_first_seed[slot];
            if (input.skill_timing_only === true && panel?.non_attacking_support && panel.initially_deployed
                && u.skill_times_by_seed?.length === trials && u.starts_seen === trials) continue;
            if (!u.attempts && !u.mote_counts_by_seed?.every(m => m.orbit_frames > 0))
              summary.warnings.push(`${plan.label} · ${target.meta[id].label ?? '固定目标'} · ${slot} 未观察到命中事件，请核对站位、朝向、部署及技能窗口`);
          }
        }
        for (const warning of summary.warnings) warnings.add(warning);
        const value = summary.focus[metric];
        const team = summary.team[metric];
        const checkpoints = clock.checkpoints_s.map(t=>{
          const row = t > time ? summary.extended : summary.timeline[times.indexOf(t)];
          return {battle_s:t, real_s:t/clock.speed, focus:row?.[metric] ?? null, team:row?.['team_'+metric] ?? null};
        });
        return { target: id, ...summary, checkpoints, window_dps: round(value / time), effective_dps: exposure ? round(value / exposure) : null,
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
      ...unit, name: unitRecord(unit).name, bonds: pieceBonds(plan.game ?? game, plan.board.get(unit.uid)),
    }));
    results.push({ label: plan.label, focus: plan.focus, roster, layers: plan.layers, points: rows,
      effective_output_s: plan.effective, warmup_s: plan.warmup, output_windows_s: plan.windows,
      placements: Object.fromEntries(target.ids.map((id) => [id, Object.fromEntries(placements[id].map(
        ({ uid, row, col, dir }) => [uid, [row, col, dir]]))])),
    });
  }
  if (saved && !saved.next().done) fail('分批含有额外目标状态');
  const layerIds = new Set([...plans.flatMap((plan) => Object.keys(plan.layers)), ...(sweep ? [sweep] : [])]);
  const uses = (id, count, layers = 0) => results.some(plan => plan.points.some(({bonds}) => {
    const entry = bonds[id];
    return entry?.active && entry.count >= count && (entry.layers ?? 0) >= layers;
  }));
  return {
    version: VERSION, mode: MODE, model, clock, round: clock.boss_round ? ROUND : null, targets: target.meta, target_kind: target.kind, stage: target.stage ?? 'fixed',
    ...(target.requestedStates ? { requested_states: target.requestedStates } : {}),
    rules: target.rules,
    layer_names: Object.fromEntries([...layerIds].map((id) => [id, raw.bonds[id].name])),
    ...(aggregation ? { aggregation } : {}),
    metric, seeds: Array.from({ length: trials }, (_, i) => seed + i), simulations: total, times,
    window_s: time, lock_layers: lockLayers, sweep: sweep ? { id: sweep, name: raw.bonds[sweep].name, points } : null,
    plans: results, comparisons: compare(results, resolvedPairs, sweep, times, target.ids),
    comparison_columns: ['layer', 'left_minus_right', 'difference_pct_of_right', 'left_share_of_pair'],
    warnings: [...warnings],
    complete: warnings.size === 0,
    conditions: [
      ...(input.disable_bonds ? ['本次为禁用所有盟约效果的实验对照，保留干员特质、技能和装备。'] : []),
      ...(plans.some(p => p.game) ? ['外援使用自选槽的技能、模组、盟约和召唤物，无常驻卫戍特质。召唤物站位、转火和特殊技能时序依赖模拟器实现，结果仅供参考。'] : []),
      `目标元素阈值 ${target.rules.element_threshold}，` +
        (target.rules.hit_limit ? '单段结算值直接比较，达到30万时整段取消，不取整。' : '训练靶未启用30万限伤。'),
      `每战斗秒${clock.fps}帧，${clock.speed}倍，主窗${time}战斗秒约合${clock.real_s}现实秒。DPS按战斗秒计。`,
      target.kind === 'round15_profile' ? '第15回合固定领袖状态，保留免疫、防抗和限伤，不模拟地图、领袖移动及受击生存。' :
          '受控常驻目标，按输入面板结算。',
      '同一目标内各方案使用相同种子编号；闪避、暴击、装备和其他随机触发仍按种子抽样。狙击镜按中心距严格大于3格。',
      ...(preferred.size ? ['狙击镜对照按目标优先兼顾普攻、技能射程、护甲方向和三格外距离。' +
        (shared ? '全装备池共用同一套逐目标站位。' : '') +
        (freeLayout && target.kind === 'round15_profile' ? '大体型靶位(行9,列6)，小体型假设停在(行10,列8.25)，可能仅技能可达，空窗损失照计。' : '') +
        '实际覆盖按命中记录，未穷举地图最优解。'] : []),
      ...(waveNotes(model,target.rules)),
      '分段与有效时长仅筛选计伤事件，技能、冷却与随机状态始终连续推进。',
      ...(uses('siracusaShip', 6) ? ['六叙按同场共享计数。siracusa 中 rolls 和 procs 是统计窗口内每场平均判定与触发次数，leader_ 前缀只计领袖。触发次数不等于实际扣血次数。'] : []),
      ...(uses('ursusShip', 6) ? ['六乌暂按减伤和屏障后的每笔非真伤分摊，无来源也可转换。每秒流失一次，持续 10 秒，伤害来源被击倒时停止相应流失。'] : []),
      ...(uses('swiftShip', 2) || results.some(p => p.roster.some(u => u.name === '冻河')) ?
        [`迅捷回技不等于开技。自动操作暂按单人${target.rules.manual_cooldown_s}秒冷却、同队间隔至少0.2秒近似。冻河S2每6帧尝试触发，${target.rules.tocka_respects_cooldown ? "本组假定须等个人操作冷却结束（对照）" : "本组假定可以绕过个人操作冷却（待核实）"}。skill_stats 为全窗场均，swift_sp_credited 受充能上限限制，manual_ready_idle_s 是有技力未开技的时间，manual_ready_cooling_s 是其中与个人冷却重叠的时间，可能同时缺目标。tocka_s2_casts_during_cooldown 是冻河在个人冷却中触发的次数。`] : []),
      ...(uses('swiftShip', 2, 40) ? ['40 层起，迅捷成员的两笔回技暂按同概率、两次独立判定处理。'] : []),
      ...(target.ids.includes('boss_16:shield') || target.ids.includes('boss_16') ?
        [`鳍盾物法减伤本次用 ${target.rules.fin_shield_percent}%，现期 PRTS 为75%，游戏数据表为70%，待实测。`] : []),
      ...(aggregation ? [aggregation.method] : []),
      lockLayers ? '固定开场盟约层数，关闭局内层数成长。' : '使用该场地的局内层数成长规则。',
      '战斗和部分技能时点来自同人引擎，游戏录像可能与之不同。局外合成和运营成本须作为共同对照另行核对。',
    ],
  };
}

function dispatch(request) {
  failureStage = 'preflight';
  sampledScenes = 0;
  try {
    if (request.rules_revision !== botRules) fail('规程修正版本不符，请核对隔离引擎挂载。');
    const skillPreferences = new Map(Object.entries(request.skill_preferences ?? {}));
    const lineupSkills = new Map(Object.entries(request.lineup_skills ?? {}));
    const playerSkills = request.player_skills == null ? null : new Map(Object.entries(request.player_skills));
    if (request.operation === 'equipment_pool') return equipmentPool(request.input, skillPreferences);
    if (request.operation === 'lookup') return lookup(request.input, skillPreferences, lineupSkills);
    if (request.memory && request.batch?.mode === 'assemble') request.batch.memory = request.memory;
    return experiment(request.input, skillPreferences, playerSkills, request.batch, request.clock, request.layout,
      lineupSkills, request.direct_budget_s);
  } catch (error) {
    return { error: String(error?.message ?? error).slice(0, 280),
      failure_stage: failureStage, simulations: sampledScenes,
      ...(error.rejectedPlans ? { rejected_plans: error.rejectedPlans } : {}) };
  }
}

if (process.argv[2] === '--resident') {
  const { serve } = await import('./battle_stream.mjs');
  serve(dispatch);
} else {
  process.stdout.write(JSON.stringify(dispatch(JSON.parse(readFileSync(0, 'utf-8')))));
}
