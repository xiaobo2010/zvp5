/**
 * Permission mirrors for the Pro user-detail actions.
 *
 * The backend still owns every gate; these helpers only decide whether the UI
 * should offer the action and keep the "secretary = same class only" rule in a
 * single testable place.
 */
export interface ResetInitialPasswordAccess {
  isAdmin: boolean
  isDepartment: boolean
  isSecretary: boolean
  /** Operator and target share a non-empty class_id (server-checked). */
  sameClass: boolean
  isSelf: boolean
  targetIsAdmin: boolean
}

/**
 * Reset-to-initial-password is offered to admins and department (学生会) for
 * non-admin accounts, and to secretaries (团支书) only for their own class.
 * Self-reset and resetting another admin are hidden to match the existing
 * credential-change guard instead of surfacing a guaranteed 403.
 */
export function canResetInitialPassword(access: ResetInitialPasswordAccess): boolean {
  if (access.isSelf || access.targetIsAdmin) return false
  if (access.isAdmin || access.isDepartment) return true
  return access.isSecretary && access.sameClass
}
