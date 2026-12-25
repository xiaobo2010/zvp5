<script setup lang="ts">
import type { Log } from '../../../types/log'
import { computed, nextTick, onBeforeUnmount, onMounted, ref, toRefs, watch } from 'vue'
import { ElCard } from 'element-plus/es/components/card/index.mjs'
import { ElForm } from 'element-plus/es/components/form/index.mjs'
import { ElFormItem } from 'element-plus/es/components/form/index.mjs'
import { ElTag } from 'element-plus/es/components/tag/index.mjs'
import { useI18n } from 'vue-i18n'
import dayjs from '@/plugins/dayjs'

const props = defineProps<{
  log: Log
}>()

const { log } = toRefs(props)
const { t, te } = useI18n()

// 所有日志详情默认最多 3 行；仅在内容实际溢出时提供展开按钮。
const expanded = ref(false)
const detailElement = ref<HTMLElement>()
const canExpand = ref(false)
let detailObserver: ResizeObserver | undefined

function measureDetail() {
  const element = detailElement.value
  if (!element || expanded.value) return
  canExpand.value = element.scrollHeight > element.clientHeight + 1
}

function toggleExpanded() {
  expanded.value = !expanded.value
}

type LogWithClient = Log & { client_ip?: string | null; user_agent?: string | null }

const clientIp = computed(() => (log.value as LogWithClient).client_ip ?? '')
const userAgent = computed(() => (log.value as LogWithClient).user_agent ?? '')

function typeLabel(type: string): string {
  const key = `log.events.${type}`
  return te(key) ? t(key) : type
}

function levelLabel(level: string): string {
  const key = `log.level.${level}`
  return te(key) ? t(key) : level
}

function levelTagType(level: string): 'primary' | 'success' | 'warning' | 'info' | 'danger' {
  if (level === 'error') return 'danger'
  if (level === 'warning') return 'warning'
  if (level === 'debug') return 'info'
  return 'primary'
}

// 系统审计日志:data 是 JSON,展开成人名而不是 oid 哈希;action 语义给出中文标签
const AUDIT_TYPES = new Set([
  'system_dual_auth',
  'system_op',
  'system_ssh',
  'system_ssh_command',
  'system_ssh_suggest_refused',
  'system_ssh_blocked',
  'system_ssh_credential_refused',
  'nginx_ip_ban',
  'ai_governance',
  'ai_ops_extra'
])

function auditName(value: unknown): string {
  if (typeof value === 'string' && value.length > 0) {
    return value
  }
  return t('log.unknownUser')
}

