import { describe, expect, it, vi } from 'vitest'
import { registerValidRows, type ValidRegistration } from './volunteerBatch'
import type { ActivityMember } from '@/../types/v2'

vi.mock('@/utils/errorMessage', () => ({ resolveErrorMessage: () => '请求失败' }))

function entry(row: number, mode: ActivityMember['mode'] = 'on-campus'): ValidRegistration {
  return { row, member: { member: 'student-' + row, mode, duration: 2 } }
}

function record({ member }: ValidRegistration): ActivityMember {
  return { ...member, _id: 'record-' + member.member, activity: 'activity', status: 'effective' }
}

describe('registerValidRows', () => {
  it('lists existing records and keeps different counting modes independent', async () => {
    const first = entry(1)
    const second = entry(2, 'off-campus')
    second.member.member = first.member.member
    const write = vi.fn()
    const result = await registerValidRows([first, second], async () => [record(first)], write)

    expect(write).toHaveBeenCalledExactlyOnceWith([second.member])
    expect([...result.saved]).toEqual([2])
    expect(result.problems.get(1)).toContain('已登记')
  })

  it('reconciles a conflict before retrying only the remaining rows', async () => {
    const first = entry(1)
    const second = entry(2)
    const read = vi
      .fn()
      .mockResolvedValueOnce([])
      .mockResolvedValueOnce([record(first)])
    const write = vi
      .fn()
      .mockRejectedValueOnce({ response: { status: 409 } })
      .mockResolvedValueOnce(undefined)
    const result = await registerValidRows([first, second], read, write)

    expect(write).toHaveBeenNthCalledWith(1, [first.member, second.member])
    expect(write).toHaveBeenNthCalledWith(2, [second.member])
    expect([...result.saved]).toEqual([2])
    expect(result.problems.get(1)).toContain('已登记')
  })

  it('checks a timed out write against the roster before offering a retry', async () => {
    const first = entry(1)
    const second = entry(2)
    const read = vi
      .fn()
      .mockResolvedValueOnce([])
      .mockResolvedValueOnce([record(first)])
    const write = vi.fn().mockRejectedValue(new Error('timeout'))
    const result = await registerValidRows([first, second], read, write)

    expect(write).toHaveBeenCalledTimes(1)
    expect(read).toHaveBeenCalledTimes(2)
    expect([...result.saved]).toEqual([1])
    expect(result.problems.get(2)).toContain('可以重试')
  })

  it('keeps uncertain rows for reconciliation when the roster cannot be read', async () => {
    const read = vi.fn().mockResolvedValueOnce([]).mockRejectedValueOnce(new Error('offline'))
    const write = vi.fn().mockRejectedValue(new Error('timeout'))
    const result = await registerValidRows([entry(1)], read, write)

    expect(result.saved.size).toBe(0)
    expect(result.problems.get(1)).toContain('先核对名单')
    expect(write).toHaveBeenCalledTimes(1)
  })
})
