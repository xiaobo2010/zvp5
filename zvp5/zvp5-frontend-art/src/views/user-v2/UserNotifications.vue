<script setup lang="ts">
/**
 * 站内通知收件箱。
 *
 * 列出平台当前发出的全部通知（已读 + 未读都可见），未读用强调色六边形角标标出；
 * 点开看正文（markdown），也可以就地标记已读——已读写穿服务端，跟着账号走，
 * 换设备登录同样生效。
 *
 * 管理员不在导航里出现这个入口：他们有 /manage/notifications 的编辑 + 发送页，
 * 两处放同一个「通知」入口容易混淆。直接访问本路由仍然可以正常工作。
 */
import { computed, defineAsyncComponent, onMounted, ref } from 'vue'
import { useI18n } from 'vue-i18n'
import { ElIcon } from 'element-plus/es/components/icon/index.mjs'
import { Bell, Refresh, Warning } from '@element-plus/icons-vue'
import { useUserStore } from '@/stores/user'
import { useHeaderStore } from '@/stores/header'
import { formatDateTime } from '@/utils/dateTime'
import {
  bindNotificationAccount,
  isUnreadNotification,
  markNotificationRead,
  notificationRuntime,
  suppressNotificationLocally,
  syncNotifications
} from '@/components/notification/notificationStore'
import type { NotificationRecord } from '@/api/notifications'

// 正文渲染按需加载：markdown-it + dompurify 不进本页的首包。
const ZMarkdown = defineAsyncComponent(() => import('@/components/markdown/ZMarkdown.vue'))

const { t } = useI18n()
const user = useUserStore()
const header = useHeaderStore()

header.setHeader(t('notificationCenter.page.title'))

const accountKey = computed(() => String(user._id || user.id || ''))
const openId = ref('')
const marking = ref(false)

/** 全部现役通知（已读 + 未读都列出）。 */
const notices = computed<NotificationRecord[]>(() => notificationRuntime.notifications)
const unreadTotal = computed(() => notices.value.filter((notice) => isUnreadNotification(notice)).length)

function isUnread(notice: NotificationRecord): boolean {
  return isUnreadNotification(notice)
}

function toggle(id: string) {
  openId.value = openId.value === id ? '' : id
}

/** 展开即标记已读：写穿服务端，失败时给出可重试的提示。 */
async function markRead(notice: NotificationRecord) {
  if (marking.value || !isUnread(notice)) {
    return
  }
  marking.value = true
  try {
    await markNotificationRead(notice)
  } finally {
    marking.value = false
  }
}

/** 「不再显示」只在本机当前账号生效，不影响其它设备或其它账号。 */
function suppress(notice: NotificationRecord) {
  suppressNotificationLocally(notice)
}

async function refresh() {
  await syncNotifications()
}

onMounted(async () => {
  bindNotificationAccount(accountKey.value)
  await syncNotifications()
})
</script>

<template>
  <div class="notif-page">
    <header class="phx-head">
      <div class="phx-head__copy">
        <p class="phx-head__eyebrow">Notice · {{ unreadTotal }}</p>
        <h1 class="phx-head__title">{{ t('notificationCenter.page.title') }}</h1>
        <p class="phx-head__lead">{{ t('notificationCenter.page.lead') }}</p>
      </div>
      <span class="phx-head__index" aria-hidden="true">06</span>
    </header>

    <section class="notif-panel" style="--phx-i: 1">
      <div class="notif-panel__head">
        <span class="notif-panel__code" aria-hidden="true">MSG</span>
        <h2 class="notif-panel__title">{{ t('notificationCenter.page.listTitle') }}</h2>
        <span v-if="unreadTotal > 0" class="notif-panel__badge">
          {{ t('notificationCenter.page.unreadCount', { count: unreadTotal }) }}
        </span>
        <button
          type="button"
          class="notif-panel__refresh"
          :disabled="notificationRuntime.loading"
          @click="refresh"
        >
          <ElIcon><Refresh /></ElIcon>
          <span>{{ t('notificationCenter.page.refresh') }}</span>
        </button>
      </div>

      <div class="notif-panel__body">
        <div
          v-if="notificationRuntime.loading && notices.length === 0"
          class="notif-skeleton"
          role="status"
          :aria-label="t('notificationCenter.page.loading')"
        >
          <span class="notif-skeleton__text" aria-hidden="true"></span>
          <span class="notif-skeleton__text" aria-hidden="true"></span>
          <span class="notif-skeleton__text" aria-hidden="true"></span>
        </div>

        <div v-else-if="notificationRuntime.failed" class="notif-empty">
          <div class="notif-empty__icon" aria-hidden="true">
            <ElIcon><Warning /></ElIcon>
          </div>
          <p class="notif-empty__title">{{ t('notificationCenter.page.failed') }}</p>
          <p class="notif-empty__desc">{{ t('notificationCenter.page.failedDesc') }}</p>
          <div class="notif-empty__actions">
            <button type="button" class="notif-btn" @click="refresh">
              {{ t('notificationCenter.page.retry') }}
            </button>
          </div>
        </div>

        <div v-else-if="notices.length === 0" class="notif-empty">
          <div class="notif-empty__icon" aria-hidden="true">
            <ElIcon><Bell /></ElIcon>
          </div>
          <p class="notif-empty__title">{{ t('notificationCenter.page.empty') }}</p>
          <p class="notif-empty__desc">{{ t('notificationCenter.page.emptyDesc') }}</p>
        </div>

        <ul v-else class="notif-list">
          <li
            v-for="(notice, index) in notices"
            :key="notice.id"
            class="notif-item"
            :class="{ 'is-unread': isUnread(notice) }"
            :style="{ '--phx-n': Math.min(index, 8) }"
          >
            <button
              type="button"
              class="notif-item__head"
              :aria-expanded="openId === notice.id"
              @click="toggle(notice.id)"
            >
              <span
                class="notif-item__badge"
                :class="{ 'is-unread': isUnread(notice) }"
                role="img"
                :aria-label="
                  isUnread(notice)
                    ? t('notificationCenter.page.unread')
                    : t('notificationCenter.page.read')
                "
              ></span>
              <span class="notif-item__title">{{ notice.title }}</span>
              <span class="notif-item__meta">
                {{ notice.author_name || t('notificationCenter.page.sender') }} ·
                {{ formatDateTime(notice.created_at) }}
              </span>
              <span class="notif-item__state">
                {{
                  isUnread(notice)
                    ? t('notificationCenter.page.unread')
                    : t('notificationCenter.page.read')
                }}
              </span>
            </button>

            <div v-if="openId === notice.id" class="notif-item__body">
              <div class="notif-item__content">
                <ZMarkdown :source="notice.content" />
              </div>
              <div class="notif-item__actions">
                <button
                  v-if="isUnread(notice)"
                  type="button"
                  class="notif-btn notif-btn--primary"
                  :disabled="marking"
                  @click="markRead(notice)"
                >
                  {{ t('notificationCenter.page.markRead') }}
                </button>
                <button type="button" class="notif-btn" @click="suppress(notice)">
                  {{ t('notificationCenter.suppress') }}
                </button>
              </div>
            </div>
          </li>
        </ul>
      </div>
    </section>
  </div>
</template>
