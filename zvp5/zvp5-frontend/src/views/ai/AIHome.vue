<script setup lang="ts">
import { useRoute, useRouter } from 'vue-router'
import { useUserStore } from '@/stores/user.ts'
import { computed, nextTick, ref, watch, type Component } from 'vue'
import { useI18n } from 'vue-i18n'
import { useWindowSize } from '@vueuse/core'
import { ElIcon } from 'element-plus/es/components/icon/index.mjs'
import { AlarmClock, ArrowLeft, Coin, Cpu, Setting } from '@element-plus/icons-vue'
import ZAiChat from '@/components/ai/ZAiChat.vue'
import ZAiQuotaPanel from '@/components/ai/ZAiQuotaPanel.vue'
import ZAiScheduledTasks from '@/components/ai/ZAiScheduledTasks.vue'
import ZAiGatewayManage from '@/components/ai/ZAiGatewayManage.vue'
import {
  DEFAULT_ADMIN_MANAGE_SECTION,
  isAdminManageSection,
  type AdminManageSection
} from '@/components/ai/gatewayManage'

type TopTabValue = 'chat' | 'quota' | 'scheduled' | 'manage'

interface GatewayTab {
  label: TopTabValue
  value: TopTabValue
  icon: Component
}

const BASE_ACTIONS = ['chat', 'quota', 'scheduled'] as const

const route = useRoute()
const router = useRouter()
const userStore = useUserStore()
const { t } = useI18n()

// 角色可能比页面晚一拍就绪（持久化恢复 / 登录后补权限）：用 computed 让管理员
// 分区跟着权限出现，而不是在 setup 时拍一张快照就再也不更新。
const isAdmin = computed(() => userStore.position.includes('admin'))
const canUseAi = computed(
  () => isAdmin.value || userStore.position.includes('department')
)

const current = ref<TopTabValue>('chat')
const manageSection = ref<AdminManageSection>(DEFAULT_ADMIN_MANAGE_SECTION)
const lastManageSection = ref<AdminManageSection>(DEFAULT_ADMIN_MANAGE_SECTION)

function isBaseAction(value: unknown): value is 'chat' | 'quota' | 'scheduled' {
  return typeof value === 'string' && (BASE_ACTIONS as readonly string[]).includes(value)
}

function replaceIfDifferent(target: string) {
  if (route.path !== target) {
    void router.replace(target)
  }
}

function syncFromRoute() {
  if (!canUseAi.value) {
    replaceIfDifferent('/not-found')
    return
  }

  const isManageRoute =
    route.name === 'ai-manage' ||
    route.name === 'ai-manage-root' ||
    route.path === '/ai/manage' ||
    route.path.startsWith('/ai/manage/')

  if (isManageRoute) {
    if (!isAdmin.value) {
      current.value = 'chat'
      replaceIfDifferent('/ai/chat')
      return
    }
    const section = route.params.section?.toString()
    if (!isAdminManageSection(section)) {
      current.value = 'manage'
      manageSection.value = DEFAULT_ADMIN_MANAGE_SECTION
      lastManageSection.value = DEFAULT_ADMIN_MANAGE_SECTION
      replaceIfDifferent(`/ai/manage/${DEFAULT_ADMIN_MANAGE_SECTION}`)
      return
    }
    current.value = 'manage'
    manageSection.value = section
    lastManageSection.value = section
    return
  }

  if (route.name === 'ai-action' || route.params.action !== undefined) {
    const action = route.params.action?.toString()
    if (isBaseAction(action)) {
      current.value = action
      return
    }
    if (action === 'manage') {
      if (isAdmin.value) {
        current.value = 'manage'
        manageSection.value = lastManageSection.value
        replaceIfDifferent(`/ai/manage/${lastManageSection.value}`)
      } else {
        current.value = 'chat'
        replaceIfDifferent('/ai/chat')
      }
      return
    }
    if (isAdminManageSection(action)) {
      if (isAdmin.value) {
        current.value = 'manage'
        manageSection.value = action
        lastManageSection.value = action
        const target = `/ai/manage/${action}`
        if (route.path !== target) {
          void router.replace({ path: target, query: route.query, hash: route.hash })
        }
      } else {
        current.value = 'chat'
        replaceIfDifferent('/ai/chat')
      }
      return
    }
    current.value = 'chat'
    replaceIfDifferent('/ai/chat')
  }
}

syncFromRoute()

const BASE_TABS: GatewayTab[] = [
  { label: 'chat', value: 'chat', icon: Cpu },
  { label: 'quota', value: 'quota', icon: Coin },
  { label: 'scheduled', value: 'scheduled', icon: AlarmClock }
]

