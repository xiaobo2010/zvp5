<script lang="ts" setup>
import type { Activity } from '@/../types/v2'
import { reactive, ref, computed } from 'vue'
import dayjs from '@/plugins/dayjs'
import { useI18n } from 'vue-i18n'
import { ElButton } from 'element-plus/es/components/button/index.mjs'
import { ElDatePicker } from 'element-plus/es/components/date-picker/index.mjs'
import { ElForm } from 'element-plus/es/components/form/index.mjs'
import { ElFormItem } from 'element-plus/es/components/form/index.mjs'
import { ElInput } from 'element-plus/es/components/input/index.mjs'
import { ElScrollbar } from 'element-plus/es/components/scrollbar/index.mjs'
import { ElMessage } from 'element-plus/es/components/message/index.mjs'
import { useWindowSize } from '@vueuse/core'
import { ArrowRight } from '@element-plus/icons-vue'
import ZSelectActivityMode from '@/components/form/ZSelectActivityMode.vue'
import { ZMarkdownEditor } from '@/components/markdown'
import api from '@/api'
import { validateActivity } from './validation'
import { useRouter } from 'vue-router'
import { useUserStore } from '@/stores/user'
import { resolveErrorMessage } from '@/utils/errorMessage'

const { t } = useI18n()
const { height } = useWindowSize()
const router = useRouter()
const load = ref(false)
const userStore = useUserStore()

const activity = reactive<Activity>({
  _id: '',
  type: '' as unknown as Activity['type'],
  name: '',
  description: '',
  date: '',
  createdAt: dayjs().format('YYYY-MM-DD HH:mm:ss'),
  updatedAt: dayjs().format('YYYY-MM-DD HH:mm:ss'),
  creator: userStore._id,
  status: 'pending',
  place: '',
  appointee: userStore._id,
  approver: 'authority',
  origin: 'other'
})

const createdId = ref<string | void>('')

const token = localStorage.getItem('token')
// 表单区可视高度：视口高度减去外壳（顶栏 + 内容区内边距）与卡片操作区，
// 让表单在卡片内滚动、操作按钮始终可见。
const CHROME_HEIGHT = 56 + 48 + 88
const scrollableCardHeight = computed(() => Math.max(240, height.value - CHROME_HEIGHT))

const validated = computed(() => validateActivity(activity, 'info'))

async function create() {
  if (load.value || !validated.value) return
  load.value = true
  try {
    const result = await api.activity.insert(activity)
    if (typeof result !== 'string' || !result) {
      ElMessage.error(
        (typeof result === 'object' && result?.message) || t('activity.form.saveFailed')
      )
      return
    }
    await router.replace({ name: 'activity-view', params: { id: result } })
  } catch (error) {
    ElMessage.error(resolveErrorMessage(error, 'activity.form.saveFailed'))
  } finally {
    load.value = false
  }
}
</script>

<template>
  <div class="yg-activity-create">
    <section class="yg-card yg-activity-create__card">
      <ElForm label-position="top" :model="activity" class="w-full" @submit.prevent="create">
        <ElScrollbar :height="scrollableCardHeight + 'px'">
          <div class="yg-activity-create__body">
            <ElFormItem
              prop="name"
              :label="t('activity.form.name')"
              required
              :rules="[{ required: true, message: t('validation.create.name.required') }]"
            >
              <ElInput v-model="activity.name" />
            </ElFormItem>
            <ElFormItem :label="t('activity.form.description')">
              <ZMarkdownEditor
                v-model="activity.description"
                :maxlength="1000"
                :placeholder="t('activity.form.descriptionPlaceholder')"
              />
            </ElFormItem>
            <ElFormItem :label="t('activity.form.type')" required prop="type">
              <ZSelectActivityMode v-model="activity.type" show-hybrid class="w-full" />
            </ElFormItem>
            <ElFormItem
              :label="t('activity.form.date')"
              required
              prop="date"
              :rules="[{ required: true, message: t('validation.create.date.required') }]"
            >
              <ElDatePicker class="full" style="width: 100%" v-model="activity.date" />
            </ElFormItem>
          </div>
        </ElScrollbar>
        <div class="yg-activity-create__actions">
          <ElButton
            :disabled="!validated"
            type="primary"
            :icon="ArrowRight"
            :loading="load"
            native-type="submit"
          >
            {{ t('nav.register') }}
          </ElButton>
        </div>
      </ElForm>
    </section>
  </div>
</template>

<style scoped>
/* 创建向导：卡片内表单滚动，操作区常驻卡片底部 */
.yg-activity-create {
  padding: var(--yg-space-6) 0;
}

.yg-activity-create__card {
  width: 100%;
}

.yg-activity-create__body {
  padding: var(--yg-space-4) var(--yg-space-5) 0;
}

.yg-activity-create__actions {
  display: flex;
  flex-direction: column;
  gap: var(--yg-space-2);
  padding: var(--yg-space-3) var(--yg-space-5) var(--yg-space-4);
  border-top: calc(var(--yg-space-1) / 4) solid var(--yg-border-subtle);
}

.yg-activity-create__body :deep(.el-form-item) {
  margin-bottom: var(--yg-space-5);
}

.yg-activity-create__body :deep(.el-form-item:last-child) {
  margin-bottom: 0;
}
</style>
