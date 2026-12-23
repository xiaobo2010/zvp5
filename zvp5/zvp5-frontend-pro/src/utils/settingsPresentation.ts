import type { AdminSettingItem } from '@/api/admin-manage'

const SETTING_LABELS: Record<string, string> = {
  'ai.allowed_roles': '可使用 AI 的身份',
  'ai.rate_limit_per_minute': '每人每分钟 AI 使用次数',
  'ai.prompt_capture_roles': '可保存聊天记录的身份',
  'ai.prompt_retention_days': '聊天记录保存天数',
  'ai.prompt_max_chars': '单条聊天记录字数上限',
  'ai.context_limit_default': '默认对话长度',
  'ai.context_compact_ratio': '对话过长时自动整理',
  'ai.agent_token_budget': 'AI 助手单次用量额度',
  'ai.agent_max_iterations': 'AI 助手最多执行步骤',
  'ai.schedule_quota_department': '学生会定时任务数量上限',
  'ai.role_quota': '不同身份的每月使用额度',
  'ai.chat_max_body_bytes': '单次对话内容大小上限',
  'ai.chat_max_messages': '一次对话最多消息数',
  'ai.chat_max_content_chars': '单条消息最多字数',
  'ai.safety_guard_enabled': '提交前自动检查不当请求',
  'ai.safety_guard_timeout_seconds': '自动检查等待时间',
  'ai.agent_system_prompt_enabled': '系统提示词注入',
  'ops.upload_daily_max_files': '每人每日上传文件数',
  'ops.upload_daily_max_bytes': '每人每日上传总大小',
  'ops.max_query_count': '搜索内容长度上限',
  'ops.activity_description_max_length': '活动介绍最多字数',
  'ops.log_retention_days': '操作日志保留天数',
  'ops.export_retention_days': '导出记录保留天数',
  'security.scanner_decoy_enabled': '拦截恶意扫描',
  'security.scanner_decoy_body': '拦截时显示的内容',
  'security.honeypot_paths': '诱饵访问路径'
}

const SETTING_DESCRIPTIONS: Record<string, string> = {
  'ai.allowed_roles': '选择可以使用 AI 功能的身份，至少保留一项',
  'ai.rate_limit_per_minute': '文字识别和对话每分钟最多可使用几次，0 表示不限制',
  'ai.prompt_capture_roles': '选择可以保存聊天记录的身份；不选任何身份即完全关闭保存',
  'ai.prompt_retention_days': '聊天记录在调用记录之外保留多少天',
  'ai.prompt_max_chars': '单条聊天记录最多保存多少字，超出部分会截断',
  'ai.context_limit_default': '未单独配置的 AI 模型一次最多能记住多少内容，数值越大可处理的内容越多',
  'ai.context_compact_ratio': '对话占用达到该比例时自动整理历史；0.8 表示 80%',
  'ai.agent_token_budget': '一次 AI 助手任务最多可使用的输入与输出总量',
  'ai.agent_max_iterations': '一次 AI 助手任务最多连续执行几轮操作',
  'ai.schedule_quota_department': '学生会最多能创建几个自动执行任务；0 表示不允许，管理员不受限制',
  'ai.role_quota': '每月可用的 AI 使用次数，文字识别与对话共用；未单列的身份使用默认额度',
  'ai.chat_max_body_bytes': '一次发送的对话内容最多有多大，超过后会拒绝；单位为字节',
  'ai.chat_max_messages': '一次对话最多可以包含多少条消息，超过后会拒绝',
  'ai.chat_max_content_chars': '单条消息最多可以包含多少字，超过后会拒绝',
  'ai.safety_guard_enabled': '学生会提交对话前先自动判断是否包含无关且具有破坏性的请求；关闭后不额外检查',
  'ai.safety_guard_timeout_seconds': '自动检查最多等待多少秒；等待超时会直接放行',
  'ai.agent_system_prompt_enabled': '开启后向 AI 助手会话注入内置系统提示词（角色行为规则）；关闭后不注入，模型仅按对话内容回答',
  'ops.upload_daily_max_files': '每个用户每天最多可上传多少个文件；可以再为单个用户单独调整',
  'ops.upload_daily_max_bytes': '每个用户每天最多可上传的总大小；单位为字节，可以再为单个用户单独调整',
  'ops.max_query_count': '日志搜索等内容最多可以输入多少字',
  'ops.activity_description_max_length': '活动介绍最多可以填写多少字，受数据库存储长度限制',
  'ops.log_retention_days': '操作日志保留多少天，过期记录会由每日清理任务删除',
  'ops.export_retention_days': '已完成的导出记录保留多少天，过期记录会由每日清理任务删除',
  'security.scanner_decoy_enabled': '未登录访客访问常见扫描路径时显示下面的内容；关闭后恢复普通拦截',
  'security.scanner_decoy_body': '命中恶意扫描时显示的纯文本，支持多行',
  'security.honeypot_paths': '每行一个路径；访问这些路径会记录安全告警并显示上面的内容，留空则关闭'
}

const ROLE_LABELS: Record<string, string> = {
  admin: '管理员',
  department: '学生会',
  secretary: '团支书',
  student: '学生'
}

const KIND_LABELS: Record<string, string> = {
  af: 'AI 使用次数',
  chat: 'AI 对话',
  ocr: '文字识别'
}

const TERM_REPLACEMENTS: Array<[RegExp, string]> = [
  [/\bOCR\b/g, '文字识别'],
  [/\bLLM\b/g, 'AI'],
  [/\bZVAgent\b/g, 'AI 助手'],
  [/token\s*额度/gi, '用量额度'],
  [/\btoken\b/gi, '用量'],
  [/\bAF\b/g, 'AI 使用次数'],
  [/请求体/g, '请求内容'],
  [/查询串/g, '搜索内容'],
  [/上下文窗口/g, '可用对话长度']
]

export function plainSettingText(text: string): string {
  let output = text
  for (const [pattern, replacement] of TERM_REPLACEMENTS) {
    output = output.replace(pattern, replacement)
  }
  return output
}

export function presentAdminSettings(items: AdminSettingItem[]): AdminSettingItem[] {
  return items.map((item) => ({
    ...item,
    label: SETTING_LABELS[item.key] ?? plainSettingText(item.label),
    description: item.description
      ? SETTING_DESCRIPTIONS[item.key] ?? plainSettingText(item.description)
      : item.description
  }))
}

function isPlainObject(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value)
}

export function formatAdminSettingValue(value: unknown): string {
  if (value === null || value === undefined) return '—'
  if (typeof value === 'string') return plainSettingText(value) || '（空）'
  if (typeof value === 'number' || typeof value === 'boolean') return String(value)
  if (Array.isArray(value)) {
    return value.length ? value.map((entry) => formatAdminSettingValue(entry)).join('、') : '（空）'
  }
  if (!isPlainObject(value)) return plainSettingText(String(value))

  const entries = Object.entries(value)
  if (!entries.length) return '（空）'
  return entries
    .map(([key, entry]) => {
      const label = ROLE_LABELS[key] ?? KIND_LABELS[key] ?? plainSettingText(key)
      if (isPlainObject(entry)) {
        return `${label}：${formatAdminSettingValue(entry)}`
      }
      return `${label} ${formatAdminSettingValue(entry)}`
    })
    .join('，')
}
