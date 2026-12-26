import { beforeEach, describe, expect, it, vi } from 'vitest'
import { createPinia, setActivePinia } from 'pinia'
import { useAiConversationsStore } from './aiConversations'
import { abortAllAiRuns, registerAiAbort } from '@/api/ai/activeRuns'
import type { AiConversation, AiMessage, AiRun } from '@/../types/ai'

/**
 * 会话状态的形状与节奏。
 *
 * 重点在两处：消息按 after_seq 增量（不重拉整段历史），以及 run 的轮询
 * 在终态立刻停（没有活跃 run 就不该有常驻定时器）。
 */

const mocks = vi.hoisted(() => ({
  cancelRun: vi.fn(),
  compactConversation: vi.fn(),
  createConversation: vi.fn(),
  deleteConversation: vi.fn(),
  fetchActiveRuns: vi.fn(),
  fetchRunDetail: vi.fn(),
  getConversation: vi.fn(),
  listConversations: vi.fn(),
  listMessages: vi.fn(),
  streamRunEvents: vi.fn(),
  submitRun: vi.fn(),
  updateConversation: vi.fn()
}))

vi.mock('@/api/ai', () => mocks)

function conversation(overrides: Partial<AiConversation> = {}): AiConversation {
  return {
    oid: 'c1'.repeat(16),
    mode: 'agent',
    title: '查一下图书馆',
    model: 'gpt-4o-mini',
    status: 'active',
    tokens: { prompt: 120, completion: 30, total: 150 },
    context: { tokens: 120, limit: 32768, ratio: 0.0037 },
    compaction: { upto_seq: 0, summarized: false, degraded_at: null },
    message_count: 2,
    created_at: '2026-10-25T00:00:00',
    updated_at: '2026-10-25T01:00:00',
    ...overrides
  }
}

function message(seq: number, overrides: Partial<AiMessage> = {}): AiMessage {
  return {
    oid: `m${seq}`.repeat(16),
    seq,
    role: 'user',
    content: `第 ${seq} 条`,
    created_at: '2026-10-25T00:01:00',
    ...overrides
  }
}

async function flushAsync(): Promise<void> {
  await Promise.resolve()
  await Promise.resolve()
  await new Promise((resolve) => setTimeout(resolve, 0))
}

function run(overrides: Partial<AiRun> = {}): AiRun {
  return {
    oid: 'r1'.repeat(16),
    conversation_oid: 'c1'.repeat(16),
    status: 'running',
    model: 'gpt-4o-mini',
    stop_reason: null,
    rounds: 1,
    error_code: null,
    error_message: null,
    result_message_oid: null,
    prompt_tokens: 100,
    completion_tokens: 20,
    total_tokens: 120,
    cancel_requested: false,
    created_at: '2026-10-25T00:02:00',
    started_at: '2026-10-25T00:02:01',
    finished_at: null,
    ...overrides
  }
}

beforeEach(() => {
  setActivePinia(createPinia())
  for (const mock of Object.values(mocks)) {
    mock.mockReset()
  }
  mocks.listConversations.mockResolvedValue({
    conversations: [conversation()],
    next_cursor: null,
    size: 1
  })
  mocks.listMessages.mockResolvedValue({ messages: [message(1)], has_more: false, total: 1 })
  mocks.fetchActiveRuns.mockResolvedValue([])
  mocks.fetchRunDetail.mockResolvedValue({ run: run(), events: [], proposals: [] })
  mocks.getConversation.mockResolvedValue(conversation())
})

describe('会话列表', () => {
  it('拉列表后填充会话与游标', async () => {
    const store = useAiConversationsStore()

    await store.loadConversations()

    expect(store.conversations).toHaveLength(1)
    expect(store.currentOid).toBe('')
    expect(store.listFailed).toBe(false)
  })

  it('只留智能体会话：历史 chat 不在列表里', async () => {
    mocks.listConversations.mockResolvedValue({
      conversations: [
        conversation(),
        conversation({ oid: 'c2'.repeat(16), mode: 'chat', title: '历史对话' })
      ],
      next_cursor: null,
      size: 2
    })
    const store = useAiConversationsStore()

    await store.loadConversations()

    expect(store.conversations.map((item) => item.oid)).toEqual([conversation().oid])
  })

  it('拉列表失败时给出失败标记并清空列表', async () => {
    mocks.listConversations.mockRejectedValue(new Error('boom'))
    const store = useAiConversationsStore()

    await store.loadConversations()

    expect(store.listFailed).toBe(true)
    expect(store.conversations).toEqual([])
  })

  it('selectConversation 打开列表外会话：拉详情设为当前但不塞进列表', async () => {
    const outOid = 'o'.repeat(32)
    mocks.listConversations.mockResolvedValue({
      conversations: [],
      next_cursor: null,
      size: 0
    })
    mocks.getConversation.mockResolvedValue(conversation({ oid: outOid, title: '定时任务' }))
    mocks.listMessages.mockResolvedValue({
      messages: [message(1)],
      has_more: false,
      total: 1
    })
    const store = useAiConversationsStore()
    await store.loadConversations()

    await store.selectConversation(outOid)

    expect(mocks.getConversation).toHaveBeenCalledWith(outOid)
    expect(store.currentOid).toBe(outOid)
    expect(store.current?.title).toBe('定时任务')
    expect(store.conversations).toEqual([])
    expect(store.messages).toHaveLength(1)
  })

  it('openConversation 对取不到详情的会话返回 false，不改动当前会话', async () => {
    const missingOid = 'x'.repeat(32)
    mocks.getConversation.mockRejectedValue(new Error('404'))
    const store = useAiConversationsStore()
    await store.loadConversations()
    await store.selectConversation(conversation().oid)
    mocks.getConversation.mockClear()

    const opened = await store.openConversation(missingOid)

    expect(opened).toBe(false)
    expect(mocks.getConversation).toHaveBeenCalledWith(missingOid)
    expect(store.currentOid).toBe(conversation().oid)
  })

  it('游标翻页时追加且不重复', async () => {
    mocks.listConversations.mockResolvedValueOnce({
      conversations: [conversation()],
      next_cursor: 'cursor-1',
      size: 1
    })
    mocks.listConversations.mockResolvedValueOnce({
      conversations: [conversation(), conversation({ oid: 'c2'.repeat(16), title: '第二个' })],
      next_cursor: null,
      size: 2
    })
    const store = useAiConversationsStore()

    await store.loadConversations()
    await store.loadMoreConversations()

    expect(store.conversations).toHaveLength(2)
    expect(store.nextCursor).toBeNull()
  })

  it('新建会话插到列表最前', async () => {
    mocks.createConversation.mockResolvedValue(conversation({ oid: 'c9'.repeat(16) }))
    const store = useAiConversationsStore()
    await store.loadConversations()

    await store.createConversation('agent')

    expect(store.conversations[0]!.oid).toBe('c9'.repeat(16))
  })

  it('改名后列表里的标题跟着变', async () => {
    mocks.updateConversation.mockResolvedValue(conversation({ title: '新标题' }))
    const store = useAiConversationsStore()
    await store.loadConversations()

    await store.renameConversation(conversation().oid, '新标题')

    expect(store.conversations[0]!.title).toBe('新标题')
  })

  it('归档后从活动列表里移除', async () => {
    mocks.updateConversation.mockResolvedValue(conversation({ status: 'archived' }))
    const store = useAiConversationsStore()
    await store.loadConversations()

    await store.setConversationStatus(conversation().oid, 'archived')

    expect(store.conversations).toEqual([])
  })

  it('归档列表独立拉取，不与活动列表混存', async () => {
    mocks.listConversations.mockImplementation(
      (options: { status?: string } = {}) =>
        Promise.resolve(
          options.status === 'archived'
            ? {
                conversations: [conversation({ status: 'archived' })],
                next_cursor: null,
                size: 1
              }
            : { conversations: [conversation()], next_cursor: null, size: 1 }
        )
    )
    const store = useAiConversationsStore()
    await store.loadConversations()

    await store.loadArchivedConversations()

    expect(mocks.listConversations).toHaveBeenLastCalledWith({ status: 'archived' })
    expect(store.conversations.map((item) => item.oid)).toEqual([conversation().oid])
    expect(store.archivedConversations.map((item) => item.oid)).toEqual([conversation().oid])
    expect(store.archivedFailed).toBe(false)
  })

  it('恢复归档会话：归档列表移除，活动列表刷新回来', async () => {
    mocks.listConversations.mockImplementation(
      (options: { status?: string } = {}) =>
        Promise.resolve(
          options.status === 'archived'
            ? {
                conversations: [conversation({ status: 'archived' })],
                next_cursor: null,
                size: 1
              }
            : { conversations: [conversation()], next_cursor: null, size: 1 }
        )
    )
    mocks.updateConversation.mockResolvedValue(conversation({ status: 'active' }))
    const store = useAiConversationsStore()
    await store.loadConversations()
    await store.loadArchivedConversations()

    await store.unarchiveConversation(conversation().oid)

    expect(mocks.updateConversation).toHaveBeenCalledWith(conversation().oid, { status: 'active' })
    expect(store.archivedConversations).toEqual([])
    expect(store.conversations.map((item) => item.oid)).toEqual([conversation().oid])
  })

  it('归档列表拉取失败时给出失败标记并清空', async () => {
    mocks.listConversations.mockRejectedValue(new Error('boom'))
    const store = useAiConversationsStore()

    await store.loadArchivedConversations()

    expect(store.archivedFailed).toBe(true)
    expect(store.archivedConversations).toEqual([])
  })

  it('删除当前会话时把当前状态一并清掉', async () => {
    mocks.deleteConversation.mockResolvedValue({ deleted: true, messages: 1, runs: 0 })
    const store = useAiConversationsStore()
    await store.loadConversations()
    await store.selectConversation(conversation().oid)

    await store.removeConversation(conversation().oid)

    expect(store.currentOid).toBe('')
    expect(store.messages).toEqual([])
  })
})

