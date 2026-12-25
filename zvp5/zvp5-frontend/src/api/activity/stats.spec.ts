import { beforeEach, describe, expect, it, vi } from 'vitest'
import axios from '@/plugins/axios'
import { analysis } from './stats'

vi.mock('@/plugins/axios', () => ({ default: vi.fn() }))

const request = vi.mocked(axios)
const AID = 'a'.repeat(24)

beforeEach(() => {
  request.mockReset()
  request.mockResolvedValue({ data: { total: 0 } })
})

describe('活动分析接口', () => {
  it('默认不附加 include_rosters 参数，保持后端默认兼容', async () => {
    await analysis(AID)

    expect(request).toHaveBeenCalledWith({
      url: `/v1/statistics/activities/${AID}/analysis`,
      method: 'get',
      params: undefined
    })
  })

  it('AI 分析上下文传 includeRosters=false 时落到 include_rosters 查询参数', async () => {
    await analysis(AID, { includeRosters: false })

    expect(request).toHaveBeenCalledWith({
      url: `/v1/statistics/activities/${AID}/analysis`,
      method: 'get',
      params: { include_rosters: false }
    })
  })

  it('需要名单时可显式传 includeRosters=true', async () => {
    await analysis(AID, { includeRosters: true })

    expect(request).toHaveBeenCalledWith({
      url: `/v1/statistics/activities/${AID}/analysis`,
      method: 'get',
      params: { include_rosters: true }
    })
  })
})
