import { avatar } from './avatars.js'

const DATA = 'data/pool-regulation-i-1.0.1.json'
const REFERENCE = 'data/reference-regulation-i-1.0.1.json'
const KEY = 'stronghold-web-roster-v1'
const PROF = {
  PIONEER: '先锋',
  WARRIOR: '近卫',
  TANK: '重装',
  SNIPER: '狙击',
  CASTER: '术师',
  MEDIC: '医疗',
  SUPPORT: '辅助',
  SPECIAL: '特种',
}
let loaded
function el(tag, attrs = {}, ...children) {
  const n = document.createElement(tag)
  for (const [k, v] of Object.entries(attrs)) {
    if (k === 'class') n.className = v
    else if (k === 'on') for (const [event, fn] of Object.entries(v)) n.addEventListener(event, fn)
    else if (k === 'text') n.textContent = v
    else if (k === 'value') n.value = v
    else if (k === 'checked') n.checked = v
    else if (v !== false && v != null) n.setAttribute(k, v === true ? '' : String(v))
  }
  for (const c of children.flat())
    if (c != null) n.append(c instanceof Node ? c : document.createTextNode(String(c)))
  return n
}
function button(text, fn, secondary = true) {
  return el('button', { type: 'button', class: 'btn' + (secondary ? ' secondary' : ''), on: { click: fn } }, text)
}
function title(text) {
  return el('h2', { class: 'panel-title' }, text)
}
function operatorTitle(name, suffix = '') {
  return el('div', { class: 'roster-detail-title' }, avatar(name, 48), title(name + suffix))
}
function operatorButton(name, action, text = name, label = name) {
  return el('button', { type: 'button', class: 'btn secondary roster-operator-button', 'aria-label': label, on: { click: action } },
    avatar(name, 28), el('span', {}, text))
}
function field(label, node) {
  return el('label', { class: 'roster-field' }, el('span', {}, label), node)
}
function box(...children) {
  return el('section', { class: 'panel roster-panel' }, ...children)
}
function note(text) {
  return el('p', { class: 'roster-note' }, text)
}
function select(options, value = '') {
  let s = el('select')
  for (const [v, label] of options) s.append(el('option', { value: v }, label))
  s.value = value
  return s
}
function readState() {
  try {
    const data = JSON.parse(localStorage.getItem(KEY) || '{}')
    return {
      favorites: Array.isArray(data.favorites) ? data.favorites : [],
      aliases: typeof data.aliases === 'object' && data.aliases ? data.aliases : {},
      teams: Array.isArray(data.teams) ? data.teams : [],
    }
  } catch {
    return { favorites: [], aliases: {}, teams: [] }
  }
}
function save(s) {
  try {
    localStorage.setItem(KEY, JSON.stringify(s))
    return true
  } catch {
    return false
  }
}
async function data() {
  return (loaded ||= Promise.all([
    fetch(DATA).then((r) => {
      if (!r.ok) throw Error('资料未加载')
      return r.json()
    }),
    fetch(REFERENCE).then((r) => {
      if (!r.ok) throw Error('资料未加载')
      return r.json()
    }),
  ]))
}
function match(s, q) {
  return String(s || '')
    .toLowerCase()
    .includes(q.trim().toLowerCase())
}
function reveal(node) {
  if (matchMedia('(max-width: 700px)').matches) {
    node.scrollIntoView({
      behavior: matchMedia('(prefers-reduced-motion: reduce)').matches ? 'auto' : 'smooth',
      block: 'start',
    })
  }
}
function copy(text) {
  if (navigator.clipboard?.writeText) return navigator.clipboard.writeText(text)
  return Promise.reject(Error('浏览器未允许复制'))
}
function row(label, value) {
  return el('div', { class: 'roster-row' }, el('span', {}, label), el('strong', {}, value))
}

export async function mountRoster(root, ctx, section, initialArgs = {}) {
  root.replaceChildren(box(title('正在读取资料'), note('请稍候')))
  let pool, reference
  try {
    ;[pool, reference] = await data()
  } catch (e) {
    root.replaceChildren(box(title('资料读取失败'), note('请刷新页面重试。' + e.message)))
    return
  }
  if (section === 'operators') operators(root, ctx, pool, reference, initialArgs)
  else if (section === 'equipment') equipment(root, ctx, pool, initialArgs)
  else if (section === 'bonds') bonds(root, ctx, pool, initialArgs)
  else if (section === 'teams') teams(root, ctx, pool)
}

