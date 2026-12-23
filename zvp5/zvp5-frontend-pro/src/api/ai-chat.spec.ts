import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { API_BASE } from './http'
import { deleteConversation } from './ai-chat'

beforeEach(() => {
  localStorage.setItem('token', 'access-token')
})

afterEach(() => {
  localStorage.clear()
  vi.unstubAllGlobals()
})

describe('deleteConversation', () => {
  it('sends DELETE /ai/conversations/{oid} with bearer auth and unwraps the envelope', async () => {
    const fetchMock = vi.fn(async () =>
      new Response(
        JSON.stringify({
          status: 'ok',
          code: 200,
          data: { deleted: true, messages: 4, runs: 2 }
        }),
        { status: 200 }
      )
    )
    vi.stubGlobal('fetch', fetchMock)

    const result = await deleteConversation('abc123')

    expect(result).toEqual({ deleted: true, messages: 4, runs: 2 })
    const [url, init] = fetchMock.mock.calls[0] as unknown as [string, RequestInit]
    expect(url).toBe(`${API_BASE}/ai/conversations/abc123`)
    expect(init.method).toBe('DELETE')
    expect(init.credentials).toBe('include')
    const headers = init.headers as Headers
    expect(headers.get('Authorization')).toBe('Bearer access-token')
  })

  it('encodes the conversation oid', async () => {
    const fetchMock = vi.fn(async () =>
      new Response(JSON.stringify({ status: 'ok', data: { deleted: true } }), { status: 200 })
    )
    vi.stubGlobal('fetch', fetchMock)

    const result = await deleteConversation('a/b')

    expect(result).toEqual({ deleted: true, messages: 0, runs: 0 })
    const [url] = fetchMock.mock.calls[0] as unknown as [string]
    expect(url).toBe(`${API_BASE}/ai/conversations/a%2Fb`)
  })

  it('surfaces AI_RUN_CONFLICT as an ApiError with status and request id', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(async () =>
        new Response(
          JSON.stringify({
            error: {
              message: 'cancel the active run before deleting',
              type: 'conflict',
              code: 'AI_RUN_CONFLICT'
            }
          }),
          { status: 409, headers: { 'X-AI-Request-Id': 'req-conflict' } }
        )
      )
    )

    await expect(deleteConversation('abc123')).rejects.toMatchObject({
      name: 'ApiError',
      status: 409,
      code: 'AI_RUN_CONFLICT',
      requestId: 'req-conflict'
    })
  })
})
