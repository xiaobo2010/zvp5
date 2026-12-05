import { flushPromises, mount } from '@vue/test-utils'
import { expect, it, vi } from 'vitest'
import type { Activity } from '@/../types/v2'
import VolunteerRegister from './VolunteerRegister.vue'

const mocks = vi.hoisted(() => ({ read: vi.fn(), write: vi.fn() }))

vi.mock('@/api', () => ({
  default: { activity: { member: { reads_v3: mocks.read, insertMany: mocks.write } } }
}))
vi.mock('@/stores/user', () => ({
  useUserStore: () => ({ isLogin: true, _id: 'manager', position: ['admin'] })
}))
vi.mock('vue-i18n', () => ({ useI18n: () => ({ t: (key: string) => key }) }))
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

it('saves valid rows, retains each identified issue, and keeps the rest editable', async () => {
  localStorage.clear()
  mocks.read.mockResolvedValue({
    members: [{ member: 'two', mode: 'on-campus', duration: 1 }],
    total: 1
  })
  const wrapper = mount(VolunteerRegister, {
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
