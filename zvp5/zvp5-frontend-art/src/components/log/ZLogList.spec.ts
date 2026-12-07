import { flushPromises, mount } from '@vue/test-utils'
import { beforeEach, expect, it, vi } from 'vitest'
import { defineComponent, h } from 'vue'
import ZLogList from './ZLogList.vue'
import i18n from '@/i18n'

const { read } = vi.hoisted(() => ({ read: vi.fn() }))
vi.mock('@/api', () => ({ default: { logs: { read } } }))
vi.mock('element-plus', async () => {
  const { defineComponent, h } = await import('vue')
  const model = (name: string) =>
    defineComponent({
      name,
      props: ['modelValue', 'label', 'value'],
      emits: ['update:modelValue'],
      setup:
        (_props, { slots }) =>
        () =>
          h('div', slots.default?.())
    })
  return {
    ElLoadingDirective: () => {},
    ElForm: { template: '<form><slot /></form>' },
    ElFormItem: defineComponent({
      props: ['label'],
      setup:
        (props, { slots }) =>
        () =>
          h('div', { 'data-label': props.label }, slots.default?.())
    }),
    ElInput: model('ElInput'),
    ElSelect: model('ElSelect'),
    ElOption: model('ElOption'),
    ElDatePicker: model('ElDatePicker'),
    ElCheckbox: model('ElCheckbox'),
    ElEmpty: defineComponent({
      props: ['description'],
      setup: (props) => () => h('p', props.description)
    }),
    ElButton: defineComponent({
      props: ['nativeType'],
      setup:
        (props, { slots }) =>
        () =>
          h('button', { type: props.nativeType || 'button' }, slots.default?.())
    })
  }
})

const Pagination = defineComponent({
  name: 'ZPagination',
  props: ['currentPage', 'pageSize', 'total'],
  emits: ['update:currentPage', 'update:pageSize'],
  setup: () => () => h('div')
})
const Card = defineComponent({
  props: ['log'],
  setup: (props) => () => h('p', { class: 'log-data' }, props.log.data)
})
function render(user = '') {
  return mount(ZLogList, {
    props: { user },
    global: {
      plugins: [i18n],
      stubs: { ZPagination: Pagination, ZLogCard: Card },
      directives: { loading: () => {} }
    }
  })
}
type Wrapper = ReturnType<typeof render>
async function setFilter(wrapper: Wrapper, label: string, value: unknown, component = 'ElInput') {
  wrapper
    .get(`[data-label="${label}"]`)
    .findComponent({ name: component })
    .vm.$emit('update:modelValue', value)
  await flushPromises()
}

beforeEach(() => {
  read.mockReset()
  read.mockResolvedValue({ data: [], size: 0 })
})

it('applies all filters together on the server and resets pagination', async () => {
  const wrapper = render()
  await flushPromises()
  wrapper.findComponent(Pagination).vm.$emit('update:currentPage', 3)
  await flushPromises()
  const calls = read.mock.calls.length
  await setFilter(wrapper, '综合关键词', ' keyword ')
  await setFilter(wrapper, '日志 ID（精确）', 'A'.repeat(24))
  await setFilter(wrapper, '用户内部 ID（精确）', ' user-oid ')
  await setFilter(wrapper, '用户姓名 / 学号', ' TEST001 ')
  await setFilter(wrapper, '学海设备 ID（精确）', ' device-1 ')
  await setFilter(wrapper, '来源 IP（精确）', ' 203.0.113.7 ')
  await setFilter(wrapper, '请求 URL', ' /api/test ')
  await setFilter(wrapper, '详情关键词', ' 100% ')
  await setFilter(wrapper, '浏览器 / 客户端 UA', ' Firefox ')
  await setFilter(wrapper, '日志类型（可多选）', ['user_login', 'system_op'], 'ElSelect')
  await setFilter(wrapper, '日志级别（可多选）', ['warning'], 'ElSelect')
  await setFilter(wrapper, '用户身份', 'identified', 'ElSelect')
  await setFilter(wrapper, '时间排序', 'asc', 'ElSelect')
  await setFilter(wrapper, '时间范围', [new Date(100000), new Date(200000)], 'ElDatePicker')
  wrapper.findComponent({ name: 'ElCheckbox' }).vm.$emit('update:modelValue', true)
  expect(read.mock.calls.length).toBe(calls)
  await wrapper.get('form').trigger('submit')
  await flushPromises()
  expect(read).toHaveBeenLastCalledWith(
    1,
    10,
    'keyword',
    'user-oid',
    'device-1',
    expect.objectContaining({
      types: ['user_login', 'system_op'],
      levels: ['warning'],
      log_id: 'a'.repeat(24),
      user_query: 'TEST001',
      client_ip: '203.0.113.7',
      url: '/api/test',
      detail: '100%',
      user_agent: 'Firefox',
      identity: 'identified',
      order: 'asc',
      include_hidden: true,
      time_start: 100,
      time_end: 200
    })
  )
  expect(read.mock.calls.length).toBe(calls + 1)
  await wrapper
    .findAll('button')
    .find((button) => button.text() === '重置')!
    .trigger('click')
  await flushPromises()
  expect(read).toHaveBeenLastCalledWith(
    1,
    10,
    '',
    '',
    '',
    expect.objectContaining({
      types: [],
      levels: [],
      time_start: undefined,
      time_end: undefined,
      log_id: '',
      user_query: '',
      client_ip: '',
      url: '',
      detail: '',
      user_agent: '',
      identity: 'all',
      order: 'desc',
      include_hidden: false
    })
  )
  wrapper.unmount()
})

