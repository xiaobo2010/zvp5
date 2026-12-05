import { flushPromises, mount } from '@vue/test-utils'
import { expect, it, vi } from 'vitest'
import { createMemoryHistory, createRouter } from 'vue-router'
import ZActivityCreate from './ZActivityCreate.vue'

const { insert } = vi.hoisted(() => ({ insert: vi.fn() }))
vi.mock('@/api', () => ({ default: { activity: { insert } } }))
vi.mock('@/stores/user', () => ({ useUserStore: () => ({ _id: 'manager' }) }))
vi.mock('vue-i18n', () => ({ useI18n: () => ({ t: (key: string) => key }) }))
vi.mock('@/utils/errorMessage', () => ({ resolveErrorMessage: () => '保存失败' }))
vi.mock('@/components/markdown', () => ({ ZMarkdownEditor: { template: '<div />' } }))
vi.mock('@/components/form/ZSelectActivityMode.vue', () => ({
  default: { template: '<button type="button" @click="$emit(\'update:modelValue\', \'on-campus\')">校内</button>' }
}))

it('opens the new activity detail immediately after creation', async () => {
  const page = { template: '<div />' }
  const router = createRouter({
    history: createMemoryHistory(),
    routes: [
      { path: '/activity/create', component: page },
      { path: '/activity/details/:id', name: 'activity-view', component: page }
    ]
  })
  await router.push('/activity/create')
  insert.mockResolvedValue('new-activity')
  const wrapper = mount(ZActivityCreate, {
    global: {
      plugins: [router],
      stubs: {
        ElForm: { template: '<form><slot /></form>' },
        ElFormItem: { template: '<div><slot /></div>' },
        ElScrollbar: { template: '<div><slot /></div>' },
        ElInput: {
          template: '<input @input="$emit(\'update:modelValue\', $event.target.value)" />'
        },
        ElDatePicker: {
          template: '<input @input="$emit(\'update:modelValue\', $event.target.value)" />'
        }
      }
    }
  })
  await wrapper.findAll('input')[0].setValue('校园活动')
  await wrapper.findAll('input')[1].setValue('2026-12-05')
  await wrapper.get('button[type="button"]').trigger('click')
  await wrapper.get('form').trigger('submit')
  await flushPromises()
  expect(insert).toHaveBeenCalledExactlyOnceWith(expect.objectContaining({
    name: '校园活动', type: 'on-campus', date: '2026-12-05'
  }))
  expect(router.currentRoute.value.fullPath).toBe('/activity/details/new-activity')
  wrapper.unmount()
})
