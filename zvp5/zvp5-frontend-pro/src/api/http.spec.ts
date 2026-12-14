import { afterEach, describe, expect, it, vi } from 'vitest'
import { ApiError, apiRequest } from './http'

describe('ApiError 请求编号', () => {
  afterEach(() => {
    vi.unstubAllGlobals()
  })

  it('从 X-AI-Request-Id 响应头填充 requestId', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(async () =>
        new Response(JSON.stringify({ detail: 'AI_RUN_PROVIDER_CONFLICT' }), {
          status: 409,
          headers: { 'X-AI-Request-Id': 'req-409' }
        })
      )
    )

    await expect(apiRequest('/ai/conversations/x/runs')).rejects.toMatchObject({
      name: 'ApiError',
      status: 409,
      code: 'AI_RUN_PROVIDER_CONFLICT',
      requestId: 'req-409'
    })
  })

  it('没有响应头时 requestId 为 null', () => {
    const error = new ApiError('boom', 500, 'AI_UPSTREAM_ERROR')
    expect(error.requestId).toBeNull()
  })
})
