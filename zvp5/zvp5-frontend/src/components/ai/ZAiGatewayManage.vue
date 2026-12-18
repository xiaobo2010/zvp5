<script setup lang="ts">
import { computed, nextTick, ref, watch, type Component } from 'vue'
import { useI18n } from 'vue-i18n'
import { ElIcon } from 'element-plus/es/components/icon/index.mjs'
import { Box, Cpu, DataLine, Key, Monitor, Odometer, Tickets } from '@element-plus/icons-vue'
import ZAiKeysAdmin from '@/components/ai/ZAiKeysAdmin.vue'
import ZAiOcrEnginesAdmin from '@/components/ai/ZAiOcrEnginesAdmin.vue'
import ZAiModelsAdmin from '@/components/ai/ZAiModelsAdmin.vue'
import ZAiQuotaAdmin from '@/components/ai/ZAiQuotaAdmin.vue'
import ZAiHealthPanel from '@/components/ai/ZAiHealthPanel.vue'
import ZAiLogsAdmin from '@/components/ai/ZAiLogsAdmin.vue'
import ZAiPromptAudit from '@/components/ai/ZAiPromptAudit.vue'
import type { AdminManageSection } from './gatewayManage'

interface ManageSectionItem {
  value: AdminManageSection
  icon: Component
}

const props = defineProps<{
  section: AdminManageSection
  compact?: boolean
}>()

const emit = defineEmits<{
  'update:section': [section: AdminManageSection]
}>()

const { t } = useI18n()

const MANAGE_SECTIONS: ManageSectionItem[] = [
  { value: 'keys', icon: Key },
  { value: 'engines', icon: Cpu },
  { value: 'models', icon: Box },
  { value: 'quota-admin', icon: DataLine },
  { value: 'health', icon: Odometer },
  { value: 'logs', icon: Tickets },
  { value: 'monitor', icon: Monitor }
]

const PANEL_COMPONENTS: Record<AdminManageSection, Component> = {
  keys: ZAiKeysAdmin,
  engines: ZAiOcrEnginesAdmin,
  models: ZAiModelsAdmin,
  'quota-admin': ZAiQuotaAdmin,
  health: ZAiHealthPanel,
  logs: ZAiLogsAdmin,
  monitor: ZAiPromptAudit
}

const activePanel = computed<Component>(() => PANEL_COMPONENTS[props.section] ?? ZAiKeysAdmin)

const navRef = ref<HTMLElement | null>(null)

function scrollActiveSectionIntoView() {
  const nav = navRef.value
  if (!nav) {
    return
  }
  const active = nav.querySelector<HTMLElement>('.ai-manage-nav__item.is-active')
  if (!active) {
    return
  }
  const target = active.offsetLeft - (nav.clientWidth - active.offsetWidth) / 2
  const reduced = window.matchMedia?.('(prefers-reduced-motion: reduce)').matches ?? false
  nav.scrollTo?.({ left: Math.max(0, target), behavior: reduced ? 'auto' : 'smooth' })
}

watch(
  () => props.section,
  () => {
    void nextTick(scrollActiveSectionIntoView)
  },
  { immediate: true }
)

function selectSection(next: AdminManageSection) {
  if (next !== props.section) {
    emit('update:section', next)
  }
}
</script>

<template>
  <div class="ai-manage" :class="{ 'ai-manage--compact': compact }">
    <div class="ai-manage__nav-shell">
      <nav
        ref="navRef"
        class="ai-manage-nav"
        role="tablist"
        :aria-label="t('ai.manage.sectionsLabel')"
      >
        <button
          v-for="item in MANAGE_SECTIONS"
          :id="`ai-manage-tab-${item.value}`"
          :key="item.value"
          type="button"
          role="tab"
          class="ai-manage-nav__item"
          :class="{ 'is-active': item.value === section }"
          :aria-selected="item.value === section"
          aria-controls="ai-manage-panel"
          @click="selectSection(item.value)"
        >
          <ElIcon :size="16" aria-hidden="true">
            <Component :is="item.icon" />
          </ElIcon>
          <span>{{ t('ai.tabs.' + item.value) }}</span>
        </button>
      </nav>
    </div>

    <div
      id="ai-manage-panel"
      class="ai-manage__panel"
      role="tabpanel"
      :aria-labelledby="`ai-manage-tab-${section}`"
    >
      <Component :is="activePanel" />
    </div>
  </div>
