<script setup lang="ts">
import ArtHeader from '@/components/art/ArtHeader.vue'
import { ElIcon } from 'element-plus/es/components/icon/index.mjs'
import { ElInput } from 'element-plus/es/components/input/index.mjs'
import { Search } from '@element-plus/icons-vue'
import { computed, watch, defineAsyncComponent, onBeforeUnmount, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { useDebounceFn } from '@vueuse/core'
import { ZActivityList } from '@/components'
import { useHeaderStore } from '@/stores/header'
import { useI18n } from 'vue-i18n'
import { User, Group, School, History } from '@icon-park/vue-next'
import { useUserStore } from '@/stores/user'
import { hasRegisterRole } from '@/views/activity/registerAccess'
import { readRecentActivities } from '@/utils/recentActivities'
import dayjs from '@/plugins/dayjs'
import {
  normalizeActivityQuery,
  searchActivityTitles,
  type ActivitySearchScope
} from '@/components/activity/searchActivities'
import { resolveErrorMessage } from '@/utils/errorMessage'

const ActivityMemberSearch = defineAsyncComponent(() =>
  import('@/components/activity/ActivityMemberSearch.vue').then((module) => module.default)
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
const keyword = computed(() =>
  normalizeActivityQuery(
    legacyMemberQuery.value || (typeof route.query.search === 'string' ? route.query.search : '')
  )
)
const input = ref(keyword.value)
watch(keyword, (value) => {
  if (normalizeActivityQuery(input.value) !== value) input.value = value
})
const recent = computed(() => {
  if (tab.value !== 'recent') return []
  // Re-read history when this account enters the recent tab.
  return readRecentActivities(user._id)
})
const scope = computed<ActivitySearchScope>(() => {
  switch (tab.value) {
    case 'recent':
      return { tab: 'recent', activities: recent.value }
    case 'mine':
      return { tab: 'mine', account: user._id }
    case 'class':
      return { tab: 'class', classId: user.class_id ?? '' }
    case 'campus':
    default:
      return { tab: 'campus' }
  }
})
const panes = computed(() =>
  [
    {
      value: 'recent',
      label: t('activity.view.panels.recent.short'),
      icon: History,
      show: canManage.value
    },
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
const selectedTab = computed(() => t(`activity.view.panels.${tab.value}.short`))
const placeholder = computed(() =>
  t(canManage.value ? 'activity.search.managerPlaceholder' : 'activity.search.activityPlaceholder')
)
const titleResults = ref<Awaited<ReturnType<typeof searchActivityTitles>>>()
const titleLoading = ref(false)
const titleError = ref('')
const retryTitle = ref(0)

watch(
  [keyword, scope, () => user._id, retryTitle],
  async ([query, currentScope], _, onCleanup) => {
    titleResults.value = undefined
    titleError.value = ''
    titleLoading.value = Boolean(query)
    if (!query) return
    const request = new AbortController()
    onCleanup(() => request.abort())
    try {
      const result = await searchActivityTitles(currentScope, query, request.signal)
      if (!request.signal.aborted) titleResults.value = result
    } catch (error) {
      if (!request.signal.aborted)
        titleError.value = resolveErrorMessage(error, 'activity.search.failed')
    } finally {
      if (!request.signal.aborted) titleLoading.value = false
    }
  },
  { immediate: true }
)

watch(
  () => route.path,
  () => header.setHeader(t('nav.activity'))
)

function searchQuery() {
  const { member: _member, search: _search, page: _page, ...rest } = route.query
  const search = normalizeActivityQuery(input.value)
  return search ? { ...rest, search } : rest
}

function moveTo(mode: string) {
  if (mode === tab.value) return
  debouncedSearch.cancel()
  void router.replace({ name: 'activity-mode', params: { mode }, query: searchQuery() })
}

const composing = ref(false)
function submitSearch() {
  if (composing.value) return
  debouncedSearch.cancel()
  if (normalizeActivityQuery(input.value) === keyword.value && route.query.member === undefined)
    return
  void router.replace({ query: searchQuery() })
}

const debouncedSearch = useDebounceFn(submitSearch, 300)
function scheduleSearch() {
  if (composing.value) return
  if (normalizeActivityQuery(input.value)) void debouncedSearch()
  else submitSearch()
}
function finishComposition() {
  composing.value = false
}
function startComposition() {
  composing.value = true
  debouncedSearch.cancel()
}
watch([input, composing], scheduleSearch)
onBeforeUnmount(debouncedSearch.cancel)
</script>

<template>
  <div class="art-page">
    <ArtHeader catalogue="02" eyebrow="Activity" :title="t('nav.activity')" />

    <div class="activity-toolbar">
      <nav class="phx-tabs" :aria-label="t('activity.search.scopeLabel')">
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
          :placeholder="placeholder"
          :aria-label="placeholder"
          :prefix-icon="Search"
          :autofocus="route.query.member === ''"
          maxlength="64"
          clearable
          @compositionstart="startComposition"
          @compositionend="finishComposition"
          @clear="submitSearch"
        />
        <button type="submit" class="yg-btn yg-btn--ghost">
          {{ t('activity.search.action') }}
        </button>
        <p id="activity-search-scope" class="activity-search__scope">
          {{ t('activity.search.scope', { tab: selectedTab }) }}
        </p>
      </form>
    </div>
    <div v-if="keyword" class="activity-results">
      <section class="yg-card recent-activities" aria-labelledby="activity-results-heading">
        <h2 id="activity-results-heading">{{ t('activity.search.activities') }}</h2>
        <p v-if="titleLoading" role="status">{{ t('activity.search.loading') }}</p>
        <p v-else-if="titleError" role="alert">
          {{ titleError }}
          <button type="button" class="yg-btn yg-btn--ghost" @click="retryTitle++">
            {{ t('activity.view.retry') }}
          </button>
        </p>
        <p v-else-if="!titleResults?.activities.length">{{ t('activity.search.noActivities') }}</p>
        <template v-else>
          <ul>
            <li v-for="activity in titleResults.activities" :key="activity.id">
              <RouterLink
                class="recent-entry"
                :to="{
                  name: 'activity-view',
                  params: { id: activity.id },
                  query: activity.session ? { session: activity.session } : {}
                }"
              >
                <span class="recent-name">{{ activity.name }}</span>
                <time
                  v-if="activity.visitedAt"
                  :datetime="new Date(activity.visitedAt).toISOString()"
                >
                  {{ dayjs(activity.visitedAt).format('YYYY-MM-DD HH:mm') }}
                </time>
                <span aria-hidden="true">›</span>
              </RouterLink>
            </li>
          </ul>
          <p v-if="titleResults.more" role="status">
            {{ t('activity.search.refine', { count: titleResults.activities.length }) }}
          </p>
        </template>
      </section>
      <ActivityMemberSearch
        v-if="canManage"
        :key="user._id"
        :account="user._id"
        :keyword="keyword"
        :scope="scope"
      />
    </div>
    <section v-else-if="tab === 'recent'" class="yg-card recent-activities">
      <p v-if="!recent.length">{{ t('activity.view.panels.recent.empty') }}</p>
      <ul v-else>
        <li v-for="activity in recent" :key="activity.id">
          <RouterLink
            class="recent-entry"
            :to="{ name: 'activity-view', params: { id: activity.id } }"
          >
            <span class="recent-name">{{ activity.name }}</span>
            <time :datetime="new Date(activity.visitedAt).toISOString()">
              {{ dayjs(activity.visitedAt).format('YYYY-MM-DD HH:mm') }}
            </time>
            <span aria-hidden="true">›</span>
          </RouterLink>
        </li>
      </ul>
    </section>
    <ZActivityList
      v-else
      :key="JSON.stringify([tab, user._id, user.class_id])"
      class="phx-list"
      :role="tab"
      external-search
    />
  </div>
</template>

<style scoped>
.activity-toolbar {
  display: flex;
  align-items: center;
  gap: 0.5rem;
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
.activity-results {
  display: grid;
  gap: 0.75rem;
}
.recent-activities h2 {
  margin: 0 0 0.5rem;
  font-size: 1rem;
  font-weight: 650;
}
.recent-activities p {
  margin: 0.5rem 0 0;
  color: var(--yg-text-secondary);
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
  text-decoration: none;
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
