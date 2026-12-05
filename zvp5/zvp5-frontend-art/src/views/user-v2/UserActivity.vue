<script setup lang="ts">
import ArtHeader from '@/components/art/ArtHeader.vue'
import { ElIcon } from 'element-plus/es/components/icon/index.mjs'
import { ElInput } from 'element-plus/es/components/input/index.mjs'
import { Search } from '@element-plus/icons-vue'
import { computed, watch, defineAsyncComponent, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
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
const legacyMemberQuery = computed(() =>
  canManage.value && typeof route.query.member === 'string' ? route.query.member.trim() : ''
)
const keyword = computed(
  () =>
    legacyMemberQuery.value ||
    (typeof route.query.search === 'string' ? route.query.search.trim() : '')
)
const input = ref(keyword.value)
watch(keyword, (value) => (input.value = value))

const searchKind = computed(() => {
  if (!canManage.value) return 'activity'
  if (legacyMemberQuery.value || /^[0-9]+$/.test(keyword.value)) return 'member'
  if (/^[\p{Script=Han}·]{1,4}$/u.test(keyword.value)) return 'both'
  return 'activity'
})
const listRole = computed(() =>
  tab.value === 'recent' ? (keyword.value ? 'campus' : undefined) : tab.value
)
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

function submitSearch() {
  const search = input.value.normalize('NFKC').trim()
  input.value = search
  if (search === keyword.value && route.query.member === undefined) return
  void router.replace({ query: search ? { search } : {} })
}
</script>

<template>
  <div class="art-page">
    <ArtHeader catalogue="02" eyebrow="Activity" :title="t('nav.activity')" />

    <div class="activity-toolbar">
      <nav class="phx-tabs" aria-label="义工活动范围">
        <button
          v-for="pane in panes"
          :key="pane.value"
          type="button"
          class="phx-tab"
          :class="{ 'is-active': tab === pane.value }"
          :aria-current="tab === pane.value ? 'page' : undefined"
          @click="moveTo(pane.value)"
        >
          <span class="phx-tab__fill" aria-hidden="true"></span>
          <ElIcon class="phx-tab__icon" aria-hidden="true"><component :is="pane.icon" /></ElIcon>
          <span class="phx-tab__text">{{ pane.label }}</span>
        </button>
      </nav>
      <form
        class="activity-search"
        role="search"
        aria-describedby="activity-search-scope"
        @submit.prevent="submitSearch"
      >
        <ElInput
          v-model="input"
          :placeholder="canManage ? '搜索活动、姓名或学号' : '搜索活动名称'"
          :aria-label="canManage ? '搜索活动、姓名或学号' : '搜索活动名称'"
          :prefix-icon="Search"
          :autofocus="route.query.member === ''"
          maxlength="64"
          clearable
          @clear="submitSearch"
        />
        <button type="submit" class="yg-btn yg-btn--ghost">搜索</button>
        <p id="activity-search-scope" class="activity-search__scope">
          活动搜索覆盖当前栏目的全部活动，不受当前页限制。
        </p>
      </form>
    </div>
    <ActivityMemberSearch
      v-if="keyword && searchKind !== 'activity'"
      :key="user._id"
      :account="user._id"
      :keyword="keyword"
    />
    <section v-if="tab === 'recent' && !keyword" class="yg-card recent-activities">
      <p v-if="!recent.length">打开义工活动详情后，活动会显示在这里。</p>
      <ul v-else>
        <li v-for="activity in recent" :key="activity.id">
          <button
            type="button"
            class="recent-entry"
            @click="router.push({ name: 'activity-view', params: { id: activity.id } })"
          >
            <span class="recent-name">{{ activity.name }}</span>
            <time :datetime="new Date(activity.visitedAt).toISOString()">
              {{ dayjs(activity.visitedAt).format('YYYY-MM-DD HH:mm') }}
            </time>
            <span aria-hidden="true">›</span>
          </button>
        </li>
      </ul>
    </section>
    <ZActivityList
      v-else-if="listRole && searchKind !== 'member'"
      :key="JSON.stringify([listRole, keyword, user._id])"
      class="phx-list"
      :role="listRole"
      external-search
    >
      <template v-if="keyword" #title>活动名称</template>
    </ZActivityList>
  </div>
</template>

<style scoped>
.activity-toolbar {
  display: flex;
  align-items: center;
  gap: 0.5rem;
}
.activity-toolbar {
  flex-wrap: wrap;
  justify-content: space-between;
  margin-block-end: 0.75rem;
}
.activity-toolbar .phx-tabs {
  margin-block-end: 0;
  min-width: 0;
}
.activity-search {
  display: grid;
  grid-template-columns: minmax(0, 1fr) auto;
  align-items: center;
  gap: 0.5rem;
  flex: 0 1 21rem;
  margin-inline-start: auto;
}
.activity-search__scope {
  grid-column: 1 / -1;
  margin: 0;
  color: var(--yg-text-secondary);
  font-size: 0.78rem;
  line-height: 1.35;
}
.recent-activities {
  padding: 1rem;
}
.recent-activities ul {
  margin: 0;
  padding: 0;
  list-style: none;
}
.recent-activities li + li {
  border-top: 1px solid var(--yg-border-subtle);
}
.recent-entry {
  display: flex;
  width: 100%;
  align-items: center;
  gap: 0.75rem;
  padding: 0.8rem;
  border: 0;
  border-radius: 0.5rem;
  background: transparent;
  color: inherit;
  text-align: left;
  font: inherit;
  cursor: pointer;
}
.recent-entry:hover,
.recent-entry:focus-visible {
  background: var(--el-fill-color-light);
}
.recent-name {
  flex: 1 1 auto;
  font-weight: 650;
  overflow-wrap: anywhere;
}
.recent-activities time {
  color: var(--yg-text-secondary);
  white-space: nowrap;
}
</style>
