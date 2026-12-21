import type { AiAgentPreview, AiAgentProposal } from './ai-chat'
import { resolveProAiErrorCopy } from './ai-provider'

export type ProProposalState =
  | 'pending'
  | 'confirming'
  | 'rejecting'
  | 'confirmed'
  | 'rejected'
  | 'expired'
  | 'error'

export interface ProProposalCard {
  oid: string
  toolName: string
  argsSummary: string
  preview: AiAgentPreview | null
  requiresDualAuth: boolean
  dualAuthCached: boolean
  expiresAt: string
  state: ProProposalState
  resultSummary?: string
  errorCode?: string
  errorTitle?: string
  errorHint?: string
  requestId?: string | null
}

const TOOL_LABELS: Record<string, string> = {
  search_activities: '搜索活动',
  list_activities: '活动列表',
  get_activity: '活动详情',
  activity_statistics: '活动统计',
  activity_types_summary: '活动类型汇总',
  list_activity_members: '活动成员',
  user_volunteer_time: '义工时长',
  user_activities: '参与活动',
  list_groups: '班级分组',
  update_member_duration: '修改成员时长',
  set_member_status: '审核报名状态',
  activity_create: '创建活动',
  activity_update: '更新活动',
  activity_review: '审核活动',
  user_search: '搜索用户',
  user_set_class: '设置班级',
  host_exec: '本机命令',
  fs_list: '列出目录',
  fs_stat: '查看文件信息',
  fs_read: '读取文件',
  fs_write: '写入文件',
  fs_mkdir: '新建目录',
  fs_rename: '重命名文件',
  fs_delete: '删除文件',
  fs_chmod: '修改权限',
  db_schema: '查看数据表',
  db_columns: '查看表结构',
  db_rows: '读取数据行',
  db_query: '执行查询',
  db_insert: '插入数据行',
  db_update: '更新数据行',
  db_delete: '删除数据行',
  db_ddl: '执行建表语句',
  ssh_exec: '执行远程命令',
  platform_logs: '平台日志',
  db_diagnostics: '数据库诊断',
  backup_status: '备份状态',
  scheduler_status: '调度器状态',
  device_ban_list: '设备封禁',
  user_ban: '封禁用户',
  user_unban: '解封用户',
  device_unban: '设备解封',
  ai_call_logs: '调用日志',
  ai_gateway_status: '网关状态',
  ai_prompt_audit_list: '提示审计',
  ai_quota_set: '设置额度',
  ai_api_key_revoke: '吊销 Key',
  ban_history: '封禁历史',
  user_lookup: '查找用户',
  maintenance_mode: '维护模式',
  notify_send: '发布公告',
  agent_queue_status: '队列状态',
  server_time: '服务器时间',
  settings_snapshot: '设置快照',
  volunteer_audit: '义工核查',
  scheduler_jobs: '调度任务',
  scheduler_control: '调度控制',
  attachment_stats: '附件概览',
  attachment_gc_preview: '清理预览',
  attachment_gc_run: '执行清理',
  backup_run: '触发备份',
  script_catalog: '脚本目录',
  script_run: '运行脚本',
  nginx_ip_ban_list: '封禁IP列表',
  nginx_ip_ban_add: 'Nginx封禁',
  nginx_ip_ban_remove: 'Nginx解封',
  nginx_ip_ban_add_many: '批量封禁IP',
  nginx_ip_ban_remove_many: '批量解封IP',
  nginx_ip_ban_check: '检查IP封禁',
  nginx_ip_ban_history: '封禁IP记录',
  port_list: '监听端口',
  process_list: '进程列表',
  disk_usage: '磁盘占用',
  platform_help: '平台使用帮助'
}

const OPS_WRITE_TOOLS = new Set([
  'fs_write',
  'fs_mkdir',
  'fs_rename',
  'fs_delete',
  'fs_chmod',
  'db_insert',
  'db_update',
  'db_delete',
  'db_ddl',
  'ssh_exec',
  'nginx_ip_ban_add',
  'nginx_ip_ban_remove',
  'nginx_ip_ban_add_many',
  'nginx_ip_ban_remove_many'
])

export function proposalToolLabel(toolName: string | null | undefined): string {
  if (!toolName) return '未知工具'
  return TOOL_LABELS[toolName] ?? toolName
}

export function isOpsWriteTool(toolName: string | null | undefined): boolean {
  return typeof toolName === 'string' && OPS_WRITE_TOOLS.has(toolName)
}

export function parseServerTime(value: string): number | null {
  const trimmed = value.trim()
  if (!trimmed) return null
  const match = /^(\d{4})-(\d{2})-(\d{2})[ T](\d{2}):(\d{2}):(\d{2})$/.exec(trimmed)
  if (match) {
    const [, year, month, day, hour, minute, second] = match
    const ms = new Date(
      Number(year),
      Number(month) - 1,
      Number(day),
      Number(hour),
      Number(minute),
      Number(second)
    ).getTime()
    return Number.isFinite(ms) ? ms : null
  }
  const parsed = Date.parse(trimmed)
  return Number.isFinite(parsed) ? parsed : null
}

