<script setup lang="ts">
import { computed } from 'vue'
import BubbleFeedback from '@/components/BubbleFeedback.vue'
import {
  proposalMinutesLeft,
  proposalStateLabel,
  proposalToolLabel,
  summarizeProposal,
  type ProProposalCard
} from '@/api/ai-proposals'

const props = defineProps<{
  card: ProProposalCard
  now: number
}>()

const emit = defineEmits<{
  confirm: [card: ProProposalCard]
  reject: [card: ProProposalCard]
}>()

const summary = computed(() => summarizeProposal(props.card))
const minutesLeft = computed(() => proposalMinutesLeft(props.card.expiresAt, props.now))
</script>

<template>
  <div class="proposal-card">
    <div class="proposal-card__head">
      <span class="proposal-card__tool">{{ proposalToolLabel(card.toolName) }}</span>
      <span v-if="card.requiresDualAuth && !card.dualAuthCached" class="proposal-badge is-warn">
        需双人动态码
      </span>
      <span v-else-if="card.dualAuthCached" class="proposal-badge">已授权窗口内</span>
      <span class="proposal-badge" :class="`is-${card.state}`">
        {{ proposalStateLabel(card.state) }}
      </span>
    </div>
    <p class="proposal-card__scope">{{ summary.scopeLabel }}</p>
    <p class="proposal-card__risk">{{ summary.riskLabel }}</p>
    <pre v-if="summary.detailLines.length" class="proposal-card__preview">{{
      summary.detailLines.slice(0, 12).join('\n')
    }}</pre>
    <div v-if="card.state === 'pending'" class="proposal-card__footer">
      <span class="proposal-card__expiry">
        <template v-if="minutesLeft === 0">已过期</template>
        <template v-else-if="minutesLeft !== null">约 {{ minutesLeft }} 分钟内有效</template>
        <template v-else>十分钟内有效</template>
      </span>
      <div class="proposal-card__buttons">
        <button
          type="button"
          class="primary-button ghost-button--small"
          aria-label="确认执行该提案"
          @click="emit('confirm', card)"
        >
          确认执行
        </button>
        <button
          type="button"
          class="ghost-button ghost-button--small"
          aria-label="驳回该提案"
          @click="emit('reject', card)"
        >
          驳回
        </button>
      </div>
    </div>
    <p v-if="card.resultSummary" class="proposal-card__result">
      执行结果：{{ card.resultSummary }}
    </p>
    <BubbleFeedback v-if="card.errorTitle" class="glass-feedback--error" role="alert">
      {{ card.errorTitle }}：{{ card.errorHint }}
      <span v-if="card.requestId">（请求编号 {{ card.requestId }}）</span>
    </BubbleFeedback>
  </div>
</template>

<style scoped>
.proposal-card {
  display: grid;
  gap: var(--space-2);
  padding: var(--space-3);
  border: 1px solid var(--color-border-moderate);
  border-left: 3px solid var(--tone-amber, #b76e00);
  border-radius: var(--radius-md);
  background: var(--color-bg-elevated, #ffffff);
}

.proposal-card__head {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: var(--space-2);
}

.proposal-card__tool {
  font-weight: 600;
  font-size: var(--font-size-callout);
  color: var(--color-text-primary);
}

.proposal-badge {
  padding: 2px 8px;
  border-radius: var(--radius-xs);
  background: var(--tone-ink-bg);
  color: var(--color-text-secondary);
  font-size: var(--font-size-footnote);
}

.proposal-badge.is-warn,
.proposal-badge.is-expired {
  background: var(--tone-amber-bg);
  color: var(--tone-amber);
}

.proposal-badge.is-confirmed {
  background: var(--tone-emerald-bg, #e8f7ee);
  color: var(--tone-emerald, #0e7a43);
}

.proposal-badge.is-error {
  background: var(--tone-rose-bg, #fdecef);
  color: var(--tone-rose);
}

.proposal-card__scope {
  margin: 0;
  font-size: var(--font-size-callout);
  color: var(--color-text-primary);
  overflow-wrap: anywhere;
}

.proposal-card__risk {
  margin: 0;
  font-size: var(--font-size-footnote);
  color: var(--color-text-secondary);
}

.proposal-card__preview {
  margin: 0;
  max-height: 160px;
  overflow: auto;
  padding: var(--space-2);
  border-radius: var(--radius-sm);
  border: 1px solid var(--color-border-subtle);
  background: var(--surface-subtle, #f6f8fa);
  font-family: ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace;
  font-size: var(--font-size-footnote);
  line-height: 1.45;
  white-space: pre-wrap;
  overflow-wrap: anywhere;
}

.proposal-card__footer {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: var(--space-2);
}

.proposal-card__expiry {
  font-size: var(--font-size-footnote);
  color: var(--color-text-tertiary);
}

.proposal-card__buttons {
  display: flex;
  flex-wrap: wrap;
  gap: var(--space-2);
}

.proposal-card__result {
  margin: 0;
  padding: var(--space-2);
  border-radius: var(--radius-sm);
  background: var(--surface-subtle, #f6f8fa);
  font-family: ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace;
  font-size: var(--font-size-footnote);
  white-space: pre-wrap;
  overflow-wrap: anywhere;
}
</style>