function operators(root, ctx, pool, reference, initial) {
  const state = readState(),
    list = pool.operators || []
  const aliases = ctx.aliases && typeof ctx.aliases === 'object' ? ctx.aliases : {}
  const aliasesByName = new Map()
  for (const [alias, name] of Object.entries(aliases)) {
    if (typeof name !== 'string') continue
    if (!aliasesByName.has(name)) aliasesByName.set(name, [])
    aliasesByName.get(name).push(alias)
  }
  const initialName = aliases[initial.name] || initial.name || ''
  let q = initial.name || '',
    tier = '',
    bond = '',
    profession = '',
    onlyFavorite = false,
    selected = initialName
  const query = el('input', {
    type: 'search',
    placeholder: '搜索干员名、转职或自定义别名',
    value: q,
    'aria-label': '搜索干员',
  })
  const tierSelect = select([['', '全部阶级'], ...[1, 2, 3, 4, 5, 6].map((n) => [String(n), n + ' 阶'])]),
    bondSelect = select([['', '全部盟约'], ...pool.bonds.map((b) => [b[0], b[0]])]),
    professionSelect = select([['', '全部职业'], ...Object.entries(PROF)])
  const fav = el('input', { type: 'checkbox', checked: false }),
    results = el('div', { class: 'roster-cards', tabindex: '0', role: 'region', 'aria-label': '干员列表，可滚动查看更多' }),
    details = el('div', { class: 'roster-detail' })
  const count = el('span', { class: 'roster-count', 'aria-live': 'polite' })
  function detail(name) {
    selected = name
    const o = list.find((x) => x.name === name)
    if (!o) return
    const r = reference.roster?.find((x) => x.names?.includes(name)) || {}
    const starred = state.favorites.includes(name),
      alias = el('input', { placeholder: '给这位干员起个本地别名', value: state.aliases[name] || '' })
    const status = el('span', { class: 'roster-status', 'aria-live': 'polite' })
    const bar = el(
      'div',
      { class: 'roster-actions' },
      button(starred ? '★ 已收藏' : '☆ 收藏', () => {
        const i = state.favorites.indexOf(name)
        if (i < 0) state.favorites.push(name)
        else state.favorites.splice(i, 1)
        save(state)
        detail(name)
        draw()
        ;(details.querySelector('.roster-actions button') || query).focus({ preventScroll: true })
      }),
      button('保存别名', () => {
        const v = alias.value.trim()
        if (v) state.aliases[name] = v.slice(0, 40)
        else delete state.aliases[name]
        status.textContent = save(state) ? '已保存在浏览器' : '保存失败，请检查浏览器设置'
        draw()
      }),
    )
    details.replaceChildren(
      operatorTitle(o.name, ' · ' + o.tier + ' 阶'),
      el(
        'div',
        { class: 'roster-info' },
        row('职业', PROF[o.profession] || o.profession),
        row('转职', o.branch || '暂无资料'),
        row('盟约', (o.covenants || []).join('、') || '无'),
        row('普攻对空', o.basic_anti_air ? '可以' : '不可以'),
        row('特质类型', r.trait_category || '未收录'),
        row('来源', '规程序列Ⅰ 1.0.1'),
      ),
      bar,
      field('别名', alias),
      status,
      note('这里的对空标记指普攻，技能与特殊效果请另行核对。'),
    )
    if (ctx.localTools?.includes('lookup_cn_operator')) {
      details.append(button('查看完整档案', () => ctx.go('tool/lookup_cn_operator', { name })))
    } else details.append(note('当前为公开资料。连接本机服务后可查询技能、天赋和模组。'))
  }
  function draw() {
    const filtered = list.filter((o) => {
      const hay = [
        o.name,
        o.branch,
        PROF[o.profession],
        ...(o.covenants || []),
        state.aliases[o.name],
        ...(aliasesByName.get(o.name) || []),
      ].join(' ')
      return (
        match(hay, q) &&
        (!tier || String(o.tier) === tier) &&
        (!bond || o.covenants?.includes(bond)) &&
        (!profession || o.profession === profession) &&
        (!onlyFavorite || state.favorites.includes(o.name))
      )
    })
    if (selected && !filtered.some((o) => o.name === selected)) {
      selected = ''
      details.replaceChildren(title('干员详情'), note('请从当前列表选择一名干员查看。'))
    }
    count.textContent = filtered.length + ' 名干员' + (filtered.length > 12 ? ' · 滚动查看' : '')
    results.replaceChildren(
      ...filtered.map((o) =>
        el(
          'button',
          {
            type: 'button',
            class: 'roster-card roster-card-operator' + (o.name === selected ? ' is-selected' : ''),
            'aria-pressed': String(o.name === selected),
            on: {
              click: () => {
                detail(o.name)
                draw()
                results.querySelector('.is-selected')?.focus({ preventScroll: true })
                reveal(details)
              },
            },
          },
          avatar(o.name, 36),
          el('span', { class: 'roster-card-content' },
            el('span', { class: 'roster-card-name' }, o.name, state.favorites.includes(o.name) ? ' ★' : ''),
            el('span', { class: 'roster-card-meta' }, o.tier + ' 阶 · ' + (PROF[o.profession] || o.profession)),
            el('span', { class: 'roster-card-bonds' }, (o.covenants || []).join(' / '))),
        ),
      ),
    )
    if (!filtered.length) results.append(note('没有找到符合条件的干员。'))
  }
  query.addEventListener('input', () => {
    q = query.value
    draw()
  })
  tierSelect.onchange = () => {
    tier = tierSelect.value
    draw()
  }
  bondSelect.onchange = () => {
    bond = bondSelect.value
    draw()
  }
  professionSelect.onchange = () => {
    profession = professionSelect.value
    draw()
  }
  fav.onchange = () => {
    onlyFavorite = fav.checked
    draw()
  }
  root.replaceChildren(
    box(
      title('浏览干员'),
      note('按阶级、职业和盟约查找干员。收藏与别名只保存在当前浏览器。'),
      el(
        'div',
        { class: 'roster-filters' },
        field('搜索', query),
        field('阶级', tierSelect),
        field('盟约', bondSelect),
        field('职业', professionSelect),
        el('label', { class: 'roster-check' }, fav, '只看收藏'),
      ),
      el('div', { class: 'roster-heading' }, count, button('本地头像', () => ctx.guide())),
      results,
    ),
    box(details),
  )
  draw()
  if (selected) detail(selected)
  else details.replaceChildren(title('干员详情'), note('选择一名干员查看。'))
}