it('resets to page one when changing page size or the fixed user', async () => {
  const wrapper = render('fixed-user')
  await flushPromises()
  expect(wrapper.find('[data-label="用户内部 ID（精确）"]').exists()).toBe(false)
  wrapper.findComponent(Pagination).vm.$emit('update:currentPage', 4)
  await flushPromises()
  wrapper.findComponent(Pagination).vm.$emit('update:pageSize', 20)
  await flushPromises()
  expect(read).toHaveBeenLastCalledWith(1, 20, '', 'fixed-user', '', expect.any(Object))
  await wrapper.setProps({ user: 'new-user' })
  await flushPromises()
  expect(read).toHaveBeenLastCalledWith(1, 20, '', 'new-user', '', expect.any(Object))
  wrapper.unmount()
})

it('rejects invalid IDs and reversed time ranges before making a request', async () => {
  const wrapper = render()
  await flushPromises()
  await setFilter(wrapper, '日志 ID（精确）', 'invalid')
  await wrapper.get('form').trigger('submit')
  expect(wrapper.get('[role="alert"]').text()).toContain('24 位')
  expect(read).toHaveBeenCalledTimes(1)
  await setFilter(wrapper, '日志 ID（精确）', '')
  await setFilter(wrapper, '时间范围', [new Date(200000), new Date(100000)], 'ElDatePicker')
  await wrapper.get('form').trigger('submit')
  expect(wrapper.get('[role="alert"]').text()).toContain('不能晚于')
  expect(read).toHaveBeenCalledTimes(1)
  wrapper.unmount()
})

it('discards a slow old response after applying newer filters', async () => {
  let oldResult!: (value: unknown) => void
  let newResult!: (value: unknown) => void
  read
    .mockImplementationOnce(
      () =>
        new Promise((resolve) => {
          oldResult = resolve
        })
    )
    .mockImplementationOnce(
      () =>
        new Promise((resolve) => {
          newResult = resolve
        })
    )
  const wrapper = render()
  await setFilter(wrapper, '综合关键词', 'new')
  await wrapper.get('form').trigger('submit')
  await flushPromises()
  newResult({ data: [{ _id: 'new', data: '新结果' }], size: 1 })
  await flushPromises()
  oldResult({ data: [{ _id: 'old', data: '过时结果' }], size: 1 })
  await flushPromises()
  expect(wrapper.get('.log-data').text()).toBe('新结果')
  wrapper.unmount()
})

it('distinguishes request failure from an empty filter result and allows retry', async () => {
  read.mockRejectedValueOnce(new Error('offline'))
  const wrapper = render()
  await flushPromises()
  expect(wrapper.get('[role="alert"]').text()).toContain('日志加载失败')
  await wrapper
    .findAll('button')
    .find((button) => button.text() === '刷新')!
    .trigger('click')
  await flushPromises()
  expect(wrapper.find('[role="alert"]').exists()).toBe(false)
  expect(wrapper.text()).toContain('没有符合条件的日志')
  wrapper.unmount()
})
