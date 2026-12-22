import { createApp, nextTick } from 'vue'
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from 'vitest'
import AiChatPanel from './AiChatPanel.vue'

const mocks = vi.hoisted(() => {
  class DeviceUnlockCancelledError extends Error {
    constructor() {
      super('已取消设备验证')
      this.name = 'DeviceUnlockCancelledError'
    }
  }
  return {
    DeviceUnlockCancelledError,
    ensureDeviceUnlock: vi.fn(),
    clearDeviceUnlock: vi.fn(),
    uploadAgentImages: vi.fn(),
    getAttachmentThumb: vi.fn(),
    listModels: vi.fn(),
    listConversations: vi.fn(),
    createConversation: vi.fn(),
    getConversation: vi.fn(),
    listMessages: vi.fn(),
    submitRun: vi.fn(),
    fetchRunDetail: vi.fn(),
    fetchActiveRuns: vi.fn(),
    fetchPendingProposals: vi.fn(),
    cancelRun: vi.fn(),
    confirmProposal: vi.fn(),
    rejectProposal: vi.fn()
  }
})

vi.mock('@/api/ai-chat', () => ({
  listModels: mocks.listModels,
  listConversations: mocks.listConversations,
  createConversation: mocks.createConversation,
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
  currentUserId: () => 'u1',
  isAdmin: () => true
}))

vi.mock('@/api/attachment', () => ({
  uploadAgentImages: mocks.uploadAgentImages,
  getAttachmentThumb: mocks.getAttachmentThumb
}))

vi.mock('@/utils/deviceUnlock', () => ({
  DEVICE_UNLOCK_REASON: '平板访问附件需要验证密码，解锁后 5 分钟内有效',
  DeviceUnlockCancelledError: mocks.DeviceUnlockCancelledError,
  clearDeviceUnlock: mocks.clearDeviceUnlock,
  ensureDeviceUnlock: mocks.ensureDeviceUnlock,
  isDeviceLockedError: (reason: unknown) =>
    Boolean(reason && typeof reason === 'object' && (reason as { status?: number }).status === 403)
}))