function equipment(root, ctx, pool, initial) {
  let selected = initial.name || ''
  const count = el('span', { class: 'roster-count', 'aria-live': 'polite' })
  const entries = Object.entries(pool.ultimate_shop?.equipment || {}),
    cards = el('div', { class: 'roster-cards', tabindex: '0', role: 'region', 'aria-label': '装备列表，可滚动查看更多' }),
    detail = el('div'),
    input = el('input', {
      type: 'search',
      placeholder: '搜索装备',
      value: initial.name || '',
      'aria-label': '搜索装备',
    })
  function show(name) {
    const d = pool.ultimate_shop.equipment[name]
    if (!d) return
    selected = name
    detail.replaceChildren(
      title(name),
      el(
        'div',
        { class: 'roster-info' },
        row('出现阶级', d.tier + ' 阶'),
        row('池中数量', String(d.copies ?? '未知')),
        row('可合成', d.mergeable ? '是' : '否'),
      ),
      note('数量基于规程序列Ⅰ终极模拟。装备数值与合成条件请使用装备计算工具。'),
      button('查询装备效果', () => ctx.go('tool/evaluate_equipment', { acquired: [{ name }] }), false),
    )
  }
  function draw() {
    let filtered = entries.filter(([name]) => match(name, input.value))
    if (selected && !filtered.some(([name]) => name === selected)) {
      selected = ''
      detail.replaceChildren(title('装备详情'), note('请从当前列表选择一件装备查看。'))
    }
    count.textContent = filtered.length + ' 件装备' + (filtered.length > 12 ? ' · 滚动查看' : '')
    cards.replaceChildren(
      ...filtered.map(([name, d]) =>
        el(
          'button',
          {
            type: 'button',
            class: 'roster-card' + (name === selected ? ' is-selected' : ''),
            'aria-pressed': String(name === selected),
            on: {
              click: () => {
                show(name)
                draw()
                cards.querySelector('.is-selected')?.focus({ preventScroll: true })
                reveal(detail)
              },
            },
          },
          el('span', { class: 'roster-card-name' }, name),
          el('span', { class: 'roster-card-meta' }, d.tier + ' 阶装备'),
        ),
      ),
    )
    if (!filtered.length) cards.append(note('没有找到符合条件的装备。'))
  }
  input.oninput = draw
  root.replaceChildren(
    box(title('浏览装备'), note('查看终极模拟中的装备池。'), field('搜索', input), el('div', { class: 'roster-heading' }, count), cards),
    box(detail),
  )
  draw()
  if (entries.some(([name]) => name === initial.name)) show(initial.name)
  else detail.replaceChildren(title('装备详情'), note('选择一件装备查看。'))
}

