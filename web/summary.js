import { avatar } from './avatars.js'

// Only present values actually reported by a calculator. Detailed data stays accessible.
function make(tag, text) {
  const el = document.createElement(tag)
  el.textContent = text
  return el
}
const number = (n) => (typeof n === 'number' ? n.toLocaleString('zh-CN', { maximumSignificantDigits: 7 }) : n)
const percent = (v) => (Number.isFinite(v) ? number(v * 100) + '%' : null)
export function highlights(name, v) {
  const panel = make('section', '')
  panel.className = 'forms-summary'
  function add(title, text, description, person) {
    if (text === undefined || text === null || text === '') return
    const card = make('div', '')
    const heading = make('span', '')
    if (person) {
      heading.className = 'forms-person'
      heading.append(avatar(person, 28))
    }
    heading.append(document.createTextNode(title))
    card.append(heading, make('strong', number(text)))
    if (description) card.append(make('small', description))
    panel.append(card)
  }
  function addPeople(title, total, people) {
    const card = make('div', '')
    card.append(make('span', title), make('strong', total))
    const list = make('ul', '')
    list.className = 'forms-summary-people'
    for (const person of people) {
      if (typeof person?.name !== 'string') continue
      const item = make('li', '')
      item.className = 'forms-person'
      item.append(avatar(person.name, 24), document.createTextNode(person.name))
      list.append(item)
    }
    card.append(list)
    panel.append(card)
  }
  if (name === 'lookup_ban_pool') {
    for (const [label, event] of Object.entries(v.events || {})) {
      add(
        label,
        percent(event.probability),
        [event.description, event.mass_numerator + ' / ' + event.mass_denominator].filter(Boolean).join(' · '),
      )
    }
    const list = v.roster?.retained
    if (Array.isArray(list))
      addPeople(
        (v.roster.tier ? v.roster.tier + ' 阶' : '') + '留池',
        list.length + ' / ' + v.roster.base_count + ' 人', list,
      )
    if (Array.isArray(v.catalog)) addPeople('符合筛选条件', v.catalog.length + ' 人', v.catalog)
  } else if (name === 'calculate_damage_packet') {
    add('本次结算', v.amount)
    add('减伤前', v.raw)
    add('减免结算后', v.after_mitigation)
  } else if (name === 'calculate_draw_probability') {
    add('至少命中 ' + v.at_least + ' 张', percent(v.probability))
    add('平均命中', number(v.expected_hits) + ' 张')
  } else if (name === 'calculate_shop_odds') {
    add('下一排命中概率', percent(v.next_row))
    add('商店命中概率', percent(v.rows_only))
    add('合计命中概率', percent(v.combined))
  } else if (name === 'calculate_attack_interval') {
    add('攻击间隔（秒）', v.cooldown_seconds)
    add('每秒攻击次数', v.continuous_attack_rate)
  } else if (name === 'compare_round15_clementia_bosses') {
    for (const row of v.bosses || [])
      if (row.plan_a?.mean_dps != null && row.plan_b?.mean_dps != null)
        add(
          row.boss.name + ' · 平均 DPS',
          number(row.plan_a.mean_dps) + ' / ' + number(row.plan_b.mean_dps),
          '方案 A / 方案 B',
        )
  } else if (name === 'compare_damage_windows') {
    for (const row of v.comparison || [])
      add(row.name + ' · 累计伤害', row.damage, '有效输出 ' + number(row.active_seconds) + ' 秒', row.name)
  } else if (name === 'compare_skill_timing') {
    for (const [op, item] of Object.entries(v.support || {}))
      add(op + ' · 技能覆盖率', percent(item.coverage_fraction), null, op)
  } else if (name === 'plan_equipment_picks') {
    if (v.feasible && v.plan?.take?.length) add('建议选取顺序', v.plan.take.join(' → '))
    if (v.feasible === false) add('选取结果', '当前条件不可行')
  } else if (name === 'search_local') {
    for (const item of v.matches || []) add([item.title, item.section].filter(Boolean).join(' · '), item.text)
    if (!v.matches?.length) add('搜索结果', '未找到相关资料')
  }
  return panel
}