const ADMIN_MANAGE_TAB: GatewayTab = {
  label: 'manage',
  value: 'manage',
  icon: Setting
}

const tabs = computed<GatewayTab[]>(() =>
  isAdmin.value ? [...BASE_TABS, ADMIN_MANAGE_TAB] : BASE_TABS
)

function selectTab(tab: TopTabValue) {
  if (tab === 'manage') {
    if (!isAdmin.value) {
      return
    }
    const target = `/ai/manage/${lastManageSection.value}`
    current.value = 'manage'
    manageSection.value = lastManageSection.value
    if (route.path !== target) {
      void router.push(target)
    }
    return
  }
  current.value = tab
  const target = `/ai/${tab}`
  if (route.path !== target) {
    void router.push(target)
  }
}

function selectManageSection(section: AdminManageSection) {
  if (!isAdmin.value) {
    return
  }
  manageSection.value = section
  lastManageSection.value = section
  const target = `/ai/manage/${section}`
  if (route.path !== target) {
    void router.push(target)
  }
}

watch(
  () => [route.name, route.path, route.params.action, route.params.section],
  syncFromRoute
)

watch([canUseAi, isAdmin], syncFromRoute)

/* 竖屏或窄屏用紧凑页头 + 胶囊导航；≥1024 横屏用单行页头 + 内嵌分区导航。 */
const { width, height } = useWindowSize()
const verticalMode = computed(() => width.value < height.value * 1.2)
const compactTabs = computed(() => verticalMode.value || width.value < 1024)

const tabsNavRef = ref<HTMLElement | null>(null)

function scrollActiveTabIntoView() {
  const nav = tabsNavRef.value
  if (!nav) {
    return
  }
  const active = nav.querySelector<HTMLElement>('.ai-tabs__pill.is-active')
  if (!active) {
    return
  }
  const target = active.offsetLeft - (nav.clientWidth - active.offsetWidth) / 2
  const reduced = window.matchMedia?.('(prefers-reduced-motion: reduce)').matches ?? false
  nav.scrollTo?.({ left: Math.max(0, target), behavior: reduced ? 'auto' : 'smooth' })
}

watch(
  [current, compactTabs],
  () => {
    void nextTick(() => {
      scrollActiveTabIntoView()
    })
  },
  { immediate: true }
)
</script>

<template>
  <div
    class="yg-ai-home"
    :class="{ 'yg-ai-home--chat': current === 'chat', 'is-compact': compactTabs }"
  >
    <template v-if="compactTabs">
      <header class="ai-head">
        <button
          type="button"
          class="yg-icon-btn ai-head__back"
          :aria-label="t('ai.tabs.back')"
          @click="router.back()"
        >
          <ElIcon :size="20" aria-hidden="true">
            <ArrowLeft />
          </ElIcon>
        </button>
        <div class="ai-head__titles">
          <h1 class="ai-head__title">{{ t('ai.tabs.' + current) }}</h1>
        </div>
      </header>

      <nav
        ref="tabsNavRef"
        class="ai-tabs yg-liquid-glass"
        role="tablist"
        :aria-label="t('ai.tabs.tabsLabel')"
      >
        <button
          v-for="tab in tabs"
          :key="tab.value"
          type="button"
          role="tab"
          class="ai-tabs__pill"
          :class="{ 'is-active': tab.value === current }"
          :aria-selected="tab.value === current"
          @click="selectTab(tab.value)"
        >
          <ElIcon :size="17" aria-hidden="true">
            <Component :is="tab.icon" />
          </ElIcon>
          <span class="ai-tabs__label">{{ t('ai.tabs.' + tab.value) }}</span>
        </button>
      </nav>
    </template>

    <!-- 桌面：单行工作区页头，分区导航贴合右侧，给对话区多留纵向空间 -->
    <header v-else class="ai-gateway-bar">
      <div class="ai-gateway-bar__intro">
        <button
          type="button"
          class="yg-icon-btn yg-icon-btn--ghost ai-gateway-bar__back"
          :aria-label="t('ai.tabs.back')"
          @click="router.back()"
        >
          <ElIcon :size="20" aria-hidden="true">
            <ArrowLeft />
          </ElIcon>
        </button>
        <div class="ai-gateway-bar__titles">
          <h1 class="ai-gateway-bar__title">{{ t('ai.title') }}</h1>
          <p v-if="current !== 'chat'" class="ai-gateway-bar__subtitle">
            {{ t('ai.subtitle') }}
          </p>
        </div>
      </div>

      <nav
        class="ai-gateway-tabs"
        role="tablist"
        :aria-label="t('ai.tabs.tabsLabel')"
      >
        <button
          v-for="tab in tabs"
          :key="tab.value"
          type="button"
          role="tab"
          class="ai-gateway-tab"
          :class="{ 'is-active': tab.value === current }"
          :aria-selected="tab.value === current"
          @click="selectTab(tab.value)"
        >
          <ElIcon :size="16" aria-hidden="true">
            <Component :is="tab.icon" />
          </ElIcon>
          <span>{{ t('ai.tabs.' + tab.value) }}</span>
        </button>
      </nav>
    </header>

    <div class="yg-ai-home__panel" :class="{ 'is-chat': current === 'chat' }">
      <template v-if="canUseAi">
        <ZAiChat v-if="current === 'chat'" />
        <ZAiQuotaPanel v-else-if="current === 'quota'" />
        <ZAiScheduledTasks v-else-if="current === 'scheduled'" />
        <ZAiGatewayManage
          v-else-if="current === 'manage' && isAdmin"
          :section="manageSection"
          :compact="compactTabs"
          @update:section="selectManageSection"
        />
      </template>
    </div>
  </div>
