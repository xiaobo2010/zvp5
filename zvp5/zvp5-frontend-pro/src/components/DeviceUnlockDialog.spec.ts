import { createApp, h, nextTick } from 'vue'
import { afterEach, beforeAll, describe, expect, it, vi } from 'vitest'
import DeviceUnlockDialog from './DeviceUnlockDialog.vue'

type PromptHandler = (reason: string) => Promise<string | null>

const mocks = vi.hoisted(() => ({
  handler: null as PromptHandler | null,
  registerCalls: 0
}))

vi.mock('@/utils/deviceUnlock', () => ({
  DEVICE_UNLOCK_REASON: '默认验证原因',
  registerDeviceUnlockPrompt: (handler: PromptHandler) => {
    mocks.registerCalls += 1
    mocks.handler = handler
    return () => {
      if (mocks.handler === handler) mocks.handler = null
    }
  }
}))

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

let cleanup: (() => void) | undefined

afterEach(() => {
  cleanup?.()
  cleanup = undefined
  mocks.handler = null
  mocks.registerCalls = 0
})

function mountDialog() {
  const host = document.createElement('div')
  document.body.appendChild(host)
  const app = createApp({ render: () => h(DeviceUnlockDialog) })
  app.mount(host)
  cleanup = () => {
    app.unmount()
    host.remove()
  }
  return host
}

describe('DeviceUnlockDialog', () => {
  it('prompts for the password and resolves the entered value', async () => {
    const host = mountDialog()
    expect(mocks.registerCalls).toBe(1)
    expect(mocks.handler).not.toBeNull()

    const pending = mocks.handler!('请输入当前密码')
    await nextTick()
    const dialog = host.querySelector('dialog')
    expect(dialog?.hasAttribute('open')).toBe(true)
    expect(host.textContent).toContain('请输入当前密码')

    const input = host.querySelector<HTMLInputElement>('input')!
    input.value = 'secret'
    input.dispatchEvent(new Event('input'))
    await nextTick()
    host.querySelector('form')?.dispatchEvent(new Event('submit'))
    await expect(pending).resolves.toBe('secret')
    expect(dialog?.hasAttribute('open')).toBe(false)
  })

  it('resolves null when cancelled', async () => {
    const host = mountDialog()
    const pending = mocks.handler!('解锁')
    await nextTick()
    host.querySelector<HTMLButtonElement>('.device-unlock__cancel')?.click()
    await expect(pending).resolves.toBeNull()
    expect(mocks.handler).not.toBeNull()
    cleanup?.()
    cleanup = undefined
    expect(mocks.handler).toBeNull()
  })
})
