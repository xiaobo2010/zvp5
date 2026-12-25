import type {
  AiPromptAuditDetail,
  AiPromptAuditRecord,
  AiPromptSessionStat,
  AiPromptStats
} from '@/../types/ai'
import { aiRequest, aiRequestList } from './http'
import { toEpochSeconds, type AiLogTimeInput } from './logs'

export type { AiPromptSessionStat, AiPromptStats } from '@/../types/ai'

/**
 * prompt 审阅（/ai/prompts）。仅 admin 可读，非 admin 返回 403 Permission denied。
 *
 * 两个端点的分工是刻意的：列表只回元数据（后端根本不 SELECT 正文），单条详情
 * 才回正文；详情每读一次，后端就在同一次请求里写一条 APP_LOGS 访问审计。
 * 所以「点开一条」是一次会被留痕的动作，页面必须显式说明。
 */

/** 审阅窗口的可选天数：与后端 PROMPT_MAX_DAYS=90 对齐。 */
export const AI_PROMPT_DAYS_OPTIONS = [7, 14, 30, 60, 90]
export const AI_PROMPT_DAYS_DEFAULT = 7
export const AI_PROMPT_DAYS_MIN = 1
export const AI_PROMPT_DAYS_MAX = 90

export const AI_PROMPTS_PERPAGE_DEFAULT = 20
export const AI_PROMPTS_PERPAGE_MAX = 100
export const AI_PROMPT_STATS_LIMIT_DEFAULT = 20
export const AI_PROMPT_STATS_LIMIT_MAX = 100

export interface AiPromptsQuery {
  /** 1 起算。 */
  page?: number
  /** 每页条数，默认 20，上限 100。 */
  perpage?: number
  /** 用户 oid 精确过滤；空值不落到 query string。 */
  userOid?: string
  /** 场景精确过滤（开放集合，后端逐字比对）。 */
  purpose?: string
  /** 会话 ID 精确过滤；空值不落到 query string。 */
  sessionId?: string
  /** 滚动窗口（现在往前 N 天），1..90；给了任一时间边界时整段忽略。 */
  days?: number
  /** 时间下界（epoch 秒，闭区间），与 logs 同口径。 */
  time_start?: AiLogTimeInput
  /** 时间上界（epoch 秒，闭区间）。 */
  time_end?: AiLogTimeInput
  /** 正文字面子串，大小写敏感；Service 层走 DBMS_LOB.INSTR，正文不进 SELECT。 */
  keyword?: string
}

export interface AiPromptStatsQuery {
  /** 用户 oid 精确过滤；空值不落到 query string。 */
  userOid?: string
  /** 场景精确过滤（开放集合，后端逐字比对）。 */
  purpose?: string
  /** 会话 ID 精确过滤；空值不落到 query string。 */
  sessionId?: string
  /** 滚动窗口（现在往前 N 天），1..90；给了任一时间边界时整段忽略。 */
  days?: number
  /** 时间下界（epoch 秒，闭区间），与 logs 同口径。 */
  time_start?: AiLogTimeInput
  /** 时间上界（epoch 秒，闭区间）。 */
  time_end?: AiLogTimeInput
  /** 返回的会话桶数量上限，默认 20，最大 100。 */
  limit?: number
}

export interface AiPromptsPage {
  rows: AiPromptAuditRecord[]
  /** 总条数，来自响应体的 metadata.size。 */
  total: number
}

function clampPage(value?: number): number {
  const page = Number.isFinite(value) ? Math.trunc(value as number) : 1
  return Math.max(1, page)
}

function clampPerpage(value?: number): number {
  const size = Number.isFinite(value) ? Math.trunc(value as number) : AI_PROMPTS_PERPAGE_DEFAULT
  return Math.min(Math.max(1, size), AI_PROMPTS_PERPAGE_MAX)
}

function clampDays(value?: number): number {
  const days = Number.isFinite(value) ? Math.trunc(value as number) : AI_PROMPT_DAYS_DEFAULT
  return Math.min(Math.max(AI_PROMPT_DAYS_MIN, days), AI_PROMPT_DAYS_MAX)
}

interface AiPromptFilterSource {
  days?: number
  time_start?: AiLogTimeInput
  time_end?: AiLogTimeInput
  userOid?: string
  purpose?: string
  sessionId?: string
}

