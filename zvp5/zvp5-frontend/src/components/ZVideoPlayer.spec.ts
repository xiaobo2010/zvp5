import { mount } from '@vue/test-utils'
import { describe, expect, it, vi } from 'vitest'
import ZVideoPlayer from './ZVideoPlayer.vue'

vi.mock('vue-i18n', () => ({
  useI18n: () => ({ t: (key: string) => key })
}))

describe('ZVideoPlayer', () => {
  it('renders native controls and emits retry after a playback error', async () => {
    const wrapper = mount(ZVideoPlayer, {
      props: { src: '/api/attachments/video?sig=x', title: '宣传片' }
    })
    const video = wrapper.find('video')
    expect(video.exists()).toBe(true)
    expect(video.attributes('controls')).toBeDefined()
    expect(video.attributes('playsinline')).toBeDefined()
    expect(video.attributes('preload')).toBe('metadata')

    await video.trigger('error')
    expect(wrapper.find('video').exists()).toBe(false)
    expect(wrapper.text()).toContain('notificationCenter.videoError')

    await wrapper.find('.z-video-player__retry').trigger('click')
    expect(wrapper.emitted('retry')).toHaveLength(1)
    expect(wrapper.find('video').exists()).toBe(true)
  })
})
