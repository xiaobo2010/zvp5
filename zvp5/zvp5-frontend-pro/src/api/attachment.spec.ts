import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { API_BASE } from './http'
import { getAttachmentThumb, uploadAgentImages } from './attachment'

const mocks = vi.hoisted(() => ({
  xuehaiId: '31415926',
  unlockToken: 'unlock-token'
}))

vi.mock('./canary', () => ({
  currentXuehaiId: () => mocks.xuehaiId
}))

vi.mock('@/utils/deviceUnlock', () => ({
  cachedUnlockToken: () => mocks.unlockToken
}))

const OID = '64b7f0c2e1a3b4c5d6e7b010'

beforeEach(() => {
  localStorage.setItem('token', 'access-token')
  mocks.xuehaiId = '31415926'
  mocks.unlockToken = 'unlock-token'
})

afterEach(() => {
  localStorage.clear()
  vi.unstubAllGlobals()
})

describe('agent image attachment API', () => {
  it('uploads a photo as purpose=agent with auth and device unlock headers', async () => {
    const fetchMock = vi.fn(async () =>
      new Response(
        JSON.stringify({
          status: 'ok',
          code: 201,
          data: { _id: OID, mime: 'image/png', size: 3 }
        }),
        { status: 201 }
      )
    )
    vi.stubGlobal('fetch', fetchMock)

    const file = new File(['abc'], 'photo.png', { type: 'image/png' })
    const results = await uploadAgentImages([file])

    expect(results).toEqual([{ _id: OID, mime: 'image/png', size: 3 }])
    const [url, init] = fetchMock.mock.calls[0] as unknown as [string, RequestInit]
    expect(url).toBe(`${API_BASE}/attachments`)
    expect(init.method).toBe('POST')
    const headers = init.headers as Headers
    expect(headers.get('Authorization')).toBe('Bearer access-token')
    expect(headers.get('Xuehai-Id')).toBe('31415926')
    expect(headers.get('X-Device-Unlock')).toBe('unlock-token')
    const form = init.body as FormData
    expect(form.get('purpose')).toBe('agent')
    expect((form.get('file') as File).name).toBe('photo.png')
  })

  it('omits device headers on normal browsers', async () => {
    mocks.xuehaiId = ''
    const fetchMock = vi.fn(async () =>
      new Response(JSON.stringify({ status: 'ok', data: { _id: OID } }), { status: 201 })
    )
    vi.stubGlobal('fetch', fetchMock)

    await uploadAgentImages([new File(['x'], 'a.png', { type: 'image/png' })])
    const [, init] = fetchMock.mock.calls[0] as unknown as [string, RequestInit]
    const headers = init.headers as Headers
    expect(headers.get('Authorization')).toBe('Bearer access-token')
    expect(headers.has('Xuehai-Id')).toBe(false)
    expect(headers.has('X-Device-Unlock')).toBe(false)
  })

  it('surfaces the 403 device-locked detail as an ApiError', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(async () =>
        new Response(JSON.stringify({ detail: '学海设备需要密码解锁后访问媒体库' }), {
          status: 403
        })
      )
    )
    await expect(
      uploadAgentImages([new File(['x'], 'a.png', { type: 'image/png' })])
    ).rejects.toMatchObject({
      name: 'ApiError',
      status: 403,
      message: '学海设备需要密码解锁后访问媒体库'
    })
  })

  it('fetches thumbnails with auth and device unlock headers', async () => {
    const fetchMock = vi.fn(async () => new Response('jpeg-bytes', { status: 200 }))
    vi.stubGlobal('fetch', fetchMock)

    const blob = await getAttachmentThumb(OID.toUpperCase())
    expect(blob.size).toBe(10)

    const [url, init] = fetchMock.mock.calls[0] as unknown as [string, RequestInit]
    expect(url).toBe(`${API_BASE}/attachments/${OID}/thumb`)
    expect(init.method).toBe('GET')
    const headers = init.headers as Headers
    expect(headers.get('Authorization')).toBe('Bearer access-token')
    expect(headers.get('Xuehai-Id')).toBe('31415926')
    expect(headers.get('X-Device-Unlock')).toBe('unlock-token')
  })

  it('rejects malformed attachment ids without a request', async () => {
    const fetchMock = vi.fn()
    vi.stubGlobal('fetch', fetchMock)
    await expect(getAttachmentThumb('not-an-oid')).rejects.toMatchObject({ status: 400 })
    expect(fetchMock).not.toHaveBeenCalled()
  })
})
