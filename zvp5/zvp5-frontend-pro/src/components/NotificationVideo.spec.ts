import { createApp, h, nextTick, reactive } from 'vue'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import NotificationVideo from './NotificationVideo.vue'
import { CanaryApiError } from '@/api/canary'
import { clearDeviceUnlock, registerDeviceUnlockPrompt } from '@/utils/deviceUnlock'

const mocks = vi.hoisted(() => ({
  signAttachmentLink: vi.fn(),
  isXuehaiDevice: vi.fn(),
  fetchProfile: vi.fn(),
  verifyPassword: vi.fn()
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
    fetchProfile: mocks.fetchProfile,
    verifyPassword: mocks.verifyPassword
  }
})

const OID = '64b7f0c2e1a3b4c5d6e7b010'
const OID2 = '64b7f0c2e1a3b4c5d6e7b011'
const STATIC_SRC = '/media/zvp5-intro.mp4'
const STATIC_POSTER = '/media/zvp5-intro-poster.jpg'

async function flushPromises() {
  await new Promise((resolve) => setTimeout(resolve, 0))
  await nextTick()
}

function mountVideo(initial: Record<string, unknown>) {
  const host = document.createElement('div')
  document.body.appendChild(host)
  const state = reactive<Record<string, unknown>>({ ...initial })
  const app = createApp({
    render: () => h(NotificationVideo, { ...state })
  })
  app.mount(host)
  return {
    host,
    async setProps(next: Record<string, unknown>) {
      Object.assign(state, next)
      await nextTick()
    },
    unmount() {
      app.unmount()
      host.remove()
    }
  }
}

let unregisterPrompt: (() => void) | undefined

beforeEach(() => {
  mocks.signAttachmentLink.mockReset()
  mocks.isXuehaiDevice.mockReset()
  mocks.fetchProfile.mockReset()
  mocks.verifyPassword.mockReset()
  mocks.isXuehaiDevice.mockReturnValue(false)
  clearDeviceUnlock()
})

afterEach(() => {
  unregisterPrompt?.()
  unregisterPrompt = undefined
  clearDeviceUnlock()
})

