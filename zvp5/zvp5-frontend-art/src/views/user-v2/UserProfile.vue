<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { useRouter } from 'vue-router'
import { useI18n } from 'vue-i18n'
import { useDark } from '@vueuse/core'
import { ElButton } from 'element-plus/es/components/button/index.mjs'
import { ElIcon } from 'element-plus/es/components/icon/index.mjs'
import { ElMessage } from 'element-plus/es/components/message/index.mjs'
import { ElMessageBox } from 'element-plus/es/components/message-box/index.mjs'
import { ElSegmented } from 'element-plus/es/components/segmented/index.mjs'
import { ElSwitch } from 'element-plus/es/components/switch/index.mjs'
import { Bell, Refresh, SwitchButton, Warning } from '@element-plus/icons-vue'
import { useUserStore } from '@/stores/user'
import { useGroupsStore } from '@/stores/groups'
import { useHeaderStore } from '@/stores/header'
import { modifyPasswordDialogs } from '@/views/user/modifyPasswordDialogs'
import { listActive, type NotificationRecord } from '@/api/notifications'
import { clearMyPrimaryDevice, readMyDevice, type MyDeviceStatus } from '@/api/user/device'
import { isTemporaryTokenCancelled, withTemporaryToken } from '@/plugins/short-token'
import {
  primaryDeviceBanReason,
  primaryDeviceCardState,
  primaryDeviceErrorMessage
} from '@/components/notification/primaryDeviceLogic'
import ZMarkdown from '@/components/markdown/ZMarkdown.vue'
import ZUserAvatar from '@/components/user/ZUserAvatar.vue'
import { formatDateTime } from '@/utils/dateTime'
import { normalizeRenderMode, readRenderMode, setRenderMode } from '@/utils/renderMode'
import {
  emptyNotificationState,
  isNotificationUnread,
  loadNotificationState,
  markNotificationRead,
  saveNotificationState,
  type NotificationState
} from '@/utils/notificationState'

const user = useUserStore()
const groupsStore = useGroupsStore()
const header = useHeaderStore()
const router = useRouter()
const { t, locale } = useI18n()
const dark = useDark()
const themePickerUrl = '?choose-theme'

/* 渲染模式：精细 = 原版；流畅 = 关边框流光/六边形/卡片线条。
   偏好存在 localStorage，切换后立即生效（写 <html data-render-mode>）。 */
const renderMode = ref<string>(readRenderMode())
const renderModeOptions = computed(() => [
  { label: t('profile.actions.renderSmooth'), value: 'smooth' },
  { label: t('profile.actions.renderFine'), value: 'fine' }
])

function changeRenderMode() {
  renderMode.value = setRenderMode(normalizeRenderMode(renderMode.value))
}

header.setHeader(t('nav.profile'))

const className = ref('')
const classState = ref<'idle' | 'loading' | 'ready' | 'failed'>('idle')

if (!user.isLogin) {
  router.replace('/user/login')
}

/* ---------- 个人信息 ---------- */
const displayName = computed(() => user.name.trim() || t('profile.nameMissing'))

const studentNumber = computed(() => (user.id ? String(user.id) : '—'))

const statusLabel = computed(() =>
  user.banned ? t('profile.status.banned') : t('profile.status.normal')
)

const statusTagClass = computed(() => (user.banned ? 'yg-tag--danger' : 'yg-tag--gray'))

const visibleRoles = computed(() => {
  const roles = user.position.filter((role) => role !== 'student')
  return roles.length > 0 ? roles : (['student'] as typeof user.position)
})

function roleLabel(role: string): string {
  const key = `manage.personalPanel.roles.${role}`
  const label = t(key)
  return label === key ? role : label
}

async function changePassword() {
  await modifyPasswordDialogs(String(user._id), locale.value, user.resetPassword)
}

async function logout() {
  try {
    await ElMessageBox.confirm(t('profile.logoutConfirm'), t('profile.logoutConfirmTitle'), {
      confirmButtonText: t('profile.logoutConfirmOk'),
      cancelButtonText: t('profile.logoutConfirmCancel'),
      type: 'warning',
      // 退出登录属高危确认，主按钮走红色语义色（深浅色一致）
      confirmButtonClass: 'el-button--danger',
      closeOnClickModal: false
    })
  } catch {
    return
  }
  await user.removeUser()
  await router.replace('/user/login')
}

