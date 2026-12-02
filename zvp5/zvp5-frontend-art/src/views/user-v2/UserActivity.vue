<script setup lang="ts">
import { ElIcon } from 'element-plus/es/components/icon/index.mjs'
import { ref, watch, type Component as VueComponent } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { ZActivityList } from '@/components'
import { useHeaderStore } from '@/stores/header'
import { useI18n } from 'vue-i18n'
import { User, Group, School } from '@icon-park/vue-next'
import { useUserStore } from '@/stores/user'

const header = useHeaderStore()
const { t } = useI18n()
const user = useUserStore()

header.setHeader(t('nav.activity'))

const route = useRoute()
const router = useRouter()

const tab = ref<'campus' | 'class' | 'mine'>('mine')

watch(
  () => route.params.mode,
  (mode) => {
    const value = Array.isArray(mode) ? mode[0] : mode
    tab.value = value === 'class' || value === 'campus' ? value : 'mine'
    header.setHeader(t('nav.activity'))
  },
  { immediate: true }
)

const panes = [
  {
    value: 'mine',
    color: 'primary',
    icon: User,
    visibility: true
  },
  {
    value: 'class',
    color: 'warning',
    icon: Group,
    visibility: user.position.includes('secretary') || user.position.includes('admin')
  },
  {
    value: 'campus',
    color: 'danger',
    icon: School,
    visibility: user.position.includes('department') || user.position.includes('admin')
  }
] as Array<{
  value: string
  color: 'primary' | 'success' | 'warning' | 'danger' | 'info' | ''
  icon: VueComponent
  visibility?: boolean
}>

function moveTo(type: string) {
  // 等新路由就绪后再切换页签，避免新列表挂载时仍读到旧页签的高页码。
  router.replace({ path: `/activities/${type}`, query: {} })
}
</script>

<template>
  <div class="yg-v2-page phx phx-activity">
    <header class="phx-head">
      <div class="phx-head__copy">
        <p class="phx-head__eyebrow">Activity · {{ tab }}</p>
        <h1 class="phx-head__title">义工活动</h1>
        <p class="phx-head__lead">
          查看你参与的、班级的与全校的义工活动；状态与时长以平台记录为准。
        </p>
      </div>
      <span class="phx-head__index" aria-hidden="true">02</span>
    </header>

    <nav class="phx-tabs" aria-label="义工活动范围">
      <span class="phx-tabs__label" aria-hidden="true">Scope</span>
      <button
        v-for="pane in panes.filter((item) => item.visibility)"
        :key="pane.value"
        type="button"
        class="phx-tab"
        :class="{ 'is-active': tab === pane.value }"
        :aria-current="tab === pane.value ? 'page' : undefined"
        @click="moveTo(pane.value)"
      >
        <span class="phx-tab__fill" aria-hidden="true"></span>
        <ElIcon class="phx-tab__icon" aria-hidden="true"><component :is="pane.icon" /></ElIcon>
        <span class="phx-tab__text">{{ t(`activity.view.panels.${pane.value}.short`) }}</span>
        <span class="phx-tab__code" aria-hidden="true">{{ pane.value }}</span>
      </button>
    </nav>

    <ZActivityList class="phx-list" :role="tab" :key="tab" />
  </div>
</template>