function bonds(root, ctx, pool, initial) {
  let selected = initial.name || ''
  const count = el('span', { class: 'roster-count', 'aria-live': 'polite' })
  const input = el('input', {
      type: 'search',
      placeholder: '搜索盟约',
      value: initial.name || '',
      'aria-label': '搜索盟约',
    }),
    grid = el('div', { class: 'roster-cards', tabindex: '0', role: 'region', 'aria-label': '盟约列表，可滚动查看更多' }),
    detail = el('div')
  function show(b) {
    const [name, core, weight] = b
    selected = name
    const operators = pool.operators.filter((o) => o.covenants?.includes(name))
    detail.replaceChildren(
      title(name),
      el(
        'div',
        { class: 'roster-info' },
        row('类型', core ? '核心盟约' : '附加盟约'),
        row('抽取权重', weight ? String(weight) : '不参与常规抽取'),
        row('关联干员', operators.length + ' 名'),
      ),
      el(
        'p',
        { class: 'roster-operator-links', tabindex: '0', role: 'region', 'aria-label': '关联干员，可滚动查看更多' },
        ...operators.map((o) => operatorButton(o.name, () => ctx.go('operators', { name: o.name }))),
      ),
      button('计算盟约效果', () => ctx.go('tool/evaluate_covenant', { covenant: name }), false),
    )
  }
  function draw() {
    let filtered = pool.bonds.filter((b) => match(b[0], input.value))
    if (selected && !filtered.some((b) => b[0] === selected)) {
      selected = ''
      detail.replaceChildren(title('盟约详情'), note('请从当前列表选择盟约查看。'))
    }
    count.textContent = filtered.length + ' 个盟约' + (filtered.length > 12 ? ' · 滚动查看' : '')
    grid.replaceChildren(
      ...filtered.map((b) =>
        el(
          'button',
          {
            type: 'button',
            class: 'roster-card' + (b[0] === selected ? ' is-selected' : ''),
            'aria-pressed': String(b[0] === selected),
            on: {
              click: () => {
                show(b)
                draw()
                grid.querySelector('.is-selected')?.focus({ preventScroll: true })
                reveal(detail)
              },
            },
          },
          el('span', { class: 'roster-card-name' }, b[0]),
          el('span', { class: 'roster-card-meta' }, b[1] ? '核心盟约' : '附加盟约'),
        ),
      ),
    )
    if (!filtered.length) grid.append(note('没有找到符合条件的盟约。'))
  }
  input.oninput = draw
  root.replaceChildren(box(title('浏览盟约'), field('搜索', input), el('div', { class: 'roster-heading' }, count), grid), box(detail))
  draw()
  const b = pool.bonds.find((x) => x[0] === initial.name)
  if (b) show(b)
  else detail.replaceChildren(title('盟约详情'), note('选择盟约查看对应干员和计算入口。'))
}

