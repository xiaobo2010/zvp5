<script setup lang="ts">
import { ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import { ElMessageBox } from 'element-plus/es/components/message-box/index.mjs'
import ZActivityMode from '@/components/tags/ZActivityMode.vue'
import api from '@/api'
import { resolveErrorMessage } from '@/utils/errorMessage'
import { useUserStore } from '@/stores/user'
import { hasRegisterRole } from '@/views/activity/registerAccess'
import SearchPager from './SearchPager.vue'
import { useSearchPages } from './useSearchPages'
import {
  searchMemberRegistrations,
  type ActivitySearchScope,
  type MemberRegistration
} from './searchActivities'

const props = defineProps<{ account: string; keyword: string; scope: ActivitySearchScope }>()
const user = useUserStore()
const { t } = useI18n()
const { rows, results, page, hasNext, busy, error, goTo, reset } =
  useSearchPages<MemberRegistration>(12)
const retry = ref(0)
const editing = ref('')
const duration = ref('')
const saving = ref('')
const rowError = ref<{ id: string; message: string }>()
let request: AbortController

function canManageRecords() {
  return (
    !request.signal.aborted &&
    user.isLogin &&
    user._id === props.account &&
    hasRegisterRole(user.position)
  )
}

watch(
  [() => props.keyword, () => props.scope, () => props.account, retry],
  ([keyword, scope], _, onCleanup) => {
    const current = new AbortController()
    request = current
    onCleanup(() => current.abort())
    cancelEdit()
    reset(
      canManageRecords() ? searchMemberRegistrations(scope, keyword, current.signal) : undefined,
      current.signal
    )
  },
  { immediate: true }
)

function changePage(target: number) {
  cancelEdit()
  void goTo(target)
}

function startEdit(member: MemberRegistration['member']) {
  editing.value = member._id
  duration.value = String(member.duration)
  rowError.value = undefined
}

function cancelEdit() {
  editing.value = ''
  rowError.value = undefined
}

async function changeDuration({ activity, member }: MemberRegistration) {
  if (saving.value || !canManageRecords()) return
  const value = Number(duration.value)
  if (!(value > 0 && value <= 30)) {
    rowError.value = { id: member._id, message: t('activity.search.invalidDuration') }
    return
  }
  const current = request
  saving.value = member._id
  try {
    await api.activity.duration.modify(member._id, activity.id, value, member.mode, {
      silent: true
    })
    if (current.signal.aborted) return
    rows.value = rows.value.map((row) =>
      row.member._id === member._id ? { ...row, member: { ...row.member, duration: value } } : row
    )
    if (editing.value === member._id) cancelEdit()
  } catch (reason) {
    if (!current.signal.aborted)
      rowError.value = { id: member._id, message: resolveErrorMessage(reason) }
  } finally {
    saving.value = ''
  }
}

async function remove({ activity, member }: MemberRegistration) {
  if (saving.value || !canManageRecords()) return
  const current = request
  const id = member._id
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
    if (current.signal.aborted || !canManageRecords()) return
    await api.activity.member.remove(id, activity.id, props.account)
    if (current.signal.aborted) return
    cancelEdit()
    // Removing a record shifts the API offsets of subsequent pages.
    if (hasNext.value) {
      reset(
        searchMemberRegistrations(props.scope, props.keyword, current.signal),
        current.signal,
        page.value
      )
    } else {
      rows.value = rows.value.filter(({ member }) => member._id !== id)
      if (!results.value.length && page.value > 1) await goTo(page.value - 1)
    }
  } catch (reason) {
    if (!current.signal.aborted && reason !== 'cancel' && reason !== 'close') {
      rowError.value = { id, message: resolveErrorMessage(reason) }
    }
  } finally {
    saving.value = ''
  }
}
</script>