</template>

<style scoped>
.yg-ai-home {
  --yg-ai-viewport-inset: calc(
    var(--yg-header-height) + env(safe-area-inset-top, 0px) + var(--yg-space-6) +
      max(var(--yg-space-6), var(--yg-content-bottom-inset, 0px))
  );

  --yg-font-size-xs: clamp(12px, 0.25vw + 8px, 15px);
  --yg-font-size-sm: clamp(13px, 0.3vw + 8px, 16px);
  --yg-font-size-md: clamp(14px, 0.4vw + 8px, 18px);
  --yg-font-size-lg: clamp(16px, 0.5vw + 8px, 21px);
  --yg-font-size-xl: clamp(18px, 0.6vw + 8px, 24px);
  --yg-space-3: clamp(12px, 0.3vw + 8px, 16px);
  --yg-space-4: clamp(16px, 0.6vw + 8px, 26px);
  --yg-space-5: clamp(20px, 0.8vw + 10px, 32px);
  --yg-control-height-md: clamp(36px, 0.8vw + 22px, 44px);
  --yg-control-height-lg: clamp(44px, 0.9vw + 30px, 52px);

  display: flex;
  flex-direction: column;
  gap: var(--yg-space-3);
  width: 100%;
  min-width: 0;
  min-height: calc(100vh - var(--yg-ai-viewport-inset));
  min-height: calc(100dvh - var(--yg-ai-viewport-inset));
}

.yg-ai-home__panel {
  display: flex;
  flex-direction: column;
  flex: 1 1 auto;
  width: 100%;
  min-width: 0;
}

.yg-ai-home:not(.yg-ai-home--chat) .yg-ai-home__panel {
  max-width: 1480px;
  margin-inline: auto;
}

.yg-ai-home--chat {
  height: calc(100vh - var(--yg-ai-viewport-inset));
  height: calc(100dvh - var(--yg-ai-viewport-inset));
  max-height: 100%;
  min-height: 0;
  overflow: hidden;
}

.yg-ai-home--chat .yg-ai-home__panel {
  min-height: 0;
  overflow: hidden;
}

.ai-gateway-bar,
.ai-head,
.ai-tabs {
  flex: none;
}

/* 桌面单行页头：标题在左，分区导航贴底铺在右侧，底部一条分隔线贯穿整页 */
.ai-gateway-bar {
  display: flex;
  align-items: stretch;
  justify-content: space-between;
  gap: var(--yg-space-4);
  min-width: 0;
  min-height: clamp(56px, 4.6vw, 68px);
  border-bottom: 1px solid var(--yg-border-subtle);
}

.ai-gateway-bar__intro {
  display: flex;
  align-items: center;
  gap: var(--yg-space-3);
  min-width: 0;
  padding: var(--yg-space-1) 0;
}

.ai-gateway-bar__back {
  flex: 0 0 auto;
}

.ai-gateway-bar__titles {
  min-width: 0;
}

