<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, reactive, ref, toRefs, watch } from 'vue'
import { ElButton } from 'element-plus/es/components/button/index.mjs'
import { ElDialog } from 'element-plus/es/components/dialog/index.mjs'
import { ElIcon } from 'element-plus/es/components/icon/index.mjs'
import { DataAnalysis, Refresh } from '@element-plus/icons-vue'
import { useI18n } from 'vue-i18n'
import { useUserStore } from '@/stores/user'
import { ZDetailedAnalysis } from '@/components'
import api from '@/api'
import type { UserActivityTimeSums } from '@/../types'

/*
 * Phi HUD 时长面板：替换首页的 ZUserTimeJudge 圆环。
 * 业务口径与 ZUserTimeJudge 保持一致：
 *  - 数据源 api.user.time.read（本人 / secretary 及以上可读，后端为准）
 *  - 互补折算：校外 += round((校内 - 25) / 3)，校内 += round((校外 - 15) / 2)
 *  - 标准：校内 25 / 校外 15 / 社会实践 18
 *  - 总记录 = 三项原始值相加（不含折算）
 */

const props = withDefaults(
  defineProps<{
    user: string
    onCampus?: number
    offCampus?: number
    socialPractice?: number
  }>(),
  {
    onCampus: 0,
    offCampus: 0,
    socialPractice: 0
  }
)

const { user, onCampus, offCampus, socialPractice } = toRefs(props)
const userStore = useUserStore()
const { t } = useI18n()

const SEGMENTS = 24
const TWEEN_MS = 640
const STANDARD = { on: 25, off: 15, social: 18 } as const

const base = reactive({
  onCampus: onCampus.value,
  offCampus: offCampus.value,
  socialPractice: socialPractice.value
})

const loading = ref(false)
const loaded = ref(false)
const error = ref('')
const reportPage = ref(false)
const sweepKey = ref(0)

const canRead = computed(
  () =>
    user.value === userStore._id ||
    userStore.position.includes('admin') ||
    userStore.position.includes('department') ||
    userStore.position.includes('secretary')
)

function getDiscount(value: number, threshold: number, rate: number) {
  if (value <= threshold) return 0
  return Math.round((value - threshold) / rate)
}

const bonusOn = computed(() => getDiscount(base.offCampus, 15, 2))
const bonusOff = computed(() => getDiscount(base.onCampus, 25, 3))
const hasBonus = computed(() => bonusOn.value > 0 || bonusOff.value > 0)

const target = computed(() => ({
  on: base.onCampus + bonusOn.value,
  off: base.offCampus + bonusOff.value,
  social: base.socialPractice,
  total: roundTo(base.onCampus + base.offCampus + base.socialPractice, 2)
}))

const sums = computed<UserActivityTimeSums>(() => ({
  'on-campus': base.onCampus,
  'off-campus': base.offCampus,
  'social-practice': base.socialPractice
}))

function roundTo(value: number, digits: number) {
  const factor = 10 ** digits
  return Math.round(value * factor) / factor
}

function decimalsOf(value: number) {
  const text = String(value)
  const dot = text.indexOf('.')
  return dot === -1 ? 0 : Math.min(text.length - dot - 1, 2)
}

/* ---------- 数字缓动：easeOutExpo，0 → 真实值，≤650ms ---------- */
type Key = 'on' | 'off' | 'social' | 'total'
const KEYS: Key[] = ['on', 'off', 'social', 'total']
const shown = reactive<Record<Key, number>>({ on: 0, off: 0, social: 0, total: 0 })
let frame = 0
let from: Record<Key, number> = { on: 0, off: 0, social: 0, total: 0 }
let startedAt = 0

function reducedMotion() {
  return (
    typeof window !== 'undefined' &&
    typeof window.matchMedia === 'function' &&
    window.matchMedia('(prefers-reduced-motion: reduce)').matches
  )
}

function easeOutExpo(x: number) {
  return x >= 1 ? 1 : 1 - 2 ** (-10 * x)
}

function settle() {
  for (const key of KEYS) shown[key] = target.value[key]
}

function step(now: number) {
  const progress = Math.min((now - startedAt) / TWEEN_MS, 1)
  const eased = easeOutExpo(progress)
  for (const key of KEYS) {
    shown[key] = from[key] + (target.value[key] - from[key]) * eased
  }
  if (progress < 1) {
    frame = requestAnimationFrame(step)
    return
  }
  frame = 0
  settle()
}