const auditDetail = computed(() => {
  const type = log.value?.type
  if (!type || !AUDIT_TYPES.has(type)) {
    return null
  }
  let parsed: unknown
  try {
    parsed = JSON.parse(log.value.data)
  } catch {
    return null
  }
  if (!parsed || typeof parsed !== 'object' || Array.isArray(parsed)) {
    return null
  }
  const doc = parsed as Record<string, unknown>
  const action = doc.action
  const actionLabel =
    typeof action === 'string' && action.length > 0
      ? te(`log.audit.actions.${action}`)
        ? t(`log.audit.actions.${action}`)
        : action
      : ''
  const operator = auditName(doc.operator_name)
  const detail = typeof doc.detail === 'string' ? doc.detail : ''

  if (type === 'system_ssh_command') {
    const command = typeof doc.command === 'string' ? doc.command : ''
    const output = typeof doc.output === 'string' ? doc.output : ''
    const chunk =
      typeof doc.output_chunk === 'number' && typeof doc.output_chunks === 'number' && doc.output_chunks > 1
        ? ` [${doc.output_chunk}/${doc.output_chunks}]`
        : ''
    const lines = [`${operator} $ ${command}${chunk}`]
    if (typeof doc.session_id === 'string' && doc.session_id) {
      lines.push(`${t('log.audit.danger.sessionId')}：${doc.session_id}`)
    }
    if (output) lines.push(output)
    return { text: lines.join('\n'), mono: true }
  }
  if (
    type === 'system_ssh_suggest_refused' ||
    type === 'system_ssh_blocked' ||
    type === 'system_ssh_credential_refused'
  ) {
    const reason = typeof doc.reason === 'string' ? doc.reason : ''
    const reasonLabel = reason && te(`log.audit.danger.${reason}`) ? t(`log.audit.danger.${reason}`) : reason
    const parts: string[] = []
    if (reasonLabel) parts.push(reasonLabel)
    parts.push(operator)
    if (typeof doc.pattern === 'string' && doc.pattern) {
      parts.push(`${t('log.audit.danger.pattern')}：${doc.pattern}`)
    }
    if (typeof doc.source === 'string' && doc.source) {
      parts.push(`${t('log.audit.danger.source')}：${doc.source}`)
    }
    if (typeof doc.stage === 'string' && doc.stage) {
      parts.push(`${t('log.audit.danger.stage')}：${doc.stage}`)
    }
    if (typeof doc.strikes === 'number') {
      parts.push(t('log.audit.danger.strikes', { count: doc.strikes }))
    }
    if (doc.blocked === true) {
      parts.push(t('log.audit.danger.blocked'))
    }
    if (typeof doc.target === 'string' && doc.target) {
      parts.push(`${t('log.audit.danger.target')}：${doc.target}`)
    }
    if (typeof doc.detail === 'string' && doc.detail) {
      parts.push(`${t('log.audit.danger.detail')}：${doc.detail}`)
    }
    if (typeof doc.intent_head === 'string' && doc.intent_head) {
      parts.push(`${t('log.audit.danger.intent')}：${doc.intent_head}`)
    }
    if (typeof doc.command_head === 'string' && doc.command_head) {
      parts.push(`${t('log.audit.danger.command')}：${doc.command_head}`)
    }
    if (typeof doc.session_id === 'string' && doc.session_id) {
      parts.push(`${t('log.audit.danger.sessionId')}：${doc.session_id}`)
    }
    return { text: parts.join('\n'), mono: false }
  }
  if (type === 'system_dual_auth') {
    const approver = auditName(doc.approver_name)
    const text = action
      ? `${actionLabel} · ${t('log.audit.operator')} ${operator} · ${t('log.audit.approver')} ${approver}`
      : `${t('log.audit.operator')} ${operator} · ${t('log.audit.approver')} ${approver}`
    const lines = [text]
    if (typeof doc.reason === 'string' && doc.reason) {
      lines.push(`${t('log.audit.reason')}：${doc.reason}`)
    }
    return { text: lines.join('\n'), mono: false }
  }
  const parts: string[] = []
  if (typeof action === 'string' && action) parts.push(actionLabel || action)
  parts.push(operator)
  if (detail) parts.push(detail)
  return { text: parts.join(' · '), mono: false }
})

const securityAlertDetail = computed(() => {
  if (log.value?.type !== 'security_alert') {
    return null
  }
  let parsed: unknown
  try {
    parsed = JSON.parse(log.value.data)
  } catch {
    return null
  }
  if (!parsed || typeof parsed !== 'object' || Array.isArray(parsed)) {
    return null
  }
  const doc = parsed as Record<string, unknown>
  const reason = typeof doc.reason === 'string' ? doc.reason : ''
  const reasonKey = `log.security.reasons.${reason}`
  const reasonLabel = reason && te(reasonKey) ? t(reasonKey) : reason
  const parts: string[] = []
  if (reasonLabel) {
    parts.push(reasonLabel)
  }
  const path = typeof doc.path === 'string' && doc.path ? doc.path : log.value.url
  if (path) {
    const query = typeof doc.query === 'string' && doc.query ? `?${doc.query}` : ''
    parts.push(`${path}${query}`)
  }
  if (typeof doc.method === 'string' && doc.method) {
    parts.push(doc.method)
  }
  if (clientIp.value) {
    parts.push(`${t('log.security.sourceIp')} ${clientIp.value}`)
  }
  const autoBan = typeof doc.auto_ban === 'string' ? doc.auto_ban : ''
  if (autoBan) {
    const statusKey = `log.security.autoBan.${autoBan}`
    const statusLabel = te(statusKey) ? t(statusKey) : autoBan
    parts.push(`${t('log.security.autoBan.label')}：${statusLabel}`)
  }
  const suppressed = typeof doc.suppressed === 'number' ? doc.suppressed : 0
  if (suppressed > 0) {
    parts.push(t('log.security.suppressed', { count: suppressed }))
  }
  return { text: parts.join(' · '), mono: false }
})

