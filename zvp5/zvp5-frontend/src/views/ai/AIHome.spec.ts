import { flushPromises, mount } from '@vue/test-utils'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { reactive, ref } from 'vue'
import { createMemoryHistory, createRouter } from 'vue-router'
import AIHome from './AIHome.vue'
import { ADMIN_MANAGE_SECTIONS, type AdminManageSection } from '@/components/ai/gatewayManage'

const { userState, windowWidth, windowHeight, panelMountSpy } = vi.hoisted(() => ({
  userState: { position: ['admin'] as string[] },
  windowWidth: { value: 1280 },
  windowHeight: { value: 800 },
  panelMountSpy: vi.fn()
}))

const reactiveUserStore = reactive(userState)

const { ensureLocaleMock, maintenanceGuardMock } = vi.hoisted(() => ({
  ensureLocaleMock: vi.fn().mockResolvedValue(undefined),
  maintenanceGuardMock: vi.fn().mockReturnValue(true)
}))

vi.mock('vue-i18n', () => ({
  useI18n: () => ({ t: (key: string) => key })
}))

vi.mock('@/stores/user.ts', () => ({
  useUserStore: () => reactiveUserStore
}))

vi.mock('@/stores/user', () => ({
  useUserStore: () => reactiveUserStore
}))

vi.mock('@/i18n', () => ({
  ensureLocaleForPath: ensureLocaleMock
}))

vi.mock('@/router/maintenanceGuard', () => ({
  maintenanceGuard: maintenanceGuardMock
}))

