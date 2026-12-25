import { createApp, nextTick } from 'vue'
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from 'vitest'
import AiChatPanel from './AiChatPanel.vue'
import { ApiError } from '@/api/http'

const mocks = vi.hoisted(() => ({
  listModels: vi.fn(),
  listConversations: vi.fn(),
  createConversation: vi.fn(),
  updateConversation: vi.fn(),
  deleteConversation: vi.fn(),
  getConversation: vi.fn(),
  listMessages: vi.fn(),
  submitRun: vi.fn(),
  fetchRunDetail: vi.fn(),
  fetchActiveRuns: vi.fn(),
  fetchPendingProposals: vi.fn(),
  cancelRun: vi.fn(),
  confirmProposal: vi.fn(),
  rejectProposal: vi.fn(),
  getAttachmentThumb: vi.fn(),
  ensureDeviceUnlock: vi.fn(),
  clearDeviceUnlock: vi.fn(),
  fetchSystemSettings: vi.fn(),
  saveSystemSettings: vi.fn()
}))

vi.mock('@/api/admin-manage', () => ({
  fetchSystemSettings: mocks.fetchSystemSettings,
  saveSystemSettings: mocks.saveSystemSettings
}))

vi.mock('@/api/ai-chat', () => ({
  listModels: mocks.listModels,
  listConversations: mocks.listConversations,
  createConversation: mocks.createConversation,
  updateConversation: mocks.updateConversation,
  deleteConversation: mocks.deleteConversation,
  getConversation: mocks.getConversation,
  listMessages: mocks.listMessages,
  submitRun: mocks.submitRun,
  fetchRunDetail: mocks.fetchRunDetail,
  fetchActiveRuns: mocks.fetchActiveRuns,
  fetchPendingProposals: mocks.fetchPendingProposals,
  cancelRun: mocks.cancelRun,
  confirmProposal: mocks.confirmProposal,
  rejectProposal: mocks.rejectProposal
}))

vi.mock('@/api/permissions', () => ({
  currentUserId: () => 'student-1',
  isAdmin: () => false
}))

vi.mock('@/api/attachment', () => ({
  getAttachmentThumb: mocks.getAttachmentThumb
}))

vi.mock('@/utils/deviceUnlock', () => ({
  DEVICE_UNLOCK_REASON: '解锁',
  DeviceUnlockCancelledError: class DeviceUnlockCancelledError extends Error {},
  clearDeviceUnlock: mocks.clearDeviceUnlock,
  ensureDeviceUnlock: mocks.ensureDeviceUnlock,
  isDeviceLockedError: () => false
}))

function conversation(oid: string, title: string) {
  return {
    oid,
    mode: 'agent' as const,
    title,
    model: 'model-a',
    thinking: null,
    scene: null,
    status: 'active' as const,
    tokens: { prompt: 0, completion: 0, total: 0 },
    context: { tokens: 0, limit: 0, ratio: 0 },
    compaction: { upto_seq: 0, summarized: false, degraded_at: null },
    message_count: 0,
    created_at: '2026-12-22 10:00:00',
    updated_at: '2026-12-22 10:00:00'
  }
}

function message(seq: number, content: string) {
  return {
    oid: `m${seq}`,
    seq,
    role: 'assistant' as const,
    content,
    created_at: '2026-12-22 10:00:00'
  }
}

function run(oid = 'run-1', status = 'running') {
  return {
    oid,
    conversation_oid: 'c1',
    status,
    model: 'model-a',
    requested_provider: null,
    provider: null,
    stop_reason: null,
    rounds: 1,
    error_code: null,
    error_message: null,
    result_message_oid: null,
    prompt_tokens: 0,
    completion_tokens: 0,
    total_tokens: 0,
    cancel_requested: false,
    created_at: '2026-12-22 10:00:00',
    started_at: '2026-12-22 10:00:00',
    finished_at: null
  }
}

function runDetail(status = 'running', messages: ReturnType<typeof message>[] = []) {
  return { run: run('run-1', status), events: [], proposals: [], messages }
}

