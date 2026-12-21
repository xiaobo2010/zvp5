import { createApp, h, nextTick } from 'vue'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import NotificationContent from './NotificationContent.vue'

const mocks = vi.hoisted(() => ({
  signAttachmentLink: vi.fn(),
  isXuehaiDevice: vi.fn()
}))

vi.mock('@/api/canary', () => {
  class MockCanaryApiError extends Error {
    readonly status: number
    readonly code: string
    readonly challenge: string
    constructor(message: string, status: number, code = '', challenge = '') {
      super(message)
      this.name = 'CanaryApiError'
      this.status = status
      this.code = code
      this.challenge = challenge
    }
  }
  return {
    CanaryApiError: MockCanaryApiError,
    signAttachmentLink: mocks.signAttachmentLink,
    isXuehaiDevice: mocks.isXuehaiDevice,
    fetchProfile: vi.fn(),
    verifyPassword: vi.fn()
  }
})

const OID = '64b7f0c2e1a3b4c5d6e7b010'

async function flushPromises() {
  await new Promise((resolve) => setTimeout(resolve, 0))
  await nextTick()
}

function mountContent(source: string) {
  const host = document.createElement('div')
  document.body.appendChild(host)
  const app = createApp({
    render: () => h(NotificationContent, { source })
  })
  app.mount(host)
  return {
    host,
    unmount() {
      app.unmount()
      host.remove()
    }
  }
}

beforeEach(() => {
  mocks.signAttachmentLink.mockReset()
  mocks.isXuehaiDevice.mockReset()
  mocks.isXuehaiDevice.mockReturnValue(false)
})

describe('NotificationContent', () => {
  it('renders markdown and whitelisted direct video together', async () => {
    const wrapper = mountContent('**加粗**\n\n![宣传片](/media/zvp5-intro.mp4)')
    await flushPromises()

    expect(wrapper.host.querySelector('strong')?.textContent).toBe('加粗')
    const video = wrapper.host.querySelector('video')
    expect(video).not.toBeNull()
    expect(video?.getAttribute('src')).toBe('/media/zvp5-intro.mp4')
    expect(video?.hasAttribute('controls')).toBe(true)
    expect(video?.hasAttribute('playsinline')).toBe(true)
    expect(video?.getAttribute('preload')).toBe('metadata')
    expect(wrapper.host.querySelector('figcaption')?.textContent?.trim()).toBe('宣传片')
    wrapper.unmount()
  })

  it('renders attachment videos through the signing API', async () => {
    mocks.signAttachmentLink.mockResolvedValue({
      url: `/api/attachments/${OID}?sig=ok`,
      expires_at: '1'
    })
    const wrapper = mountContent(`![附件视频](attachment://${OID})`)
    await flushPromises()

    expect(mocks.signAttachmentLink).toHaveBeenCalledWith(OID, '')
    expect(wrapper.host.querySelector('video')?.getAttribute('src')).toContain(OID)
    expect(wrapper.host.querySelector('figcaption')?.textContent?.trim()).toBe('附件视频')
    wrapper.unmount()
  })

  it('escapes alt text and markup instead of injecting HTML', async () => {
    const wrapper = mountContent(
      '![<img src=x onerror=alert(1)><script>alert(2)</script>](zvp5-intro.mp4)\n\n<script>alert(3)</script>'
    )
    await flushPromises()

    expect(wrapper.host.querySelector('video')).not.toBeNull()
    expect(wrapper.host.querySelector('img')).toBeNull()
    expect(wrapper.host.querySelector('script')).toBeNull()
    expect(wrapper.host.querySelector('figcaption')?.textContent).toBe(
      '<img src=x onerror=alert(1)><script>alert(2)</script>'
    )
  })

  it('does not render external urls, traversal or malformed attachment ids as video', async () => {
    const wrapper = mountContent(
      '![x](https://evil.com/zvp5-intro.mp4) ![y](attachment://short) ![z](../media/zvp5-intro.mp4)'
    )
    await flushPromises()

    expect(wrapper.host.querySelector('video')).toBeNull()
    expect(mocks.signAttachmentLink).not.toHaveBeenCalled()
    wrapper.unmount()
  })
})
