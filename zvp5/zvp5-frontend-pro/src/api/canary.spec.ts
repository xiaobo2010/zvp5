import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { CanaryApiError, signAttachmentLink } from './canary'

const OID = '64b7f0c2e1a3b4c5d6e7b010'

beforeEach(() => {
  localStorage.setItem('token', 'access-token')
})

afterEach(() => {
  localStorage.clear()
  vi.unstubAllGlobals()
  vi.restoreAllMocks()
})

describe('signAttachmentLink', () => {
  it('posts to /attachments/{oid}/link with auth, device unlock and envelope unwrap', async () => {
    const fetchMock = vi.fn(async () =>
      new Response(
        JSON.stringify({
          status: 'ok',
          code: 200,
          data: { url: `/api/attachments/${OID}?sig=signed`, expires_at: '2026-12-21T00:00:00' }
        }),
        { status: 200 }
      )
    )
    vi.stubGlobal('fetch', fetchMock)

    const result = await signAttachmentLink(OID, 'unlock-token')
    expect(result.url).toBe(`/api/attachments/${OID}?sig=signed`)

    const [url, init] = fetchMock.mock.calls[0] as unknown as [string, RequestInit]
    expect(url).toContain(`/attachments/${OID}/link`)
    expect(init.method).toBe('POST')
    const headers = init.headers as Headers
    expect(headers.get('Authorization')).toBe('Bearer access-token')
    expect(headers.get('X-Device-Unlock')).toBe('unlock-token')
  })

  it('rejects malformed attachment ids without issuing a request', async () => {
    const fetchMock = vi.fn()
    vi.stubGlobal('fetch', fetchMock)

    await expect(signAttachmentLink('not-an-oid')).rejects.toBeInstanceOf(CanaryApiError)
    expect(fetchMock).not.toHaveBeenCalled()
  })

  it('surfaces the 403 device-locked detail as CanaryApiError', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(async () =>
        new Response(JSON.stringify({ detail: '学海设备需要密码解锁后访问媒体库' }), {
          status: 403
        })
      )
    )

    await expect(signAttachmentLink(OID)).rejects.toMatchObject({
      name: 'CanaryApiError',
      status: 403,
      message: '学海设备需要密码解锁后访问媒体库'
    })
  })
})
