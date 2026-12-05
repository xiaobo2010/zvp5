<script setup lang="ts">
import { useRouter } from 'vue-router'
import { ElTable } from 'element-plus/es/components/table/index.mjs'
import { ElTableColumn } from 'element-plus/es/components/table/index.mjs'
import { ElCard } from 'element-plus/es/components/card/index.mjs'
import { ElInput } from 'element-plus/es/components/input/index.mjs'
import { ElButton } from 'element-plus/es/components/button/index.mjs'
import { ElSwitch } from 'element-plus/es/components/switch/index.mjs'
import { ElFormItem } from 'element-plus/es/components/form/index.mjs'
import { ElEmpty } from 'element-plus/es/components/empty/index.mjs'
import { ElResult } from 'element-plus/es/components/result/index.mjs'
import { nextTick, ref, toRefs, watch, type Ref } from 'vue'
import type { TableInstance } from 'element-plus'
import api from '@/api'
import { useI18n } from 'vue-i18n'
import { useUserStore } from '@/stores/user'
import { useGroupsStore } from '@/stores/groups'
import type { Group, ActivityTimeRecord } from '@/../types'
import { useWindowSize } from '@vueuse/core'
import { Search } from '@element-plus/icons-vue'
import { resolveErrorMessage } from '@/utils/errorMessage'

const router = useRouter()
const { width, height } = useWindowSize()
const { t } = useI18n()
const userStore = useUserStore()

const props = withDefaults(
  defineProps<{
    id: string
  }>(),
  {
    id: ''
  }
)
const group = ref<Group>()
const time = ref<ActivityTimeRecord[]>([])
const page = ref(1)
const perpage = ref(10)
const loading = ref(false)
const error = ref('')
const search = ref('')
const total = ref(0)
const diff = ref(false)
const sort = ref('_id')
const asc = ref(true)

const { id } = toRefs(props)

const standards = { 'on-campus': 25, 'off-campus': 15, 'social-practice': 18 } as const

type TimeMode = keyof typeof standards

function shortage(mode: TimeMode, value: number) {
  return (standards[mode] - value).toFixed(1)
}

/** 模板 ref 需以 Ref 形式传入，不能直接传实例类型 */
const tableRef: Ref<TableInstance | undefined> = ref<TableInstance>()

/** 分页行 + 卡片下边距 + 页面底部留白 */
const BOTTOM_ROOM = 96

/**
 * 表格高度 = 视口高度 − 表格实际顶部 − 底部预留，
 * 以表头真实位置为基准，不受上方工具栏行数影响，尽量少留白。
 */
function computeTableHeight() {
  const el = (tableRef.value as { $el?: HTMLElement } | undefined)?.$el
  const top = el?.getBoundingClientRect?.().top ?? 0
  if (top > 0 && top < height.value * 0.8) {
    return Math.max(280, Math.round(height.value - top - BOTTOM_ROOM))
  }
  const reserved = width.value < 768 ? 340 : 320
  return Math.max(280, height.value - reserved)
}

const tableHeight = ref(computeTableHeight())

watch([width, height], () => {
  tableHeight.value = computeTableHeight()
})

nextTick(() => {
  tableHeight.value = computeTableHeight()
})

async function loadGroup() {
  if (!id.value) {
    group.value = undefined
    return
  }
  try {
    group.value = await useGroupsStore().fetchGroup(id.value)
  } catch {
    group.value = undefined
  }
}

watch(id, loadGroup, { immediate: true })

const refresh = async () => {
  error.value = ''
  loading.value = true
  try {
    const res =
      id.value === ''
        ? await api.time.reads(search.value, page.value, perpage.value, sort.value, asc.value)
        : await api.group.reads.time(
            id.value,
            page.value,
            perpage.value,
            search.value,
            false,
            diff.value,
            sort.value,
            asc.value
          )
    if (res) {
      time.value = []
      time.value.push(...res.time)
      total.value = res.size
    } else {
      time.value = []
      total.value = 0
    }
  } catch (err) {
    time.value = []
    total.value = 0
    // 全局拦截器已经弹过一次：这里只把可展示文案落到行内占位，不再组件侧重复弹窗
    error.value = resolveErrorMessage(err, 'manage.groupDetails.timeList.loadFailed')
  } finally {
    loading.value = false
  }
}

watch([id, page, diff], refresh, { immediate: true })

watch(perpage, () => {
  if (page.value !== 1) {
    page.value = 1
  } else {
    refresh()
  }
})

function handleSearch() {
  if (page.value !== 1) {
    page.value = 1
  } else {
    refresh()
  }
}

async function onSortChange(data: {
  column: unknown
  prop: string | null
  order: 'ascending' | 'descending' | null
}) {
  if (data.order && data.prop) {
    sort.value = data.prop
    asc.value = data.order === 'ascending'
  } else {
    sort.value = '_id'
    asc.value = false
  }
  refresh()
}
</script>

