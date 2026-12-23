<script setup lang="ts">
import { onBeforeUnmount, ref, watch } from 'vue'
import { CanaryApiError, isXuehaiDevice, signAttachmentLink } from '@/api/canary'
import {
  DEVICE_UNLOCK_REASON,
  DeviceUnlockCancelledError,
  clearDeviceUnlock,
  ensureDeviceUnlock,
  isDeviceLockedError
} from '@/utils/deviceUnlock'
import { resolveStaticMediaSource } from '@/utils/mediaCache'

const props = withDefaults(
  defineProps<{
    oid?: string
    src?: string
    poster?: string
    title?: string
  }>(),
  {
    oid: '',
    src: '',
    poster: undefined,
    title: ''
  }
)

const url = ref('')
const loading = ref(false)
const failed = ref(false)
const errorText = ref('')
const playbackFailed = ref(false)
const directFailed = ref(false)
const resolvedSrc = ref('')
const resolvedPoster = ref('')
const preferDirect = ref(false)
let requestSeq = 0
let directSeq = 0
let releaseSrc: (() => void) | null = null
let releasePoster: (() => void) | null = null

function releaseDirectMedia() {
  releaseSrc?.()
  releasePoster?.()
  releaseSrc = null
  releasePoster = null
}

async function loadDirectMedia() {
  const seq = ++directSeq
  releaseDirectMedia()
  const rawSrc = props.src
  const rawPoster = props.poster ?? ''
  if (preferDirect.value) {
    resolvedSrc.value = rawSrc
    resolvedPoster.value = rawPoster
    return
  }
  // Without IndexedDB (tests / unsupported browsers) use the direct URL right
  // away; otherwise wait for the cache/fetch result to avoid a duplicate request.
  const hasCache = typeof indexedDB !== 'undefined'
  resolvedSrc.value = hasCache ? '' : rawSrc
  resolvedPoster.value = hasCache ? '' : rawPoster
  if (!rawSrc) return
  const [nextSrc, nextPoster] = await Promise.all([
    resolveStaticMediaSource(rawSrc),
    rawPoster
      ? resolveStaticMediaSource(rawPoster)
      : Promise.resolve({ src: '', revoke: () => {} })
  ])
  if (seq !== directSeq) {
    nextSrc.revoke()
    nextPoster.revoke()
    return
  }
  releaseSrc = nextSrc.revoke
  releasePoster = nextPoster.revoke
  resolvedSrc.value = nextSrc.src
  resolvedPoster.value = nextPoster.src
}

function videoErrorMessage(reason: unknown): string {
  if (isDeviceLockedError(reason)) {
    return '学海设备需要验证密码后才能播放附件视频，请点击重试并在密码弹窗中确认。'
  }
  if (reason instanceof DeviceUnlockCancelledError) {
    return '已取消设备验证，点击重试可重新验证并加载视频。'
  }
  if (reason instanceof CanaryApiError) {
    if (reason.status === 401) return '登录状态已失效，请重新登录后重试。'
    if (reason.status === 404) return '视频附件不存在或已被删除。'
    return reason.message || '视频加载失败，请重试。'
  }
  return '视频加载失败，请重试。'
}

async function load() {
  if (props.src) {
    requestSeq += 1
    loading.value = false
    failed.value = false
    errorText.value = ''
    url.value = ''
    playbackFailed.value = false
    directFailed.value = false
    await loadDirectMedia()
    return
  }
  directSeq += 1
  releaseDirectMedia()
  resolvedSrc.value = ''
  resolvedPoster.value = ''
  const seq = ++requestSeq
  const oid = props.oid
  if (!oid) {
    loading.value = false
    failed.value = false
    errorText.value = ''
    url.value = ''
    return
  }
  loading.value = true
  failed.value = false
  errorText.value = ''
  url.value = ''
  playbackFailed.value = false
  try {
    let unlockToken = ''
    if (isXuehaiDevice()) {
      unlockToken = await ensureDeviceUnlock({ reason: DEVICE_UNLOCK_REASON })
    }
    const link = await signAttachmentLink(oid, unlockToken)
    if (seq !== requestSeq) return
    url.value = link.url
  } catch (reason) {
    if (seq !== requestSeq) return
    if (isDeviceLockedError(reason)) clearDeviceUnlock()
    failed.value = true
    errorText.value = videoErrorMessage(reason)
  } finally {
    if (seq === requestSeq) loading.value = false
  }
}