vi.mock('@vueuse/core', () => ({
  useWindowSize: () => ({
    width: ref(windowWidth.value),
    height: ref(windowHeight.value)
  })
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

function makeTrackedStub(name: string, testId: string) {
  return {
    name,
    mounted() {
      panelMountSpy(testId)
    },
    template: `<div data-testid="${testId}" />`
  }
}

vi.mock('@/components/ai/ZAiChat.vue', () => ({
  default: makeTrackedStub('ZAiChat', 'panel-chat')
}))
vi.mock('@/components/ai/ZAiQuotaPanel.vue', () => ({
  default: makeTrackedStub('ZAiQuotaPanel', 'panel-quota')
}))
vi.mock('@/components/ai/ZAiScheduledTasks.vue', () => ({
  default: makeTrackedStub('ZAiScheduledTasks', 'panel-scheduled')
}))
vi.mock('@/components/ai/ZAiKeysAdmin.vue', () => ({
  default: makeTrackedStub('ZAiKeysAdmin', 'panel-keys')
}))
vi.mock('@/components/ai/ZAiOcrEnginesAdmin.vue', () => ({
  default: makeTrackedStub('ZAiOcrEnginesAdmin', 'panel-engines')
}))
vi.mock('@/components/ai/ZAiModelsAdmin.vue', () => ({
  default: makeTrackedStub('ZAiModelsAdmin', 'panel-models')
}))
vi.mock('@/components/ai/ZAiQuotaAdmin.vue', () => ({
  default: makeTrackedStub('ZAiQuotaAdmin', 'panel-quota-admin')
}))
vi.mock('@/components/ai/ZAiHealthPanel.vue', () => ({
  default: makeTrackedStub('ZAiHealthPanel', 'panel-health')
}))
vi.mock('@/components/ai/ZAiLogsAdmin.vue', () => ({
  default: makeTrackedStub('ZAiLogsAdmin', 'panel-logs')
}))
vi.mock('@/components/ai/ZAiPromptAudit.vue', () => ({
  default: makeTrackedStub('ZAiPromptAudit', 'panel-monitor')
}))

function createTestRouter() {
  const EmptyView = { template: '<div data-testid="empty-view" />' }
  return createRouter({
    history: createMemoryHistory(),
    routes: [
      { path: '/ai', name: 'ai', redirect: '/ai/chat' },
      { path: '/ai/manage', name: 'ai-manage-root', redirect: '/ai/manage/keys' },
      { path: '/ai/manage/:section', name: 'ai-manage', component: AIHome },
      {
        path: '/ai/:action(keys|engines|models|quota-admin|health|logs|monitor)',
        name: 'ai-legacy-admin',
        redirect: (to) => ({
          name: 'ai-manage',
          params: { section: to.params.action },
          query: to.query,
          hash: to.hash
        })
      },
      { path: '/ai/:action', name: 'ai-action', component: AIHome },
      { path: '/not-found', name: 'not-found', component: EmptyView }
    ]
  })
}

async function mountAt(path: string, positions: string[] = ['admin']) {
  reactiveUserStore.position = [...positions]
  const router = createTestRouter()
  await router.push(path)
  await router.isReady()

  const Root = { template: '<router-view />' }
  const wrapper = mount(Root, {
    global: {
      plugins: [router]
    }
  })
  await flushPromises()
  return { wrapper, router }
}

describe('AIHome', () => {
  beforeEach(() => {
    reactiveUserStore.position = ['admin']
    windowWidth.value = 1280
    windowHeight.value = 800
    panelMountSpy.mockClear()
    ensureLocaleMock.mockClear()
    maintenanceGuardMock.mockClear()
  })

  it('shows AI 网关管理 top-level tab only for admin and hides flat admin tabs', async () => {
    const adminView = await mountAt('/ai/chat', ['admin'])
    const adminTabs = adminView.wrapper.findAll('.ai-gateway-tab')
    expect(adminTabs.map((item) => item.text())).toEqual([
      'ai.tabs.chat',
      'ai.tabs.quota',
      'ai.tabs.scheduled',
      'ai.tabs.manage'
    ])
    expect(adminTabs.every((item) => item.attributes('role') === 'tab')).toBe(true)

    const deptView = await mountAt('/ai/chat', ['department'])
    const deptTabs = deptView.wrapper.findAll('.ai-gateway-tab')
    expect(deptTabs.map((item) => item.text())).toEqual([
      'ai.tabs.chat',
      'ai.tabs.quota',
      'ai.tabs.scheduled'
    ])
  })

  it.each<AdminManageSection>(ADMIN_MANAGE_SECTIONS)(
    'redirects legacy deep link /ai/%s to /ai/manage/%s for admin',
    async (section) => {
      const { wrapper, router } = await mountAt(`/ai/${section}`, ['admin'])

      expect(router.currentRoute.value.fullPath).toBe(`/ai/manage/${section}`)
      expect(wrapper.find(`[data-testid="panel-${section}"]`).exists()).toBe(true)

      const topManageTab = wrapper
        .findAll('.ai-gateway-tab')
        .find((item) => item.text() === 'ai.tabs.manage')
      expect(topManageTab?.attributes('aria-selected')).toBe('true')

      const subTab = wrapper.find(`#ai-manage-tab-${section}`)
      expect(subTab.attributes('aria-selected')).toBe('true')
    }
  )

  it.each<AdminManageSection>(ADMIN_MANAGE_SECTIONS)(
    'preserves section "%s" on direct entry / refresh at /ai/manage/%s',
    async (section) => {
      const { wrapper, router } = await mountAt(`/ai/manage/${section}`, ['admin'])

      expect(router.currentRoute.value.path).toBe(`/ai/manage/${section}`)
      expect(wrapper.find(`[data-testid="panel-${section}"]`).exists()).toBe(true)
      expect(wrapper.find(`#ai-manage-tab-${section}`).attributes('aria-selected')).toBe('true')
    }
  )

  it('defaults /ai/manage and invalid /ai/manage/* to /ai/manage/keys for admin', async () => {
    const rootRes = await mountAt('/ai/manage', ['admin'])
    expect(rootRes.router.currentRoute.value.path).toBe('/ai/manage/keys')
    expect(rootRes.wrapper.find('[data-testid="panel-keys"]').exists()).toBe(true)

    const invalidRes = await mountAt('/ai/manage/nonexistent', ['admin'])
    expect(invalidRes.router.currentRoute.value.path).toBe('/ai/manage/keys')
    expect(invalidRes.wrapper.find('[data-testid="panel-keys"]').exists()).toBe(true)
  })

  it('blocks non-admin department users from /ai/manage and legacy admin deep links', async () => {
    const blockedPaths = [
      '/ai/manage',
      '/ai/manage/keys',
      '/ai/manage/monitor',
      ...ADMIN_MANAGE_SECTIONS.map((s) => `/ai/${s}`)
    ]

    for (const path of blockedPaths) {
      panelMountSpy.mockClear()
      const { wrapper, router } = await mountAt(path, ['department'])
      expect(router.currentRoute.value.path).toBe('/ai/chat')
      expect(wrapper.find('[data-testid="panel-chat"]').exists()).toBe(true)
      for (const section of ADMIN_MANAGE_SECTIONS) {
        expect(panelMountSpy).not.toHaveBeenCalledWith(`panel-${section}`)
      }
    }
  })

  it('redirects users without AI permission to /not-found', async () => {
    const { router } = await mountAt('/ai/manage/keys', [])
    expect(router.currentRoute.value.path).toBe('/not-found')
    expect(panelMountSpy).not.toHaveBeenCalled()
  })

  it('keeps /ai/chat, /ai/quota, and /ai/scheduled behavior unchanged', async () => {
    const cases: Array<[string, string]> = [
      ['/ai/chat', 'panel-chat'],
      ['/ai/quota', 'panel-quota'],
      ['/ai/scheduled', 'panel-scheduled']
    ]

    for (const [path, testId] of cases) {
      const dept = await mountAt(path, ['department'])
      expect(dept.router.currentRoute.value.path).toBe(path)
      expect(dept.wrapper.find(`[data-testid="${testId}"]`).exists()).toBe(true)

      const admin = await mountAt(path, ['admin'])
      expect(admin.router.currentRoute.value.path).toBe(path)
      expect(admin.wrapper.find(`[data-testid="${testId}"]`).exists()).toBe(true)
    }

    const unknown = await mountAt('/ai/unknown-page', ['department'])
    expect(unknown.router.currentRoute.value.path).toBe('/ai/chat')
  })

  it('supports switching secondary tabs, browser back navigation, and remembers last section', async () => {
    const { wrapper, router } = await mountAt('/ai/chat', ['admin'])

    const manageTab = wrapper
      .findAll('.ai-gateway-tab')
      .find((item) => item.text() === 'ai.tabs.manage')!
    await manageTab.trigger('click')
    await flushPromises()
    expect(router.currentRoute.value.path).toBe('/ai/manage/keys')
    expect(wrapper.find('[data-testid="panel-keys"]').exists()).toBe(true)

    await wrapper.find('#ai-manage-tab-logs').trigger('click')
    await flushPromises()
    expect(router.currentRoute.value.path).toBe('/ai/manage/logs')
    expect(wrapper.find('[data-testid="panel-logs"]').exists()).toBe(true)

    const quotaTab = wrapper
      .findAll('.ai-gateway-tab')
      .find((item) => item.text() === 'ai.tabs.quota')!
    await quotaTab.trigger('click')
    await flushPromises()
    expect(router.currentRoute.value.path).toBe('/ai/quota')
    expect(wrapper.find('[data-testid="panel-quota"]').exists()).toBe(true)

    await manageTab.trigger('click')
    await flushPromises()
    expect(router.currentRoute.value.path).toBe('/ai/manage/logs')
    expect(wrapper.find('[data-testid="panel-logs"]').exists()).toBe(true)

    router.back()
    await flushPromises()
    expect(router.currentRoute.value.path).toBe('/ai/quota')
    expect(wrapper.find('[data-testid="panel-quota"]').exists()).toBe(true)

    router.back()
    await flushPromises()
    expect(router.currentRoute.value.path).toBe('/ai/manage/logs')
    expect(wrapper.find('[data-testid="panel-logs"]').exists()).toBe(true)
  })

  it('renders compact header and pill navigation cleanly in narrow/vertical viewport', async () => {
    windowWidth.value = 390
    windowHeight.value = 844

    const { wrapper } = await mountAt('/ai/manage/models', ['admin'])

    expect(wrapper.find('.yg-ai-home').classes()).toContain('is-compact')
    expect(wrapper.find('.ai-head__title').text()).toBe('ai.tabs.manage')
    expect(wrapper.find('.ai-head__back').attributes('aria-label')).toBe('ai.tabs.back')

    const pills = wrapper.findAll('.ai-tabs__pill')
    expect(pills.map((item) => item.text())).toEqual([
      'ai.tabs.chat',
      'ai.tabs.quota',
      'ai.tabs.scheduled',
      'ai.tabs.manage'
    ])
    const activePill = pills.find((item) => item.text() === 'ai.tabs.manage')
    expect(activePill?.attributes('aria-selected')).toBe('true')
    expect(wrapper.find('.ai-manage').classes()).toContain('ai-manage--compact')
    expect(wrapper.find('[data-testid="panel-models"]').exists()).toBe(true)
  })

  it('keeps desktop header layout at 1600×1200 and 1920×1080 viewports', async () => {
    for (const [w, h] of [
      [1600, 1200],
      [1920, 1080]
    ]) {
      windowWidth.value = w
      windowHeight.value = h
      const { wrapper } = await mountAt('/ai/chat', ['admin'])

      expect(wrapper.find('.yg-ai-home').classes()).not.toContain('is-compact')
      expect(wrapper.find('.ai-gateway-bar').exists()).toBe(true)
      expect(wrapper.find('.ai-head').exists()).toBe(false)
      expect(wrapper.findAll('.ai-gateway-tab')).toHaveLength(4)

      wrapper.unmount()
    }
  })

  it('reactively updates when admin role is granted or revoked after mount', async () => {
    const { wrapper, router } = await mountAt('/ai/chat', ['department'])
    expect(wrapper.findAll('.ai-gateway-tab')).toHaveLength(3)

    reactiveUserStore.position = ['department', 'admin']
    await flushPromises()
    expect(wrapper.findAll('.ai-gateway-tab')).toHaveLength(4)

    await router.push('/ai/manage/health')
    await flushPromises()
    expect(wrapper.find('[data-testid="panel-health"]').exists()).toBe(true)

    reactiveUserStore.position = ['department']
    await flushPromises()
    expect(router.currentRoute.value.path).toBe('/ai/chat')
    expect(wrapper.findAll('.ai-gateway-tab')).toHaveLength(3)
    expect(wrapper.find('[data-testid="panel-health"]').exists()).toBe(false)
  })

  it('verifies real router config redirects legacy deep links and preloads manage locale', async () => {
    const { default: appRouter } = await import('@/router/index')
    for (const section of ADMIN_MANAGE_SECTIONS) {
      await appRouter.push(`/ai/${section}?foo=1`)
      expect(appRouter.currentRoute.value.path).toBe(`/ai/manage/${section}`)
      expect(appRouter.currentRoute.value.query).toEqual({ foo: '1' })
    }
    expect(ensureLocaleMock).toHaveBeenCalledWith('/ai/keys')

    await appRouter.push('/ai/manage')
    expect(appRouter.currentRoute.value.path).toBe('/ai/manage/keys')

    await appRouter.push('/ai/quota')
    expect(appRouter.currentRoute.value.path).toBe('/ai/quota')
  })
})
