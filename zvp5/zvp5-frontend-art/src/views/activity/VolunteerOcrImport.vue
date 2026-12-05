<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import { useI18n } from 'vue-i18n'
import { ElButton } from 'element-plus/es/components/button/index.mjs'
import { ElCheckbox } from 'element-plus/es/components/checkbox/index.mjs'
import { ElDialog } from 'element-plus/es/components/dialog/index.mjs'
import { ElInput } from 'element-plus/es/components/input/index.mjs'
import { ElMessage } from 'element-plus/es/components/message/index.mjs'
import { ElOption } from 'element-plus/es/components/select/index.mjs'
import { ElSelect } from 'element-plus/es/components/select/index.mjs'
import { Refresh } from '@element-plus/icons-vue'
import { useUserStore } from '@/stores/user'
import { resolveErrorMessage } from '@/utils/errorMessage'
import {
  parseVolunteerSheet,
  recognizeAttachment,
  type OcrVolunteerLine,
  type OcrVolunteerResponse,
  type OcrVolunteerRow,
  type VolunteerOcrProgress,
  type VolunteerOcrRaw
} from '@/api/volunteer'

import { aiErrorCodeOf, aiErrorCopy } from '@/api/ai/errors'
import { listOcrEngines } from '@/api/ai/engines'
import { getBytes } from '@/api/attachment/read'
import { parseOcrText } from '@/utils/ocrText'
import { normalizeOcrBox, type OcrBoxRect } from '@/utils/ocrBox'
import { DEVICE_UNLOCK_REASON, deviceLocked, ensureDeviceUnlock } from '@/plugins/device-unlock'
import { clearTemporaryToken, temporaryToken } from '@/plugins/short-token'

const props = defineProps<{ remaining: number; disabled?: boolean }>()
const emit = defineEmits<{ rows: [OcrVolunteerRow[]]; busy: [boolean] }>()
const userStore = useUserStore()
const { t } = useI18n()
interface OcrReviewLine {
  key: number
  text: string
  confidence: number | null
  box: OcrBoxRect | null
  selected: boolean
}

const ocrEngine = ref('')
const ocrEngineOptions = ref<Array<{ value: string; label: string }>>([])
const ocrReviewVisible = ref(false)
const ocrReviewLines = ref<OcrReviewLine[]>([])
const ocrReviewImageUrl = ref('')
const ocrReviewImageSize = ref({ width: 0, height: 0 })
const ocrReviewImageFailed = ref(false)
const ocrReviewAttachmentOid = ref('')
const ocrReviewEngine = ref('')
const ocrReviewConfidence = ref<number | undefined>(undefined)
const ocrReviewWarnings = ref<string[]>([])
const ocrReviewLoading = ref(false)
const ocrInput = ref<HTMLInputElement | null>(null)
const ocrLoading = ref(false)
const ocrStage = ref('')
let ocrVerificationToken = ''
let ocrImageObjectUrl = ''
let ocrLineSeq = 0
let disposed = false
const ocrReviewHasBox = computed(() => ocrReviewLines.value.some((line) => line.box))
const ocrReviewSelectedCount = computed(
  () => ocrReviewLines.value.filter((line) => line.selected).length
)
// 勾选的行按原顺序拼回纯文本，再走一遍和手动粘贴完全相同的解析器：
// 弹窗里看到的预览就是「填入后表格会出现什么」。
const ocrReviewText = computed(() =>
  ocrReviewLines.value
    .filter((line) => line.selected)
    .map((line) => line.text)
    .join('\n')
)
const ocrReviewRows = computed(() => parseOcrText(ocrReviewText.value))
const ocrReviewOverLimit = computed(() => ocrReviewRows.value.length > props.remaining)
const ocrReviewCanApply = computed(
  () => ocrReviewRows.value.length > 0 && !ocrReviewOverLimit.value
)
const ocrReviewEngineLabel = computed(() => {
  if (!ocrReviewEngine.value) return ''
  return (
    ocrEngineOptions.value.find((option) => option.value === ocrReviewEngine.value)?.label ??
    ocrReviewEngine.value
  )
})

function modeLabel(mode: string): string {
  return t(`activity.mode.${mode}.name`, mode)
}

