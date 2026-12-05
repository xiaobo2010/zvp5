import { flushPromises, mount } from '@vue/test-utils'
import { reactive } from 'vue'
import { createI18n } from 'vue-i18n'
import { createMemoryHistory, createRouter } from 'vue-router'
import { afterEach, expect, it, vi } from 'vitest'
import { zhCN as activity } from '@/i18n/locales/activity'
import UserActivity from './UserActivity.vue'

const { searchActivityTitles } = vi.hoisted(() => ({ searchActivityTitles: vi.fn() }))
const user = reactive({
  _id: 'manager',
  isLogin: true,
  position: ['admin'],
  class_id: 'class-1'
})

vi.mock('@/stores/user', () => ({ useUserStore: () => user }))
vi.mock('@/stores/header', () => ({ useHeaderStore: () => ({ setHeader: vi.fn() }) }))
vi.mock('@/components', () => ({ ZActivityList: { template: '<div />' } }))
vi.mock('@/components/art/ArtHeader.vue', () => ({ default: { template: '<header />' } }))
vi.mock('@/components/activity/ActivityMemberSearch.vue', () => ({
  default: {
    props: ['scope', 'keyword', 'account'],
    template: '<p data-members>{{ scope.tab }} {{ keyword }} {{ account }}</p>'
  }
}))
vi.mock('@/components/activity/searchActivities', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/components/activity/searchActivities')>()),
  searchActivityTitles
}))
vi.mock('@/api', () => ({ default: {} }))

const page = { template: '<div />' }

async function mountPage(path: string) {
  const router = createRouter({
    history: createMemoryHistory(),
    routes: [
      { name: 'activity', path: '/activities', component: page },
      { name: 'activity-mode', path: '/activities/:mode', component: page },
      { name: 'activity-view', path: '/activity/details/:id', component: page }
    ]
  })
  await router.push(path)
  const i18n = createI18n({
    legacy: false,
    locale: 'zh-CN',
    messages: { 'zh-CN': { activity, nav: { activity: '义工列表' } } }
  })
  return { router, wrapper: mount(UserActivity, { global: { plugins: [router, i18n] } }) }
}

afterEach(() => {
  vi.useRealTimers()
  vi.resetAllMocks()
  localStorage.clear()
  user._id = 'manager'
  user.position = ['admin']
})

it('waits for Chinese input to finish and reruns the same query when switching tabs', async () => {
  vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout'] })
  searchActivityTitles.mockResolvedValue({
    activities: [{ id: 'reading', name: '阅读义工' }],
    more: false
  })
  const { router, wrapper } = await mountPage('/activities?page=5')
  const input = wrapper.get('input')

  await input.trigger('compositionstart')
  await input.setValue('yuedu')
  await vi.advanceTimersByTimeAsync(400)
  expect(searchActivityTitles).not.toHaveBeenCalled()

  const element = input.element as HTMLInputElement
  element.value = '阅读'
  await input.trigger('compositionend')
  await vi.advanceTimersByTimeAsync(299)
  expect(searchActivityTitles).not.toHaveBeenCalled()
  await vi.advanceTimersByTimeAsync(1)
  await flushPromises()
  expect(router.currentRoute.value.query).toEqual({ search: '阅读' })
  expect(searchActivityTitles).toHaveBeenLastCalledWith(
    { tab: 'recent', activities: [] },
    '阅读',
    expect.any(AbortSignal)
  )
  expect(wrapper.get('a').attributes('href')).toBe('/activity/details/reading')

  await wrapper
    .findAll('.phx-tab')
    .find((tab) => tab.text() === '我的')!
    .trigger('click')
  await flushPromises()
  expect(router.currentRoute.value.fullPath).toBe('/activities/mine?search=%E9%98%85%E8%AF%BB')
  expect(searchActivityTitles).toHaveBeenLastCalledWith(
    { tab: 'mine', account: 'manager' },
    '阅读',
    expect.any(AbortSignal)
  )

  await input.setValue('')
  await flushPromises()
  expect(router.currentRoute.value.query).toEqual({})
  wrapper.unmount()
})

it('discards requests from the old account and keeps legacy member searches usable', async () => {
  localStorage.setItem(
    'art-recent-activities:manager',
    JSON.stringify([{ id: 'old', name: '旧账号活动', visitedAt: 1 }])
  )
  type TitleResult = { activities: { id: string; name: string }[]; more: boolean }
  let resolvePending!: (result: TitleResult) => void
  const pending = new Promise<TitleResult>((resolve) => {
    resolvePending = resolve
  })
  searchActivityTitles.mockReturnValueOnce(pending).mockResolvedValue({
    activities: [{ id: 'new', name: '新账号活动' }],
    more: false
  })
  const { wrapper } = await mountPage('/activities?member=2026')
  expect(searchActivityTitles).toHaveBeenCalledWith(
    { tab: 'recent', activities: [{ id: 'old', name: '旧账号活动', visitedAt: 1 }] },
    '2026',
    expect.any(AbortSignal)
  )
  const oldRequest = searchActivityTitles.mock.calls[0][2] as AbortSignal

  user._id = 'student'
  user.position = ['student']
  await flushPromises()
  expect(oldRequest.aborted).toBe(true)
  expect(wrapper.find('[data-members]').exists()).toBe(false)
  expect(wrapper.findAll('.phx-tab').map((tab) => tab.text())).toEqual(['我的'])

  resolvePending({ activities: [{ id: 'old', name: '旧账号活动' }], more: false })
  await flushPromises()
  expect(wrapper.text()).not.toContain('旧账号活动')
  wrapper.unmount()
})
