import { flushPromises, mount } from '@vue/test-utils'
import { createMemoryHistory, createRouter } from 'vue-router'
import { createI18n } from 'vue-i18n'
import { beforeEach, expect, it, vi } from 'vitest'
import ActivityMemberSearch from './ActivityMemberSearch.vue'
import { zhCN as activityMessages } from '@/i18n/locales/activity'

import { zhCN as common } from '@/i18n/locales/common'

const mocks = vi.hoisted(() => ({
  users: vi.fn(),
  records: vi.fn(),
  modify: vi.fn(),
  remove: vi.fn(),
  confirm: vi.fn()
}))

vi.mock('@/api', () => ({
  default: {
    user: { read_v2: mocks.users, activity: { read: mocks.records } },
    activity: { duration: { modify: mocks.modify }, member: { remove: mocks.remove } }
  }
}))
vi.mock('@/stores/user', () => ({
  useUserStore: () => ({ isLogin: true, _id: 'manager', position: ['department'] })
}))
vi.mock('@/components/tags/ZActivityMode.vue', () => ({ default: { template: '<span />' } }))
vi.mock('@/utils/errorMessage', () => ({ resolveErrorMessage: () => '请求失败' }))
vi.mock('element-plus/es/components/message-box/index.mjs', () => ({
  ElMessageBox: { confirm: mocks.confirm }
}))

const page = { template: '<div />' }
function record(id: string, member: string) {
  return {
    _id: id,
    name: id,
    mine: { _id: 'record-' + id, member, status: 'effective', mode: 'on-campus', duration: 2 }
  }
}

beforeEach(() => vi.resetAllMocks())

it('shows each matching student record, keeps leading zeros, and edits or removes the selected record', async () => {
  const router = createRouter({
    history: createMemoryHistory(),
    routes: [
      { path: '/activities', component: page },
      { path: '/activity/details/:id', name: 'activity-view', component: page }
    ]
  })
  await router.push('/activities?member=小林')
  mocks.users.mockResolvedValue({
    users: [
      { _id: 'student-1', name: '小林', id: '0001' },
      { _id: 'student-2', name: '小林', id: '0002' }
    ],
    size: 2
  })
  mocks.records.mockImplementation(async (member: string, page: number) => {
    if (member === 'student-2') {
      return {
        activities: [
          record('活动乙', member),
          ...Array.from({ length: 7 }, (_, index) => record(`活动乙 ${index}`, member))
        ],
        total: 8
      }
    }
    return {
      activities:
        page === 1
          ? Array.from({ length: 8 }, (_, index) => record(`活动甲 ${index}`, member))
          : [record('不应读取的下一页', member)],
      total: 8
    }
  })
  mocks.confirm.mockResolvedValue(undefined)
  const wrapper = mount(ActivityMemberSearch, {
    props: { account: 'manager', keyword: '小林', scope: { tab: 'campus' } },
    global: {
      plugins: [
        router,
        createI18n({
          legacy: false,
          locale: 'zh-CN',
          messages: { 'zh-CN': { activity: activityMessages, common } }
        })
      ],
      stubs: { ZActivityMode: true }
    }
  })
  await flushPromises()
  expect(mocks.users).toHaveBeenCalledWith(1, 16, '小林', '', expect.any(AbortSignal))
  expect(wrapper.findAll('th').map((cell) => cell.text())).toEqual([
    '活动名称',
    '学号',
    '姓名',
    '时长',
    '类型',
    '操作'
  ])
  expect(wrapper.text()).toContain('0001')
  expect(wrapper.text()).toContain('0002')
  expect(wrapper.findAll('tbody tr')).toHaveLength(12)
  const pager = () => wrapper.findAll('.search-pager button')
  expect(pager()[0]!.attributes('disabled')).toBeDefined()
  await pager()[1]!.trigger('click')
  await flushPromises()
  expect(wrapper.findAll('tbody tr')).toHaveLength(4)
  expect(wrapper.text()).toContain('活动乙 6')
  expect(pager()[1]!.attributes('disabled')).toBeDefined()
  await pager()[0]!.trigger('click')
  await flushPromises()
  expect(wrapper.findAll('tbody tr')).toHaveLength(12)
  expect(mocks.records).toHaveBeenCalledTimes(2)
  expect(mocks.records.mock.calls.every(([, page]) => page === 1)).toBe(true)

  const lastRow = wrapper.findAll('tbody tr').find((row) => row.text().includes('活动乙'))!
  await lastRow
    .findAll('button')
    .find((button) => button.text() === '修改时长')!
    .trigger('click')
  await lastRow.get('input').setValue('3.5')
  await lastRow.get('input').trigger('keydown.enter')
  await flushPromises()
  expect(mocks.modify).toHaveBeenCalledWith('record-活动乙', '活动乙', 3.5, 'on-campus', {
    silent: true
  })
  expect(lastRow.text()).toContain('3.5 小时')
  mocks.records.mockResolvedValueOnce({
    activities: Array.from({ length: 8 }, (_, i) => record('活动甲 ' + i, 'student-1')),
    total: 8
  }).mockResolvedValueOnce({
    activities: Array.from({ length: 7 }, (_, i) => record('活动乙 ' + i, 'student-2')),
    total: 7
  })
  await lastRow
    .findAll('button')
    .find((button) => button.text() === '移除')
    ?.trigger('click')
  await flushPromises()
  expect(mocks.remove).toHaveBeenCalledWith('record-活动乙', '活动乙', 'manager')
  expect(wrapper.findAll('.activity-title').map((link) => link.text())).not.toContain('活动乙›')
  wrapper.unmount()
})
