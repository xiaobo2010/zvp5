<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { staticAssetUrl } from '@/utils/staticAssets'

const props = withDefaults(
  defineProps<{
    src?: string
    poster?: string
    autoplay?: boolean
    loop?: boolean
    muted?: boolean
  }>(),
  {
    src: staticAssetUrl('media/zvp5-intro.mp4'),
    poster: staticAssetUrl('media/zvp5-intro-poster.jpg'),
    autoplay: true,
    loop: false,
    muted: true
  }
)

const videoRef = ref<HTMLVideoElement | null>(null)
const isMuted = ref(props.muted)
const prefersReducedMotion = ref(
  typeof window !== 'undefined' &&
    window.matchMedia?.('(prefers-reduced-motion: reduce)')?.matches === true
)
const showPlayPrompt = ref(false)
const playbackError = ref(false)
let reducedMotionQuery: MediaQueryList | undefined

const shouldAutoplay = computed(() => props.autoplay && !prefersReducedMotion.value)
const playButtonLabel = computed(() =>
  playbackError.value
    ? 'Retry playing introduction video / 重试播放介绍视频'
    : 'Play introduction video / 播放介绍视频'
)
const soundButtonLabel = computed(() =>
  isMuted.value ? 'Turn on video sound / 开启视频声音' : 'Mute video sound / 静音视频'
)

function syncMuted(): void {
  if (videoRef.value) {
    videoRef.value.muted = isMuted.value
  }
}

function handlePlay(): void {
  showPlayPrompt.value = false
  playbackError.value = false
}

function handleEnded(): void {
  if (!props.loop) {
    showPlayPrompt.value = true
  }
}

function handlePlayError(): void {
  showPlayPrompt.value = true
  playbackError.value = true
}

function playVideo(): void {
  const promise = videoRef.value?.play()
  promise?.then(handlePlay).catch(() => {
    // Browser autoplay policy is a normal user-gesture boundary, not a media
    // error. Keep the prompt actionable without announcing a false failure.
    showPlayPrompt.value = true
  })
}

function toggleMuted(): void {
  isMuted.value = !isMuted.value
  syncMuted()
  if (!prefersReducedMotion.value && videoRef.value?.paused) {
    playVideo()
  }
}

function attemptAutoplay(): void {
  if (!shouldAutoplay.value) {
    showPlayPrompt.value = prefersReducedMotion.value
    return
  }
  syncMuted()
  playVideo()
}

function handleReducedMotionChange(event: MediaQueryListEvent): void {
  prefersReducedMotion.value = event.matches
  if (event.matches) {
    videoRef.value?.pause()
    showPlayPrompt.value = true
  }
}

watch(
  () => props.muted,
  (muted) => {
    isMuted.value = muted
    syncMuted()
  }
)

onMounted(() => {
  if (typeof window !== 'undefined' && window.matchMedia) {
    reducedMotionQuery = window.matchMedia('(prefers-reduced-motion: reduce)')
    reducedMotionQuery.addEventListener('change', handleReducedMotionChange)
  }
  attemptAutoplay()
})

onBeforeUnmount(() => {
  videoRef.value?.pause()
  reducedMotionQuery?.removeEventListener('change', handleReducedMotionChange)
})
</script>

<template>
  <div class="yg-intro-video">
    <video
      ref="videoRef"
      class="yg-intro-video__media"
      :src="props.src"
      :poster="props.poster"
      :autoplay="shouldAutoplay"
      :loop="props.loop"
      :muted="isMuted"
      playsinline
      controls
      :aria-label="'ZVP5 introduction video / ZVP5 介绍视频'"
      @play="handlePlay"
      @ended="handleEnded"
      @error="handlePlayError"
    />

    <button
      v-if="showPlayPrompt"
      class="yg-intro-video__play"
      type="button"
      :aria-label="playButtonLabel"
      @click="playVideo"
    >
      <span aria-hidden="true" class="yg-intro-video__play-icon">▶</span>
      <span>{{ playbackError ? 'Retry / 重试' : 'Play / 播放' }}</span>
    </button>

    <button
      class="yg-intro-video__sound"
      type="button"
      :aria-label="soundButtonLabel"
      :aria-pressed="!isMuted"
      @click="toggleMuted"
    >
      <span aria-hidden="true">{{ isMuted ? 'Muted / 已静音' : 'Sound on / 已开启声音' }}</span>
    </button>

    <p v-if="prefersReducedMotion && showPlayPrompt && !playbackError" class="yg-intro-video__status" role="status">
      Reduced motion is enabled; video is paused. Press Play to start. / 已启用减少动效，视频已暂停。请按“播放”开始。
    </p>
    <p v-else-if="playbackError" class="yg-intro-video__status" role="alert">
      The video could not be played. Try again. / 视频播放失败，请重试。
    </p>
  </div>
