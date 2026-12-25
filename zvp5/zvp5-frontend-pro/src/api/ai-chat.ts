/**
 * AI Gateway chat API for the standalone Pro app.
 *
 * Two backend surfaces are covered here and they do **not** share a protocol:
 *
 * 1. OpenAI-compatible (`/ai/v1/models`, `/ai/v1/chat/completions`): the body is
 *    the upstream JSON, errors are `{ error: { message, type, code } }`, and the
 *    streaming response is raw SSE. This endpoint is stateless by design — it
 *    never reads or writes a persisted conversation.
 * 2. Persisted conversations (`/ai/conversations`, `/ai/conversations/{oid}/messages`):
 *    the legacy zvp envelope (`{ status, code, data }`, list responses add
 *    `metadata.size`); failures surface as `ApiError` from `http.ts` (the
 *    conversation routes use `{ error: { code, message } }` like the OpenAI
 *    face, so status mapping in the panel is the stable fallback).
 *
 * Contracts are copied field-for-field from the main frontend's
 * `src/api/ai/{chat,stream,conversations}.ts`; the Pro app does not invent
 * field names. Conversations are agent-mode only on the server, so `mode` is
 * kept on the wire shape for legacy rows but new sessions are created as
 * `'agent'`.
 */

import { API_BASE, ApiError, buildQuery } from './http'

/* -------------------------------------------------------------------------- */
/* OpenAI-compatible shapes                                                   */
/* -------------------------------------------------------------------------- */

export interface AiModel {
  id: string
  object?: string
  created?: number
  owned_by?: string
  [key: string]: unknown
}

export interface AiModelList {
  object: string
  data: AiModel[]
}

export interface AiChatError {
  status: number
  code: string
  message: string
  requestId: string | null
}

/* -------------------------------------------------------------------------- */
/* HTTP helpers                                                               */
/* -------------------------------------------------------------------------- */

function authToken(): string {
  return localStorage.getItem('token') ?? ''
}

function buildError(status: number, body: unknown, requestId: string | null): AiChatError {
  if (body && typeof body === 'object') {
    const record = body as { error?: unknown; detail?: unknown; message?: unknown }
    const error = record.error
    if (error && typeof error === 'object') {
      const e = error as { message?: unknown; code?: unknown; type?: unknown }
      const message = typeof e.message === 'string' ? e.message : `请求失败（${status}）`
      const code = typeof e.code === 'string' ? e.code : typeof e.type === 'string' ? e.type : ''
      return { status, code, message, requestId }
    }
    const parsedCode = parseCode(body)
    const parsedMessage = parseMessage(body)
    if (parsedCode || parsedMessage) {
      return {
        status,
        code: parsedCode,
        message: parsedMessage || parsedCode || `请求失败（${status}）`,
        requestId
      }
    }
  }
  return {
    status,
    code: '',
    message: `请求失败（${status}）`,
    requestId
  }
}

export const AI_REQUEST_TIMEOUT_MS = 30_000

function abortError(): Error {
  const error = new Error('请求已取消')
  error.name = 'AbortError'
  return error
}

/**
 * Fetch with an internal timeout controller plus caller-supplied AbortSignal.
 * The race also settles when fetch implementations ignore `signal`, so poll
 * cancellation and timeouts never leave a pending promise hanging.
 */
async function fetchWithTimeout(
  url: string,
  init: RequestInit,
  timeoutMs = AI_REQUEST_TIMEOUT_MS
): Promise<Response> {
  const external = init.signal ?? null
  if (external?.aborted) throw abortError()

  const controller = new AbortController()
  let abortListener: (() => void) | null = null
  const abortPromise = new Promise<never>((_resolve, reject) => {
    abortListener = () => {
      const error = abortError()
      controller.abort(error)
      reject(error)
    }
    external?.addEventListener('abort', abortListener, { once: true })
  })
  let timer: ReturnType<typeof setTimeout> | null = null
  const timeoutPromise =
    timeoutMs > 0
      ? new Promise<never>((_resolve, reject) => {
          timer = setTimeout(() => {
            const error = new ApiError('请求超时，请稍后重试。', 0, 'AI_TIMEOUT')
            controller.abort(error)
            reject(error)
          }, timeoutMs)
        })
      : new Promise<never>(() => {})

  try {
    return await Promise.race([
      fetch(url, {
        ...init,
        headers: init.headers,
        credentials: 'include',
        signal: controller.signal
      }),
      abortPromise,
      timeoutPromise
    ])
  } finally {
    if (timer) clearTimeout(timer)
    if (external && abortListener) {
      external.removeEventListener('abort', abortListener)
    }
  }
}

