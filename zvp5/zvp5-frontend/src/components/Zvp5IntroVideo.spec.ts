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
    expect(video?.getAttribute('controlslist')).toContain('nodownload')
    expect(video?.getAttribute('src')).toBe('/media/promo.mp4')
    expect(HTMLMediaElement.prototype.play).not.toHaveBeenCalled()

    await wrapper.setProps({ active: true })
    expect(HTMLMediaElement.prototype.play).toHaveBeenCalled()

    wrapper.unmount()
  })

  it('fades out and emits done when the video ends', async () => {
    vi.useFakeTimers()
    const wrapper = mount(Zvp5IntroVideo, {
      props: { src: '/media/promo.mp4', poster: '/media/poster.jpg' },
      attachTo: document.body
    })
    const video = document.body.querySelector('video')
    video?.dispatchEvent(new Event('ended'))
    await wrapper.vm.$nextTick()

    expect(document.body.querySelector('.zvp5-intro')?.classList.contains('is-leaving')).toBe(true)
    expect(wrapper.emitted('done')).toBeUndefined()
    vi.advanceTimersByTime(600)
    expect(wrapper.emitted('done')).toHaveLength(1)

    wrapper.unmount()
  })

  it('does not offer skip or keyboard escape', async () => {
    vi.useFakeTimers()
    const wrapper = mount(Zvp5IntroVideo, {
      props: { src: '/media/promo.mp4', poster: '/media/poster.jpg' },
      attachTo: document.body
    })
    expect(document.body.querySelector('.zvp5-intro__skip')).toBeNull()
    window.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape' }))
    await wrapper.vm.$nextTick()
    expect(wrapper.emitted('done')).toBeUndefined()
    expect(document.body.querySelector('.zvp5-intro')?.classList.contains('is-leaving')).toBe(false)

    wrapper.unmount()
  })

  it('blocks skipping forward through the progress bar', async () => {
    const wrapper = mount(Zvp5IntroVideo, {
      props: { src: '/media/promo.mp4', poster: '/media/poster.jpg' },
      attachTo: document.body
    })
    const video = document.body.querySelector('video') as HTMLVideoElement
    let currentTime = 4
    Object.defineProperty(video, 'currentTime', {
      configurable: true,
      get: () => currentTime,
      set: (value: number) => {
        currentTime = value
      }
    })
    video.dispatchEvent(new Event('timeupdate'))
    video.currentTime = 30
    video.dispatchEvent(new Event('seeking'))

    expect(video.currentTime).toBe(4)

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