function teams(root, ctx, pool) {
  const s = readState(),
    names = new Set(pool.operators.map((o) => o.name)),
    operatorsByName = new Map(pool.operators.map((o) => [o.name, o]))
  let chosen = s.teams[0]?.name || '',
    pending = []
  const input = el('input', { type: 'text', maxlength: '40', placeholder: '队伍名称' }),
    search = el('input', { type: 'search', placeholder: '输入干员名' })
  const dataList = el(
    'datalist',
    { id: 'roster-operator-list' },
    ...pool.operators.map((o) => el('option', { value: o.name })),
  )
  search.setAttribute('list', 'roster-operator-list')
  const selected = el('div', { class: 'roster-selected' }),
    output = el('p', { class: 'roster-status', 'aria-live': 'polite' }),
    teamList = el('div', { class: 'roster-team-list' })
  const mode = el('span', { class: 'roster-count', 'aria-live': 'polite' }),
    summary = el('div', { class: 'roster-team-summary' })
  function draw() {
    input.value = chosen
    mode.textContent = pending.length + ' 名'
    selected.replaceChildren(
      ...pending.map((name, i) =>
        operatorButton(name, () => {
          pending.splice(i, 1)
          draw()
          search.focus()
        }, name + ' ×', '移除' + name),
      ),
    )
    if (!pending.length) selected.append(note('还没有添加干员。'))
    const professions = new Map(), covenants = new Map()
    for (const name of pending) {
      const o = operatorsByName.get(name)
      if (!o) continue
      const profession = PROF[o.profession] || o.profession
      professions.set(profession, (professions.get(profession) || 0) + 1)
      for (const covenant of o.covenants || []) covenants.set(covenant, (covenants.get(covenant) || 0) + 1)
    }
    function counts(label, values) {
      const items = [...values].map(([name, n]) => el('span', {}, name + ' ' + n + ' 人'))
      return el('div', {}, el('strong', {}, label), el('div', { class: 'team-counts' }, ...(items.length ? items : ['无'])))
    }
    summary.replaceChildren()
    if (professions.size) summary.append(
      counts('职业', professions),
      counts('成员盟约', covenants),
      el('small', {}, '此处统计人数，盟约层数请按实际条件计算。'),
    )
    teamList.replaceChildren(
      ...s.teams.map((t, index) =>
        el(
          'div',
          { class: 'roster-team-entry' },
          button(t.name + ' · ' + t.operators.length + ' 人', () => {
            chosen = t.name
            pending = [...t.operators]
            draw()
            teamList.querySelectorAll('.roster-team-entry')[index]?.querySelector('button')?.focus({ preventScroll: true })
          }),
          button('删除', () => {
            s.teams = s.teams.filter((x) => x.name !== t.name)
            save(s)
            if (chosen === t.name) {
              chosen = ''
              pending = []
            }
            draw()
            const next = teamList.querySelectorAll('.roster-team-entry')[Math.min(index, s.teams.length - 1)]
            ;(next?.querySelector('button') || actions.children[1]).focus({ preventScroll: true })
          }),
        ),
      ),
    )
    if (!s.teams.length) teamList.append(note('还没有保存队伍。'))
  }
  function decodeTeam(value) {
    let parsed = JSON.parse(value)
    if (
      !parsed ||
      typeof parsed.name !== 'string' ||
      !Array.isArray(parsed.operators) ||
      parsed.operators.length > 30 ||
      !parsed.operators.every((n) => typeof n === 'string' && names.has(n))
    )
      throw Error('队伍内容不符合当前资料')
    return { name: parsed.name.slice(0, 40), operators: [...new Set(parsed.operators)] }
  }
  const imported = new URLSearchParams(location.search).get('team')
  if (imported) {
    try {
      const t = decodeTeam(imported)
      chosen = t.name
      pending = t.operators
      output.textContent = '已读取分享的队伍，保存后会留在本机。'
    } catch {
      output.textContent = '分享的队伍无法读取。'
    }
  } else if (s.teams[0]) pending = [...s.teams[0].operators]
  input.addEventListener('input', () => {
    chosen = input.value
  })
  const add = () => {
    const n = search.value.trim()
    if (!names.has(n)) {
      output.textContent = '请从干员列表中选择姓名。'
      return
    }
    if (!pending.includes(n)) pending.push(n)
    search.value = ''
    output.textContent = ''
    draw()
  }
  search.addEventListener('keydown', (e) => {
    if (e.key === 'Enter') {
      e.preventDefault()
      add()
    }
  })
  const actions = el(
    'div',
    { class: 'roster-actions' },
    button(
      '保存队伍',
      () => {
        const n = input.value.trim()
        if (!n) {
          output.textContent = '请先填写队伍名称。'
          return
        }
        if (!pending.length) {
          output.textContent = '请先添加干员。'
          return
        }
        chosen = n
        const t = { name: n, operators: [...pending] }
        const idx = s.teams.findIndex((x) => x.name === n)
        if (idx < 0) s.teams.push(t)
        else s.teams[idx] = t
        output.textContent = save(s) ? '已保存到当前浏览器' : '保存失败，请检查浏览器设置'
        draw()
      },
      false,
    ),
    button('新建', () => {
      chosen = ''
      pending = []
      output.textContent = ''
      draw()
    }),
    button('复制分享链接', async () => {
      try {
        const t = decodeTeam(JSON.stringify({ name: input.value.trim() || '我的队伍', operators: pending }))
        if (!t.operators.length) throw Error('请先添加干员')
        const u = new URL(location.href)
        u.searchParams.set('team', JSON.stringify(t))
        u.hash = '#teams'
        await copy(u.toString())
        output.textContent = '链接已复制，队伍内容会包含在链接里。'
      } catch (e) {
        output.textContent = e.message
      }
    }),
  )
  root.replaceChildren(
    box(
      title('我的队伍'),
      note('队伍只保存在当前浏览器。分享链接会包含队伍名称和干员名单。'),
      field('队伍名称', input),
      el('div', { class: 'roster-add' }, field('添加干员', search), button('添加', add)),
      dataList,
      el('div', { class: 'roster-heading' }, el('strong', {}, '已选干员'), mode),
      selected,
      summary,
      actions,
      output,
    ),
    box(title('已保存的队伍'), teamList),
  )
  draw()
}