// OCR 属于 AI 操作，必须先用当前账号密码换一张 5 分钟、purpose=verify 的短时
// 凭证；平板还要先解锁媒体库（同一套临时凭证），这里复用避免连弹两次密码框。
async function acquireOcrProof(): Promise<string> {
  const proof = deviceLocked()
    ? await ensureDeviceUnlock({ reason: DEVICE_UNLOCK_REASON })
    : await temporaryToken(
        String(userStore._id || userStore.id),
        t('activity.register.ocrVerifyReason')
      )
  if (!proof) throw new Error(t('activity.register.noVerificationToken'))
  return proof
}

async function triggerOcr() {
  emit('busy', true)
  try {
    ocrVerificationToken = await acquireOcrProof()
    ocrInput.value?.click()
  } catch {
    ocrVerificationToken = ''
    ElMessage({
      message: t('activity.register.ocrVerifyCancelled'),
      type: 'warning',
      plain: true,
      grouping: true
    })
  } finally {
    emit('busy', false)
  }
}

function describeOcrProgress(progress: VolunteerOcrProgress): string {
  if (progress.stage === 'uploading') {
    return progress.progress === undefined
      ? t('activity.register.uploadingImage')
      : `${t('activity.register.uploadingImage')} ${progress.progress}%`
  }
  if (progress.stage === 'queued') return t('activity.register.ocrQueued')
  if (progress.status === 'processing') return t('activity.register.ocrRecognizing')
  return t('activity.register.waitingOcr')
}

async function onOcrFile(event: Event) {
  const input = event.target as HTMLInputElement
  const file = input.files?.[0]
  if (!file) return
  emit('busy', true)
  ocrLoading.value = true
    ocrStage.value = t('activity.register.preparingUpload')
  try {
    if (!ocrVerificationToken) throw new Error(t('activity.register.reverifyOcr'))
    const verificationToken = ocrVerificationToken
    ocrVerificationToken = ''
    const result = await parseVolunteerSheet(
      file,
      verificationToken,
      (progress) => {
        ocrStage.value = describeOcrProgress(progress)
      },
      ocrEngine.value || undefined
    )
    if (!disposed) openOcrReview(result)
  } catch (error) {
    const code = aiErrorCodeOf(error)
    if (code) {
      const copy = aiErrorCopy(code, t)
      ElMessage.error(`${copy.title}：${copy.hint}`)
    } else {
      ElMessage.error(resolveErrorMessage(error, 'activity.register.ocrReviewRerunFailed'))
    }
  } finally {
    emit('busy', false)
    ocrLoading.value = false
    ocrStage.value = ''
    input.value = ''
  }
}

// 引擎清单只用于选择：403（无权限）或网络失败时静默隐藏下拉，页面只留「自动」。
async function loadOcrEngines() {
  try {
    const engines = await listOcrEngines()
    const options = new Map<string, string>()
    for (const engine of engines) {
      if (!engine.enabled || options.has(engine.kind)) continue
      options.set(engine.kind, engine.name || engine.kind)
    }
    ocrEngineOptions.value = [...options.entries()].map(([value, label]) => ({ value, label }))
  } catch {
    ocrEngineOptions.value = []
  }
}

function toOcrReviewLines(lines: OcrVolunteerLine[]): OcrReviewLine[] {
  return lines.map((line) => ({
    key: (ocrLineSeq += 1),
    text: line.text,
    confidence: line.confidence ?? null,
    box: normalizeOcrBox(line.box),
    selected: true
  }))
}

function openOcrReview(result: OcrVolunteerResponse) {
  ocrReviewLines.value = toOcrReviewLines(result.lines)
  ocrReviewEngine.value = result.engine ?? ''
  ocrReviewConfidence.value = result.confidence
  ocrReviewWarnings.value = result.warnings ?? []
  ocrReviewAttachmentOid.value = result.attachmentOid ?? ''
  ocrReviewVisible.value = true
  void loadOcrReviewImage(ocrReviewAttachmentOid.value)
}

function releaseOcrImage() {
  if (ocrImageObjectUrl) {
    URL.revokeObjectURL(ocrImageObjectUrl)
    ocrImageObjectUrl = ''
  }
  ocrReviewImageUrl.value = ''
  ocrReviewImageSize.value = { width: 0, height: 0 }
}