export function proposalMinutesLeft(expiresAt: string, now: number): number | null {
  const deadline = parseServerTime(expiresAt)
  if (deadline === null) return null
  const diff = deadline - now
  if (diff <= 0) return 0
  return Math.max(1, Math.ceil(diff / 60_000))
}

export function normalizeProProposals(raw: unknown): ProProposalCard[] {
  if (!Array.isArray(raw)) return []
  const cards: ProProposalCard[] = []
  for (const item of raw) {
    if (!item || typeof item !== 'object') continue
    const p = item as Partial<AiAgentProposal>
    if (typeof p.oid !== 'string' || !p.oid) continue
    cards.push({
      oid: p.oid,
      toolName: typeof p.tool_name === 'string' ? p.tool_name : '',
      argsSummary: typeof p.args_summary === 'string' ? p.args_summary : '',
      preview: p.preview && typeof p.preview === 'object' ? (p.preview as AiAgentPreview) : null,
      requiresDualAuth: p.requires_dual_auth === true,
      dualAuthCached: p.dual_auth_cached === true,
      expiresAt: typeof p.expires_at === 'string' ? p.expires_at : '',
      state: 'pending'
    })
  }
  return cards
}

export function markDualAuthCached(cards: ProProposalCard[]): void {
  for (const card of cards) {
    if (card.state === 'pending' && card.requiresDualAuth && isOpsWriteTool(card.toolName)) {
      card.dualAuthCached = true
    }
  }
}

export interface ProProposalSummaryInfo {
  scopeLabel: string
  riskLabel: string
  isHighRisk: boolean
  detailLines: string[]
}

export function summarizeProposal(card: ProProposalCard): ProProposalSummaryInfo {
  const preview = card.preview
  if (!preview) {
    return {
      scopeLabel: card.argsSummary || '按模型给定参数执行',
      riskLabel: card.requiresDualAuth ? '需双人动态码授权' : '写操作，确认后立即执行',
      isHighRisk: card.requiresDualAuth,
      detailLines: card.argsSummary ? [card.argsSummary] : []
    }
  }

  switch (preview.kind) {
    case 'diff':
      return {
        scopeLabel: `修改文件：${preview.path}`,
        riskLabel: '文件写入操作，确认后将覆盖目标内容',
        isHighRisk: true,
        detailLines: preview.diff.split('\n').slice(0, 60)
      }
    case 'new_file':
      return {
        scopeLabel: `新建文件：${preview.path}`,
        riskLabel: '新建/写入文件，确认后写入磁盘',
        isHighRisk: true,
        detailLines: preview.content.split('\n').slice(0, 60)
      }
    case 'mkdir':
      return {
        scopeLabel: `新建目录：${preview.path}`,
        riskLabel: '目录创建操作',
        isHighRisk: false,
        detailLines: []
      }
    case 'rename':
      return {
        scopeLabel: `重命名：${preview.from} -> ${preview.to}`,
        riskLabel: '文件系统移动/重命名操作',
        isHighRisk: true,
        detailLines: []
      }
    case 'delete':
      return {
        scopeLabel: `删除目标：${preview.path}`,
        riskLabel: '高风险删除操作，确认后不可撤销',
        isHighRisk: true,
        detailLines: preview.entries.slice(0, 40)
      }
    case 'chmod':
      return {
        scopeLabel: `修改权限：${preview.path}（${preview.from} -> ${preview.to}）`,
        riskLabel: '文件权限变更操作',
        isHighRisk: true,
        detailLines: []
      }
    case 'row_insert':
      return {
        scopeLabel: `插入数据表：${preview.table}`,
        riskLabel: '数据库写入操作',
        isHighRisk: true,
        detailLines: [JSON.stringify(preview.values, null, 2)]
      }
    case 'row_update':
      return {
        scopeLabel: `更新数据表：${preview.table}`,
        riskLabel: '数据库更新操作',
        isHighRisk: true,
        detailLines: [
          `定位条件: ${JSON.stringify(preview.key)}`,
          `写入值: ${JSON.stringify(preview.values)}`
        ]
      }
    case 'row_delete':
      return {
        scopeLabel: `删除数据行：${preview.table}`,
        riskLabel: '高风险数据库删除操作，确认后不可恢复',
        isHighRisk: true,
        detailLines: [`定位条件: ${JSON.stringify(preview.key)}`]
      }
    case 'sql':
      return {
        scopeLabel: `数据库语句：${preview.target || preview.verb || 'SQL'}`,
        riskLabel: preview.destructive ? '破坏性 DDL 语句，确认前请逐字核对' : '数据库 DDL 变更',
        isHighRisk: true,
        detailLines: [preview.sql, ...(preview.summary ? [preview.summary] : [])]
      }
    case 'command':
      return {
        scopeLabel: `远程执行目标：${preview.target || '默认主机'}`,
        riskLabel: '远程命令执行，请确认命令安全且范围可控',
        isHighRisk: true,
        detailLines: [preview.command]
      }
    case 'args':
      return {
        scopeLabel: '工具调用参数',
        riskLabel: card.requiresDualAuth ? '高权限写操作，需另一位管理员动态码' : '写操作，确认后立即执行',
        isHighRisk: card.requiresDualAuth,
        detailLines: [JSON.stringify(preview.args, null, 2)]
      }
  }
}

