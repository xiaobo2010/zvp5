<script setup lang="ts">
import { computed, onBeforeUnmount, ref } from 'vue'
import BubbleFeedback from '@/components/BubbleFeedback.vue'
import {
  proposalMinutesLeft,
  proposalToolLabel,
  summarizeProposal,
  type ProProposalCard
} from '@/api/ai-proposals'
import { resolveProAiErrorCopy } from '@/api/ai-provider'

export interface ProposalConfirmOutcome {
  confirmed: boolean
}

type SubmitHandler = (totpCode?: string) => Promise<void>

const dialog = ref<HTMLDialogElement>()
const card = ref<ProProposalCard | null>(null)
const totpCode = ref('')
const forceTotp = ref(false)
const error = ref('')
const busy = ref(false)
const now = ref(Date.now())

let submitHandler: SubmitHandler | null = null
let finish: ((result: ProposalConfirmOutcome) => void) | undefined
let generation = 0
let tickTimer: ReturnType<typeof setInterval> | null = null

const needsTotp = computed(() => {
  if (forceTotp.value) return true
  if (!card.value) return false
  return card.value.requiresDualAuth && !card.value.dualAuthCached
})

const summary = computed(() => (card.value ? summarizeProposal(card.value) : null))

const minutesLeft = computed(() => {
  if (!card.value) return null
  return proposalMinutesLeft(card.value.expiresAt, now.value)
})

const expired = computed(() => minutesLeft.value === 0)

function stopClock() {
  if (tickTimer) {
    clearInterval(tickTimer)
    tickTimer = null
  }
}

function startClock() {
  stopClock()
  now.value = Date.now()
  // 弹窗打开期间需持续更新有效期：分钟数每秒不变，每 5 秒更新一次即可。
  tickTimer = setInterval(() => {
    now.value = Date.now()
  }, 5_000)
}

const canSubmit = computed(() => {
  if (busy.value || !card.value) return false
  if (minutesLeft.value === 0) return false
  if (needsTotp.value && !/^\d{6}$/.test(totpCode.value.trim())) {
    return false
  }
  return true
})

function close(confirmed = false) {
  generation += 1
  stopClock()
  card.value = null
  totpCode.value = ''
  forceTotp.value = false
  error.value = ''
  busy.value = false
  submitHandler = null
  dialog.value?.close()
  const resolve = finish
  finish = undefined
  resolve?.({ confirmed })
}

function open(targetCard: ProProposalCard, onSubmit: SubmitHandler): Promise<ProposalConfirmOutcome> {
  const el = dialog.value
  if (finish || !el?.isConnected) {
    return Promise.resolve({ confirmed: false })
  }
  card.value = targetCard
  totpCode.value = ''
  forceTotp.value = targetCard.requiresDualAuth && !targetCard.dualAuthCached
  error.value = ''
  busy.value = false
  now.value = Date.now()
  submitHandler = onSubmit
  startClock()
  el.showModal()
  return new Promise((resolve) => {
    finish = resolve
  })
}

function cancel() {
  if (finish) close(false)
}

function errorMessageOf(reason: unknown): string {
  if (reason instanceof Error && reason.message && !('code' in reason)) {
    return reason.message
  }
  if (!reason || typeof reason !== 'object') {
    return '确认执行失败，请稍后重试。'
  }
  const record = reason as Record<string, unknown>
  const code = typeof record.code === 'string' ? record.code : ''
  const status = typeof record.status === 'number' ? record.status : 0
  const message = typeof record.message === 'string' ? record.message : ''
  if (
    code === 'AI_AGENT_TOTP_REQUIRED' ||
    code === 'AI_AGENT_TOTP_INVALID' ||
    code === 'AI_AGENT_TOTP_USED'
  ) {
    forceTotp.value = true
  }
  const copy = resolveProAiErrorCopy(code, message, status)
  const requestId = typeof record.requestId === 'string' && record.requestId ? `（请求编号 ${record.requestId}）` : ''
  return `${copy.title}：${copy.hint}${requestId}`
}