</template>

<style scoped>
.ai-manage {
  display: flex;
  flex-direction: column;
  gap: var(--yg-space-4);
  min-width: 0;
}

.ai-manage__nav-shell {
  position: relative;
  min-width: 0;
}

.ai-manage-nav {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 6px;
  padding: 6px;
  border: 1px solid var(--yg-border-default);
  border-radius: var(--yg-radius-lg);
  background-color: var(--yg-bg-surface);
  box-shadow: var(--yg-shadow-sm);
}

.ai-manage-nav__item {
  display: inline-flex;
  align-items: center;
  gap: var(--yg-space-2);
  flex: 0 0 auto;
  min-height: clamp(34px, 2.6vw, 40px);
  padding: 0 clamp(10px, 1vw, 16px);
  border: 1px solid transparent;
  border-radius: var(--yg-radius-md);
  background-color: transparent;
  color: var(--yg-text-secondary);
  font-family: inherit;
  font-size: var(--yg-font-size-sm);
  font-weight: var(--yg-font-weight-regular);
  line-height: var(--yg-line-height-snug);
  white-space: nowrap;
  cursor: pointer;
  transition:
    color var(--yg-dur-fast) var(--yg-ease-out),
    background-color var(--yg-dur-fast) var(--yg-ease-out),
    border-color var(--yg-dur-fast) var(--yg-ease-out),
    box-shadow var(--yg-dur-fast) var(--yg-ease-out);
}

.ai-manage-nav__item:hover {
  color: var(--yg-text-primary);
  background-color: var(--yg-bg-hover);
}

.ai-manage-nav__item:active {
  background-color: var(--yg-bg-active);
}

.ai-manage-nav__item:focus-visible {
  outline: none;
  box-shadow: var(--yg-focus-ring);
}

.ai-manage-nav__item.is-active {
  color: var(--yg-color-primary-strong);
  background-color: var(--yg-color-primary-soft);
  border-color: color-mix(in srgb, var(--yg-color-primary) 26%, transparent);
  box-shadow: var(--yg-shadow-xs);
  font-weight: var(--yg-font-weight-medium);
}

.ai-manage__panel {
  min-width: 0;
}

.ai-manage__panel > :deep(*) {
  animation: ai-manage-panel-in var(--yg-dur-base) var(--yg-ease-out) both;
}

@keyframes ai-manage-panel-in {
  from {
    opacity: 0;
    transform: translateY(4px);
  }
  to {
    opacity: 1;
    transform: none;
  }
}

.ai-manage--compact {
  gap: var(--yg-space-3);
}

.ai-manage--compact .ai-manage-nav {
  flex-wrap: nowrap;
  overflow-x: auto;
  scrollbar-width: none;
  -webkit-overflow-scrolling: touch;
  padding: 4px;
  border-radius: var(--yg-radius-md);
}

.ai-manage--compact .ai-manage-nav::-webkit-scrollbar {
  display: none;
}

.ai-manage--compact .ai-manage-nav__item {
  gap: 6px;
  min-height: 36px;
  padding: 0 12px;
  font-size: var(--yg-font-size-xs);
}

@media (pointer: coarse) {
  .ai-manage-nav__item {
    min-height: var(--yg-control-height-lg);
  }

  .ai-manage--compact .ai-manage-nav__item {
    min-height: 44px;
  }
}

@media (prefers-reduced-motion: reduce) {
  .ai-manage-nav__item {
    transition: none;
  }

  .ai-manage__panel > :deep(*) {
    animation: none;
  }
}
</style>