async function flushFake() {
  for (let i = 0; i < 6; i += 1) {
    await Promise.resolve()
    await nextTick()
    await vi.advanceTimersByTimeAsync(0)
    await nextTick()
  }
}

beforeAll(() => {
  if (!HTMLDialogElement.prototype.showModal) {
    HTMLDialogElement.prototype.showModal = function showModal() {
      this.setAttribute('open', '')
    }
  }
  if (!HTMLDialogElement.prototype.close) {
    HTMLDialogElement.prototype.close = function close() {
      this.removeAttribute('open')
    }
  }
})

let app: ReturnType<typeof createApp> | undefined
let host: HTMLElement | undefined

async function mountPanel() {
  host = document.createElement('div')
  document.body.appendChild(host)
  app = createApp(AiChatPanel)
  app.mount(host)
  await flushFake()
  await flushFake()
  return host
}

async function selectFirstSession(target: HTMLElement) {
  const button = target.querySelector<HTMLButtonElement>('.session-item')
  expect(button).not.toBeNull()
  button!.click()
  await flushFake()
  await flushFake()
}

async function sendText(target: HTMLElement, text: string) {
  const textarea = target.querySelector<HTMLTextAreaElement>('textarea.chat-input')!
  textarea.value = text
  textarea.dispatchEvent(new Event('input'))
  await nextTick()
  target.querySelector<HTMLButtonElement>('button[aria-label="发送消息"]')!.click()
  await flushFake()
}

beforeEach(() => {
  vi.useFakeTimers()
  Object.values(mocks).forEach((mock) => mock.mockReset())
  mocks.listModels.mockResolvedValue({ data: [{ id: 'model-a' }] })
  mocks.listConversations.mockResolvedValue({
    conversations: [conversation('c1', '会话一'), conversation('c2', '会话二')],
    next_cursor: null,
    size: 2
  })
  mocks.getConversation.mockImplementation(async (oid: string) =>
    conversation(oid, oid === 'c1' ? '会话一' : '会话二')
  )
  mocks.listMessages.mockResolvedValue({ messages: [], has_more: false, total: 0 })
  mocks.submitRun.mockResolvedValue({
    run_id: 'run-1',
    message_oid: 'm-user',
    status: 'queued'
  })
  mocks.fetchActiveRuns.mockResolvedValue([])
  mocks.fetchPendingProposals.mockResolvedValue([])
  localStorage.clear()
})

afterEach(() => {
  app?.unmount()
  app = undefined
  host?.remove()
  host = undefined
  vi.useRealTimers()
  vi.restoreAllMocks()
})