<template>
  <div
    v-if="
      userStore.position.includes('admin') ||
      userStore.position.includes('department') ||
      userStore.groups.includes(id)
    "
  >
    <ElCard shadow="never" class="time-list-card">
      <div style="text-align: right" class="my-2">
        <ElFormItem :label="t('manage.groupDetails.timeList.diff')" style="text-align: right">
          <ElSwitch
            v-model="diff"
            :aria-label="t('manage.groupDetails.timeList.onlyMismatchAria')"
          />
        </ElFormItem>
      </div>
      <ElResult v-if="error && !loading" icon="error" :title="error">
        <template #extra>
          <ElButton type="primary" text bg @click="refresh">
            {{ t('common.retry') }}
          </ElButton>
        </template>
      </ElResult>
      <ElTable
        v-else
        v-loading="loading"
        ref="tableRef"
        :data="time"
        stripe
        :max-height="tableHeight"
        @sort-change="onSortChange"
      >
        <ElTableColumn prop="name" :label="t('manage.groupDetails.userList.columns.name')" />
        <ElTableColumn prop="id" sortable :label="t('manage.groupDetails.userList.columns.id')" />
        <ElTableColumn prop="on-campus" :label="t('activity.mode.on-campus.short')" v-if="diff">
          <template #default="{ row }">
            <span class="cell-ok" v-if="row['on-campus'] >= standards['on-campus']">{{
              t('manage.groupDetails.timeList.filled')
            }}</span>
            <span class="cell-low" v-else>
              {{
                t('manage.groupDetails.timeList.diffed', {
                  time: shortage('on-campus', row['on-campus'])
                })
              }}</span
            >
          </template>
        </ElTableColumn>
        <ElTableColumn prop="on-campus" sortable :label="t('activity.mode.on-campus.short')" v-else>
          <template #default="{ row }">
            <span class="cell-ok" v-if="row['on-campus'] >= 25">{{
              row['on-campus'].toFixed(1)
            }}</span>
            <span class="cell-low" v-else>
              {{ row['on-campus'].toFixed(1) }}
            </span>
          </template>
        </ElTableColumn>
        <ElTableColumn prop="off-campus" :label="t('activity.mode.off-campus.short')" v-if="diff">
          <template #default="{ row }">
            <span class="cell-ok" v-if="row['off-campus'] >= standards['off-campus']">{{
              t('manage.groupDetails.timeList.filled')
            }}</span>
            <span class="cell-low" v-else>
              {{
                t('manage.groupDetails.timeList.diffed', {
                  time: shortage('off-campus', row['off-campus'])
                })
              }}</span
            >
          </template>
        </ElTableColumn>
        <ElTableColumn
          prop="off-campus"
          sortable
          :label="t('activity.mode.off-campus.short')"
          v-else
        >
          <template #default="{ row }">
            <span class="cell-ok" v-if="row['off-campus'] >= 15">{{
              row['off-campus'].toFixed(1)
            }}</span>
            <span class="cell-low" v-else>{{ row['off-campus'].toFixed(1) }}</span>
          </template>
        </ElTableColumn>
        <ElTableColumn
          prop="social-practice"
          :label="t('activity.mode.social-practice.short')"
          v-if="diff"
        >
          <template #default="{ row }">
            <span class="cell-ok" v-if="row['social-practice'] >= standards['social-practice']">{{
              t('manage.groupDetails.timeList.filled')
            }}</span>
            <span class="cell-low" v-else>
              {{
                t('manage.groupDetails.timeList.diffed', {
                  time: shortage('social-practice', row['social-practice'])
                })
              }}</span
            >
          </template>
        </ElTableColumn>
        <ElTableColumn
          prop="social-practice"
          :label="t('activity.mode.social-practice.short')"
          sortable
          v-else
        >
          <template #default="{ row }">
            <span class="cell-ok" v-if="row['social-practice'] >= 18">{{
              row['social-practice'].toFixed(1)
            }}</span>
            <span class="cell-low" v-else>{{ row['social-practice'].toFixed(1) }}</span>
          </template>
        </ElTableColumn>
        <ElTableColumn fixed="right">
          <template #header>
            <ElInput
              v-model="search"
              size="small"
              :placeholder="t('manage.groupList.columns.search')"
              :prefix-icon="Search"
              @blur="handleSearch"
              @keyup.enter="handleSearch"
            />
          </template>
          <template #default="{ row }">
            <ElButton text bg size="small" @click="router.push(`/user/${row._id}`)">
              {{ t('manage.groupList.columns.details') }}
            </ElButton>
          </template>
        </ElTableColumn>
        <template #empty>
          <ElEmpty description="暂无数据" :image-size="100" />
        </template>
      </ElTable>
      <ZPagination
        class="time-list-pagination py-1 pt-4"
        v-model:current-page="page"
        v-model:page-size="perpage"
        :total="total"
      />
    </ElCard>
  </div>
</template>

<style scoped>
.time-list-card :deep(.cell-ok) {
  color: var(--el-color-success);
  font-variant-numeric: tabular-nums;
}

.time-list-card :deep(.cell-low) {
  color: var(--el-color-error);
  font-variant-numeric: tabular-nums;
}

.time-list-pagination {
  flex-wrap: wrap;
  row-gap: 8px;
}
</style>