async function aiFetch(path: string, init: RequestInit = {}): Promise<Response> {
  const headers = new Headers(init.headers)
  if (!headers.has('Content-Type') && init.body && typeof init.body === 'string') {
    headers.set('Content-Type', 'application/json')
  }
  const token = authToken()
  if (token && !headers.has('Authorization')) {
    headers.set('Authorization', `Bearer ${token}`)
  }

  return fetchWithTimeout(`${API_BASE}${path}`, {
    ...init,
    headers
  })
}

async function aiFetchJson<T>(path: string, init: RequestInit = {}): Promise<T> {
  const response = await aiFetch(path, init)
  const requestId = response.headers.get('X-AI-Request-Id')

  if (!response.ok) {
    let body: unknown = null
    try {
      body = await response.json()
    } catch {
      // ignore
    }
    throw buildError(response.status, body, requestId)
  }

  return response.json() as Promise<T>
}

/* -------------------------------------------------------------------------- */
/* Envelope helper for conversation/run routes                                */
/* -------------------------------------------------------------------------- */

type LooseRecord = Record<string, unknown>

function asLooseRecord(value: unknown): LooseRecord | null {
  return value && typeof value === 'object' && !Array.isArray(value)
    ? (value as LooseRecord)
    : null
}

/** Parse the stable code from either zvp `{detail}` or AI `{error}` bodies. */
function parseCode(body: unknown): string {
  if (typeof body === 'string') {
    const text = body.trim()
    return /^[A-Z0-9_]+$/.test(text) && text.length <= 80 ? text : ''
  }
  const record = asLooseRecord(body)
  if (!record) return ''

  const detail = record.detail
  if (typeof detail === 'string') return detail.trim()
  if (Array.isArray(detail)) return 'AI_INVALID_REQUEST'
  const detailRecord = asLooseRecord(detail)
  if (detailRecord && typeof detailRecord.code === 'string' && detailRecord.code.trim()) {
    return detailRecord.code.trim()
  }

  const error = record.error
  if (typeof error === 'string') return error.trim()
  const errorRecord = asLooseRecord(error)
  if (errorRecord && typeof errorRecord.code === 'string' && errorRecord.code.trim()) {
    return errorRecord.code.trim()
  }
  return ''
}

/** Parse the human message from either zvp `{detail}` or AI `{error}` bodies. */
function parseMessage(body: unknown): string {
  const record = asLooseRecord(body)
  if (!record) return ''

  const detail = record.detail
  if (typeof detail === 'string' && detail && !/^[A-Z0-9_]+$/.test(detail)) {
    return detail
  }
  const detailRecord = asLooseRecord(detail)
  if (detailRecord && typeof detailRecord.message === 'string') {
    return detailRecord.message
  }

  const error = record.error
  if (typeof error === 'string') return error
  const errorRecord = asLooseRecord(error)
  if (errorRecord && typeof errorRecord.message === 'string') {
    return errorRecord.message
  }
  if (typeof record.message === 'string') return record.message
  return ''
}

interface EnvelopeResult<T> {
  data: T
  size: number
}

/**
 * Request a persisted-conversation/run endpoint and unwrap its envelope.
 *
 * The shared `apiRequest` helper intentionally drops the AI `{error: {code}}`
 * body, but the run routes need the code to branch (`AI_AGENT_UNLOCK_REQUIRED`
 * opens the password dialog; `AI_RUN_CONFLICT` disables the composer). This
 * local helper keeps the same Bearer/envelope conventions while preserving the
 * code.
 */
