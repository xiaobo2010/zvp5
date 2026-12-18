<script setup lang="ts">
import { onBeforeUnmount, onMounted, ref, watch } from 'vue'

const props = withDefaults(
  defineProps<{
    src?: string
    poster?: string
    active?: boolean
    loop?: boolean
  }>(),
  {
    src: '/media/zvp5-intro.mp4',
    poster: '/media/zvp5-intro-poster.jpg',
    active: true,
    loop: false
  }
)

const emit = defineEmits<{ done: [] }>()

const videoRef = ref<HTMLVideoElement | null>(null)
const entered = ref(false)
const videoVisible = ref(false)
const leaving = ref(false)
const showPlayPrompt = ref(false)
const playbackError = ref(false)
const prefersReducedMotion = ref(
  typeof window !== 'undefined' &&
    window.matchMedia?.('(prefers-reduced-motion: reduce)')?.matches === true
)
let reducedMotionQuery: MediaQueryList | undefined
let fadeTimer: number | undefined
let enterTimer: number | undefined
let videoTimer: number | undefined
let doneEmitted = false
let furthest = 0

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

function handleLoadedMetadata(): void {
  furthest = 0
  const video = videoRef.value
  if (video) {
    video.playbackRate = 1
    try {
      video.currentTime = 0
    } catch {
      /* metadata may not be seekable yet */
    }
  }
}

function handleTimeUpdate(): void {
  const video = videoRef.value
  if (!video || !Number.isFinite(video.currentTime)) {
    return
  }
  if (video.currentTime > furthest) {
    furthest = video.currentTime
  }
}

function handleSeeking(): void {
  const video = videoRef.value
  if (!video || video.ended || !Number.isFinite(video.currentTime)) {
    return
  }
  if (video.currentTime > furthest + 0.35) {
    try {
      video.currentTime = furthest
    } catch {
      /* ignore seek failures */
    }
  }
}

function handleRateChange(): void {
  const video = videoRef.value
  if (video && video.playbackRate !== 1) {
    video.playbackRate = 1
  }
}

function handlePlay(): void {
  showPlayPrompt.value = false
  playbackError.value = false
}

function handleEnded(): void {
  const video = videoRef.value
  if (video && Number.isFinite(video.duration)) {
    furthest = video.duration
  }
  if (props.loop) {
    furthest = 0
    return
  }
  fadeOutAndDone()
}

function handleError(): void {
  playbackError.value = true
  showPlayPrompt.value = false
}

function retryPlayback(): void {
  playbackError.value = false
  showPlayPrompt.value = false
  furthest = 0
  const video = videoRef.value
  if (video) {
    try {
      video.load()
    } catch {
      /* ignore reload failures */
    }
  }
  attemptAutoplay()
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

function revealVideo(): void {
  if (videoVisible.value) {
    return
  }
  videoTimer = window.setTimeout(() => {
    videoTimer = undefined
    if (!leaving.value) {
      videoVisible.value = true
    }
  }, 20)
  attemptAutoplay()
}

function handleReducedMotionChange(event: MediaQueryListEvent): void {
  prefersReducedMotion.value = event.matches
}

watch(
  () => props.active,
  (active) => {
    if (!active) {
      videoRef.value?.pause()
      return
    }
    revealVideo()
  }
)

onMounted(() => {
  if (typeof window !== 'undefined' && window.matchMedia) {
    reducedMotionQuery = window.matchMedia('(prefers-reduced-motion: reduce)')
    reducedMotionQuery.addEventListener('change', handleReducedMotionChange)
  }
  enterTimer = window.setTimeout(() => {
    enterTimer = undefined
    entered.value = true
  }, 16)
  if (props.active) {
    revealVideo()
  }
})

onBeforeUnmount(() => {
  if (fadeTimer !== undefined) {
    window.clearTimeout(fadeTimer)
    fadeTimer = undefined
  }
  if (enterTimer !== undefined) {
    window.clearTimeout(enterTimer)
    enterTimer = undefined
  }
  if (videoTimer !== undefined) {
    window.clearTimeout(videoTimer)
    videoTimer = undefined
  }
  reducedMotionQuery?.removeEventListener('change', handleReducedMotionChange)
  videoRef.value?.pause()
})
</script>

<template>
  <Teleport to="body">
    <div
      class="zvp5-intro"
      :class="{
        'is-entered': entered,
        'is-video-visible': videoVisible,
        'is-leaving': leaving
      }"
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
          controlslist="nodownload noplaybackrate"
          disablepictureinpicture
          playsinline
          preload="auto"
          aria-label="ZVP5 宣传片 / ZVP5 introduction video"
          @loadedmetadata="handleLoadedMetadata"
          @timeupdate="handleTimeUpdate"
          @seeking="handleSeeking"
          @ratechange="handleRateChange"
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
          视频加载失败，请点击重新加载。/ Video unavailable. Please reload.
        </p>
        <button
          v-if="playbackError"
          class="zvp5-intro__retry"
          type="button"
          @click="retryPlayback"
        >
          重新加载 / Reload
        </button>
      </div>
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
  opacity: 0;
  transition: opacity 420ms ease;
}

.zvp5-intro.is-entered {
  opacity: 1;
}

.zvp5-intro.is-leaving {
  opacity: 0;
  pointer-events: none;
  transition: opacity 600ms ease;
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
  opacity: 0;
  transform: translateY(10px) scale(0.985);
  transition:
    opacity 500ms ease,
    transform 500ms cubic-bezier(0.22, 1, 0.36, 1);
}

.zvp5-intro.is-video-visible .zvp5-intro__frame {
  opacity: 1;
  transform: none;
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
.zvp5-intro__retry:focus-visible {
  outline: 2px solid #59b3ff;
  outline-offset: 2px;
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

.zvp5-intro__retry {
  position: absolute;
  top: 50%;
  left: 50%;
  min-height: 44px;
  padding: 8px 18px;
  color: #fff;
  font: 600 14px / 1.4 system-ui, -apple-system, "Segoe UI", sans-serif;
  background: rgba(0, 113, 227, 0.92);
  border: 1px solid rgba(255, 255, 255, 0.25);
  border-radius: 10px;
  cursor: pointer;
  transform: translate(-50%, -50%);
  transition: background-color 160ms ease;
}

.zvp5-intro__retry:hover {
  background: rgba(0, 119, 237, 1);
}

@media (max-width: 640px) {
  .zvp5-intro {
    padding: 12px;
  }

  .zvp5-intro__frame {
    width: 96vw;
  }
}

@media (prefers-reduced-motion: reduce) {
  .zvp5-intro,
  .zvp5-intro.is-leaving,
  .zvp5-intro__frame,
  .zvp5-intro__play,
  .zvp5-intro__retry {
    transition: none;
  }

  .zvp5-intro__frame {
    transform: none;
  }
}
</style>
