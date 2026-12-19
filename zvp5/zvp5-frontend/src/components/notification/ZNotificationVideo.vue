<script setup lang="ts">
import { onBeforeUnmount, ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import ZVideoPlayer from '@/components/ZVideoPlayer.vue'
import { getXuehaiId } from '@/plugins/ua'

const props = withDefaults(
  defineProps<{
    oid: string
    title?: string
  }>(),
  {
    title: ''
  }
)

const { t } = useI18n()
const url = ref('')
const loading = ref(false)
const failed = ref(false)
let requestSeq = 0

async function load() {
  const seq = ++requestSeq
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
    const link = await signLink(props.oid)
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

watch(
  () => props.oid,
  () => {
    void load()
  },
  { immediate: true }
)

onBeforeUnmount(() => {
  requestSeq += 1
})
</script>

<template>
  <div class="z-notification-video">
    <div v-if="loading" class="z-notification-video__state" role="status">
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