async function aiEnvelopeRequest<T>(
  path: string,
  init: RequestInit = {},
  options: { timeoutMs?: number } = {}
): Promise<EnvelopeResult<T>> {
  const headers = new Headers(init.headers)
  if (!headers.has('Content-Type') && init.body && typeof init.body === 'string') {
    headers.set('Content-Type', 'application/json')
  }
  const token = authToken()
  if (token && !headers.has('Authorization')) {
    headers.set('Authorization', `Bearer ${token}`)
  }

  const response = await fetchWithTimeout(
    `${API_BASE}${path}`,
    {
      ...init,
      headers
    },
    options.timeoutMs
  )

  let payload: unknown = null
  const text = await response.text()
  if (text) {
    try {
      payload = JSON.parse(text)
    } catch {
      payload = text
    }
  }

  if (!response.ok) {
    const requestId = response.headers.get('X-AI-Request-Id')
    if (response.status === 401) {
      if (token && authToken() === token) localStorage.removeItem('token')
      throw new ApiError('登录状态已失效，请重新登录。', 401, 'UNAUTHORIZED', requestId)
    }
    const code = parseCode(payload) || `AI_HTTP_${response.status}`
    const message = parseMessage(payload) || code
    throw new ApiError(message, response.status, code, requestId)
  }

  const record = asLooseRecord(payload)
  if (record && record.status === 'error') {
    const code = parseCode(payload) || 'AI_REQUEST_FAILED'
    throw new ApiError(parseMessage(payload) || code, response.status, code)
  }

  const data = record && 'data' in record ? (record.data as T) : (payload as T)
  const metadata = asLooseRecord(record?.metadata)
  const size = Number(metadata?.size)
  return { data, size: Number.isFinite(size) ? size : 0 }
}

/* -------------------------------------------------------------------------- */
/* Persisted conversations (wire shapes)                                      */
/* -------------------------------------------------------------------------- */

export type AiConversationMode = 'chat' | 'agent'
export type AiConversationStatus = 'active' | 'archived'
export type AiThinkingLevel = 'low' | 'medium' | 'high'
export type AiMessageRole = 'user' | 'assistant' | 'tool'

export interface AiConversationTokens {
  prompt: number
  completion: number
  total: number
}

export interface AiConversationContext {
  tokens: number
  /** Model context window; 0 when the backend could not determine it. */
  limit: number
  /** Occupancy ratio (0–1), clamped by the backend. */
  ratio: number
}

export interface AiConversationCompaction {
  upto_seq: number
  summarized: boolean
  degraded_at: string | null
}

/** A conversation row (list and detail share the same shape). */
export interface AiConversation {
  oid: string
  mode: AiConversationMode
  title: string
  /** Model locked at creation; null = server default. */
  model: string | null
  thinking?: AiThinkingLevel | null
  /** Read-only scene (`terminal` / `file_edit` / …); null = normal session. */
  scene?: string | null
  status: AiConversationStatus
  tokens: AiConversationTokens
  context: AiConversationContext
  compaction: AiConversationCompaction
  message_count: number
  created_at: string
  updated_at: string
}

export interface AiConversationPage {
  conversations: AiConversation[]
  /** Opaque cursor (base64 `updated_at|oid`); null = last page. */
  next_cursor: string | null
  /** This page's row count (`metadata.size`). */
  size: number
}

export interface AiConversationDeleteResult {
  deleted: boolean
  messages: number
  runs: number
}

export interface AiMessageUsage {
  prompt_tokens: number | null
  completion_tokens: number | null
  total_tokens: number | null
  cache_read_tokens: number | null
  cache_write_tokens: number | null
}

export interface AiMessage {
  oid: string
  /** Monotonic within a conversation; `seq` is the incremental cursor. */
  seq: number
  role: AiMessageRole
  content: string
  reasoning?: string | null
  tool_calls?: unknown
  tool_call_id?: string | null
  tool_name?: string | null
  round_no?: number | null
  request_id?: string | null
  usage?: AiMessageUsage | null
  created_at: string
}