describe('AiChatPanel 轮询与历史竞态', () => {
  it('轮询先返回 seq 6、历史慢返回 1..5 时合并保留 seq 6，下一拍不跳过', async () => {
    mocks.listMessages.mockResolvedValue({
      messages: [message(1, '一'), message(2, '二'), message(3, '三'), message(4, '四'), message(5, '五')],
      has_more: false,
      total: 5
    })
    mocks.fetchRunDetail
      .mockResolvedValueOnce(runDetail('running', [message(6, '第六最终回复')]))
      .mockResolvedValueOnce(runDetail('running', []))
    const target = await mountPanel()
    await selectFirstSession(target)
    await sendText(target, '继续')

    expect(mocks.fetchRunDetail).not.toHaveBeenCalled()
    await vi.advanceTimersByTimeAsync(750)
    await flushFake()
    expect(mocks.fetchRunDetail).toHaveBeenCalledTimes(1)
    expect(mocks.fetchRunDetail.mock.calls[0]?.[2]).toBe(5)
    expect(target.textContent).toContain('第六最终回复')

    // 手动刷新拿到旧的短窗口 1..5，不能把 poll 已写入的 seq 6 覆盖掉。
    target.querySelector<HTMLButtonElement>('button[aria-label="刷新会话消息"]')!.click()
    await flushFake()
    expect(target.textContent).toContain('第六最终回复')

    await vi.advanceTimersByTimeAsync(750)
    await flushFake()
    expect(mocks.fetchRunDetail).toHaveBeenCalledTimes(2)
    expect(mocks.fetchRunDetail.mock.calls[1]?.[2]).toBe(6)
  })

  it('轮询失败按退避重试，5 次后进入可恢复暂停，online 触发自动重试', async () => {
    mocks.fetchRunDetail.mockRejectedValue(new TypeError('网络错误'))
    const target = await mountPanel()
    await selectFirstSession(target)
    await sendText(target, '消息')

    const delays = [750, 2000, 4000, 8000, 16000]
    let elapsed = 0
    for (let i = 0; i < delays.length; i += 1) {
      const delay = delays[i]!
      await vi.advanceTimersByTimeAsync(delay - 1)
      expect(mocks.fetchRunDetail).toHaveBeenCalledTimes(i)
      elapsed += delay
      await vi.advanceTimersByTimeAsync(1)
      await flushFake()
      expect(mocks.fetchRunDetail).toHaveBeenCalledTimes(i + 1)
    }
    expect(elapsed).toBeGreaterThan(0)
    expect(target.querySelector('.history-error')?.textContent).toContain('网络连接失败')

    await vi.advanceTimersByTimeAsync(120_000)
    await flushFake()
    expect(mocks.fetchRunDetail).toHaveBeenCalledTimes(5)

    mocks.fetchRunDetail.mockResolvedValueOnce(runDetail('running', []))
    window.dispatchEvent(new Event('online'))
    await flushFake()
    expect(mocks.fetchRunDetail).toHaveBeenCalledTimes(6)
    expect(target.querySelector('.history-error')).toBeNull()
  })

  it('visibilitychange 回前台后恢复暂停的轮询', async () => {
    mocks.fetchRunDetail.mockRejectedValue(new TypeError('网络错误'))
    const target = await mountPanel()
    await selectFirstSession(target)
    await sendText(target, '消息')
    for (const delay of [750, 2000, 4000, 8000, 16000]) {
      await vi.advanceTimersByTimeAsync(delay)
      await flushFake()
    }
    expect(mocks.fetchRunDetail).toHaveBeenCalledTimes(5)

    mocks.fetchRunDetail.mockResolvedValueOnce(runDetail('running', []))
    document.dispatchEvent(new Event('visibilitychange'))
    await flushFake()
    expect(mocks.fetchRunDetail).toHaveBeenCalledTimes(6)
  })

  it('切换会话与卸载时中止在途轮询请求', async () => {
    const signals: AbortSignal[] = []
    mocks.fetchRunDetail.mockImplementation(
      (_runId: string, _round: number, _seq: number, signal?: AbortSignal) => {
        if (signal) signals.push(signal)
        return new Promise<never>((_resolve, reject) => {
          signal?.addEventListener('abort', () => {
            const error = new Error('aborted')
            error.name = 'AbortError'
            reject(error)
          })
        })
      }
    )
    const target = await mountPanel()
    await selectFirstSession(target)
    await sendText(target, '消息')
    await vi.advanceTimersByTimeAsync(750)
    await flushFake()
    expect(signals).toHaveLength(1)
    expect(signals[0]!.aborted).toBe(false)

    target.querySelectorAll<HTMLButtonElement>('.session-item')[1]!.click()
    await flushFake()
    expect(signals[0]!.aborted).toBe(true)

    target.querySelectorAll<HTMLButtonElement>('.session-item')[0]!.click()
    await flushFake()
    await sendText(target, '再来一条')
    await vi.advanceTimersByTimeAsync(750)
    await flushFake()
    expect(signals).toHaveLength(2)
    app!.unmount()
    app = undefined
    expect(signals[1]!.aborted).toBe(true)
  })

  it('USER_BANNED 停止轮询并同步封禁状态，不再自动重试', async () => {
    mocks.fetchRunDetail.mockRejectedValue(new ApiError('USER_BANNED', 403, 'USER_BANNED'))
    const target = await mountPanel()
    await selectFirstSession(target)
    await sendText(target, '消息')
    await vi.advanceTimersByTimeAsync(750)
    await flushFake()

    expect(mocks.fetchRunDetail).toHaveBeenCalledTimes(1)
    expect(target.querySelector('.history-error')?.textContent).toContain('封禁')
    expect(target.querySelector<HTMLTextAreaElement>('textarea.chat-input')!.disabled).toBe(true)
    window.dispatchEvent(new Event('online'))
    await vi.advanceTimersByTimeAsync(120_000)
    await flushFake()
    expect(mocks.fetchRunDetail).toHaveBeenCalledTimes(1)
  })

  it('401 走登录失效路径并清除 token，停止轮询', async () => {
    localStorage.setItem('token', 'expired-token')
    mocks.fetchRunDetail.mockRejectedValue(new ApiError('登录失效', 401, 'UNAUTHORIZED'))
    const target = await mountPanel()
    await selectFirstSession(target)
    await sendText(target, '消息')
    await vi.advanceTimersByTimeAsync(750)
    await flushFake()

    expect(localStorage.getItem('token')).toBeNull()
    expect(target.querySelector('.history-error')?.textContent).toContain('登录状态已失效')
    window.dispatchEvent(new Event('online'))
    await vi.advanceTimersByTimeAsync(120_000)
    await flushFake()
    expect(mocks.fetchRunDetail).toHaveBeenCalledTimes(1)
  })

  it('输入法组字中按 Enter 不发送，compositionend 后才发送', async () => {
    mocks.fetchRunDetail.mockResolvedValue(runDetail('running', []))
    const target = await mountPanel()
    await selectFirstSession(target)
    const textarea = target.querySelector<HTMLTextAreaElement>('textarea.chat-input')!
    textarea.value = '中文输入'
    textarea.dispatchEvent(new Event('input'))
    await nextTick()

    textarea.dispatchEvent(new Event('compositionstart'))
    textarea.dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter', bubbles: true }))
    await flushFake()
    expect(mocks.submitRun).not.toHaveBeenCalled()

    textarea.dispatchEvent(new Event('compositionend'))
    textarea.dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter', bubbles: true }))
    await flushFake()
    expect(mocks.submitRun).toHaveBeenCalledTimes(1)
  })

  it('普通 403 停止轮询且不标记封禁', async () => {
    mocks.fetchRunDetail.mockRejectedValue(new ApiError('无权', 403, 'AI_FORBIDDEN'))
    const target = await mountPanel()
    await selectFirstSession(target)
    await sendText(target, '消息')
    await vi.advanceTimersByTimeAsync(750)
    await flushFake()

    expect(target.querySelector('.history-error')?.textContent).toContain('无权')
    expect(target.querySelector<HTMLTextAreaElement>('textarea.chat-input')!.disabled).toBe(false)
    window.dispatchEvent(new Event('online'))
    await vi.advanceTimersByTimeAsync(60_000)
    await flushFake()
    expect(mocks.fetchRunDetail).toHaveBeenCalledTimes(1)
  })
})

describe('AiChatPanel 刚结束 run 的历史补刷', () => {
  it('选中会话后 fetchActiveRuns 为空且 run 已结束，会再补一次历史刷新', async () => {
    mocks.getConversation.mockImplementation(async (oid: string) => ({
      ...conversation(oid, '会话一'),
      message_count: 1
    }))
    mocks.listMessages
      .mockResolvedValueOnce({ messages: [message(1, '旧消息')], has_more: false, total: 1 })
      .mockResolvedValueOnce({
        messages: [message(1, '旧消息'), message(2, '最终回复')],
        has_more: false,
        total: 2
      })
    const target = await mountPanel()
    await selectFirstSession(target)

    expect(mocks.getConversation).toHaveBeenCalledTimes(1)
    expect(mocks.listMessages.mock.calls.length).toBeGreaterThanOrEqual(2)
    expect(target.textContent).toContain('最终回复')
  })
})
