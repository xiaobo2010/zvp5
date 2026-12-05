export const zhCN = {
  home: '首页',
  profile: '我的',
  profileDetails: '我的资料',
  mainAria: '主导航',
  activity: '义工列表',
  notifications: '站内通知',
  manage: '平台管理',
  server: '服务器管理',
  ai: 'AI 网关',
  create: '创建义工',
  register: '添加义工',
  about: '关于',
  logout: '退出登录',
  logoutConfirm: '退出登录后需要重新验证身份，确定要退出吗？',
  reset: '密码修改',
  banned: {
    title: '账号已被封禁',
    message: '由于{reason}，您的账号已被封禁。',
    reasonFallback: '违反平台使用规定',
    permanent: '永久封禁',
    until: '封禁到期：{time}',
    appeal: '违规使用平板是严重的违纪行为。',
    autoLogoutIn: '将在 {seconds} 秒后自动退出登录',
    ack: '我知道了',
    system: 'SECURITY // INTERRUPT',
    warning: 'WARNING',
    overheat: 'OVERHEAT',
    reasonLabel: 'REASON // 封禁理由',
    risk: 'RISK LEVEL',
    lockedAccount: 'ACCOUNT LOCKED',
    lockedDevice: 'DEVICE LOCKED',
    codeAccount: 'ERR // USER_BANNED',
    codeDevice: 'ERR // DEVICE_BANNED'
  },
  language: '',
  dark: '夜间模式',
  toggleDark: '切换深浅色模式',
  languages: {
    'zh-CN': '',
    'en-US': ''
  },
  pages: {
    NotFound: {
      title: '404 页面未找到',
      description: '您访问的页面不存在。',
      action: {
        back: '返回首页',
        report: ''
      }
    },
    SomethingWentWrong: {
      title: '',
      description: ''
    }
  },
  login: {
    pageTitle: '登录义工平台',
    brandName: '义工平台',
    brandEyebrow: '镇海中学 · 义工管理',
    brandIntroAria: '平台介绍',
    heroTitleLead: '把时间，',
    heroTitleTail: '留给有意义的事。',
    heroLead: '记录义工时长，参与校园与社区活动，查看自己的参与轨迹。',
    heroPoints: {
      rules: '义工时长与折算规则',
      records: '活动状态与参与记录',
      security: '个人资料与设备安全'
    },
    passwordReset: {
      title: '您必须修改密码',
      before: '为确保您的账号安全，',
      after: '您必须修改密码后才能继续使用本系统。',
      change: '修改密码',
      logout: '退出登录',
      cancel: '取消'
    },
    offline: {
      title: '连接已断开',
      message: '已加载备用缓存数据但无法进行操作。'
    },
    actions: {
      login: '登录',
      reset: '重置',
      logout: '登出'
    },
    motto: '励志 进取 勤奋 健美',
    form: {
      account: '学号',
      password: '密码'
    },
    passwordErrorTitle: '登录失败',
    passwordErrorMessage: '账号或密码不正确，请重新输入。',
    passwordErrorAck: '重新输入',
    device: {
      tempTitle: '临时密码登录',
      tempHint: '本机不是该账号的主学海设备。请输入团支书或管理员签发的 8 位临时密码。',
      tempPlaceholder: '8 位数字临时密码',
      tempNote: '验证窗口 5 分钟内有效；临时密码 30 分钟内有效，且只能用一次。',
      tempSubmit: '临时密码登录',
      tempBack: '返回',
      tempInvalid:
        '临时密码错误或已失效。请核对后重试；若已过期，请返回重新登录以获取新的验证挑战。',
      tempMismatch: '临时密码只能在一台设备上使用。请返回后在本机重新登录以获取新的验证挑战。',
      tempFailed: '临时密码登录失败，请稍后重试。',
      tempSession:
        '临时会话已建立，1 小时内有效。如需将本机设为主设备，请联系管理员清除旧的主设备绑定。',
      required:
        '普通用户需使用学海平板登录本应用。如确需在其它设备登入，请让团支书或管理员签发临时密码。',
      requiredTitle: '这台设备无法登录',
      requiredAck: '我知道了',
      notPrimaryTitle: '这不是你的主设备',
      notPrimaryAck: '返回',
      notPrimaryAction: '使用临时密码登录',
      challengeMissing: '本机不是主设备，且未取到验证挑战。请返回重新登录。',
      bannedTitle: '这台设备已被限制登录',
      bannedFallback: '违规使用平板',
      bannedAck: '我知道了'
    }
  },
  breadcrumbs: {
    view: {
      home: '查看',
      specific: '义工列表'
    },
    actions: {
      create: '创建',
      edit: '编辑',
      delete: '删除',
      search: '搜索',
      filter: '过滤',
      sort: '排序',
      refresh: '刷新'
    },
    settings: {
      profile: '个人资料',
      logout: '登出'
    },
    manage: '平台管理'
  }
}