async function loadOcrReviewImage(oid: string) {
  releaseOcrImage()
  ocrReviewImageFailed.value = false
  if (!oid) {
    ocrReviewImageFailed.value = true
    return
  }
  try {
    const blob = await getBytes(oid)
    if (ocrReviewAttachmentOid.value !== oid) return
    ocrImageObjectUrl = URL.createObjectURL(blob)
    ocrReviewImageUrl.value = ocrImageObjectUrl
  } catch {
    if (ocrReviewAttachmentOid.value === oid) ocrReviewImageFailed.value = true
  }
}

function onOcrReviewImageLoad(event: Event) {
  const image = event.target as HTMLImageElement
  ocrReviewImageSize.value = { width: image.naturalWidth, height: image.naturalHeight }
}

// 坐标按原图尺寸换算成百分比：图片缩放后框仍然贴在字上。
function ocrBoxStyle(box: OcrBoxRect): Record<string, string> {
  const { width, height } = ocrReviewImageSize.value
  if (!width || !height) return {}
  const left = Math.max(0, Math.min(box.left, width))
  const top = Math.max(0, Math.min(box.top, height))
  const right = Math.min(width, Math.max(box.left + box.width, 0))
  const bottom = Math.min(height, Math.max(box.top + box.height, 0))
  return {
    left: `${(left / width) * 100}%`,
    top: `${(top / height) * 100}%`,
    width: `${(Math.max(0, right - left) / width) * 100}%`,
    height: `${(Math.max(0, bottom - top) / height) * 100}%`
  }
}

function toggleOcrReviewLine(index: number) {
  const line = ocrReviewLines.value[index]
  if (line) line.selected = !line.selected
}

function setAllOcrReviewLines(selected: boolean) {
  for (const line of ocrReviewLines.value) line.selected = selected
}

function closeOcrReview() {
  ocrReviewVisible.value = false
}

function resetOcrReview() {
  ocrReviewLines.value = []
  ocrReviewWarnings.value = []
  ocrReviewConfidence.value = undefined
  ocrReviewEngine.value = ''
  ocrReviewAttachmentOid.value = ''
  ocrReviewImageFailed.value = false
  releaseOcrImage()
}

function ocrVerificationRejected(error: unknown): boolean {
  const status =
    (error as { status?: unknown })?.status ??
    (error as { response?: { status?: unknown } })?.response?.status
  return status === 401 || status === 403
}

// 换引擎重识别：附件 oid 不变，只重新入队 + 轮询。凭证被否时清缓存重取一次，
// 再失败就停手——继续重试只会把用户困在密码框里。
async function rerunOcrReview() {
  const oid = ocrReviewAttachmentOid.value
  if (!oid || ocrReviewLoading.value) return
  ocrReviewLoading.value = true
    ocrStage.value = t('activity.register.preparingRerun')
  const reportProgress = (progress: VolunteerOcrProgress) => {
    ocrStage.value = describeOcrProgress(progress)
  }
  try {
    let proof = await acquireOcrProof()
    let raw: VolunteerOcrRaw
    try {
      raw = await recognizeAttachment(oid, proof, ocrEngine.value || undefined, reportProgress)
    } catch (error) {
      if (!ocrVerificationRejected(error)) throw error
      clearTemporaryToken(String(userStore._id || userStore.id))
      proof = await acquireOcrProof()
      raw = await recognizeAttachment(oid, proof, ocrEngine.value || undefined, reportProgress)
    }
    ocrReviewLines.value = toOcrReviewLines(raw.lines)
    ocrReviewEngine.value = raw.engine ?? ''
    ocrReviewConfidence.value = raw.confidence
    ocrReviewWarnings.value = []
    if (!raw.lines.length) {
      ElMessage.warning(t('activity.register.ocrReviewNoText'))
    }
  } catch (error) {
    const code = aiErrorCodeOf(error)
    if (code) {
      const copy = aiErrorCopy(code, t)
      ElMessage.error(`${copy.title}：${copy.hint}`)
    } else {
      ElMessage.error(
        t('activity.register.ocrReviewRerunFailed', {
          reason: resolveErrorMessage(error)
        })
      )
    }
  } finally {
    ocrReviewLoading.value = false
    ocrStage.value = ''
  }
}