export function proposalStateLabel(state: ProProposalState): string {
  switch (state) {
    case 'pending':
      return '待确认'
    case 'confirming':
      return '执行中'
    case 'rejecting':
      return '驳回中'
    case 'confirmed':
      return '已执行'
    case 'rejected':
      return '已驳回'
    case 'expired':
      return '已过期'
    case 'error':
      return '处理失败'
  }
}

/* -------------------------------------------------------------------------- */
/* Failure handling                                                           */
/* -------------------------------------------------------------------------- */

export interface ProProposalFailure {
  state: Extract<ProProposalState, 'expired' | 'error'>
  errorCode?: string
  errorTitle: string
  errorHint: string
  requestId: string | null
}

function errorRecord(reason: unknown): Record<string, unknown> {
  return reason && typeof reason === 'object' ? (reason as Record<string, unknown>) : {}
}

export function errorCodeOf(reason: unknown): string {
  const code = errorRecord(reason).code
  return typeof code === 'string' ? code : ''
}

/**
 * 根据确认/驳回失败映射卡片状态。
 *
 * 410（或 AI_AGENT_PROPOSAL_EXPIRED）表示提案已过期；409（或
 * AI_AGENT_PROPOSAL_CONFLICT）表示已被其他用户处理；两者文案不同，不能一律
 * 退回 pending 导致用户反复操作。
 */
export function classifyProposalFailure(reason: unknown): ProProposalFailure {
  const record = errorRecord(reason)
  const code = typeof record.code === 'string' ? record.code : ''
  const status = typeof record.status === 'number' ? record.status : 0
  const message = typeof record.message === 'string' ? record.message : ''
  const requestId = typeof record.requestId === 'string' ? record.requestId : null

  if (code === 'AI_AGENT_PROPOSAL_EXPIRED') {
    return {
      state: 'expired',
      errorCode: code,
      errorTitle: '提案已过期',
      errorHint: '写操作提案 10 分钟内有效，请重新发起对话生成新提案。',
      requestId
    }
  }

  if (code === 'AI_AGENT_PROPOSAL_CONFLICT') {
    return {
      state: 'error',
      errorCode: code,
      errorTitle: '提案已被处理',
      errorHint: '该提案可能已经被确认、驳回或正在执行，请刷新列表查看最新状态。',
      requestId
    }
  }

  // 有明确 code 时不再以 409 作为回退判据：TOTP_USED / TAMPERED 等也可能带 409，
  // 误报“已被处理”会让用户去刷新页面，而不是更换动态码重试。
  if (!code && status === 410) {
    return {
      state: 'expired',
      errorCode: 'AI_AGENT_PROPOSAL_EXPIRED',
      errorTitle: '提案已过期',
      errorHint: '写操作提案 10 分钟内有效，请重新发起对话生成新提案。',
      requestId
    }
  }

  if (!code && status === 409) {
    return {
      state: 'error',
      errorCode: 'AI_AGENT_PROPOSAL_CONFLICT',
      errorTitle: '提案已被处理',
      errorHint: '该提案可能已经被确认、驳回或正在执行，请刷新列表查看最新状态。',
      requestId
    }
  }

  const copy = resolveProAiErrorCopy(code, message, status)
  return {
    state: 'error',
    errorCode: code || undefined,
    errorTitle: copy.title,
    errorHint: copy.hint,
    requestId
  }
}

/**
 * 运行一次可能要求账号密码解锁的操作。
 *
 * 服务端回 AI_AGENT_UNLOCK_REQUIRED 时先弹解锁窗口，再原样重试一次（同一
 * 提案 oid、同一次确认参数），解锁窗口 30 分钟内有效。
 */
export async function withUnlockRetry<T>(
  run: () => Promise<T>,
  requestUnlock: () => Promise<boolean>,
  cancelledMessage = '已取消密码解锁，未执行提案操作。'
): Promise<T> {
  try {
    return await run()
  } catch (error) {
    if (errorCodeOf(error) !== 'AI_AGENT_UNLOCK_REQUIRED') {
      throw error
    }
    const unlocked = await requestUnlock()
    if (!unlocked) {
      throw new Error(cancelledMessage)
    }
    return run()
  }
}
