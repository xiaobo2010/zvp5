import { afterEach, describe, expect, it, vi } from 'vitest'
import { AiRequestError } from './errors'
import { streamRunEvents } from './runEvents'

/** 最小 fetch 替身：只实现 runEvents.ts 用到的字段。 */
function fakeResponse(chunks: Array<string | Uint8Array>, requestId = 'req-1') {
  let index = 0
  const reader = {
    async read() {
      if (index >= chunks.length) {
        return { done: true, value: undefined }
      }
      const item = chunks[index++]
      return {
        done: false,
        value: typeof item === 'string' ? new TextEncoder().encode(item) : item
      }
    },
    releaseLock() {}
  }
  return {
    ok: true,
    status: 200,
    headers: { get: (name: string) => (name === 'X-AI-Request-Id' ? requestId : null) },
    body: { getReader: () => reader }
  }
}

function stubFetch(response: unknown): void {
  vi.stubGlobal(
    'fetch',
    vi.fn(async () => response)
  )
}

function frame(value: unknown): string {
  return `data: ${JSON.stringify(value)}\n\n`
}

afterEach(() => {
  vi.unstubAllGlobals()
})

describe('streamRunEvents', () => {
  it('按契约分发 snapshot / assistant / tool / terminal，并在 [DONE] 收尾', async () => {
    const snapshot = {
      run: { oid: 'run-1', status: 'running', rounds: 0 },
      events: [],
      proposals: []
    }
    stubFetch(
      fakeResponse([
        frame({ type: 'snapshot', seq: 1, run_id: 'run-1', data: snapshot, live: {} }),
        frame({
          type: 'assistant',
          seq: 2,
          run_id: 'run-1',
          round_no: 1,
          stream_key: 'run-1:1',
          content: '你'
        }),
        frame({
          type: 'assistant',
          seq: 3,
          run_id: 'run-1',
          round_no: 1,
          stream_key: 'run-1:1',
          content: '你好'
        }),
        frame({
          type: 'tool',
          seq: 4,
          run_id: 'run-1',
          round_no: 1,
          tool_call_id: 'call-1',
          tool_name: 'search',
          tool_kind: 'read',
          status: 'pending'
        }),
        frame({ type: 'terminal', seq: 5, run_id: 'run-1', status: 'succeeded', stop_reason: 'completed', error_code: null }),
        'data: [DONE]\n\n'
      ])
    )

    const snapshots: unknown[] = []
    const assistants: string[] = []
    const tools: unknown[] = []
    const terminals: unknown[] = []

    const result = await streamRunEvents('run-1', {
      onSnapshot: (item) => snapshots.push(item.data),
      onAssistant: (item) => assistants.push(item.content),
      onTool: (item) => tools.push(item),
      onTerminal: (item) => terminals.push(item)
    })

    expect(result).toMatchObject({ completed: true, error: null, requestId: 'req-1' })
    expect(snapshots).toEqual([snapshot])
    expect(assistants).toEqual(['你', '你好'])
    expect(tools).toHaveLength(1)
    expect(terminals).toHaveLength(1)
  })

  it('流内 error 帧是非致命收尾：回调收到、结果标 error、completed=false', async () => {
    stubFetch(
      fakeResponse([
        frame({ type: 'error', seq: 1, run_id: 'run-1', code: 'AI_RUN_EVENTS_FAILED' }),
        'data: [DONE]\n\n'
      ])
    )

    const codes: string[] = []
    const result = await streamRunEvents('run-1', {
      onError: (item) => codes.push(item.code)
    })

    expect(codes).toEqual(['AI_RUN_EVENTS_FAILED'])
    expect(result.completed).toBe(false)
    expect(result.error?.code).toBe('AI_RUN_EVENTS_FAILED')
  })

  it('多 worker 的 503 变成带 code 的 AiRequestError，供 store 回退轮询', async () => {
    const body = { error: { code: 'AI_RUN_EVENTS_UNSUPPORTED', message: 'single worker only' } }
    const response = {
      ok: false,
      status: 503,
      headers: { get: () => null },
      clone() {
        return { json: async () => body }
      },
      json: async () => body
    }
    stubFetch(response)

    await expect(streamRunEvents('run-1')).rejects.toMatchObject({
      status: 503,
      code: 'AI_RUN_EVENTS_UNSUPPORTED'
    })
    await expect(streamRunEvents('run-1')).rejects.toBeInstanceOf(AiRequestError)
  })

  it('连接提前结束且没有 terminal：completed=false，交给调用方轮询兜底', async () => {
    stubFetch(fakeResponse([frame({ type: 'snapshot', seq: 1, run_id: 'run-1', data: {} })]))

    const result = await streamRunEvents('run-1')
    expect(result.completed).toBe(false)
    expect(result.error).toBeNull()
  })

  it('只有 [DONE] 没有 terminal：不当作完成', async () => {
    stubFetch(
      fakeResponse([
        frame({ type: 'snapshot', seq: 1, run_id: 'run-1', data: {} }),
        'data: [DONE]\n\n'
      ])
    )

    const result = await streamRunEvents('run-1')
    expect(result.completed).toBe(false)
    expect(result.error).toBeNull()
  })

  it('校验 run_id：不匹配的帧直接丢弃', async () => {
    stubFetch(
      fakeResponse([
        frame({ type: 'snapshot', seq: 1, run_id: 'other-run', data: {} }),
        frame({
          type: 'assistant',
          seq: 2,
          run_id: 'other-run',
          round_no: 1,
          stream_key: 'other:1',
          content: '串台'
        }),
        frame({ type: 'terminal', seq: 3, run_id: 'other-run', status: 'succeeded' }),
        'data: [DONE]\n\n'
      ])
    )

    const snapshots: unknown[] = []
    const assistants: string[] = []
    const terminals: unknown[] = []
    const result = await streamRunEvents('run-1', {
      onSnapshot: (item) => snapshots.push(item),
      onAssistant: (item) => assistants.push(item.content),
      onTerminal: (item) => terminals.push(item)
    })

    expect(snapshots).toEqual([])
    expect(assistants).toEqual([])
    expect(terminals).toEqual([])
    expect(result.completed).toBe(false)
  })

  it('按 seq 丢弃重复/乱序增量帧；snapshot 仍按自身语义处理', async () => {
    stubFetch(
      fakeResponse([
        frame({ type: 'snapshot', seq: 1, run_id: 'run-1', data: { n: 1 } }),
        frame({
          type: 'assistant',
          seq: 2,
          run_id: 'run-1',
          round_no: 1,
          stream_key: 'run-1:1',
          content: 'A'
        }),
        frame({
          type: 'assistant',
          seq: 2,
          run_id: 'run-1',
          round_no: 1,
          stream_key: 'run-1:1',
          content: '重复'
        }),
        frame({
          type: 'assistant',
          seq: 1,
          run_id: 'run-1',
          round_no: 1,
          stream_key: 'run-1:1',
          content: '乱序'
        }),
        frame({
          type: 'assistant',
          seq: 3,
          run_id: 'run-1',
          round_no: 1,
          stream_key: 'run-1:1',
          content: 'AB'
        }),
        frame({ type: 'snapshot', seq: 2, run_id: 'run-1', data: { n: 2 } }),
        frame({
          type: 'assistant',
          seq: 2,
          run_id: 'run-1',
          round_no: 1,
          stream_key: 'run-1:1',
          content: '旧帧'
        }),
        frame({
          type: 'assistant',
          seq: 4,
          run_id: 'run-1',
          round_no: 1,
          stream_key: 'run-1:1',
          content: 'ABC'
        }),
        frame({ type: 'terminal', seq: 5, run_id: 'run-1', status: 'succeeded' }),
        'data: [DONE]\n\n'
      ])
    )

    const snapshots: number[] = []
    const assistants: string[] = []
    const result = await streamRunEvents('run-1', {
      onSnapshot: (item) => snapshots.push((item.data as unknown as { n: number }).n),
      onAssistant: (item) => assistants.push(item.content)
    })

    expect(snapshots).toEqual([1, 2])
    expect(assistants).toEqual(['A', 'AB', 'ABC'])
    expect(result.completed).toBe(true)
  })

  it('tool 帧透传时缺失的 args_summary 不补成 null', async () => {
    stubFetch(
      fakeResponse([
        frame({
          type: 'tool',
          seq: 1,
          run_id: 'run-1',
          round_no: 1,
          tool_call_id: 'call-1',
          tool_name: 'search',
          tool_kind: 'read',
          status: 'pending',
          args_summary: '{"q":"a"}'
        }),
        frame({
          type: 'tool',
          seq: 2,
          run_id: 'run-1',
          round_no: 1,
          tool_call_id: 'call-1',
          status: 'success'
        })
      ])
    )

    const tools: Array<{ args_summary?: string | null }> = []
    await streamRunEvents('run-1', { onTool: (item) => tools.push(item) })

    expect(tools[0]?.args_summary).toBe('{"q":"a"}')
    expect('args_summary' in (tools[1] ?? {})).toBe(false)
  })

  it('无帧心跳超时：中止读取并返回 timedOut 交给轮询回退', async () => {
    vi.useFakeTimers()
    try {
      stubFetch({
        ok: true,
        status: 200,
        headers: { get: () => null },
        body: {
          getReader: () => ({
            read: () => new Promise(() => undefined),
            cancel: async () => undefined,
            releaseLock() {}
          })
        }
      })

      const pending = streamRunEvents('run-1', {}, { idleTimeoutMs: 100 })
      await vi.advanceTimersByTimeAsync(100)
      const result = await pending

      expect(result.timedOut).toBe(true)
      expect(result.completed).toBe(false)
      expect(result.error).toBeNull()
    } finally {
      vi.useRealTimers()
    }
  })
})