describe('消息增量', () => {
  it('切会话时拉消息并设当前会话', async () => {
    const store = useAiConversationsStore()
    await store.loadConversations()

    await store.selectConversation(conversation().oid)

    expect(store.current?.oid).toBe(conversation().oid)
    expect(store.messages).toHaveLength(1)
    expect(mocks.listMessages).toHaveBeenCalledWith(conversation().oid, {
      afterSeq: 0,
      limit: 50
    })
  })

  it('同一个会话不重复拉', async () => {
    const store = useAiConversationsStore()
    await store.loadConversations()
    await store.selectConversation(conversation().oid)
    const calls = mocks.listMessages.mock.calls.length

    await store.selectConversation(conversation().oid)

    expect(mocks.listMessages.mock.calls.length).toBe(calls)
  })

  it('长会话切到尾部窗口：先知道总数，再按 after_seq 取尾部', async () => {
    mocks.listMessages.mockResolvedValueOnce({
      messages: [message(1), message(2)],
      has_more: true,
      total: 120
    })
    mocks.listMessages.mockResolvedValueOnce({
      messages: [message(118), message(119), message(120)],
      has_more: false,
      total: 120
    })
    const store = useAiConversationsStore()
    await store.loadConversations()

    await store.selectConversation(conversation().oid)

    expect(mocks.listMessages).toHaveBeenNthCalledWith(2, conversation().oid, {
      afterSeq: 118,
      limit: 50
    })
    expect(store.orderedMessages.map((item) => item.seq)).toEqual([118, 119, 120])
    expect(store.earlierCount).toBe(117)
  })

  it('往上翻：把窗口前面那一段也加载进来', async () => {
    mocks.listMessages.mockResolvedValueOnce({
      messages: [message(1)],
      has_more: true,
      total: 120
    })
    mocks.listMessages.mockResolvedValueOnce({
      messages: [message(119), message(120)],
      has_more: false,
      total: 120
    })
    mocks.listMessages.mockResolvedValueOnce({
      messages: [message(69), message(70)],
      has_more: false,
      total: 120
    })
    const store = useAiConversationsStore()
    await store.loadConversations()
    await store.selectConversation(conversation().oid)

    await store.loadEarlierMessages()

    // 窗口起点是 119，往前翻就是拿更小的 after_seq 再要一页。
    expect(mocks.listMessages).toHaveBeenNthCalledWith(3, conversation().oid, {
      afterSeq: 69,
      limit: 50
    })
    expect(store.orderedMessages.map((item) => item.seq)).toEqual([69, 70, 119, 120])
  })

  it('增量刷新只带最新的 seq，不重拉整段历史', async () => {
    mocks.listMessages.mockResolvedValueOnce({
      messages: [message(1), message(2)],
      has_more: false,
      total: 2
    })
    const store = useAiConversationsStore()
    await store.loadConversations()
    await store.selectConversation(conversation().oid)
    mocks.listMessages.mockClear()

    await store.refreshMessages()

    expect(mocks.listMessages).toHaveBeenCalledWith(conversation().oid, {
      afterSeq: 2,
      limit: 50
    })
  })
})

