<script setup lang="ts">
import { ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'

const props = withDefaults(
  defineProps<{
    src: string
    poster?: string
    title?: string
    autoplay?: boolean
    loop?: boolean
    muted?: boolean
  }>(),
  {
    poster: undefined,
    title: '',
    autoplay: false,
    loop: false,
    muted: false
  }
)

const emit = defineEmits<{
  retry: []
}>()

const { t } = useI18n()
const failed = ref(false)

watch(
  () => props.src,
  () => {
    failed.value = false
  }
)

function retry() {
  failed.value = false
  emit('retry')
}
</script>

<template>
  <figure class="z-video-player">
    <video
      v-if="!failed"
      class="z-video-player__video"
      :src="props.src"
      :poster="props.poster"
      :aria-label="props.title || t('notificationCenter.videoLabel')"
      :autoplay="props.autoplay"
      :loop="props.loop"
      :muted="props.muted"
      controls
      playsinline
      preload="metadata"
      @error="failed = true"
    ></video>
    <div v-else class="z-video-player__error" role="alert">
      <span>{{ t('notificationCenter.videoError') }}</span>
      <button type="button" class="z-video-player__retry" @click="retry">
        {{ t('notificationCenter.videoRetry') }}
      </button>
    </div>
    <figcaption v-if="props.title" class="z-video-player__title">{{ props.title }}</figcaption>
  </figure>
</template>

<style scoped>
.z-video-player {
  margin: var(--yg-space-3) 0;
  max-width: 100%;
}

.z-video-player__video {
  display: block;
  width: 100%;
  max-height: 70vh;
  background: #000;
  border: 1px solid var(--yg-border-default);
  border-radius: var(--yg-radius-md);
}

.z-video-player__error {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: var(--yg-space-2);
  padding: var(--yg-space-3);
  color: var(--yg-text-danger);
  font-size: var(--yg-font-size-sm);
  background: var(--yg-color-danger-soft);
  border: 1px solid color-mix(in srgb, var(--yg-text-danger) 32%, transparent);
  border-radius: var(--yg-radius-md);
}

.z-video-player__retry {
  padding: 0;
  border: 0;
  background: transparent;
  color: inherit;
  font: inherit;
  font-weight: var(--yg-font-weight-semibold);
  text-decoration: underline;
  cursor: pointer;
}

.z-video-player__title {
  margin-top: var(--yg-space-1);
  color: var(--yg-text-tertiary);
  font-size: var(--yg-font-size-xs);
}
</style>
