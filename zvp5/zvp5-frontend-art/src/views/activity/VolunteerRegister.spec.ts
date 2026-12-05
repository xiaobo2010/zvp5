import { flushPromises, mount } from '@vue/test-utils'
import { expect, it, vi } from 'vitest'
import type { Activity } from '@/../types/v2'
import { ElAutocomplete } from 'element-plus/es/components/autocomplete/index.mjs'
import VolunteerRegister from './VolunteerRegister.vue'

const mocks = vi.hoisted(() => ({ read: vi.fn(), write: vi.fn() }))

vi.mock('@/api', () => ({
  default: { activity: { member: { reads_v3: mocks.read, insertMany: mocks.write } } }
}))
vi.mock('@/stores/user', () => ({
  useUserStore: () => ({ isLogin: true, _id: 'manager', position: ['admin'] })
}))
vi.mock('vue-i18n', () => {
  const copy: Record<string, string> = {
    'activity.batchRegister.readList': '读入名单',
    'activity.batchRegister.submit': '提交登记',
    'activity.batchRegister.savedSummary': '已登记 {saved} 条，{pending} 行需处理',
    'activity.batchRegister.invalidDuration': '请输入有效的时长。',
    'activity.batchRegister.durationRange': '时长必须大于 0 且不超过 25 小时。',
    'activity.batchRegister.modeMismatch': '计时类型与活动不匹配。',
    'activity.batchRegister.duplicate': '名单中同一成员及计时类型重复。'
  }
  return {
    useI18n: () => ({
      t: (key: string, params?: Record<string, unknown>) =>
        Object.entries(params ?? {}).reduce(
          (value, [name, replacement]) => value.replace(`{${name}}`, String(replacement)),
          copy[key] ?? key
        )
    })
  }
})
vi.mock('@/utils/errorMessage', () => ({ resolveErrorMessage: () => '请求失败' }))
vi.mock('@/plugins/axios.ts', () => ({ default: vi.fn() }))
vi.mock('./VolunteerOcrImport.vue', () => ({
  default: {
    emits: ['rows'],
    template: "<button @click=\"$emit('rows', [{ name: '重名', duration: 2 }])\">OCR</button>"
  }
}))
vi.mock('@/utils/studentIndex', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/utils/studentIndex')>()
  return {
    ...actual,
    loadStudentIndex: async () => ({
      students: [
        { oid: 'one', studentId: '0001', name: '小张' },
        { oid: 'two', studentId: '0002', name: '已登记' },
        { oid: 'three', studentId: '0003', name: '重名' },
        { oid: 'four', studentId: '0004', name: '重名' },
        { oid: 'five', studentId: '0005', name: '小李' }
      ],
      updatedAt: Date.now()
    })
  }
})

function mountRegistration() {
  return mount(VolunteerRegister, {
    props: {
      visible: true,
      account: 'manager',
      activity: { _id: 'activity', type: 'on-campus', status: 'pending' } as Activity
    },
    global: {
      stubs: {
        ElDialog: { template: '<div><slot /><slot name="footer" /></div>' },
        ElButton: { template: '<button><slot /></button>' }
      }
    }
  })
}

it('saves valid rows, retains each identified issue, and keeps the rest editable', async () => {
  localStorage.clear()
  mocks.read.mockResolvedValue({
    members: [{ member: 'two', mode: 'on-campus', duration: 1 }],
    total: 1
  })
  const wrapper = mountRegistration()
  await flushPromises()
  await wrapper
    .get('textarea')
    .setValue(
      [
        '学号,姓名,时长',
        '0001,小张,2',
        '0002,已登记,2',
        '0005,小李,1',
        '0005,小李,3',
        '0099,查不到,1'
      ].join('\n')
    )
  const click = async (label: string) => {
    await wrapper
      .findAll('button')
      .find((button) => button.text() === label)!
      .trigger('click')
  }
  await click('读入名单')
  await click('OCR')
  await click('提交登记')
  await flushPromises()
  expect(mocks.write).toHaveBeenCalledExactlyOnceWith(
    'activity',
    [{ member: 'one', mode: 'on-campus', duration: 2 }],
    { rejectExisting: true, timeout: 60000, suppressErrorToast: true }
  )
  expect(wrapper.emitted('registered')).toHaveLength(1)
  expect(wrapper.text()).toContain('已登记 1 条，5 行需处理')
  expect(wrapper.text()).toContain('已登记此类型')
  expect(wrapper.text()).toContain('同一成员及计时类型重复')
  expect(wrapper.text()).toContain('存在同名同学')
  expect(wrapper.text()).toContain('未找到该学号与姓名')
  expect(wrapper.findAll('tbody tr')).toHaveLength(5)
  wrapper.unmount()
})

it('fills the name from an exact ID and lets the user disambiguate matching names', async () => {
  localStorage.clear()
  const wrapper = mountRegistration()
  await flushPromises()
  const [id, name] = wrapper.findAllComponents(ElAutocomplete)
  await id.get('input').setValue('0001')
  await id.get('input').trigger('blur')
  await vi.waitFor(() => expect(name.get('input').element.value).toBe('小张'))

  await id.get('input').setValue('')
  await name.get('input').setValue('重名')
  await name.get('input').trigger('blur')
  await new Promise((resolve) => setTimeout(resolve, 0))
  expect(id.get('input').element.value).toBe('')
  await name.get('input').trigger('focus')
  await name.get('input').setValue('重')
  await vi.waitFor(() => {
    const options = [...document.querySelectorAll<HTMLElement>('[role="option"]')]
    expect(options.some((option) => option.textContent?.includes('0003'))).toBe(true)
    const selected = options.find((option) => option.textContent?.includes('0004'))
    expect(selected).toBeDefined()
  })
  const selected = [...document.querySelectorAll<HTMLElement>('[role="option"]')].find((option) =>
    option.textContent?.includes('0004')
  )!
  selected.click()
  await vi.waitFor(() => expect(id.get('input').element.value).toBe('0004'))
  expect(name.get('input').element.value).toBe('重名')
  wrapper.unmount()
})