/** 列表与统计共用的过滤参数口径：去空白、空值不落到 query string。 */
function buildPromptFilterParams(query: AiPromptFilterSource): Record<string, string | number> {
  const params: Record<string, string | number> = {}

  const timeStart = toEpochSeconds(query.time_start)
  const timeEnd = toEpochSeconds(query.time_end)

  // 显式给了任一时间边界时，后端整段忽略 days（不是取交集），这里干脆不传，
  // 免得日志里同时出现两个互斥条件。
  if (timeStart === undefined && timeEnd === undefined) {
    params.days = clampDays(query.days)
  }
  if (timeStart !== undefined) {
    params.time_start = timeStart
  }
  if (timeEnd !== undefined) {
    params.time_end = timeEnd
  }

  const userOid = query.userOid?.trim()
  if (userOid) {
    params.user_oid = userOid
  }

  const purpose = query.purpose?.trim()
  if (purpose) {
    params.purpose = purpose
  }

  const sessionId = query.sessionId?.trim()
  if (sessionId) {
    params.session_id = sessionId
  }

  return params
}

function toCount(value: unknown): number {
  const count = Number(value)
  return Number.isFinite(count) ? count : 0
}

function toNullableString(value: unknown): string | null {
  return typeof value === 'string' && value.length > 0 ? value : null
}

/** 拉一页 prompt 元数据（新记录在前，不含正文）。 */
export async function listAiPrompts(query: AiPromptsQuery = {}): Promise<AiPromptsPage> {
  const params: Record<string, string | number> = {
    page: clampPage(query.page),
    perpage: clampPerpage(query.perpage),
    ...buildPromptFilterParams(query)
  }

  const keyword = query.keyword?.trim()
  if (keyword) {
    params.keyword = keyword
  }

  const result = await aiRequestList<AiPromptAuditRecord[]>({
    method: 'get',
    url: '/ai/prompts',
    params
  })

  return {
    rows: Array.isArray(result.data) ? result.data : [],
    total: result.metadata.size
  }
}

/** 拉取窗口内的会话统计（total / session_count / top 会话桶），失败由调用方决定是否降级。 */
export async function getAiPromptStats(
  query: AiPromptStatsQuery = {}
): Promise<AiPromptStats> {
  const rawLimit = Number.isFinite(query.limit)
    ? Math.trunc(query.limit as number)
    : AI_PROMPT_STATS_LIMIT_DEFAULT
  const params: Record<string, string | number> = {
    ...buildPromptFilterParams(query),
    limit: Math.min(Math.max(1, rawLimit), AI_PROMPT_STATS_LIMIT_MAX)
  }

  const result = await aiRequest<Partial<AiPromptStats> & { sessions?: unknown }>({
    method: 'get',
    url: '/ai/prompts/stats',
    params
  })
  const rawSessions = Array.isArray(result.sessions) ? result.sessions : []
  const sessions: AiPromptSessionStat[] = rawSessions.map((item) => {
    const record = (item && typeof item === 'object' ? item : {}) as Record<string, unknown>
    return {
      session_id: toNullableString(record.session_id),
      prompts: toCount(record.prompts),
      users: toCount(record.users),
      first_at: toNullableString(record.first_at),
      last_at: toNullableString(record.last_at)
    }
  })

  return {
    total: toCount(result.total),
    session_count: toCount(result.session_count),
    sessions
  }
}

/** 读一条正文（后端同时写访问审计）；不存在/oid 非法都回 404 AI_PROMPT_NOT_FOUND。 */
export async function getAiPrompt(oid: string): Promise<AiPromptAuditDetail> {
  const result = await aiRequest<AiPromptAuditDetail>({
    method: 'get',
    url: `/ai/prompts/${encodeURIComponent(oid)}`
  })

  return {
    ...result,
    // 正文为空与正文缺失在展示上是同一件事（都是「没有内容可看」），收敛成空串。
    prompt_text: result.prompt_text ?? '',
    answer_text: result.answer_text ?? '',
    tool_calls: result.tool_calls ?? null,
    session_id: result.session_id ?? null,
    refused: result.refused ?? 0,
    warned: result.warned ?? 0
  }
}
