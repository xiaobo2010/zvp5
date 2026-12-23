import { createApp, h, nextTick } from 'vue'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import NotificationVideo from './NotificationVideo.vue'

const mocks = vi.hoisted(() => ({
  resolveStaticMediaSource: vi.fn()
}))

vi.mock('@/utils/mediaCache', () => ({
  resolveStaticMediaSource: mocks.resolveStaticMediaSource
}))

async function flush() {
  await Promise.resolve()
  await nextTick()
  await new Promise((resolve) => setTimeout(resolve, 0))
  await nextTick()
}

describe('NotificationVideo 前端媒体缓存', () => {
  let host: HTMLElement | undefined
  let app: ReturnType<typeof createApp> | undefined

  beforeEach(() => {
    mocks.resolveStaticMediaSource.mockReset()
    vi.spyOn(URL, 'createObjectURL').mockReturnValue('blob:cached-media')
    vi.spyOn(URL, 'revokeObjectURL').mockImplementation(() => {})
  })

  afterEach(() => {
    app?.unmount()
    host?.remove()
    app = undefined
    host = undefined
    vi.restoreAllMocks()
  })

  it('宣传片与海报走同一媒体缓存解析并在卸载时释放对象 URL', async () => {
    mocks.resolveStaticMediaSource.mockImplementation(async (url: string) => ({
      src: `blob:cached:${url}`,
      revoke: vi.fn()
    }))
    host = document.createElement('div')
    document.body.appendChild(host)
    app = createApp({
      render: () =>
        h(NotificationVideo, {
          src: '/media/zvp5-intro.mp4',
          poster: '/media/zvp5-intro-poster.jpg',
          title: '宣传片'
        })
    })
    app.mount(host)
    await flush()

    expect(mocks.resolveStaticMediaSource).toHaveBeenCalledWith('/media/zvp5-intro.mp4')
    expect(mocks.resolveStaticMediaSource).toHaveBeenCalledWith('/media/zvp5-intro-poster.jpg')
    const video = host.querySelector('video')
    expect(video?.getAttribute('src')).toBe('blob:cached:/media/zvp5-intro.mp4')
    expect(video?.getAttribute('poster')).toBe('blob:cached:/media/zvp5-intro-poster.jpg')

    const calls = mocks.resolveStaticMediaSource.mock.results.map(
      (entry) => (entry.value as Promise<{ revoke: () => void }>)
    )
    const results = await Promise.all(calls)
    app.unmount()
    app = undefined
    for (const result of results) {
      expect(result.revoke).toHaveBeenCalled()
    }
  })
})

describe('NotificationVideo 缓存播放失败回退直连', () => {
  let host: HTMLElement | undefined
  let app: ReturnType<typeof createApp> | undefined

  beforeEach(() => {
    mocks.resolveStaticMediaSource.mockReset()
    vi.spyOn(URL, 'createObjectURL').mockReturnValue('blob:cached-media')
    vi.spyOn(URL, 'revokeObjectURL').mockImplementation(() => {})
  })

  afterEach(() => {
    app?.unmount()
    host?.remove()
    app = undefined
    host = undefined
    vi.restoreAllMocks()
  })

  it('blob 视频报错时自动改用原始静态地址', async () => {
    mocks.resolveStaticMediaSource.mockImplementation(async (url: string) => ({
      src: `blob:cached:${url}`,
      revoke: vi.fn()
    }))
    host = document.createElement('div')
    document.body.appendChild(host)
    app = createApp({
      render: () =>
        h(NotificationVideo, {
          src: '/media/zvp5-intro.mp4',
          poster: '/media/zvp5-intro-poster.jpg',
          title: '宣传片'
        })
    })
    app.mount(host)
    await flush()

    let video = host.querySelector('video')
    expect(video?.getAttribute('src')).toBe('blob:cached:/media/zvp5-intro.mp4')
    expect(video?.getAttribute('poster')).toBe('blob:cached:/media/zvp5-intro-poster.jpg')

    video?.dispatchEvent(new Event('error'))
    await flush()

    video = host.querySelector('video')
    expect(video).not.toBeNull()
    expect(video?.getAttribute('src')).toBe('/media/zvp5-intro.mp4')
    expect(video?.getAttribute('poster')).toBe('/media/zvp5-intro-poster.jpg')
  })
})
