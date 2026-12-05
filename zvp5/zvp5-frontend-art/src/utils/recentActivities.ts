const LIMIT = 20
const prefix = 'art-recent-activities:'

export interface RecentActivity {
  id: string
  name: string
  visitedAt: number
}

export function readRecentActivities(account: string): RecentActivity[] {
  if (!account) return []
  try {
    const entries: unknown = JSON.parse(localStorage.getItem(prefix + account) ?? '[]')
    if (!Array.isArray(entries)) return []
    return entries
      .filter(
        (entry): entry is RecentActivity =>
          typeof entry?.id === 'string' &&
          typeof entry.name === 'string' &&
          typeof entry.visitedAt === 'number' &&
          Number.isFinite(new Date(entry.visitedAt).getTime())
      )
      .slice(0, LIMIT)
  } catch {
    return []
  }
}

export function rememberActivity(account: string, activity: { _id: string; name: string }) {
  if (!account || !activity._id) return
  const entries = readRecentActivities(account).filter((entry) => entry.id !== activity._id)
  entries.unshift({ id: activity._id, name: activity.name, visitedAt: Date.now() })
  try {
    localStorage.setItem(prefix + account, JSON.stringify(entries.slice(0, LIMIT)))
  } catch {
    // The detail page remains available when browser storage is disabled.
  }
}
