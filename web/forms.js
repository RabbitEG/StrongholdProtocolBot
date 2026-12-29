import { highlights } from './summary.js'
import { avatar } from './avatars.js'
import { extraLabels, extraEnums } from './labels.js'
import { samples } from './samples.js'
// Parameter forms are generated from the same schemas used by the local tools.
export const toolInfo = {
  lookup_cn_operator: ['国服干员档案', '资料查询', '按练度、技能和模组查看国服本篇面板。卫戍协议内的面板另计。'],
  search_local: ['规程资料检索', '资料查询', '检索本机资料库中的原文和出处。'],
  project_shop_actions: ['商店操作推演', '商店与追牌', '输入当前商店、手牌和金币，查看可执行的操作'],
  check_terminal_dps: ['理论输出校验', '伤害与技能', '逐项检查固定目标的输出条件'],
  calculate_combat_attribute: ['面板属性', '伤害与技能', '计算面板、直接加成和最终加成'],
  calculate_damage_packet: ['单次伤害', '伤害与技能', '按攻击、防御和减伤计算一次伤害'],
  calculate_attack_interval: ['攻击间隔', '伤害与技能', '按攻速与帧数计算实际攻击间隔'],
  calculate_effect_stacking: ['效果叠加', '伤害与技能', '计算多项效果的叠加'],
  calculate_buff_duration: ['效果持续时间', '伤害与技能', '计算持续时间和异常抵抗的影响'],
  calculate_sp_readiness: ['技能启动时间', '伤害与技能', '根据技力与回复方式计算启动时间'],
  compare_skill_timing: ['技能覆盖对比', '伤害与技能', '比较克莱门莎与辅助的技能时间'],
  simulate_clementia_s3: ['克莱门莎伤害模拟', '伤害与技能', '输入面板和目标防御进行模拟'],
  evaluate_covenant: ['盟约效果', '盟约与卡池', '查看不同层数和人数的盟约效果'],
  compare_damage_windows: ['伤害窗口对比', '伤害与技能', '比较不同输出时间下的累计伤害'],
  calculate_draw_probability: ['抽中概率', '概率计算', '计算不放回抽样时至少抽中目标的概率'],
  calculate_swallow_sensitivity: ['吞噬收益比较', '伤害与技能', '比较不同吞噬攻击力下的伤害'],
  plan_cash_items: ['经济装备规划', '经济与装备', '计算钱包、存折和购物安排'],
  plan_coupon: ['调度券选人', '经济与装备', '按人员和装备选择目标'],
  plan_hammer_rewards: ['小重锤收益', '经济与装备', '计算电击和额外奖励'],
  plan_smith_upgrades: ['铁匠升级', '经济与装备', '计算装备进阶与位置'],
  plan_level_route: ['升级路线', '经济与装备', '比较回合、金币与升级顺序'],
  lookup_round_rewards: ['每轮奖励', '经济与装备', '查询每轮收益、悬赏和奖励'],
  plan_round_budget: ['跨轮预算', '经济与装备', '计算升级、买人和刷新的预算'],
  plan_round_hunt: ['跨轮追人', '商店与追牌', '规划跨轮购买、刷新和升级'],
  plan_collection: ['阵容收集', '商店与追牌', '计算跨轮收集与升级的机会'],
  plan_gear_recovery: ['装备找回', '经济与装备', '按持有者和空位规划装备回收'],
  plan_pair_promotion: ['两张合成', '商店与追牌', '计算已有两张时的精锐方案'],
  plan_refresh_income: ['赠刷收益', '商店与追牌', '比较各回合赠送刷新次数'],
  plan_sale: ['卖牌补钱', '商店与追牌', '计算保留指定干员时的卖牌方案'],
  compare_round15_clementia_bosses: ['六领袖伤害对比', '伤害与技能', '分别对比六种领袖及其状态'],
  evaluate_equipment: ['装备效果', '经济与装备', '查询佩戴、合成和装备效果'],
  plan_equipment_picks: ['装备选择', '经济与装备', '输入当前装备和候选，比较选择'],
  compare_secondary_conversion: ['转维转谢对比', '盟约与卡池', '比较维多利亚与谢拉格的收益'],
  lookup_ban_pool: ['Ban 位与卡池', '盟约与卡池', '根据禁用情况查询留池和概率'],
  calculate_skill_stacks: ['技能叠层', '盟约与卡池', '计算技能触发的盟约层数'],
  plan_layer_deadline: ['追层换人时点', '盟约与卡池', '规划不同回合的叠层来源'],
  plan_lineup: ['单队阵容', '阵容规划', '根据已有干员和目标盟约补位'],
  plan_pair_lineups: ['两队阵容', '阵容规划', '比较共享干员下的两队安排'],
  plan_roster_coverage: ['阵容覆盖', '阵容规划', '比较多套阵容与备选人员'],
  plan_shop_budget: ['刷卡预算', '商店与追牌', '根据金币、免费刷新和卡池求概率'],
  plan_shop_finish: ['商店买齐', '商店与追牌', '计算补齐阵容所需的刷新和金币'],
  plan_joint_shops: ['双人共池', '商店与追牌', '考虑共池时比较两人的刷新安排'],
  plan_shop_freeze: ['锁店概率', '商店与追牌', '比较现在买与锁店后的情况'],
  plan_reward_chain: ['奖励与买人', '商店与追牌', '比较奖励选择、买人和升本'],
  plan_reward_buys: ['奖励购买', '商店与追牌', '结合金币和空位选择奖励'],
  plan_beacon_gift: ['信标赠送', '经济与装备', '计算信标可能赠给谁'],
  scan_scenarios: ['参数扫描', '综合计算', '批量比较一个条件变化后的结果'],
  lookup_round15_bosses: ['终极领袖资料', '伤害与技能', '查看第 15 回合六领袖数值'],
  run_normal_defense: ['常规守线', '战场仿真', '比较不同守线方案'],
  run_lane_defense: ['阵容守线', '战场仿真', '模拟指定阵容与站位'],
  run_round_progress: ['逐轮叠层', '战场仿真', '比较通关和叠层方案'],
  run_facing_defense: ['调整朝向', '战场仿真', '计算调整干员朝向后的效果'],
  plan_lane_gear: ['守线装备分配', '战场仿真', '比较装备分配方案'],
  plan_lane_purchase: ['守线购买', '战场仿真', '比较购买不同干员的守线结果'],
  plan_lane_summons: ['召唤物站位', '战场仿真', '计算召唤物安排'],
  plan_lane_waves: ['多波来敌', '战场仿真', '比较多种敌方波次'],
  compare_lane_boards: ['多阵容对比', '战场仿真', '比较多套站位阵容'],
  compare_defense_boards: ['两套站位对比', '战场仿真', '按同一敌方条件比较两套阵容'],
  plan_board_transfer: ['阵容转型', '战场仿真', '计算转型和换人方案'],
  run_coop_assault: ['联合进攻', '战场仿真', '计算队伍协作输出'],
  plan_hidden_swaps: ['隐藏交换', '战场仿真', '规划两队换人'],
  calculate_shop_odds: ['商店概率', '商店与追牌', '输入目标与禁用盟约，计算商店概率'],
  lookup_battle_catalog: ['战场资料', '战场仿真', '查询战场引擎中的干员和装备'],
  run_battle_experiment: ['战场实验', '战场仿真', '配置阵容、目标和实验窗口'],
  calculate_python: ['自定义计算', '综合计算', '运行自定义数值计算'],
}

