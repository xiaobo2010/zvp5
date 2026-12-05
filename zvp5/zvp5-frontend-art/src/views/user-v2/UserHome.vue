<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { useStorage } from '@vueuse/core'
import { RouterLink } from 'vue-router'
import { useUserStore } from '@/stores/user'
import {
  ART_PIECES,
  getArtPiece,
  getArtProgress,
  artPixelOrder,
  createArtFrame,
  stableHash
} from '@/utils/artHome'
import type { ArtProgress } from '@/utils/artHome'
import { useI18n } from 'vue-i18n'

const user = useUserStore()
const { t } = useI18n()
const canvas = ref<HTMLCanvasElement | null>(null)
const imageFailed = ref(false)
const fullFrame = useStorage('zv.art.full-frame', false)
const busy = ref(false)
const status = ref('')
const seed = computed(() => (user.isLogin ? stableHash(user._id || String(user.id)) : 20261125))
const artwork = computed(() =>
  user.isLogin ? getArtPiece(user._id || String(user.id)) : ART_PIECES[1]!
)
const progress = computed<ArtProgress[]>(() =>
  user.isLogin
    ? getArtProgress(user.time)
    : [
        { key: 'on', label: t('activity.mode.on-campus.name'), value: 16, target: 25, ratio: 0.64 },
        { key: 'off', label: t('activity.mode.off-campus.name'), value: 8, target: 15, ratio: 0.53 },
        {
          key: 'social',
          label: t('activity.mode.social-practice.name'),
          value: 9,
          target: 18,
          ratio: 0.5
        }
      ]
)
const percent = (value: number) => `${Math.round(value * 100)}%`
const totalHours = computed(() =>
  (
    Number(user.time.onCampus || 0) +
    Number(user.time.offCampus || 0) +
    Number(user.time.socialPractice || 0)
  ).toLocaleString('zh-CN', { maximumFractionDigits: 1 })
)
const MAX_CANVAS_EDGE = 1600
let picture: HTMLImageElement | null = null
let source: ImageData | null = null
let displayed: ImageData | null = null
let sequence = 0
let alive = false

function draw() {
  if (displayed) canvas.value?.getContext('2d')?.putImageData(displayed, 0, 0)
}
function render() {
  if (!source) return
  const order = artPixelOrder(source.width, source.height, seed.value)
  const frame = createArtFrame(source.data, order, progress.value)
  displayed = new ImageData(frame.pixels, source.width, source.height)
  draw()
}
function loadArtwork() {
  const ticket = ++sequence
  source = displayed = null
  if (picture) picture.onload = picture.onerror = null
  const image = new Image()
  picture = image
  image.crossOrigin = 'anonymous'
  image.decoding = 'async'
  image.onload = () => {
    const target = canvas.value
    const ctx = target?.getContext('2d')
    if (!alive || ticket !== sequence || !target || !ctx) return
    // Keep gallery sources at their native resolution where possible. The old
    // 768px cap upscaled every artwork to a full-screen canvas and made all
    // details visibly soft; 1600px still protects future oversized sources.
    const scale = Math.min(1, MAX_CANVAS_EDGE / Math.max(image.naturalWidth, image.naturalHeight))
    target.width = Math.max(1, Math.round(image.naturalWidth * scale))
    target.height = Math.max(1, Math.round(image.naturalHeight * scale))
    ctx.imageSmoothingEnabled = true
    ctx.imageSmoothingQuality = 'high'
    ctx.drawImage(image, 0, 0, target.width, target.height)
    try {
      source = ctx.getImageData(0, 0, target.width, target.height)
      imageFailed.value = false
      render()
    } catch {
      imageFailed.value = true
    }
  }
  image.onerror = () => {
    if (ticket === sequence) imageFailed.value = true
  }
  image.src = artwork.value.src
}
async function refresh() {
  if (busy.value || !user.isLogin) return
  busy.value = true
  status.value = ''
  try {
    await user.getUserActivityTime()
    status.value = t('home.art.updated')
  } catch {
    status.value = t('home.art.updateFailed')
  } finally {
    busy.value = false
  }
}
watch(() => artwork.value.src, loadArtwork)
watch([progress, seed], render)
onMounted(() => {
  alive = true
  loadArtwork()
  if (user.isLogin)
    void user.getUserActivityTime().catch(() => {
      status.value = t('home.art.loadFailed')
    })
})
onBeforeUnmount(() => {
  alive = false
  sequence++
  if (picture) {
    picture.onload = null
    picture.onerror = null
  }
})
</script>

