<script setup lang="ts">
import { onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { staticAssetUrl } from '@/utils/staticAssets'

const props = withDefaults(
  defineProps<{
    src?: string
    poster?: string
    active?: boolean
    loop?: boolean
  }>(),
  {
    src: staticAssetUrl('media/zvp5-intro.mp4'),
    poster: staticAssetUrl('media/zvp5-intro-poster.jpg'),
    active: true,
    loop: false
  }
)

const emit = defineEmits<{ done: [] }>()

const videoRef = ref<HTMLVideoElement | null>(null)
const leaving = ref(false)
const showPlayPrompt = ref(false)
const playbackError = ref(false)
const prefersReducedMotion = ref(
  typeof window !== 'undefined' &&
    window.matchMedia?.('(prefers-reduced-motion: reduce)')?.matches === true
)
let reducedMotionQuery: MediaQueryList | undefined
let fadeTimer: number | undefined
let doneEmitted = false

function emitDone(): void {
  if (doneEmitted) {
    return
  }
  doneEmitted = true
  emit('done')
}

function fadeOutAndDone(): void {
  if (leaving.value) {
    return
  }
  leaving.value = true
  videoRef.value?.pause()
  showPlayPrompt.value = false
  if (prefersReducedMotion.value) {
    emitDone()
    return
  }
  fadeTimer = window.setTimeout(emitDone, 600)
}

function handlePlay(): void {
  showPlayPrompt.value = false
  playbackError.value = false
}

function handleEnded(): void {
  if (!props.loop) {
    fadeOutAndDone()
  }
}

function handleError(): void {
  playbackError.value = true
  showPlayPrompt.value = false
}

function playFromGesture(): void {
  const video = videoRef.value
  if (!video) {
    return
  }
  video.muted = false
  const attempt = video.play()
  if (attempt) {
    attempt.then(handlePlay).catch(() => {
      showPlayPrompt.value = true
    })
  }
}

function attemptAutoplay(): void {
  if (!props.active || leaving.value) {
    return
  }
  const video = videoRef.value
  if (!video) {
    return
  }
  if (prefersReducedMotion.value) {
    showPlayPrompt.value = true
    return
  }
  video.muted = false
  try {
    const attempt = video.play()
    if (attempt) {
      attempt.catch(() => {
        if (leaving.value || !videoRef.value) {
          return
        }
        video.muted = true
        const mutedAttempt = video.play()
        if (mutedAttempt) {
          mutedAttempt.catch(() => {
            showPlayPrompt.value = true
          })
        }
      })
    }
  } catch {
    showPlayPrompt.value = true
  }
}

function handleReducedMotionChange(event: MediaQueryListEvent): void {
  prefersReducedMotion.value = event.matches
  if (event.matches) {
    videoRef.value?.pause()
    if (props.active && !leaving.value) {
      showPlayPrompt.value = true
    }
  }
}

function handleKeydown(event: KeyboardEvent): void {
  if (event.key === 'Escape') {
    fadeOutAndDone()
  }
}

watch(
  () => props.active,
  (active) => {
    if (!active) {
      videoRef.value?.pause()
      return
    }
    attemptAutoplay()
  }
)

onMounted(() => {
  if (typeof window !== 'undefined' && window.matchMedia) {
    reducedMotionQuery = window.matchMedia('(prefers-reduced-motion: reduce)')
    reducedMotionQuery.addEventListener('change', handleReducedMotionChange)
  }
  window.addEventListener('keydown', handleKeydown)
  attemptAutoplay()
})

onBeforeUnmount(() => {
  if (fadeTimer !== undefined) {
    window.clearTimeout(fadeTimer)
    fadeTimer = undefined
  }
  window.removeEventListener('keydown', handleKeydown)
  reducedMotionQuery?.removeEventListener('change', handleReducedMotionChange)
  videoRef.value?.pause()
})
</script>

<template>
  <Teleport to="body">
    <div
      class="zvp5-intro"
      :class="{ 'is-leaving': leaving }"
      role="dialog"
      aria-modal="true"
      aria-label="ZVP5 宣传片 / ZVP5 introduction video"
      @wheel.prevent
      @touchmove.prevent
    >
      <div class="zvp5-intro__frame">
        <video
          ref="videoRef"
          class="zvp5-intro__video"
          :src="props.src"
          :poster="props.poster"
          :loop="props.loop"
          controls
          playsinline
          preload="auto"
          aria-label="ZVP5 宣传片 / ZVP5 introduction video"
          @play="handlePlay"
          @ended="handleEnded"
          @error="handleError"
        />

        <button
          v-if="showPlayPrompt && !playbackError"
          class="zvp5-intro__play"
          type="button"
          @click="playFromGesture"
        >
          <span aria-hidden="true">▶</span>
          <span>播放宣传片 / Play</span>
        </button>

        <p v-if="playbackError" class="zvp5-intro__status" role="alert">
          视频加载失败，可点击右上角跳过进入平台。/ Video unavailable. Use Skip to continue.
        </p>
        <p
          v-else-if="prefersReducedMotion && showPlayPrompt"
          class="zvp5-intro__status"
          role="status"
        >
          已启用减少动效，视频已暂停。可点击播放或跳过。/
          Reduced motion is on; press Play or Skip.
        </p>
      </div>

      <button class="zvp5-intro__skip" type="button" @click="fadeOutAndDone">
        跳过 / Skip
      </button>
    </div>
  </Teleport>
</template>

<style scoped>
.zvp5-intro {
  position: fixed;
  inset: 0;
  z-index: 9500;
  display: flex;
  align-items: center;
  justify-content: center;
  padding: 24px;
  background: rgba(2, 5, 10, 0.94);
  opacity: 1;
  transition: opacity 600ms ease;
}

.zvp5-intro.is-leaving {
  opacity: 0;
  pointer-events: none;
}

.zvp5-intro__frame {
  position: relative;
  width: min(92vw, 1440px);
  max-height: 86vh;
  overflow: hidden;
  background: #000;
  border: 1px solid rgba(255, 255, 255, 0.14);
  border-radius: 14px;
  box-shadow: 0 24px 80px rgba(0, 0, 0, 0.55);
  aspect-ratio: 16 / 9;
}

.zvp5-intro__video {
  display: block;
  width: 100%;
  height: 100%;
  object-fit: contain;
  background: #000;
}

.zvp5-intro__play {
  position: absolute;
  top: 50%;
  left: 50%;
  display: inline-flex;
  align-items: center;
  gap: 10px;
  min-height: 48px;
  padding: 10px 22px;
  color: #fff;
  font: 600 16px / 1.4 system-ui, -apple-system, "Segoe UI", sans-serif;
  background: rgba(0, 113, 227, 0.92);
  border: 1px solid rgba(255, 255, 255, 0.25);
  border-radius: 10px;
  box-shadow: 0 8px 28px rgba(0, 0, 0, 0.4);
  cursor: pointer;
  transform: translate(-50%, -50%);
  transition: background-color 160ms ease, transform 120ms ease;
}

.zvp5-intro__play:hover {
  background: rgba(0, 119, 237, 1);
}

.zvp5-intro__play:active {
  transform: translate(-50%, calc(-50% + 1px));
}

.zvp5-intro__play:focus-visible,
.zvp5-intro__skip:focus-visible {
  outline: 2px solid #59b3ff;
  outline-offset: 2px;
}

.zvp5-intro__skip {
  position: absolute;
  top: max(18px, env(safe-area-inset-top));
  right: max(18px, env(safe-area-inset-right));
  min-height: 40px;
  padding: 8px 16px;
  color: rgba(255, 255, 255, 0.92);
  font: 500 14px / 1.3 system-ui, -apple-system, "Segoe UI", sans-serif;
  background: rgba(10, 16, 26, 0.72);
  border: 1px solid rgba(255, 255, 255, 0.2);
  border-radius: 999px;
  cursor: pointer;
  backdrop-filter: blur(10px);
  transition: background-color 160ms ease, color 160ms ease;
}

.zvp5-intro__skip:hover {
  color: #fff;
  background: rgba(20, 30, 46, 0.9);
}

.zvp5-intro__status {
  position: absolute;
  right: 16px;
  bottom: 72px;
  left: 16px;
  margin: 0 auto;
  max-width: 640px;
  padding: 10px 14px;
  color: #f4f6f8;
  font: 500 13px / 1.5 system-ui, -apple-system, "Segoe UI", sans-serif;
  text-align: center;
  background: rgba(8, 12, 20, 0.84);
  border: 1px solid rgba(255, 255, 255, 0.16);
  border-radius: 8px;
}

@media (max-width: 640px) {
  .zvp5-intro {
    padding: 12px;
  }

  .zvp5-intro__frame {
    width: 96vw;
  }

  .zvp5-intro__skip {
    top: max(10px, env(safe-area-inset-top));
    right: max(10px, env(safe-area-inset-right));
  }
}

@media (prefers-reduced-motion: reduce) {
  .zvp5-intro,
  .zvp5-intro__play,
  .zvp5-intro__skip {
    transition: none;
  }
}
</style>