export interface AiMessagePage {
  messages: AiMessage[]
  /** The server filled a page: another `after_seq` fetch may follow. */
  has_more: boolean
  /** Total message count for the conversation (metadata column). */
  total: number
}

const CONVERSATION_LIST_LIMIT = 50
const CONVERSATION_LIST_LIMIT_MAX = 100
const MESSAGE_PAGE_LIMIT = 50
const MESSAGE_PAGE_LIMIT_MAX = 100

function clampLimit(limit: number, max: number, fallback: number): number {
  if (!Number.isFinite(limit)) return fallback
  return Math.min(max, Math.max(1, Math.trunc(limit)))
}

function oidPath(oid: string): string {
  return encodeURIComponent(oid)
}

/* -------------------------------------------------------------------------- */
/* Conversation API                                                           */
/* -------------------------------------------------------------------------- */

/**
 * Create a conversation. `mode` is fixed at creation and cannot be changed.
 *
 * The server currently only accepts `'agent'`; creating a legacy `'chat'`
 * session returns 409 `AI_CONVERSATION_MODE_MISMATCH`.
 */
export async function createConversation(
  mode: AiConversationMode,
  title?: string,
  model?: string
): Promise<AiConversation> {
  const { data } = await aiEnvelopeRequest<AiConversation>('/ai/conversations', {
    method: 'post',
    body: JSON.stringify({
      mode,
      ...(title ? { title } : {}),
      ...(model ? { model } : {})
    })
  })
  return data
}

/**
 * List the current user's conversations (`updated_at` descending, cursor page).
 *
 * The list deliberately omits message bodies; the transcript is only fetched
 * via `listMessages`.
 */
export async function listConversations(
  options: {
    status?: AiConversationStatus
    limit?: number
    cursor?: string | null
  } = {}
): Promise<AiConversationPage> {
  const limit = clampLimit(
    options.limit ?? CONVERSATION_LIST_LIMIT,
    CONVERSATION_LIST_LIMIT_MAX,
    CONVERSATION_LIST_LIMIT
  )
  const query = buildQuery({
    status: options.status ?? 'active',
    limit,
    cursor: options.cursor ?? undefined
  })
  const result = await aiEnvelopeRequest<{
    conversations?: AiConversation[]
    next_cursor?: string | null
  }>(`/ai/conversations${query}`)
  const data = result.data
  const conversations = data?.conversations
  const nextCursor = data?.next_cursor
  return {
    conversations: Array.isArray(conversations) ? conversations : [],
    next_cursor: typeof nextCursor === 'string' && nextCursor ? nextCursor : null,
    size: result.size
  }
}

/** Fetch one conversation's detail (ownership is enforced server-side). */
export async function getConversation(conversationOid: string): Promise<AiConversation> {
  const { data } = await aiEnvelopeRequest<AiConversation>(
    `/ai/conversations/${oidPath(conversationOid)}`
  )
  return data
}

/**
 * Patch one of the current user's conversations (title / status / thinking /
 * model). The model can only be changed while the conversation has no messages;
 * once messages exist the server answers 409 `AI_CONVERSATION_MODEL_LOCKED`.
 */
export async function updateConversation(
  conversationOid: string,
  payload: {
    title?: string
    status?: AiConversationStatus
    thinking?: AiThinkingLevel | null
    model?: string | null
  }
): Promise<AiConversation> {
  const { data } = await aiEnvelopeRequest<AiConversation>(
    `/ai/conversations/${oidPath(conversationOid)}`,
    { method: 'PATCH', body: JSON.stringify(payload) }
  )
  return data
}

/**
 * Hard-delete one of the current user's conversations (messages and runs go
 * with it). Ownership is enforced server-side.
 *
 * The server answers 409 `AI_RUN_CONFLICT` while a run is still queued/running
 * for that conversation; cancel it first.
 */
