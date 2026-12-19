<script setup lang="ts">
import ZActivityMember from '@/components/activity/ZActivityMember.vue'
import { useRoute, useRouter } from 'vue-router'
import { useUserStore } from '@/stores/user.ts'
import { computed, ref, watch, type Component } from 'vue'
import { useI18n } from 'vue-i18n'
import { ElPageHeader } from 'element-plus/es/components/page-header/index.mjs'
import { ElSegmented } from 'element-plus/es/components/segmented/index.mjs'
import { ElLoading } from 'element-plus/es/components/loading/index.mjs'
import { ElIcon } from 'element-plus/es/components/icon/index.mjs'
import { ElButton } from 'element-plus/es/components/button/index.mjs'
import { ElTag } from 'element-plus/es/components/tag/index.mjs'
import { ElMessage } from 'element-plus/es/components/message/index.mjs'
import { ElMessageBox } from 'element-plus/es/components/message-box/index.mjs'
import { ElNotification } from 'element-plus/es/components/notification/index.mjs'
import { ElTooltip } from 'element-plus/es/components/tooltip/index.mjs'
import { ElDialog } from 'element-plus/es/components/dialog/index.mjs'
import { ElInput } from 'element-plus/es/components/input/index.mjs'
import { ElSelect } from 'element-plus/es/components/select/index.mjs'
import { ElOption } from 'element-plus/es/components/select/index.mjs'
import { ElAlert } from 'element-plus/es/components/alert/index.mjs'
import { ZActivityList } from '@/components'
import { ArrowLeft, Edit } from '@element-plus/icons-vue'
import type { User } from '@/../types'
import api from '@/api'
import {
  clearUserPrimaryDevice,
  issueTempPassword,
  type TempPasswordIssueResult
} from '@/api/user/device'
import { isTemporaryTokenCancelled, withTemporaryToken } from '@/plugins/short-token'
import { aiErrorOf } from '@/api/ai/errors'
import { useClipboard } from '@vueuse/core'
import dayjs from '@/plugins/dayjs'
import ZUserModification from '@/components/group/ZUserModification.vue'
import { Info, Log, ViewList } from '@icon-park/vue-next'
import ZLogList from '@/components/log/ZLogList.vue'
import ZSceneRunDialog from '@/components/server/ZSceneRunDialog.vue'
import { VOLUNTEER_ACTIVITY_LIMIT, buildVolunteerContextMarkdown } from '@/utils/volunteerAnalysis'

/**
 * 封禁元数据由 `GET /v1/users/{id}` 附带返回;共享的 User 类型还没声明这几个字段,
 * 这里就地扩展,避免为一个页面改动全局类型(改动面越小越好)。
 */
interface UserWithBan extends User {
  ban_reason?: string | null
  ban_permanent?: boolean
  ban_until?: string | null
  primary_xuehai_id?: string | null
}

interface SegmentedTab {
  label: string
  value: string
  icon: Component
  display?: boolean
}

const route = useRoute()
const router = useRouter()
const userStore = useUserStore()
const { t } = useI18n()
const id = ref<string>(route.params.id as string)
const user = ref<User>()

watch(
  () => route.params.id,
  (value) => {
    id.value = value as string
    getUser()
  }
)

async function getUser() {
  const loading = ElLoading.service({ fullscreen: true })
  const result = await api.user.readOne_v3(id.value).catch(() => {
    loading.close()
  })
  if (result) {
    user.value = result
  }
  loading.close()
}

const isSelf = computed(() => !!userStore._id && userStore._id === id.value)
const banSelfBlocked = computed(() => isSelf.value && !user.value?.banned)

// 封禁弹窗:管理员封禁是永久动作且需要写原因,用页面内小弹窗替代 ElMessageBox.confirm,
// 后者只能给一段文字,放不下必填的 1-200 字原因输入。
const banDialogVisible = ref(false)
const banReason = ref('')
const banReasonTouched = ref(false)
const banSubmitting = ref(false)

// 封禁时长:预设天数 + 自定义,默认「永久」= 从前「管理员封禁一律永久」的旧行为。
// 只把天数交给后端,到期时刻由服务端按本地时区算,浏览器时区不影响落库。
type BanDurationChoice = '1' | '3' | '7' | '14' | '30' | 'permanent' | 'custom'
const BAN_DURATION_PRESETS = ['1', '3', '7', '14', '30'] as const
const BAN_DURATION_MAX_DAYS = 36500

