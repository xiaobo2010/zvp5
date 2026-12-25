import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { API_BASE } from './http'
import {
  AI_REQUEST_TIMEOUT_MS,
  deleteConversation,
  fetchRunDetail,
  updateConversation
} from './ai-chat'

beforeEach(() => {
  localStorage.setItem('token', 'access-token')
})

afterEach(() => {
  localStorage.clear()
  vi.useRealTimers()
  vi.unstubAllGlobals()
})

describe('updateConversation', () => {
  it('sends PATCH /ai/conversations/{oid} with the title payload and unwraps the envelope', async () => {
    const fetchMock = vi.fn(async () =>
      new Response(
        JSON.stringify({
          status: 'ok',
          code: 200,
          data: {
            oid: 'abc123',
            mode: 'agent',
            title: '新标题',
            model: 'model-a',
            status: 'active',
            tokens: { prompt: 0, completion: 0, total: 0 },
            context: { tokens: 0, limit: 0, ratio: 0 },
            compaction: { upto_seq: 0, summarized: false, degraded_at: null },
            message_count: 2,
            created_at: '2026-12-22 10:00:00',
            updated_at: '2026-12-22 10:05:00'
          }
        }),
        { status: 200 }
      )
    )
    vi.stubGlobal('fetch', fetchMock)

    const updated = await updateConversation('abc123', { title: '新标题' })

    expect(updated.title).toBe('新标题')
    const [url, init] = fetchMock.mock.calls[0] as unknown as [string, RequestInit]
    expect(url).toBe(`${API_BASE}/ai/conversations/abc123`)
    expect(init.method).toBe('PATCH')
    expect(init.credentials).toBe('include')
    expect(JSON.parse(String(init.body))).toEqual({ title: '新标题' })
    const headers = init.headers as Headers
    expect(headers.get('Authorization')).toBe('Bearer access-token')
    expect(headers.get('Content-Type')).toBe('application/json')
  })

  it('encodes the conversation oid and surfaces AI errors', async () => {
    const fetchMock = vi.fn(async () =>
      new Response(
        JSON.stringify({
          error: {
            message: 'conversation not found',
            type: 'not_found',
            code: 'AI_CONVERSATION_NOT_FOUND'
          }
        }),
        { status: 404, headers: { 'X-AI-Request-Id': 'req-404' } }
      )
    )
    vi.stubGlobal('fetch', fetchMock)

    await expect(updateConversation('a/b', { title: 'x' })).rejects.toMatchObject({
      name: 'ApiError',
      status: 404,
      code: 'AI_CONVERSATION_NOT_FOUND',
      requestId: 'req-404'
    })
    const [url] = fetchMock.mock.calls[0] as unknown as [string]
    expect(url).toBe(`${API_BASE}/ai/conversations/a%2Fb`)
  })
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

describe('fetchRunDetail 轮询信号与超时', () => {
  it('透传外部 AbortSignal 并中止底层 fetch', async () => {
    let capturedSignal: AbortSignal | undefined
    vi.stubGlobal(
      'fetch',
      vi.fn((_url: string, init?: RequestInit) => {
        capturedSignal = init?.signal ?? undefined
        return new Promise<Response>((_resolve, reject) => {
          init?.signal?.addEventListener('abort', () => {
            const error = new Error('aborted')
            error.name = 'AbortError'
            reject(error)
          })
        })
      })
    )
    const controller = new AbortController()
    const pending = fetchRunDetail('run-1', 0, 3, controller.signal)
    await Promise.resolve()
    expect(capturedSignal?.aborted).toBe(false)
    controller.abort()
    await expect(pending).rejects.toMatchObject({ name: 'AbortError' })
    expect(capturedSignal?.aborted).toBe(true)
  })

  it('超时后中止 fetch 并抛出 AI_TIMEOUT', async () => {
    vi.useFakeTimers()
    let capturedSignal: AbortSignal | undefined
    vi.stubGlobal(
      'fetch',
      vi.fn((_url: string, init?: RequestInit) => {
        capturedSignal = init?.signal ?? undefined
        return new Promise<Response>(() => {})
      })
    )
    const pending = fetchRunDetail('run-1', 0, 0)
    const assertion = expect(pending).rejects.toMatchObject({
      name: 'ApiError',
      code: 'AI_TIMEOUT'
    })
    await vi.advanceTimersByTimeAsync(AI_REQUEST_TIMEOUT_MS)
    await assertion
    expect(capturedSignal?.aborted).toBe(true)
  })

  it('401 时清除本地 token 并抛出 UNAUTHORIZED', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(async () => new Response(JSON.stringify({ error: { message: 'expired' } }), { status: 401 }))
    )
    await expect(fetchRunDetail('run-1')).rejects.toMatchObject({
      name: 'ApiError',
      status: 401,
      code: 'UNAUTHORIZED'
    })
    expect(localStorage.getItem('token')).toBeNull()
  })
})