const labels = {
  population: '总牌数',
  targets: '目标牌数',
  draws: '抽取张数',
  at_least: '至少命中',
  attack: '攻击力',
  attack_multiplier: '攻击倍率',
  added_attack: '额外攻击力',
  damage_type: '伤害类型',
  mitigation_stat: '目标防御或法抗',
  base_interval_seconds: '基础攻击间隔（秒）',
  attack_speed: '攻击速度',
  boss_round: '是否领袖回合',
  attribute: '属性',
  base: '基础数值',
  effect: '效果',
  rates_percent: '百分比列表',
  provider_values: '提供者数值',
  base_duration_seconds: '基础持续时间（秒）',
  recovery_type: '技力回复方式',
  required_sp: '技能消耗技力',
  current_sp: '当前技力',
  ammo_duration_s: '弹药持续时间（秒）',
  rounds: '轮数',
  base_attack: '基础攻击力',
  defense: '目标防御',
  covenant: '盟约',
  covenants: '盟约',
  layers: '当前层数',
  member_count: '干员人数',
  threshold_member_count: '门槛人数',
  target_is_member: '受益者是否属于盟约',
  round_no: '当前回合',
  deadline: '截止回合',
  budget: '当前金币',
  reserve: '保留金币',
  level: '调配中心等级',
  upgrade_price: '升级价格',
  operator: '干员',
  target: '目标',
  targets: '目标',
  name: '名称',
  elite: '精锐',
  seed: '随机种子',
  trials: '模拟次数',
  slots: '剩余位置',
  owned: '已拥有干员',
  banned_covenants: '已禁用盟约',
  ban_code: '本局代号',
  code: '代号或编号',
  pinyin: '代号读音',
  query: '组合查询',
  tier: '阶级',
  wearers: '穿戴者',
  wearer: '穿戴者',
  equipped: '已装备',
  offers: '当前候选',
  items: '装备',
  gear: '装备',
  sources: '叠层来源',
  event: '触发时机',
  role: '人员状态',
  count: '次数',
  goal: '目标层数',
  a: '方案 A',
  b: '方案 B',
  plans: '方案',
  cases: '计算情况',
  free_refreshes: '免费刷新次数',
  max_refreshes: '最多刷新次数',
  need: '还需张数',
  shown: '商店展示张数',
  economy: '经济模式',
  probability: '概率',
  probability_pct: '概率（%）',
  expected_hits: '期望命中数',
  ruleset: '规则版本',
  model: '计算模型',
  sources_url: '资料来源',
  support: '辅助',
  coverage_seconds_by_round: '各轮覆盖秒数',
  coverage_fraction: '总覆盖率',
  first_ready_s: '首次技能就绪（秒）',
  windows_s: '技能时间窗（秒）',
  description: '说明',
  minimum_members: '最低激活人数',
  activation_met: '是否激活',
  expected_hits: '期望命中数',
  risk: '风险',
  source: '来源',
  notes: '备注',
  reason: '原因',
  outcome: '结果',
  warnings: '注意事项',
  total: '合计',
  count: '数量或次数',
  amount: '数量',
  members: '成员',
  member: '成员',
  stacks: '层数',
  mode: '模式',
  difficulty: '难度',
  known_banned: '已知禁用盟约',
  known_active: '已知未禁用盟约',
  given: '已知条件',
  relation: '存在状态',
  names: '干员名单',
  profession: '职业',
  branch: '职业分支',
  anti_air: '可对空',
  stacking: '可叠层',
  roster: '留池名单',
  metric: '统计指标',
  events: '事件',
  exactly: '恰好',
  at_most: '至多',
  condition: '条件',
  level: '调配中心等级',
  round: '回合',
  price: '价格',
  spend: '花费',
  income: '收入',
  probability_pct: '概率（%）',
  acquisition: '获取方式',
  rarity: '阶级',
  result: '结果',
  results: '计算结果',
  alternatives: '目标备选',
  owned: '已有干员',
  hand: '手牌',
  board: '上场干员',
  hand_full: '手牌是否已满',
  buy_price: '买入价格',
  initial_free: '当前免费刷新次数',
  max_level: '最高等级',
  free_slots: '空位',
  advanced: '是否进阶',
  current_sp: '当前技力',
  sp_per_event: '单次回复技力',
  same_alliance_count: '同盟约人数',
  attack_speed_bonus: '额外攻速',
  attack_percent_bonus: '攻击力加成（%）',
  normal_first_hit_delay_s: '首击延迟（秒）',
  battle_duration_s: '战斗时间（秒）',
  boss_round: '领袖回合',
  outgoing_multipliers: '攻击方伤害倍率',
  flat_penetration: '固定穿透',
  penetration_percent: '穿透比例',
  required_sp: '所需技力',
  initial_sp: '初始技力',
  directions: '方向',
  damage: '伤害',
  comparison: '对比结果',
  active_seconds: '有效输出（秒）',
  relative_damage: '相对伤害',
  assumption: '计算假设',
  dps: 'DPS',
  time_s: '时间（秒）',
  total_damage: '累计伤害',
}
const enums = {
  physical: '物理',
  arts: '法术',
  true: '真实',
  all: '全部',
  none: '无',
  some: '部分',
  auto: '自动',
  first: '第一位',
  second: '第二位',
  pair: '两位',
  on: '开启',
  off: '关闭',
  normal: '普通',
  elite: '精锐',
  natural: '自然回复',
  attack: '攻击回复',
  defense: '受击回复',
}
Object.assign(labels, extraLabels, {
  query: '查询条件',
  matches: '命中资料',
  text: '正文',
  section: '章节',
  url: '来源',
  revision: '资料版本',
  kind: '类型',
  title: '标题',
  subject: '主题',
  inputs: '输入参数',
  position: '位置',
  known_banned: '已知禁用',
  known_active: '已知保留',
  trait_contains: '特质原文包含',
  given: '已知条件',
  events: '要计算的事件',
  stacking: '是否能叠层',
  roster: '留池干员',
  trait_category: '特质类型',
  not_banned_covenants: '未禁用盟约',
  support: '辅助',
  source: '来源',
  attack_multiplier_boosts: '额外攻击倍率',
  stats: '面板属性',
  talents: '天赋',
  skills: '技能',
  options: '可选模组',
  modules: '模组',
  stronghold: '卫戍协议身份',
  name: '名称',
  execution: '执行环境',
})
Object.assign(enums, extraEnums)
Object.assign(labels, {
  raw: '减伤前数值',
  effective_mitigation_stat: '实际防御或抗性',
  floor_at_mitigation: '保底伤害',
  after_mitigation: '经过防御或抗性后',
  after_outgoing_multipliers: '造成伤害倍率结算后',
  incoming_trace: '承伤过程',
  amount: '数值',
  packet_outcome: '伤害结算',
  scope: '适用范围',
  sources: '资料来源',
  version: '规程版本',
  patch: '规程版本',
  asset_version: '数据版本',
  season: '赛季',
  sequence: '序列',
  mode_id: '玩法编号',
  mode_type: '玩法类型',
  sampling: '抽样模型',
  method: '计算方法',
  core: '核心盟约',
  addon: '附加盟约',
  draw_model: '抽样规则',
  roster_rule: '干员留池规则',
  complete_ban_list: '禁用是否完整',
  retained: '留池干员',
  excluded: '出池干员',
  special_acquisition: '特殊获取',
  base_count: '总人数',
  matching_states: '满足条件的组合数',
  mass_numerator: '分子',
  mass_denominator: '分母',
  fraction: '分数',
  denominator: '符合前提的组合数',
  definition: '事件定义',
  threshold: '达标效果',
  activation_met: '是否激活',
  coverage: '覆盖范围',
  event_rules: '触发条件',
  interpretation: '说明',
  additional_arts_damage_attack_percent: '额外法伤占攻击力（%）',
  target_scope: '生效对象',
  enemy_resistance_reduction_per_damage: '单次法抗削减',
  enemy_resistance_reduction_cap: '法抗削减上限',
  met: '是否满足条件',
  fixed_layers: '固定层数',
  numeric_coverage: '数值覆盖范围',
  bosses: '各领袖结果',
  continuous_attack_rate: '每秒攻击次数',
  cooldown_seconds: '间隔（秒）',
  fps: '帧率',
  mean_damage: '平均伤害',
  mean_dps: '平均 DPS',
  next_row: '下一排命中概率',
  rows_only: '商店命中概率',
  combined: '合计命中概率',
  assumptions: '计算假设',
  feasible: '能否实现',
  plan: '方案',
  take: '选取顺序',
  steps: '操作步骤',
  unresolved: '未满足条件',
  minimum_take: '最少选取数量',
  attack_speed_bonus: '攻速加成',
  clementia_first_ready_s: '克莱门莎首次就绪（秒）',
  clementia_windows_s: '技能时间窗（秒）',
  clementia_ammo_durations_s: '每轮弹药持续时间（秒）',
})
const examples = {
  calculate_python: {
    code: 'result = {"总伤害": inputs["攻击力"] * inputs["次数"]}',
    inputs: { 攻击力: 800, 次数: 3 },
  },
  lookup_cn_operator: { name: '银灰' },
  search_local: { query: '克莱门莎', limit: 5 },
  calculate_draw_probability: { population: 10, targets: 2, draws: 3, at_least: 1 },
  evaluate_covenant: { covenant: '灵巧', layers: 400, member_count: 3 },
  compare_skill_timing: { ammo_duration_s: 40, rounds: 3 },
  lookup_ban_pool: {
    tier: 4,
    banned_covenants: ['精准', '迅捷', '灵巧', '远见', '奥术', '乌萨斯', '萨尔贡', '叙拉古', '炎', '维多利亚'],
  },
  calculate_attack_interval: { base_interval_seconds: 1, attack_speed: 100 },
  calculate_damage_packet: { damage_type: 'physical', attack: 1000, mitigation_stat: 500 },
}
const el = (tag, cls, text) => {
  const x = document.createElement(tag)
  if (cls) x.className = cls
  if (text !== undefined) x.textContent = text
  return x
}
const labelFor = (key, schema) =>
  schema?.title || (Object.hasOwn(labels, key) ? labels[key] : null) || key.replaceAll('_', ' ')