const banDuration = ref<BanDurationChoice>('permanent')
const banCustomDays = ref('')

const banDurationOptions = computed(() => [
  ...BAN_DURATION_PRESETS.map((value) => ({
    value,
    label: t('user.ban.durationDays', { n: Number(value) })
  })),
  { value: 'permanent', label: t('user.ban.durationPermanent') },
  { value: 'custom', label: t('user.ban.durationCustom') }
])

const banCustomDaysNumber = computed(() => {
  const raw = banCustomDays.value.trim()
  if (!/^\d+$/.test(raw)) return null
  const days = Number(raw)
  return days >= 1 && days <= BAN_DURATION_MAX_DAYS ? days : null
})

// 自定义天数非法(空/小数/越界)时整张表单不可提交,不让坏值落到后端换 422。
const banDurationValid = computed(
  () => banDuration.value !== 'custom' || banCustomDaysNumber.value !== null
)

const banDurationDays = computed<number | null>(() => {
  if (banDuration.value === 'permanent') return null
  if (banDuration.value === 'custom') return banCustomDaysNumber.value
  return Number(banDuration.value)
})

const banUntilPreview = computed(() => {
  if (!banDurationValid.value) return ''
  if (banDurationDays.value === null) return t('user.ban.permanentHint')
  return t('user.ban.autoUnbanAt', {
    time: dayjs().add(banDurationDays.value, 'day').format('YYYY-MM-DD HH:mm')
  })
})

const banReasonTrimmed = computed(() => banReason.value.trim())
const banReasonValid = computed(() => {
  const length = banReasonTrimmed.value.length
  return length >= 1 && length <= 200
})

const banReasonText = computed(
  () =>
    (user.value as UserWithBan | undefined)?.ban_reason ||
    t('manage.personalPanel.banReasonFallback')
)

// 只有真被封禁才需要这行;到期时间按本地时区展示,永久封禁没有 ban_until。
const banUntilText = computed(() => {
  const banned = user.value as UserWithBan | undefined
  if (!banned?.banned) return ''
  if (banned.ban_permanent) return t('manage.personalPanel.banPermanent')
  if (!banned.ban_until) return ''
  const expiresAt = dayjs(banned.ban_until)
  if (!expiresAt.isValid()) return ''
  return expiresAt.format('YYYY-MM-DD HH:mm')
})

// 封禁标签上的期限:限时封禁显示「至 YYYY-MM-DD HH:mm」,永久就写「永久」,
// 让管理员在页头一眼看出这号会不会自己解封。
const banPeriodText = computed(() => {
  const banned = user.value as UserWithBan | undefined
  if (!banned?.banned) return ''
  if (banned.ban_permanent) return t('user.ban.periodPermanent')
  if (!banned.ban_until) return ''
  const expiresAt = dayjs(banned.ban_until)
  if (!expiresAt.isValid()) return ''
  return t('user.ban.periodUntil', { time: expiresAt.format('YYYY-MM-DD HH:mm') })
})

const banTagText = computed(() => {
  const tag = t('manage.personalPanel.bannedTag')
  return banPeriodText.value ? `${tag} · ${banPeriodText.value}` : tag
})

function openBanDialog() {
  banReason.value = ''
  banReasonTouched.value = false
  banDuration.value = 'permanent'
  banCustomDays.value = ''
  banDialogVisible.value = true
}

async function submitBan() {
  banReasonTouched.value = true
  if (!user.value || banSubmitting.value || !banReasonValid.value || !banDurationValid.value) return
  banSubmitting.value = true
  try {
    const result = await api.user.updateBanned(
      id.value,
      true,
      banReasonTrimmed.value,
      banDurationDays.value
    )
    if (result) {
      banDialogVisible.value = false
      ElNotification({
        title: t('manage.personalPanel.bannedNotification', { name: user.value.name }),
        type: 'success'
      })
      await getUser()
    }
  } finally {
    banSubmitting.value = false
  }
}

