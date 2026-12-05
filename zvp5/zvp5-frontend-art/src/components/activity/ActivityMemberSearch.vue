<script setup lang="ts">
import { computed, onBeforeUnmount, ref, watch } from 'vue'
import { RouterLink, useRoute, useRouter } from 'vue-router'
import { useI18n } from 'vue-i18n'
import { ElMessageBox } from 'element-plus/es/components/message-box/index.mjs'
import ZActivityMode from '@/components/tags/ZActivityMode.vue'
import api from '@/api'
import type { User } from '@/../types'
import { resolveErrorMessage } from '@/utils/errorMessage'
import { useUserStore } from '@/stores/user'
import { hasRegisterRole } from '@/views/activity/registerAccess'

const props = defineProps<{ account: string }>()
const user = useUserStore()
const route = useRoute()
const router = useRouter()
const { t } = useI18n()
const userPageSize = 8
const recordPageSize = 15
type Record = Awaited<ReturnType<typeof api.user.activity.read>>['activities'][number]
type Participant = Pick<User, '_id' | 'name' | 'id'>
interface Result {
  person: Participant
  records: (Record & { mine: NonNullable<Record['mine']> })[]
  page: number
  total: number
  loaded: number
  busy: boolean
  error: string
}

const keyword = computed(() =>
  typeof route.query.member === 'string' ? route.query.member.trim() : ''
)
const input = ref(keyword.value)
const page = ref(1)
const total = ref(0)
const results = ref<Result[]>([])
const busy = ref(false)
const error = ref('')
const editing = ref('')
const duration = ref('')
const saving = ref('')
const rowError = ref<{ id: string; message: string }>()
let version = 0
let active = true

onBeforeUnmount(() => {
  active = false
  version++
})

function canEdit() {
  return active && user.isLogin && user._id === props.account && hasRegisterRole(user.position)
}

function search() {
  void router.replace({ query: { ...route.query, member: input.value.trim() } })
}

async function loadRecords(result: Result, request: number) {
  if (result.busy) return
  result.busy = true
  result.error = ''
  try {
    const response = await api.user.activity.read(result.person._id, result.page, recordPageSize)
    if (request !== version) return
    const seen = new Set(result.records.map(({ mine }) => mine._id))
    for (const activity of response.activities) {
      if (activity.mine && !seen.has(activity.mine._id)) {
        result.records.push({ ...activity, mine: activity.mine })
        seen.add(activity.mine._id)
      }
    }
    result.loaded += recordPageSize
    result.total = response.total
    result.page++
  } catch (reason) {
    result.error = resolveErrorMessage(reason, 'activity.view.loadFailed')
  } finally {
    result.busy = false
  }
}

async function loadUsers() {
  const request = ++version
  const query = keyword.value
  results.value = []
  total.value = 0
  error.value = ''
  editing.value = ''
  rowError.value = undefined
  busy.value = Boolean(query)
  if (!query) return
  try {
    const response = await api.user.read_v2(page.value, userPageSize, query)
    if (request !== version) return
    total.value = response.size
    results.value = response.users.map((person) => ({
      person,
      records: [],
      page: 1,
      total: 0,
      loaded: 0,
      busy: false,
      error: ''
    }))
    await Promise.all(results.value.map((result) => loadRecords(result, request)))
  } catch (reason) {
    if (request === version) error.value = resolveErrorMessage(reason, 'activity.view.loadFailed')
  } finally {
    if (request === version) busy.value = false
  }
}

watch(
  keyword,
  (value) => {
    input.value = value
    page.value = 1
    void loadUsers()
  },
  { immediate: true }
)

function changePage(next: number) {
  page.value = next
  void loadUsers()
}

function startEdit(member: NonNullable<Record['mine']>) {
  editing.value = member._id
  duration.value = String(member.duration)
  rowError.value = undefined
}

function cancelEdit() {
  editing.value = ''
  rowError.value = undefined
}

async function changeDuration(activity: Result['records'][number]) {
  if (saving.value || !canEdit()) return
  const member = activity.mine
  const value = Number(duration.value)
  if (!(value > 0 && value <= 30)) {
    rowError.value = { id: member._id, message: '请输入大于 0 且不超过 30 的时长。' }
    return
  }
  saving.value = member._id
  try {
    await api.activity.duration.modify(member._id, activity._id, value, member.mode, {
      silent: true
    })
    member.duration = value
    if (editing.value === member._id) editing.value = ''
    rowError.value = undefined
  } catch (reason) {
    rowError.value = { id: member._id, message: resolveErrorMessage(reason) }
  } finally {
    saving.value = ''
  }
}

async function remove(result: Result, activity: Result['records'][number]) {
  if (saving.value || result.busy || !canEdit()) return
  const id = activity.mine._id
  saving.value = id
  rowError.value = undefined
  try {
    await ElMessageBox.confirm(
      t('activity.member.dialog.actions.removeMessage'),
      t('activity.member.dialog.actions.removeTitle'),
      {
        type: 'warning',
        confirmButtonText: t('activity.member.dialog.actions.remove'),
        cancelButtonText: t('activity.member.dialog.actions.cancel'),
        confirmButtonClass: 'el-button--danger'
      }
    )
    if (!canEdit()) return
    await api.activity.member.remove(id, activity._id, props.account)
    // The next server page uses an offset, so restart from the first page after a deletion.
    result.records = result.records.filter(({ mine }) => mine._id !== id)
    result.total = Math.max(0, result.total - 1)
    if (editing.value === id) editing.value = ''
    if (result.loaded < result.total + 1) {
      result.loaded = 0
      result.page = 1
      await loadRecords(result, version)
    }
  } catch (reason) {
    if (reason !== 'cancel' && reason !== 'close') {
      rowError.value = { id, message: resolveErrorMessage(reason) }
    }
  } finally {
    saving.value = ''
  }
}
</script>

