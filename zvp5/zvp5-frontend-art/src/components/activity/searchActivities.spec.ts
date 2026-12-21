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

async function collect<T>(batches: AsyncGenerator<T[]>) {
  const rows: T[] = []
  for await (const batch of batches) rows.push(...batch)
  return rows
}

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
    collect(searchActivityTitles(scope, '2026', signal())),
    collect(searchMemberRegistrations(scope, '2026', signal()))
  ])

  expect(titles.map(({ id }) => id)).toEqual(['recent-2'])
  expect(members[0]).toMatchObject({ activity: { id: 'recent-1' }, person: { id: '02026' } })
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

    const result = await collect(searchMemberRegistrations(scope, '张晓', signal()))
    expect(result.map(({ activity }) => activity.id)).toEqual(['in-scope'])
  }
)

it('reaches later campus title, directory and registration pages without duplicates', async () => {
  const scope = { tab: 'campus' as const }
  const first = Array.from({ length: 100 }, (_, index) => ({
    _id: String(index),
    name: '活动 2026',
    mine: { ...record, _id: 'row-' + index }
  }))
  const last = { _id: 'last', name: '活动 2026', mine: record }
  mocks.campus.mockResolvedValueOnce({ activities: first, total: 101 })
    .mockResolvedValueOnce({ activities: [last], total: 101 })
  mocks.people.mockResolvedValueOnce({
    users: Array.from({ length: 16 }, (_, i) => ({ ...person, _id: String(i) })),
    size: 17
  }).mockResolvedValueOnce({ users: [person], size: 17 })
  mocks.perUser.mockImplementation(async (id: string, page: number) => {
    if (id !== person._id) return { activities: [], total: 0 }
    return { activities: page === 1 ? first : [first[0], last], total: 102 }
  })

  const titles = await collect(searchActivityTitles(scope, '2026', signal()))
  const members = await collect(searchMemberRegistrations(scope, '2026', signal()))
  expect(titles).toHaveLength(101)
  expect(titles[100]?.id).toBe('last')
  expect(members).toHaveLength(101)
  expect(members[100]?.activity.id).toBe('last')
  expect(mocks.people).toHaveBeenCalledTimes(2)
})

it('fetches the next member page of the same activity only when needed', async () => {
  const scope = {
    tab: 'recent' as const,
    activities: [{ id: 'one', name: '义工', visitedAt: 1 }]
  }
  mocks.members.mockResolvedValueOnce({
    members: Array.from({ length: 100 }, (_, index) => ({ ...record, _id: String(index), user: person })),
    total: 101
  }).mockResolvedValueOnce({ members: [{ ...record, user: person }], total: 101 })

  const matches = searchMemberRegistrations(scope, '张', signal())
  expect((await matches.next()).value).toHaveLength(100)
  expect(mocks.members).toHaveBeenCalledTimes(1)
  expect(await collect(matches)).toMatchObject([{ member: record }])
  expect(mocks.members).toHaveBeenLastCalledWith('one', 2, 100, '张', expect.anything())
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
  const titles = await collect(searchActivityTitles({ tab: 'mine', account: 'account' }, '2026', signal()))
  expect(titles).toEqual([{ id: '2', name: '2026 学年义工', session: 'first' }])
})