function confirmOcrReview() {
  if (!ocrReviewCanApply.value || props.disabled) return
  emit('rows', ocrReviewRows.value)
  closeOcrReview()
}
onMounted(loadOcrEngines)
onBeforeUnmount(() => {
  disposed = true
  resetOcrReview()
})
</script>
<template>
  <ElButton :disabled="disabled || remaining <= 0" :loading="ocrLoading" @click="triggerOcr">
    {{ t('activity.register.ocrAction') }}
  </ElButton>
  <input
    ref="ocrInput"
    type="file"
    accept="image/jpeg,image/png,image/webp"
    hidden
    @change="onOcrFile"
  />
  <span v-if="ocrLoading" role="status">{{ ocrStage }}</span>
  <!-- OCR 结果确认：左侧图片框选校对，右侧逐行改文字，底部是解析预览 -->
  <ElDialog
    v-model="ocrReviewVisible"
    append-to-body
    width="min(1100px, 96vw)"
    top="6vh"
    destroy-on-close
    :close-on-click-modal="false"
    :title="t('activity.register.ocrReviewTitle')"
    @closed="resetOcrReview"
  >
    <div class="ocr-review">
      <div class="ocr-review__head">
        <span v-if="ocrReviewEngine" class="ocr-review__meta">
          {{ t('ai.ocr.engine') }}：{{ ocrReviewEngineLabel }}
        </span>
        <span
          v-if="ocrReviewConfidence !== undefined"
          class="ocr-review__meta"
          :class="{ 'is-low': ocrReviewConfidence > 0 && ocrReviewConfidence < 0.6 }"
        >
          {{ t('ai.ocr.confidence') }}：{{ Math.round(ocrReviewConfidence * 100) }}%
        </span>
        <span class="ocr-review__meta">
          {{ t('activity.register.ocrReviewSelected', { count: ocrReviewSelectedCount }) }}
        </span>
        <span class="ocr-review__spacer" />
        <ElSelect
          v-model="ocrEngine"
          class="ocr-review__engine"
          size="small"
          :disabled="ocrReviewLoading"
          :aria-label="t('activity.register.ocrEngineLabel')"
        >
          <ElOption :label="t('activity.register.ocrAutoOption')" value="" />
          <ElOption
            v-for="engine in ocrEngineOptions"
            :key="engine.value"
            :label="engine.label"
            :value="engine.value"
          />
        </ElSelect>
        <ElButton size="small" :icon="Refresh" :loading="ocrReviewLoading" @click="rerunOcrReview">
          {{ t('activity.register.ocrReviewRerun') }}
        </ElButton>
      </div>
      <p v-if="ocrReviewLoading && ocrStage" class="ocr-review__stage" role="status">
        {{ ocrStage }}
      </p>

      <div class="ocr-review__body">
        <section class="ocr-review__pane">
          <div class="ocr-review__pane-title">
            {{ t('activity.register.ocrReviewImageTitle') }}
          </div>
          <div v-if="ocrReviewImageUrl" class="ocr-canvas">
            <div class="ocr-canvas__frame">
              <img
                :src="ocrReviewImageUrl"
                class="ocr-canvas__img"
                :alt="t('activity.register.ocrReviewImageAlt')"
                @load="onOcrReviewImageLoad"
              />
              <div v-if="ocrReviewImageSize.width" class="ocr-canvas__overlay">
                <button
                  v-for="(line, index) in ocrReviewLines"
                  v-show="line.box"
                  :key="line.key"
                  type="button"
                  class="ocr-box"
                  :class="{ 'is-selected': line.selected }"
                  :style="line.box ? ocrBoxStyle(line.box) : undefined"
                  :title="line.text"
                  :aria-label="line.text"
                  :aria-pressed="line.selected"
                  @click="toggleOcrReviewLine(index)"
                />
              </div>
            </div>
          </div>
          <p v-else-if="ocrReviewImageFailed" class="ocr-review__hint">
            {{ t('activity.register.ocrReviewImageFailed') }}
          </p>
          <p v-else class="ocr-review__hint">
            {{ t('activity.register.ocrReviewImageLoading') }}
          </p>
          <p v-if="!ocrReviewHasBox" class="ocr-review__hint">
            {{ t('activity.register.ocrReviewNoBox') }}
          </p>
        </section>

        <section class="ocr-review__pane">
          <div class="ocr-review__pane-title">
            {{ t('activity.register.ocrReviewLinesTitle') }}
            <span class="ocr-review__count">{{ ocrReviewLines.length }}</span>
            <span class="ocr-review__spacer" />
            <ElButton text size="small" @click="setAllOcrReviewLines(true)">
              {{ t('activity.register.ocrReviewSelectAll') }}
            </ElButton>
            <ElButton text size="small" @click="setAllOcrReviewLines(false)">
              {{ t('activity.register.ocrReviewClearAll') }}
            </ElButton>
          </div>
          <div class="ocr-line-list">
            <div
              v-for="line in ocrReviewLines"
              :key="line.key"
              class="ocr-line"
              :class="{ 'is-excluded': !line.selected }"
            >
              <ElCheckbox v-model="line.selected" />
              <ElInput v-model="line.text" size="small" class="ocr-line__input" />
              <span v-if="line.confidence !== null && line.confidence < 0.6" class="ocr-line__low">
                {{ Math.round(line.confidence * 100) }}%
              </span>
            </div>
            <p v-if="!ocrReviewLines.length" class="ocr-review__hint">
              {{ t('activity.register.ocrReviewNoText') }}
            </p>
          </div>
        </section>
      </div>

      <section class="ocr-review__preview">
        <div class="ocr-review__pane-title">
          {{ t('activity.register.ocrReviewPreviewTitle') }}
        </div>
        <ul v-if="ocrReviewWarnings.length" class="ocr-review__warnings">
          <li v-for="warning in ocrReviewWarnings" :key="warning">{{ warning }}</li>
        </ul>
        <p v-if="ocrReviewOverLimit" class="ocr-review__warn">
          {{ t('activity.register.rowLimitReached', { limit: remaining }) }}
        </p>
        <p v-else-if="!ocrReviewCanApply" class="ocr-review__hint">
          {{ t('activity.register.ocrReviewEmpty') }}
        </p>
        <div v-if="ocrReviewRows.length" class="ocr-review__table-wrap">
          <table class="ocr-review__table">
            <thead>
              <tr>
                <th class="is-num">#</th>
                <th>{{ t('activity.register.overwriteColStudentId') }}</th>
                <th>{{ t('activity.register.overwriteColName') }}</th>
                <th class="is-num">{{ t('activity.register.columnDurationShort') }}</th>
                <th>{{ t('activity.register.columnModeShort') }}</th>
                <th>{{ t('activity.register.columnNoteShort') }}</th>
              </tr>
            </thead>
            <tbody>
              <tr v-for="(row, index) in ocrReviewRows" :key="index">
                <td class="is-num">{{ index + 1 }}</td>
                <td class="is-num">{{ row.studentId || '—' }}</td>
                <td>{{ row.name || '—' }}</td>
                <td class="is-num">{{ row.duration ?? '—' }}</td>
                <td>{{ row.mode ? modeLabel(row.mode) : '—' }}</td>
                <td>{{ row.note || '—' }}</td>
              </tr>
            </tbody>
          </table>
        </div>
      </section>
    </div>
    <template #footer>
      <ElButton @click="closeOcrReview">
        {{ t('activity.register.cancelAction') }}
      </ElButton>
      <ElButton
        type="primary"
        :disabled="!ocrReviewCanApply || ocrReviewLoading"
        @click="confirmOcrReview"
      >
        {{ t('activity.register.ocrReviewApply') }}
      </ElButton>
    </template>
  </ElDialog>