describe('NotificationVideo', () => {
  it('signs an attachment link and renders the video with native controls', async () => {
    mocks.signAttachmentLink.mockResolvedValue({
      url: `/api/attachments/${OID}?exp=1&purpose=attachment&sig=abc`,
      expires_at: '2026-12-21T00:00:00'
    })
    const wrapper = mountVideo({ oid: OID, title: '宣传片' })
    await flushPromises()

    expect(mocks.signAttachmentLink).toHaveBeenCalledWith(OID, '')
    const video = wrapper.host.querySelector('video')
    expect(video).not.toBeNull()
    expect(video?.getAttribute('src')).toContain(`/api/attachments/${OID}`)
    expect(video?.hasAttribute('controls')).toBe(true)
    expect(video?.hasAttribute('playsinline')).toBe(true)
    expect(video?.getAttribute('preload')).toBe('metadata')
    expect(wrapper.host.textContent).toContain('宣传片')
    wrapper.unmount()
  })

  it('shows a loading state while the attachment link is pending', async () => {
    let resolveSign!: (value: { url: string; expires_at: string }) => void
    mocks.signAttachmentLink.mockImplementation(
      () =>
        new Promise((resolve) => {
          resolveSign = resolve
        })
    )
    const wrapper = mountVideo({ oid: OID })
    await flushPromises()
    expect(wrapper.host.textContent).toContain('视频加载中')
    expect(wrapper.host.querySelector('video')).toBeNull()

    resolveSign({ url: `/api/attachments/${OID}?sig=ok`, expires_at: '1' })
    await flushPromises()
    expect(wrapper.host.querySelector('video')).not.toBeNull()
    wrapper.unmount()
  })

  it('shows a clear device-locked error and retries successfully', async () => {
    mocks.signAttachmentLink.mockRejectedValueOnce(
      new CanaryApiError('学海设备需要密码解锁后访问媒体库', 403)
    )
    const wrapper = mountVideo({ oid: OID })
    await flushPromises()

    expect(wrapper.host.querySelector('video')).toBeNull()
    expect(wrapper.host.textContent).toContain('学海设备需要验证密码')
    const retry = wrapper.host.querySelector<HTMLButtonElement>('.notification-video__retry')
    expect(retry).not.toBeNull()

    mocks.signAttachmentLink.mockResolvedValueOnce({
      url: `/api/attachments/${OID}?sig=ok`,
      expires_at: '1'
    })
    retry?.click()
    await flushPromises()
    expect(mocks.signAttachmentLink).toHaveBeenCalledTimes(2)
    expect(wrapper.host.querySelector('video')).not.toBeNull()
    wrapper.unmount()
  })

  it('shows an error with retry when signing fails for another reason', async () => {
    mocks.signAttachmentLink.mockRejectedValueOnce(
      new CanaryApiError('Attachment not found', 404)
    )
    const wrapper = mountVideo({ oid: OID })
    await flushPromises()

    expect(wrapper.host.querySelector('video')).toBeNull()
    expect(wrapper.host.textContent).toContain('视频附件不存在')
    expect(wrapper.host.querySelector('.notification-video__retry')).not.toBeNull()
    wrapper.unmount()
  })

  it('renders a direct source without signing or device unlock', async () => {
    const wrapper = mountVideo({
      src: STATIC_SRC,
      poster: STATIC_POSTER,
      title: '宣传片'
    })
    await flushPromises()

    expect(mocks.signAttachmentLink).not.toHaveBeenCalled()
    expect(mocks.isXuehaiDevice).not.toHaveBeenCalled()
    const video = wrapper.host.querySelector('video')
    expect(video).not.toBeNull()
    expect(video?.getAttribute('src')).toBe(STATIC_SRC)
    expect(video?.getAttribute('poster')).toBe(STATIC_POSTER)
    expect(video?.hasAttribute('controls')).toBe(true)
    expect(video?.hasAttribute('playsinline')).toBe(true)
    expect(video?.getAttribute('preload')).toBe('metadata')
    wrapper.unmount()
  })

  it('retries a direct video after a playback error', async () => {
    const wrapper = mountVideo({ src: STATIC_SRC })
    wrapper.host.querySelector('video')?.dispatchEvent(new Event('error'))
    await nextTick()
    expect(wrapper.host.querySelector('video')).toBeNull()
    expect(wrapper.host.textContent).toContain('视频播放失败')

    wrapper.host.querySelector<HTMLButtonElement>('.notification-video__retry')?.click()
    await nextTick()
    expect(wrapper.host.querySelector('video')).not.toBeNull()
    wrapper.unmount()
  })

  it('unlocks Xuehai devices and sends the token when signing', async () => {
    mocks.isXuehaiDevice.mockReturnValue(true)
    mocks.fetchProfile.mockResolvedValue({ _id: 'u1', id: '20260001' })
    mocks.verifyPassword.mockResolvedValue('unlock-token')
    mocks.signAttachmentLink.mockResolvedValue({
      url: `/api/attachments/${OID}?sig=ok`,
      expires_at: '1'
    })
    unregisterPrompt = registerDeviceUnlockPrompt(async () => 'secret')

    const wrapper = mountVideo({ oid: OID })
    await flushPromises()

    expect(mocks.fetchProfile).toHaveBeenCalledTimes(1)
    expect(mocks.verifyPassword).toHaveBeenCalledWith('20260001', 'secret')
    expect(mocks.signAttachmentLink).toHaveBeenCalledWith(OID, 'unlock-token')
    expect(wrapper.host.querySelector('video')).not.toBeNull()
    wrapper.unmount()
  })

  it('shows a clear message when device unlock is cancelled', async () => {
    mocks.isXuehaiDevice.mockReturnValue(true)
    unregisterPrompt = registerDeviceUnlockPrompt(async () => null)

    const wrapper = mountVideo({ oid: OID })
    await flushPromises()

    expect(mocks.signAttachmentLink).not.toHaveBeenCalled()
    expect(wrapper.host.textContent).toContain('已取消设备验证')
    expect(wrapper.host.querySelector('.notification-video__retry')).not.toBeNull()
    wrapper.unmount()
  })

  it('re-signs when oid changes and ignores stale responses', async () => {
    const resolvers: Array<(value: { url: string; expires_at: string }) => void> = []
    mocks.signAttachmentLink.mockImplementation(
      () =>
        new Promise((resolve) => {
          resolvers.push(resolve)
        })
    )
    const wrapper = mountVideo({ oid: OID })
    await flushPromises()
    await wrapper.setProps({ oid: OID2 })
    await flushPromises()
    expect(mocks.signAttachmentLink).toHaveBeenCalledTimes(2)

    resolvers[0]?.({ url: `/api/attachments/${OID}?sig=old`, expires_at: '1' })
    await flushPromises()
    expect(wrapper.host.querySelector('video')).toBeNull()

    resolvers[1]?.({ url: `/api/attachments/${OID2}?sig=new`, expires_at: '1' })
    await flushPromises()
    expect(wrapper.host.querySelector('video')?.getAttribute('src')).toContain(OID2)
    wrapper.unmount()
  })
})