async function toggleBanned() {
  if (!user.value) return
  if (banSelfBlocked.value) return
  const isBanned = user.value.banned
  // 解封无需原因,保持原来的确认框;封禁改走弹窗收原因。
  if (!isBanned) {
    openBanDialog()
    return
  }
  try {
    await ElMessageBox.confirm(t('manage.personalPanel.unbanConfirm', { name: user.value.name }), {
      type: 'warning'
    })
  } catch {
    return
  }
  const result = await api.user.updateBanned(id.value, false)
  if (result) {
    ElNotification({
      title: t('manage.personalPanel.unbannedNotification', { name: user.value.name }),
      type: 'success'
    })
    await getUser()
  }
}

async function deleteUser() {
  if (!user.value) return
  if (isSelf.value) return
  try {
    await ElMessageBox.confirm(
      t('manage.personalPanel.deleteConfirm', { name: user.value.name }),
      t('activity.member.userDelete.title'),
      {
        type: 'warning',
        confirmButtonText: t('activity.member.userDelete.confirm'),
        cancelButtonText: t('activity.member.userDelete.cancel'),
        confirmButtonClass: 'el-button--danger'
      }
    )
  } catch {
    return
  }
  let result: boolean
  try {
    result = await withTemporaryToken(
      String(userStore._id),
      t('manage.personalPanel.deleteVerifyReason'),
      (token) => api.user.deleteUser(id.value, token)
    )
  } catch (error) {
    if (isTemporaryTokenCancelled(error)) return
    ElMessage({
      message: describeDeviceError(error, 'manage.personalPanel.deleteFailed'),
      type: 'error',
      grouping: true,
      plain: true
    })
    return
  }
  if (result) {
    ElNotification({
      title: t('manage.personalPanel.deletedNotification', { name: user.value.name }),
      type: 'success'
    })
    // 用户已不存在，留在详情页只会拿到 404：返回来源页（列表会在挂载时重新拉取）
    router.back()
  }
}

const isAdmin = computed(() => userStore.position.includes('admin'))
// 签发临时密码的服务端权限：admin/department 全校、secretary 限同班(同班判定
// 只有服务端拿得到学年班级关系，前端只做入口可见性，403 时原样展示错误)。
const canIssueTempPassword = computed(
  () =>
    userStore.position.includes('admin') ||
    userStore.position.includes('department') ||
    userStore.position.includes('secretary')
)

const tempPasswordDialogVisible = ref(false)
const tempPasswordIssued = ref<TempPasswordIssueResult | null>(null)
const tempPasswordIssuing = ref(false)
const { copy: copyToClipboard, copied: tempPasswordCopied } = useClipboard({
  copiedDuring: 2000
})

const tempPasswordExpiresText = computed(() => {
  const raw = tempPasswordIssued.value?.expires_at
  if (!raw) return ''
  const expiresAt = dayjs(raw)
  return expiresAt.isValid() ? expiresAt.format('YYYY-MM-DD HH:mm') : ''
})

// 主设备绑定：只在已绑定时展示（存量用户为空，不占版面）。
const primaryDevice = computed(() => {
  const value = (user.value as UserWithBan | undefined)?.primary_xuehai_id
  return value ? String(value) : ''
})

// 签发/清绑走 aiRequest：错误体可能是字符串 detail（权限不足），此时
// AiRequestError 的 message 为空、code 就是整句中文，展示时以两者作为回退。
function describeDeviceError(error: unknown, fallbackKey: string): string {
  const aiError = aiErrorOf(error)
  return aiError?.message || aiError?.code || t(fallbackKey)
}

async function issueTempPasswordForUser() {
  if (!user.value || tempPasswordIssuing.value) return
  try {
    await ElMessageBox.confirm(
      t('manage.personalPanel.tempPassword.confirm', { name: user.value.name }),
      t('manage.personalPanel.tempPassword.confirmTitle'),
      {
        type: 'warning',
        confirmButtonText: t('manage.personalPanel.tempPassword.confirmButton'),
        cancelButtonText: t('common.cancel')
      }
    )
  } catch {
    return
  }
  tempPasswordIssuing.value = true
  try {
    tempPasswordIssued.value = await withTemporaryToken(
      String(userStore._id),
      t('manage.personalPanel.tempPassword.verifyReason'),
      (token) => issueTempPassword(id.value, token)
    )
    tempPasswordDialogVisible.value = true
  } catch (error) {
    if (isTemporaryTokenCancelled(error)) return
    ElMessage({
      message: describeDeviceError(error, 'manage.personalPanel.tempPassword.failed'),
      type: 'error',
      grouping: true,
      plain: true
    })
  } finally {
    tempPasswordIssuing.value = false
  }
}