</template>

<style scoped>
.yg-intro-video {
  position: relative;
  width: 100%;
  max-width: 100%;
  overflow: hidden;
  aspect-ratio: 16 / 9;
  background: var(--yg-bg-surface-sunken);
  border: 1px solid var(--yg-border-default);
  border-radius: var(--yg-radius-lg);
  box-shadow: var(--yg-shadow-md);
}

.yg-intro-video__media {
  display: block;
  width: 100%;
  height: 100%;
  object-fit: cover;
  background: var(--yg-bg-surface-sunken);
}

.yg-intro-video__play,
.yg-intro-video__sound {
  position: absolute;
  z-index: 1;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  min-height: var(--yg-control-height-lg);
  padding: var(--yg-space-2) var(--yg-space-4);
  color: var(--yg-color-on-primary);
  font: var(--yg-font-weight-semibold) var(--yg-font-size-md) / var(--yg-line-height-snug)
    var(--yg-font-sans);
  background: var(--yg-color-primary-strong);
  border: 1px solid var(--yg-color-primary-strong);
  border-radius: var(--yg-radius-md);
  cursor: pointer;
  transition:
    background-color var(--yg-dur-base) var(--yg-ease-out),
    border-color var(--yg-dur-base) var(--yg-ease-out),
    transform var(--yg-dur-fast) var(--yg-ease-out);
}

.yg-intro-video__play {
  top: 50%;
  left: 50%;
  gap: var(--yg-space-2);
  transform: translate(-50%, -50%);
}

.yg-intro-video__sound {
  right: var(--yg-space-3);
  bottom: var(--yg-space-3);
  min-width: var(--yg-control-height-lg);
  padding-inline: var(--yg-space-3);
}

.yg-intro-video__play:hover,
.yg-intro-video__sound:hover {
  background: var(--yg-color-primary-strong-hover);
  border-color: var(--yg-color-primary-strong-hover);
}

.yg-intro-video__play:active,
.yg-intro-video__sound:active {
  background: var(--yg-color-primary-strong-active);
  border-color: var(--yg-color-primary-strong-active);
}

.yg-intro-video__play:active {
  transform: translate(-50%, calc(-50% + 1px));
}

.yg-intro-video__play:focus-visible,
.yg-intro-video__sound:focus-visible {
  outline: none;
  box-shadow: var(--yg-focus-ring);
}

.yg-intro-video__play-icon {
  font-size: var(--yg-font-size-lg);
  line-height: 1;
}

.yg-intro-video__status {
  position: absolute;
  right: var(--yg-space-3);
  bottom: calc(var(--yg-control-height-lg) + var(--yg-space-6));
  left: var(--yg-space-3);
  margin: 0;
  padding: var(--yg-space-2) var(--yg-space-3);
  color: var(--yg-text-primary);
  font: var(--yg-font-weight-medium) var(--yg-font-size-sm) / var(--yg-line-height-normal)
    var(--yg-font-sans);
  text-align: center;
  background: var(--yg-bg-surface);
  border: 1px solid var(--yg-border-default);
  border-radius: var(--yg-radius-sm);
  box-shadow: var(--yg-shadow-sm);
}

@media (max-width: 480px) {
  .yg-intro-video__sound {
    right: var(--yg-space-2);
    bottom: var(--yg-space-2);
  }
}

@media (prefers-reduced-motion: reduce) {
  .yg-intro-video__play,
  .yg-intro-video__sound {
    transition: none;
  }
}
</style>