/* ---------- 站内通知 ---------- */
const notices = ref<NotificationRecord[]>([])
const noticesLoading = ref(false)
const noticesFailed = ref(false)
const openNoticeId = ref('')
/** 已阅状态存在本地（按账号隔离），与全局提醒弹窗共用同一份读写口径。 */
const noticeState = ref<NotificationState>(emptyNotificationState())

const accountKey = computed(() => String(user._id || user.id || ''))

const unreadCount = computed(
  () => notices.value.filter((notice) => isNotificationUnread(notice, noticeState.value)).length
)

async function loadNotices() {
  noticesLoading.value = true
  noticesFailed.value = false
  try {
    const data = await listActive()
    notices.value = data.notifications
    noticeState.value = loadNotificationState(accountKey.value)
  } catch {
    noticesFailed.value = true
  } finally {
    noticesLoading.value = false
  }
}

function isNoticeUnread(notice: NotificationRecord): boolean {
  return isNotificationUnread(notice, noticeState.value)
}

function noticeReadLabel(notice: NotificationRecord): string {
  return isNoticeUnread(notice) ? t('profile.notices.unread') : t('profile.notices.read')
}

function toggleNotice(id: string) {
  if (openNoticeId.value === id) {
    openNoticeId.value = ''
    return
  }
  openNoticeId.value = id
  markNoticeRead(id)
}

/**
 * 展开即视为已读：写本地 read 标记后，全局提醒弹窗下次检查不会再重复弹出。
 * 读-改-写本地状态，避免覆盖其它组件（提醒弹窗）写入的标记。
 */
function markNoticeRead(id: string) {
  const notice = notices.value.find((item) => item.id === id)
  const key = accountKey.value
  if (!notice || !key) {
    return
  }
  const current = loadNotificationState(key)
  if (!isNotificationUnread(notice, current)) {
    return
  }
  const next = markNotificationRead(current, notice)
  noticeState.value = next
  saveNotificationState(key, next)
}

/* ---------- 主设备 ---------- */
const deviceStatus = ref<MyDeviceStatus | null>(null)
const deviceLoading = ref(false)
const deviceFailed = ref(false)
const deviceSaving = ref(false)

const deviceState = computed(() =>
  deviceStatus.value ? primaryDeviceCardState(deviceStatus.value) : null
)

const deviceBanReason = computed(() =>
  deviceStatus.value?.device_banned
    ? primaryDeviceBanReason(deviceStatus.value, t('device.profile.bannedReasonFallback'))
    : ''
)

const deviceBanUntil = computed(() => {
  const until = deviceStatus.value?.device_ban_until
  return until
    ? t('device.profile.bannedUntil', { time: formatDateTime(until) })
    : t('device.profile.bannedPermanent')
})

async function loadDevice() {
  deviceLoading.value = true
  deviceFailed.value = false
  try {
    deviceStatus.value = await readMyDevice()
  } catch {
    deviceStatus.value = null
    deviceFailed.value = true
  } finally {
    deviceLoading.value = false
  }
}

async function unbindPrimaryDevice() {
  try {
    await ElMessageBox.confirm(t('device.profile.unbindWarning'), t('device.profile.unbindTitle'), {
      confirmButtonText: t('device.profile.unbindConfirm'),
      cancelButtonText: t('device.profile.unbindCancel'),
      type: 'warning',
      confirmButtonClass: 'el-button--danger',
      closeOnClickModal: false
    })
  } catch {
    return
  }
  deviceSaving.value = true
  try {
    await withTemporaryToken(String(user._id), t('device.profile.verifyUnbindReason'), (token) =>
      clearMyPrimaryDevice(token)
    )
    ElMessage.success(t('device.profile.unbindSuccess'))
    await loadDevice()
  } catch (error) {
    if (isTemporaryTokenCancelled(error)) {
      return
    }
    ElMessage.error(primaryDeviceErrorMessage(error, t('device.profile.unbindFailed')))
  } finally {
    deviceSaving.value = false
  }
}

/* ---------- 深浅色切换 ---------- */
const reduceMotion = () => window.matchMedia?.('(prefers-reduced-motion: reduce)').matches ?? false

function toggleDarkMode() {
  const next = !dark.value
  const doc = document as Document & {
    startViewTransition?: (callback: () => void) => unknown
  }
  // 整屏快照交叉淡化，避免逐个组件生硬切换
  if (typeof doc.startViewTransition === 'function' && !reduceMotion()) {
    doc.startViewTransition(() => {
      dark.value = next
    })
  } else {
    dark.value = next
  }
}