describe('后台执行', () => {
  it('提交后立刻进入运行态并开始轮询', async () => {
    mocks.submitRun.mockResolvedValue({
      run_id: 'r1'.repeat(16),
      message_oid: 'm1'.repeat(16),
      status: 'queued'
    })
    const store = useAiConversationsStore()
    await store.loadConversations()
    await store.selectConversation(conversation().oid)

    await store.submitRun(conversation().oid, '查一下')

    expect(store.activeRun?.status).toBe('queued')
    expect(store.polling).toBe(true)
    expect(mocks.submitRun).toHaveBeenCalledWith(
      conversation().oid,
      '查一下',
      expect.anything()
    )
  })

  it('轮询到终态就停：不再发请求', async () => {
    vi.useFakeTimers()
    try {
      mocks.submitRun.mockResolvedValue({
        run_id: 'r1'.repeat(16),
        message_oid: 'm1'.repeat(16),
        status: 'queued'
      })
      mocks.fetchRunDetail.mockResolvedValue({
        run: run({ status: 'succeeded', stop_reason: 'completed' }),
        events: [],
        proposals: []
      })
      const store = useAiConversationsStore()
      await store.loadConversations()
      await store.selectConversation(conversation().oid)
      await store.submitRun(conversation().oid, '查一下')
      const calls = mocks.fetchRunDetail.mock.calls.length

      await vi.advanceTimersByTimeAsync(1500)
      await vi.advanceTimersByTimeAsync(5000)

      expect(mocks.fetchRunDetail.mock.calls.length).toBe(calls + 1)
      expect(store.polling).toBe(false)
    } finally {
      vi.useRealTimers()
    }
  })

  it('长 run 超过 60 秒后轮询退避到上限，但仍在跑', async () => {
    vi.useFakeTimers()
    try {
      mocks.submitRun.mockResolvedValue({
        run_id: 'r1'.repeat(16),
        message_oid: 'm1'.repeat(16),
        status: 'queued'
      })
      const store = useAiConversationsStore()
      await store.loadConversations()
      await store.selectConversation(conversation().oid)
      await store.submitRun(conversation().oid, '查一下')

      await vi.advanceTimersByTimeAsync(60_000)
      expect(store.polling).toBe(true)
      mocks.fetchRunDetail.mockClear()

      // 退避到 5 秒后，一个 5 秒窗口最多触发两次；关键是不要再按 2 秒轮询。
      await vi.advanceTimersByTimeAsync(5_000)
      const polls = mocks.fetchRunDetail.mock.calls.length
      expect(polls).toBeGreaterThanOrEqual(1)
      expect(polls).toBeLessThanOrEqual(2)
      expect(store.polling).toBe(true)
    } finally {
      vi.useRealTimers()
    }
  })

  it('页面不可见时轮询降到 5 秒', async () => {
    vi.useFakeTimers()
    const hidden = vi.spyOn(document, 'hidden', 'get').mockReturnValue(true)
    try {
      const store = useAiConversationsStore()
      await store.loadConversations()
      await store.selectConversation(conversation().oid)
      mocks.fetchRunDetail.mockClear()

      store.startPolling('r1'.repeat(16))
      await vi.advanceTimersByTimeAsync(1500)
      expect(mocks.fetchRunDetail).not.toHaveBeenCalled()

      await vi.advanceTimersByTimeAsync(3500)
      expect(mocks.fetchRunDetail).toHaveBeenCalledTimes(1)
    } finally {
      hidden.mockRestore()
      vi.useRealTimers()
    }
  })

  it('增量事件按去重键合并，展开态不被冲掉', async () => {
    const event = {
      round_no: 1,
      tool_name: 'fs_list',
      tool_kind: 'read' as const,
      args_summary: null,
      result_summary: '3 个文件',
      status: 'executed' as const
    }
    mocks.fetchRunDetail.mockResolvedValue({ run: run(), events: [event], proposals: [] })
    const store = useAiConversationsStore()
    await store.loadConversations()
    await store.selectConversation(conversation().oid)

    await store.refreshRun('r1'.repeat(16))
    await store.refreshRun('r1'.repeat(16))

    expect(store.runEvents).toHaveLength(1)
  })

  it('进入页面先问一次活跃 run：有就接管', async () => {
    mocks.fetchActiveRuns.mockResolvedValue([run({ status: 'running' })])
    const store = useAiConversationsStore()

    const runs = await store.loadActiveRuns()

    expect(runs).toHaveLength(1)
    await store.adoptRun(runs[0]!)
    expect(store.activeRun?.oid).toBe('r1'.repeat(16))
    expect(store.polling).toBe(true)
  })

  it('中止：调取消接口', async () => {
    mocks.cancelRun.mockResolvedValue({ status: 'cancelled' })
    mocks.submitRun.mockResolvedValue({
      run_id: 'r1'.repeat(16),
      message_oid: 'm1'.repeat(16),
      status: 'queued'
    })
    const store = useAiConversationsStore()
    await store.loadConversations()
    await store.selectConversation(conversation().oid)
    await store.submitRun(conversation().oid, '查一下')

    await store.cancelCurrentRun()

    expect(mocks.cancelRun).toHaveBeenCalledWith('r1'.repeat(16))
  })

  it('提交失败：轮询停掉、run 复位、错误留给调用方，不留下「执行中」假态', async () => {
    mocks.submitRun.mockResolvedValueOnce({
      run_id: 'r1'.repeat(16),
      message_oid: 'm1'.repeat(16),
      status: 'queued'
    })
    const store = useAiConversationsStore()
    await store.loadConversations()
    await store.selectConversation(conversation().oid)
    await store.submitRun(conversation().oid, '查一下')
    expect(store.polling).toBe(true)

    const failure = Object.assign(new Error('AI_RUN_CONFLICT'), {
      status: 409,
      code: 'AI_RUN_CONFLICT'
    })
    mocks.submitRun.mockRejectedValueOnce(failure)

    await expect(store.submitRun(conversation().oid, '再查一下')).rejects.toBe(failure)

    expect(store.activeRun).toBeNull()
    expect(store.polling).toBe(false)
    expect(store.runEvents).toEqual([])
    expect(store.runError).toBe(failure)
    // 已落库的消息不受影响。
    expect(store.orderedMessages.map((item) => item.seq)).toEqual([1])
  })

  it('abortAllRuns：停轮询 + 复位 run + 中止在途流，已落库消息保留', async () => {
    mocks.submitRun.mockResolvedValue({
      run_id: 'r1'.repeat(16),
      message_oid: 'm1'.repeat(16),
      status: 'queued'
    })
    const store = useAiConversationsStore()
    await store.loadConversations()
    await store.selectConversation(conversation().oid)
    await store.submitRun(conversation().oid, '查一下')
    expect(store.polling).toBe(true)
    expect(store.activeRun?.oid).toBe('r1'.repeat(16))

    const aborted: Array<string | undefined> = []
    const off = registerAiAbort((reason) => aborted.push(reason))
    try {
      store.abortAllRuns('banned')
    } finally {
      off()
    }

    expect(aborted).toEqual(['banned'])
    expect(store.polling).toBe(false)
    expect(store.activeRun).toBeNull()
    // 消息是服务端的既成事实：中止执行不清消息。
    expect(store.orderedMessages.map((item) => item.seq)).toEqual([1])
    // 中止后再调用一次也不抛错（幂等）。
    expect(() => store.abortAllRuns()).not.toThrow()
  })

  it('abortAllRuns 之后不会再重排轮询（封禁不该继续刷必定失败的请求）', async () => {
    vi.useFakeTimers()
    try {
      mocks.submitRun.mockResolvedValue({
        run_id: 'r1'.repeat(16),
        message_oid: 'm1'.repeat(16),
        status: 'queued'
      })
      const store = useAiConversationsStore()
      await store.loadConversations()
      await store.selectConversation(conversation().oid)
      await store.submitRun(conversation().oid, '查一下')
      const calls = mocks.fetchRunDetail.mock.calls.length

      store.abortAllRuns('banned')
      await vi.advanceTimersByTimeAsync(1500)
      await vi.advanceTimersByTimeAsync(5000)

      expect(mocks.fetchRunDetail.mock.calls.length).toBe(calls)
      expect(store.polling).toBe(false)
      expect(store.activeRun).toBeNull()
    } finally {
      vi.useRealTimers()
    }
  })
})