</template>
<style scoped>
/* OCR 结果确认弹窗：左图右字、底部预览 */
.ocr-review {
  display: flex;
  flex-direction: column;
  gap: var(--yg-space-3);
}

.ocr-review__head {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: var(--yg-space-3);
  color: var(--yg-text-secondary);
  font-size: var(--yg-font-size-sm);
}

.ocr-review__meta {
  display: inline-flex;
  align-items: center;
  gap: var(--yg-space-1);
  font-variant-numeric: tabular-nums;
}

.ocr-review__meta.is-low {
  color: var(--yg-text-warning);
}

.ocr-review__spacer {
  flex: 1 1 var(--yg-space-4);
}

.ocr-review__engine {
  width: 10rem;
}

.ocr-review__stage {
  margin: 0;
  color: var(--yg-text-secondary);
  font-size: var(--yg-font-size-xs);
}

.ocr-review__body {
  display: grid;
  grid-template-columns: minmax(0, 1.4fr) minmax(0, 1fr);
  gap: var(--yg-space-3);
  align-items: start;
}

.ocr-review__pane {
  display: flex;
  min-width: 0;
  flex-direction: column;
  gap: var(--yg-space-2);
  padding: var(--yg-space-2);
  border: 1px solid var(--yg-border-subtle);
  border-radius: var(--yg-radius-md);
  background: var(--yg-bg-surface-sunken);
}

