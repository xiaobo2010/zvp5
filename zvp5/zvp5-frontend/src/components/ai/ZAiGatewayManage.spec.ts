import { mount } from '@vue/test-utils'
import { describe, expect, it, vi } from 'vitest'
import ZAiGatewayManage from './ZAiGatewayManage.vue'
import { ADMIN_MANAGE_SECTIONS, type AdminManageSection } from './gatewayManage'

vi.mock('vue-i18n', () => ({
  useI18n: () => ({ t: (key: string) => key })
}))

vi.mock('element-plus', async () => {
  const { defineComponent, h } = await import('vue')
  const ElIcon = defineComponent({
    name: 'ElIcon',
    setup(_, { slots }) {
      return () => h('i', { class: 'el-icon-stub' }, slots.default?.())
    }
  })
  return { ElIcon }
})

function makePanelStub(name: string, testId: string) {
  return {
    name,
    template: `<div data-testid="${testId}" />`
  }
}

vi.mock('@/components/ai/ZAiKeysAdmin.vue', () => ({
  default: makePanelStub('ZAiKeysAdmin', 'panel-keys')
}))
vi.mock('@/components/ai/ZAiOcrEnginesAdmin.vue', () => ({
  default: makePanelStub('ZAiOcrEnginesAdmin', 'panel-engines')
}))
vi.mock('@/components/ai/ZAiModelsAdmin.vue', () => ({
  default: makePanelStub('ZAiModelsAdmin', 'panel-models')
}))
vi.mock('@/components/ai/ZAiQuotaAdmin.vue', () => ({
  default: makePanelStub('ZAiQuotaAdmin', 'panel-quota-admin')
}))
vi.mock('@/components/ai/ZAiHealthPanel.vue', () => ({
  default: makePanelStub('ZAiHealthPanel', 'panel-health')
}))
vi.mock('@/components/ai/ZAiLogsAdmin.vue', () => ({
  default: makePanelStub('ZAiLogsAdmin', 'panel-logs')
}))
vi.mock('@/components/ai/ZAiPromptAudit.vue', () => ({
  default: makePanelStub('ZAiPromptAudit', 'panel-monitor')
}))

describe('ZAiGatewayManage', () => {
  it('renders all 7 admin sections with tab accessibility attributes', () => {
    const wrapper = mount(ZAiGatewayManage, {
      props: { section: 'keys' }
    })

    const tablist = wrapper.find('[role="tablist"]')
    expect(tablist.exists()).toBe(true)
    expect(tablist.attributes('aria-label')).toBe('ai.manage.sectionsLabel')

    const tabs = wrapper.findAll('[role="tab"]')
    expect(tabs).toHaveLength(ADMIN_MANAGE_SECTIONS.length)
    expect(tabs.map((tab) => tab.text())).toEqual(
      ADMIN_MANAGE_SECTIONS.map((section) => `ai.tabs.${section}`)
    )

    expect(tabs[0].attributes('aria-selected')).toBe('true')
    expect(tabs[0].attributes('aria-controls')).toBe('ai-manage-panel')
    for (let i = 1; i < tabs.length; i++) {
      expect(tabs[i].attributes('aria-selected')).toBe('false')
    }

    const panel = wrapper.find('[role="tabpanel"]')
    expect(panel.exists()).toBe(true)
    expect(panel.attributes('id')).toBe('ai-manage-panel')
    expect(panel.attributes('aria-labelledby')).toBe('ai-manage-tab-keys')
  })

  it.each<AdminManageSection>(ADMIN_MANAGE_SECTIONS)(
    'renders corresponding panel for section "%s"',
    (section) => {
      const wrapper = mount(ZAiGatewayManage, {
        props: { section }
      })
      expect(wrapper.find(`[data-testid="panel-${section}"]`).exists()).toBe(true)
      expect(wrapper.find(`#ai-manage-tab-${section}`).attributes('aria-selected')).toBe('true')
    }
  )

  it('emits update:section when clicking another section and ignores active section', async () => {
    const wrapper = mount(ZAiGatewayManage, {
      props: { section: 'keys' }
    })

    await wrapper.find('#ai-manage-tab-keys').trigger('click')
    expect(wrapper.emitted('update:section')).toBeUndefined()

    await wrapper.find('#ai-manage-tab-models').trigger('click')
    expect(wrapper.emitted('update:section')).toEqual([['models']])
  })

  it('applies compact modifier class when compact is true', () => {
    const wrapper = mount(ZAiGatewayManage, {
      props: { section: 'health', compact: true }
    })
    expect(wrapper.find('.ai-manage').classes()).toContain('ai-manage--compact')
  })
})