describe('派生状态', () => {
  it('上下文比例按 token / limit 算，80% 起警示', async () => {
    mocks.listConversations.mockResolvedValue({
      conversations: [
        conversation({
          context: { tokens: 300, limit: 1000, ratio: 0.3 }
        })
      ],
      next_cursor: null,
      size: 1
    })
    const store = useAiConversationsStore()
    await store.loadConversations()
    await store.selectConversation(conversation().oid)

    expect(store.contextRatio).toBeCloseTo(0.3)
    expect(store.contextWarning).toBe(false)

    // 80% 就是阈值：刚好到线就警示（服务端在这一档自动压缩）。
    store.current = conversation({ context: { tokens: 800, limit: 1000, ratio: 0.8 } })
    expect(store.contextWarning).toBe(true)

    store.current = conversation({ context: { tokens: 790, limit: 1000, ratio: 0.79 } })
    expect(store.contextWarning).toBe(false)
  })

  it('压缩点条数来自会话的 upto_seq', async () => {
    mocks.listConversations.mockResolvedValue({
      conversations: [
        conversation({ compaction: { upto_seq: 12, summarized: true, degraded_at: null } })
      ],
      next_cursor: null,
      size: 1
    })
    const store = useAiConversationsStore()
    await store.loadConversations()
    await store.selectConversation(conversation().oid)

    expect(store.compactedCount).toBe(12)
  })
})

describe('手动压缩上下文', () => {
  it('compacted=true：重拉会话详情，进度条按后端口径回落', async () => {
    mocks.compactConversation.mockResolvedValue({
      compacted: true,
      upto_seq: 8,
      tokens_before: 900,
      tokens_after: 200,
      degraded: false,
      reason: null
    })
    mocks.getConversation.mockResolvedValue(
      conversation({
        context: { tokens: 200, limit: 1000, ratio: 0.2 },
        compaction: { upto_seq: 8, summarized: true, degraded_at: null }
      })
    )
    const store = useAiConversationsStore()
    await store.loadConversations()
    await store.selectConversation(conversation().oid)

    const result = await store.compactConversation(conversation().oid)

    expect(mocks.compactConversation).toHaveBeenCalledWith(conversation().oid)
    expect(mocks.getConversation).toHaveBeenCalledWith(conversation().oid)
    expect(result.compacted).toBe(true)
    expect(store.current?.context.tokens).toBe(200)
    expect(store.contextRatio).toBeCloseTo(0.2)
    expect(store.contextWarning).toBe(false)
    expect(store.compactedCount).toBe(8)
  })

  it('compacted=false：不刷新详情，原样把原因交回调用方', async () => {
    mocks.compactConversation.mockResolvedValue({
      compacted: false,
      upto_seq: null,
      tokens_before: 120,
      tokens_after: 120,
      degraded: false,
      reason: 'nothing_to_compact'
    })
    const store = useAiConversationsStore()
    await store.loadConversations()
    await store.selectConversation(conversation().oid)
    mocks.getConversation.mockClear()

    const result = await store.compactConversation(conversation().oid)

    expect(mocks.getConversation).not.toHaveBeenCalled()
    expect(result.compacted).toBe(false)
    expect(result.reason).toBe('nothing_to_compact')
    expect(store.current?.context.tokens).toBe(120)
  })

  it('失败：把错误抛给调用方，当前会话不动', async () => {
    mocks.compactConversation.mockRejectedValue(new Error('boom'))
    const store = useAiConversationsStore()
    await store.loadConversations()
    await store.selectConversation(conversation().oid)
    mocks.getConversation.mockClear()

    await expect(store.compactConversation(conversation().oid)).rejects.toThrow('boom')

    expect(mocks.getConversation).not.toHaveBeenCalled()
    expect(store.current?.context.tokens).toBe(120)
  })

  it('409 有活跃 run：冲突原样传播，不吞成「无内容可压」', async () => {
    const conflict = Object.assign(new Error('AI_RUN_CONFLICT'), {
      status: 409,
      code: 'AI_RUN_CONFLICT'
    })
    mocks.compactConversation.mockRejectedValue(conflict)
    const store = useAiConversationsStore()
    await store.loadConversations()
    await store.selectConversation(conversation().oid)

    await expect(store.compactConversation(conversation().oid)).rejects.toMatchObject({
      status: 409,
      code: 'AI_RUN_CONFLICT'
    })
  })
})

describe('模型锁定与思考强度', () => {
  it('建会话时把预选模型一起提交', async () => {
    mocks.createConversation.mockResolvedValue(conversation({ oid: 'c9'.repeat(16) }))
    const store = useAiConversationsStore()
    await store.loadConversations()

    await store.createConversation('agent', 'gpt-4o-mini')

    expect(mocks.createConversation).toHaveBeenCalledWith('agent', undefined, 'gpt-4o-mini')
  })

  it('空会话换模型：PATCH model 并同步当前会话', async () => {
    mocks.updateConversation.mockResolvedValue(conversation({ model: 'gpt-4.1' }))
    const store = useAiConversationsStore()
    await store.loadConversations()
    await store.selectConversation(conversation().oid)

    await store.setConversationModel(conversation().oid, 'gpt-4.1')

    expect(mocks.updateConversation).toHaveBeenCalledWith(conversation().oid, {
      model: 'gpt-4.1'
    })
    expect(store.current?.model).toBe('gpt-4.1')
    expect(store.conversations[0]!.model).toBe('gpt-4.1')
  })

  it('换模型失败（有消息后 409）：本地先乐观改，失败回滚成旧值', async () => {
    mocks.updateConversation.mockRejectedValue(new Error('AI_CONVERSATION_MODEL_LOCKED'))
    const store = useAiConversationsStore()
    await store.loadConversations()
    await store.selectConversation(conversation().oid)

    await expect(store.setConversationModel(conversation().oid, 'gpt-4.1')).rejects.toThrow(
      'AI_CONVERSATION_MODEL_LOCKED'
    )

    expect(store.current?.model).toBe('gpt-4o-mini')
    expect(store.conversations[0]!.model).toBe('gpt-4o-mini')
  })

  it('改思考强度：PATCH 会话并同步当前值', async () => {
    mocks.updateConversation.mockResolvedValue(conversation({ thinking: 'medium' }))
    const store = useAiConversationsStore()
    await store.loadConversations()
    await store.selectConversation(conversation().oid)

    await store.setConversationThinking(conversation().oid, 'medium')

    expect(mocks.updateConversation).toHaveBeenCalledWith(conversation().oid, {
      thinking: 'medium'
    })
    expect(store.current?.thinking).toBe('medium')
  })

  it('默认档传 null', async () => {
    mocks.updateConversation.mockResolvedValue(conversation({ thinking: null }))
    const store = useAiConversationsStore()
    await store.loadConversations()
    await store.selectConversation(conversation().oid)

    await store.setConversationThinking(conversation().oid, null)

    expect(mocks.updateConversation).toHaveBeenCalledWith(conversation().oid, { thinking: null })
  })
})

