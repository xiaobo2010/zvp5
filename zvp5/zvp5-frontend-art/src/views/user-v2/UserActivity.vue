<script setup lang="ts">
import ArtHeader from '@/components/art/ArtHeader.vue'
import { ElIcon } from 'element-plus/es/components/icon/index.mjs'
import { computed, watch, defineAsyncComponent } from 'vue'
import { RouterLink, useRoute, useRouter } from 'vue-router'
import { ZActivityList } from '@/components'
import { useHeaderStore } from '@/stores/header'
import { useI18n } from 'vue-i18n'
import { User, Group, School, History } from '@icon-park/vue-next'
import { useUserStore } from '@/stores/user'
import { hasRegisterRole } from '@/views/activity/registerAccess'
import { readRecentActivities } from '@/utils/recentActivities'
import dayjs from '@/plugins/dayjs'

const ActivityMemberSearch = defineAsyncComponent(
  () => import('@/components/activity/ActivityMemberSearch.vue')
)

const header = useHeaderStore()
const { t } = useI18n()
const user = useUserStore()

header.setHeader(t('nav.activity'))

const route = useRoute()
const router = useRouter()

const canManage = computed(() => user.isLogin && hasRegisterRole(user.position))
const canSeeClass = computed(
  () => user.position.includes('secretary') || user.position.includes('admin')
)
const tab = computed(() => {
  const mode = route.params.mode
  if (mode === 'mine' || (mode === 'class' && canSeeClass.value)) return mode
  if (mode === 'campus' && canManage.value) return mode
  return canManage.value ? 'recent' : 'mine'
})
const searchMembers = computed(() => canManage.value && route.query.member !== undefined)
const recent = computed(() => {
  if (tab.value !== 'recent') return []
  // Re-read history when this account enters the recent tab.
  return readRecentActivities(user._id)
})
const panes = computed(() =>
  [
    { value: 'recent', label: '近期访问', icon: History, show: canManage.value },
    { value: 'mine', label: t('activity.view.panels.mine.short'), icon: User, show: true },
    {
      value: 'class',
      label: t('activity.view.panels.class.short'),
      icon: Group,
      show: canSeeClass.value
    },
    {
      value: 'campus',
      label: t('activity.view.panels.campus.short'),
      icon: School,
      show: canManage.value
    }
  ].filter((pane) => pane.show)
)

watch(
  () => route.path,
  () => header.setHeader(t('nav.activity'))
)

function moveTo(mode: string) {
  void router.replace({ name: 'activity-mode', params: { mode } })
}

function toggleSearch() {
  if (searchMembers.value && tab.value === 'recent') {
    moveTo('campus')
    return
  }
  void router.replace({
    query: searchMembers.value
      ? { search: route.query.search }
      : { member: '', search: route.query.search }
  })
}
</script>

<template>
  <div class="art-page">
    <ArtHeader catalogue="02" eyebrow="Activity" :title="t('nav.activity')" />

    <nav class="phx-tabs" aria-label="义工活动范围">
      <span class="phx-tabs__label" aria-hidden="true">Scope</span>
      <button
        v-for="pane in panes"
        :key="pane.value"
        type="button"
        class="phx-tab"
        :class="{ 'is-active': tab === pane.value && !searchMembers }"
        :aria-current="tab === pane.value && !searchMembers ? 'page' : undefined"
        @click="moveTo(pane.value)"
      >
        <span class="phx-tab__fill" aria-hidden="true"></span>
        <ElIcon class="phx-tab__icon" aria-hidden="true"><component :is="pane.icon" /></ElIcon>
        <span class="phx-tab__text">{{ pane.label }}</span>
      </button>
    </nav>

    <div v-if="canManage" class="activity-search-actions">
      <button
        v-if="tab === 'recent' && !searchMembers"
        class="yg-btn yg-btn--ghost"
        @click="moveTo('campus')"
      >
        按活动名称搜索
      </button>
      <button v-else-if="searchMembers" class="yg-btn yg-btn--ghost" @click="toggleSearch">
        按活动名称搜索
      </button>
      <button v-if="!searchMembers" class="yg-btn yg-btn--ghost" @click="toggleSearch">
        按姓名或学号搜索
      </button>
    </div>
    <ActivityMemberSearch v-if="searchMembers" :key="user._id" :account="user._id" />
    <section v-else-if="tab === 'recent'" class="yg-card recent-activities">
      <p v-if="!recent.length">打开义工活动详情后，活动会显示在这里。</p>
      <ul v-else>
        <li v-for="activity in recent" :key="activity.id">
          <RouterLink :to="{ name: 'activity-view', params: { id: activity.id } }">
            {{ activity.name }}
          </RouterLink>
          <time :datetime="new Date(activity.visitedAt).toISOString()">
            {{ dayjs(activity.visitedAt).format('YYYY-MM-DD HH:mm') }}
          </time>
        </li>
      </ul>
    </section>
    <ZActivityList v-else class="phx-list" :role="tab" :key="tab" />
  </div>
</template>

<style scoped>
.activity-search-actions {
  display: flex;
  flex-wrap: wrap;
  gap: 0.5rem;
  margin-bottom: 0.75rem;
}
.recent-activities {
  padding: 1rem;
}
.recent-activities ul {
  margin: 0;
  padding: 0;
  list-style: none;
}
.recent-activities li {
  display: flex;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 0.5rem;
  padding: 0.7rem 0;
  border-bottom: 1px solid var(--yg-border-subtle);
}
.recent-activities a {
  color: var(--yg-text-link);
}
.recent-activities time {
  color: var(--yg-text-secondary);
}
</style>
