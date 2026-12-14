// Role helpers for the standalone Pro app.
//
// The backend puts the permission list in the JWT `per` claim. Keep this
// dependency-free and cache the decoded payload so route guards and the drawer
// do not re-decode the same token on every navigation.

let cachedToken = ''
let cachedRoles: string[] | null = null
let cachedUserId = ''

function decodePayload(token: string): Record<string, unknown> | null {
  if (!token) return null
  try {
    const encoded = token.split('.')[1]
    if (!encoded) return null
    const normalized = encoded.replace(/-/g, '+').replace(/_/g, '/')
    const padded = normalized + '='.repeat((4 - (normalized.length % 4)) % 4)
    const json = decodeURIComponent(
      Array.from(atob(padded))
        .map((char) => '%' + char.charCodeAt(0).toString(16).padStart(2, '0'))
        .join('')
    )
    const parsed = JSON.parse(json)
    return parsed && typeof parsed === 'object' ? (parsed as Record<string, unknown>) : null
  } catch {
    return null
  }
}

function decodeToken(token: string): void {
  if (token === cachedToken && cachedRoles) return

  cachedToken = token
  cachedRoles = []
  cachedUserId = ''
  const payload = decodePayload(token)
  if (!payload) return

  const raw = Array.isArray(payload.per)
    ? payload.per
    : Array.isArray(payload.roles)
      ? payload.roles
      : []
  cachedRoles = Array.from(
    new Set(raw.filter((role): role is string => typeof role === 'string' && Boolean(role)))
  )
  const uid = payload.sub ?? payload._id ?? payload.id
  cachedUserId = typeof uid === 'string' ? uid.trim() : typeof uid === 'number' ? String(uid) : ''
}

export function currentRoles(): string[] {
  decodeToken(localStorage.getItem('token') ?? '')
  return cachedRoles ?? []
}

export function currentUserId(): string {
  decodeToken(localStorage.getItem('token') ?? '')
  return cachedUserId
}

export function hasAnyRole(...roles: string[]): boolean {
  if (roles.length === 0) return true
  const current = currentRoles()
  return roles.some((role) => current.includes(role))
}

export function isAdmin(): boolean {
  return currentRoles().includes('admin')
}

export function isAdminOrDepartment(): boolean {
  const roles = currentRoles()
  return roles.includes('admin') || roles.includes('department')
}
