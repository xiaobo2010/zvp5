import { createApp, nextTick } from 'vue'
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from 'vitest'
import AiChatPanel from './AiChatPanel.vue'
import { ApiError } from '@/api/http'

const proof = vi.hoisted(() => ({ request: vi.fn() }))

vi.mock('@/components/AdminWriteVerification.vue', async () => {
  const { defineComponent, h } = await import('vue')
  return {
    default: defineComponent({
      name: 'AdminWriteVerificationStub',
      setup(_props, { expose }) {
        expose({ request: proof.request })
        return () => h('dialog', { class: 'write-verification-stub' })
      }
    })
  }
})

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
  currentUserId: () => 'admin-1',
  isAdmin: () => true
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

function settingsItem(value: boolean) {
  return {
    items: [
      {
        key: 'ai.agent_system_prompt_enabled',
        value,
        type: 'bool',
        group: 'ai',
        label: '系统提示词注入'
      }
    ]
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

function switchButton(target: HTMLElement): HTMLButtonElement {
  const button = target.querySelector<HTMLButtonElement>(
    'button[role="switch"][aria-label="系统提示词注入"]'
  )
  expect(button).not.toBeNull()
  return button!
}

beforeEach(() => {
  Object.values(mocks).forEach((mock) => mock.mockReset())
  proof.request.mockReset()
  proof.request.mockResolvedValue('proof-1')
  mocks.listModels.mockResolvedValue({ data: [{ id: 'model-a' }] })
  mocks.listConversations.mockResolvedValue({
    conversations: [],
    next_cursor: null,
    size: 0
  })
  mocks.fetchActiveRuns.mockResolvedValue([])
  mocks.fetchPendingProposals.mockResolvedValue([])
  mocks.fetchSystemSettings.mockResolvedValue(settingsItem(true))
  mocks.saveSystemSettings.mockResolvedValue({ items: [] })
})

afterEach(() => {
  app?.unmount()
  app = undefined
  host?.remove()
  host = undefined
  localStorage.clear()
  vi.restoreAllMocks()
})

describe('AiChatPanel 系统提示词注入开关（管理员）', () => {
  it('读取当前设置并在确认密码后切换为关闭', async () => {
    const target = await mountPanel()

    const button = switchButton(target)
    expect(button.disabled).toBe(false)
    expect(button.getAttribute('aria-checked')).toBe('true')
    expect(button.textContent).toContain('系统提示词注入：开')
    expect(mocks.fetchSystemSettings).toHaveBeenCalledTimes(1)

    button.click()
    await flush()
    await flush()

    expect(proof.request).toHaveBeenCalledTimes(1)
    expect(mocks.saveSystemSettings).toHaveBeenCalledWith(
      [{ key: 'ai.agent_system_prompt_enabled', value: false }],
      'proof-1'
    )
    expect(button.getAttribute('aria-checked')).toBe('false')
    expect(button.textContent).toContain('系统提示词注入：关')
    expect(target.textContent).toContain('系统提示词注入已关闭')
  })

  it('读取为关闭时展示关，并可重新开启', async () => {
    mocks.fetchSystemSettings.mockResolvedValue(settingsItem(false))
    const target = await mountPanel()

    const button = switchButton(target)
    expect(button.getAttribute('aria-checked')).toBe('false')
    expect(button.textContent).toContain('系统提示词注入：关')

    button.click()
    await flush()
    await flush()

    expect(mocks.saveSystemSettings).toHaveBeenCalledWith(
      [{ key: 'ai.agent_system_prompt_enabled', value: true }],
      'proof-1'
    )
    expect(button.getAttribute('aria-checked')).toBe('true')
    expect(target.textContent).toContain('系统提示词注入已开启')
  })

  it('取消密码验证时不发保存请求，状态保持不变', async () => {
    proof.request.mockResolvedValueOnce(null)
    const target = await mountPanel()
    const button = switchButton(target)

    button.click()
    await flush()
    await flush()

    expect(mocks.saveSystemSettings).not.toHaveBeenCalled()
    expect(button.getAttribute('aria-checked')).toBe('true')
    expect(button.textContent).toContain('系统提示词注入：开')
  })

  it('保存失败时展示错误并保持原状态', async () => {
    mocks.saveSystemSettings.mockRejectedValueOnce(
      new ApiError('保存失败', 500, 'INTERNAL_ERROR')
    )
    const target = await mountPanel()
    const button = switchButton(target)

    button.click()
    await flush()
    await flush()

    expect(button.getAttribute('aria-checked')).toBe('true')
    expect(target.querySelector('.provider-notice--error')?.textContent).toContain(
      '保存失败'
    )
  })
})