describe('回复及时同步', () => {
  it('轮询带上 since_msg_seq：增量消息按 seq 追加并去重', async () => {
    vi.useFakeTimers()
    try {
      mocks.submitRun.mockResolvedValue({
        run_id: run().oid,
        message_oid: 'm1'.repeat(16),
        status: 'queued'
      })
      mocks.fetchRunDetail.mockResolvedValue({
        run: run(),
        events: [],
        proposals: [],
        messages: [message(2, { role: 'assistant', content: '第一轮结论' })]
      })
      const store = useAiConversationsStore()
      await store.loadConversations()
      await store.selectConversation(conversation().oid)
      await store.submitRun(conversation().oid, '查一下')

      await vi.advanceTimersByTimeAsync(1500)

      expect(mocks.fetchRunDetail).toHaveBeenCalledWith(run().oid, 0, 1)
      expect(store.orderedMessages.map((item) => item.seq)).toEqual([1, 2])
      expect(store.orderedMessages[1]!.content).toBe('第一轮结论')

      // 后端重复返回同一条（或下一次轮询又携带它）不会再次插入。
      await store.refreshRun(run().oid)
      expect(mocks.fetchRunDetail).toHaveBeenLastCalledWith(run().oid, 1, 2)
      expect(store.orderedMessages.map((item) => item.seq)).toEqual([1, 2])
    } finally {
      vi.useRealTimers()
    }
  })

  it('终态后仍补一次消息增量做兜底', async () => {
    vi.useFakeTimers()
    try {
      mocks.submitRun.mockResolvedValue({
        run_id: run().oid,
        message_oid: 'm1'.repeat(16),
        status: 'queued'
      })
      mocks.fetchRunDetail.mockResolvedValue({
        run: run({ status: 'succeeded', stop_reason: 'completed' }),
        events: [],
        proposals: [],
        messages: []
      })
      mocks.listMessages.mockResolvedValueOnce({
        messages: [message(1)],
        has_more: false,
        total: 1
      })
      mocks.listMessages.mockResolvedValue({
        messages: [message(1), message(2, { role: 'assistant', content: '跑完了' })],
        has_more: false,
        total: 2
      })
      const store = useAiConversationsStore()
      await store.loadConversations()
      await store.selectConversation(conversation().oid)
      await store.submitRun(conversation().oid, '查一下')
      mocks.listMessages.mockClear()

      await vi.advanceTimersByTimeAsync(1500)

      expect(store.polling).toBe(false)
      expect(mocks.listMessages).toHaveBeenCalledWith(conversation().oid, {
        afterSeq: 1,
        limit: 50
      })
      expect(store.orderedMessages.map((item) => item.seq)).toEqual([1, 2])
    } finally {
      vi.useRealTimers()
    }
  })

  it('轮询合并时 reasoning 原样保留：不因合并丢字段', async () => {
    vi.useFakeTimers()
    try {
      mocks.submitRun.mockResolvedValue({
        run_id: run().oid,
        message_oid: 'm1'.repeat(16),
        status: 'queued'
      })
      mocks.fetchRunDetail.mockResolvedValue({
        run: run(),
        events: [],
        proposals: [],
        messages: [
          message(2, {
            role: 'assistant',
            content: '结论',
            reasoning: '先看用户角色'
          })
        ]
      })
      const store = useAiConversationsStore()
      await store.loadConversations()
      await store.selectConversation(conversation().oid)
      await store.submitRun(conversation().oid, '查一下')

      await vi.advanceTimersByTimeAsync(1500)

      const assistant = store.orderedMessages.find((item) => item.seq === 2)
      expect(assistant?.reasoning).toBe('先看用户角色')
    } finally {
      vi.useRealTimers()
    }
  })

  it('快速切换会话时丢弃过期响应，不覆盖新会话消息', async () => {
    let resolveA: (page: { messages: AiMessage[]; has_more: boolean; total: number }) => void =
      () => undefined
    const convA = conversation({ oid: 'a'.repeat(32) })
    const convB = conversation({ oid: 'b'.repeat(32) })
    mocks.listConversations.mockResolvedValue({
      conversations: [convA, convB],
      next_cursor: null,
      size: 2
    })
    mocks.listMessages.mockImplementation((oid: string) => {
      if (oid === convA.oid) {
        return new Promise((resolve) => {
          resolveA = resolve
        })
      }
      return Promise.resolve({
        messages: [message(1, { content: 'from B' })],
        has_more: false,
        total: 1
      })
    })

    const store = useAiConversationsStore()
    await store.loadConversations()

    const firstSelect = store.selectConversation(convA.oid)
    await store.selectConversation(convB.oid)
    resolveA({
      messages: [message(1, { content: 'stale A' })],
      has_more: false,
      total: 1
    })
    await firstSelect

    expect(store.currentOid).toBe(convB.oid)
    expect(store.messages.map((item) => item.content)).toEqual(['from B'])
    expect(store.messagesLoading).toBe(false)
  })

  it('loadEarlierMessages 持有 loading 锁以防止并发重复请求', async () => {
    let resolveEarlier: (page: { messages: AiMessage[]; has_more: boolean; total: number }) => void =
      () => undefined
    const conv = conversation()
    mocks.listConversations.mockResolvedValue({
      conversations: [conv],
      next_cursor: null,
      size: 1
    })
    mocks.listMessages
      .mockResolvedValueOnce({
        messages: [message(55)],
        has_more: false,
        total: 60
      })
      .mockResolvedValueOnce({
        messages: [message(60)],
        has_more: false,
        total: 60
      })
      .mockImplementationOnce(
        () =>
          new Promise((resolve) => {
            resolveEarlier = resolve
          })
      )

    const store = useAiConversationsStore()
    await store.loadConversations()
    await store.selectConversation(conv.oid)
    mocks.listMessages.mockClear()

    const p1 = store.loadEarlierMessages()
    expect(store.messagesLoading).toBe(true)
    const p2 = store.loadEarlierMessages()
    expect(mocks.listMessages).toHaveBeenCalledTimes(1)

    resolveEarlier({ messages: [message(10)], has_more: false, total: 60 })
    await Promise.all([p1, p2])
    expect(store.messagesLoading).toBe(false)
    expect(store.orderedMessages.map((item) => item.seq)).toEqual([10, 60])
  })

  it('clearCurrent 立即复位加载态且忽略随后落定的过期 loadMessages 响应', async () => {
    let resolveLoad: (page: { messages: AiMessage[]; has_more: boolean; total: number }) => void =
      () => undefined
    const conv = conversation()
    mocks.listConversations.mockResolvedValue({
      conversations: [conv],
      next_cursor: null,
      size: 1
    })
    mocks.listMessages.mockImplementationOnce(
      () =>
        new Promise((resolve) => {
          resolveLoad = resolve
        })
    )

    const store = useAiConversationsStore()
    await store.loadConversations()

    const pendingSelect = store.selectConversation(conv.oid)
    expect(store.messagesLoading).toBe(true)

    store.clearCurrent()
    expect(store.messagesLoading).toBe(false)
    expect(store.messagesFailed).toBe(false)
    expect(store.currentOid).toBe('')

    resolveLoad({ messages: [message(1)], has_more: false, total: 1 })
    await pendingSelect

    expect(store.messagesLoading).toBe(false)
    expect(store.messagesFailed).toBe(false)
    expect(store.messages).toEqual([])
  })

  it('submitRun 因切换会话失活后，切回原会话可自动恢复该 run 的轮询', async () => {
    vi.useFakeTimers()
    try {
      let resolveSubmitA: (val: { run_id: string; message_oid: string; status: 'queued' }) => void =
        () => undefined
      const convA = conversation({ oid: 'a'.repeat(32) })
      const convB = conversation({ oid: 'b'.repeat(32) })
      mocks.listConversations.mockResolvedValue({
        conversations: [convA, convB],
        next_cursor: null,
        size: 2
      })
      mocks.listMessages.mockImplementation((oid: string) =>
        Promise.resolve({
          messages: [message(1, { content: oid === convA.oid ? 'A1' : 'B1' })],
          has_more: false,
          total: 1
        })
      )
      mocks.submitRun.mockImplementationOnce(
        () =>
          new Promise((resolve) => {
            resolveSubmitA = resolve
          })
      )
      mocks.fetchRunDetail.mockResolvedValue({
        run: run({ oid: 'rA'.repeat(16), conversation_oid: convA.oid, status: 'running', rounds: 1 }),
        events: [],
        proposals: [],
        messages: []
      })

      const store = useAiConversationsStore()
      await store.loadConversations()
      await store.selectConversation(convA.oid)

      const submitting = store.submitRun(convA.oid, '提问A')
      await store.selectConversation(convB.oid)

      resolveSubmitA({ run_id: 'rA'.repeat(16), message_oid: 'mA'.repeat(16), status: 'queued' })
      await submitting

      expect(store.currentOid).toBe(convB.oid)
      expect(store.activeRun).toBeNull()
      expect(store.polling).toBe(false)

      await store.selectConversation(convA.oid)
      expect(store.currentOid).toBe(convA.oid)
      expect(mocks.fetchRunDetail).toHaveBeenCalledWith('rA'.repeat(16), 0, 1)
      expect(store.activeRun?.oid).toBe('rA'.repeat(16))
      expect(store.polling).toBe(true)

      store.stopPolling()
    } finally {
      vi.useRealTimers()
    }
  })
})