<template>
  <main class="art-home" :class="{ 'art-home--full': fullFrame }">
    <div class="art-stage" :aria-label="t('home.art.stageAria')">
      <canvas
        ref="canvas"
        class="art-stage__canvas"
        :class="{ 'art-stage__canvas--failed': imageFailed }"
        role="img"
        :aria-label="
          t('home.art.stageSummary', {
            summary: progress.map((item) => `${item.label}${percent(item.ratio)}`).join('，')
          })
        "
      />
      <div v-if="imageFailed" class="art-stage__fallback">{{ t('home.art.imageFailed') }}</div>
    </div>
    <header class="art-topline">
      <RouterLink class="art-wordmark" to="/" :aria-label="t('home.art.homeAria')">
        ZV <i>·</i> ART
      </RouterLink>
      <span class="art-topline__edition">VOLUNTEER · IN PROGRESS</span>
      <div class="art-topline__links">
        <RouterLink v-if="user.isLogin" to="/activities">{{ t('home.art.activities') }}</RouterLink>
        <RouterLink v-if="user.isLogin" to="/me">{{ t('home.art.profile') }}</RouterLink>
        <RouterLink v-if="user.isLogin" to="/notifications">
          {{ t('home.art.notifications') }}
        </RouterLink>
        <RouterLink
          v-if="user.position.some((role) => ['admin', 'department', 'secretary'].includes(role))"
          to="/manage"
          >{{ t('home.art.manage') }}</RouterLink
        >
        <RouterLink v-if="!user.isLogin" to="/user/login">{{ t('home.art.login') }}</RouterLink>
      </div>
    </header>
    <section class="art-caption" aria-live="polite">
      <p v-if="!user.isLogin" class="art-caption__guest">
        {{ t('home.art.guestCaption') }}
      </p>
      <p v-else class="art-caption__guest">
        {{ t('home.art.totalHours', { name: user.name, hours: totalHours }) }}
      </p>
    </section>
    <aside
      class="art-progress"
      :aria-label="user.isLogin ? t('home.art.progressAria') : t('home.art.exampleProgress')"
    >
      <div
        v-for="(item, index) in progress"
        :key="item.key"
        class="art-progress__item"
        :class="`art-progress__item--${item.key}`"
        :style="{ '--item': index }"
      >
        <span class="art-progress__swatch" aria-hidden="true"></span
        ><span class="art-progress__label">{{ item.label }}</span>
        <span class="art-progress__bar" aria-hidden="true"
          ><i :style="{ width: percent(item.ratio) }"></i></span
        ><span class="art-progress__number">{{ percent(item.ratio) }}</span>
      </div>
      <p v-if="user.isLogin" class="art-progress__hours">
        {{ progress.map((item) => `${item.value}/${item.target}h`).join('　') }}
      </p>
    </aside>
    <footer class="art-controls">
      <button
        type="button"
        class="art-control"
        :aria-pressed="fullFrame"
        @click="fullFrame = !fullFrame"
      >
        {{ fullFrame ? t('home.art.fullFrame') : t('home.art.fitFrame') }}
      </button>
      <button
        v-if="user.isLogin"
        type="button"
        class="art-control"
        :disabled="busy"
        @click="refresh"
      >
        {{ busy ? t('home.art.refreshing') : t('home.art.refresh') }}
      </button>
      <span v-if="status" role="status" class="art-status">{{ status }}</span>
      <span class="art-controls__credit">{{ t('home.art.credit') }}</span>
    </footer>
  </main>
</template>