export async function deleteConversation(
  conversationOid: string
): Promise<AiConversationDeleteResult> {
  const { data } = await aiEnvelopeRequest<Partial<AiConversationDeleteResult> | null>(
    `/ai/conversations/${oidPath(conversationOid)}`,
    { method: 'DELETE' }
  )
  return {
    deleted: data?.deleted === true,
    messages: Number(data?.messages ?? 0),
    runs: Number(data?.runs ?? 0)
  }
}

/**
 * Fetch messages with `seq > after_seq` (ascending).
 *
 * This is both the refresh and the polling path. `afterSeq: 0` starts from the
 * beginning; long conversations should request the tail window explicitly
 * (see `AiChatPanel`).
 */
export async function listMessages(
  conversationOid: string,
  options: { afterSeq?: number; limit?: number } = {}
): Promise<AiMessagePage> {
  const limit = clampLimit(
    options.limit ?? MESSAGE_PAGE_LIMIT,
    MESSAGE_PAGE_LIMIT_MAX,
    MESSAGE_PAGE_LIMIT
  )
  const query = buildQuery({
    after_seq: options.afterSeq ?? 0,
    limit
  })
  const { data } = await aiEnvelopeRequest<{
    messages?: AiMessage[]
    has_more?: boolean
    total?: number
  }>(`/ai/conversations/${oidPath(conversationOid)}/messages${query}`)
  const messages = data?.messages
  return {
    messages: Array.isArray(messages) ? messages : [],
    has_more: data?.has_more === true,
    total: Number(data?.total ?? 0)
  }
}

/* -------------------------------------------------------------------------- */
/* Runs (persisted send path)                                                 */
/* -------------------------------------------------------------------------- */

export type AiRunStatus =
  | 'queued'
  | 'running'
  | 'succeeded'
  | 'failed'
  | 'cancelled'
  | 'interrupted'

export type AiRunStopReason =
  | 'completed'
  | 'max_iterations'
  | 'token_budget'
  | 'timeout'
  | 'cancelled'
  | 'error'

export interface AiAgentPreviewDiff {
  kind: 'diff'
  path: string
  diff: string
  truncated?: boolean
}

export interface AiAgentPreviewNewFile {
  kind: 'new_file'
  path: string
  content: string
  truncated?: boolean
}

export interface AiAgentPreviewMkdir {
  kind: 'mkdir'
  path: string
}

export interface AiAgentPreviewRename {
  kind: 'rename'
  from: string
  to: string
}

export interface AiAgentPreviewDelete {
  kind: 'delete'
  path: string
  entries: string[]
  entries_truncated?: boolean
}

export interface AiAgentPreviewChmod {
  kind: 'chmod'
  path: string
  from: string
  to: string
}

export interface AiAgentPreviewRowInsert {
  kind: 'row_insert'
  table: string
  columns: string[]
  values: Record<string, unknown>
}

export interface AiAgentPreviewRowUpdate {
  kind: 'row_update'
  table: string
  key: Record<string, unknown>
  values: Record<string, unknown>
}

export interface AiAgentPreviewRowDelete {
  kind: 'row_delete'
  table: string
  key: Record<string, unknown>
}

export interface AiAgentPreviewSql {
  kind: 'sql'
  sql: string
  summary: string
  verb: string
  target: string
  destructive: boolean
}

export interface AiAgentPreviewCommand {
  kind: 'command'
  target: string
  command: string
}

export interface AiAgentPreviewArgs {
  kind: 'args'
  args: Record<string, unknown>
}

export type AiAgentPreview =
  | AiAgentPreviewDiff
  | AiAgentPreviewNewFile
  | AiAgentPreviewMkdir
  | AiAgentPreviewRename
  | AiAgentPreviewDelete
  | AiAgentPreviewChmod
  | AiAgentPreviewRowInsert
  | AiAgentPreviewRowUpdate
  | AiAgentPreviewRowDelete
  | AiAgentPreviewSql
  | AiAgentPreviewCommand
  | AiAgentPreviewArgs

export interface AiAgentProposal {
  oid: string
  tool_name: string
  args_summary: string
  preview: AiAgentPreview | null
  expires_at: string
  requires_dual_auth: boolean
  dual_auth_cached: boolean
}

