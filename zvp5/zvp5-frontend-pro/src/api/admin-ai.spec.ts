import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { API_BASE } from './http'
import {
  fetchAiPromptDetail,
  fetchAiPromptStats,
  fetchAiPrompts
} from './admin-ai'

beforeEach(() => {
  localStorage.setItem('token', 'access-token')
})

afterEach(() => {
  localStorage.clear()
  vi.unstubAllGlobals()
})

describe('prompt audit API', () => {
  it('maps session_id on list rows and sends the session_id filter', async () => {
    const fetchMock = vi.fn(async () =>
      new Response(
        JSON.stringify({
          status: 'ok',
          code: 200,
          data: {
            items: [
              {
                oid: 'prompt-1',
                user_oid: 'user-1',
                user_name: '张三',
                purpose: 'chat',
                session_id: 'session-abc',
                roles_snapshot: 'student',
                prompt_chars: 12,
                created_at: '2026-12-20 10:00:00'
              },
              {
                oid: 'prompt-2',
                user_oid: null,
                user_name: '未知用户',
                purpose: 'chat',
                session_id: null,
                roles_snapshot: '',
                prompt_chars: 0,
                created_at: '2026-12-20 11:00:00'
              }
            ]
          },
          metadata: { size: 2 }
        }),
        { status: 200 }
      )
    )
    vi.stubGlobal('fetch', fetchMock)

    const page = await fetchAiPrompts(2, 20, 14, 'user-1', ' session-abc ')

    expect(page.total).toBe(2)
    expect(page.rows[0]?.sessionId).toBe('session-abc')
    expect(page.rows[1]?.sessionId).toBeNull()

    const [url] = fetchMock.mock.calls[0] as unknown as [string]
    const parsed = new URL(url)
    expect(parsed.origin + parsed.pathname).toBe(`${API_BASE}/ai/prompts`)
    expect(parsed.searchParams.get('page')).toBe('2')
    expect(parsed.searchParams.get('perpage')).toBe('20')
    expect(parsed.searchParams.get('days')).toBe('14')
    expect(parsed.searchParams.get('user_oid')).toBe('user-1')
    expect(parsed.searchParams.get('session_id')).toBe('session-abc')
  })

  it('omits session_id when the filter is blank', async () => {
    const fetchMock = vi.fn(async () =>
      new Response(
        JSON.stringify({
          status: 'ok',
          code: 200,
          data: { items: [] }
        }),
        { status: 200 }
      )
    )
    vi.stubGlobal('fetch', fetchMock)

    await fetchAiPrompts()

    const [url] = fetchMock.mock.calls[0] as unknown as [string]
    const parsed = new URL(url)
    expect(parsed.searchParams.has('session_id')).toBe(false)
  })

  it('maps session_id on the prompt detail payload', async () => {
    const fetchMock = vi.fn(async () =>
      new Response(
        JSON.stringify({
          status: 'ok',
          code: 200,
          data: {
            oid: 'prompt-1',
            request_id: 'req-1',
            user_oid: 'user-1',
            user_name: '张三',
            purpose: 'chat',
            session_id: 'session-abc',
            roles_snapshot: 'student',
            prompt_text: 'hello',
            answer_text: 'hi',
            tool_calls: [],
            refused: false,
            warned: false,
            created_at: '2026-12-20 10:00:00'
          }
        }),
        { status: 200 }
      )
    )
    vi.stubGlobal('fetch', fetchMock)

    const detail = await fetchAiPromptDetail('prompt-1')

    expect(detail.sessionId).toBe('session-abc')
    const [url] = fetchMock.mock.calls[0] as unknown as [string]
    expect(url).toBe(`${API_BASE}/ai/prompts/prompt-1`)
  })

  it('normalizes prompt session stats and forwards query parameters', async () => {
    const fetchMock = vi.fn(async () =>
      new Response(
        JSON.stringify({
          status: 'ok',
          code: 200,
          data: {
            total: 12,
            session_count: 3,
            sessions: [
              {
                session_id: 'session-abc',
                prompts: 5,
                users: 2,
                first_at: '2026-12-20 09:00:00',
                last_at: '2026-12-21 10:30:00'
              },
              {
                session_id: null,
                prompts: 2,
                users: 1,
                first_at: '2026-12-22 08:00:00',
                last_at: '2026-12-22 09:00:00'
              }
            ]
          }
        }),
        { status: 200 }
      )
    )
    vi.stubGlobal('fetch', fetchMock)

    const rangeStart = new Date('2026-12-01T00:00:00Z')
    const rangeEnd = new Date('2026-12-25T00:00:00Z')
    const stats = await fetchAiPromptStats({
      days: 30,
      timeStart: rangeStart,
      timeEnd: rangeEnd,
      userOid: ' user-1 ',
      purpose: 'chat',
      sessionId: ' session-abc ',
      limit: 5
    })

    expect(stats.total).toBe(12)
    expect(stats.sessionCount).toBe(3)
    expect(stats.sessions[0]).toEqual({
      sessionId: 'session-abc',
      prompts: 5,
      users: 2,
      firstAt: '2026-12-20 09:00:00',
      lastAt: '2026-12-21 10:30:00'
    })
    expect(stats.sessions[1]?.sessionId).toBeNull()

    const [url] = fetchMock.mock.calls[0] as unknown as [string]
    const parsed = new URL(url)
    expect(parsed.origin + parsed.pathname).toBe(`${API_BASE}/ai/prompts/stats`)
    expect(parsed.searchParams.has('days')).toBe(false)
    expect(parsed.searchParams.get('time_start')).toBe(
      String(Math.floor(rangeStart.getTime() / 1000))
    )
    expect(parsed.searchParams.get('time_end')).toBe(
      String(Math.floor(rangeEnd.getTime() / 1000))
    )
    expect(parsed.searchParams.get('user_oid')).toBe('user-1')
    expect(parsed.searchParams.get('purpose')).toBe('chat')
    expect(parsed.searchParams.get('session_id')).toBe('session-abc')
    expect(parsed.searchParams.get('limit')).toBe('5')
  })

  it('accepts numeric epoch seconds and omits days when only one bound is given', async () => {
    const fetchMock = vi.fn(async () =>
      new Response(
        JSON.stringify({ status: 'ok', code: 200, data: { total: 0, session_count: 0, sessions: [] } }),
        { status: 200 }
      )
    )
    vi.stubGlobal('fetch', fetchMock)

    await fetchAiPromptStats({ timeStart: 1790812800.9, days: 30 })

    const [url] = fetchMock.mock.calls[0] as unknown as [string]
    const parsed = new URL(url)
    expect(parsed.searchParams.get('time_start')).toBe('1790812800')
    expect(parsed.searchParams.has('time_end')).toBe(false)
    expect(parsed.searchParams.has('days')).toBe(false)
  })

  it('uses the 7 day / 20 session defaults for prompt stats', async () => {
    const fetchMock = vi.fn(async () =>
      new Response(
        JSON.stringify({ status: 'ok', code: 200, data: { total: 0, session_count: 0, sessions: [] } }),
        { status: 200 }
      )
    )
    vi.stubGlobal('fetch', fetchMock)

    const stats = await fetchAiPromptStats()

    expect(stats).toEqual({ total: 0, sessionCount: 0, sessions: [] })
    const [url] = fetchMock.mock.calls[0] as unknown as [string]
    const parsed = new URL(url)
    expect(parsed.searchParams.get('days')).toBe('7')
    expect(parsed.searchParams.get('limit')).toBe('20')
  })
})