describe('SSE 终态收敛与全局中止', () => {
  it('收到 terminal 但流未发 [DONE]（completed=false）：先补拉消息再清 live', async () => {
    mocks.submitRun.mockResolvedValue({
      run_id: run().oid,
      message_oid: 'm2'.repeat(16),
      status: 'queued'
    })
    mocks.streamRunEvents.mockImplementation(
      async (
        runId: string,
        handlers: {
          onAssistant?: (frame: Record<string, unknown>) => void
          onTerminal?: (frame: Record<string, unknown>) => void
        }
      ) => {
        handlers.onAssistant?.({
          type: 'assistant',
          seq: 1,
          run_id: runId,
          round_no: 1,
          stream_key: `${runId}:1`,
          content: '半截回答'
        })
        handlers.onTerminal?.({
          type: 'terminal',
          seq: 2,
          run_id: runId,
          status: 'succeeded',
          stop_reason: 'completed',
          error_code: null
        })
        return { completed: false, error: null, requestId: null }
      }
    )
    const store = useAiConversationsStore()
    await store.loadConversations()
    await store.selectConversation(conversation().oid)
    mocks.listMessages.mockResolvedValueOnce({
      messages: [message(1), message(2, { role: 'assistant', content: '完整回答' })],
      has_more: false,
      total: 2
    })

    await store.submitRun(conversation().oid, '查一下', { streaming: true })
    await flushAsync()

    expect(store.activeRun?.status).toBe('succeeded')
    expect(store.streaming).toBe(false)
    expect(store.orderedMessages.map((item) => item.seq)).toEqual([1, 2])
    expect(store.liveAssistantText).toBe('')
    expect(store.liveTools).toEqual([])
  })

  it('只有 [DONE] 没有 terminal：不当作完成，回退轮询', async () => {
    mocks.submitRun.mockResolvedValue({
      run_id: run().oid,
      message_oid: 'm2'.repeat(16),
      status: 'queued'
    })
    mocks.streamRunEvents.mockResolvedValue({ completed: false, error: null, requestId: null })
    const store = useAiConversationsStore()
    await store.loadConversations()
    await store.selectConversation(conversation().oid)

    await store.submitRun(conversation().oid, '查一下', { streaming: true })
    await flushAsync()

    expect(store.streaming).toBe(false)
    expect(store.polling).toBe(true)
    expect(store.activeRun?.status).toBe('queued')
    store.stopPolling()
  })

  it('refreshMessages 失败时不清 live 文本', async () => {
    mocks.submitRun.mockResolvedValue({
      run_id: run().oid,
      message_oid: 'm2'.repeat(16),
      status: 'queued'
    })
    mocks.streamRunEvents.mockImplementation(
      async (
        runId: string,
        handlers: {
          onAssistant?: (frame: Record<string, unknown>) => void
          onTerminal?: (frame: Record<string, unknown>) => void
        }
      ) => {
        handlers.onAssistant?.({
          type: 'assistant',
          seq: 1,
          run_id: runId,
          round_no: 1,
          stream_key: `${runId}:1`,
          content: '最后一段'
        })
        handlers.onTerminal?.({
          type: 'terminal',
          seq: 2,
          run_id: runId,
          status: 'succeeded',
          stop_reason: 'completed',
          error_code: null
        })
        return { completed: false, error: null, requestId: null }
      }
    )
    const store = useAiConversationsStore()
    await store.loadConversations()
    await store.selectConversation(conversation().oid)
    mocks.listMessages.mockRejectedValueOnce(new Error('network down'))

    await store.submitRun(conversation().oid, '查一下', { streaming: true })
    await flushAsync()

    expect(store.streaming).toBe(false)
    expect(store.activeRun?.status).toBe('succeeded')
    expect(store.liveAssistantText).toBe('最后一段')
  })

  it('外部全局中止（封禁扇出）：停流、复位 run，不留 streaming/live 残留', async () => {
    let finishStream: (value: {
      completed: boolean
      error: null
      requestId: null
    }) => void = () => undefined
    mocks.submitRun.mockResolvedValue({
      run_id: run().oid,
      message_oid: 'm2'.repeat(16),
      status: 'queued'
    })
    mocks.streamRunEvents.mockImplementation(
      async (runId: string, handlers: { onAssistant?: (frame: Record<string, unknown>) => void }) => {
        handlers.onAssistant?.({
          type: 'assistant',
          seq: 1,
          run_id: runId,
          round_no: 1,
          stream_key: `${runId}:1`,
          content: '流式中'
        })
        return await new Promise((resolve) => {
          finishStream = resolve
        })
      }
    )
    const store = useAiConversationsStore()
    await store.loadConversations()
    await store.selectConversation(conversation().oid)

    await store.submitRun(conversation().oid, '查一下', { streaming: true })
    await flushAsync()
    expect(store.streaming).toBe(true)
    expect(store.liveAssistantText).toBe('流式中')

    abortAllAiRuns('banned')
    await flushAsync()

    expect(store.streaming).toBe(false)
    expect(store.polling).toBe(false)
    expect(store.activeRun).toBeNull()
    expect(store.liveAssistantText).toBe('')

    finishStream({ completed: false, error: null, requestId: null })
    await flushAsync()
    expect(store.polling).toBe(false)
    expect(store.activeRun).toBeNull()
  })

  it('流内 USER_BANNED：停止流式并复位状态', async () => {
    mocks.submitRun.mockResolvedValue({
      run_id: run().oid,
      message_oid: 'm2'.repeat(16),
      status: 'queued'
    })
    mocks.streamRunEvents.mockImplementation(
      async (
        runId: string,
        handlers: { onError?: (frame: Record<string, unknown>) => void }
      ) => {
        const frame = {
          type: 'error',
          seq: 1,
          run_id: runId,
          code: 'USER_BANNED'
        }
        handlers.onError?.(frame)
        return { completed: false, error: frame, requestId: null }
      }
    )
    const store = useAiConversationsStore()
    await store.loadConversations()
    await store.selectConversation(conversation().oid)

    await store.submitRun(conversation().oid, '查一下', { streaming: true })
    await flushAsync()

    expect(store.streaming).toBe(false)
    expect(store.polling).toBe(false)
    expect(store.activeRun).toBeNull()
    expect(store.liveAssistantText).toBe('')
  })
})