async function submit() {
  if (!canSubmit.value || !submitHandler) return
  busy.value = true
  error.value = ''
  const attempt = generation
  const code = needsTotp.value ? totpCode.value.trim() : undefined
  try {
    await submitHandler(code)
    if (attempt === generation) {
      close(true)
    }
  } catch (reason) {
    if (attempt === generation) {
      error.value = errorMessageOf(reason)
    }
  } finally {
    if (attempt === generation) {
      busy.value = false
    }
  }
}

onBeforeUnmount(() => {
  stopClock()
  close(false)
})

defineExpose({ open, cancel })
</script>

<template>
  <dialog
    ref="dialog"
    class="proposal-confirm"
    aria-labelledby="proposal-confirm-title"
    @cancel.prevent="close(false)"
  >
    <form v-if="card && summary" @submit.prevent="submit">
      <div class="proposal-confirm__head">
        <h2 id="proposal-confirm-title">确认执行：{{ proposalToolLabel(card.toolName) }}</h2>
        <span v-if="card.requiresDualAuth" class="proposal-confirm__badge">
          {{ card.dualAuthCached && !forceTotp ? '已命中双人授权窗口' : '需双人动态码' }}
        </span>
      </div>

      <p class="proposal-confirm__risk" :class="{ 'is-high': summary.isHighRisk }">
        {{ summary.riskLabel }}。确认后会立即调用服务端执行，请仔细核对影响范围。
      </p>

      <div class="proposal-confirm__section">
        <span class="proposal-confirm__label">影响范围</span>
        <p class="proposal-confirm__scope">{{ summary.scopeLabel }}</p>
      </div>

      <div v-if="summary.detailLines.length" class="proposal-confirm__section">
        <span class="proposal-confirm__label">变更预览</span>
        <pre class="proposal-confirm__preview">{{ summary.detailLines.join('\n') }}</pre>
      </div>

      <details v-if="card.argsSummary" class="proposal-confirm__raw">
        <summary>查看原始参数</summary>
        <code>{{ card.argsSummary }}</code>
      </details>

      <p
        class="proposal-confirm__expiry"
        :class="{ 'is-expired': expired }"
        role="status"
        aria-live="polite"
      >
        <template v-if="expired">提案已过期，已禁止执行；请关闭本窗口后在对话中重新生成提案。</template>
        <template v-else-if="minutesLeft !== null">有效期剩余约 {{ minutesLeft }} 分钟。</template>
        <template v-else>提案默认十分钟内有效。</template>
      </p>

      <div v-if="needsTotp" class="proposal-confirm__totp">
        <label for="proposal-confirm-totp">另一位管理员的 6 位动态码</label>
        <input
          id="proposal-confirm-totp"
          v-model="totpCode"
          type="text"
          inputmode="numeric"
          autocomplete="one-time-code"
          maxlength="6"
          placeholder="请输入 6 位数字动态码"
          :disabled="busy || expired"
          required
        />
      </div>

      <BubbleFeedback v-if="error" class="glass-feedback--error" role="alert">
        {{ error }}
      </BubbleFeedback>

      <div class="proposal-confirm__actions">
        <button type="button" class="proposal-confirm__btn" :disabled="busy" @click="close(false)">
          {{ expired ? '关闭' : '取消' }}
        </button>
        <button
          type="submit"
          class="proposal-confirm__btn is-primary"
          :class="{ 'is-danger': summary.isHighRisk }"
          :disabled="!canSubmit"
        >
          {{ expired ? '提案已过期' : busy ? '执行中…' : '确认并执行' }}
        </button>
      </div>
    </form>
  </dialog>
</template>

