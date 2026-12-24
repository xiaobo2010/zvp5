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
  DEVICE_UNLOCK_REASON: '平板访问附件需要验证密码，解锁后 5 分钟内有效',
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
  mocks.listModels.mockResolvedValue({ data: [{ id: 'model-a' }] })
  mocks.listConversations.mockResolvedValue({
    conversations: [conversation('c1', '会话一'), conversation('c2', '会话二')],
    next_cursor: null,
    size: 2
  })
  mocks.createConversation.mockImplementation(async () => conversation('c-new', '新会话'))
  mocks.updateConversation.mockImplementation(
    async (oid: string, payload: { title?: string }) =>
      conversation(oid, payload.title ?? (oid === 'c1' ? '会话一' : '会话二'))
  )
  mocks.deleteConversation.mockResolvedValue({ deleted: true, messages: 0, runs: 0 })
  mocks.getConversation.mockImplementation(async (oid: string) =>
    conversation(
      oid,
      oid === 'c1' ? '会话一' : oid === 'c2' ? '会话二' : `会话 ${oid}`
    )
  )
  mocks.listMessages.mockResolvedValue({ messages: [], has_more: false, total: 0 })
  mocks.fetchActiveRuns.mockResolvedValue([])
  mocks.fetchPendingProposals.mockResolvedValue([])
})

afterEach(() => {
  app?.unmount()
  app = undefined
  host?.remove()
  host = undefined
  localStorage.clear()
  vi.restoreAllMocks()
})

describe('AiChatPanel 会话重命名（用户自管理）', () => {
  it('打开内联重命名表单并预填原标题，取消不发请求且恢复焦点', async () => {
    const target = await mountPanel()

    expect(target.querySelector('.session-item .session-rename-button')).toBeNull()
    const renameButton = target.querySelector<HTMLButtonElement>(
      'button[aria-label="重命名会话 会话二"]'
    )
    expect(renameButton).not.toBeNull()
    expect(renameButton!.closest('.session-item')).toBeNull()

    renameButton!.click()
    await flush()

    const input = target.querySelector<HTMLInputElement>('.session-rename__input')
    expect(input).not.toBeNull()
    expect(input!.value).toBe('会话二')
    expect(input!.maxLength).toBe(120)
    expect(document.activeElement).toBe(input)
    expect(target.querySelector('.session-row.is-editing .session-item')).toBeNull()

    input!.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true }))
    await flush()

    expect(target.querySelector('.session-rename')).toBeNull()
    expect(mocks.updateConversation).not.toHaveBeenCalled()
    expect(document.activeElement).toBe(
      target.querySelector('button[aria-label="重命名会话 会话二"]')
    )
  })

  it('空标题或纯空白不提交并就地提示', async () => {
    const target = await mountPanel()

    target.querySelector<HTMLButtonElement>('button[aria-label="重命名会话 会话二"]')!.click()
    await flush()
    const input = target.querySelector<HTMLInputElement>('.session-rename__input')!
    input.value = '   '
    input.dispatchEvent(new Event('input', { bubbles: true }))
    await flush()

    target.querySelector<HTMLFormElement>('.session-rename')!.dispatchEvent(
      new Event('submit', { bubbles: true, cancelable: true })
    )
    await flush()

    expect(mocks.updateConversation).not.toHaveBeenCalled()
    expect(target.querySelector('.session-rename__error')?.textContent).toContain(
      '会话名不能为空'
    )
    expect(input.disabled).toBe(false)
    expect(document.activeElement).toBe(input)
  })

  it('保存时去除首尾空白，成功后更新列表与当前会话标题并退出编辑', async () => {
    const target = await mountPanel()

    target.querySelectorAll<HTMLButtonElement>('.session-item')[1]!.click()
    await flush()
    expect(target.querySelector('.history-head__title')?.textContent).toContain('会话二')

    target.querySelector<HTMLButtonElement>('button[aria-label="重命名会话 会话二"]')!.click()
    await flush()
    const input = target.querySelector<HTMLInputElement>('.session-rename__input')!
    input.value = '  新标题  '
    input.dispatchEvent(new Event('input', { bubbles: true }))
    await flush()

    target.querySelector<HTMLFormElement>('.session-rename')!.dispatchEvent(
      new Event('submit', { bubbles: true, cancelable: true })
    )
    await flush()
    await flush()

    expect(mocks.updateConversation).toHaveBeenCalledWith('c2', { title: '新标题' })
    expect(target.querySelector('.session-rename')).toBeNull()
    expect(target.querySelector('.history-head__title')?.textContent).toContain('新标题')
    expect(target.querySelectorAll('.session-item__title')[1]?.textContent).toContain('新标题')
    expect(mocks.updateConversation).toHaveBeenCalledTimes(1)
  })

  it('保存失败时保留编辑内容并显示错误，可再次提交重试', async () => {
    mocks.updateConversation
      .mockRejectedValueOnce(new ApiError('重命名失败', 500, 'AI_HTTP_500'))
      .mockImplementationOnce(async (oid: string, payload: { title?: string }) =>
        conversation(oid, payload.title ?? '')
      )
    const target = await mountPanel()

    target.querySelector<HTMLButtonElement>('button[aria-label="重命名会话 会话二"]')!.click()
    await flush()
    const input = target.querySelector<HTMLInputElement>('.session-rename__input')!
    input.value = '新标题'
    input.dispatchEvent(new Event('input', { bubbles: true }))
    await flush()

    target.querySelector<HTMLFormElement>('.session-rename')!.dispatchEvent(
      new Event('submit', { bubbles: true, cancelable: true })
    )
    await flush()
    await flush()

    expect(mocks.updateConversation).toHaveBeenCalledTimes(1)
    expect(target.querySelector('.session-rename')).not.toBeNull()
    expect(input.value).toBe('新标题')
    expect(target.querySelector('.session-rename__error')?.textContent).toContain('重命名失败')
    expect(target.querySelectorAll('.session-item__title')).toHaveLength(1)

    target.querySelector<HTMLFormElement>('.session-rename')!.dispatchEvent(
      new Event('submit', { bubbles: true, cancelable: true })
    )
    await flush()
    await flush()

    expect(mocks.updateConversation).toHaveBeenCalledTimes(2)
    expect(target.querySelector('.session-rename')).toBeNull()
    expect(target.querySelectorAll('.session-item__title')[1]?.textContent).toContain('新标题')
  })

  it('保存进行中禁用输入与按钮，避免重复提交', async () => {
    let resolveUpdate!: (value: ReturnType<typeof conversation>) => void
    const pending = new Promise<ReturnType<typeof conversation>>((resolve) => {
      resolveUpdate = resolve
    })
    mocks.updateConversation.mockReturnValueOnce(pending)
    const target = await mountPanel()

    target.querySelector<HTMLButtonElement>('button[aria-label="重命名会话 会话二"]')!.click()
    await flush()
    const input = target.querySelector<HTMLInputElement>('.session-rename__input')!
    input.value = '新标题'
    input.dispatchEvent(new Event('input', { bubbles: true }))
    await flush()

    const form = target.querySelector<HTMLFormElement>('.session-rename')!
    form.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }))
    form.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }))
    await flush()

    expect(mocks.updateConversation).toHaveBeenCalledTimes(1)
    expect(input.disabled).toBe(true)
    expect(target.querySelector<HTMLButtonElement>('.session-rename__cancel')!.disabled).toBe(true)
    const save = target.querySelector<HTMLButtonElement>('.session-rename__save')!
    expect(save.disabled).toBe(true)
    expect(save.textContent).toContain('保存中…')

    resolveUpdate(conversation('c2', '新标题'))
    await flush()
    await flush()

    expect(target.querySelector('.session-rename')).toBeNull()
    expect(mocks.updateConversation).toHaveBeenCalledTimes(1)
  })
})

