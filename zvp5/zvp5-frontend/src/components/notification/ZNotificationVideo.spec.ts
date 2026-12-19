import { flushPromises, mount } from '@vue/test-utils'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import ZNotificationVideo from './ZNotificationVideo.vue'

const { signLinkSpy } = vi.hoisted(() => ({
  signLinkSpy: vi.fn()
}))

vi.mock('@/api/attachment/manage', () => ({
  signLink: signLinkSpy
}))

vi.mock('vue-i18n', () => ({
  useI18n: () => ({ t: (key: string) => key })
}))

const OID = '64b7f0c2e1a3b4c5d6e7b010'

beforeEach(() => {
  signLinkSpy.mockReset()
})

describe('ZNotificationVideo', () => {
  it('signs an attachment link and renders it in the video player', async () => {
    signLinkSpy.mockResolvedValue({
      url: `/api/attachments/${OID}?exp=1&purpose=attachment&sig=abc`,
      expires_at: 1
    })
    const wrapper = mount(ZNotificationVideo, { props: { oid: OID, title: '宣传片' } })
    await flushPromises()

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
})
