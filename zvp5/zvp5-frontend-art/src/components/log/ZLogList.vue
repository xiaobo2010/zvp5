<script setup lang="ts">
import type { Log } from '@/../types/log'
import type { LogFilters } from '@/api/logs'
import { computed, reactive, ref, watch } from 'vue'
import { ElButton } from 'element-plus/es/components/button/index.mjs'
import { ElCheckbox } from 'element-plus/es/components/checkbox/index.mjs'
import { ElDatePicker } from 'element-plus/es/components/date-picker/index.mjs'
import { ElEmpty } from 'element-plus/es/components/empty/index.mjs'
import { ElForm, ElFormItem } from 'element-plus/es/components/form/index.mjs'
import { ElInput } from 'element-plus/es/components/input/index.mjs'
import { ElOption, ElSelect } from 'element-plus/es/components/select/index.mjs'
import { useI18n } from 'vue-i18n'
import api from '@/api'
import ZLogCard from '@/components/log/ZLogCard.vue'
import ZPagination from '@/components/utils/ZPagination.vue'

const { t, tm } = useI18n()
const props = withDefaults(defineProps<{ user?: string }>(), { user: '' })

function emptyFilters() {
  return {
    query: '',
    performer: '',
    xuehai_id: '',
    log_id: '',
    user_query: '',
    client_ip: '',
    url: '',
    detail: '',
    user_agent: '',
    types: [] as string[],
    levels: [] as string[],
    identity: 'all' as NonNullable<LogFilters['identity']>,
    order: 'desc' as NonNullable<LogFilters['order']>,
    include_hidden: false,
    time_start: undefined as number | undefined,
    time_end: undefined as number | undefined
  }
}

const draft = reactive(emptyFilters())
const range = ref<[Date, Date]>()
const applied = ref(emptyFilters())
const logs = ref<Log[]>([])
const loading = ref(false)
const failed = ref(false)
const validationError = ref('')
const page = ref(1)
const perpage = ref(10)
const amount = ref(0)

const typeOptions = computed(() => Object.keys(tm('log.events')))
const levelOptions = ['info', 'warning', 'error', 'debug', 'verbose']
const shortcuts = computed(() => [
  {
    text: t('log.filters.today'),
    value: () => {
      const start = new Date()
      start.setHours(0, 0, 0, 0)
      return [start, new Date()]
    }
  },
  ...(
    [
      ['last24Hours', 1],
      ['last7Days', 7],
      ['last30Days', 30]
    ] as const
  ).map(([label, days]) => ({
    text: t(`log.filters.${label}`),
    value: () => [new Date(Date.now() - days * 86400000), new Date()]
  }))
])

function applyFilters() {
  validationError.value = ''
  if (draft.log_id.trim() && !/^[a-f\d]{24}$/i.test(draft.log_id.trim())) {
    validationError.value = t('log.filters.invalidId')
    return
  }
  const start = range.value?.[0]?.getTime()
  const end = range.value?.[1]?.getTime()
  if (
    start !== undefined &&
    end !== undefined &&
    (!Number.isFinite(start) || !Number.isFinite(end) || start > end)
  ) {
    validationError.value = t('log.filters.invalidTime')
    return
  }
  const next = { ...draft, types: [...draft.types], levels: [...draft.levels] }
  for (const key of [
    'query',
    'performer',
    'xuehai_id',
    'log_id',
    'user_query',
    'client_ip',
    'url',
    'detail',
    'user_agent'
  ] as const) {
    next[key] = next[key].trim()
  }
  next.log_id = next.log_id.toLowerCase()
  next.time_start = start === undefined ? undefined : Math.floor(start / 1000)
  next.time_end = end === undefined ? undefined : Math.floor(end / 1000)
  applied.value = next
  page.value = 1
}

function resetFilters() {
  Object.assign(draft, emptyFilters())
  range.value = undefined
  applyFilters()
}

// 分页和筛选都在服务端执行；慢响应不得覆盖后发请求的结果。
let requestSeq = 0
async function refresh() {
  const seq = ++requestSeq
  loading.value = true
  failed.value = false
  try {
    const filters = applied.value
    const result = await api.logs.read(
      page.value,
      perpage.value,
      filters.query,
      props.user || filters.performer,
      filters.xuehai_id,
      filters
    )
    if (seq !== requestSeq) return
    if (!result) throw new Error('Log request failed')
    logs.value = result.data ?? []
    amount.value = result.size ?? 0
  } catch {
    if (seq !== requestSeq) return
    logs.value = []
    amount.value = 0
    failed.value = true
  } finally {
    if (seq === requestSeq) loading.value = false
  }
}

watch([() => props.user, perpage], () => {
  page.value = 1
})
watch([page, perpage, applied, () => props.user], refresh, { immediate: true })
</script>