<style scoped>
.proposal-confirm {
  width: min(560px, calc(100% - 32px));
  max-height: min(86dvh, 760px);
  margin: auto;
  padding: var(--space-5);
  border: 1px solid var(--color-border-moderate);
  border-radius: var(--radius-xl);
  background: var(--color-bg-elevated, #ffffff);
  color: var(--color-text-primary);
  box-shadow: var(--glass-floating-shadow);
  overflow-y: auto;
}

.proposal-confirm::backdrop {
  background: rgb(16 27 50 / 48%);
}

.proposal-confirm form {
  display: grid;
  gap: var(--space-3);
}

.proposal-confirm__head {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: var(--space-2);
}

.proposal-confirm__head h2 {
  margin: 0;
  font-size: var(--font-size-headline);
}

.proposal-confirm__badge {
  padding: 2px 8px;
  border-radius: var(--radius-xs);
  background: var(--tone-amber-bg);
  color: var(--tone-amber);
  font-size: var(--font-size-footnote);
  font-weight: 500;
}

.proposal-confirm__risk {
  margin: 0;
  padding: var(--space-2) var(--space-3);
  border-radius: var(--radius-sm);
  background: var(--tone-amber-bg);
  color: var(--color-text-primary);
  font-size: var(--font-size-callout);
  line-height: var(--line-height-normal);
}

.proposal-confirm__risk.is-high {
  border-left: 3px solid var(--tone-rose);
}

.proposal-confirm__section {
  display: grid;
  gap: var(--space-1);
}

.proposal-confirm__label {
  font-size: var(--font-size-footnote);
  color: var(--color-text-tertiary);
}

.proposal-confirm__scope {
  margin: 0;
  font-size: var(--font-size-callout);
  font-weight: 500;
  overflow-wrap: anywhere;
}

.proposal-confirm__preview {
  margin: 0;
  max-height: 220px;
  overflow: auto;
  padding: var(--space-2) var(--space-3);
  border: 1px solid var(--color-border-subtle);
  border-radius: var(--radius-sm);
  background: var(--surface-subtle, #f6f8fa);
  font-family: ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace;
  font-size: var(--font-size-footnote);
  line-height: 1.5;
  white-space: pre-wrap;
  overflow-wrap: anywhere;
}

.proposal-confirm__raw {
  font-size: var(--font-size-footnote);
  color: var(--color-text-secondary);
}

.proposal-confirm__raw summary {
  cursor: pointer;
}

.proposal-confirm__raw code {
  display: block;
  margin-top: var(--space-1);
  max-height: 140px;
  overflow: auto;
  padding: var(--space-2);
  border-radius: var(--radius-xs);
  background: var(--surface-subtle, #f6f8fa);
  white-space: pre-wrap;
  overflow-wrap: anywhere;
}

.proposal-confirm__expiry {
  margin: 0;
  font-size: var(--font-size-footnote);
  color: var(--color-text-tertiary);
}

.proposal-confirm__expiry.is-expired {
  padding: var(--space-2) var(--space-3);
  border-radius: var(--radius-sm);
  border-left: 3px solid var(--tone-rose);
  background: var(--tone-rose-bg, #fdecef);
  color: var(--tone-rose);
  font-weight: 500;
}

.proposal-confirm__totp {
  display: grid;
  gap: var(--space-1);
}

.proposal-confirm__totp label {
  font-size: var(--font-size-callout);
  font-weight: 500;
}

.proposal-confirm__totp input {
  min-height: 44px;
  padding: var(--space-2) var(--space-3);
  border: 1px solid var(--color-border-moderate);
  border-radius: var(--radius-sm);
  background: #ffffff;
  color: inherit;
  font: inherit;
  letter-spacing: 0.16em;
  font-variant-numeric: tabular-nums;
}

.proposal-confirm__totp input:focus-visible,
.proposal-confirm__btn:focus-visible {
  outline: 2px solid var(--color-brand);
  outline-offset: 2px;
}

.proposal-confirm__actions {
  display: flex;
  justify-content: flex-end;
  flex-wrap: wrap;
  gap: var(--space-2);
  margin-top: var(--space-1);
}

.proposal-confirm__btn {
  min-height: 40px;
  padding: 0 var(--space-4);
  border: 1px solid var(--color-border-moderate);
  border-radius: var(--radius-sm);
  background: #ffffff;
  color: var(--color-text-primary);
  font: inherit;
  cursor: pointer;
}

.proposal-confirm__btn.is-primary {
  border-color: var(--accent-ink);
  background: var(--accent-ink);
  color: #ffffff;
}

.proposal-confirm__btn.is-primary.is-danger {
  border-color: var(--tone-rose);
  background: var(--tone-rose);
}

.proposal-confirm__btn:disabled {
  opacity: 0.5;
  cursor: not-allowed;
}
</style>
