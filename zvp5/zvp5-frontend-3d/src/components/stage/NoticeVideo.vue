<script setup lang="ts">
import { computed, onBeforeUnmount, ref, watch } from 'vue'

import { readableError, signAttachmentLink } from '@/api/canary'
import type { VideoEmbedPart } from '@/utils/videoEmbeds'

const props = defineProps<{ part: VideoEmbedPart }>()

const url = ref('')
const loading = ref(false)
const errorMessage = ref('')
const playbackError = ref(false)
const attempt = ref(0)
let requestSeq = 0

const isStatic = computed(() => Boolean(props.part.src))
const label = computed(() => props.part.alt || '通知视频')
const playbackSrc = computed(() => (isStatic.value ? props.part.src ?? '' : url.value))

async function loadAttachment() {
  const seq = ++requestSeq
  url.value = ''
  errorMessage.value = ''
  playbackError.value = false
  if (isStatic.value) {
    loading.value = false
    return
  }
  const oid = props.part.oid
  if (!oid) {
    loading.value = false
    errorMessage.value = '视频地址无效。'
    return
  }
  loading.value = true
  try {
    const link = await signAttachmentLink(oid)
    if (seq !== requestSeq) return
    url.value = link.url
  } catch (reason) {
    if (seq !== requestSeq) return
    errorMessage.value = readableError(reason, '视频加载失败，请稍后重试。')
  } finally {
    if (seq === requestSeq) loading.value = false
  }
}

function retry() {
  attempt.value += 1
  playbackError.value = false
  if (isStatic.value) return
  void loadAttachment()
}

function onVideoError() {
  if (isStatic.value) {
    playbackError.value = true
    return
  }
  errorMessage.value = '视频加载失败，请稍后重试。'
  url.value = ''
}

watch(
  () => [props.part.oid, props.part.src] as const,
  () => {
    void loadAttachment()
  },
  { immediate: true }
)

onBeforeUnmount(() => {
  requestSeq += 1
})
</script>

<template>
  <figure class="notice-video">
    <div v-if="loading" class="notice-video__state" role="status">正在加载视频…</div>
    <div
      v-else-if="errorMessage || playbackError"
      class="notice-video__state notice-video__state--error"
      role="alert"
    >
      <span>{{ errorMessage || '视频播放失败，请稍后重试。' }}</span>
      <button type="button" class="notice-video__retry" @click="retry">重试</button>
    </div>
    <video
      v-else-if="playbackSrc"
      :key="attempt"
      class="notice-video__player"
      :src="playbackSrc"
      :poster="isStatic ? part.poster : undefined"
      controls
      playsinline
      preload="metadata"
      :aria-label="label"
      @error="onVideoError"
    ></video>
    <div v-else class="notice-video__state notice-video__state--error" role="alert">
      <span>视频地址无效。</span>
    </div>
    <figcaption v-if="part.alt" class="notice-video__caption">{{ part.alt }}</figcaption>
  </figure>
</template>

<style scoped>
.notice-video {
  display: grid;
  gap: 6px;
  margin: 0;
  min-width: 0;
}

.notice-video__player {
  display: block;
  width: 100%;
  max-height: min(60vh, 420px);
  background: #000;
  border: 1px solid rgb(169 211 255 / 0.22);
  border-radius: 2px;
}

.notice-video__state {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 10px;
  padding: 14px;
  border: 1px solid rgb(169 211 255 / 0.16);
  border-radius: 2px;
  background: rgb(16 24 42 / 0.4);
  color: rgb(198 220 244 / 0.78);
  font-family: var(--font-mono);
  font-size: 11px;
  line-height: 1.5;
  overflow-wrap: anywhere;
}

.notice-video__state--error {
  border-color: rgb(255 161 173 / 0.32);
  background: rgb(42 20 28 / 0.42);
  color: #ffa1ad;
}

.notice-video__retry {
  min-height: 28px;
  padding: 4px 10px;
  border: 1px solid rgb(255 161 173 / 0.4);
  border-radius: 2px;
  background: transparent;
  color: inherit;
  font-family: var(--font-mono);
  font-size: 10px;
  letter-spacing: 0.06em;
  cursor: pointer;
  transition: background 140ms ease-out, border-color 140ms ease-out, color 140ms ease-out;
}

.notice-video__retry:hover {
  border-color: rgb(255 161 173 / 0.68);
  background: rgb(52 24 32 / 0.62);
  color: #ffffff;
}

.notice-video__retry:active {
  background: rgb(255 100 120 / 0.9);
  border-color: rgb(255 100 120 / 0.9);
  color: #ffffff;
}

.notice-video__retry:focus-visible {
  outline: 2px solid rgb(111 215 196 / 0.7);
  outline-offset: 1px;
}

.notice-video__caption {
  color: rgb(169 211 255 / 0.55);
  font-size: 11px;
  line-height: 1.5;
  overflow-wrap: anywhere;
}

@media (max-width: 720px) {
  .notice-video__player {
    max-height: 46vh;
  }
}

@media (prefers-reduced-motion: reduce) {
  .notice-video__retry {
    transition: none;
  }
}
</style>
