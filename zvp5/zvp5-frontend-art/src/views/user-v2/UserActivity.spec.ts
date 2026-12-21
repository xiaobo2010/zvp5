import { flushPromises, mount } from '@vue/test-utils'
import { reactive } from 'vue'
import { createI18n } from 'vue-i18n'
import { createMemoryHistory, createRouter } from 'vue-router'
import { afterEach, expect, it, vi } from 'vitest'
import { zhCN as activity } from '@/i18n/locales/activity'
import { zhCN as common } from '@/i18n/locales/common'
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
    messages: { 'zh-CN': { activity, common, nav: { activity: '义工列表' } } }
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
  searchActivityTitles.mockImplementation(async function* () {
    yield [{ id: 'reading', name: '阅读义工' }]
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
  type TitleResult = { id: string; name: string }[]
  let resolvePending!: (result: TitleResult) => void
  const pending = new Promise<TitleResult>((resolve) => {
    resolvePending = resolve
  })
  searchActivityTitles.mockImplementationOnce(async function* () {
    yield await pending
  }).mockImplementation(async function* () {
    yield [{ id: 'new', name: '新账号活动' }]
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

  resolvePending([{ id: 'old', name: '旧账号活动' }])
  await flushPromises()
  expect(wrapper.text()).not.toContain('旧账号活动')
  wrapper.unmount()
})

it('pages through matching titles and resets when the query changes', async () => {
  searchActivityTitles.mockImplementation(async function* () {
    yield Array.from({ length: 6 }, (_, i) => ({ id: String(i), name: '义工 ' + i }))
    yield [{ id: 'last', name: '义工末项' }]
  })
  const { router, wrapper } = await mountPage('/activities/mine?search=义工')
  await flushPromises()
  expect(wrapper.findAll('.recent-entry')).toHaveLength(6)
  await wrapper.findAll('.search-pager button')[1]!.trigger('click')
  await flushPromises()
  expect(wrapper.get('.recent-entry').text()).toContain('义工末项')
  await router.replace('/activities/mine?search=工')
  await flushPromises()
  expect(wrapper.findAll('.recent-entry')).toHaveLength(6)
  expect(wrapper.get('.search-pager').text()).toContain('第 1 页')
  wrapper.unmount()
})
