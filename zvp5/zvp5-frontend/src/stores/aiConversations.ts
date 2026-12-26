import { defineStore } from 'pinia'
import { computed, ref } from 'vue'
import {
  cancelRun as cancelRunApi,
  compactConversation as compactConversationApi,
  createConversation as createConversationApi,
  deleteConversation as deleteConversationApi,
  fetchActiveRuns as fetchActiveRunsApi,
  fetchRunDetail,
  getConversation as getConversationApi,
  listConversations,
  listMessages,
  streamRunEvents,
  submitRun as submitRunApi,
  updateConversation
} from '@/api/ai'
import { AiRequestError } from '@/api/ai'
import type {
  AiConversationCompactResult,
  AiRunLiveAssistant,
  AiRunLiveState,
  AiRunLiveTool
} from '@/api/ai'
import type { AiRunSubmitResult } from '@/../types/ai'
import { abortAllAiRuns, registerAiAbort } from '@/api/ai/activeRuns'
import { isUserBannedCode } from '@/api/ai/banSignal'
import type {
  AiConversation,
  AiConversationMode,
  AiConversationStatus,
  AiMessage,
  AiMessagePage,
  AiRun,
  AiRunDetail,
  AiRunStatus,
  AiRunStopReason,
  AiThinkingLevel
} from '@/../types/ai'

/**
 * AI 会话状态。
 *
 * 一次会话的三个活动对象都在这里：会话列表（游标分页）、当前会话的消息
 * （按 after_seq 增量）、以及当前会话里那一次后台执行（run）的进度。
 *
 * 轮询节奏：前台 2 秒一次，页面不可见时降到 5 秒（别在后台标签页里
 * 刷请求）。run 落到终态立刻停：没有活跃 run 就不该有常驻定时器。
 * 跑满 60 秒还没终态就指数退避（上限 5 秒）：长 run 仍然要能看到进展，
 * 但不值得每 2 秒请求一次后端。
 */

/** 前台轮询间隔（毫秒）。 */
export const POLL_INTERVAL_MS = 2_000

/** 提交之后的快探间隔（毫秒）：优先尽早获取首帧，减少用户等待。 */
export const POLL_FAST_INTERVAL_MS = 750

/** 快探次数：连着快探这么多次之后回落到常规间隔。 */
export const POLL_FAST_TICKS = 3

/** 页面不可见时的轮询间隔（毫秒）。 */
export const POLL_INTERVAL_HIDDEN_MS = 5_000

/** 连续轮询多久之后开始退避（毫秒）。 */
export const POLL_BACKOFF_AFTER_MS = 60_000

/** 退避上限（毫秒）：再慢用户就无法判断任务仍在运行。 */
export const POLL_BACKOFF_MAX_MS = 5_000

/** run 的终态：落在这里就不再轮询。 */
const TERMINAL_RUN_STATUS = new Set(['succeeded', 'failed', 'cancelled', 'interrupted'])

/** 消息一页的条数：与服务端默认一致。 */
const MESSAGE_PAGE_SIZE = 50

/** 一次 refreshMessages 最多连续追拉的页数：防服务端 has_more 恒真造成死循环。 */
const REFRESH_MESSAGES_MAX_PAGES = 20

/** 自动压缩阈值：上下文水位到这里就该压，界面同一阈值起警示。 */
export const AUTO_COMPACT_RATIO = 0.8

/** 轮询间隔：页面不可见时降频。 */
export function pollIntervalMs(): number {
  if (isDocumentHidden()) {
    return POLL_INTERVAL_HIDDEN_MS
  }
  return POLL_INTERVAL_MS
}

/** 页面是否在后台（标签页不可见）。 */
export function isDocumentHidden(): boolean {
  return typeof document !== 'undefined' && document.hidden
}

/** 是不是终态（终态即停轮询）。 */
export function isTerminalRun(status: string | null | undefined): boolean {
  return status ? TERMINAL_RUN_STATUS.has(status) : true
}

/**
 * 事件的稳定键：优先用服务端 oid；缺失时回退到内容键（带上参数/状态/时间，
 * 避免同轮同名同摘要的两条事件被错误合并）。
 */
export function runEventKey(event: {
  oid?: string | null
  round_no: number
  tool_name: string | null
  args_summary?: string | null
  result_summary: string
  status?: string
  created_at?: string | null
}): string {
  if (typeof event.oid === 'string' && event.oid) {
    return `oid:${event.oid}`
  }
  return [
    event.round_no,
    event.tool_name ?? '',
    event.args_summary ?? '',
    event.result_summary,
    event.status ?? '',
    event.created_at ?? ''
  ].join('|')
}