.ai-gateway-bar__title {
  margin: 0;
  font-size: clamp(20px, 1.35vw, 26px);
  font-weight: var(--yg-font-weight-semibold);
  line-height: var(--yg-line-height-tight);
  color: var(--yg-text-primary);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.ai-gateway-bar__subtitle {
  margin: var(--yg-space-1) 0 0;
  font-size: var(--yg-font-size-xs);
  line-height: var(--yg-line-height-snug);
  color: var(--yg-text-tertiary);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.yg-ai-home--chat .ai-gateway-bar {
  min-height: 56px;
}

.ai-gateway-tabs {
  display: flex;
  align-items: stretch;
  align-self: stretch;
  gap: var(--yg-space-1);
  min-width: 0;
  overflow-x: auto;
  scrollbar-width: none;
}

.ai-gateway-tabs::-webkit-scrollbar {
  display: none;
}

.ai-gateway-tab {
  position: relative;
  display: inline-flex;
  align-items: center;
  gap: var(--yg-space-2);
  flex: 0 0 auto;
  min-height: var(--yg-control-height-md);
  padding: 0 clamp(10px, 1.1vw, 20px);
  border: none;
  border-bottom: 2px solid transparent;
  background: transparent;
  color: var(--yg-text-tertiary);
  font-family: inherit;
  font-size: var(--yg-font-size-md);
  font-weight: var(--yg-font-weight-medium);
  line-height: var(--yg-line-height-snug);
  white-space: nowrap;
  cursor: pointer;
  transition:
    color var(--yg-dur-fast) var(--yg-ease-out),
    background-color var(--yg-dur-fast) var(--yg-ease-out),
    border-color var(--yg-dur-fast) var(--yg-ease-out);
}

.ai-gateway-tab:hover {
  color: var(--yg-text-primary);
  background-color: var(--yg-bg-hover);
}

.ai-gateway-tab:active {
  background-color: var(--yg-bg-active);
}

.ai-gateway-tab:focus-visible {
  outline: none;
  box-shadow: var(--yg-focus-ring);
  border-radius: var(--yg-radius-sm);
}

.ai-gateway-tab.is-active {
  color: var(--yg-color-primary-strong);
  border-bottom-color: var(--yg-color-primary);
}

/* 紧凑页头：返回按钮与标题同行 */
.ai-head {
  display: flex;
  align-items: center;
  gap: var(--yg-space-2);
  min-width: 0;
}

.ai-head__back {
  flex: 0 0 auto;
}

.ai-head__titles {
  min-width: 0;
}

.ai-head__title {
  margin: 0;
  font-size: var(--yg-font-size-xl);
  font-weight: var(--yg-font-weight-semibold);
  line-height: var(--yg-line-height-tight);
  color: var(--yg-text-primary);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.ai-tabs {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: var(--yg-space-1);
  row-gap: 6px;
  padding: var(--yg-space-1);
  border: none;
  border-radius: var(--yg-radius-pill);
  -webkit-backdrop-filter: blur(var(--yg-glass-blur-sm)) saturate(180%);
  backdrop-filter: blur(var(--yg-glass-blur-sm)) saturate(180%);
}

.ai-tabs__pill {
  display: inline-flex;
  align-items: center;
  gap: var(--yg-space-2);
  flex: 0 0 auto;
  min-height: var(--yg-control-height-md);
  padding: 0 var(--yg-space-3);
  border: none;
  border-radius: var(--yg-radius-pill);
  background-color: transparent;
  color: var(--yg-text-tertiary);
  font-family: inherit;
  font-size: var(--yg-font-size-sm);
  line-height: var(--yg-line-height-snug);
  white-space: nowrap;
  cursor: pointer;
  transition:
    color var(--yg-dur-base) var(--yg-ease-out),
    background-color var(--yg-dur-base) var(--yg-ease-out),
    box-shadow var(--yg-dur-base) var(--yg-ease-out);
}

.ai-tabs__pill:hover {
  color: var(--yg-text-primary);
  background-color: var(--yg-bg-hover);
}

.ai-tabs__pill:active {
  background-color: var(--yg-bg-active);
}

.ai-tabs__pill:focus-visible {
  outline: none;
  box-shadow: var(--yg-focus-ring);
}

.ai-tabs__pill.is-active {
  color: var(--yg-color-primary);
  background-color: var(--yg-color-primary-soft);
  box-shadow: var(--yg-shadow-sm);
  font-weight: var(--yg-font-weight-medium);
}

@media (max-width: 599px) {
  .ai-tabs {
    gap: 4px;
    row-gap: 4px;
    padding: 4px;
    border-radius: var(--yg-radius-lg);
  }

  .ai-tabs__pill {
    gap: 4px;
    min-height: 36px;
    padding: 0 10px;
    font-size: var(--yg-font-size-xs);
  }
}

@media (orientation: landscape) and (max-height: 600px) {
  .yg-ai-home {
    gap: var(--yg-space-2);
  }
}

@media (prefers-reduced-motion: reduce) {
  .ai-gateway-tab,
  .ai-tabs__pill {
    transition: none;
  }
}
</style>
