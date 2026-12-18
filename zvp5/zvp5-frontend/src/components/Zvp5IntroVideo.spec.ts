import { mount } from '@vue/test-utils'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import Zvp5IntroVideo from './Zvp5IntroVideo.vue'

describe('Zvp5IntroVideo', () => {
  beforeEach(() => {
    vi.spyOn(HTMLMediaElement.prototype, 'play').mockResolvedValue(undefined)
    vi.spyOn(HTMLMediaElement.prototype, 'pause').mockImplementation(() => {})
  })

  afterEach(() => {
    vi.useRealTimers()
    vi.restoreAllMocks()
    document.body.innerHTML = ''
  })

  it('renders a native video player with controls and waits for active before playing', async () => {
    const wrapper = mount(Zvp5IntroVideo, {
      props: { src: '/media/promo.mp4', poster: '/media/poster.jpg', active: false },
      attachTo: document.body
    })
    const video = document.body.querySelector('video')
    expect(video).not.toBeNull()
    expect(video?.getAttribute('controls')).not.toBeNull()
    expect(video?.getAttribute('src')).toBe('/media/promo.mp4')
    expect(HTMLMediaElement.prototype.play).not.toHaveBeenCalled()

    await wrapper.setProps({ active: true })
    expect(HTMLMediaElement.prototype.play).toHaveBeenCalled()

    wrapper.unmount()
  })

  it('fades out and emits done when the video ends', () => {
    vi.useFakeTimers()
    const wrapper = mount(Zvp5IntroVideo, {
      props: { src: '/media/promo.mp4', poster: '/media/poster.jpg' },
      attachTo: document.body
    })
    const video = document.body.querySelector('video')
    video?.dispatchEvent(new Event('ended'))

    expect(wrapper.emitted('done')).toBeUndefined()
    vi.advanceTimersByTime(600)
    expect(wrapper.emitted('done')).toHaveLength(1)

    wrapper.unmount()
  })

  it('supports skipping straight into the platform', async () => {
    vi.useFakeTimers()
    const wrapper = mount(Zvp5IntroVideo, {
      props: { src: '/media/promo.mp4', poster: '/media/poster.jpg' },
      attachTo: document.body
    })
    const skip = document.body.querySelector<HTMLButtonElement>('.zvp5-intro__skip')
    expect(skip).not.toBeNull()
    skip?.click()
    await wrapper.vm.$nextTick()

    expect(document.body.querySelector('.zvp5-intro')?.classList.contains('is-leaving')).toBe(true)
    vi.advanceTimersByTime(600)
    expect(wrapper.emitted('done')).toHaveLength(1)

    wrapper.unmount()
  })

  it('falls back to muted autoplay when sound autoplay is blocked', async () => {
    const play = vi.spyOn(HTMLMediaElement.prototype, 'play')
    play.mockRejectedValueOnce(new Error('NotAllowedError')).mockResolvedValueOnce(undefined)
    const wrapper = mount(Zvp5IntroVideo, {
      props: { src: '/media/promo.mp4', poster: '/media/poster.jpg' },
      attachTo: document.body
    })
    await Promise.resolve()
    await Promise.resolve()

    expect(play).toHaveBeenCalledTimes(2)
    const video = document.body.querySelector('video')
    expect(video?.muted).toBe(true)

    wrapper.unmount()
  })
})