.ocr-review__pane-title {
  display: flex;
  align-items: center;
  gap: var(--yg-space-2);
  color: var(--yg-text-tertiary);
  font-size: var(--yg-font-size-xs);
  font-weight: var(--yg-font-weight-medium);
}

.ocr-review__count {
  color: var(--yg-text-secondary);
  font-variant-numeric: tabular-nums;
}

.ocr-canvas {
  position: relative;
  max-height: 26rem;
  overflow: auto;
  border-radius: var(--yg-radius-sm);
  background: var(--yg-bg-surface-raised);
}

.ocr-canvas__img {
  display: block;
  width: 100%;
  height: auto;
}

.ocr-canvas__frame {
  position: relative;
}

.ocr-canvas__overlay {
  position: absolute;
  inset: 0;
  pointer-events: none;
}

.ocr-box {
  position: absolute;
  padding: 0;
  border: 2px solid var(--yg-color-primary);
  border-radius: 2px;
  background: var(--yg-color-primary-soft);
  cursor: pointer;
  pointer-events: auto;
}

/* 排除的行用虚线与低透明度：一眼能分清「要填」和「不要」 */
.ocr-box:not(.is-selected) {
  border-style: dashed;
  border-color: var(--yg-text-tertiary);
  background: transparent;
  opacity: 0.35;
}

.ocr-box:focus-visible {
  outline: none;
  box-shadow: var(--yg-focus-ring);
}

.ocr-line-list {
  display: flex;
  min-height: 4rem;
  max-height: 26rem;
  flex-direction: column;
  gap: var(--yg-space-1);
  overflow: auto;
}

.ocr-line {
  display: flex;
  align-items: center;
  gap: var(--yg-space-2);
}

.ocr-line.is-excluded {
  opacity: 0.5;
}

.ocr-line__input {
  flex: 1 1 auto;
  min-width: 0;
}

.ocr-line__low {
  color: var(--yg-text-warning);
  font-size: var(--yg-font-size-xs);
  font-variant-numeric: tabular-nums;
}

.ocr-review__preview {
  display: flex;
  flex-direction: column;
  gap: var(--yg-space-2);
  padding-top: var(--yg-space-3);
  border-top: 1px solid var(--yg-border-subtle);
}

.ocr-review__warnings {
  margin: 0;
  padding-left: var(--yg-space-4);
  color: var(--yg-text-warning);
  font-size: var(--yg-font-size-sm);
}

.ocr-review__hint {
  margin: 0;
  color: var(--yg-text-tertiary);
  font-size: var(--yg-font-size-sm);
  line-height: var(--yg-line-height-normal);
}

.ocr-review__warn {
  margin: 0;
  padding: var(--yg-space-2) var(--yg-space-3);
  border-radius: var(--yg-radius-md);
  background: var(--yg-color-warning-soft);
  color: var(--yg-text-warning);
  font-size: var(--yg-font-size-sm);
}

.ocr-review__table-wrap {
  max-height: 12rem;
  overflow: auto;
  border: 1px solid var(--yg-border-subtle);
  border-radius: var(--yg-radius-md);
}

.ocr-review__table {
  width: 100%;
  border-collapse: separate;
  border-spacing: 0;
  font-size: var(--yg-font-size-sm);
}

.ocr-review__table th {
  position: sticky;
  top: 0;
  z-index: var(--yg-z-sticky);
  padding: var(--yg-space-2);
  background: var(--yg-bg-surface-sunken);
  color: var(--yg-text-tertiary);
  font-weight: var(--yg-font-weight-medium);
  text-align: left;
  white-space: nowrap;
}

.ocr-review__table td {
  padding: var(--yg-space-2);
  border-bottom: 1px solid var(--yg-border-subtle);
  color: var(--yg-text-primary);
}

.ocr-review__table .is-num {
  text-align: right;
  font-variant-numeric: tabular-nums;
}
@media (max-width: 720px) {
  .ocr-review__body {
    grid-template-columns: 1fr;
  }
}
</style>
