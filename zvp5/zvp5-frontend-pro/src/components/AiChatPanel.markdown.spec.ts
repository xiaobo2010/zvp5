import { createApp, nextTick } from 'vue'
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from 'vitest'
import AiChatPanel from './AiChatPanel.vue'

const mocks = vi.hoisted(() => ({
  renderMarkdown: vi.fn(),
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

vi.mock('@/utils/markdown', () => ({
  renderMarkdown: mocks.renderMarkdown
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

function conversation(oid: string) {
  return {
    oid,
    mode: 'agent' as const,
    title: '会话一',
    model: 'model-a',
    thinking: null,
    scene: null,
    status: 'active' as const,
    tokens: { prompt: 0, completion: 0, total: 0 },
    context: { tokens: 0, limit: 0, ratio: 0 },
    compaction: { upto_seq: 0, summarized: false, degraded_at: null },
    message_count: 2,
    created_at: '2026-12-22 10:00:00',
    updated_at: '2026-12-22 10:00:00'
  }
}

function assistantMessage(seq: number, content: string) {
  return {
    oid: `m${seq}`,
    seq,
    role: 'assistant' as const,
    content,
    created_at: '2026-12-22 10:00:00'
  }
}

async function flush() {
  await Promise.resolve()
  await nextTick()
  await new Promise((resolve) => setTimeout(resolve, 0))
  await nextTick()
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
  await flush()
  await flush()
  return host
}

beforeEach(() => {
  Object.values(mocks).forEach((mock) => mock.mockReset())
  const content = '同样的回答内容'
  mocks.renderMarkdown.mockImplementation((source: string) => `<p>${source}</p>`)
  mocks.listModels.mockResolvedValue({ data: [{ id: 'model-a' }] })
  mocks.listConversations.mockResolvedValue({
    conversations: [conversation('c1')],
    next_cursor: null,
    size: 1
  })
  mocks.getConversation.mockResolvedValue(conversation('c1'))
  mocks.listMessages.mockResolvedValue({
    messages: [assistantMessage(1, content), assistantMessage(2, content)],
    has_more: false,
    total: 2
  })
  mocks.fetchActiveRuns.mockResolvedValue([])
})

afterEach(() => {
  app?.unmount()
  app = undefined
  host?.remove()
  host = undefined
})

describe('AiChatPanel markdown 渲染缓存', () => {
  it('相同回复内容只解析一次，重复渲染命中缓存', async () => {
    const target = await mountPanel()
    target.querySelector<HTMLButtonElement>('.session-item')!.click()
    await flush()
    await flush()

    expect(target.querySelectorAll('.turn-markdown').length).toBeGreaterThanOrEqual(2)
    expect(mocks.renderMarkdown).toHaveBeenCalledTimes(1)
    expect(mocks.renderMarkdown).toHaveBeenCalledWith('同样的回答内容')

    const textarea = target.querySelector<HTMLTextAreaElement>('textarea.chat-input')!
    textarea.value = '触发重新渲染'
    textarea.dispatchEvent(new Event('input'))
    await flush()
    expect(mocks.renderMarkdown).toHaveBeenCalledTimes(1)
  })
})