describe('返回页面后的活跃 run 对账', () => {
  it('本地 activeRun 非终态但不在活跃列表：复位并补拉消息', async () => {
    mocks.submitRun.mockResolvedValue({
      run_id: run().oid,
      message_oid: 'm2'.repeat(16),
      status: 'queued'
    })
    const store = useAiConversationsStore()
    await store.loadConversations()
    await store.selectConversation(conversation().oid)
    await store.submitRun(conversation().oid, '查一下')
    store.stopPolling()
    mocks.listMessages.mockClear()
    mocks.listMessages.mockResolvedValue({
      messages: [message(1), message(2, { role: 'assistant', content: '跑完了' })],
      has_more: false,
      total: 2
    })

    await store.reconcileActiveRun([], false)

    expect(store.activeRun).toBeNull()
    expect(store.polling).toBe(false)
    expect(mocks.listMessages).toHaveBeenCalledWith(conversation().oid, {
      afterSeq: 1,
      limit: 50
    })
    expect(store.orderedMessages.map((item) => item.seq)).toEqual([1, 2])
  })

  it('本地 activeRun 已终态：清 live 并补拉消息', async () => {
    const store = useAiConversationsStore()
    await store.loadConversations()
    await store.selectConversation(conversation().oid)
    store.activeRun = run({ status: 'succeeded', stop_reason: 'completed' })
    store.liveAssistantText = '最后一段'
    mocks.listMessages.mockClear()
    mocks.listMessages.mockResolvedValue({
      messages: [message(1), message(2, { role: 'assistant', content: '完整' })],
      has_more: false,
      total: 2
    })

    await store.reconcileActiveRun([], false)

    expect(store.activeRun?.status).toBe('succeeded')
    expect(store.liveAssistantText).toBe('')
    expect(mocks.listMessages).toHaveBeenCalled()
  })

  it('loadActiveRuns 失败时不要误清本地 activeRun', async () => {
    const store = useAiConversationsStore()
    await store.loadConversations()
    await store.selectConversation(conversation().oid)
    store.activeRun = run({ status: 'running' })
    mocks.listMessages.mockClear()

    await store.reconcileActiveRun([], true)

    expect(store.activeRun?.status).toBe('running')
    expect(mocks.listMessages).not.toHaveBeenCalled()
  })

  it('loadActiveRuns 失败会置失败标记，成功后清掉', async () => {
    mocks.fetchActiveRuns.mockRejectedValueOnce(new Error('boom'))
    const store = useAiConversationsStore()
    await store.loadActiveRuns()
    expect(store.activeRunsFailed).toBe(true)

    mocks.fetchActiveRuns.mockResolvedValueOnce([])
    await store.loadActiveRuns()
    expect(store.activeRunsFailed).toBe(false)
  })

  it('adoptRun 接管列表外会话：会话补进列表，current 不为空', async () => {
    const outOid = 'out'.repeat(16)
    mocks.listConversations.mockResolvedValue({
      conversations: [],
      next_cursor: null,
      size: 0
    })
    mocks.getConversation.mockResolvedValue(conversation({ oid: outOid }))
    const store = useAiConversationsStore()
    await store.loadConversations()

    await store.adoptRun(run({ conversation_oid: outOid }))

    expect(store.currentOid).toBe(outOid)
    expect(store.current?.oid).toBe(outOid)
    expect(store.conversations.some((item) => item.oid === outOid)).toBe(true)
    store.stopPolling()
  })
})