describe('AiChatPanel 会话删除（用户自管理）', () => {
  it('普通用户看不到管理员专属的系统提示词注入开关', async () => {
    const target = await mountPanel()

    expect(target.querySelector('button[aria-label="系统提示词注入"]')).toBeNull()
    expect(mocks.fetchSystemSettings).not.toHaveBeenCalled()
  })

  it('普通用户可发起删除确认，取消不发请求，删除按钮不嵌套在会话按钮内', async () => {
    const target = await mountPanel()

    expect(target.querySelectorAll('.session-row')).toHaveLength(2)
    expect(target.querySelector('.session-item .session-delete')).toBeNull()

    const deleteButton = target.querySelector<HTMLButtonElement>(
      'button[aria-label="删除会话 会话二"]'
    )
    expect(deleteButton).not.toBeNull()
    expect(deleteButton!.disabled).toBe(false)

    deleteButton!.click()
    await flush()

    expect(mocks.deleteConversation).not.toHaveBeenCalled()
    const confirm = target.querySelector('.session-confirm')
    expect(confirm).not.toBeNull()
    expect(confirm?.textContent).toContain('会话二')
    expect(confirm?.textContent).toContain('无法恢复')
    expect(document.activeElement).toBe(confirm?.querySelector('.session-confirm__cancel'))

    confirm!.querySelector<HTMLButtonElement>('.session-confirm__cancel')!.click()
    await flush()

    expect(target.querySelector('.session-confirm')).toBeNull()
    expect(mocks.deleteConversation).not.toHaveBeenCalled()
    expect(document.activeElement).toBe(
      target.querySelector('button[aria-label="删除会话 会话二"]')
    )
  })

  it('确认后硬删非当前会话并只移除该行', async () => {
    const target = await mountPanel()

    target.querySelector<HTMLButtonElement>('button[aria-label="删除会话 会话二"]')!.click()
    await flush()
    target.querySelector<HTMLButtonElement>('.session-confirm__danger')!.click()
    await flush()
    await flush()

    expect(mocks.deleteConversation).toHaveBeenCalledWith('c2')
    expect(target.querySelectorAll('.session-row')).toHaveLength(1)
    expect(target.textContent).toContain('会话一')
    expect(target.textContent).not.toContain('会话二')
    expect(target.querySelector('.session-confirm')).toBeNull()
    expect(mocks.getConversation).not.toHaveBeenCalled()
  })

  it('删除当前会话后清空对话区并回到空态，不再重拉已删会话', async () => {
    mocks.listMessages.mockResolvedValueOnce({
      messages: [
        {
          oid: 'm1',
          seq: 1,
          role: 'user',
          content: '你好',
          created_at: '2026-12-22 10:00:00'
        }
      ],
      has_more: false,
      total: 1
    })
    const target = await mountPanel()

    target.querySelector<HTMLButtonElement>('.session-item')!.click()
    await flush()
    await flush()
    expect(target.querySelector('.history-head')?.textContent).toContain('会话一')
    expect(mocks.getConversation).toHaveBeenCalledTimes(1)
    const messageCalls = mocks.listMessages.mock.calls.length

    target.querySelector<HTMLButtonElement>('button[aria-label="删除会话 会话一"]')!.click()
    await flush()
    target.querySelector<HTMLButtonElement>('.session-confirm__danger')!.click()
    await flush()
    await flush()

    expect(mocks.deleteConversation).toHaveBeenCalledWith('c1')
    expect(target.querySelector('.history-head')).toBeNull()
    expect(target.querySelector('.empty-state')?.textContent).toContain(
      '新建或选择一个会话后开始对话'
    )
    expect(target.querySelector('.control-session')?.textContent).toContain('新建会话将使用')
    expect(target.querySelectorAll('.session-row')).toHaveLength(1)
    expect(mocks.listMessages.mock.calls.length).toBe(messageCalls)
    expect(mocks.getConversation).toHaveBeenCalledTimes(1)
  })

  it('删除失败（活跃任务 409）时保留会话并显示错误，可再次确认重试', async () => {
    mocks.deleteConversation.mockRejectedValueOnce(
      new ApiError('cancel the active run before deleting', 409, 'AI_RUN_CONFLICT')
    )
    const target = await mountPanel()

    target.querySelector<HTMLButtonElement>('button[aria-label="删除会话 会话二"]')!.click()
    await flush()
    target.querySelector<HTMLButtonElement>('.session-confirm__danger')!.click()
    await flush()
    await flush()

    expect(mocks.deleteConversation).toHaveBeenCalledTimes(1)
    expect(target.querySelectorAll('.session-row')).toHaveLength(2)
    const confirm = target.querySelector('.session-confirm')
    expect(confirm).not.toBeNull()
    expect(confirm?.querySelector('.session-confirm__error')?.textContent).toContain(
      '当前已有任务在执行'
    )
    const danger = target.querySelector<HTMLButtonElement>('.session-confirm__danger')!
    expect(danger.disabled).toBe(false)
    expect(danger.textContent).toContain('确认删除')

    danger.click()
    await flush()
    await flush()

    expect(mocks.deleteConversation).toHaveBeenCalledTimes(2)
    expect(target.querySelectorAll('.session-row')).toHaveLength(1)
    expect(target.querySelector('.session-confirm')).toBeNull()
  })

  it('删除请求进行中禁用按钮并避免重复提交', async () => {
    let resolveDelete!: (value: { deleted: boolean; messages: number; runs: number }) => void
    const pending = new Promise<{ deleted: boolean; messages: number; runs: number }>(
      (resolve) => {
        resolveDelete = resolve
      }
    )
    mocks.deleteConversation.mockReturnValueOnce(pending)
    const target = await mountPanel()

    target.querySelector<HTMLButtonElement>('button[aria-label="删除会话 会话二"]')!.click()
    await flush()
    const danger = target.querySelector<HTMLButtonElement>('.session-confirm__danger')!
    danger.click()
    danger.click()
    await flush()

    expect(mocks.deleteConversation).toHaveBeenCalledTimes(1)
    expect(danger.disabled).toBe(true)
    expect(danger.textContent).toContain('删除中…')
    expect(target.querySelector<HTMLButtonElement>('.session-confirm__cancel')!.disabled).toBe(true)
    const deleteButtons = Array.from(
      target.querySelectorAll<HTMLButtonElement>('.session-delete')
    )
    expect(deleteButtons.length).toBeGreaterThan(0)
    expect(deleteButtons.every((button) => button.disabled)).toBe(true)

    resolveDelete({ deleted: true, messages: 0, runs: 0 })
    await flush()
    await flush()

    expect(target.querySelectorAll('.session-row')).toHaveLength(1)
    expect(mocks.deleteConversation).toHaveBeenCalledTimes(1)
  })
})
