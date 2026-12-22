import { afterEach, describe, expect, it, vi } from 'vitest'
import {
  clearAgentImageCache,
  computeAgentImageTargetBytes,
  getMediaCacheBudget,
  isCacheableStaticMediaUrl,
  resolveStaticMediaSource
} from './mediaCache'
import { blobToDataUrl, newAgentImageId } from './agentImageCompression'

describe('mediaCache', () => {
  afterEach(() => {
    vi.restoreAllMocks()
  })

  it('只缓存同源 /media/ 静态资源', () => {
    expect(isCacheableStaticMediaUrl('/media/zvp5-intro.mp4')).toBe(true)
    expect(isCacheableStaticMediaUrl('/media/zvp5-intro-poster.jpg')).toBe(true)
    expect(isCacheableStaticMediaUrl('https://evil.example/media/a.mp4')).toBe(false)
    expect(isCacheableStaticMediaUrl('//evil.example/media/a.mp4')).toBe(false)
    expect(isCacheableStaticMediaUrl('/api/attachments/1')).toBe(false)
  })

  it('无 IndexedDB 时原样返回地址且不发起额外请求', async () => {
    const fetchSpy = vi.spyOn(globalThis, 'fetch')
    const result = await resolveStaticMediaSource('/media/zvp5-intro.mp4')
    expect(result.src).toBe('/media/zvp5-intro.mp4')
    expect(fetchSpy).not.toHaveBeenCalled()
    result.revoke()
  })

  it('动态预算按可用空间计算并夹在上下限内', async () => {
    Object.defineProperty(navigator, 'storage', {
      configurable: true,
      value: { estimate: vi.fn().mockResolvedValue({ quota: 1024 * 1024 * 1024, usage: 0 }) }
    })
    expect(await getMediaCacheBudget()).toBe(64 * 1024 * 1024)

    Object.defineProperty(navigator, 'storage', {
      configurable: true,
      value: { estimate: vi.fn().mockResolvedValue({ quota: 100 * 1024 * 1024, usage: 50 * 1024 * 1024 }) }
    })
    expect(await getMediaCacheBudget()).toBe(8 * 1024 * 1024)

    delete (navigator as unknown as { storage?: unknown }).storage
  })

  it('agent 图片压缩目标随预算动态变化且有上下限', async () => {
    Object.defineProperty(navigator, 'storage', {
      configurable: true,
      value: { estimate: vi.fn().mockResolvedValue({ quota: 1024 * 1024 * 1024, usage: 0 }) }
    })
    const target = await computeAgentImageTargetBytes()
    expect(target).toBeLessThanOrEqual(900 * 1024)
    expect(target).toBeGreaterThanOrEqual(120 * 1024)
  })

  it('blobToDataUrl 与 id 生成器可用', async () => {
    const url = await blobToDataUrl(new Blob(['abc'], { type: 'image/png' }))
    expect(url).toMatch(/^data:image\/png;base64,/)
    expect(newAgentImageId()).toMatch(/^[A-Za-z0-9_-]{8,64}$/)
  })

  it('清空缓存函数在没有 IndexedDB 时可安全调用', async () => {
    await expect(clearAgentImageCache()).resolves.toBeUndefined()
  })
})
