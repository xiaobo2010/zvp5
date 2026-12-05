import { beforeEach, describe, expect, it } from 'vitest'
import { readRecentActivities, rememberActivity } from './recentActivities'

beforeEach(() => localStorage.clear())

describe('recent activities', () => {
  it('moves revisited activities to the top, retaining twenty per account', () => {
    for (let index = 1; index <= 22; index++) {
      rememberActivity('manager', { _id: String(index), name: `活动 ${index}` })
    }
    rememberActivity('manager', { _id: '10', name: '已更名' })
    const entries = readRecentActivities('manager')
    expect(entries).toHaveLength(20)
    expect(entries.slice(0, 2).map(({ id }) => id)).toEqual(['10', '22'])
    expect(entries.filter(({ id }) => id === '10')).toEqual([
      expect.objectContaining({ name: '已更名' })
    ])
    expect(readRecentActivities('other-account')).toEqual([])
  })
})