<template>
  <div>
    <ElForm label-position="top" class="log-filters" @submit.prevent="applyFilters">
      <div class="log-filters__grid">
        <ElFormItem :label="t('log.filters.keyword')">
          <ElInput
            v-model="draft.query"
            clearable
            :placeholder="t('log.filters.keywordPlaceholder')"
          />
        </ElFormItem>
        <ElFormItem :label="t('log.filters.timeRange')">
          <ElDatePicker
            v-model="range"
            type="datetimerange"
            :shortcuts="shortcuts"
            :start-placeholder="t('log.filters.startTime')"
            :end-placeholder="t('log.filters.endTime')"
            format="YYYY-MM-DD HH:mm:ss"
          />
        </ElFormItem>
        <ElFormItem :label="t('log.filters.types')">
          <ElSelect
            v-model="draft.types"
            multiple
            filterable
            allow-create
            default-first-option
            clearable
            collapse-tags
            collapse-tags-tooltip
            :placeholder="t('log.filters.typesPlaceholder')"
          >
            <ElOption
              v-for="type in typeOptions"
              :key="type"
              :value="type"
              :label="`${t('log.events.' + type)} (${type})`"
            />
          </ElSelect>
        </ElFormItem>
        <ElFormItem :label="t('log.filters.levels')">
          <ElSelect v-model="draft.levels" multiple clearable collapse-tags>
            <ElOption
              v-for="level in levelOptions"
              :key="level"
              :value="level"
              :label="t('log.level.' + level)"
            />
          </ElSelect>
        </ElFormItem>
      </div>
      <details class="log-filters__advanced">
        <summary>{{ t('log.filters.more') }}</summary>
        <div class="log-filters__grid">
          <ElFormItem :label="t('log.filters.logId')">
            <ElInput
              v-model="draft.log_id"
              clearable
              :maxlength="24"
              :placeholder="t('log.filters.logIdPlaceholder')"
            />
          </ElFormItem>
          <ElFormItem v-if="!user" :label="t('log.filters.performer')">
            <ElInput
              v-model="draft.performer"
              clearable
              :maxlength="64"
              :placeholder="t('log.filters.performerPlaceholder')"
            />
          </ElFormItem>
          <ElFormItem v-if="!user" :label="t('log.filters.userQuery')">
            <ElInput
              v-model="draft.user_query"
              clearable
              :maxlength="256"
              :placeholder="t('log.filters.userQueryPlaceholder')"
            />
          </ElFormItem>
          <ElFormItem :label="t('log.filters.device')">
            <ElInput v-model="draft.xuehai_id" clearable :maxlength="32" />
          </ElFormItem>
          <ElFormItem :label="t('log.filters.ip')">
            <ElInput v-model="draft.client_ip" clearable :maxlength="64" />
          </ElFormItem>
          <ElFormItem :label="t('log.filters.url')">
            <ElInput
              v-model="draft.url"
              clearable
              :maxlength="256"
              :placeholder="t('log.filters.containsPlaceholder')"
            />
          </ElFormItem>
          <ElFormItem :label="t('log.filters.detail')">
            <ElInput
              v-model="draft.detail"
              clearable
              :maxlength="256"
              :placeholder="t('log.filters.containsPlaceholder')"
            />
          </ElFormItem>
          <ElFormItem :label="t('log.filters.userAgent')">
            <ElInput
              v-model="draft.user_agent"
              clearable
              :maxlength="256"
              :placeholder="t('log.filters.containsPlaceholder')"
            />
          </ElFormItem>
          <ElFormItem v-if="!user" :label="t('log.filters.identity')">
            <ElSelect v-model="draft.identity">
              <ElOption value="all" :label="t('log.filters.allIdentities')" />
              <ElOption value="identified" :label="t('log.filters.identified')" />
              <ElOption value="anonymous" :label="t('log.filters.anonymous')" />
            </ElSelect>
          </ElFormItem>
          <ElFormItem :label="t('log.filters.order')">
            <ElSelect v-model="draft.order">
              <ElOption value="desc" :label="t('log.filters.newest')" />
              <ElOption value="asc" :label="t('log.filters.oldest')" />
            </ElSelect>
          </ElFormItem>
        </div>
      </details>
      <div class="log-filters__actions">
        <ElCheckbox v-model="draft.include_hidden">{{ t('log.filters.includeHidden') }}</ElCheckbox>
        <ElButton native-type="submit" type="primary" :loading="loading">{{
          t('log.filters.apply')
        }}</ElButton>
        <ElButton native-type="button" @click="resetFilters">{{ t('log.filters.reset') }}</ElButton>
        <ElButton native-type="button" :disabled="loading" @click="refresh">{{
          t('log.filters.refresh')
        }}</ElButton>
        <span aria-live="polite">{{ t('log.filters.total', { count: amount }) }}</span>
      </div>
      <p class="log-filters__hint">{{ t('log.filters.hint') }}</p>
      <p v-if="!applied.include_hidden && !applied.types.length" class="log-filters__hint">
        {{ t('log.filters.hiddenHint') }}
      </p>
      <p v-if="validationError" class="log-filters__error" role="alert">{{ validationError }}</p>
    </ElForm>
    <div v-loading="loading" class="log-list" :aria-busy="loading">
      <p v-if="failed" class="log-filters__error" role="alert">{{ t('log.filters.failed') }}</p>
      <ElEmpty v-else-if="!loading && !logs.length" :description="t('log.filters.empty')" />
      <ZLogCard v-for="log in logs" :key="log._id" :log="log" />
    </div>
    <div class="py-2">
      <ZPagination v-model:current-page="page" v-model:page-size="perpage" :total="amount" />
    </div>
  </div>
</template>

<style scoped>
.log-filters__grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  column-gap: var(--yg-space-4);
}
.log-filters__grid :deep(.el-form-item__content) {
  min-width: 0;
}
.log-filters__grid :deep(.el-select),
.log-filters__grid :deep(.el-date-editor) {
  width: 100%;
  min-width: 0;
  box-sizing: border-box;
}
.log-filters__advanced {
  margin-bottom: var(--yg-space-4);
}
.log-filters__advanced summary {
  cursor: pointer;
  margin-bottom: var(--yg-space-3);
}
.log-filters__actions {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: var(--yg-space-2);
}
.log-filters__actions :deep(.el-button + .el-button) {
  margin-left: 0;
}
.log-filters__hint {
  color: var(--yg-text-secondary);
  margin: var(--yg-space-2) 0;
}
.log-filters__error {
  color: var(--yg-text-danger);
}
.log-list {
  position: relative;
}
@media (max-width: 640px) {
  .log-filters__grid {
    grid-template-columns: minmax(0, 1fr);
  }
}
</style>
