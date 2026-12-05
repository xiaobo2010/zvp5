import { describe, expect, it, vi } from 'vitest'

// 只解析路由表，不真正导航：懒加载的页面组件不会因此被 import。
// maintenanceGuard 的请求在这里无关紧要，统一 mock 掉避免测试触网。
vi.mock('@/api/system/maintenance.ts', () => ({
  getMaintenanceStatus: vi.fn()
}))
vi.mock('@/api', () => ({ default: {} }))

import router, { registerEntryTarget, resolveRouterBase } from './index'

describe('register routes', () => {
  it('opens the create form child on the navigation URL', () => {
    expect(router.resolve('/activity/create').name).toBe('activity-create-home')
  })

  it('keeps /activity/register available as a legacy URL', () => {
    const resolved = router.resolve('/activity/register')

    expect(resolved.name).toBe('activity-register')
    expect(resolved.matched[resolved.matched.length - 1]?.redirect).toBeTypeOf('function')
  })

  it.each(['create', 'edit'] as const)('keeps /activity/register/%s available for redirection', (mode) => {
    const resolved = router.resolve(`/activity/register/${mode}?activity=act-1`)

    expect(resolved.name).toBe('activity-register-mode')
    expect(resolved.params.mode).toBe(mode)
    expect(resolved.query).toEqual({ activity: 'act-1' })
  })

  it('does not treat an unknown mode as an editor route', () => {
    expect(router.resolve('/activity/register/unknown').name).toBe('not-found')
  })
})

describe('registerEntryTarget', () => {
  it('opens registration on the activity detail and preserves the other query params', () => {
    const target = registerEntryTarget({ activity: 'act-1', session: 'sess-1' })

    expect(target).toEqual({
      name: 'activity-view',
      params: { id: 'act-1' },
      query: { session: 'sess-1' },
      hash: '#batch-register',
      replace: true
    })
  })

  it('starts the new activity form when no legacy activity is specified', () => {
    expect(registerEntryTarget({})).toMatchObject({ name: 'activity-create-home' })
  })

  it('sends edit bookmarks to the member list or member search', () => {
    expect(registerEntryTarget({ activity: 'act-1' }, true)).toMatchObject({
      name: 'activity-view', hash: '#members'
    })
    expect(registerEntryTarget({}, true)).toMatchObject({ name: 'activity', query: { member: '' } })
  })

  it('takes the first usable value from a repeated activity query', () => {
    expect(registerEntryTarget({ activity: ['', 'act-2'] })).toMatchObject({
      params: { id: 'act-2' },
      query: {}
    })
    expect(registerEntryTarget({ activity: ['', '  '] })).toMatchObject({ name: 'activity-create-home' })
  })
})
describe('resolveRouterBase', () => {
  it.each([
    [undefined, '/'],
    ['/', '/'],
    ['https://zvp.xiaobopisces.top/', '/'],
    ['https://zvp.xiaobopisces.top/app', '/app/'],
    ['https://zvp.xiaobopisces.top/app/', '/app/']
  ])('maps page base %s to router base %s', (pageBase, expected) => {
    expect(resolveRouterBase(pageBase)).toBe(expected)
  })
})