export interface AiAgentProposalListResponse {
  proposals: AiAgentProposal[]
}

export interface AiAgentProposalResult {
  status: string
  result_summary?: string
  approver_oid?: string
  dual_auth_cached: boolean
}

export interface AiRun {
  oid: string
  conversation_oid: string
  status: AiRunStatus
  model: string | null
  requested_provider?: string | null
  provider?: string | null
  stop_reason: AiRunStopReason | null
  rounds: number
  error_code: string | null
  error_message: string | null
  result_message_oid: string | null
  prompt_tokens: number
  completion_tokens: number
  total_tokens: number
  cancel_requested: boolean
  created_at: string
  started_at: string | null
  finished_at: string | null
}

export interface AiRunSubmitResult {
  run_id: string
  /** The user message written in the same transaction as the run. */
  message_oid: string
  status: 'queued'
  provider?: string | null
  /** True when `client_msg_id` hit its idempotency key (no duplicate write/billing). */
  deduped?: boolean
}

export interface AiRunDetail {
  run: AiRun
  /** Incremental agent events (`round_no > after_round`). */
  events: unknown[]
  /** Pending write-tool proposals emitted during the run. */
  proposals: AiAgentProposal[]
  /** Incremental conversation messages (`seq > since_msg_seq`, ascending). */
  messages: AiMessage[]
}

/**
 * Submit one user message to a persisted agent conversation.
 *
 * The server writes the user message + a `queued` run in one transaction and
 * returns 202 immediately; the answer arrives through `fetchRunDetail`.
 * `clientMsgId` is the idempotency key: retrying the same key (for example
 * after the unlock prompt) never writes or bills twice.
 */
export interface InlineAgentImagePayload {
  id: string
  dataUrl: string
}

export async function submitRun(
  conversationOid: string,
  content: string,
  options: {
    clientMsgId?: string
    attachmentOids?: string[]
    inlineImages?: InlineAgentImagePayload[]
    provider?: string | null
  } = {}
): Promise<AiRunSubmitResult> {
  const provider = typeof options.provider === 'string' ? options.provider.trim() : ''
  const attachmentOids = Array.isArray(options.attachmentOids)
    ? options.attachmentOids.filter((oid) => typeof oid === 'string' && oid.trim())
    : []
  const inlineImages = Array.isArray(options.inlineImages)
    ? options.inlineImages.filter(
        (image) =>
          image &&
          typeof image.id === 'string' &&
          image.id.trim() &&
          typeof image.dataUrl === 'string' &&
          image.dataUrl
      )
    : []
  const { data } = await aiEnvelopeRequest<AiRunSubmitResult>(
    `/ai/conversations/${oidPath(conversationOid)}/runs`,
    {
      method: 'post',
      body: JSON.stringify({
        content,
        ...(options.clientMsgId ? { client_msg_id: options.clientMsgId } : {}),
        ...(attachmentOids.length ? { attachment_oids: attachmentOids } : {}),
        ...(inlineImages.length
          ? {
              inline_images: inlineImages.map((image) => ({
                id: image.id.trim(),
                data_url: image.dataUrl
              }))
            }
          : {}),
        ...(provider ? { provider } : {})
      })
    }
  )
  return data
}

/**
 * Fetch a run's status and the messages written since `sinceMsgSeq`.
 *
 * `afterRound` only returns events from later rounds, so polling payloads stay
 * linear instead of quadratic. The run view is the source of truth for the
 * terminal status; `messages` shares the exact `GET /messages` shape.
 */