export const useAiConversationsStore = defineStore('aiConversations', () => {
  /* --------------------------------------------------------------------- */
  /* 会话列表                                                               */
  /* --------------------------------------------------------------------- */

  const conversations = ref<AiConversation[]>([])
  const nextCursor = ref<string | null>(null)
  const listLoading = ref(false)
  const listFailed = ref(false)

  /** 已归档会话：与活动列表分开存，切视图时才拉。 */
  const archivedConversations = ref<AiConversation[]>([])
  const archivedLoading = ref(false)
  const archivedFailed = ref(false)

  /* --------------------------------------------------------------------- */
  /* 当前会话与消息                                                         */
  /* --------------------------------------------------------------------- */

  const currentOid = ref('')
  const current = ref<AiConversation | null>(null)
  const messages = ref<AiMessage[]>([])
  const messagesLoading = ref(false)
  const messagesFailed = ref(false)
  const totalMessages = ref(0)

  /* --------------------------------------------------------------------- */
  /* 后台执行（run）                                                        */
  /* --------------------------------------------------------------------- */

  /** 当前会话里正在执行（或刚执行完）的那一次执行。 */
  const activeRun = ref<AiRun | null>(null)
  /** run 的事件留痕（增量追加）。 */
  const runEvents = ref<AiRunDetail['events']>([])
  /** run 产生的提案（增量追加）。 */
  const runProposals = ref<AiRunDetail['proposals']>([])
  /** 已经拉到第几轮；下一次请求带 after_round 只取增量。 */
  const runAfterRound = ref(0)
  /** 本人进行中的 run（进页面时先问一次，用于重连接管）。 */
  const activeRuns = ref<AiRun[]>([])
  /** 最近一次 loadActiveRuns 是否失败（失败时不要误清本地 activeRun）。 */
  const activeRunsFailed = ref(false)
  /** 轮询是否在跑。 */
  const polling = ref(false)
  /** 最近一次提交 run 的失败原因（AiRequestError 或其它）；成功提交/切换会话时清空。 */
  const runError = ref<unknown>(null)

  /* --------------------------------------------------------------------- */
  /* 实时事件流（SSE）                                                      */
  /* --------------------------------------------------------------------- */

  /** 用户偏好：是否优先用 SSE 跟进 run。默认 false，由页面按本地设置打开。 */
  const preferStreaming = ref(false)
  /** 当前是否有 SSE 连接。 */
  const streaming = ref(false)
  /** 当前轮的上游累计文本（ephemeral，不落库）。 */
  const liveAssistantText = ref('')
  /** 累计文本所属轮次。 */
  const liveAssistantRound = ref(0)
  /** 当前 run 的 ephemeral 工具帧（按 tool_call_id 合并）。 */
  const liveTools = ref<AiRunLiveTool[]>([])
  /** 当前部署不支持 SSE（多 worker 503），已自动回退轮询。 */
  const streamFallback = ref(false)
  /** 流内错误码；网络级失败会走 runError / 轮询回退。 */
  const streamError = ref<string | null>(null)

  let streamController: AbortController | null = null
  let streamRunId = ''
  /** SSE 期间登记到全局中止表里的注销函数：停流就摘掉。 */
  let unregisterStreamAbort: (() => void) | null = null

  let pollTimer: ReturnType<typeof setTimeout> | null = null
  let pollingRunId = ''
  /** 还剩几次快探：提交后先用 750ms 间隔尽早获取首帧，再回落到 2s。 */
  let fastPollBudget = 0
  /** 本次轮询开始的时刻：超过 60 秒仍未终态就退避。 */
  let pollStartedAt = 0
  /** 当前退避间隔（毫秒）；0 表示还没进入退避。 */
  let pollBackoffMs = 0
  /** 轮询期间登记到全局中止表里的注销函数：停轮询就摘掉。 */
  let unregisterPollAbort: (() => void) | null = null
  /** 已经成功拉过消息的会话（用来判断「要不要重拉」）。 */
  let loadedOid = ''
  let conversationEpoch = 0
  let messagesLoadSeq = 0
  const pendingRecoveryRunIds = new Map<string, string>()

  /* --------------------------------------------------------------------- */
  /* 派生状态                                                               */
  /* --------------------------------------------------------------------- */

  /** 消息按 seq 排好（服务端已排序，这里再做一次排序保障）。 */
  const orderedMessages = computed(() =>
    [...messages.value].sort((a, b) => a.seq - b.seq)
  )

  /** 上下文水位比例（0–1）；上游没报时给 0。 */
  const contextRatio = computed(() => {
    const context = current.value?.context
    if (!context || !context.limit) {
      return 0
    }
    if (typeof context.ratio === 'number' && context.ratio > 0) {
      return Math.min(1, context.ratio)
    }
    return Math.min(1, context.tokens / context.limit)
  })

  /** 水位达到 80% 就该警示：服务端在同一阈值上自动压缩。 */
  const contextWarning = computed(() => contextRatio.value >= AUTO_COMPACT_RATIO)

  /** 已压缩掉的消息条数（压缩点之前）。 */
  const compactedCount = computed(() => current.value?.compaction.upto_seq ?? 0)

  /** 当前窗口前面还有多少条没加载（往上翻时才看得到）。 */
  const earlierCount = computed(() =>
    Math.max(0, totalMessages.value - messages.value.length)
  )

  /* --------------------------------------------------------------------- */
  /* 会话列表                                                               */
  /* --------------------------------------------------------------------- */

  /** 拉会话列表；带游标时是「加载更多」。 */
  async function loadConversations(options: { cursor?: string | null } = {}): Promise<void> {
    if (listLoading.value) {
      return
    }
    listLoading.value = true
    try {
      const page = await listConversations({
        status: 'active',
        cursor: options.cursor ?? null
      })
      // 对话模式已下线：列表接口暂不支持按 mode 过滤，这里在客户端筛掉。
      // chat 会话是历史遗留，保留在库里（不删、不改状态），只是不再出现在界面。
      const agentOnly = page.conversations.filter((item) => item.mode === 'agent')
      if (options.cursor) {
        const known = new Set(conversations.value.map((item) => item.oid))
        conversations.value = [
          ...conversations.value,
          ...agentOnly.filter((item) => !known.has(item.oid))
        ]
      } else {
        conversations.value = agentOnly
      }
      nextCursor.value = page.next_cursor
      listFailed.value = false
    } catch {
      if (!options.cursor) {
        conversations.value = []
        nextCursor.value = null
      }
      listFailed.value = true
    } finally {
      listLoading.value = false
    }
  }

  /** 加载下一页（游标分页）。 */
  async function loadMoreConversations(): Promise<void> {
    if (!nextCursor.value) {
      return
    }
    await loadConversations({ cursor: nextCursor.value })
  }

  /** 拉已归档会话；归档视图打开时才拉，不与活动列表混存。 */
  async function loadArchivedConversations(): Promise<void> {
    if (archivedLoading.value) {
      return
    }
    archivedLoading.value = true
    try {
      const page = await listConversations({ status: 'archived' })
      archivedConversations.value = page.conversations.filter((item) => item.mode === 'agent')
      archivedFailed.value = false
    } catch {
      archivedConversations.value = []
      archivedFailed.value = true
    } finally {
      archivedLoading.value = false
    }
  }

  /** 取消归档：回到活动列表，并从归档列表里摘掉。 */
  async function unarchiveConversation(conversationOid: string): Promise<AiConversation> {
    const updated = await setConversationStatus(conversationOid, 'active')
    archivedConversations.value = archivedConversations.value.filter(
      (item) => item.oid !== conversationOid
    )
    await loadConversations()
    return updated
  }

  /** 建一个会话并插到列表最前；模型在这里一次性定下，之后不可改。 */
  async function createConversation(
    mode: AiConversationMode,
    model?: string
  ): Promise<AiConversation> {
    const created = await createConversationApi(mode, undefined, model)
    conversations.value = [created, ...conversations.value.filter((item) => item.oid !== created.oid)]
    return created
  }

  /** 改思考强度；成功后同步列表与当前会话。 */
  async function setConversationThinking(
    conversationOid: string,
    thinking: AiThinkingLevel | null
  ): Promise<AiConversation> {
    const updated = await updateConversation(conversationOid, { thinking })
    applyConversation(updated)
    return updated
  }

  /**
   * 改模型：只对空会话有效（后端在有消息时回 409）。
   *
   * 先乐观改本地，失败再回滚——选模型是「点一下就该变」的操作，等一圈网络
   * 回来才刷新会让选择器看起来卡住。
   */
  async function setConversationModel(
    conversationOid: string,
    model: string
  ): Promise<AiConversation> {
    const target =
      currentOid.value === conversationOid
        ? current.value
        : conversations.value.find((item) => item.oid === conversationOid) ?? null
    const previous = target?.model ?? null
    if (target) {
      target.model = model
    }
    try {
      const updated = await updateConversation(conversationOid, { model })
      applyConversation(updated)
      return updated
    } catch (error) {
      if (target) {
        target.model = previous
      }
      throw error
    }
  }

  /** 改标题；成功后同步列表与当前会话。 */
  async function renameConversation(conversationOid: string, title: string): Promise<AiConversation> {
    const updated = await updateConversation(conversationOid, { title })
    applyConversation(updated)
    return updated
  }

  /** 改状态（归档 / 取消归档）。 */
  async function setConversationStatus(
    conversationOid: string,
    status: AiConversationStatus
  ): Promise<AiConversation> {
    const updated = await updateConversation(conversationOid, { status })
    applyConversation(updated)
    if (status === 'archived') {
      conversations.value = conversations.value.filter((item) => item.oid !== conversationOid)
    } else if (!conversations.value.some((item) => item.oid === conversationOid)) {
      conversations.value = [updated, ...conversations.value]
    }
    return updated
  }

  /** 硬删会话；同时清掉本地状态。 */
  async function removeConversation(conversationOid: string): Promise<void> {
    await deleteConversationApi(conversationOid)
    pendingRecoveryRunIds.delete(conversationOid)
    conversations.value = conversations.value.filter((item) => item.oid !== conversationOid)
    archivedConversations.value = archivedConversations.value.filter(
      (item) => item.oid !== conversationOid
    )
    if (currentOid.value === conversationOid) {
      clearCurrent()
    }
  }

  /**
   * 手动压缩上下文。
   *
   * `compacted=true` 说明后端真的压了：水位与压缩点都由服务端重算，所以重拉
   * 一次详情，让进度条按后端口径回落，不用返回值手工拼 context。
   * `compacted=false` 是「没有可压的内容」，不是失败：不刷新，把原因交回组件。
   * 409（有活跃 run）与其它错误原样抛给调用方提示。
   */
  async function compactConversation(
    conversationOid: string
  ): Promise<AiConversationCompactResult> {
    const result = await compactConversationApi(conversationOid)
    if (result.compacted) {
      const detail = await getConversationApi(conversationOid)
      applyConversation(detail)
    }
    return result
  }

  /** 把服务端返回的会话视图同步进列表与当前会话。 */
  function applyConversation(conversation: AiConversation): void {
    const index = conversations.value.findIndex((item) => item.oid === conversation.oid)
    if (index >= 0) {
      conversations.value[index] = conversation
    } else {
      // 列表外会话（归档过/只拉了一页）被 adoptRun 接管时也要能成为当前会话。
      conversations.value = [conversation, ...conversations.value]
    }
    if (currentOid.value === conversation.oid) {
      current.value = conversation
    }
  }

  /* --------------------------------------------------------------------- */
  /* 消息                                                                   */
  /* --------------------------------------------------------------------- */

  /**
   * 切换当前会话并拉它的消息。
   *
   * 会话可能不在左侧列表里（定时任务会话被普通列表过滤，或列表只拉了一页）：
   * 找不到时补拉一次详情设为当前，但不把它塞进 conversations 列表。
   */
  async function selectConversation(
    conversationOid: string,
    prefetched?: AiConversation
  ): Promise<void> {
    if (currentOid.value === conversationOid && loadedOid === conversationOid) {
      return
    }
    const epoch = ++conversationEpoch
    // 换会话时先停掉上一个的连接：run 的进度只属于它自己的会话。
    stopStreaming()
    stopPolling()
    currentOid.value = conversationOid
    current.value =
      prefetched ??
      conversations.value.find((item) => item.oid === conversationOid) ??
      null
    messages.value = []
    totalMessages.value = 0
    resetRun()
    if (!current.value) {
      try {
        const detail = await getConversationApi(conversationOid)
        if (epoch !== conversationEpoch || currentOid.value !== conversationOid) {
          return
        }
        current.value = detail
      } catch {
        if (epoch !== conversationEpoch || currentOid.value !== conversationOid) {
          return
        }
        current.value = null
      }
    }
    const page = await loadMessages(conversationOid, { replace: true })
    if (!page || epoch !== conversationEpoch || currentOid.value !== conversationOid) {
      return
    }
    // 长会话：界面要看的是最近的对话。第一页拿到 total 后再取尾部窗口。
    const size = page.messages.length
    if (page.total > size && size > 0) {
      const tail = await loadMessages(conversationOid, {
        afterSeq: Math.max(0, page.total - size),
        replace: true
      })
      if (epoch !== conversationEpoch || currentOid.value !== conversationOid) {
        return
      }
      if (!tail) {
        // 尾部窗口加载失败：保持失败态，不静默展示最旧一页。
        return
      }
    }
    const orphanRunId = pendingRecoveryRunIds.get(conversationOid)
    if (orphanRunId && !activeRun.value && !streaming.value && !polling.value) {
      pendingRecoveryRunIds.delete(conversationOid)
      await recoverSubmittedRun(conversationOid, orphanRunId)
    }
  }

  /**
   * 打开一个会话（可能来自列表外，如定时任务执行历史深链）。
   *
   * 列表外会话先取详情，取不到返回 false 且不改动当前状态；成功切过去后
   * 仍不把它放进左侧列表。调用方据此决定是否回退到默认流程。
   */
  async function openConversation(conversationOid: string): Promise<boolean> {
    let prefetched: AiConversation | undefined
    if (!conversations.value.some((item) => item.oid === conversationOid)) {
      try {
        prefetched = await getConversationApi(conversationOid)
      } catch {
        return false
      }
    }
    await selectConversation(conversationOid, prefetched)
    return currentOid.value === conversationOid && current.value !== null
  }

  /**
   * 拉消息。
   *
   * `replace` = 整段替换（切换会话）；否则按 after_seq 增量追加
   * （轮询到新消息时用它，不重拉整段历史）。
   */
  async function loadMessages(
    conversationOid: string,
    options: { afterSeq?: number; replace?: boolean } = {}
  ): Promise<AiMessagePage | null> {
    const afterSeq = options.afterSeq ?? 0
    const seq = options.replace ? ++messagesLoadSeq : messagesLoadSeq
    if (options.replace) {
      messagesLoading.value = true
      loadedOid = ''
    }
    try {
      const page = await listMessages(conversationOid, { afterSeq, limit: MESSAGE_PAGE_SIZE })
      if (
        currentOid.value !== conversationOid ||
        (options.replace && seq !== messagesLoadSeq)
      ) {
        return null
      }
      if (options.replace) {
        messages.value = page.messages
        loadedOid = conversationOid
      } else {
        const bySeq = new Map(messages.value.map((item) => [item.seq, item]))
        for (const item of page.messages) {
          if (!bySeq.has(item.seq)) {
            bySeq.set(item.seq, item)
          }
        }
        messages.value = [...bySeq.values()].sort((a, b) => a.seq - b.seq)
      }
      totalMessages.value = page.total
      messagesFailed.value = false
      return page
    } catch {
      if (
        currentOid.value !== conversationOid ||
        (options.replace && seq !== messagesLoadSeq)
      ) {
        return null
      }
      if (options.replace) {
        messages.value = []
      }
      messagesFailed.value = true
      return null
    } finally {
      if (options.replace && seq === messagesLoadSeq) {
        messagesLoading.value = false
      }
    }
  }

  /** 当前窗口里最大的 seq：增量口径的统一入口。 */
  function lastMessageSeq(): number {
    return messages.value.reduce((max, item) => Math.max(max, item.seq), 0)
  }

  /** 把一批消息并进来：按 seq 去重，保持升序。 */
  function appendMessages(incoming: AiMessage[]): void {
    if (incoming.length === 0) {
      return
    }
    const known = new Set(messages.value.map((item) => item.seq))
    const fresh = incoming.filter((item) => !known.has(item.seq))
    if (fresh.length === 0) {
      return
    }
    messages.value = [...messages.value, ...fresh].sort((a, b) => a.seq - b.seq)
    // totalMessages 以服务端口径为准：增量合并只负责补消息，不自行累加总数。
  }

  /**
   * 增量补最新消息（run 落库后用）。
   *
   * 循环追拉 `has_more` 直到补齐或达到页数上限（防服务端恒真死循环）。
   * 返回是否成功（切换会话/请求失败时 false），调用方据此决定要不要清 live 文本。
   */
  async function refreshMessages(): Promise<boolean> {
    const conversationOid = currentOid.value
    if (!conversationOid) {
      return true
    }
    let cursor = lastMessageSeq()
    for (let pages = 0; ; pages += 1) {
      const page = await loadMessages(conversationOid, { afterSeq: cursor })
      if (!page) {
        return false
      }
      if (!page.has_more) {
        return true
      }
      const nextCursor = lastMessageSeq()
      if (nextCursor <= cursor) {
        return true
      }
      cursor = nextCursor
      if (pages + 1 >= REFRESH_MESSAGES_MAX_PAGES) {
        return true
      }
    }
  }

  /**
   * 往上翻：把窗口前面那一段也加载进来。
   *
   * after_seq 是「取 seq 更大的那些」，所以往前翻就是拿更小的 after_seq 再
   * 拉一页：窗口起点前 50 条，一次一页。
   */
  async function loadEarlierMessages(): Promise<void> {
    const conversationOid = currentOid.value
    if (!conversationOid || earlierCount.value <= 0 || messagesLoading.value) {
      return
    }
    const epoch = conversationEpoch
    const seq = ++messagesLoadSeq
    messagesLoading.value = true
    const first = messages.value.reduce(
      (min, item) => Math.min(min, item.seq),
      Number.POSITIVE_INFINITY
    )
    const start = Math.max(0, first - MESSAGE_PAGE_SIZE)
    try {
      const page = await listMessages(conversationOid, {
        afterSeq: start,
        limit: MESSAGE_PAGE_SIZE
      })
      if (
        epoch !== conversationEpoch ||
        currentOid.value !== conversationOid ||
        seq !== messagesLoadSeq
      ) {
        return
      }
      if (page.messages.length === 0) {
        return
      }
      const known = new Set(messages.value.map((item) => item.seq))
      const older = page.messages.filter((item) => !known.has(item.seq))
      if (older.length === 0) {
        return
      }
      messages.value = [...older, ...messages.value].sort((a, b) => a.seq - b.seq)
    } catch {
      if (epoch === conversationEpoch && currentOid.value === conversationOid) {
        messagesFailed.value = true
      }
    } finally {
      if (seq === messagesLoadSeq) {
        messagesLoading.value = false
      }
    }
  }

  /* --------------------------------------------------------------------- */
  /* 后台执行                                                               */
  /* --------------------------------------------------------------------- */

  /** 清掉当前会话上的 run 状态（消息与已落库内容不动）。 */
  function resetRun(): void {
    activeRun.value = null
    runEvents.value = []
    runProposals.value = []
    runAfterRound.value = 0
    runError.value = null
    liveAssistantText.value = ''
    liveAssistantRound.value = 0
    liveTools.value = []
    streamError.value = null
  }

  /** 页面自己决定要不要优先走 SSE；不改已有连接（切换只影响下一次 run）。 */
  function setPreferStreaming(value: boolean): void {
    preferStreaming.value = Boolean(value)
    if (!preferStreaming.value) {
      // 关掉流式后「当前部署不支持」的提示就不再适用，别让旧提示挂着。
      streamFallback.value = false
    }
  }

  /** 用服务端 snapshot 里的 ephemeral 状态覆盖本地视图。 */
  function applyLiveState(live: Partial<AiRunLiveState> | null | undefined): void {
    if (!live) {
      return
    }
    const assistant = Array.isArray(live.assistant) ? live.assistant : []
    let latest: AiRunLiveAssistant | null = null
    for (const item of assistant) {
      if (!latest || item.seq >= latest.seq) {
        latest = item
      }
    }
    liveAssistantText.value = latest?.content ?? ''
    liveAssistantRound.value = latest?.round_no ?? 0
    liveTools.value = Array.isArray(live.tools) ? [...live.tools] : []
  }

  function applyAssistantFrame(roundNo: number, content: string): void {
    if (!content) {
      return
    }
    liveAssistantRound.value = roundNo
    liveAssistantText.value = content
  }

  function applyToolFrame(frame: AiRunLiveTool): void {
    // 只在有 tool_call_id 时合并；无 id 的同轮同名工具无法区分，追加新项。
    const index = frame.tool_call_id
      ? liveTools.value.findIndex((item) => item.tool_call_id === frame.tool_call_id)
      : -1
    if (index >= 0) {
      const previous = liveTools.value[index]!
      const next = [...liveTools.value]
      next[index] = {
        ...previous,
        ...frame,
        tool_call_id: frame.tool_call_id ?? previous.tool_call_id,
        // 后续帧没带字段（null/undefined）不能覆盖已有的工具元信息。
        tool_name: frame.tool_name ?? previous.tool_name,
        tool_kind: frame.tool_kind ?? previous.tool_kind,
        args_summary: frame.args_summary ?? previous.args_summary,
        result_summary: frame.result_summary ?? previous.result_summary
      }
      liveTools.value = next
      return
    }
    liveTools.value = [...liveTools.value, frame].slice(-24)
  }

  /**
   * 停掉 SSE。
   *
   * `clearLive=false` 留给「刚收到终态」的路径：最终消息还在补拉，先关闭连接，
   * 但不要把最后一帧文本闪掉；消息落库后由 reset/下一次 run 清。
   */
  function stopStreaming(clearLive = true): void {
    if (unregisterStreamAbort) {
      unregisterStreamAbort()
      unregisterStreamAbort = null
    }
    streamController?.abort()
    streamController = null
    streamRunId = ''
    streaming.value = false
    if (clearLive) {
      liveAssistantText.value = ''
      liveAssistantRound.value = 0
      liveTools.value = []
    }
  }

  function isAbortError(error: unknown): boolean {
    return error instanceof DOMException
      ? error.name === 'AbortError'
      : Boolean((error as { name?: string } | null)?.name === 'AbortError')
  }

  /** SSE 不可用时静默回退轮询：用户仍能看到进度，只是退化为每 2 秒轮询一次。 */
  function fallbackToPolling(runId: string): void {
    stopStreaming()
    if (activeRun.value?.oid === runId && !isTerminalRun(activeRun.value.status)) {
      startPolling(runId)
      void refreshMessages()
    }
  }

  /**
   * run 终态统一收敛：停掉当前链路 → 先补拉消息 → 成功后才清 ephemeral live 文本。
   *
   * SSE 收到 terminal 但没收到 [DONE]、连接提前断开、或轮询看到终态都走这里；
   * refreshMessages 失败时保留 live 文本，避免最后一段回答被闪掉。
   */
  async function settleRun(runId: string): Promise<boolean> {
    const targetOid = currentOid.value
    const epoch = conversationEpoch
    if (streamRunId === runId) {
      stopStreaming(false)
    }
    if (pollingRunId === runId) {
      stopPolling()
    }
    const refreshed = await refreshMessages()
    if (!refreshed) {
      return false
    }
    if (epoch !== conversationEpoch || currentOid.value !== targetOid) {
      return false
    }
    if (activeRun.value && activeRun.value.oid !== runId) {
      return false
    }
    liveAssistantText.value = ''
    liveAssistantRound.value = 0
    liveTools.value = []
    return true
  }

  /**
   * 开一条 run 事件流。
   *
   * 与轮询二选一：连接建立前先把轮询停掉，避免同一轮同时打两条链路。
   * 首帧 snapshot 会补齐 run 状态、事件、提案；assistant 帧只更新 ephemeral
   * 文本，等轮提交后的 snapshot 再以落库消息为准。
   */
  function startStreaming(runId: string): void {
    stopStreaming()
    stopPolling()
    streamRunId = runId
    streamController = new AbortController()
    streaming.value = true
    streamFallback.value = false
    streamError.value = null
    const controller = streamController
    unregisterStreamAbort = registerAiAbort(() => {
      if (streamRunId !== runId) {
        return
      }
      // 外部全局中止（封禁/abortAllAiRuns）：与主动停止区分，彻底收敛本地状态。
      stopStreaming()
      stopPolling()
      resetRun()
    })

    void (async () => {
      let terminalSeen = false
      try {
        const result = await streamRunEvents(
          runId,
          {
            onSnapshot: (frame) => {
              if (streamRunId !== runId) {
                return
              }
              applyRunDetail(frame.data)
              if (frame.live) {
                applyLiveState(frame.live)
              }
              // snapshot 可能带新一轮的落库消息：增量补拉，避免与流内 ephemeral 文本重复。
              void refreshMessages()
            },
            onAssistant: (frame) => {
              if (streamRunId !== runId) {
                return
              }
              applyAssistantFrame(frame.round_no, frame.content)
            },
            onTool: (frame) => {
              if (streamRunId !== runId) {
                return
              }
              applyToolFrame(frame)
            },
            onTerminal: (frame) => {
              if (streamRunId !== runId) {
                return
              }
              terminalSeen = true
              if (activeRun.value) {
                activeRun.value = {
                  ...activeRun.value,
                  status: frame.status as AiRunStatus,
                  stop_reason: frame.stop_reason as AiRunStopReason | null,
                  error_code: frame.error_code,
                  ...(frame.requested_provider !== undefined
                    ? { requested_provider: frame.requested_provider }
                    : {}),
                  ...(frame.provider !== undefined ? { provider: frame.provider } : {})
                }
              }
              // 收到终态立即收敛：即使连接不发 [DONE] 或迟迟不断开也不卡 running。
              void settleRun(runId)
            },
            onError: (frame) => {
              if (streamRunId !== runId) {
                return
              }
              streamError.value = frame.code
            }
          },
          { signal: controller.signal }
        )

        if (streamRunId !== runId) {
          return
        }
        if (result.error && isUserBannedCode(result.error.code)) {
          stopStreaming()
          stopPolling()
          resetRun()
          return
        }
        if (result.completed || terminalSeen) {
          await settleRun(runId)
          return
        }
        if (result.error) {
          streamError.value = result.error.code
        }
        if (activeRun.value?.oid === runId && isTerminalRun(activeRun.value.status)) {
          await settleRun(runId)
          return
        }
        fallbackToPolling(runId)
      } catch (error) {
        if (streamRunId !== runId) {
          return
        }
        if (isAbortError(error) || controller.signal.aborted) {
          // 外部中止或主动停止：不能留下 streaming=true / activeRun=running / live 残留。
          stopStreaming()
          stopPolling()
          resetRun()
          return
        }
        if (error instanceof AiRequestError && error.code === 'AI_RUN_EVENTS_UNSUPPORTED') {
          streamFallback.value = true
        } else if (error instanceof AiRequestError) {
          streamError.value = error.code
        }
        fallbackToPolling(runId)
      }
    })()
  }

  /**
   * 中止当前全部 AI 活动：停轮询、中止在途流式连接、复位 run 状态。
   *
   * 用于「整条链路已经失效」的场景（封禁 403）：只把界面上的执行痕迹收干净，
   * **不动** 已落库的消息——那些是服务端的既成事实，重进页面还要看。
   */
  function abortAllRuns(reason = 'aborted'): void {
    pendingRecoveryRunIds.clear()
    // 先停连接再复位：避免下一次轮询/渲染帧把刚清掉的 activeRun 又填回来。
    stopStreaming()
    stopPolling()
    resetRun()
    abortAllAiRuns(reason)
  }

  async function recoverSubmittedRun(
    conversationOid: string,
    runId: string,
    streamingPref?: boolean
  ): Promise<void> {
    const epoch = conversationEpoch
    const detail = await refreshRun(runId)
    if (
      epoch !== conversationEpoch ||
      currentOid.value !== conversationOid ||
      streaming.value ||
      polling.value
    ) {
      return
    }
    if (!detail) {
      const runs = await loadActiveRuns()
      if (
        epoch !== conversationEpoch ||
        currentOid.value !== conversationOid ||
        streaming.value ||
        polling.value
      ) {
        return
      }
      const match = runs.find(
        (item) => item.conversation_oid === conversationOid && !isTerminalRun(item.status)
      )
      if (!match) {
        return
      }
      resetRun()
      activeRun.value = match
      if (streamingPref ?? preferStreaming.value) {
        startStreaming(match.oid)
      } else {
        startPolling(match.oid)
      }
      return
    }
    if (!isTerminalRun(detail.run.status)) {
      if (streamingPref ?? preferStreaming.value) {
        startStreaming(detail.run.oid)
      } else {
        startPolling(detail.run.oid)
      }
      return
    }
    await refreshMessages()
  }

  /** 提交一次后台执行；拿到受理结果后按偏好开 SSE 或轮询。 */
  async function submitRun(
    conversationOid: string,
    content: string,
    options: {
      clientMsgId?: string
      streaming?: boolean
      attachmentOids?: string[]
      inlineImages?: import('@/api/ai/provider').InlineAgentImagePayload[]
      provider?: string | null
    } = {}
  ): Promise<AiRunSubmitResult> {
    const epoch = conversationEpoch
    try {
      const result = await submitRunApi(conversationOid, content, options)
      if (epoch !== conversationEpoch || currentOid.value !== conversationOid) {
        if (currentOid.value !== conversationOid || messagesLoading.value) {
          pendingRecoveryRunIds.set(conversationOid, result.run_id)
        } else if (!activeRun.value && !streaming.value && !polling.value) {
          await recoverSubmittedRun(conversationOid, result.run_id, options.streaming)
        }
        return result
      }
      pendingRecoveryRunIds.delete(conversationOid)
      resetRun()
      activeRun.value = {
        oid: result.run_id,
        conversation_oid: conversationOid,
        status: result.status,
        model: current.value?.model ?? null,
        requested_provider: options.provider?.trim() || null,
        provider: result.provider ?? null,
        stop_reason: null,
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
      if (options.streaming ?? preferStreaming.value) {
        startStreaming(result.run_id)
      } else {
        startPolling(result.run_id)
      }
      return result
    } catch (error) {
      if (epoch === conversationEpoch && currentOid.value === conversationOid) {
        // 失败必须收敛：留着上一轮的 activeRun 与连接，界面会一直显示「后台执行中」，
        // 而且没有任何一条路径会再去停它。错误本身交给调用方呈现（原样抛出）。
        stopStreaming()
        stopPolling()
        resetRun()
        runError.value = error
      }
      throw error
    }
  }

  /** 中止当前 run。 */
  async function cancelCurrentRun(): Promise<void> {
    const run = activeRun.value
    if (!run) {
      return
    }
    await cancelRunApi(run.oid)
  }

  /** 查询一次是否有正在运行的 run，用于重连接管。 */
  async function loadActiveRuns(): Promise<AiRun[]> {
    try {
      const runs = await fetchActiveRunsApi()
      activeRuns.value = runs
      activeRunsFailed.value = false
      return runs
    } catch {
      activeRuns.value = []
      activeRunsFailed.value = true
      return []
    }
  }

  /**
   * 回到页面时与活跃列表对账：离开期间 run 可能已经结束。
   *
   * - 列表加载失败：不动本地状态（避免网络抖动误清）；
   * - 本地 activeRun 已终态：补拉消息并清 live；
   * - 本地 activeRun 仍非终态但不在活跃列表：复位 run 并补拉最终消息。
   */
  async function reconcileActiveRun(runs: AiRun[], loadFailed = false): Promise<void> {
    if (loadFailed) {
      return
    }
    const run = activeRun.value
    if (!run) {
      return
    }
    if (isTerminalRun(run.status)) {
      await settleRun(run.oid)
      return
    }
    if (runs.some((item) => item.oid === run.oid)) {
      return
    }
    stopStreaming()
    stopPolling()
    resetRun()
    await refreshMessages()
  }

  /** 接管一次进行中的 run：切到它的会话并按偏好开 SSE 或轮询。 */
  async function adoptRun(run: AiRun, options: { streaming?: boolean } = {}): Promise<void> {
    const epochBefore = conversationEpoch
    if (run.conversation_oid) {
      pendingRecoveryRunIds.delete(run.conversation_oid)
      // 会话可能不在当前列表里（归档过、或列表只拉了一页）：补一次详情。
      if (!conversations.value.some((item) => item.oid === run.conversation_oid)) {
        try {
          applyConversation(await getConversationApi(run.conversation_oid))
        } catch {
          // 取不到也不妨碍接管：进度照常跟。
        }
      }
      await selectConversation(run.conversation_oid)
      if (currentOid.value !== run.conversation_oid) {
        return
      }
    } else if (conversationEpoch !== epochBefore) {
      return
    }
    resetRun()
    activeRun.value = run
    if (options.streaming ?? preferStreaming.value) {
      startStreaming(run.oid)
    } else {
      startPolling(run.oid)
    }
  }

  /** 拉一次 run 详情，把增量并进来（含运行中刚落的会话消息）。 */
  async function refreshRun(runId: string): Promise<AiRunDetail | null> {
    try {
      const detail = await fetchRunDetail(runId, runAfterRound.value, lastMessageSeq())
      if (
        detail.run.conversation_oid &&
        currentOid.value &&
        detail.run.conversation_oid !== currentOid.value
      ) {
        return null
      }
      applyRunDetail(detail)
      return detail
    } catch {
      return null
    }
  }

  /** 合并一次 run 的详情：消息追加；事件与提案按稳定键 upsert。 */
  function applyRunDetail(detail: AiRunDetail): void {
    activeRun.value = detail.run
    appendMessages(detail.messages ?? [])
    if (detail.events.length > 0) {
      const next = [...runEvents.value]
      for (const event of detail.events) {
        const index = event.oid
          ? next.findIndex((item) => item.oid === event.oid)
          : next.findIndex((item) => runEventKey(item) === runEventKey(event))
        if (index >= 0) {
          next[index] = { ...next[index]!, ...event }
        } else {
          next.push(event)
        }
      }
      runEvents.value = next
    }
    if (detail.proposals.length > 0) {
      const next = [...runProposals.value]
      for (const proposal of detail.proposals) {
        const index = next.findIndex((item) => item.oid === proposal.oid)
        if (index >= 0) {
          next[index] = { ...next[index]!, ...proposal }
        } else {
          next.push(proposal)
        }
      }
      runProposals.value = next
    }
    runAfterRound.value = Math.max(runAfterRound.value, detail.run.rounds)
  }

  /** 开始轮询一次 run（终态即停）。SSE 与轮询二选一。 */
  function startPolling(runId: string): void {
    stopStreaming()
    stopPolling()
    pollingRunId = runId
    polling.value = true
    // 提交后的头几次轮询用较短间隔：首帧约 0.75 秒到达，避免用户长时间面对空消息区。
    fastPollBudget = POLL_FAST_TICKS
    pollStartedAt = Date.now()
    pollBackoffMs = 0
    // 轮询也要能被全局中止（封禁后继续轮询只会重复发送注定失败的请求）。
    unregisterPollAbort = registerAiAbort(() => {
      stopPolling()
      resetRun()
    })
    schedulePoll()
  }

  /** 停掉轮询。 */
  function stopPolling(): void {
    if (pollTimer) {
      clearTimeout(pollTimer)
      pollTimer = null
    }
    if (unregisterPollAbort) {
      unregisterPollAbort()
      unregisterPollAbort = null
    }
    pollingRunId = ''
    polling.value = false
  }

  function schedulePoll(): void {
    if (!pollingRunId) {
      return
    }
    // 页面在后台时不做快探：直接走隐藏档（5 秒）。
    const fast = fastPollBudget > 0 && !isDocumentHidden()
    if (fast) {
      fastPollBudget -= 1
    }
    const base = fast ? POLL_FAST_INTERVAL_MS : pollIntervalMs()
    pollTimer = setTimeout(() => {
      pollTimer = null
      void tick()
    }, nextPollDelay(base))
  }

  /**
   * 下一拍的间隔：前 60 秒按基础节奏，之后每次翻倍（上限 5 秒）。
   *
   * 长 run（10 轮工具调用可以跑几分钟）不该一直按 2 秒轮询一次；但也不能慢到
   * 让用户以为页面卡死。退避只影响节奏，不影响增量协议：每拍仍会带
   * after_round / since_msg_seq。
   */
  function nextPollDelay(base: number): number {
    if (Date.now() - pollStartedAt < POLL_BACKOFF_AFTER_MS) {
      pollBackoffMs = 0
      return base
    }
    pollBackoffMs = pollBackoffMs > 0 ? pollBackoffMs * 2 : base
    return Math.min(pollBackoffMs, POLL_BACKOFF_MAX_MS)
  }

  async function tick(): Promise<void> {
    const runId = pollingRunId
    if (!runId) {
      return
    }
    const detail = await refreshRun(runId)
    if (pollingRunId !== runId) {
      return
    }
    if (!detail) {
      // 拉取失败不放弃：下一拍再试；但没有 run 句柄就停。
      schedulePoll()
      return
    }
    if (isTerminalRun(detail.run.status)) {
      // 终态统一收敛：停轮询、补拉消息，成功后再清 live 文本。
      await settleRun(runId)
      return
    }
    schedulePoll()
  }

  /** 清空当前会话的全部状态（切换会话、退出页面时用）。 */
  function clearCurrent(): void {
    conversationEpoch += 1
    messagesLoadSeq += 1
    stopStreaming()
    stopPolling()
    currentOid.value = ''
    current.value = null
    messages.value = []
    messagesLoading.value = false
    messagesFailed.value = false
    totalMessages.value = 0
    loadedOid = ''
    resetRun()
  }

  return {
    // 会话列表
    conversations,
    nextCursor,
    listLoading,
    listFailed,
    archivedConversations,
    archivedLoading,
    archivedFailed,
    // 当前会话与消息
    currentOid,
    current,
    messages,
    messagesLoading,
    messagesFailed,
    totalMessages,
    // run
    activeRun,
    runEvents,
    runProposals,
    runAfterRound,
    activeRuns,
    activeRunsFailed,
    polling,
    runError,
    // 实时事件流
    preferStreaming,
    streaming,
    liveAssistantText,
    liveAssistantRound,
    liveTools,
    streamFallback,
    streamError,
    // 派生
    orderedMessages,
    contextRatio,
    contextWarning,
    compactedCount,
    earlierCount,
    // 动作
    loadConversations,
    loadMoreConversations,
    loadArchivedConversations,
    unarchiveConversation,
    createConversation,
    renameConversation,
    setConversationStatus,
    setConversationThinking,
    setConversationModel,
    removeConversation,
    compactConversation,
    selectConversation,
    openConversation,
    loadMessages,
    loadEarlierMessages,
    refreshMessages,
    submitRun,
    cancelCurrentRun,
    abortAllRuns,
    loadActiveRuns,
    reconcileActiveRun,
    adoptRun,
    refreshRun,
    settleRun,
    setPreferStreaming,
    startStreaming,
    stopStreaming,
    startPolling,
    stopPolling,
    clearCurrent
  }
})
