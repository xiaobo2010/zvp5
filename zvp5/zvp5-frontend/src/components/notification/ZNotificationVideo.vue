<script setup lang="ts">
import { onBeforeUnmount, ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import ZVideoPlayer from '@/components/ZVideoPlayer.vue'
import { getXuehaiId } from '@/plugins/ua'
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

const { t } = useI18n()
const url = ref('')
const loading = ref(false)
const failed = ref(false)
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

async function load() {
  if (props.src) {
    requestSeq += 1
    loading.value = false
    failed.value = false
    url.value = ''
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
    url.value = ''
    return
  }
  loading.value = true
  failed.value = false
  url.value = ''
  try {
    if (getXuehaiId() > 0) {
      const { ensureDeviceUnlock, DEVICE_UNLOCK_REASON } = await import(
        '@/plugins/device-unlock'
      )
      await ensureDeviceUnlock({ reason: DEVICE_UNLOCK_REASON })
    }
    const { signLink } = await import('@/api/attachment/manage')
    const link = await signLink(oid)
    if (seq !== requestSeq) {
      return
    }
    url.value = link.url
  } catch {
    if (seq === requestSeq) {
      failed.value = true
    }
  } finally {
    if (seq === requestSeq) {
      loading.value = false
    }
  }
}

function retryDirect() {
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
  <div class="z-notification-video">
    <ZVideoPlayer
      v-if="props.src"
      :src="resolvedSrc"
      :poster="resolvedPoster || undefined"
      :title="props.title"
      @retry="retryDirect"
    />
    <div v-else-if="loading" class="z-notification-video__state" role="status">
      {{ t('notificationCenter.videoLoading') }}
    </div>
    <ZVideoPlayer
      v-else-if="url"
      :src="url"
      :title="props.title"
      @retry="load"
    />
    <div v-else-if="failed" class="z-notification-video__state is-error" role="alert">
      <span>{{ t('notificationCenter.videoError') }}</span>
      <button type="button" class="z-notification-video__retry" @click="load">
        {{ t('notificationCenter.videoRetry') }}
      </button>
    </div>
  </div>
</template>

<style scoped>
.z-notification-video__state {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: var(--yg-space-2);
  margin: var(--yg-space-3) 0;
  padding: var(--yg-space-3);
  color: var(--yg-text-tertiary);
  font-size: var(--yg-font-size-sm);
  background: var(--yg-bg-surface-sunken);
  border: 1px solid var(--yg-border-default);
  border-radius: var(--yg-radius-md);
}

.z-notification-video__state.is-error {
  color: var(--yg-text-danger);
  background: var(--yg-color-danger-soft);
  border-color: color-mix(in srgb, var(--yg-text-danger) 32%, transparent);
}

.z-notification-video__retry {
  padding: 0;
  border: 0;
  background: transparent;
  color: inherit;
  font: inherit;
  font-weight: var(--yg-font-weight-semibold);
  text-decoration: underline;
  cursor: pointer;
}
</style>
