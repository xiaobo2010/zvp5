export const zhCN = {
  greeting: '{greet}，{name}！',
  greetings: {
    morning: '早上好',
    afternoon: '下午好',
    evening: '晚上好'
  },
  weekdays: {
    '0': '星期日',
    '1': '星期一',
    '2': '星期二',
    '3': '星期三',
    '4': '星期四',
    '5': '星期五',
    '6': '星期六'
  },
  date: '{month}月{day}日 {weekday}',
  hero: {
    welcome: '把每一次参与，都记录成看得见的成长。',
    totalTime: '义工总时长',
    editProfile: '编辑资料'
  },
  art: {
    stageAria: '义工完成情况画作',
    stageSummary: '义工完成情况画作；{summary}',
    imageFailed: '画作暂时无法显示',
    homeAria: 'Art 首页',
    activities: '活动',
    profile: '我的资料',
    notifications: '通知',
    manage: '管理',
    login: '登录',
    guestCaption: '示例展画 · 登录后，画作会随你的义工进度逐渐显影',
    totalHours: '{name} · 累计 {hours} 小时',
    progressAria: '个人义工完成进度',
    exampleProgress: '示例进度',
    fullFrame: '铺满画面',
    fitFrame: '看全幅',
    refreshing: '更新中…',
    refresh: '刷新进度',
    credit: '像素逐渐显影',
    updated: '进度已更新。',
    updateFailed: '暂时无法更新，已保留当前画面。',
    loadFailed: '义工时长暂时无法读取。'
  },
  positions: {
    student: '学生',
    secretary: '团支书',
    department: '学生会',
    admin: '管理员'
  },
  labels: {
    name: '姓名',
    number: '学号',
    class: '班级',
    identify: '身份',
    status: '账号状态',
    past: '过往身份',
    nonPast: '无'
  },
  status: {
    normal: '正常',
    banned: '已封禁'
  },
  panels: {
    information: {
      title: '个人信息'
    },
    time: {
      title: '义工时间',
      discount: '显示折算',
      discount_desc:
        '根据相关规定，校内活动时间达标的，可以按 1/3 的比例将超出部分折算为校外时长；而校外义工时间达标的，可以按 1/2 的比例将超出部分折算为校内时长。每种折算在每个模式下不得超过6小时。',
      unit: '小时',
      least: '{type}: 至少 {least} 小时',
      lack: '还差',
      exceed: '超出',
      less: '少',
      more: '多',
      total: '总记录',
      detailTitle: '义工时长明细',
      details: '查看时长明细',
      refresh: '刷新时长',
      noPermission: '无权限查看该用户时长',
      loadFailed: '时长数据加载失败，请稍后重试',
      computedBonus: '折算',
      completionAria: '{name}完成度',
      srSummary:
        '{name} {real} 小时，标准 {standard} 小时，{gapLabel} {gap} 小时',
      bonusNote:
        '已按互补规则折算：校内超出 25 小时部分按 1/3 计入校外，校外超出 15 小时部分按 1/2 计入校内。总记录为三项原始时长之和。'
    },
    review: {
      title: '待审核活动',
      description: '需要审核的义工活动',
      empty: '暂无待审核活动',
      emptyDescription: '新的活动提交后会显示在这里。',
      loadFailed: '待审核活动加载失败',
      retry: '重新加载',
      creator: '发起人',
      date: '活动日期',
      page: '第 {page} 页，共 {total} 项'
    },
    agent: {
      title: 'ZVAgent 执行结果',
      description: '最近的后台执行记录',
      empty: '暂无执行记录',
      emptyDescription: '你发起的 ZVAgent 执行结果会显示在这里。',
      loadFailed: 'ZVAgent 执行结果加载失败',
      retry: '重新加载',
      rounds: '{count} 轮',
      statuses: {
        queued: '排队中',
        running: '执行中',
        succeeded: '已完成',
        failed: '失败',
        cancelled: '已取消',
        interrupted: '已中断'
      },
      stopReasons: {
        completed: '正常完成',
        max_iterations: '达到轮数上限',
        token_budget: '达到 Token 上限',
        timeout: '执行超时',
        cancelled: '已取消',
        error: '执行错误'
      }
    },
    suspiciousLogs: {
      title: '可疑日志',
      unknown: '可疑事件',
      description: '最近的 WebSSH 会话、SSH 命令与安全告警',
      empty: '暂无可疑日志',
      emptyDescription: '当前没有需要关注的风险事件。',
      loadFailed: '可疑日志加载失败',
      retry: '重新加载',
      viewAll: '查看日志'
    }
  }
}