<template>
  <section class="yg-card member-search" aria-label="搜索义工成员">
    <form class="search-controls" @submit.prevent="search">
      <input
        v-model="input"
        maxlength="64"
        class="yg-input"
        aria-label="姓名或学号"
        placeholder="输入姓名或学号"
        :disabled="Boolean(saving)"
      />
      <button class="yg-btn yg-btn--primary" :disabled="Boolean(saving)" type="submit">搜索</button>
    </form>
    <p v-if="busy" role="status">正在读取登记记录…</p>
    <div v-else-if="error" role="alert">
      {{ error }} <button class="yg-btn yg-btn--ghost" @click="loadUsers">重试</button>
    </div>
    <p v-else-if="keyword && !results.some((result) => result.records.length || result.error)">
      这页没有匹配的义工记录。
    </p>
    <div v-if="results.some((result) => result.records.length)" class="search-table">
      <table>
        <thead>
          <tr>
            <th>活动名称</th>
            <th>学号</th>
            <th>姓名</th>
            <th>时长</th>
            <th>类型</th>
            <th>操作</th>
          </tr>
        </thead>
        <tbody>
          <template v-for="result in results" :key="result.person._id">
            <tr v-for="activity in result.records" :key="activity.mine._id">
              <td>
                <RouterLink :to="{ name: 'activity-view', params: { id: activity._id } }">{{
                  activity.name
                }}</RouterLink>
              </td>
              <td>{{ String(result.person.id ?? '') }}</td>
              <td>{{ result.person.name }}</td>
              <td>
                <input
                  v-if="editing === activity.mine._id"
                  v-model="duration"
                  class="yg-input duration-input"
                  type="number"
                  min="0"
                  max="30"
                  step="any"
                  aria-label="时长（小时）"
                  :disabled="Boolean(saving)"
                  @keydown.enter.prevent="changeDuration(activity)"
                />
                <span v-else>{{ activity.mine.duration }} h</span>
              </td>
              <td><ZActivityMode :mode="activity.mine.mode" /></td>
              <td>
                <div class="search-controls">
                  <template v-if="editing === activity.mine._id">
                    <button
                      class="yg-btn yg-btn--primary"
                      :disabled="Boolean(saving)"
                      @click="changeDuration(activity)"
                    >
                      保存
                    </button>
                    <button
                      class="yg-btn yg-btn--ghost"
                      :disabled="Boolean(saving)"
                      @click="cancelEdit"
                    >
                      取消
                    </button>
                  </template>
                  <button
                    v-else
                    class="yg-btn yg-btn--ghost"
                    :disabled="Boolean(saving)"
                    @click="startEdit(activity.mine)"
                  >
                    修改时长
                  </button>
                  <button
                    class="yg-btn yg-btn--ghost"
                    :disabled="Boolean(saving) || result.busy"
                    @click="remove(result, activity)"
                  >
                    移除
                  </button>
                </div>
                <span v-if="rowError?.id === activity.mine._id" class="search-error" role="alert">{{
                  rowError.message
                }}</span>
              </td>
            </tr>
          </template>
        </tbody>
      </table>
    </div>
    <template v-for="result in results" :key="result.person._id">
      <div v-if="result.error || result.loaded < result.total" class="search-controls">
        <span v-if="result.error" class="search-error" role="alert">{{ result.error }}</span>
        <button
          class="yg-btn yg-btn--ghost"
          :disabled="result.busy || Boolean(saving)"
          @click="loadRecords(result, version)"
        >
          {{ result.person.name }}（{{ result.person.id }}）{{
            result.error ? '重试' : '查看更多记录'
          }}
        </button>
      </div>
    </template>
    <div v-if="total > userPageSize || page > 1" class="search-controls">
      <button
        class="yg-btn yg-btn--ghost"
        :disabled="busy || Boolean(saving) || page === 1"
        @click="changePage(page - 1)"
      >
        上一页
      </button>
      <span>匹配人员第 {{ page }} 页，共 {{ total }} 人</span>
      <button
        class="yg-btn yg-btn--ghost"
        :disabled="busy || Boolean(saving) || page * userPageSize >= total"
        @click="changePage(page + 1)"
      >
        下一页
      </button>
    </div>
  </section>
</template>

<style scoped>
.member-search {
  display: grid;
  gap: 0.75rem;
  padding: 1rem;
}
.search-controls {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 0.4rem;
}
.search-table {
  overflow-x: auto;
}
.search-table table {
  width: 100%;
  min-width: 42rem;
  border-collapse: collapse;
}
.search-table th,
.search-table td {
  text-align: left;
  padding: 0.5rem;
  border-bottom: 1px solid var(--yg-border-subtle);
}
.search-table a {
  color: var(--yg-text-link);
}
.search-error {
  color: var(--el-color-danger);
}
.duration-input {
  width: 6rem;
}
</style>
