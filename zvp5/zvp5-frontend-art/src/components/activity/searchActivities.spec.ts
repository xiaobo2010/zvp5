import { beforeEach, expect, it, vi } from 'vitest'
import { searchActivityTitles, searchMemberRegistrations } from './searchActivities'

const mocks = vi.hoisted(() => ({
  campus: vi.fn(),
  class: vi.fn(),
  perUser: vi.fn(),
  people: vi.fn(),
  members: vi.fn()
}))

vi.mock('@/api', () => ({
  default: {
    activity: {
      read: { class: mocks.class, campus_v3: mocks.campus },
      member: { reads_v3: mocks.members }
    },
    user: { read_v2: mocks.people, activity: { read: mocks.perUser } }
  }
}))

const person = { _id: 'student', name: '张晓', id: '02026' }
const record = { _id: 'registration', duration: 2, mode: 'on-campus' }
const signal = () => new AbortController().signal

beforeEach(() => vi.resetAllMocks())

it('matches 2026 against local recent titles and only queries members of recent activities', async () => {
  const scope = {
    tab: 'recent' as const,
    activities: [
      { id: 'recent-1', name: '校园整理', visitedAt: 2 },
      { id: 'recent-2', name: '2026 学年义工', visitedAt: 1 }
    ]
  }
  mocks.members.mockResolvedValueOnce({ members: [{ ...record, user: person }], total: 1 })
  mocks.members.mockResolvedValueOnce({ members: [], total: 0 })

  const [titles, members] = await Promise.all([
    searchActivityTitles(scope, '2026', signal()),
    searchMemberRegistrations(scope, '2026', signal())
  ])

  expect(titles.activities.map(({ id }) => id)).toEqual(['recent-2'])
  expect(members.rows[0]).toMatchObject({ activity: { id: 'recent-1' }, person: { id: '02026' } })
  expect(mocks.members.mock.calls.map(([id, , , query]) => [id, query])).toEqual([
    ['recent-1', '2026'],
    ['recent-2', '2026']
  ])
  expect(mocks.campus).not.toHaveBeenCalled()
  expect(mocks.people).not.toHaveBeenCalled()
})

it.each(['mine', 'class'] as const)(
  'filters members against every activity page in %s',
  async (tab) => {
    const scope = tab === 'mine' ? { tab, account: 'account' } : { tab, classId: 'class' }
    const readScope = tab === 'mine' ? mocks.perUser : mocks.class
    readScope.mockResolvedValueOnce({
      activities: Array.from({ length: 100 }, (_, index) => ({
        _id: String(index),
        name: '义工活动'
      })),
      total: 101
    })
    readScope.mockResolvedValueOnce({
      activities: [{ _id: 'in-scope', name: '学期义工' }],
      total: 101
    })
    mocks.people.mockResolvedValue({ users: [person], size: 1 })
    mocks.perUser.mockResolvedValueOnce({
      activities: Array.from({ length: 100 }, (_, index) => ({
        _id: 'excluded-' + index,
        name: '校外活动',
        mine: { ...record, _id: 'excluded-' + index }
      })),
      total: 101
    })
    mocks.perUser.mockResolvedValueOnce({
      activities: [{ _id: 'in-scope', name: '学期义工', mine: record }],
      total: 101
    })

    const result = await searchMemberRegistrations(scope, '张晓', signal())
    expect(result.rows.map(({ activity }) => activity.id)).toEqual(['in-scope'])
  }
)

it('caps a broad campus search with no directory paging and preserves numeric title matches', async () => {
  const scope = { tab: 'campus' as const }
  const controller = new AbortController()
  mocks.campus.mockResolvedValue({
    activities: Array.from({ length: 7 }, (_, index) => ({
      _id: String(index),
      name: '活动 2026'
    })),
    total: 100
  })
  mocks.people.mockResolvedValue({ users: [person], size: 1000 })
  mocks.perUser.mockResolvedValue({ activities: [], total: 0 })

  const [titles, members] = await Promise.all([
    searchActivityTitles(scope, '2026', controller.signal),
    searchMemberRegistrations(scope, '2026', controller.signal)
  ])

  expect(titles).toMatchObject({ more: true })
  expect(titles.activities).toHaveLength(6)
  expect(members).toEqual({ rows: [], morePeople: true })
  expect(mocks.people).toHaveBeenCalledExactlyOnceWith(1, 16, '2026', '', controller.signal)
  expect(mocks.campus).toHaveBeenCalledExactlyOnceWith(1, 7, '2026', '', '', controller.signal)
})

it('ignores non-title matches and deduplicates activity titles across registrations', async () => {
  mocks.perUser.mockResolvedValue({
    activities: [
      { _id: '1', name: '图书馆整理', description: '2026' },
      { _id: '2', name: '2026 学年义工', mine: { _id: 'first' } },
      { _id: '2', name: '2026 学年义工', mine: { _id: 'second' } }
    ],
    total: 3
  })
  expect(await searchActivityTitles({ tab: 'mine', account: 'account' }, '2026', signal())).toEqual(
    {
      activities: [{ id: '2', name: '2026 学年义工', session: 'first' }],
      more: false
    }
  )
})