function resolved(s, root) {
  if (s?.$ref?.startsWith('#/$defs/')) return root.$defs?.[s.$ref.slice(8)] || s
  return s || {}
}
function isObject(x) {
  return x !== null && typeof x === 'object' && !Array.isArray(x)
}
function inputList(key, ctx) {
  if (/covenant|bond|known_banned|known_active/.test(key)) return ctx.bonds
  if (
    /item|gear|equipment|equipped|reserve|loose/.test(key) ||
    (/offer/.test(key) && /equipment|gear|coupon/.test(ctx._toolName || ''))
  )
    return ctx.equipment
  if (
    /operator|owner|carrier|wearer|fighter|owned|candidates|mates|names|^name$|exclude|keep|held|picks|elite|^buy$|target|offer/.test(
      key,
    )
  )
    return ctx.operators
  return null
}
function setOptions(input, items) {
  if (!Array.isArray(items) || !items.length) return
  const id = 'options-' + Math.random().toString(36).slice(2)
  const list = el('datalist')
  list.id = id
  for (const value of items) {
    const o = el('option')
    o.value = typeof value === 'string' ? value : value.name || ''
    if (o.value) list.append(o)
  }
  input.setAttribute('list', id)
  input.after(list)
}
function control(schema, value, key, root, ctx, depth = 0) {
  schema = resolved(schema, root)
  if (key === 'code' && ctx._toolName === 'calculate_python') {
    const area = el('textarea', 'forms-json')
    area.value = value || ''
    area.spellcheck = false
    return { node: area, read: () => (area.value.trim() ? area.value : undefined) }
  }
  if (depth > 8) {
    const a = el('textarea', 'forms-json')
    a.value = value === undefined ? '' : JSON.stringify(value, null, 2)
    a.placeholder = '填写 JSON'
    return { node: a, read: () => (a.value.trim() ? JSON.parse(a.value) : undefined) }
  }
  if (schema.anyOf || schema.oneOf) {
    const choices = (schema.anyOf || schema.oneOf).filter((x) => x.type !== 'null')
    if (choices.length === 1)
      return control({ ...choices[0], description: schema.description }, value, key, root, ctx, depth + 1)
    const wrap = el('div', 'forms-union')
    const select = el('select')
    for (const [i, c] of choices.entries()) {
      const o = el(
        'option',
        null,
        c.type === 'array'
          ? '逐项输入'
          : c.type === 'object'
            ? '填写对象'
            : c.type === 'integer' || c.type === 'number'
              ? '填写数值'
              : '选择或填写',
      )
      o.value = String(i)
      select.append(o)
    }
    let index = choices.findIndex(
      (c) =>
        c.type ===
        (Array.isArray(value)
          ? 'array'
          : typeof value === 'number'
            ? Number.isInteger(value)
              ? 'integer'
              : 'number'
            : typeof value),
    )
    if (index < 0) index = 0
    select.value = String(index)
    let current
    const box = el('div')
    function change() {
      current = control(choices[Number(select.value)], value, key, root, ctx, depth + 1)
      box.replaceChildren(current.node)
    }
    select.addEventListener('change', () => {
      value = undefined
      change()
    })
    change()
    wrap.append(select, box)
    return { node: wrap, read: () => current.read() }
  }
  if (
    (schema.type === 'object' || schema.properties) &&
    !schema.properties &&
    (!schema.additionalProperties || schema.additionalProperties === true)
  ) {
    const area = el('textarea', 'forms-json')
    area.value = value === undefined ? '' : JSON.stringify(value, null, 2)
    area.placeholder = '填写 JSON 对象，如 {"名称": 1}'
    return {
      node: area,
      read: () => {
        if (!area.value.trim()) return undefined
        const v = JSON.parse(area.value)
        if (!isObject(v)) throw new Error('请填写 JSON 对象')
        return v
      },
    }
  }
  if (schema.type === 'object' || schema.properties) {
    const wrap = el('div', 'forms-object')
    let controls = {}
    const props = schema.properties || {}
    for (const [name, s] of Object.entries(props)) {
      const req = (schema.required || []).includes(name)
      const row = field(name, s, value?.[name], root, ctx, depth + 1, req)
      controls[name] = row.read
      wrap.append(row.node)
    }
    if (schema.additionalProperties && typeof schema.additionalProperties === 'object') {
      const grid = el('div', 'forms-map')
      const rows = []
      function add(k = '', v = undefined) {
        const row = el('div', 'forms-array-row')
        const name = el('input')
        name.placeholder = '名称'
        name.value = k
        const entry = control(schema.additionalProperties, v, key, root, ctx, depth + 1)
        const del = el('button', 'forms-remove', '移除')
        del.type = 'button'
        del.onclick = () => {
          row.remove()
          rows.splice(rows.indexOf(read), 1)
        }
        const read = () => [name.value.trim(), entry.read()]
        rows.push(read)
        row.append(name, entry.node, del)
        grid.append(row)
      }
      if (isObject(value)) for (const [k, v] of Object.entries(value)) if (!(k in props)) add(k, v)
      const button = el('button', 'forms-add', '＋ 添加一项')
      button.type = 'button'
      button.onclick = () => add()
      wrap.append(grid, button)
      return {
        node: wrap,
        read: () => {
          const out = {}
          for (const [k, f] of Object.entries(controls)) {
            const v = f(true)
            if (v !== undefined) out[k] = v
          }
          for (const f of rows) {
            const [k, v] = f()
            if (k && v !== undefined) out[k] = v
          }
          if (Object.keys(out).length) for (const f of Object.values(controls)) f(false)
          return Object.keys(out).length ? out : undefined
        },
      }
    }
    return {
      node: wrap,
      read: () => {
        const out = {}
        for (const [k, f] of Object.entries(controls)) {
          const v = f(true)
          if (v !== undefined) out[k] = v
        }
        if (Object.keys(out).length) for (const f of Object.values(controls)) f(false)
        return Object.keys(out).length ? out : undefined
      },
    }
  }
  if (schema.type === 'array') {
    const wrap = el('div', 'forms-array')
    const rows = []
    const list = el('div', 'forms-array-list')
    function add(v) {
      const row = el('div', 'forms-array-row')
      const entry = control(schema.items || {}, v, key, root, ctx, depth + 1)
      const button = el('button', 'forms-remove', '移除')
      button.type = 'button'
      const f = () => entry.read()
      button.onclick = () => {
        rows.splice(rows.indexOf(f), 1)
        row.remove()
      }
      rows.push(f)
      row.append(entry.node, button)
      list.append(row)
    }
    for (const v of value || []) add(v)
    const addButton = el('button', 'forms-add', '＋ 添加一项')
    addButton.type = 'button'
    addButton.onclick = () => add(undefined)
    const empty = el('label', 'forms-empty-list')
    const check = el('input')
    check.type = 'checkbox'
    if (Array.isArray(value) && value.length === 0) check.checked = true
    empty.append(check, document.createTextNode('明确指定空列表'))
    wrap.append(list, addButton, empty)
    return {
      node: wrap,
      read: () => {
        const a = rows.map((f) => f()).filter((x) => x !== undefined)
        return a.length ? a : check.checked ? [] : undefined
      },
    }
  }
  if (schema.type === 'boolean') {
    const select = el('select')
    for (const [v, t] of [
      ['', '使用默认'],
      ['true', '是'],
      ['false', '否'],
    ]) {
      const o = el('option', null, t)
      o.value = v
      select.append(o)
    }
    if (value !== undefined) select.value = String(value)
    return { node: select, read: () => (select.value === '' ? undefined : select.value === 'true') }
  }
  if (schema.enum) {
    const select = el('select')
    const empty = el('option', null, '请选择')
    empty.value = ''
    select.append(empty)
    for (const v of schema.enum) {
      const o = el('option', null, enums[v] || String(v))
      o.value = String(v)
      select.append(o)
    }
    if (value !== undefined) select.value = String(value)
    return {
      node: select,
      read: () =>
        select.value === ''
          ? undefined
          : schema.type === 'integer' || schema.type === 'number'
            ? Number(select.value)
            : select.value,
    }
  }
  const input = el('input')
  input.type = schema.type === 'integer' || schema.type === 'number' ? 'number' : 'text'
  if (input.type === 'number') {
    input.step = schema.type === 'integer' ? '1' : 'any'
    if (schema.minimum !== undefined) input.min = schema.minimum
    if (schema.maximum !== undefined) input.max = schema.maximum
  }
  if (value !== undefined && value !== null) input.value = String(value)
  input.placeholder = schema.default !== undefined ? `默认 ${schema.default}` : '留空使用默认'
  const holder = el('div')
  holder.append(input)
  const isOperator = input.type === 'text' && (
    ['operator', 'wearer', 'owner', 'carrier', 'fighter'].includes(key) ||
    (key === 'name' && ctx._toolName === 'compare_damage_windows')
  )
  if (isOperator) {
    holder.classList.add('forms-operator-input')
    const portrait = el('span', 'forms-operator-preview')
    portrait.setAttribute('aria-hidden', 'true')
    const updatePortrait = () => {
      portrait.replaceChildren(avatar(input.value.trim(), 32))
      portrait.hidden = !portrait.hasChildNodes()
    }
    input.addEventListener('input', updatePortrait)
    updatePortrait()
    holder.prepend(portrait)
  }
  if (input.type === 'text') setOptions(input, inputList(key, ctx))
  return {
    node: holder,
    read: () => {
      if (!input.value.trim()) return undefined
      if (!input.checkValidity()) throw new Error(`${labelFor(key, schema)} 超出可输入范围`)
      if (input.type === 'number') {
        const x = Number(input.value)
        if (!Number.isFinite(x)) throw new Error(`${labelFor(key, schema)} 需要填写数字`)
        return x
      }
      return input.value.trim()
    },
  }
}
function field(key, schema, value, root, ctx, depth, required) {
  schema = resolved(schema, root)
  const folded = depth > 0 && !required && value === undefined && (schema.type === 'object' || schema.properties)
  const wrap = el(folded ? 'details' : 'div', 'forms-field')
  const label = el(folded ? 'summary' : 'div', 'forms-label', labelFor(key, schema))
  if (
    schema.type === 'object' ||
    schema.properties ||
    (schema.type === 'array' && [undefined, 'object'].includes(schema.items?.type))
  )
    wrap.classList.add('forms-wide')
  if (required) label.append(el('span', 'forms-required', ' 必填'))
  wrap.append(label)
  if (schema.description) wrap.append(el('div', 'forms-hint', schema.description))
  let entry
  function init() {
    if (entry) return
    entry = control(schema, value, key, root, ctx, depth)
    wrap.append(entry.node)
    const input = wrap.querySelector('input,select,textarea')
    if (input && !input.hasAttribute('aria-label')) input.setAttribute('aria-label', labelFor(key, schema))
  }
  if (folded)
    wrap.addEventListener('toggle', () => {
      if (wrap.open) init()
    })
  else init()
  return {
    node: wrap,
    read: (skipRequired = false) => {
      const v = entry?.read()
      if (required && !skipRequired && v === undefined) throw new Error(`请填写 ${labelFor(key, schema)}`)
      return v
    },
  }
}
function pretty(v) {
  if (v === null) return '—'
  if (typeof v === 'boolean') return v ? '是' : '否'
  if (typeof v === 'number') return Number.isInteger(v) ? String(v) : String(Number(v.toPrecision(7)))
  return String(Object.hasOwn(enums, v) ? enums[v] : v)
}
function operatorResult(tool, path, key) {
  if (['operator', 'wearer', 'owner', 'carrier', 'fighter'].includes(key)) return true
  if (key !== 'name') return false
  return (tool === 'lookup_ban_pool' && /(?:^|\.)(retained|excluded|special_acquisition|catalog)$/.test(path)) ||
    (tool === 'compare_damage_windows' && path === 'comparison')
}
function appendResultValue(node, value, withAvatar, avatarOptions) {
  if (withAvatar && typeof value === 'string') {
    node.classList.add('forms-person')
    node.append(avatar(value, 26, avatarOptions))
  }
  node.append(document.createTextNode(value === undefined ? '—' : pretty(value)))
}
function resultView(value, depth = 0, tool = '', path = '') {
  if (depth > 5) return el('pre', 'forms-result-json', JSON.stringify(value, null, 2))
  if (Array.isArray(value)) {
    if (!value.length) return el('p', 'forms-empty', '无')
    if (value.every((v) => !isObject(v) && !Array.isArray(v)))
      return el('p', 'forms-values', value.map(pretty).join('、'))
    if (value.length <= 100 && value.every(isObject)) {
      const cols = [...new Set(value.flatMap(Object.keys))]
        .filter((k) => value.every((v) => v[k] === undefined || v[k] === null || typeof v[k] !== 'object'))
        .slice(0, 12)
      if (cols.length) {
        const box = el('div', 'forms-table-wrap')
        box.tabIndex = 0
        box.setAttribute('role', 'region')
        box.setAttribute('aria-label', '结果表格，可横向滚动查看')
        const table = el('table', 'forms-table')
        const tr = el('tr')
        for (const k of cols) {
          const heading = el('th', null, labelFor(k))
          heading.scope = 'col'
          tr.append(heading)
        }
        table.append(tr)
        for (const v of value) {
          const row = el('tr')
          for (const k of cols) {
            const cell = el('td', typeof v[k] === 'number' ? 'forms-number' : null)
            appendResultValue(cell, v[k], operatorResult(tool, path, k))
            row.append(cell)
          }
          table.append(row)
        }
        box.append(table)
        const result = el('div')
        result.append(box)
        if (value.some((v) => Object.keys(v).some((k) => !cols.includes(k)))) {
          const d = el('details')
          d.append(
            el('summary', null, '查看完整数据'),
            el('pre', 'forms-result-json', JSON.stringify(value, null, 2)),
          )
          result.append(d)
        }
        return result
      }
    }
    const div = el('div', 'forms-results')
    for (const [i, v] of value.entries()) {
      const d = el('details')
      if (i === 0) d.open = true
      d.append(el('summary', null, `第 ${i + 1} 项`), resultView(v, depth + 1, tool, path))
      div.append(d)
    }
    return div
  }
  if (isObject(value)) {
    const div = el('div', 'forms-results')
    for (const [k, v] of Object.entries(value)) {
      const row = el('div', 'forms-result-item')
      if (v !== null && typeof v === 'object') {
        const details = el('details')
        if (
          depth === 0 &&
          [
            'events',
            'probabilities',
            'support',
            'result',
            'results',
            'roster',
            'stats',
            'catalog',
            'comparison',
            'base',
            'threshold',
            'bosses',
            'plan',
          ].includes(k)
        )
          details.open = true
        details.append(el('summary', null, labelFor(k)), resultView(v, depth + 1, tool, path ? path + '.' + k : k))
        row.append(details)
      } else {
        const result = el('strong')
        const cnId = tool === 'lookup_cn_operator' && path === '' && k === 'name' &&
          typeof (value.id || value.char_id) === 'string' ? (value.id || value.char_id) : null
        appendResultValue(result, v, Boolean(cnId) || operatorResult(tool, path, k),
          cnId ? { charId: cnId, pool: false } : undefined)
        row.append(el('span', 'forms-result-key', labelFor(k)), result)
      }
      div.append(row)
    }
    return div
  }
  return el('p', null, pretty(value))
}
export function mountForms(root, ctx, toolName, initialArgs) {
  ctx = { ...ctx, _toolName: toolName }
  const tool = ctx.tools.find((x) => x.name === toolName)
  if (!tool) {
    root.replaceChildren(el('p', null, '没有找到这个计算工具。'))
    return
  }
  const info = toolInfo[toolName] || [toolName, '其他', tool.description || '']
  const schema = tool.parameters || { type: 'object', properties: {} }
  const sample = examples[toolName] || samples[toolName]
  if (toolName === 'calculate_python') schema.properties.code.title = 'Python 代码'
  if (toolName === 'lookup_ban_pool') schema.properties.code.title = '单独反查代号'
  if (toolName === 'search_local') schema.properties.query.title = '资料关键词'
  const state = initialArgs === undefined ? sample || {} : initialArgs
  const fragment = el('div', 'forms-root')
  const header = el('section', 'panel forms-heading')
  header.append(
    el('div', 'forms-kicker', info[1] + ' / 计算工具'),
    el('p', 'forms-intro', info[2] || tool.description || ''),
  )
  if (tool.available === false)
    header.append(el('p', 'forms-unavailable', tool.reason || '当前环境暂不支持这个工具。'))
  fragment.append(header)
  const form = el('form', 'panel forms-form')
  form.noValidate = true
  form.append(el('h3', 'forms-section-title', '填写计算条件'))
  const fields = el('div', 'forms-fields')
  const entries = {}
  const more = el('details', 'forms-advanced')
  const secondary = el('div', 'forms-fields')
  const optional = Object.keys(schema.properties || {}).length > 7
  const toolbar = el('div', 'forms-toolbar')
  function addPreset(text, fn) {
    const b = el('button', 'btn secondary', text)
    b.type = 'button'
    b.onclick = fn
    toolbar.append(b)
  }
  if (toolName === 'lookup_ban_pool') {
    addPreset('查留池名单', () => mountForms(root, ctx, toolName, { tier: 4 }))
    addPreset('算组合概率', () =>
      mountForms(root, ctx, toolName, {
        query: {
          events: {
            全员留池: {
              count: { operators: { names: ['空弦', '华法琳', '佩佩', '霍尔海雅', '阿米娅'] } },
              exactly: 5,
            },
          },
        },
      }),
    )
    addPreset('查叠层位', () => mountForms(root, ctx, toolName, { query: { catalog: { stacking: true } } }))
    addPreset('按读音查代号', () => mountForms(root, ctx, toolName, { pinyin: 'mingyue' }))
  }
  if (ctx.ban && schema.properties?.banned_covenants) {
    addPreset('带入本局 ' + ctx.ban, async () => {
      try {
        const m = await ctx.decodeBan(ctx.ban)
        const bans = [...m.core, ...m.addon]
        const args = advanced.open ? JSON.parse(editor.value) : readForm()
        delete args.ban_code
        if (toolName === 'lookup_ban_pool') {
          if (args.query) {
            args.query.known_banned = bans
            delete args.query.known_active
          } else {
            delete args.code
            delete args.pinyin
            delete args.position
            args.banned_covenants = bans
          }
        } else {
          args.banned_covenants = bans
          delete args.not_banned_covenants
        }
        mountForms(root, ctx, toolName, args)
      } catch (e) {
        content.textContent = e.message
        result.scrollIntoView({ block: 'nearest' })
      }
    })
  }
  if (toolbar.childElementCount) form.append(toolbar)
  for (const [key, spec] of Object.entries(schema.properties || {})) {
    const item = field(key, spec, state?.[key], schema, ctx, 0, (schema.required || []).includes(key))
    entries[key] = item.read
    const important = (schema.required || []).includes(key) || state?.[key] !== undefined
    if (optional && !important) secondary.append(item.node)
    else fields.append(item.node)
  }
  if (!Object.keys(entries).length) fields.append(el('p', 'forms-hint', '这个工具无需填写参数。'))
  form.append(fields)
  if (secondary.childElementCount) {
    if (!fields.childElementCount) more.open = true
    more.append(el('summary', null, '更多条件（' + secondary.childElementCount + ' 项）'), secondary)
    form.append(more)
  }

  const advanced = el('details', 'forms-advanced')
  advanced.append(el('summary', null, '高级输入 · 编辑全部参数'))
  const explanation = el('p', 'forms-hint', '展开时可以直接编辑 JSON。提交时优先使用这里的内容。')
  const editor = el('textarea', 'forms-json')
  editor.spellcheck = false
  editor.setAttribute('aria-label', '高级参数 JSON')
  const readForm = () => {
    const o = {}
    for (const [k, f] of Object.entries(entries)) {
      const v = f()
      if (v !== undefined) o[k] = v
    }
    return o
  }
  advanced.addEventListener('toggle', () => {
    if (advanced.open) {
      try {
        editor.value = JSON.stringify(readForm(), null, 2)
      } catch {
        editor.value = JSON.stringify(state || {}, null, 2)
      }
    }
  })
  advanced.append(explanation, editor)
  form.append(advanced)
  const buttons = el('div', 'forms-actions')
  const submit = el('button', 'btn', '开始计算')
  submit.type = 'submit'
  const cancel = el('button', 'btn secondary', '停止计算')
  cancel.type = 'button'
  cancel.disabled = true
  buttons.append(submit, cancel)
  if (sample) {
    const fill = el('button', 'btn secondary', '恢复示例')
    fill.type = 'button'
    fill.onclick = () => mountForms(root, ctx, toolName, structuredClone(sample))
    buttons.append(fill)
  }
  form.append(buttons)
  if (tool.available === false) {
    submit.disabled = true
    submit.title = tool.reason || '当前环境暂不支持'
  }
  fragment.append(form)
  const result = el('section', 'panel forms-result')
  result.setAttribute('aria-live', 'polite')
  const resultTitle = el('h3', 'forms-section-title', '计算结果')
  const content = el('div', 'forms-result-content')
  content.append(el('p', 'forms-empty', '填写条件后开始计算。'))
  result.append(resultTitle, content)
  fragment.append(result)
  root.replaceChildren(fragment)
  let active = false,
    serial = 0
  const showResult = () => {
    if (result.getBoundingClientRect().top > innerHeight - 140) result.scrollIntoView({ block: 'start' })
  }
  cancel.onclick = () => {
    serial++
    ctx.cancel()
    active = false
    submit.disabled = false
    cancel.disabled = true
    content.replaceChildren(el('p', null, '已停止等待本次结果。'))
  }
  form.onsubmit = async (e) => {
    e.preventDefault()
    if (active || !tool.available) return
    const job = ++serial
    let args
    try {
      args = advanced.open ? JSON.parse(editor.value || '{}') : readForm()
      if (!isObject(args)) throw new Error('参数必须是一个对象')
      for (const key of schema.required || [])
        if (args[key] === undefined) throw new Error(`请填写 ${labelFor(key, schema.properties?.[key])}`)
    } catch (error) {
      content.replaceChildren(el('p', 'forms-error', error.message || '请检查输入'))
      showResult()
      return
    }
    active = true
    submit.disabled = true
    cancel.disabled = false
    content.replaceChildren(el('p', 'forms-working', '正在准备计算…'))
    showResult()
    try {
      const output = await ctx.run(toolName, args, (status) => {
        if (active && job === serial)
          content.replaceChildren(el('p', 'forms-working', String(status || '正在计算…')))
      })
      if (!active || job !== serial) return
      content.replaceChildren(highlights(toolName, output), resultView(output, 0, toolName))
      const details = el('details', 'forms-raw')
      details.append(
        el('summary', null, '查看完整结果'),
        el('pre', 'forms-result-json', JSON.stringify(output, null, 2)),
      )
      content.append(details)
    } catch (error) {
      if (active && job === serial)
        content.replaceChildren(el('p', 'forms-error', error?.message || String(error)))
    } finally {
      if (active && job === serial) {
        active = false
        submit.disabled = tool.available === false
        cancel.disabled = true
      }
    }
  }
}