function animate() {
  if (frame) cancelAnimationFrame(frame)
  frame = 0
  if (reducedMotion() || typeof requestAnimationFrame !== 'function') {
    settle()
    return
  }
  from = { ...shown }
  startedAt = performance.now()
  sweepKey.value += 1
  frame = requestAnimationFrame(step)
}

watch(target, animate, { deep: true })

// 外部（store）刷新时长时同步原始值；本组件请求成功也会写回 store，值相同不会抖动
watch([onCampus, offCampus, socialPractice], ([on, off, social]) => {
  base.onCampus = on
  base.offCampus = off
  base.socialPractice = social
})

onMounted(animate)
onBeforeUnmount(() => {
  if (frame) cancelAnimationFrame(frame)
})

async function getTime() {
  if (!user.value) return
  if (!canRead.value) {
    error.value = t('home.panels.time.noPermission')
    loading.value = false
    loaded.value = true
    return
  }
  loading.value = true
  error.value = ''
  try {
    const result = await api.user.time.read(user.value)
    if (result) {
      base.onCampus = result['on-campus']
      base.offCampus = result['off-campus']
      base.socialPractice = result['social-practice']
      if (user.value === userStore._id) {
        userStore.setTime(result)
      }
    }
    // 值未变化时 target 不会触发，手动刷新也要给一次扫光反馈
    animate()
  } catch {
    error.value = t('home.panels.time.loadFailed')
  } finally {
    loading.value = false
    loaded.value = true
  }
}

void getTime()

/* ---------- 三个 HUD 单元 ---------- */
const cells = computed(() => {
  const items = [
    {
      key: 'on' as const,
      index: '01',
      code: 'ON-CAMPUS',
      name: t('activity.mode.on-campus.name'),
      standard: STANDARD.on,
      real: target.value.on,
      bonus: bonusOn.value
    },
    {
      key: 'off' as const,
      index: '02',
      code: 'OFF-CAMPUS',
      name: t('activity.mode.off-campus.name'),
      standard: STANDARD.off,
      real: target.value.off,
      bonus: bonusOff.value
    },
    {
      key: 'social' as const,
      index: '03',
      code: 'SOCIAL',
      name: t('activity.mode.social-practice.name'),
      standard: STANDARD.social,
      real: target.value.social,
      bonus: 0
    }
  ]
  return items.map((item) => {
    const diff = roundTo(item.real - item.standard, 2)
    const ratio = item.standard ? item.real / item.standard : 0
    const live = item.standard ? shown[item.key] / item.standard : 0
    return {
      ...item,
      display: shown[item.key].toFixed(decimalsOf(item.real)),
      percent: Math.round(ratio * 100),
      lit: Math.max(0, Math.min(SEGMENTS, Math.floor(live * SEGMENTS + 1e-6))),
      over: diff >= 0,
      gapLabel: diff >= 0 ? t('home.panels.time.more') : t('home.panels.time.less'),
      gap: Math.abs(diff).toFixed(diff % 1 === 0 ? 0 : 1)
    }
  })
})

const totalText = computed(() => shown.total.toFixed(decimalsOf(target.value.total)))
// store 里已有缓存时长时直接展示并在原位缓动；只有完全没有数据的首次加载才出骨架
const showSkeleton = computed(() => loading.value && !loaded.value && target.value.total === 0)

/* ---------- 进度条渐变色：低→警示色，高→强调色 ---------- */
function getTickColor(tickIndex: number) {
  // 按整条 24 格插值：低进度只点亮左侧 warn 段，接近达标才出现右侧 accent。
  const progress = (tickIndex - 1) / (SEGMENTS - 1)
  const warnWeight = Math.round((1 - progress) * 100)
  return `color-mix(in srgb, var(--phi-warn) ${warnWeight}%, var(--phi-accent))`
}
</script>

