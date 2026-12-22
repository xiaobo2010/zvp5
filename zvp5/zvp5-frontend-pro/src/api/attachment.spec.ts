import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { API_BASE } from './http'
import { getAttachmentThumb } from './attachment'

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

describe('attachment thumb API', () => {
  it('fetches a historical thumb with auth and device headers', async () => {
    const blob = new Blob(['x'], { type: 'image/jpeg' })
    const fetchMock = vi.fn(async () => new Response(blob, { status: 200 }))
    vi.stubGlobal('fetch', fetchMock)

    const result = await getAttachmentThumb(OID.toUpperCase())
    expect(result).toBeInstanceOf(Blob)
    const [url, init] = fetchMock.mock.calls[0] as unknown as [string, RequestInit]
    expect(url).toBe(`${API_BASE}/attachments/${OID}/thumb`)
    const headers = init.headers as Headers
    expect(headers.get('Authorization')).toBe('Bearer access-token')
    expect(headers.get('Xuehai-Id')).toBe('31415926')
    expect(headers.get('X-Device-Unlock')).toBe('unlock-token')
  })

  it('rejects malformed ids before making a request', async () => {
    const fetchMock = vi.fn()
    vi.stubGlobal('fetch', fetchMock)
    await expect(getAttachmentThumb('not-an-oid')).rejects.toMatchObject({ status: 400 })
    expect(fetchMock).not.toHaveBeenCalled()
  })
})
