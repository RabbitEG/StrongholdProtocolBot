// 可直接计算的示例参数，来自公开测试和规程序列Ⅰ数据。
export const samples = {
  calculate_attack_interval: {
    base_interval_seconds: 1.0,
    attack_speed: 150,
  },
  calculate_buff_duration: {
    base_duration_seconds: 30,
  },
  compare_skill_timing: {
    ammo_duration_s: 40,
    rounds: 3,
  },
  simulate_clementia_s3: {
    base_attack: 1000,
    defense: 500,
    trials: 10,
  },
  evaluate_covenant: {
    covenant: '奥术',
    layers: 200,
    member_count: 3,
  },
  calculate_draw_probability: {
    population: 10,
    targets: 2,
    draws: 3,
  },
  plan_cash_items: {
    payout_only: true,
  },
  plan_coupon: {
    levels: [4, 5, 6],
    grade: '对比',
    targets: [['狙击镜'], ['可靠怀表']],
  },
  plan_hammer_rewards: {
    layers: 100,
  },
  plan_level_route: {
    level: 4,
    round_no: 6,
    budget: 10,
    upgrade_price: 7,
    deadline: 9,
    commitments: [
      {
        round_no: 9,
        spend: 4,
      },
    ],
  },
  plan_round_budget: {
    round_no: 6,
    deadline: 7,
    budget: 8,
    economy: '只结转',
  },
  plan_round_hunt: {
    round_no: 6,
    deadline: 7,
    budget: 6,
    row_chance: 0.15,
    buy_price: 3,
    steps: [
      {
        round_no: 6,
        reserve: 1,
      },
      {
        round_no: 7,
        income: 4,
        reserve: 1,
      },
    ],
  },
  plan_collection: {
    ban_code: 'AAPN',
    targets: ['塞雷娅', '铃兰', '华法琳'],
    economy: '利滚利',
    upgrades: [2, 4, 5, 6],
    fighters: [4, 0, 3],
    trials: 1000,
  },
  plan_gear_recovery: {
    wearers: [
      {
        name: '锏',
        equipped: ['炎国短刀'],
        want: ['可靠怀表'],
        hand: [],
        shown: true,
      },
      {
        name: '角峰',
        equipped: ['可靠怀表'],
        want: ['炎国短刀'],
        hand: [],
        shown: true,
      },
    ],
    hand_full: true,
    mimics: 1,
    occupied: 4,
    budget: 4,
  },
  plan_pair_promotion: {
    operator: '锏',
    board: ['金狙击镜', '可靠怀表'],
    shown: true,
    budget: 4,
  },
  plan_refresh_income: {
    start: 10,
    end: 15,
    plans: [
      {
        label: '方案',
        rolls: 5,
        aosta: 1,
        prior: 4,
      },
    ],
  },
  plan_sale: {
    owned: ['角峰', '耶拉', '初雪', '灵知', '极光', '野鬃', '砾', '褐果'],
    hand: ['温蒂', '铸铁', '灰喉'],
    offer: '锏',
    budget: 1,
    reserve: 5,
    targets: {
      谢拉格: 6,
      卡西米尔: 3,
    },
    elite: ['温蒂'],
  },
  evaluate_equipment: {
    acquired: [
      {
        name: '维式重锤',
      },
    ],
  },
  plan_equipment_picks: {
    wearers: [
      {
        name: '角峰',
        equipped: ['天马之盔'],
      },
      {
        name: '锏',
        want: ['天马之耀'],
      },
    ],
    offers: ['天马之枪', '天马之盔'],
  },
  compare_secondary_conversion: {},
  plan_lineup: {
    owned: ['慕斯'],
    slots: 1,
    targets: {
      维多利亚: 3,
    },
    ban_code: 'MATK',
  },
  plan_pair_lineups: {
    a: {
      owned: ['角峰', '锏', '耶拉', '灵知', '野鬃', '初雪'],
      slots: 1,
      targets: {
        谢拉格: 6,
        卡西米尔: 3,
      },
    },
    b: {
      owned: ['角峰', '锏', '耶拉', '灵知', '野鬃', '初雪'],
      slots: 2,
      targets: {
        谢拉格: 6,
        卡西米尔: 3,
      },
    },
    scarce: ['魔王'],
    ban_code: 'MATK',
  },
  plan_roster_coverage: {
    rosters: [
      ['角峰', '锏'],
      ['初雪', '灵知'],
    ],
    max_teams: 2,
  },
  plan_shop_budget: {
    level: 4,
    alternatives: ['初雪'],
    free_refreshes: 2,
    budget: 8,
    ban_code: 'MATK',
  },
  plan_shop_finish: {
    level: 1,
    routes: [['烈夏']],
    budget: 3,
    free_refreshes: 1,
    ban_code: 'ABCD',
  },
  plan_joint_shops: {
    a: {
      alternatives: ['初雪', '哈洛德'],
      budget: 4,
      level: 6,
    },
    b: {
      alternatives: ['初雪'],
      budget: 4,
      level: 6,
    },
    ban_code: 'MATK',
  },
  plan_shop_freeze: {
    operator: '初雪',
    level: 6,
    round_no: 8,
    economy: '利滚利',
    budget: 5,
    shown: 1,
    empty_slots: 3,
    need: 2,
    taken: {
      初雪: 1,
    },
    ban_code: 'MATK',
  },
  plan_reward_chain: {
    level: 4,
    buy: '余',
    pairs: ['佩佩', '黍', '棘刺'],
    budget: 10,
    upgrade_price: 6,
    targets: ['锏'],
    ban_code: 'MATK',
  },
  plan_reward_buys: {
    shop: ['锏', '真理', '魔王'],
    reward: ['锏', '逻各斯', '夕'],
    free_slots: 1,
    budget: 6,
    reserve: 1,
    held: ['真理', '真理'],
    targets: ['锏', '魔王'],
  },
  plan_beacon_gift: {
    carrier: '锏',
    elite: true,
    want: '乙',
    mates: [
      {
        board: ['角峰', '耶拉'],
      },
      {
        board: ['初雪', '野鬃'],
        hand: ['魔王'],
      },
    ],
  },
  lookup_round15_bosses: {},
  calculate_shop_odds: {
    operator: '初雪',
    level: 4,
    banned_covenants: [],
  },
  calculate_combat_attribute: {
    attribute: 'attack',
    base: 1000,
    direct_percent: [30, 40],
  },
  calculate_damage_packet: {
    damage_type: 'physical',
    attack: 1200,
    mitigation_stat: 500,
  },
  calculate_effect_stacking: {
    effect: 'fragile',
    rates_percent: [30, 40],
  },
  calculate_sp_readiness: {
    recovery_type: 'natural',
    required_sp: 40,
    current_sp: 0,
  },
  compare_damage_windows: {
    baseline: 40,
    combatants: [
      {
        name: '甲',
        windows: [
          {
            start_s: 0,
            end_s: 20,
            dps: 100,
            multiplier: 1,
          },
        ],
      },
      {
        name: '乙',
        windows: [
          {
            start_s: 0,
            end_s: 20,
            dps: 120,
            multiplier: 1,
          },
        ],
      },
    ],
  },
  calculate_swallow_sensitivity: {
    plan_a: {
      base_attack: 840,
      defense: 800,
      elite: false,
      aegir_layers: 300,
      agility_layers: 40,
      start_time_s: 31,
    },
    plan_b: {
      base_attack: 954,
      defense: 800,
      elite: true,
      aegir_layers: 300,
      agility_layers: 20,
      start_time_s: 17,
    },
    swallowed_attack_values: [4700, 4716],
    trials: 2,
  },
  plan_smith_upgrades: {
    equipped: ['精准狙击镜'],
    reserve: ['可靠怀表'],
    preps: 2,
  },
  lookup_round_rewards: {
    rounds: [3, 9, 11],
  },
  lookup_ban_pool: {
    tier: 4,
  },
  compare_round15_clementia_bosses: {
    plan_a: {
      base_attack: 840,
      elite: false,
      agility_layers: 40,
      aegir_layers: 300,
      swallowed_attack: 4700,
      start_time_s: 31,
    },
    plan_b: {
      base_attack: 954,
      elite: true,
      aegir_layers: 300,
      swallowed_attack: 4700,
      start_time_s: 17,
    },
    trials: 8,
  },
  project_shop_actions: {
    round_no: 6,
    level: 4,
    funds: 8,
    upgrade_price: 4,
    hand: [],
    shop: ['初雪'],
    free_refreshes: 1,
  },
  check_terminal_dps: {
    cases: [
      {
        operator: '荒芜拉普兰德',
        skill: 2,
        seconds: 180,
        boss: '管',
        bonds: [
          {
            name: '叙拉古',
            members: 6,
            layers: 400,
          },
          {
            name: '奥术',
            members: 3,
            layers: 100,
          },
        ],
      },
      {
        operator: '贝洛内',
        skill: 1,
        seconds: 180,
        boss: '管',
        bonds: [
          {
            name: '叙拉古',
            members: 6,
            layers: 400,
          },
          {
            name: '奥术',
            members: 3,
            layers: 100,
          },
        ],
      },
    ],
  },
  calculate_skill_stacks: {
    cases: [
      {
        target: '霍尔海雅',
        elite: true,
        covenant: '灵巧',
        conversion: '灵巧',
        coach: 15,
        supports: [
          {
            name: '华法琳',
            elite: true,
          },
          {
            name: '华法琳',
            elite: false,
          },
          {
            name: '凛御银灰',
            elite: true,
          },
          {
            name: '阿米娅',
            elite: true,
          },
          {
            name: 'Mon3tr',
            elite: true,
          },
        ],
      },
    ],
  },
  plan_layer_deadline: {
    round_no: 10,
    deadline: 14,
    covenant: '奥术',
    layers: 60,
    goal: 80,
    sources: [
      {
        event: '休整结束',
        role: '常驻',
        target: '卡达',
        elite: true,
      },
      {
        event: '开技',
        role: '上阵',
        target: '霍尔海雅',
        elite: true,
        count: 1,
      },
    ],
  },
  scan_scenarios: {
    calculator: 'compare_damage_windows',
    baseline: {
      baseline: 40,
      combatants: [
        {
          name: '甲',
          windows: [
            {
              start_s: 0,
              end_s: 2,
              dps: 100,
              multiplier: 1,
            },
          ],
        },
        {
          name: '乙',
          windows: [
            {
              start_s: 0,
              end_s: 2,
              dps: 175,
              multiplier: 1,
            },
          ],
        },
      ],
    },
    cases: [
      {
        label: '多打一秒',
        overrides: {
          combatants: [
            {
              name: '甲',
              windows: [
                {
                  start_s: 0,
                  end_s: 3,
                  dps: 100,
                  multiplier: 1,
                },
              ],
            },
            {
              name: '乙',
              windows: [
                {
                  start_s: 0,
                  end_s: 2,
                  dps: 175,
                  multiplier: 1,
                },
              ],
            },
          ],
        },
      },
    ],
    metric_path: ['comparison', 0, 'damage'],
    metric_unit: '伤害',
  },
  run_normal_defense: {
    round_no: 5,
    stage: 4,
    seed: 1,
    life: {
      a: 5,
      b: 20,
    },
    plans: [
      {
        label: '锏 S3',
        a: [
          {
            name: '角峰',
          },
          {
            name: '耶拉',
          },
          {
            name: '初雪',
          },
        ],
        b: [
          {
            name: '锏',
            skill: 3,
          },
          {
            name: '克莱门莎',
          },
          {
            name: '逻各斯',
          },
          {
            name: '荒芜拉普兰德',
          },
          {
            name: '余',
          },
        ],
      },
    ],
    trials: 1,
  },
  run_lane_defense: {
    round_no: 5,
    stage: 4,
    seed: 1,
    units: [
      {
        name: '角峰',
      },
      {
        name: '耶拉',
      },
      {
        name: '初雪',
      },
      {
        name: '锏',
      },
    ],
    move: ['角峰', '耶拉', '初雪', '锏'],
    trials: 1,
  },
  run_round_progress: {
    round_no: 3,
    stage: 4,
    seed: 1,
    layers: {
      乌萨斯: 30,
    },
    target: 37,
    bond: '乌萨斯',
    plans: [
      {
        label: '折桠',
        units: [
          {
            name: '烈夏',
          },
          {
            name: '赫拉格',
          },
          {
            name: '折桠',
          },
        ],
      },
      {
        label: '乌啾',
        units: [
          {
            name: '烈夏',
          },
          {
            name: '赫拉格',
          },
          {
            name: '乌啾',
          },
        ],
      },
    ],
    trials: 1,
  },
  run_facing_defense: {
    stage: 4,
    round_no: 5,
    units: [
      {
        name: '角峰',
        row: 10,
        col: 6,
        dir: 'RIGHT',
        elite: false,
      },
      {
        name: '锏',
        row: 11,
        col: 5,
        dir: 'LEFT',
        elite: true,
        skill: 3,
      },
      {
        name: '耶拉',
        row: 9,
        col: 3,
        dir: 'RIGHT',
        elite: false,
      },
      {
        name: '灵知',
        row: 11,
        col: 3,
        dir: 'RIGHT',
        elite: false,
      },
      {
        name: '野鬃',
        row: 10,
        col: 8,
        dir: 'RIGHT',
        elite: false,
      },
    ],
    max_turns: 2,
    turn: ['锏', '灵知'],
    trials: 1,
    max_leaks: 9,
  },
  plan_lane_gear: {
    code: 'B1.ARZBMAECBQPGKHAAKEFAA7YYADHXK',
    loose: ['炎国短刀', '可靠怀表'],
    round_no: 5,
    trials: 1,
    max_leaks: 9,
  },
  plan_lane_purchase: {
    code: 'B1.ARZBMAECBQPGKHAAKEFAA7YYADHXK',
    round_no: 5,
    offers: ['初雪', '哈洛德', '真理', '魔王'],
    budget: 6,
    reserve: 3,
    trials: 1,
    max_leaks: 6,
  },
  plan_lane_summons: {
    code: 'B1.AQHBMCECBUMHEFIQRIGBAZI5CATRIGGP5A',
    owner: '凯瑟琳',
    round_no: 5,
    trials: 1,
  },
  plan_lane_waves: {
    code: 'B1.ARZBMAECBQPGKHAAKEFAA7YYADHXK',
    round_no: 5,
    move: ['耶拉'],
    trials: 1,
  },
  compare_lane_boards: {
    boards: ['B1.AQPRMGECBUMGKFIQ4BOQ', 'B1.ASHRMEECBUMGKFIQT66A'],
    round_no: 5,
    kinds: ['飞行', '隐匿', '复苏'],
    max_leaks: 9,
    trials: 1,
  },
  compare_defense_boards: {
    round_no: 5,
    a: 'B2.AQCXEFQAAAAIEDA6JQJWKHAAAAAFCCQAAAAH6GAAAAAAZPXEEM',
    b: 'B2.AQCXEFQAAAAIEDA6EQJWKHAAAAAFCCQAAAAH6GAAAAAAZPWV2M',
    trials: 1,
  },
  plan_board_transfer: {
    target: 5,
    code: 'B2.AQCXEFQAAAAIEDA6JQJWKHAAAAAFCCQAAAAH6GAAAAAAZPXEEM',
    round_no: 5,
    trials: 1,
  },
  run_coop_assault: {
    round_no: 14,
    stage: 4,
    life: {
      a: 1,
      b: 1,
    },
    pairs: ['ab'],
    plans: [
      {
        label: 'S2',
        a: [
          {
            name: '塔露拉',
            elite: true,
            items: ['金奥术法阵', '金精准狙击镜'],
            skill: 2,
          },
          {
            name: '冻河',
            elite: true,
          },
          {
            name: '维伊',
            elite: true,
          },
          {
            name: '怒潮凛冬',
            elite: true,
          },
          {
            name: '奥尔佳',
            elite: true,
          },
          {
            name: '赫拉格',
            elite: true,
          },
          {
            name: '逻各斯',
            elite: true,
          },
          {
            name: '荒芜拉普兰德',
            elite: true,
          },
        ],
        b: [
          {
            name: '烛煌',
            elite: true,
            items: ['金炎国短刀', '金灵巧涡轮手套'],
          },
          {
            name: '夕',
            elite: true,
          },
          {
            name: '黍',
            elite: true,
          },
          {
            name: '余',
            elite: true,
          },
          {
            name: '仇白',
            elite: true,
          },
          {
            name: '截云',
            elite: true,
          },
          {
            name: '空弦',
            elite: true,
          },
          {
            name: '初雪',
            elite: true,
          },
        ],
      },
      {
        label: 'S3',
        a: [
          {
            name: '塔露拉',
            elite: true,
            items: ['金奥术法阵', '金精准狙击镜'],
            skill: 3,
          },
          {
            name: '冻河',
            elite: true,
          },
          {
            name: '维伊',
            elite: true,
          },
          {
            name: '怒潮凛冬',
            elite: true,
          },
          {
            name: '奥尔佳',
            elite: true,
          },
          {
            name: '赫拉格',
            elite: true,
          },
          {
            name: '逻各斯',
            elite: true,
          },
          {
            name: '荒芜拉普兰德',
            elite: true,
          },
        ],
        b: [
          {
            name: '烛煌',
            elite: true,
            items: ['金炎国短刀', '金灵巧涡轮手套'],
          },
          {
            name: '夕',
            elite: true,
          },
          {
            name: '黍',
            elite: true,
          },
          {
            name: '余',
            elite: true,
          },
          {
            name: '仇白',
            elite: true,
          },
          {
            name: '截云',
            elite: true,
          },
          {
            name: '空弦',
            elite: true,
          },
          {
            name: '初雪',
            elite: true,
          },
        ],
      },
    ],
    boss: '矩兽',
    layers: {
      a: {
        乌萨斯: 421,
        奥术: 80,
        炎: 900,
      },
      b: {
        炎: 620,
        迅捷: 80,
      },
    },
  },
  plan_hidden_swaps: {
    stage: 4,
    boards: {
      a: [
        {
          name: '塔露拉',
          row: 10,
          col: 3,
          dir: 'RIGHT',
          elite: false,
        },
        {
          name: '烈夏',
          row: 10,
          col: 4,
          dir: 'RIGHT',
          elite: false,
        },
        {
          name: '折桠',
          row: 10,
          col: 5,
          dir: 'RIGHT',
          elite: false,
        },
        {
          name: '角峰',
          row: 10,
          col: 6,
          dir: 'RIGHT',
          elite: false,
        },
        {
          name: '锏',
          row: 10,
          col: 7,
          dir: 'RIGHT',
          elite: false,
        },
        {
          name: '维伊',
          row: 10,
          col: 8,
          dir: 'RIGHT',
          elite: false,
        },
      ],
    },
    hands: {
      a: [
        {
          name: '初雪',
        },
        {
          name: '魔王',
        },
        {
          name: '耶拉',
        },
      ],
    },
    keep: {
      a: ['塔露拉'],
    },
    layers: {
      a: {
        谢拉格: 100,
        卡西米尔: 91,
        乌萨斯: 320,
        奇迹: 16,
      },
    },
    other_layers: 780,
  },
  lookup_battle_catalog: {
    operators: ['贝洛内'],
    round15: true,
  },
  run_battle_experiment: {
    time_s: 12,
    trials: 1,
    plans: [
      {
        label: '徒手',
        units: [
          {
            name: '贝洛内',
            skill: 3,
          },
        ],
      },
    ],
  },
}