onMounted(async () => {
  void loadNotices()
  void loadDevice()
  if (!user.class_id) {
    classState.value = 'idle'
    return
  }
  classState.value = 'loading'
  const group = await groupsStore.fetchGroup(user.class_id)
  if (group) {
    className.value = group.name ?? ''
    classState.value = 'ready'
  } else {
    className.value = ''
    classState.value = 'failed'
  }
})
</script>

<template>
  <div class="profile-page yg-v2-flow">
    <header class="phx-head">
      <div class="phx-head__copy">
        <p class="phx-head__eyebrow">Profile · No. {{ studentNumber }}</p>
        <h1 class="phx-head__title">{{ t('profile.pageTitle') }}</h1>
        <p class="phx-head__lead">{{ t('profile.pageSubtitle') }}</p>
      </div>
      <span class="phx-head__index" aria-hidden="true">03</span>
    </header>

    <section class="phx-panel profile-identity-card" style="--phx-i: 1">
      <div class="yg-card__header">
        <span class="phx-code" aria-hidden="true">ID</span>
        <h2 class="yg-card__title">{{ t('profile.infoTitle') }}</h2>
      </div>

      <div class="yg-card__body">
        <div class="profile-hero">
          <ZUserAvatar size="lg" :name="user.name" :code="user.id" />
          <div class="profile-identity">
            <p class="profile-name">{{ displayName }}</p>
            <div class="profile-roles">
              <span v-for="role in visibleRoles" :key="role" class="yg-tag yg-tag--sky">
                {{ roleLabel(role) }}
              </span>
            </div>
          </div>
        </div>

        <dl class="yg-descriptions profile-details">
          <div class="yg-descriptions__item">
            <dt class="yg-descriptions__label">{{ t('profile.labels.number') }}</dt>
            <dd class="yg-descriptions__value yg-text-num">{{ studentNumber }}</dd>
          </div>
          <div class="yg-descriptions__item">
            <dt class="yg-descriptions__label">{{ t('profile.labels.class') }}</dt>
            <dd class="yg-descriptions__value" :aria-busy="classState === 'loading'">
              <span
                v-if="classState === 'loading'"
                class="yg-skeleton yg-skeleton__text"
                aria-hidden="true"
              ></span>
              <span v-else-if="classState === 'failed'" class="profile-class-error">
                <span class="yg-tag yg-tag--warning">{{ t('profile.classFailed') }}</span>
                <span class="yg-text-sm yg-text-tertiary">{{ user.class_id }}</span>
              </span>
              <span v-else-if="className || user.class_id">{{ className || user.class_id }}</span>
              <span v-else class="yg-text-tertiary">{{ t('profile.noClass') }}</span>
            </dd>
          </div>
          <div class="yg-descriptions__item">
            <dt class="yg-descriptions__label">{{ t('profile.labels.status') }}</dt>
            <dd class="yg-descriptions__value">
              <span class="yg-tag" :class="statusTagClass">{{ statusLabel }}</span>
            </dd>
          </div>
        </dl>
      </div>
    </section>

    <section class="phx-panel profile-device-card" style="--phx-i: 2">
      <div class="yg-card__header">
        <span class="phx-code" aria-hidden="true">DEV</span>
        <h2 class="yg-card__title">{{ t('device.profile.title') }}</h2>
        <div class="yg-card__extra">
          <ElButton
            :icon="Refresh"
            class="profile-device-refresh"
            :loading="deviceLoading"
            @click="loadDevice"
          >
            {{ t('device.profile.refresh') }}
          </ElButton>
        </div>
      </div>

      <div class="yg-card__body">
        <div
          v-if="deviceLoading && !deviceStatus"
          class="yg-skeleton profile-device-skeleton"
          role="status"
          :aria-label="t('device.profile.loading')"
        >
          <span class="yg-skeleton__text" aria-hidden="true"></span>
          <span class="yg-skeleton__text" aria-hidden="true"></span>
        </div>

        <div v-else-if="deviceFailed" class="yg-empty profile-device-empty is-warning">
          <div class="yg-empty__icon" aria-hidden="true">
            <ElIcon class="profile-device-empty-icon"><Warning /></ElIcon>
          </div>
          <p class="yg-empty__title">{{ t('device.profile.failed') }}</p>
          <p class="yg-empty__desc">{{ t('device.profile.failedDesc') }}</p>
          <div class="yg-empty__actions">
            <ElButton :loading="deviceLoading" @click="loadDevice">
              {{ t('device.profile.retry') }}
            </ElButton>
          </div>
        </div>

        <template v-else-if="deviceStatus && deviceState">
          <div v-if="deviceStatus.device_banned" class="profile-device-ban" role="alert">
            <ElIcon class="profile-device-ban-icon" aria-hidden="true"><Warning /></ElIcon>
            <div class="profile-device-ban-body">
              <p class="profile-device-ban-title">{{ t('device.profile.bannedTitle') }}</p>
              <p class="profile-device-ban-text">
                {{ t('device.profile.bannedReason', { reason: deviceBanReason }) }}
              </p>
              <p class="profile-device-ban-text">{{ deviceBanUntil }}</p>
            </div>
          </div>

          <dl class="yg-descriptions profile-device-details">
            <div class="yg-descriptions__item">
              <dt class="yg-descriptions__label">{{ t('device.profile.currentLabel') }}</dt>
              <dd class="yg-descriptions__value">
                <span v-if="deviceState.isXuehaiDevice" class="yg-text-num">
                  {{ deviceStatus.xuehai_id }}
                </span>
                <span v-else class="yg-text-tertiary">{{ t('device.profile.noDevice') }}</span>
              </dd>
            </div>
            <div class="yg-descriptions__item">
              <dt class="yg-descriptions__label">{{ t('device.profile.primaryLabel') }}</dt>
              <dd class="yg-descriptions__value">
                <template v-if="deviceState.bound">
                  <span class="yg-text-num">{{ deviceStatus.primary_xuehai_id }}</span>
                  <span
                    class="yg-tag"
                    :class="deviceState.isPrimaryDevice ? 'yg-tag--success' : 'yg-tag--gray'"
                  >
                    {{
                      deviceState.isPrimaryDevice
                        ? t('device.profile.isPrimary')
                        : t('device.profile.otherDevice')
                    }}
                  </span>
                </template>
                <span v-else class="yg-text-tertiary">{{ t('device.profile.none') }}</span>
              </dd>
            </div>
          </dl>

          <p v-if="!deviceState.bound" class="profile-device-hint">
            {{
              deviceState.isXuehaiDevice
                ? t('device.profile.unboundHint')
                : t('device.profile.bindNonDeviceHint')
            }}
          </p>
          <p v-else-if="deviceState.readOnlyReason !== 'none'" class="profile-device-hint">
            {{
              deviceState.readOnlyReason === 'notXuehai'
                ? t('device.profile.notDeviceHint')
                : t('device.profile.notPrimaryHint')
            }}
          </p>

          <div
            v-if="deviceState.bound"
            class="profile-device-actions"
          >
            <ElButton
              text
              type="danger"
              :disabled="!deviceState.canUnbind"
              :loading="deviceSaving"
              @click="unbindPrimaryDevice"
            >
              {{ t('device.profile.unbind') }}
            </ElButton>
          </div>
        </template>
      </div>
    </section>

    <section class="phx-panel profile-notices-card" style="--phx-i: 3">
      <div class="yg-card__header">
        <div class="profile-notices-heading">
          <span class="phx-code" aria-hidden="true">MSG</span>
          <h2 class="yg-card__title">{{ t('profile.notices.title') }}</h2>
          <span v-if="unreadCount > 0" class="yg-tag yg-tag--sky">
            {{ t('profile.notices.unreadCount', { count: unreadCount }) }}
          </span>
        </div>
        <div class="yg-card__extra">
          <ElButton
            :icon="Refresh"
            class="profile-notices-refresh"
            :loading="noticesLoading"
            @click="loadNotices"
          >
            {{ t('profile.notices.refresh') }}
          </ElButton>
        </div>
      </div>

      <div class="yg-card__body">
        <div
          v-if="noticesLoading && notices.length === 0"
          class="yg-skeleton profile-notice-skeleton"
          role="status"
          :aria-label="t('profile.notices.loading')"
        >
          <span class="yg-skeleton__text" aria-hidden="true"></span>
          <span class="yg-skeleton__text" aria-hidden="true"></span>
          <span class="yg-skeleton__text" aria-hidden="true"></span>
        </div>

        <div v-else-if="noticesFailed" class="yg-empty profile-notice-empty is-warning">
          <div class="yg-empty__icon" aria-hidden="true">
            <ElIcon class="profile-notice-empty-icon"><Warning /></ElIcon>
          </div>
          <p class="yg-empty__title">{{ t('profile.notices.failed') }}</p>
          <p class="yg-empty__desc">{{ t('profile.notices.failedDesc') }}</p>
          <div class="yg-empty__actions">
            <ElButton :loading="noticesLoading" @click="loadNotices">
              {{ t('profile.notices.retry') }}
            </ElButton>
          </div>
        </div>

        <div v-else-if="notices.length === 0" class="yg-empty profile-notice-empty">
          <div class="yg-empty__icon" aria-hidden="true">
            <ElIcon class="profile-notice-empty-icon"><Bell /></ElIcon>
          </div>
          <p class="yg-empty__title">{{ t('profile.notices.empty') }}</p>
          <p class="yg-empty__desc">{{ t('profile.notices.emptyDesc') }}</p>
        </div>

        <ul v-else class="profile-notice-list">
          <li
            v-for="(notice, index) in notices"
            :key="notice.id"
            class="profile-notice"
            :style="{ '--phx-n': Math.min(index, 8) }"
          >
            <button
              type="button"
              class="profile-notice-head"
              :class="{ 'is-read': !isNoticeUnread(notice) }"
              :aria-expanded="openNoticeId === notice.id"
              @click="toggleNotice(notice.id)"
            >
              <span
                class="profile-notice-dot"
                :class="{ 'is-unread': isNoticeUnread(notice) }"
                role="img"
                :aria-label="noticeReadLabel(notice)"
              ></span>
              <span class="profile-notice-title">{{ notice.title }}</span>
              <span class="profile-notice-meta">
                {{ notice.author_name || t('profile.notices.sender') }} ·
                {{ formatDateTime(notice.created_at) }}
              </span>
              <svg
                class="profile-notice-caret"
                :class="{ 'is-open': openNoticeId === notice.id }"
                viewBox="0 0 24 24"
                width="16"
                height="16"
                aria-hidden="true"
              >
                <path
                  fill="none"
                  stroke="currentColor"
                  stroke-width="2"
                  stroke-linecap="round"
                  stroke-linejoin="round"
                  d="m6 9 6 6 6-6"
                />
              </svg>
            </button>
            <div v-if="openNoticeId === notice.id" class="profile-notice-body">
              <ZMarkdown :source="notice.content" />
            </div>
          </li>
        </ul>
      </div>
    </section>

    <section class="phx-panel profile-actions-card" style="--phx-i: 4">
      <div class="yg-card__header">
        <span class="phx-code" aria-hidden="true">SYS</span>
        <h2 class="yg-card__title">{{ t('profile.actions.title') }}</h2>
      </div>

      <div class="yg-card__body profile-action-body">
        <ul class="profile-action-list">
          <li class="profile-action-item">
            <button type="button" class="profile-action" @click="changePassword">
              <span class="profile-action-label">{{ t('profile.actions.changePassword') }}</span>
            </button>
          </li>
          <li class="profile-action-item">
            <div
              class="profile-action profile-action--switch"
              role="switch"
              :aria-checked="dark"
              tabindex="0"
              @click="toggleDarkMode"
              @keydown.enter.prevent="toggleDarkMode"
              @keydown.space.prevent="toggleDarkMode"
            >
              <span class="profile-action-label">{{ t('profile.actions.darkMode') }}</span>
              <ElSwitch
                v-model="dark"
                class="profile-switch-control"
                :tabindex="-1"
                aria-hidden="true"
              />
            </div>
          </li>
          <li class="profile-action-item">
            <a :href="themePickerUrl" class="profile-action" data-zvms-theme-picker>
              <span class="profile-action-label">{{ t('profile.actions.theme') }}</span>
            </a>
          </li>
          <li class="profile-action-item">
            <div class="profile-action profile-action--segmented">
              <span class="profile-action-label">{{ t('profile.actions.renderMode') }}</span>
              <ElSegmented
                v-model="renderMode"
                :options="renderModeOptions"
                class="profile-segmented"
                size="small"
                :aria-label="t('profile.actions.renderMode')"
                @change="changeRenderMode"
              />
            </div>
          </li>
          <li class="profile-action-item">
            <button type="button" class="profile-action" @click="router.push('/about')">
              <span class="profile-action-label">{{ t('profile.actions.about') }}</span>
            </button>
          </li>
          <li class="profile-action-item profile-action-item--danger">
            <button type="button" class="profile-action profile-action--danger" @click="logout">
              <ElIcon class="profile-logout-icon" aria-hidden="true"><SwitchButton /></ElIcon>
              <span class="profile-action-label">{{ t('profile.actions.logout') }}</span>
            </button>
          </li>
        </ul>
      </div>
    </section>
  </div>
</template>