async function copyTempPassword() {
  const code = tempPasswordIssued.value?.code
  if (!code) return
  await copyToClipboard(code).catch(() => {})
}

// 明文只该留在这一次弹窗里：关闭后立即从组件状态中清除，避免它随页面常驻内存。
function forgetTempPassword() {
  tempPasswordIssued.value = null
}

async function clearPrimaryDevice() {
  if (!user.value) return
  try {
    await ElMessageBox.confirm(
      t('manage.personalPanel.clearDevice.confirm', { name: user.value.name }),
      t('manage.personalPanel.clearDevice.title'),
      {
        type: 'warning',
        confirmButtonText: t('manage.personalPanel.clearDevice.confirmButton'),
        cancelButtonText: t('common.cancel'),
        confirmButtonClass: 'el-button--danger'
      }
    )
  } catch {
    return
  }
  try {
    await withTemporaryToken(
      String(userStore._id),
      t('manage.personalPanel.clearDevice.verifyReason'),
      (token) => clearUserPrimaryDevice(id.value, token)
    )
    ElNotification({
      title: t('manage.personalPanel.clearDevice.done', { name: user.value.name }),
      type: 'success'
    })
    await getUser()
  } catch (error) {
    if (isTemporaryTokenCancelled(error)) return
    ElMessage({
      message: describeDeviceError(error, 'manage.personalPanel.clearDevice.failed'),
      type: 'error',
      grouping: true,
      plain: true
    })
  }
}

// ---- 义工智能分析 ----
// volunteer 场景是只读的：结果只展示在弹窗里，没有可写回的对象，因此不监听
// ZSceneRunDialog 的 apply，弹窗会自动隐藏「写回」按钮。
const analysisVisible = ref(false)
const analysisContext = ref('')
const analysisLoading = ref(false)

// 工时与活动都是「锦上添花」的参考：任一失败只降级成占位文案 + 一次轻提示，
// 不能挡住弹窗（身份信息本身已在页面上）。
async function buildVolunteerContext(): Promise<string> {
  const [timeResult, activitiesResult] = await Promise.allSettled([
    api.user.time.read(id.value),
    api.user.activity.read(id.value, 1, VOLUNTEER_ACTIVITY_LIMIT)
  ])

  const time = timeResult.status === 'fulfilled' ? timeResult.value : null
  const activities =
    activitiesResult.status === 'fulfilled' ? (activitiesResult.value?.activities ?? []) : null

  if (timeResult.status === 'rejected' || activitiesResult.status === 'rejected') {
    ElMessage({
      message: t('user.volunteerAnalysis.partialFailed'),
      type: 'warning',
      grouping: true,
      plain: true
    })
  }

  return buildVolunteerContextMarkdown({ user: user.value, time, activities })
}

async function openVolunteerAnalysis() {
  if (analysisLoading.value) return
  analysisLoading.value = true
  try {
    analysisContext.value = await buildVolunteerContext()
    analysisVisible.value = true
  } finally {
    analysisLoading.value = false
  }
}

getUser().then(() => {
  if (
    !(
      userStore.position.includes('admin') ||
      userStore.position.includes('department') ||
      (userStore.position.includes('secretary') && user.value?.group[0] === userStore.class_id)
    )
  ) {
    router.replace('/not-found')
  }
})

const curPage = route.params.action?.toString()

const current = ref(curPage && curPage !== '' ? curPage : 'info')

const tabs = ref<SegmentedTab[]>(
  [
    {
      label: 'Info',
      value: 'info',
      icon: Info
    },
    {
      label: 'Activity',
      value: 'activity',
      icon: ViewList
    },
    {
      label: 'Modify',
      value: 'modify',
      icon: Edit,
      display: userStore.position.includes('admin')
    },
    {
      label: 'Logs',
      value: 'logs',
      icon: Log,
      display: userStore.position.includes('admin')
    }
  ].filter((x) => x.display ?? true)
)

