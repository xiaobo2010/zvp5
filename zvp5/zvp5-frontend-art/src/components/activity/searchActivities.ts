import api from '@/api'
import type { ActivityMember } from '@/../types/v2'
import type { RecentActivity } from '@/utils/recentActivities'

export type ActivitySearchScope =
  | { tab: 'recent'; activities: readonly RecentActivity[] }
  | { tab: 'mine'; account: string }
  | { tab: 'class'; classId: string }
  | { tab: 'campus' }

interface ActivityHit {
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

const titleLimit = 6
export const registrationLimit = 12
const peopleLimit = 16
const registrationPageSize = registrationLimit + 1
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

export async function searchActivityTitles(
  scope: ActivitySearchScope,
  keyword: string,
  signal: AbortSignal
) {
  const query = keyword.toLowerCase()
  const found: ActivityHit[] = []
  if (scope.tab === 'recent') {
    found.push(...scope.activities.filter(({ name }) => matchRank(name, query) < 3))
  } else {
    // Mine and class can match descriptions. The per-user endpoint can also
    // return an unfiltered list when nothing matches. Only show title hits.
    const size = scope.tab === 'campus' ? titleLimit + 1 : scopePageSize
    for await (const page of activityPages(scope, keyword, size, signal)) {
      found.push(...page.filter(({ name }) => matchRank(name, query) < 3))
      if (found.length > titleLimit) break
    }
  }
  found.sort((a, b) => matchRank(a.name, query) - matchRank(b.name, query))
  return { activities: found.slice(0, titleLimit), more: found.length > titleLimit }
}

async function* scopedActivityPages(
  scope: Exclude<ActivitySearchScope, { tab: 'campus' }>,
  signal: AbortSignal
) {
  if (scope.tab === 'recent') {
    yield scope.activities
  } else {
    yield* activityPages(scope, '', scopePageSize, signal)
  }
}

async function searchScopedRegistrations(
  scope: Exclude<ActivitySearchScope, { tab: 'campus' }>,
  keyword: string,
  signal: AbortSignal
) {
  const rows: MemberRegistration[] = []
  for await (const activities of scopedActivityPages(scope, signal)) {
    for (let offset = 0; offset < activities.length; offset += parallelReads) {
      signal.throwIfAborted()
      const matches = await Promise.all(
        activities.slice(offset, offset + parallelReads).map(async ({ id, name }) => {
          const { members } = await api.activity.member.reads_v3(
            id,
            1,
            registrationPageSize,
            keyword,
            { signal }
          )
          return members.map((member) => ({
            activity: { id, name },
            person: member.user ?? { name: member.member_name, id: '' },
            member
          }))
        })
      )
      rows.push(...matches.flat())
      if (rows.length > registrationLimit) return rows
    }
  }
  return rows
}

async function searchPeopleRegistrations(
  people: readonly (Participant & { _id: string })[],
  signal: AbortSignal,
  activityIds?: ReadonlySet<string>
) {
  const rows: MemberRegistration[] = []
  for (let offset = 0; offset < people.length; offset += parallelReads) {
    signal.throwIfAborted()
    const matches = await Promise.all(
      people.slice(offset, offset + parallelReads).map(async (person) => {
        const records: MemberRegistration[] = []
        const size = activityIds ? scopePageSize : registrationPageSize
        for (let page = 1; ; page++) {
          signal.throwIfAborted()
          const { activities, total } = await api.user.activity.read(
            person._id,
            page,
            size,
            '',
            '_id',
            false,
            signal
          )
          for (const { _id, name, mine } of activities) {
            if (mine && (!activityIds || activityIds.has(_id))) {
              records.push({
                activity: { id: _id, name },
                person,
                member: mine
              })
            }
          }
          if (records.length > registrationLimit || page * size >= total || !activities.length)
            return records
        }
      })
    )
    rows.push(...matches.flat())
    if (rows.length > registrationLimit) break
  }
  return rows
}

export async function searchMemberRegistrations(
  scope: ActivitySearchScope,
  keyword: string,
  signal: AbortSignal
) {
  if (scope.tab === 'class' && !scope.classId) return { rows: [], morePeople: false }
  const query = keyword.toLowerCase()
  let rows: MemberRegistration[]
  let morePeople = false
  if (scope.tab === 'recent') {
    rows = await searchScopedRegistrations(scope, keyword, signal)
  } else {
    const { users, size } = await api.user.read_v2(1, peopleLimit, keyword, '', signal)
    const people = [...users].sort((a, b) => personRank(a, query) - personRank(b, query))
    if (scope.tab === 'campus') {
      rows = await searchPeopleRegistrations(people, signal)
      morePeople = size > people.length
    } else if (size > people.length) {
      // A broad directory match must not hide registrations within this tab.
      rows = await searchScopedRegistrations(scope, keyword, signal)
    } else if (people.length) {
      const activityIds = new Set<string>()
      for await (const page of scopedActivityPages(scope, signal)) {
        for (const activity of page) activityIds.add(activity.id)
      }
      rows = activityIds.size ? await searchPeopleRegistrations(people, signal, activityIds) : []
    } else {
      rows = []
    }
  }
  const unique = [...new Map(rows.map((row) => [row.member._id, row])).values()]
  unique.sort((a, b) => personRank(a.person, query) - personRank(b.person, query))
  return { rows: unique, morePeople }
}