const detailText = computed(
  () => auditDetail.value?.text ?? securityAlertDetail.value?.text ?? log.value.data
)

watch(detailText, async () => {
  expanded.value = false
  await nextTick()
  measureDetail()
})
watch(expanded, measureDetail, { flush: 'post' })

onMounted(() => {
  measureDetail()
  if (typeof ResizeObserver !== 'undefined' && detailElement.value) {
    detailObserver = new ResizeObserver(measureDetail)
    detailObserver.observe(detailElement.value)
  }
})
onBeforeUnmount(() => detailObserver?.disconnect())
</script>

<template>
  <div class="py-1 yg-form-wrap">
    <ElCard shadow="hover" class="zlog-card" :class="{ 'is-expanded': expanded }">
      <ElForm>
        <ElFormItem :label="t('log.fields.id')">
          {{ log._id }}
        </ElFormItem>
        <ElFormItem :label="t('log.fields.type')">
          <ElTag v-if="log.type" size="small">{{ typeLabel(log.type) }}</ElTag>
          <ElTag
            v-if="log.level && log.level !== 'info'"
            size="small"
            :type="levelTagType(log.level)"
          >
            {{ levelLabel(log.level) }}
          </ElTag>
        </ElFormItem>
        <ElFormItem :label="t('log.fields.user')">
          <ElTag v-if="!log.user && !log.user_name" size="small" type="info">
            {{ t('log.anonymous') }}
          </ElTag>
          <div v-else class="leading-snug">
            <div>{{ log.user_name || t('log.unknownUser') }}</div>
            <div
              v-if="log.user_id"
              class="text-xs"
              style="color: var(--yg-text-tertiary)"
            >
              {{ log.user_id }}
            </div>
          </div>
        </ElFormItem>
        <ElFormItem v-if="log.xuehai_id" :label="t('log.fields.xuehaiId')">
          {{ log.xuehai_id }}
        </ElFormItem>
        <ElFormItem v-if="clientIp" label="IP">
          {{ clientIp }}
        </ElFormItem>
        <ElFormItem v-if="userAgent" label="UA" style="overflow-wrap: break-word">
          <span :title="userAgent">{{ userAgent }}</span>
        </ElFormItem>
        <ElFormItem :label="t('log.fields.date')">
          {{ dayjs.unix(log.timestamp).format('YYYY-MM-DD HH:mm:ss') }}
        </ElFormItem>
        <ElFormItem :label="t('log.fields.detail')">
          <span
            ref="detailElement"
            :class="{
              'font-mono': (auditDetail ?? securityAlertDetail)?.mono
            }"
            class="audit-text"
            :title="canExpand && !expanded ? detailText : undefined"
          >{{ detailText }}</span>
          <button
            v-if="canExpand || expanded"
            type="button"
            class="zlog-card__toggle"
            :aria-expanded="expanded"
            @click.stop="toggleExpanded"
          >
            {{ expanded ? t('common.actions.collapse') : t('common.actions.expand') }}
          </button>
        </ElFormItem>
        <ElFormItem :label="t('log.fields.url')">
          {{ log.url }}
        </ElFormItem>
      </ElForm>
    </ElCard>
  </div>
</template>

<style scoped>
/* 详情占满表单内容宽度，避免 flex 子项被长命令/JSON 撑开而无法换行截断。 */
.audit-text {
  width: 100%;
  min-width: 0;
  display: -webkit-box;
  -webkit-box-orient: vertical;
  -webkit-line-clamp: 3;
  overflow: hidden;
  white-space: pre-wrap;
  overflow-wrap: anywhere;
}

.zlog-card {
  cursor: text;
  -webkit-user-select: text;
  user-select: text;
}

.zlog-card.is-expanded .audit-text {
  display: block;
  -webkit-line-clamp: unset;
  overflow: visible;
  white-space: pre-wrap;
}

.zlog-card__toggle {
  margin-left: 8px;
  padding: 0;
  border: 0;
  background: none;
  color: var(--phi-accent, var(--yg-color-primary, #0b9f93));
  font-size: 12px;
  line-height: 1.4;
  cursor: pointer;
}

.zlog-card__toggle:focus-visible {
  outline: 2px solid var(--phi-accent, var(--yg-color-primary, #0b9f93));
  outline-offset: 2px;
  border-radius: 2px;
}
</style>