watch(current, () => {
  router.replace('/user/' + id.value + '/' + current.value)
})

watch(
  () => route.params.action,
  () => {
    const curPage = route.params.action?.toString()
    current.value = curPage && curPage !== '' ? curPage : 'info'
  }
)
</script>

<template>
  <div class="px-6 py-4 yg-v2-flow yg-user-page phx phx-user">
    <ElPageHeader v-if="id" :icon="ArrowLeft" @back="router.back()" class="phx-page-head">
      <template #content>
        <p class="phx-head__eyebrow">User · ZVMS</p>
        <div class="phx-head__title-row">
          <h1 class="phx-head__title">{{ user?.name }}</h1>
          <ElTag v-if="user?.banned" type="danger" class="phx-ban-tag">
            {{ banTagText }}
          </ElTag>
        </div>
        <p class="phx-head__lead">{{ t('manage.personalPanel.description') }}</p>
        <span class="phx-head__index" aria-hidden="true">05</span>
      </template>
      <template #extra>
        <ElSegmented v-model="current" :options="tabs" class="phx-seg">
          <template #default="props">
            <div class="phx-tab-inner">
              <ElIcon :size="16" class="phx-tab-icon">
                <Component :is="(props.item as SegmentedTab).icon" />
              </ElIcon>
              <span class="phx-tab-label">
                {{
                  t(('manage.personalPanel.tabs.' + (props.item as SegmentedTab).value) as string)
                }}
              </span>
            </div>
          </template>
        </ElSegmented>
        <div class="phx-actions">
          <span v-if="isAdmin && user" class="phx-action">
            <ElButton text bg :loading="analysisLoading" @click="openVolunteerAnalysis">
              {{ t('user.volunteerAnalysis.action') }}
            </ElButton>
          </span>
          <span v-if="canIssueTempPassword && user" class="phx-action">
            <ElButton text bg :loading="tempPasswordIssuing" @click="issueTempPasswordForUser">
              {{ t('manage.personalPanel.tempPassword.action') }}
            </ElButton>
          </span>
          <span v-if="isAdmin && user" class="phx-action">
            <ElButton type="danger" text bg @click="clearPrimaryDevice">
              {{ t('manage.personalPanel.clearDevice.action') }}
            </ElButton>
          </span>
          <ElTooltip
            v-if="userStore.position.includes('admin') && user"
            :content="t('manage.personalPanel.banSelfForbidden')"
            :disabled="!banSelfBlocked"
            placement="bottom"
          >
            <span class="phx-action">
              <ElButton type="danger" text bg :disabled="banSelfBlocked" @click="toggleBanned">
                {{ user.banned ? t('manage.personalPanel.unban') : t('manage.personalPanel.ban') }}
              </ElButton>
            </span>
          </ElTooltip>
          <ElTooltip
            v-if="userStore.position.includes('admin') && user"
            :content="t('manage.personalPanel.deleteSelfForbidden')"
            :disabled="!isSelf"
            placement="bottom"
          >
            <span class="phx-action">
              <ElButton type="danger" text bg :disabled="isSelf" @click="deleteUser">
                {{ t('manage.groupDetails.userList.columns.remove') }}
              </ElButton>
            </span>
          </ElTooltip>
        </div>
      </template>
    </ElPageHeader>
    <ElAlert
      v-if="user?.banned"
      type="error"
      :closable="false"
      :title="t('manage.personalPanel.banReasonLabel') + '：' + banReasonText"
      class="phx-alert"
    >
      <template #default>
        <span v-if="banUntilText">{{
          t('manage.personalPanel.banUntil', { time: banUntilText })
        }}</span>
      </template>
    </ElAlert>
    <div v-if="user && current === 'info'" class="phx-panel phx-member" style="--phx-i: 1">
      <p v-if="primaryDevice" class="phx-primary-device">
        {{ t('manage.personalPanel.primaryDevice', { id: primaryDevice }) }}
      </p>
      <ZActivityMember :id="id" mode="card" :person="user ?? undefined" />
    </div>
    <div v-else-if="user && current === 'activity'" class="phx-activity-pane">
      <ZActivityList class="phx-activity" :perspective="id" role="mine" :key="id" />
    </div>
    <div v-else-if="user && current === 'modify'" class="phx-panel phx-content" style="--phx-i: 1">
      <ZUserModification :id="id" mode="modify" cid="" />
    </div>
    <div v-else-if="user && current === 'logs'" class="phx-panel phx-content" style="--phx-i: 1">
      <ZLogList :user="id" />
    </div>
    <ElDialog
      v-model="banDialogVisible"
      :title="t('manage.personalPanel.banDialogTitle')"
      width="min(440px, 92vw)"
      align-center
      append-to-body
    >
      <p class="text-sm mb-3">{{ t('user.ban.dialogNotice') }}</p>
      <label class="block text-sm mb-1">{{ t('manage.personalPanel.banReasonLabel') }}</label>
      <ElInput
        v-model="banReason"
        type="textarea"
        :rows="3"
        maxlength="200"
        show-word-limit
        :placeholder="t('manage.personalPanel.banReasonPlaceholder')"
        @blur="banReasonTouched = true"
      />
      <p v-if="banReasonTouched && !banReasonValid" class="text-xs text-red-500 mt-1">
        {{ t('manage.personalPanel.banReasonInvalid') }}
      </p>
      <label class="block text-sm mb-1 mt-3">{{ t('user.ban.durationLabel') }}</label>
      <ElSelect v-model="banDuration" class="w-full">
        <ElOption
          v-for="option in banDurationOptions"
          :key="option.value"
          :label="option.label"
          :value="option.value"
        />
      </ElSelect>
      <div v-if="banDuration === 'custom'" class="mt-2 flex items-center gap-2">
        <ElInput v-model="banCustomDays" inputmode="numeric" class="flex-1" />
        <span class="text-sm">{{ t('user.ban.customUnit') }}</span>
      </div>
      <p
        v-if="banDuration === 'custom' && banCustomDays.trim() && !banDurationValid"
        class="text-xs text-red-500 mt-1"
      >
        {{ t('user.ban.customInvalid') }}
      </p>
      <p v-else-if="banUntilPreview" class="text-xs text-gray-500 mt-1">
        {{ banUntilPreview }}
      </p>
      <template #footer>
        <ElButton @click="banDialogVisible = false">
          {{ t('common.cancel') }}
        </ElButton>
        <ElButton
          type="danger"
          :disabled="!banReasonValid || !banDurationValid"
          :loading="banSubmitting"
          @click="submitBan"
        >
          {{ t('manage.personalPanel.banDialogConfirm') }}
        </ElButton>
      </template>
    </ElDialog>
    <ElDialog
      v-model="tempPasswordDialogVisible"
      :title="t('manage.personalPanel.tempPassword.dialogTitle')"
      width="min(440px, 92vw)"
      align-center
      append-to-body
      :close-on-click-modal="false"
      @closed="forgetTempPassword"
    >
      <p class="text-sm leading-6 mb-3">{{ t('manage.personalPanel.tempPassword.notice') }}</p>
      <div class="flex items-center gap-2">
        <code class="phx-code-block">{{ tempPasswordIssued?.code }}</code>
        <ElButton
          class="flex-none"
          :type="tempPasswordCopied ? 'success' : 'primary'"
          @click="copyTempPassword"
        >
          {{
            tempPasswordCopied
              ? t('manage.personalPanel.tempPassword.copied')
              : t('manage.personalPanel.tempPassword.copy')
          }}
        </ElButton>
      </div>
      <p v-if="tempPasswordExpiresText" class="mt-3 text-sm text-gray-500">
        {{ t('manage.personalPanel.tempPassword.expiresAt', { time: tempPasswordExpiresText }) }}
      </p>
      <template #footer>
        <ElButton type="primary" @click="tempPasswordDialogVisible = false">
          {{ t('manage.personalPanel.tempPassword.acknowledge') }}
        </ElButton>
      </template>
    </ElDialog>
    <ZSceneRunDialog
      v-model="analysisVisible"
      scene="volunteer"
      :title="t('user.volunteerAnalysis.title')"
      :context="analysisContext"
    />
  </div>
</template>
