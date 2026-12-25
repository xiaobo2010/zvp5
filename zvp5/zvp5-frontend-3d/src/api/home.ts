import type { CanaryActivity, CanaryActivityPage } from './canary'
import { buildQuery, canaryRequest } from './canary'

export const LOG_TYPE_LABELS: Record<string, string> = {
  system_ssh: 'WebSSH 连接',
  system_ssh_command: 'SSH 命令执行',
  system_ssh_suggest_refused: 'SSH 危险请求拒答',
  system_ssh_credential_refused: 'SSH 凭证读取拦截',
  system_ssh_blocked: 'SSH 终端禁令',
  risk_alert: '风险告警',
  risk_ban: '风险封禁',
  platform_misuse_violation: '平台违规告警',
  agent_jailbreak_warning: 'ZVAgent 越狱告警'
}

export interface HomeAgentRun {
  oid: string
  conversation_oid: string
  status: string
  created_at: string | null
  model: string | null
  result_message_oid: string | null
  error_message: string | null
  result?: string
  resultUnavailable?: boolean
}

export interface AdminLog {
  _id: string
  url?: string
  user?: string
  user_name?: string
  user_id?: string
  type?: string
  level?: string
  data?: string
  timestamp?: number
}

export async function fetchPendingReviews(): Promise<CanaryActivity[]> {
  const page = await canaryRequest<CanaryActivityPage>(
    '/v1/activities?page=1&size=10&status=pending'
  )
  if (!Array.isArray(page?.activities)) throw new Error('Invalid activity page')
  return page.activities
}

export async function fetchRecentAgentRuns(): Promise<HomeAgentRun[]> {
  const page = await canaryRequest<{ runs: HomeAgentRun[] }>('/ai/runs?active=0&limit=5')
  if (!Array.isArray(page?.runs)) throw new Error('Invalid run page')
  return Promise.all(
    page.runs.slice(0, 5).map(async (run) => {
      if (!run.result_message_oid) return run
      const path = `/ai/conversations/${encodeURIComponent(run.conversation_oid)}`
      try {
        const conversation = await canaryRequest<{ message_count: number }>(path)
        const afterSeq = Math.max(0, conversation.message_count - 100)
        const messages = await canaryRequest<{ messages: { oid: string; content: string }[] }>(
          `${path}/messages${buildQuery({ after_seq: afterSeq, limit: 100 })}`
        )
        const result = messages.messages.find((message) => message.oid === run.result_message_oid)
        return { ...run, result: result?.content, resultUnavailable: !result }
      } catch {
        return { ...run, resultUnavailable: true }
      }
    })
  )
}

export async function fetchSuspiciousLogs(): Promise<AdminLog[]> {
  const query = buildQuery({
    page: 1,
    perpage: 5,
    type: Object.keys(LOG_TYPE_LABELS).join(',')
  })
  const logs = await canaryRequest<AdminLog[]>(`/logs${query}`)
  if (!Array.isArray(logs)) throw new Error('Invalid log page')
  return logs
}