function retryPlayback() {
  playbackFailed.value = false
  void load()
}

function handleDirectError() {
  if (!preferDirect.value && props.src && resolvedSrc.value !== props.src) {
    preferDirect.value = true
    void load()
    return
  }
  directFailed.value = true
}

function retryDirect() {
  directFailed.value = false
  preferDirect.value = true
  void load()
}

watch(
  [() => props.oid, () => props.src, () => props.poster],
  () => {
    preferDirect.value = false
    void load()
  },
  { immediate: true }
)

onBeforeUnmount(() => {
  requestSeq += 1
  directSeq += 1
  releaseDirectMedia()
})
</script>

<template>
  <figure class="notification-video">
    <template v-if="props.src">
      <video
        v-if="!directFailed"
        class="notification-video__player"
        :src="resolvedSrc"
        :poster="resolvedPoster || undefined"
        :aria-label="props.title || '通知视频'"
        controls
        playsinline
        preload="metadata"
        @error="handleDirectError"
      ></video>
      <div v-else class="notification-video__state is-error" role="alert">
        <span>视频播放失败，请重试。</span>
        <button
          type="button"
          class="notification-video__retry"
          @click="retryDirect"
        >
          重试
        </button>
      </div>
    </template>
    <div v-else-if="loading" class="notification-video__state" role="status">
      视频加载中…
    </div>
    <template v-else-if="url">
      <video
        v-if="!playbackFailed"
        class="notification-video__player"
        :src="url"
        :aria-label="props.title || '通知视频'"
        controls
        playsinline
        preload="metadata"
        @error="playbackFailed = true"
      ></video>
      <div v-else class="notification-video__state is-error" role="alert">
        <span>视频播放失败，请重试。</span>
        <button
          type="button"
          class="notification-video__retry"
          @click="retryPlayback"
        >
          重试
        </button>
      </div>
    </template>
    <div v-else-if="failed" class="notification-video__state is-error" role="alert">
      <span>{{ errorText }}</span>
      <button type="button" class="notification-video__retry" @click="load">
        重试
      </button>
    </div>
    <figcaption v-if="props.title" class="notification-video__title">
      {{ props.title }}
    </figcaption>
  </figure>
</template>

<style scoped>
.notification-video {
  margin: var(--space-3) 0;
  max-width: 100%;
}

.notification-video__player {
  display: block;
  width: 100%;
  max-width: 720px;
  max-height: 70vh;
  background: #000;
  border: 1px solid var(--color-border-subtle);
  border-radius: var(--radius-lg);
}

.notification-video__state {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: var(--space-2);
  padding: var(--space-3);
  color: var(--color-text-tertiary);
  font-size: var(--font-size-caption);
  background: var(--color-bg-sunken);
  border: 1px solid var(--color-border-hairline);
  border-radius: var(--radius-md);
}

.notification-video__state.is-error {
  color: var(--tone-rose);
  background: var(--tone-rose-bg);
  border-color: color-mix(in srgb, var(--tone-rose) 32%, transparent);
}

.notification-video__retry {
  padding: 0;
  border: 0;
  background: transparent;
  color: inherit;
  font: inherit;
  font-weight: 600;
  text-decoration: underline;
  cursor: pointer;
}

.notification-video__title {
  margin-top: var(--space-1);
  color: var(--color-text-tertiary);
  font-size: var(--font-size-caption);
}
</style>
