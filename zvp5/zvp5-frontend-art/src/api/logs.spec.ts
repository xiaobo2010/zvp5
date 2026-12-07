import { beforeEach, expect, it, vi } from 'vitest'
import { read } from './logs'

const { axios } = vi.hoisted(() => ({ axios: vi.fn() }))
vi.mock('@/plugins/axios.ts', () => ({ default: axios }))
vi.mock('element-plus', () => ({ ElNotification: vi.fn() }))
vi.mock('@/utils/errorMessage', () => ({ translateKey: (key: string) => key }))

beforeEach(() => {
  axios.mockReset()
  axios.mockResolvedValue({ data: { status: 'ok', data: [], metadata: { size: 0 } } })
})

it('serializes every advanced filter without losing zero timestamps', async () => {
  await read(2, 20, '100%', 'user', 'device', {
    types: ['user_login', 'system_op'],
    levels: ['warning', 'error'],
    time_start: 0,
    time_end: 200,
    log_id: 'a'.repeat(24),
    user_query: 'TEST001',
    client_ip: '203.0.113.7',
    url: '/api/test',
    detail: '100%',
    user_agent: 'Firefox',
    identity: 'anonymous',
    order: 'asc',
    include_hidden: true
  })
  expect(axios).toHaveBeenCalledWith('/logs', {
    params: {
      page: 2,
      perpage: 20,
      query: '100%',
      performer: 'user',
      xuehai_id: 'device',
      type: 'user_login,system_op',
      level: 'warning,error',
      time_start: 0,
      time_end: 200,
      log_id: 'a'.repeat(24),
      user_query: 'TEST001',
      client_ip: '203.0.113.7',
      url: '/api/test',
      detail: '100%',
      user_agent: 'Firefox',
      identity: 'anonymous',
      order: 'asc',
      include_hidden: true
    }
  })
})

it('omits empty optional filters and preserves the default request contract', async () => {
  await read()
  const params = axios.mock.calls[0][1].params
  expect(params).toMatchObject({ page: 1, perpage: 10, query: '' })
  for (const key of [
    'performer',
    'xuehai_id',
    'type',
    'level',
    'time_start',
    'time_end',
    'log_id',
    'user_query',
    'client_ip',
    'url',
    'detail',
    'user_agent',
    'include_hidden'
  ]) {
    expect(params[key]).toBeUndefined()
  }
})