export async function fetchRunDetail(
  runId: string,
  afterRound = 0,
  sinceMsgSeq?: number,
  signal?: AbortSignal
): Promise<AiRunDetail> {
  const query = buildQuery({
    after_round: afterRound,
    ...(typeof sinceMsgSeq === 'number' ? { since_msg_seq: sinceMsgSeq } : {})
  })
  const { data } = await aiEnvelopeRequest<{
    run?: AiRun
    events?: unknown[]
    proposals?: AiAgentProposal[]
    messages?: AiMessage[]
  }>(`/ai/runs/${oidPath(runId)}${query}`, signal ? { signal } : {})
  const run = data?.run
  const events = data?.events
  const proposals = data?.proposals
  const messages = data?.messages
  return {
    run: run ?? emptyRun(runId),
    events: Array.isArray(events) ? events : [],
    proposals: Array.isArray(proposals) ? proposals : [],
    messages: Array.isArray(messages) ? messages : []
  }
}

/** Request cancellation; the worker stops at the next round/tool boundary. */
export async function cancelRun(runId: string): Promise<{ status: string }> {
  const { data } = await aiEnvelopeRequest<{ status?: string }>(
    `/ai/runs/${oidPath(runId)}/cancel`,
    { method: 'post' }
  )
  const status = data?.status
  return { status: typeof status === 'string' ? status : '' }
}

/** The current user's active runs, used to resume after a reload/switch. */
export async function fetchActiveRuns(): Promise<AiRun[]> {
  const { data } = await aiEnvelopeRequest<{ runs?: AiRun[] }>('/ai/runs?active=1')
  const runs = data?.runs
  return Array.isArray(runs) ? runs : []
}

/**
 * Unlock agent actions for 30 minutes with the account password.
 *
 * This is a server-side, per-user window (shared through Redis when configured):
 * once unlocked in the main app, the Pro console inherits it. The endpoint
 * returns bare JSON, so it uses the OpenAI-face helper rather than the
 * conversation envelope helper.
 */
export async function unlockAgent(password: string): Promise<string> {
  const body = await aiFetchJson<unknown>('/ai/agent/unlock', {
    method: 'POST',
    body: JSON.stringify({ password })
  })
  const record = asLooseRecord(body)
  if (!record) return ''
  return typeof record.unlocked_until === 'string' ? record.unlocked_until : ''
}

export async function fetchPendingProposals(limit = 20): Promise<AiAgentProposal[]> {
  const safeLimit = Math.min(100, Math.max(1, Math.trunc(limit)))
  const query = buildQuery({ status: 'proposed', limit: safeLimit })
  const body = await aiFetchJson<AiAgentProposalListResponse>(`/ai/agent/proposals${query}`, {
    method: 'GET'
  })
  return Array.isArray(body?.proposals) ? body.proposals : []
}

export async function confirmProposal(
  proposalOid: string,
  totpCode?: string
): Promise<AiAgentProposalResult> {
  return aiFetchJson<AiAgentProposalResult>(`/ai/agent/proposals/${oidPath(proposalOid)}/confirm`, {
    method: 'POST',
    body: JSON.stringify(totpCode ? { totp_code: totpCode } : {})
  })
}

export async function rejectProposal(proposalOid: string): Promise<AiAgentProposalResult> {
  return aiFetchJson<AiAgentProposalResult>(`/ai/agent/proposals/${oidPath(proposalOid)}/reject`, {
    method: 'POST',
    body: JSON.stringify({})
  })
}

/** Shape-safe placeholder when the detail body is malformed. */
function emptyRun(runId: string): AiRun {
  return {
    oid: runId,
    conversation_oid: '',
    status: 'interrupted',
    model: null,
    requested_provider: null,
    provider: null,
    stop_reason: 'error',
    rounds: 0,
    error_code: null,
    error_message: null,
    result_message_oid: null,
    prompt_tokens: 0,
    completion_tokens: 0,
    total_tokens: 0,
    cancel_requested: false,
    created_at: '',
    started_at: null,
    finished_at: null
  }
}

/* -------------------------------------------------------------------------- */
/* Public OpenAI-compatible API                                               */
/* -------------------------------------------------------------------------- */

/**
 * List available models for the current user.
 * Returns OpenAI-style `{ object: "list", data: [...] }` without an envelope.
 */
export async function listModels(): Promise<AiModelList> {
  return aiFetchJson<AiModelList>('/ai/v1/models', { method: 'GET' })
}