<template>
  <div class="phi-time">
    <ElDialog
      v-model="reportPage"
      fullscreen
      destroy-on-close
      :title="t('home.panels.time.detailTitle')"
    >
      <ZDetailedAnalysis :id="user" mode="on-campus" :sums="sums" />
    </ElDialog>

    <section
      class="phi-time__panel"
      :class="{ 'is-loading': loading }"
      aria-labelledby="phi-time-title"
    >
      <span :key="sweepKey" class="phi-time__sweep" aria-hidden="true"></span>

      <header class="phi-time__head">
        <div class="phi-time__heading">
          <span class="phi-time__tag" aria-hidden="true">TIME // HUD</span>
          <h2 id="phi-time-title" class="phi-time__title">{{ t('home.panels.time.title') }}</h2>
        </div>

        <div class="phi-time__total" aria-live="polite">
          <span class="phi-time__total-label">{{ t('home.panels.time.total') }}</span>
          <span class="phi-time__total-value"> {{ totalText }}<small>H</small> </span>
        </div>

        <div class="phi-time__tools">
          <ElButton
            class="phi-time__tool"
            :aria-label="t('home.panels.time.details')"
            :title="t('home.panels.time.details')"
            @click="reportPage = true"
          >
            <ElIcon><DataAnalysis /></ElIcon>
            <span>{{ t('common.details') }}</span>
          </ElButton>
          <ElButton
            class="phi-time__tool"
            :loading="loading"
            :disabled="loading"
            :aria-label="t('home.panels.time.refresh')"
            :title="t('home.panels.time.refresh')"
            @click="getTime"
          >
            <ElIcon v-if="!loading"><Refresh /></ElIcon>
            <span>{{ t('common.refresh') }}</span>
          </ElButton>
        </div>
      </header>

      <div v-if="error && !loading" class="phi-time__state" role="alert">
        <span class="phi-time__state-code" aria-hidden="true">ERR</span>
        <p>{{ error }}</p>
        <ElButton v-if="canRead" class="phi-time__tool" @click="getTime">
          {{ t('common.reload') }}
        </ElButton>
      </div>

      <div v-else-if="showSkeleton" class="phi-time__grid" aria-busy="true">
        <div v-for="n in 3" :key="n" class="phi-time__cell is-skeleton">
          <span class="phi-time__skel phi-time__skel--sm"></span>
          <span class="phi-time__skel phi-time__skel--lg"></span>
          <span class="phi-time__skel phi-time__skel--bar"></span>
        </div>
      </div>

      <div v-else class="phi-time__grid">
        <article
          v-for="(cell, i) in cells"
          :key="cell.key"
          class="phi-time__cell"
          :class="{ 'is-over': cell.over }"
          :style="{ '--i': i }"
        >
          <div class="phi-time__cell-top">
            <span class="phi-time__index" aria-hidden="true">{{ cell.index }}</span>
            <span class="phi-time__name">
              <b>{{ cell.name }}</b>
              <small aria-hidden="true">{{ cell.code }}</small>
            </span>
            <span v-if="cell.bonus > 0" class="phi-time__bonus">
              {{ t('home.panels.time.computedBonus') }} +{{ cell.bonus }}
            </span>
          </div>

          <p class="phi-time__value">
            <span class="phi-time__num" aria-hidden="true">{{ cell.display }}</span>
            <span class="phi-time__unit" aria-hidden="true">H</span>
            <span
              class="phi-time__gap"
              :class="cell.over ? 'is-over' : 'is-under'"
              aria-hidden="true"
            >
              <span class="phi-time__gap-label">{{ cell.gapLabel }}</span>
              <span class="phi-time__gap-num">{{ cell.gap }}</span>
              <small>H</small>
            </span>
            <span class="phi-time__sr">
              {{
                t('home.panels.time.srSummary', {
                  name: cell.name,
                  real: cell.real,
                  standard: cell.standard,
                  gapLabel: cell.gapLabel,
                  gap: cell.gap
                })
              }}
            </span>
          </p>

          <div
            class="phi-time__ticks"
            role="progressbar"
            :aria-label="t('home.panels.time.completionAria', { name: cell.name })"
            aria-valuemin="0"
            aria-valuemax="100"
            :aria-valuenow="Math.min(cell.percent, 100)"
            :style="{
              '--lit-pct': `${(cell.lit / SEGMENTS) * 100}%`,
              '--edge-color': cell.lit > 0 ? getTickColor(cell.lit) : 'var(--phi-accent)'
            }"
          >
            <i
              v-for="n in SEGMENTS"
              :key="n"
              :class="{ 'is-lit': n <= cell.lit, 'is-major': n % 6 === 0 }"
              :style="{
                '--tick-i': n,
                '--tick-color': n <= cell.lit ? getTickColor(n) : 'var(--phi-tick-off)'
              }"
            ></i>
          </div>

          <dl class="phi-time__meta">
            <div>
              <dt>{{ t('common.standard') }}</dt>
              <dd>{{ cell.standard }}<small>H</small></dd>
            </div>
            <div>
              <dt>{{ t('common.progress') }}</dt>
              <dd>{{ cell.percent }}<small>%</small></dd>
            </div>
          </dl>
        </article>
      </div>

      <p v-if="hasBonus && !error" class="phi-time__note">
        {{ t('home.panels.time.bonusNote') }}
      </p>
    </section>
  </div>
</template>
