import { flushPromises, mount } from '@vue/test-utils'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import ZNotificationVideo from './ZNotificationVideo.vue'

const { signLinkSpy, getXuehaiIdSpy, ensureDeviceUnlockSpy } = vi.hoisted(() => ({
  signLinkSpy: vi.fn(),
  getXuehaiIdSpy: vi.fn(),
  ensureDeviceUnlockSpy: vi.fn()
}))

vi.mock('@/api/attachment/manage', () => ({
  signLink: signLinkSpy
}))

vi.mock('@/plugins/ua', () => ({
  getXuehaiId: getXuehaiIdSpy
}))

vi.mock('@/plugins/device-unlock', () => ({
  ensureDeviceUnlock: ensureDeviceUnlockSpy,
  DEVICE_UNLOCK_REASON: 'test'
}))

vi.mock('vue-i18n', () => ({
  useI18n: () => ({ t: (key: string) => key })
}))

const OID = '64b7f0c2e1a3b4c5d6e7b010'
const OID2 = '64b7f0c2e1a3b4c5d6e7b011'
const STATIC_SRC = '/media/zvp5-intro.mp4'
const STATIC_POSTER = '/media/zvp5-intro-poster.jpg'

beforeEach(() => {
  signLinkSpy.mockReset()
  getXuehaiIdSpy.mockReset()
  ensureDeviceUnlockSpy.mockReset()
  getXuehaiIdSpy.mockReturnValue(0)
  ensureDeviceUnlockSpy.mockResolvedValue(undefined)
})

describe('ZNotificationVideo', () => {
  it('signs an attachment link and renders it in the video player', async () => {
    getXuehaiIdSpy.mockReturnValue(123)
    signLinkSpy.mockResolvedValue({
      url: `/api/attachments/${OID}?exp=1&purpose=attachment&sig=abc`,
      expires_at: 1
    })
    const wrapper = mount(ZNotificationVideo, { props: { oid: OID, title: '宣传片' } })
    await flushPromises()

    expect(ensureDeviceUnlockSpy).toHaveBeenCalledTimes(1)
    expect(signLinkSpy).toHaveBeenCalledWith(OID)
    const video = wrapper.find('video')
    expect(video.exists()).toBe(true)
    expect(video.attributes('src')).toContain(`/api/attachments/${OID}`)
    expect(video.attributes('controls')).toBeDefined()
    expect(wrapper.text()).toContain('宣传片')
    wrapper.unmount()
  })

  it('shows an error with retry when signing fails', async () => {
    signLinkSpy.mockRejectedValueOnce(new Error('forbidden'))
    const wrapper = mount(ZNotificationVideo, { props: { oid: OID } })
    await flushPromises()

    expect(wrapper.find('video').exists()).toBe(false)
    expect(wrapper.text()).toContain('notificationCenter.videoError')

    signLinkSpy.mockResolvedValueOnce({
      url: `/api/attachments/${OID}?sig=ok`,
      expires_at: 1
    })
    await wrapper.find('.z-notification-video__retry').trigger('click')
    await flushPromises()
    expect(wrapper.find('video').exists()).toBe(true)
    wrapper.unmount()
  })

  it('renders a direct source without signing or device unlock', async () => {
    getXuehaiIdSpy.mockReturnValue(123)
    const wrapper = mount(ZNotificationVideo, {
      props: { src: STATIC_SRC, poster: STATIC_POSTER, title: '宣传片' }
    })
    await flushPromises()

    expect(signLinkSpy).not.toHaveBeenCalled()
    expect(ensureDeviceUnlockSpy).not.toHaveBeenCalled()
    const video = wrapper.find('video')
    expect(video.exists()).toBe(true)
    expect(video.attributes('src')).toBe(STATIC_SRC)
    expect(video.attributes('poster')).toBe(STATIC_POSTER)
    expect(video.attributes('controls')).toBeDefined()
    expect(wrapper.text()).toContain('宣传片')
    wrapper.unmount()
  })

  it('reacts to direct src and poster prop changes', async () => {
    const wrapper = mount(ZNotificationVideo, {
      props: { src: '/media/old.mp4', poster: '/media/old.jpg', title: '旧' }
    })
    expect(wrapper.find('video').attributes('src')).toBe('/media/old.mp4')

    await wrapper.setProps({ src: STATIC_SRC, poster: STATIC_POSTER, title: '新' })
    const video = wrapper.find('video')
    expect(video.attributes('src')).toBe(STATIC_SRC)
    expect(video.attributes('poster')).toBe(STATIC_POSTER)
    expect(wrapper.text()).toContain('新')
    wrapper.unmount()
  })

  it('drops stale attachment requests when switching to a direct source', async () => {
    let resolveSign:
      | ((value: { url: string; expires_at: number }) => void)
      | undefined
    signLinkSpy.mockImplementation(
      () =>
        new Promise<{ url: string; expires_at: number }>((resolve) => {
          resolveSign = resolve
        })
    )
    const wrapper = mount(ZNotificationVideo, { props: { oid: OID } })
    await flushPromises()
    expect(wrapper.text()).toContain('notificationCenter.videoLoading')

    await wrapper.setProps({ src: STATIC_SRC, poster: STATIC_POSTER, title: '宣传片' })
    await flushPromises()
    expect(wrapper.find('video').attributes('src')).toBe(STATIC_SRC)
    expect(wrapper.find('video').attributes('poster')).toBe(STATIC_POSTER)

    resolveSign?.({ url: `/api/attachments/${OID}?sig=old`, expires_at: 1 })
    await flushPromises()
    expect(wrapper.find('video').attributes('src')).toBe(STATIC_SRC)
    wrapper.unmount()
  })

  it('re-signs when oid changes and ignores stale responses', async () => {
    const resolvers: Array<(value: { url: string; expires_at: number }) => void> = []
    signLinkSpy.mockImplementation(
      () =>
        new Promise<{ url: string; expires_at: number }>((resolve) => {
          resolvers.push(resolve)
        })
    )
    const wrapper = mount(ZNotificationVideo, { props: { oid: OID } })
    await flushPromises()
    await wrapper.setProps({ oid: OID2 })
    await flushPromises()
    expect(signLinkSpy).toHaveBeenCalledTimes(2)

    resolvers[0]?.({ url: `/api/attachments/${OID}?sig=old`, expires_at: 1 })
    await flushPromises()
    expect(wrapper.find('video').exists()).toBe(false)

    resolvers[1]?.({ url: `/api/attachments/${OID2}?sig=new`, expires_at: 1 })
    await flushPromises()
    expect(wrapper.find('video').attributes('src')).toContain(OID2)
    wrapper.unmount()
  })
})