describe('工具帧合并与事件/提案 upsert', () => {
  it('后续工具帧的 null 字段不覆盖已有工具名/类型/参数摘要', async () => {
    mocks.submitRun.mockResolvedValue({
      run_id: run().oid,
      message_oid: 'm2'.repeat(16),
      status: 'queued'
    })
    mocks.streamRunEvents.mockImplementation(
      async (
        runId: string,
        handlers: { onTool?: (frame: Record<string, unknown>) => void }
      ) => {
        handlers.onTool?.({
          type: 'tool',
          seq: 1,
          run_id: runId,
          round_no: 1,
          tool_call_id: 'call-1',
          tool_name: 'search_activities',
          tool_kind: 'read',
          status: 'pending',
          args_summary: '{"q":"图书馆"}'
        })
        handlers.onTool?.({
          type: 'tool',
          seq: 2,
          run_id: runId,
          round_no: 1,
          tool_call_id: 'call-1',
          tool_name: null,
          tool_kind: null,
          status: 'success',
          args_summary: null
        })
        return await new Promise(() => undefined)
      }
    )
    const store = useAiConversationsStore()
    await store.loadConversations()
    await store.selectConversation(conversation().oid)

    await store.submitRun(conversation().oid, '查一下', { streaming: true })
    await flushAsync()

    expect(store.liveTools).toHaveLength(1)
    expect(store.liveTools[0]).toMatchObject({
      tool_call_id: 'call-1',
      tool_name: 'search_activities',
      tool_kind: 'read',
      args_summary: '{"q":"图书馆"}',
      status: 'success'
    })
    store.stopStreaming()
  })

  it('无 tool_call_id 的同轮同名工具不合并', async () => {
    mocks.submitRun.mockResolvedValue({
      run_id: run().oid,
      message_oid: 'm2'.repeat(16),
      status: 'queued'
    })
    mocks.streamRunEvents.mockImplementation(
      async (
        runId: string,
        handlers: { onTool?: (frame: Record<string, unknown>) => void }
      ) => {
        for (const seq of [1, 2]) {
          handlers.onTool?.({
            type: 'tool',
            seq,
            run_id: runId,
            round_no: 1,
            tool_call_id: null,
            tool_name: 'search_activities',
            tool_kind: 'read',
            status: 'pending'
          })
        }
        return await new Promise(() => undefined)
      }
    )
    const store = useAiConversationsStore()
    await store.loadConversations()
    await store.selectConversation(conversation().oid)

    await store.submitRun(conversation().oid, '查一下', { streaming: true })
    await flushAsync()

    expect(store.liveTools).toHaveLength(2)
    store.stopStreaming()
  })

  it('事件按 oid upsert，同 oid 状态变化覆盖旧值', async () => {
    const baseEvent = {
      oid: 'evt-1',
      round_no: 1,
      tool_name: 'search_activities',
      tool_kind: 'read' as const,
      args_summary: '{"q":"a"}',
      result_summary: '执行中',
      status: 'executed' as const
    }
    mocks.fetchRunDetail
      .mockResolvedValueOnce({ run: run(), events: [baseEvent], proposals: [] })
      .mockResolvedValueOnce({
        run: run(),
        events: [{ ...baseEvent, result_summary: '完成', status: 'failed' as const }],
        proposals: []
      })
    const store = useAiConversationsStore()
    await store.loadConversations()
    await store.selectConversation(conversation().oid)

    await store.refreshRun(run().oid)
    await store.refreshRun(run().oid)

    expect(store.runEvents).toHaveLength(1)
    expect(store.runEvents[0]?.result_summary).toBe('完成')
    expect(store.runEvents[0]?.status).toBe('failed')
  })

  it('无 oid 的同轮同名同摘要事件不因内容键粗糙而丢一条', async () => {
    const first = {
      round_no: 1,
      tool_name: 'search_activities',
      tool_kind: 'read' as const,
      args_summary: '{"q":"a"}',
      result_summary: '3 条',
      status: 'executed' as const
    }
    const second = {
      ...first,
      args_summary: '{"q":"b"}',
      status: 'failed' as const
    }
    mocks.fetchRunDetail.mockResolvedValue({
      run: run(),
      events: [first, second],
      proposals: []
    })
    const store = useAiConversationsStore()
    await store.loadConversations()
    await store.selectConversation(conversation().oid)

    await store.refreshRun(run().oid)
    await store.refreshRun(run().oid)

    expect(store.runEvents).toHaveLength(2)
  })

  it('提案按 oid upsert：已有 oid 用新状态覆盖', async () => {
    const proposal = {
      oid: 'prop-1',
      tool_name: 'fs_write',
      args_summary: '{"path":"/a"}',
      preview: null,
      expires_at: '2026-10-25 12:10:00',
      requires_dual_auth: true,
      dual_auth_cached: false
    }
    mocks.fetchRunDetail
      .mockResolvedValueOnce({
        run: run(),
        events: [],
        proposals: [{ ...proposal, status: 'proposed' }]
      })
      .mockResolvedValueOnce({
        run: run(),
        events: [],
        proposals: [{ ...proposal, status: 'confirmed' }]
      })
    const store = useAiConversationsStore()
    await store.loadConversations()
    await store.selectConversation(conversation().oid)

    await store.refreshRun(run().oid)
    await store.refreshRun(run().oid)

    expect(store.runProposals).toHaveLength(1)
    expect(store.runProposals[0]?.status).toBe('confirmed')
  })
})

describe('消息补齐与计数', () => {
  it('refreshMessages 循环追拉 has_more，直到补齐或达到页数上限', async () => {
    mocks.listMessages.mockResolvedValueOnce({
      messages: [message(1)],
      has_more: false,
      total: 1
    })
    const store = useAiConversationsStore()
    await store.loadConversations()
    await store.selectConversation(conversation().oid)
    mocks.listMessages
      .mockResolvedValueOnce({
        messages: [message(2)],
        has_more: true,
        total: 3
      })
      .mockResolvedValueOnce({
        messages: [message(3)],
        has_more: false,
        total: 3
      })

    const ok = await store.refreshMessages()

    expect(ok).toBe(true)
    expect(store.orderedMessages.map((item) => item.seq)).toEqual([1, 2, 3])
    expect(store.totalMessages).toBe(3)
    expect(store.earlierCount).toBe(0)
    expect(mocks.listMessages).toHaveBeenLastCalledWith(conversation().oid, {
      afterSeq: 2,
      limit: 50
    })
  })

  it('appendMessages 不额外自增 totalMessages', async () => {
    const store = useAiConversationsStore()
    await store.loadConversations()
    await store.selectConversation(conversation().oid)
    mocks.fetchRunDetail.mockResolvedValue({
      run: run(),
      events: [],
      proposals: [],
      messages: [message(2, { role: 'assistant', content: '结论' })]
    })

    await store.refreshRun(run().oid)

    expect(store.orderedMessages.map((item) => item.seq)).toEqual([1, 2])
    expect(store.totalMessages).toBe(1)
  })

  it('loadMessages 非 replace 分支按 seq 去重并保持升序', async () => {
    mocks.listMessages.mockResolvedValueOnce({
      messages: [message(2)],
      has_more: false,
      total: 1
    })
    const store = useAiConversationsStore()
    await store.loadConversations()
    await store.selectConversation(conversation().oid)
    mocks.listMessages.mockResolvedValueOnce({
      messages: [message(1), message(2, { content: '重复 seq 不覆盖' })],
      has_more: false,
      total: 2
    })

    await store.loadMessages(conversation().oid, { afterSeq: 0 })

    expect(store.orderedMessages.map((item) => item.seq)).toEqual([1, 2])
    expect(store.orderedMessages[1]?.content).toBe('第 2 条')
    expect(store.totalMessages).toBe(2)
  })

  it('loadEarlierMessages 与 appendMessages 一样按 seq 去重', async () => {
    mocks.listMessages.mockResolvedValueOnce({
      messages: [message(1)],
      has_more: false,
      total: 2
    })
    const store = useAiConversationsStore()
    await store.loadConversations()
    await store.selectConversation(conversation().oid)
    mocks.listMessages.mockResolvedValueOnce({
      messages: [message(1, { oid: 'other-oid'.repeat(4) })],
      has_more: false,
      total: 2
    })

    await store.loadEarlierMessages()

    expect(store.orderedMessages.map((item) => item.seq)).toEqual([1])
  })

  it('切会话尾部第二页失败：进入失败态，不展示最旧一页，可重新选择重试', async () => {
    mocks.listMessages.mockResolvedValueOnce({
      messages: [message(1), message(2)],
      has_more: true,
      total: 120
    })
    mocks.listMessages.mockRejectedValueOnce(new Error('boom'))
    const store = useAiConversationsStore()
    await store.loadConversations()

    await store.selectConversation(conversation().oid)

    expect(store.messagesFailed).toBe(true)
    expect(store.messages).toEqual([])
    expect(store.currentOid).toBe(conversation().oid)

    mocks.listMessages
      .mockResolvedValueOnce({
        messages: [message(1), message(2)],
        has_more: true,
        total: 120
      })
      .mockResolvedValueOnce({
        messages: [message(119), message(120)],
        has_more: false,
        total: 120
      })
    await store.selectConversation(conversation().oid)
    expect(store.messagesFailed).toBe(false)
    expect(store.orderedMessages.map((item) => item.seq)).toEqual([119, 120])
  })
})