<template>
  <section class="yg-card member-search" aria-labelledby="member-results-heading">
    <h2 id="member-results-heading">{{ t('activity.search.members') }}</h2>
    <p v-if="busy && !results.length" role="status">{{ t('activity.search.loading') }}</p>
    <div v-else-if="error" role="alert">
      {{ error }}
      <button type="button" class="yg-btn yg-btn--ghost" @click="retry++">
        {{ t('activity.view.retry') }}
      </button>
    </div>
    <p v-else-if="!results.length">{{ t('activity.search.noMembers') }}</p>
    <div v-else class="search-table">
      <table>
        <thead>
          <tr>
            <th scope="col">{{ t('activity.search.activities') }}</th>
            <th scope="col">{{ t('activity.search.studentId') }}</th>
            <th scope="col">{{ t('activity.member.name') }}</th>
            <th scope="col">{{ t('activity.form.duration') }}</th>
            <th scope="col">{{ t('activity.form.type') }}</th>
            <th scope="col">{{ t('activity.member.dialog.actions.name') }}</th>
          </tr>
        </thead>
        <tbody>
          <tr v-for="{ activity, member, person } in results" :key="member._id">
            <td>
              <RouterLink
                class="activity-title"
                :to="{ name: 'activity-view', params: { id: activity.id } }"
              >
                {{ activity.name }}<span aria-hidden="true">›</span>
              </RouterLink>
            </td>
            <td class="record-number">{{ person.id }}</td>
            <td>{{ person.name }}</td>
            <td>
              <input
                v-if="editing === member._id"
                v-model="duration"
                class="yg-input duration-input"
                type="number"
                min="0"
                max="30"
                step="any"
                :aria-label="t('activity.search.durationLabel')"
                :disabled="busy || Boolean(saving)"
                @keydown.enter.prevent="changeDuration({ activity, member, person })"
              />
              <span v-else class="record-number">
                {{ t('activity.search.hours', { value: member.duration }) }}
              </span>
            </td>
            <td><ZActivityMode :mode="member.mode" /></td>
            <td>
              <div class="search-controls">
                <template v-if="editing === member._id">
                  <button
                    type="button"
                    class="yg-btn yg-btn--primary"
                    :disabled="busy || Boolean(saving)"
                    @click="changeDuration({ activity, member, person })"
                  >
                    {{ t('activity.search.save') }}
                  </button>
                  <button
                    type="button"
                    class="yg-btn yg-btn--ghost"
                    :disabled="busy || Boolean(saving)"
                    @click="cancelEdit"
                  >
                    {{ t('activity.member.dialog.actions.cancel') }}
                  </button>
                </template>
                <button
                  v-else
                  type="button"
                  class="yg-btn yg-btn--ghost"
                  :disabled="busy || Boolean(saving)"
                  @click="startEdit(member)"
                >
                  {{ t('activity.search.editDuration') }}
                </button>
                <button
                  type="button"
                  class="yg-btn yg-btn--ghost remove-button"
                  :disabled="busy || Boolean(saving)"
                  @click="remove({ activity, member, person })"
                >
                  {{ t('activity.member.dialog.actions.remove') }}
                </button>
              </div>
              <span v-if="rowError?.id === member._id" class="search-error" role="alert">
                {{ rowError.message }}
              </span>
            </td>
          </tr>
        </tbody>
      </table>
    </div>
    <p v-if="busy && results.length" role="status">{{ t('activity.search.loading') }}</p>
    <SearchPager
      v-if="!error"
      :page="page"
      :has-next="hasNext"
      :disabled="busy || Boolean(saving)"
      :label="t('activity.search.members')"
      @change="changePage"
    />
  </section>
</template>

<style scoped>
.member-search {
  display: grid;
  grid-template-columns: minmax(0, 1fr);
  gap: 0.8rem;
  padding: 1rem 1.15rem;
}
.member-search h2 {
  margin: 0;
  font-size: 1rem;
  font-weight: 650;
}
.member-search p {
  margin: 0;
  color: var(--yg-text-secondary);
}
.search-controls {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 0.4rem;
}
.search-table {
  overflow-x: auto;
  border: 1px solid var(--yg-border-subtle);
  border-radius: 0.75rem;
}
.search-table table {
  width: 100%;
  min-width: 38rem;
  border-collapse: collapse;
}
.search-table th,
.search-table td {
  text-align: left;
  padding: 0.65rem 0.8rem;
  border-bottom: 1px solid var(--yg-border-subtle);
}
.search-table th {
  background: var(--el-fill-color-light);
  color: var(--yg-text-secondary);
  font-weight: 600;
  white-space: nowrap;
}
.search-table tbody tr:last-child td {
  border-bottom: 0;
}
.search-table tbody tr:hover {
  background: var(--el-fill-color-lighter);
}
.activity-title {
  display: inline-flex;
  gap: 0.5rem;
  align-items: baseline;
  padding: 0.25rem 0.4rem;
  margin-inline-start: -0.4rem;
  border-radius: 0.4rem;
  color: inherit;
  text-decoration: none;
  font-weight: 650;
  overflow-wrap: anywhere;
}
.activity-title:hover,
.activity-title:focus-visible {
  background: var(--el-fill-color);
}
.activity-title span {
  color: var(--yg-text-secondary);
}
.record-number {
  font-variant-numeric: tabular-nums;
  white-space: nowrap;
}
.remove-button:hover,
.search-error {
  color: var(--el-color-danger);
}
.duration-input {
  width: 6rem;
}
</style>