function conversation(oid: string, title = `会话 ${oid}`) {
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

async function selectFirstSession(target: HTMLElement) {
  const button = target.querySelector<HTMLButtonElement>('.session-item')
  expect(button).not.toBeNull()
  button!.click()
  await flush()
  await flush()
}

beforeEach(() => {
  vi.spyOn(URL, 'createObjectURL').mockImplementation(
    (value: Blob | MediaSource) => `blob:${(value as File).name ?? 'blob'}`
  )
  vi.spyOn(URL, 'revokeObjectURL').mockImplementation(() => {})
  mocks.ensureDeviceUnlock.mockReset()
  mocks.ensureDeviceUnlock.mockResolvedValue('unlock-token')
  mocks.clearDeviceUnlock.mockReset()
  mocks.uploadAgentImages.mockReset()
  mocks.uploadAgentImages.mockResolvedValue([])
  mocks.getAttachmentThumb.mockReset()
  mocks.getAttachmentThumb.mockRejectedValue(new Error('no thumb'))
  mocks.listModels.mockReset()
  mocks.listModels.mockResolvedValue({ data: [{ id: 'model-a' }] })
  mocks.listConversations.mockReset()
  mocks.listConversations.mockResolvedValue({
    conversations: [conversation('c1'), conversation('c2')],
    next_cursor: null,
    size: 2
  })
  mocks.createConversation.mockReset()
  mocks.createConversation.mockImplementation(async () => conversation('c-new'))
  mocks.getConversation.mockReset()
  mocks.getConversation.mockImplementation(async (oid: string) => conversation(oid))
  mocks.listMessages.mockReset()
  mocks.listMessages.mockResolvedValue({ messages: [], has_more: false, total: 0 })
  mocks.submitRun.mockReset()
  mocks.submitRun.mockResolvedValue({
    run_id: 'run-1',
    message_oid: 'm1',
    status: 'queued'
  })
  mocks.fetchRunDetail.mockReset()
  mocks.fetchActiveRuns.mockReset()
  mocks.fetchActiveRuns.mockResolvedValue([])
  mocks.fetchPendingProposals.mockReset()
  mocks.fetchPendingProposals.mockResolvedValue([])
  mocks.cancelRun.mockReset()
  mocks.confirmProposal.mockReset()
  mocks.rejectProposal.mockReset()
})

afterEach(() => {
  app?.unmount()
  app = undefined
  host?.remove()
  host = undefined
  vi.restoreAllMocks()
})

describe('AiChatPanel 管理员图片附件', () => {
  it('拍照前先验证附件库设备密码，取消则不打开相机', async () => {
    const target = await mountPanel()
    await selectFirstSession(target)

    const cameraInput = target.querySelector<HTMLInputElement>(
      'input[type="file"][capture="environment"]'
    )
    expect(cameraInput).not.toBeNull()
    expect(cameraInput!.accept).toContain('image/jpeg')
    expect(cameraInput!.accept).toContain('image/png')
    expect(cameraInput!.accept).toContain('image/webp')

    const order: string[] = []
    mocks.ensureDeviceUnlock.mockImplementation(async () => {
      order.push('unlock')
      return 'unlock-token'
    })
    const clickSpy = vi
      .spyOn(cameraInput!, 'click')
      .mockImplementation(() => order.push('click'))
    const photoButton = target.querySelector<HTMLButtonElement>('button[aria-label="拍照"]')
    expect(photoButton).not.toBeNull()
    expect(photoButton!.disabled).toBe(false)

    photoButton!.click()
    await flush()

    expect(order).toEqual(['unlock', 'click'])
    expect(mocks.ensureDeviceUnlock).toHaveBeenCalledWith({
      reason: '平板访问附件需要验证密码，解锁后 5 分钟内有效'
    })

    clickSpy.mockClear()
    mocks.ensureDeviceUnlock.mockRejectedValueOnce(new mocks.DeviceUnlockCancelledError())
    photoButton!.click()
    await flush()
    expect(clickSpy).not.toHaveBeenCalled()
    expect(target.querySelector('.image-error')?.textContent).toContain('已取消设备验证')
  })

  it('上传照片显示待发预览，发送带 attachment_oids，成功后清空', async () => {
    const target = await mountPanel()
    await selectFirstSession(target)

    const oid = 'a'.repeat(24)
    mocks.uploadAgentImages.mockResolvedValueOnce([{ _id: oid, mime: 'image/png', size: 3 }])
    const cameraInput = target.querySelector<HTMLInputElement>(
      'input[type="file"][capture="environment"]'
    )!
    const file = new File(['abc'], 'photo.png', { type: 'image/png' })
    Object.defineProperty(cameraInput, 'files', {
      configurable: true,
      value: [file]
    })
    cameraInput.dispatchEvent(new Event('change'))
    await flush()
    await flush()

    expect(mocks.uploadAgentImages).toHaveBeenCalledWith([file])
    expect(target.querySelectorAll('.chat-pending-image')).toHaveLength(1)
    expect(target.querySelector('.chat-pending-image img')?.getAttribute('src')).toContain('blob:')

    const textarea = target.querySelector<HTMLTextAreaElement>('textarea.chat-input')!
    textarea.value = '看看这张图'
    textarea.dispatchEvent(new Event('input'))
    await nextTick()
    const sendButton = target.querySelector<HTMLButtonElement>('button[aria-label="发送消息"]')!
    sendButton.click()
    await flush()
    await flush()

    expect(mocks.submitRun).toHaveBeenCalledWith(
      'c1',
      '看看这张图',
      expect.objectContaining({ attachmentOids: [oid] })
    )
    expect(target.querySelectorAll('.chat-pending-image')).toHaveLength(0)
  })

  it('切换会话会清空待发图片', async () => {
    const target = await mountPanel()
    await selectFirstSession(target)

    const oid = 'c'.repeat(24)
    mocks.uploadAgentImages.mockResolvedValueOnce([{ _id: oid, mime: 'image/png', size: 3 }])
    const cameraInput = target.querySelector<HTMLInputElement>(
      'input[type="file"][capture="environment"]'
    )!
    Object.defineProperty(cameraInput, 'files', {
      configurable: true,
      value: [new File(['abc'], 'photo.png', { type: 'image/png' })]
    })
    cameraInput.dispatchEvent(new Event('change'))
    await flush()
    await flush()
    expect(target.querySelectorAll('.chat-pending-image')).toHaveLength(1)

    const second = target.querySelectorAll<HTMLButtonElement>('.session-item')[1]
    second.click()
    await flush()
    await flush()
    expect(target.querySelectorAll('.chat-pending-image')).toHaveLength(0)
  })

  it('解析历史消息中的图片 part 并加载缩略图', async () => {
    const oid = 'b'.repeat(24)
    mocks.listMessages.mockResolvedValue({
      messages: [
        {
          oid: 'm1',
          seq: 1,
          role: 'user',
          content: JSON.stringify([
            { type: 'text', text: '之前发的图' },
            { type: 'attachment', oid }
          ]),
          created_at: '2026-12-22 10:00:00'
        }
      ],
      has_more: false,
      total: 1
    })
    mocks.getAttachmentThumb.mockResolvedValue(new Blob(['x'], { type: 'image/png' }))

    const target = await mountPanel()
    await selectFirstSession(target)
    await flush()
    await flush()

    expect(mocks.getAttachmentThumb).toHaveBeenCalledWith(oid)
    const image = target.querySelector('.turn-image')
    expect(image).not.toBeNull()
    expect(image?.getAttribute('src')).toContain('blob:')
    expect(target.textContent).toContain('之前发的图')
  })
})
