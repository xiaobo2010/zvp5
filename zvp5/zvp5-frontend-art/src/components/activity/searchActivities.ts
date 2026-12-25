import api from '@/api'
import type { ActivityMember } from '@/../types/v2'
import type { RecentActivity } from '@/utils/recentActivities'

export type ActivitySearchScope =
  | { tab: 'recent'; activities: readonly RecentActivity[] }
  | { tab: 'mine'; account: string }
  | { tab: 'class'; classId: string }
  | { tab: 'campus' }

export interface ActivityHit {
  id: string
  name: string
  visitedAt?: number
  session?: string
}

interface Participant {
  id: string | number
  name: string
}

export interface MemberRegistration {
  activity: ActivityHit
  person: Participant
  member: Pick<ActivityMember, '_id' | 'duration' | 'mode'>
}

const peoplePageSize = 16
const scopePageSize = 100
const parallelReads = 4

export function normalizeActivityQuery(value: string) {
  return value.normalize('NFKC').trim()
}

function matchRank(value: string | number, query: string) {
  const text = normalizeActivityQuery(String(value)).toLowerCase()
  if (text === query) return 0
  if (text.startsWith(query)) return 1
  return text.includes(query) ? 2 : 3
}

function personRank(person: Participant, query: string) {
  return Math.min(matchRank(person.name, query), matchRank(person.id, query))
}

function readActivities(
  scope: Exclude<ActivitySearchScope, { tab: 'recent' }>,
  query: string,
  page: number,
  size: number,
  signal: AbortSignal
): Promise<{
  activities: { _id: string; name: string; mine?: { _id: string } }[]
  total: number
}> {
  switch (scope.tab) {
    case 'mine':
      return api.user.activity.read(scope.account, page, size, query, '_id', false, signal)
    case 'class':
      return scope.classId
        ? api.activity.read.class(page, size, query, scope.classId, '_id', false, signal)
        : Promise.resolve({ activities: [], total: 0 })
    case 'campus':
      return api.activity.read.campus_v3(page, size, query, '', '', signal)
  }
}

async function* activityPages(
  scope: Exclude<ActivitySearchScope, { tab: 'recent' }>,
  query: string,
  size: number,
  signal: AbortSignal
) {
  const seen = new Set<string>()
  for (let page = 1; ; page++) {
    signal.throwIfAborted()
    const result = await readActivities(scope, query, page, size, signal)
    const activities: ActivityHit[] = []
    for (const activity of result.activities) {
      if (seen.has(activity._id)) continue
      seen.add(activity._id)
      activities.push({ id: activity._id, name: activity.name, session: activity.mine?._id })
    }
    yield activities
    if (page * size >= result.total || !result.activities.length) return
  }
}

export async function* searchActivityTitles(
  scope: ActivitySearchScope,
  keyword: string,
  signal: AbortSignal
) {
  const query = keyword.toLowerCase()
  // Mine and class can match descriptions. Keep only actual title matches.
  for await (const page of scopedActivityPages(scope, keyword, signal)) {
    yield page
      .filter(({ name }) => matchRank(name, query) < 3)
      .sort((a, b) => matchRank(a.name, query) - matchRank(b.name, query))
  }
}

async function* scopedActivityPages(
  scope: ActivitySearchScope,
  keyword: string,
  signal: AbortSignal
): AsyncGenerator<readonly ActivityHit[]> {
  if (scope.tab === 'recent') {
    yield scope.activities
  } else {
    yield* activityPages(scope, keyword, scopePageSize, signal)
  }
}

// Read at most four sources at a time. Each source has its own page count.
// Pause between batches so a common surname doesn't fetch the whole directory up front.
async function* registrationBatches<T>(
  sources: readonly T[],
  signal: AbortSignal,
  read: (source: T, page: number) => Promise<{ rows: MemberRegistration[]; more: boolean }>
) {
  for (let offset = 0; offset < sources.length; offset += parallelReads) {
    let pending = sources.slice(offset, offset + parallelReads)
    for (let page = 1; pending.length; page++) {
      signal.throwIfAborted()
      const results = await Promise.all(pending.map((source) => read(source, page)))
      yield results.flatMap(({ rows }) => rows)
      pending = pending.filter((_, index) => results[index]!.more)
    }
  }
}

async function* searchScopedRegistrations(
  scope: Exclude<ActivitySearchScope, { tab: 'campus' }>,
  keyword: string,
  signal: AbortSignal
) {
  for await (const activities of scopedActivityPages(scope, '', signal)) {
    yield* registrationBatches(activities, signal, async ({ id, name }, page) => {
      const { members, total } = await api.activity.member.reads_v3(
        id,
        page,
        scopePageSize,
        keyword,
        { signal }
      )
      return {
        rows: members.map((member) => ({
          activity: { id, name },
          person: member.user
            ? {
                id: member.user.id ?? member.user._id ?? '',
                name: member.user.name ?? member.member_name
              }
            : { name: member.member_name, id: '' },
          member
        })),
        more: members.length > 0 && page * scopePageSize < total
      }
    })
  }
}

async function* registrationPages(
  scope: ActivitySearchScope,
  keyword: string,
  signal: AbortSignal
) {
  if (scope.tab === 'class' && !scope.classId) return
  if (scope.tab === 'recent') {
    yield* searchScopedRegistrations(scope, keyword, signal)
    return
  }

  const query = keyword.toLowerCase()
  for (let directoryPage = 1; ; directoryPage++) {
    signal.throwIfAborted()
    const { users, size } = await api.user.read_v2(directoryPage, peoplePageSize, keyword, '', signal)
    if (!users.length) return
    let activityIds: Set<string> | undefined
    if (scope.tab !== 'campus') {
      // For a broad name search, page through the members of each in-scope activity.
      if (size > users.length) {
        yield* searchScopedRegistrations(scope, keyword, signal)
        return
      }
      activityIds = new Set()
      for await (const page of scopedActivityPages(scope, '', signal)) {
        for (const activity of page) activityIds.add(activity.id)
      }
      if (!activityIds.size) return
    }
    const people = [...users].sort((a, b) => personRank(a, query) - personRank(b, query))
    yield* registrationBatches(people, signal, async (person, page) => {
      const { activities, total } = await api.user.activity.read(
        person._id,
        page,
        scopePageSize,
        '',
        '_id',
        false,
        signal
      )
      const rows: MemberRegistration[] = []
      for (const { _id, name, mine } of activities) {
        if (mine && (!activityIds || activityIds.has(_id))) {
          rows.push({ activity: { id: _id, name }, person, member: mine })
        }
      }
      return { rows, more: activities.length > 0 && page * scopePageSize < total }
    })
    if (directoryPage * peoplePageSize >= size) return
  }
}

export async function* searchMemberRegistrations(
  scope: ActivitySearchScope,
  keyword: string,
  signal: AbortSignal
) {
  const query = keyword.toLowerCase()
  const seen = new Set<string>()
  for await (const rows of registrationPages(scope, keyword, signal)) {
    const unique = rows.filter(({ member }) => {
      if (seen.has(member._id)) return false
      seen.add(member._id)
      return true
    })
    yield unique.sort((a, b) => personRank(a.person, query) - personRank(b.person, query))
  }
}
