import { createApp, nextTick } from 'vue'
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from 'vitest'
import AiChatPanel from './AiChatPanel.vue'

const mocks = vi.hoisted(() => ({
  getAttachmentThumb: vi.fn(),
  computeAgentImageTargetBytes: vi.fn(),
  storeAgentImage: vi.fn(),
  loadAgentImage: vi.fn(),
  deleteAgentImage: vi.fn(),
  prepareAgentImage: vi.fn(),
  blobToDataUrl: vi.fn(),
  newAgentImageId: vi.fn(),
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
  fetchSystemSettings: vi.fn(),
  saveSystemSettings: vi.fn()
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

vi.mock('@/api/admin-manage', () => ({
  fetchSystemSettings: mocks.fetchSystemSettings,
  saveSystemSettings: mocks.saveSystemSettings
}))

vi.mock('@/api/permissions', () => ({
  currentUserId: () => 'u1',
  isAdmin: () => true
}))

vi.mock('@/api/attachment', () => ({
  getAttachmentThumb: mocks.getAttachmentThumb
}))

vi.mock('@/utils/mediaCache', () => ({
  computeAgentImageTargetBytes: mocks.computeAgentImageTargetBytes,
  storeAgentImage: mocks.storeAgentImage,
  loadAgentImage: mocks.loadAgentImage,
  deleteAgentImage: mocks.deleteAgentImage
}))

vi.mock('@/utils/agentImageCompression', () => ({
  prepareAgentImage: mocks.prepareAgentImage,
  blobToDataUrl: mocks.blobToDataUrl,
  newAgentImageId: mocks.newAgentImageId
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
  mocks.fetchSystemSettings.mockReset()
  mocks.fetchSystemSettings.mockResolvedValue({
    items: [
      {
        key: 'ai.agent_system_prompt_enabled',
        value: true,
        type: 'bool',
        group: 'ai',
        label: '系统提示词注入'
      }
    ]
  })
  mocks.saveSystemSettings.mockReset()
  mocks.saveSystemSettings.mockResolvedValue({ items: [] })
  mocks.getAttachmentThumb.mockReset()
  mocks.getAttachmentThumb.mockRejectedValue(new Error('no thumb'))
  mocks.computeAgentImageTargetBytes.mockReset()
  mocks.computeAgentImageTargetBytes.mockResolvedValue(300 * 1024)
  mocks.prepareAgentImage.mockReset()
  mocks.prepareAgentImage.mockImplementation(async (file: File) => ({
    blob: file,
    mime: file.type || 'image/jpeg',
    width: 800,
    height: 600,
    compressed: true
  }))
  mocks.storeAgentImage.mockReset()
  mocks.storeAgentImage.mockResolvedValue(true)
  mocks.loadAgentImage.mockReset()
  mocks.loadAgentImage.mockResolvedValue(null)
  mocks.deleteAgentImage.mockReset()
  mocks.deleteAgentImage.mockResolvedValue(undefined)
  mocks.blobToDataUrl.mockReset()
  mocks.blobToDataUrl.mockResolvedValue('data:image/png;base64,AAAA')
  mocks.newAgentImageId.mockReset()
  mocks.newAgentImageId.mockReturnValue('img-0001')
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
  it('拍照直接打开选择器，不再要求附件库设备密码', async () => {
    const target = await mountPanel()
    await selectFirstSession(target)

    const cameraInput = target.querySelector<HTMLInputElement>(
      'input[type="file"][capture="environment"]'
    )
    expect(cameraInput).not.toBeNull()
    expect(cameraInput!.accept).toContain('image/jpeg')
    expect(cameraInput!.accept).toContain('image/png')
    expect(cameraInput!.accept).toContain('image/webp')

    const clickSpy = vi.spyOn(cameraInput!, 'click').mockImplementation(() => {})
    const photoButton = target.querySelector<HTMLButtonElement>('button[aria-label="拍照"]')
    expect(photoButton).not.toBeNull()
    expect(photoButton!.disabled).toBe(false)

    photoButton!.click()
    await flush()

    expect(clickSpy).toHaveBeenCalledTimes(1)
    expect(mocks.prepareAgentImage).not.toHaveBeenCalled()
  })

  it('压缩后缓存并显示预览，发送时内联提交，成功后清空待发但保留缓存', async () => {
    const target = await mountPanel()
    await selectFirstSession(target)
    mocks.newAgentImageId.mockReturnValue('img-0001')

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

    expect(mocks.prepareAgentImage).toHaveBeenCalledWith(file, { targetBytes: 300 * 1024 })
    expect(mocks.storeAgentImage).toHaveBeenCalledWith(
      'img-0001',
      file,
      expect.objectContaining({ mime: 'image/png', originalSize: 3 })
    )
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
      expect.objectContaining({
        inlineImages: [{ id: 'img-0001', dataUrl: 'data:image/png;base64,AAAA' }]
      })
    )
    expect(mocks.deleteAgentImage).not.toHaveBeenCalled()
    expect(target.querySelectorAll('.chat-pending-image')).toHaveLength(0)
  })

  it('切换会话保留草稿与待发图片，不删除未发送缓存', async () => {
    const target = await mountPanel()
    await selectFirstSession(target)
    mocks.newAgentImageId.mockReturnValue('img-0002')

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

    const textarea = target.querySelector<HTMLTextAreaElement>('textarea.chat-input')!
    textarea.value = '还没发完的草稿'
    textarea.dispatchEvent(new Event('input'))
    await nextTick()

    const second = target.querySelectorAll<HTMLButtonElement>('.session-item')[1]
    second.click()
    await flush()
    await flush()
    expect(target.querySelectorAll('.chat-pending-image')).toHaveLength(1)
    expect(textarea.value).toBe('还没发完的草稿')
    expect(mocks.deleteAgentImage).not.toHaveBeenCalled()
  })

  it('删除当前会话会丢弃草稿与待发图片', async () => {
    const target = await mountPanel()
    await selectFirstSession(target)
    mocks.newAgentImageId.mockReturnValue('img-0003')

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
    const textarea = target.querySelector<HTMLTextAreaElement>('textarea.chat-input')!
    textarea.value = '草稿'
    textarea.dispatchEvent(new Event('input'))
    await nextTick()

    target.querySelector<HTMLButtonElement>('button[aria-label="删除会话 会话 c1"]')!.click()
    await flush()
    target.querySelector<HTMLButtonElement>('.session-confirm__danger')!.click()
    await flush()
    await flush()

    expect(target.querySelectorAll('.chat-pending-image')).toHaveLength(0)
    expect(textarea.value).toBe('')
    expect(mocks.deleteAgentImage).toHaveBeenCalledWith('img-0003')
  })

  it('图片转码失败时回滚乐观气泡并恢复输入，便于重试', async () => {
    mocks.blobToDataUrl.mockRejectedValueOnce(new Error('转码失败'))
    const target = await mountPanel()
    await selectFirstSession(target)
    mocks.newAgentImageId.mockReturnValue('img-0004')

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

    const textarea = target.querySelector<HTMLTextAreaElement>('textarea.chat-input')!
    textarea.value = '图片发送失败测试'
    textarea.dispatchEvent(new Event('input'))
    await nextTick()
    target.querySelector<HTMLButtonElement>('button[aria-label="发送消息"]')!.click()
    await flush()
    await flush()

    expect(mocks.submitRun).not.toHaveBeenCalled()
    expect(target.querySelector('.chat-turn.pending')).toBeNull()
    expect(textarea.value).toBe('图片发送失败测试')
    expect(target.querySelector('.history-error')?.textContent).toContain('转码失败')
    expect(target.querySelector<HTMLButtonElement>('button[aria-label="重试发送失败的消息"]')).not.toBeNull()
    expect(target.querySelectorAll('.chat-pending-image')).toHaveLength(1)
  })

  it('图片缓存丢失（loadAgentImage 返回 null）时同样回滚并可重试', async () => {
    const target = await mountPanel()
    await selectFirstSession(target)
    mocks.loadAgentImage.mockResolvedValueOnce(null)
    const setupState = (app as unknown as {
      _instance?: { setupState: Record<string, unknown> }
    })._instance?.setupState
    expect(setupState).toBeTruthy()
    setupState!.pendingImageIds = ['img-missing']
    setupState!.pendingImageBytes = { 'img-missing': 3 }
    await nextTick()

    const textarea = target.querySelector<HTMLTextAreaElement>('textarea.chat-input')!
    textarea.value = '缓存丢失测试'
    textarea.dispatchEvent(new Event('input'))
    await nextTick()
    target.querySelector<HTMLButtonElement>('button[aria-label="发送消息"]')!.click()
    await flush()
    await flush()

    expect(mocks.loadAgentImage).toHaveBeenCalledWith('img-missing')
    expect(mocks.submitRun).not.toHaveBeenCalled()
    expect(target.querySelector('.chat-turn.pending')).toBeNull()
    expect(textarea.value).toBe('缓存丢失测试')
    expect(target.querySelector('.history-error')?.textContent).toContain('图片')
    expect(target.querySelector<HTMLButtonElement>('button[aria-label="重试发送失败的消息"]')).not.toBeNull()
  })

  it('图片读取失败期间若用户重新输入，回滚不覆盖新草稿', async () => {
    let rejectDataUrl!: (reason: unknown) => void
    mocks.blobToDataUrl.mockReturnValueOnce(
      new Promise<string>((_resolve, reject) => {
        rejectDataUrl = reject
      })
    )
    const target = await mountPanel()
    await selectFirstSession(target)
    mocks.newAgentImageId.mockReturnValue('img-0005')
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

    const textarea = target.querySelector<HTMLTextAreaElement>('textarea.chat-input')!
    textarea.value = '原消息'
    textarea.dispatchEvent(new Event('input'))
    await nextTick()
    target.querySelector<HTMLButtonElement>('button[aria-label="发送消息"]')!.click()
    await flush()
    expect(target.querySelector('.chat-turn.pending')).not.toBeNull()

    textarea.value = '用户新输入'
    textarea.dispatchEvent(new Event('input'))
    rejectDataUrl(new Error('转码失败'))
    await flush()
    await flush()

    expect(textarea.value).toBe('用户新输入')
    expect(target.querySelector('.chat-turn.pending')).toBeNull()
  })

  it('解析历史消息中的 inline_image part 并从本地媒体缓存加载', async () => {
    const id = 'img-history-0001'
    mocks.listMessages.mockResolvedValue({
      messages: [
        {
          oid: 'm1',
          seq: 1,
          role: 'user',
          content: JSON.stringify([
            { type: 'text', text: '之前发的图' },
            { type: 'inline_image', id, mime: 'image/jpeg', width: 800, height: 600 }
          ]),
          created_at: '2026-12-22 10:00:00'
        }
      ],
      has_more: false,
      total: 1
    })
    mocks.loadAgentImage.mockResolvedValue(new Blob(['x'], { type: 'image/jpeg' }))

    const target = await mountPanel()
    await selectFirstSession(target)
    await flush()
    await flush()

    expect(mocks.loadAgentImage).toHaveBeenCalledWith(id)
    expect(mocks.getAttachmentThumb).not.toHaveBeenCalled()
    const image = target.querySelector('.turn-image')
    expect(image).not.toBeNull()
    expect(image?.getAttribute('src')).toContain('blob:')
    expect(target.textContent).toContain('之前发的图')
  })

  it('兼容旧历史消息中的 attachment oid 缩略图', async () => {
    const oid = 'b'.repeat(24)
    mocks.listMessages.mockResolvedValue({
      messages: [
        {
          oid: 'm1',
          seq: 1,
          role: 'user',
          content: JSON.stringify([
            { type: 'text', text: '旧图' },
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
    expect(target.querySelector('.turn-image')).not.toBeNull()
  })
})
