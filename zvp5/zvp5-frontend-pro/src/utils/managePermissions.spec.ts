import { describe, expect, it } from 'vitest'
import { canResetInitialPassword, type ResetInitialPasswordAccess } from './managePermissions'

const BASE: ResetInitialPasswordAccess = {
  isAdmin: false,
  isDepartment: false,
  isSecretary: false,
  sameClass: false,
  isSelf: false,
  targetIsAdmin: false
}

describe('canResetInitialPassword', () => {
  it('管理员与学生会可重置非管理员的其他账号', () => {
    expect(canResetInitialPassword({ ...BASE, isAdmin: true })).toBe(true)
    expect(canResetInitialPassword({ ...BASE, isDepartment: true })).toBe(true)
  })

  it('团支书只能重置本班同学', () => {
    expect(
      canResetInitialPassword({ ...BASE, isSecretary: true, sameClass: true })
    ).toBe(true)
    expect(
      canResetInitialPassword({ ...BASE, isSecretary: true, sameClass: false })
    ).toBe(false)
  })

  it('普通学生不能重置密码', () => {
    expect(canResetInitialPassword(BASE)).toBe(false)
  })

  it('隐藏重置自己与重置管理员的入口（后端同样拒绝）', () => {
    expect(canResetInitialPassword({ ...BASE, isAdmin: true, isSelf: true })).toBe(false)
    expect(canResetInitialPassword({ ...BASE, isDepartment: true, isSelf: true })).toBe(false)
    expect(canResetInitialPassword({ ...BASE, isAdmin: true, targetIsAdmin: true })).toBe(false)
    expect(canResetInitialPassword({ ...BASE, isDepartment: true, targetIsAdmin: true })).toBe(false)
  })
})
