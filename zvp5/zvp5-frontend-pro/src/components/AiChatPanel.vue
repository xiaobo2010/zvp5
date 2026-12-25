<script setup lang="ts">
import AiChatUnlockDialog from '@/components/AiChatUnlockDialog.vue'
import AdminWriteVerification from '@/components/AdminWriteVerification.vue'
import BubbleFeedback from '@/components/BubbleFeedback.vue'
import ProLoadingIndicator from '@/components/ProLoadingIndicator.vue'
import { computed, nextTick, onMounted, onUnmounted, ref, watch } from 'vue'
import {
  cancelRun,
  createConversation,
  deleteConversation,
  fetchActiveRuns,
  fetchRunDetail,
  getConversation,
  listConversations,
  listMessages,
  listModels,
  submitRun,
  updateConversation,
  type AiConversation,
  type AiMessage,
  type AiModel,
  type AiRun,
  type AiRunDetail,
  type AiRunSubmitResult
} from '@/api/ai-chat'
import { currentUserId, isAdmin } from '@/api/permissions'
import { fetchSystemSettings, saveSystemSettings } from '@/api/admin-manage'
import {
  extractProviders,
  filterModelsByProvider,
  readSavedProvider,
  reconcileSavedProvider,
  resolveModelForProvider,
  resolveProAiErrorCopy,
  resolveProviderModel,
  writeSavedProvider
} from '@/api/ai-provider'
import { ApiError } from '@/api/http'
import { getAttachmentThumb } from '@/api/attachment'
import {
  deleteAgentImage,
  computeAgentImageTargetBytes,
  loadAgentImage,
  storeAgentImage
} from '@/utils/mediaCache'
import {
  blobToDataUrl,
  newAgentImageId,
  prepareAgentImage
} from '@/utils/agentImageCompression'
import {
  DEVICE_UNLOCK_REASON,
  DeviceUnlockCancelledError,
  clearDeviceUnlock,
  ensureDeviceUnlock,
  isDeviceLockedError
} from '@/utils/deviceUnlock'
import { decideHistoryScroll, isNearBottom, resolveScrollStick } from '@/utils/scroll'
import { renderMarkdown } from '@/utils/markdown'

/* -------------------------------------------------------------------------- */
/* Constants                                                                  */
/* -------------------------------------------------------------------------- */

/** Server caps one message page at 100. */
const HISTORY_PAGE_SIZE = 100
/** Conversation title column is VARCHAR2(120); keep client input in lockstep. */
const RENAME_MAX_LENGTH = 120

/** Polling: first few ticks are fast, then settle; hidden tabs back off. */
const POLL_FAST_MS = 750
const POLL_INTERVAL_MS = 2_000
const POLL_HIDDEN_MS = 5_000
const POLL_FAST_TICKS = 3
const POLL_MAX_FAILURES = 5
const POLL_RETRY_MAX_MS = 30_000
const ASSISTANT_MARKDOWN_CACHE_LIMIT = 64

const ACTIVE_RUN_STATUSES = new Set<AiRun['status']>(['queued', 'running'])
const TERMINAL_RUN_STATUSES = new Set<AiRun['status']>([
  'succeeded',
  'failed',
  'cancelled',
  'interrupted'
])

/* Admin image attachments: compressed locally, cached in the frontend media
   cache and submitted inline (no attachment-library upload / device password). */
const MAX_AGENT_IMAGES = 4
const MAX_AGENT_IMAGE_INPUT_BYTES = 20 * 1024 * 1024
const AGENT_IMAGE_MIMES = ['image/jpeg', 'image/png', 'image/webp']

/* -------------------------------------------------------------------------- */
/* State                                                                      */
/* -------------------------------------------------------------------------- */

const models = ref<AiModel[]>([])
const modelsLoading = ref(false)
const modelsError = ref('')

const adminUser = computed(() => isAdmin())
const selectedProvider = ref('')
const providerNotice = ref('')
const selectedModel = ref('')

/** Admin-only global switch: whether ZVAgent injects its built-in system prompt. */
const SYSTEM_PROMPT_SETTING_KEY = 'ai.agent_system_prompt_enabled'
const systemPromptInjection = ref(true)
const systemPromptLoaded = ref(false)
const systemPromptSaving = ref(false)
const systemPromptError = ref('')
const systemPromptNotice = ref('')
const writeVerification = ref<InstanceType<typeof AdminWriteVerification>>()

async function loadSystemPromptInjection() {
  if (!adminUser.value) return
  try {
    const data = await fetchSystemSettings()
    const item = data.items.find((entry) => entry.key === SYSTEM_PROMPT_SETTING_KEY)
    if (!item) {
      systemPromptError.value = '未找到系统提示词注入设置项。'
      return
    }
    systemPromptInjection.value = item.value === true
    systemPromptLoaded.value = true
  } catch (reason) {
    systemPromptError.value = errorText(reason, '系统提示词注入设置读取失败。')
  }
}

async function toggleSystemPromptInjection() {
  if (!adminUser.value || !systemPromptLoaded.value || systemPromptSaving.value) return
  systemPromptError.value = ''
  systemPromptNotice.value = ''
  const next = !systemPromptInjection.value
  const proof = await writeVerification.value?.request()
  if (!proof) return
  systemPromptSaving.value = true
  try {
    await saveSystemSettings([{ key: SYSTEM_PROMPT_SETTING_KEY, value: next }], proof)
    systemPromptInjection.value = next
    systemPromptNotice.value = next
      ? '系统提示词注入已开启（全局生效）。'
      : '系统提示词注入已关闭（全局生效）。'
  } catch (reason) {
    systemPromptError.value = errorText(reason, '系统提示词注入设置保存失败，请稍后重试。')
  } finally {
    systemPromptSaving.value = false
  }
}

watch(
  [adminUser, () => currentUserId()],
  ([admin, uid]) => {
    selectedProvider.value = admin ? readSavedProvider(uid) : ''
  },
  { immediate: true }
)

/* Persisted sessions ------------------------------------------------------ */

const conversations = ref<AiConversation[]>([])
const sessionsLoading = ref(false)
const sessionsError = ref('')
const creatingSession = ref(false)
/** Conversation awaiting inline delete confirmation (empty = none). */
const pendingDeleteOid = ref('')
/** Conversation whose DELETE request is in flight. */
const deletingOid = ref('')
const deleteError = ref('')
/** Conversation title being edited inline (empty = none). */
const renamingOid = ref('')
const renameTitle = ref('')
/** Conversation whose PATCH request is in flight. */
const renamingSaving = ref(false)
const renameError = ref('')

const activeOid = ref('')
const activeConversation = ref<AiConversation | null>(null)

const historyMessages = ref<AiMessage[]>([])
const historyTotal = ref(0)
const historyLoading = ref(false)
const historyError = ref('')

/* Send / run -------------------------------------------------------------- */

const input = ref('')
const submitting = ref(false)
const composing = ref(false)
const accountBanned = ref(false)
/** Optimistic echo of the message until the server-persisted row arrives. */
const pendingUser = ref('')
const pendingUserOid = ref('')
const activeRun = ref<AiRun | null>(null)
const runError = ref('')
/** True while checking for an active run after selecting a conversation. */
const resuming = ref(false)

const unlockDialog = ref<InstanceType<typeof AiChatUnlockDialog>>()
const listRef = ref<HTMLElement>()
const drawerRef = ref<HTMLElement>()
const mobileSessionsOpen = ref(false)
const lastFailedPrompt = ref('')
const lastFailedClientMsgId = ref('')

/* Attachments ------------------------------------------------------------- */

const cameraInput = ref<HTMLInputElement>()
const galleryInput = ref<HTMLInputElement>()
/** Pending local image cache ids and their object-URL previews. */
const pendingImageIds = ref<string[]>([])
const pendingImagePreviews = ref<Record<string, string>>({})
const pendingImageBytes = ref<Record<string, number>>({})
const pendingImageBlobs = new Map<
  string,
  { blob: Blob; mime: string; width: number; height: number }
>()
const uploadingImages = ref(false)
const imageError = ref('')
/** Legacy attachment thumbnails for persisted messages: oid → blob URL. */
const messageThumbs = ref<Record<string, string>>({})
const thumbLoading = new Set<string>()
/** Cached inline image previews for persisted messages: id → blob URL. */
const messageImageUrls = ref<Record<string, string>>({})
const imageLoading = new Set<string>()
let thumbEpoch = 0
let unmounted = false

/* Scroll follow ----------------------------------------------------------- */

/** 用户是否贴着底部；上滑阅读时暂停自动滚动。 */
const stickToBottom = ref(true)
/** 暂停自动跟随后新增的消息条数。 */
const newMessagesBelow = ref(0)
let previousBodyOverflow = ''
let drawerReturnFocus: HTMLElement | null = null
let programmaticScroll = false
let programmaticScrollTimer: ReturnType<typeof setTimeout> | null = null

/* Async guards ------------------------------------------------------------ */

let viewEpoch = 0
let historyToken = 0
let sessionsToken = 0
let submitToken = 0
let adoptToken = 0

/* Polling state ----------------------------------------------------------- */

let pollTimer: ReturnType<typeof setTimeout> | null = null
let pollAbort: AbortController | null = null
let pollRunId = ''
let pollConversationOid = ''
let pollEpoch = 0
let pollAfterRound = 0
let pollMessageSeq = 0
let pollFastTicks = 0
let pollFailures = 0
let pollRecoverable = false

const assistantMarkdownCache = new Map<string, string>()

/* -------------------------------------------------------------------------- */
/* Computed                                                                   */
/* -------------------------------------------------------------------------- */

const providerOptions = computed(() => extractProviders(models.value))
const filteredModels = computed(() =>
  filterModelsByProvider(models.value, adminUser.value ? selectedProvider.value : '')
)
const hasModels = computed(() => filteredModels.value.length > 0)
const providerResolution = computed(() => {
  if (!adminUser.value || !selectedProvider.value || !activeOid.value || !activeConversation.value?.model) {
    return null
  }
  return resolveProviderModel(
    activeConversation.value.model,
    selectedProvider.value,
    models.value
  )
})
const providerMismatchNotice = computed(() => {
  const resolution = providerResolution.value
  if (!resolution || resolution.conflict !== 'mismatch') return ''
  return `当前会话模型「${activeConversation.value?.model ?? ''}」在所选服务商「${selectedProvider.value}」下没有同名模型；请切回自动/匹配服务商，或新建会话后再发送。`
})
const providerReResolveNotice = computed(() => {
  const resolution = providerResolution.value
  if (!resolution || resolution.conflict !== 'compatible' || !resolution.reResolved) return ''
  return `发送时将按裸名「${resolution.bareModel}」使用所选服务商「${selectedProvider.value}」的同名模型（${resolution.targetModelId}）。`
})
const runActive = computed(() => {
  const run = activeRun.value
  return run !== null && ACTIVE_RUN_STATUSES.has(run.status)
})
const sessionIsLegacyChat = computed(() => activeConversation.value?.mode === 'chat')
const canSend = computed(() =>
  Boolean(
    input.value.trim() &&
      activeOid.value &&
      !accountBanned.value &&
      !submitting.value &&
      !uploadingImages.value &&
      !runActive.value &&
      !resuming.value &&
      !historyLoading.value &&
      !sessionIsLegacyChat.value &&
      !providerMismatchNotice.value
  )
)
const canAttachImages = computed(
  () =>
    adminUser.value &&
    Boolean(activeOid.value) &&
    !accountBanned.value &&
    !sessionIsLegacyChat.value &&
    !uploadingImages.value &&
    !submitting.value &&
    !runActive.value &&
    pendingImageIds.value.length < MAX_AGENT_IMAGES
)
const pendingImageItems = computed(() =>
  pendingImageIds.value.map((id) => ({
    oid: id,
    preview: pendingImagePreviews.value[id] ?? ''
  }))
)
const isEmpty = computed(
  () =>
    historyMessages.value.length === 0 &&
    !pendingUser.value &&
    !runActive.value &&
    !resuming.value &&
    !historyLoading.value
)
const activeConversationTitle = computed(
  () => activeConversation.value?.title || (activeOid.value ? '会话' : '')
)
const runTokens = computed(() => activeRun.value?.total_tokens ?? 0)
const runStatusText = computed(() => {
  const run = activeRun.value
  if (!run) return ''
  if (run.status === 'queued') return run.cancel_requested ? '正在取消…' : '排队中…'
  if (run.status === 'running') {
    if (run.cancel_requested) return '正在停止…'
    return run.rounds > 0 ? `正在生成…（第 ${run.rounds} 轮）` : '正在生成…'
  }
  if (run.status === 'succeeded') {
    if (run.stop_reason === 'max_iterations') return '已完成（达到轮次上限）'
    if (run.stop_reason === 'token_budget') return '已完成（达到 token 预算）'
    return '已完成'
  }
  if (run.status === 'cancelled') return '已停止'
  if (run.status === 'interrupted') return '回答被截断'
  return '执行失败'
})

/* -------------------------------------------------------------------------- */
/* Helpers                                                                    */
/* -------------------------------------------------------------------------- */

function pad(value: number): string {
  return String(value).padStart(2, '0')
}

function formatSessionTime(value: string): string {
  if (!value) return '—'
  const raw = value.includes('T') ? value : value.replace(' ', 'T')
  const date = new Date(raw)
  if (Number.isNaN(date.getTime())) return '—'
  const diff = Date.now() - date.getTime()
  if (diff >= 0 && diff < 60_000) return '刚刚'
  if (diff >= 0 && diff < 3_600_000) return `${Math.floor(diff / 60_000)} 分钟前`
  if (diff >= 0 && diff < 86_400_000) return `${Math.floor(diff / 3_600_000)} 小时前`
  return `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())}`
}

function newClientMsgId(): string {
  const cryptoObject = globalThis.crypto as unknown as
    { randomUUID?: () => string } | undefined
  if (cryptoObject && typeof cryptoObject.randomUUID === 'function') {
    return cryptoObject.randomUUID()
  }
  return `${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 12)}`
}

function historyRoleLabel(message: AiMessage): string {
  if (message.role === 'user') return '我'
  if (message.role === 'assistant') return '助手'
  return message.tool_name ? `工具 · ${message.tool_name}` : '工具'
}

function historyRoleClass(message: AiMessage): string {
  if (message.role === 'user') return 'user'
  if (message.role === 'assistant') return 'assistant'
  return 'tool'
}

function renderAssistantMarkdown(content: string): string {
  const key = String(content ?? '')
  const cached = assistantMarkdownCache.get(key)
  if (cached !== undefined) {
    assistantMarkdownCache.delete(key)
    assistantMarkdownCache.set(key, cached)
    return cached
  }
  const html = renderMarkdown(key)
  assistantMarkdownCache.set(key, html)
  if (assistantMarkdownCache.size > ASSISTANT_MARKDOWN_CACHE_LIMIT) {
    const oldest = assistantMarkdownCache.keys().next().value
    if (oldest !== undefined) assistantMarkdownCache.delete(oldest)
  }
  return html
}

/* -------------------------------------------------------------------------- */
/* Image attachments                                                          */
/* -------------------------------------------------------------------------- */

/**
 * Persisted image messages use the same JSON part array as the main client:
 * `[{"type":"text","text":"..."},{"type":"attachment","oid":"..."}]`.
 * Plain user text must always render as-is, even when it looks like JSON.
 */
function parseUserContent(content: string): {
  text: string
  oids: string[]
  images: Array<{ id: string; mime: string; width?: number; height?: number }>
} {
  const raw = String(content || '')
  if (!raw.startsWith('[')) return { text: raw, oids: [], images: [] }
  try {
    const parts = JSON.parse(raw)
    if (!Array.isArray(parts)) return { text: raw, oids: [], images: [] }
    if (
      !parts.every(
        (part) =>
          part &&
          typeof part === 'object' &&
          (part.type === 'text' ||
            part.type === 'attachment' ||
            part.type === 'inline_image')
      )
    ) {
      return { text: raw, oids: [], images: [] }
    }
    const texts: string[] = []
    const oids: string[] = []
    const images: Array<{ id: string; mime: string; width?: number; height?: number }> = []
    for (const part of parts as Array<{
      type?: unknown
      text?: unknown
      oid?: unknown
      id?: unknown
      mime?: unknown
      width?: unknown
      height?: unknown
    }>) {
      if (part.type === 'text' && typeof part.text === 'string') texts.push(part.text)
      if (part.type === 'attachment' && typeof part.oid === 'string') oids.push(part.oid)
      if (part.type === 'inline_image' && typeof part.id === 'string') {
        images.push({
          id: part.id,
          mime: typeof part.mime === 'string' ? part.mime : 'image/jpeg',
          ...(typeof part.width === 'number' ? { width: part.width } : {}),
          ...(typeof part.height === 'number' ? { height: part.height } : {})
        })
      }
    }
    return { text: texts.join('\n').trim(), oids, images }
  } catch {
    return { text: raw, oids: [], images: [] }
  }
}

function userContentOf(message: AiMessage): {
  text: string
  oids: string[]
  images: Array<{ id: string; mime: string; width?: number; height?: number }>
} {
  return parseUserContent(message.content)
}

function imageErrorMessage(reason: unknown, fallback: string): string {
  if (reason instanceof DeviceUnlockCancelledError) return '已取消设备验证。'
  if (reason && typeof reason === 'object' && 'message' in reason) {
    const message = (reason as { message?: unknown }).message
    if (typeof message === 'string' && message) return message
  }
  return fallback
}

/**
 * Legacy attachment-library requests need the device unlock token on Xuehai
 * tablets. New agent images are cached locally and never hit this path.
 */
async function withAttachmentUnlockRetry<T>(fn: () => Promise<T>): Promise<T> {
  try {
    return await fn()
  } catch (reason) {
    if (!isDeviceLockedError(reason)) throw reason
    clearDeviceUnlock()
    await ensureDeviceUnlock({ reason: DEVICE_UNLOCK_REASON })
    return fn()
  }
}

function revokePendingImage(id: string) {
  const preview = pendingImagePreviews.value[id]
  if (preview) URL.revokeObjectURL(preview)
}

function removePendingImage(id: string) {
  revokePendingImage(id)
  const { [id]: _preview, ...previews } = pendingImagePreviews.value
  const { [id]: _bytes, ...bytes } = pendingImageBytes.value
  pendingImagePreviews.value = previews
  pendingImageBytes.value = bytes
  pendingImageIds.value = pendingImageIds.value.filter((item) => item !== id)
  pendingImageBlobs.delete(id)
  void deleteAgentImage(id)
}

/** Drop unsent pending images and their cached blobs (session switch/unmount). */
function clearPendingImages() {
  for (const id of pendingImageIds.value) void deleteAgentImage(id)
  for (const preview of Object.values(pendingImagePreviews.value)) {
    URL.revokeObjectURL(preview)
  }
  pendingImagePreviews.value = {}
  pendingImageBytes.value = {}
  pendingImageIds.value = []
  pendingImageBlobs.clear()
  imageError.value = ''
}

/** Clear pending composer state after a successful send; keep cached blobs for history. */
function resetComposerImages() {
  for (const preview of Object.values(pendingImagePreviews.value)) {
    URL.revokeObjectURL(preview)
  }
  pendingImagePreviews.value = {}
  pendingImageBytes.value = {}
  pendingImageIds.value = []
  pendingImageBlobs.clear()
  imageError.value = ''
}

function clearMessageThumbs() {
  thumbEpoch += 1
  for (const url of Object.values(messageThumbs.value)) {
    URL.revokeObjectURL(url)
  }
  for (const url of Object.values(messageImageUrls.value)) {
    URL.revokeObjectURL(url)
  }
  messageThumbs.value = {}
  messageImageUrls.value = {}
  thumbLoading.clear()
  imageLoading.clear()
}

async function ensureThumb(oid: string) {
  if (!oid || messageThumbs.value[oid]) return
  const epoch = thumbEpoch
  const loadingKey = `${epoch}:${oid}`
  if (thumbLoading.has(loadingKey)) return
  thumbLoading.add(loadingKey)
  try {
    const blob = await withAttachmentUnlockRetry(() => getAttachmentThumb(oid))
    const url = URL.createObjectURL(blob)
    if (unmounted || epoch !== thumbEpoch) {
      URL.revokeObjectURL(url)
      return
    }
    messageThumbs.value = { ...messageThumbs.value, [oid]: url }
  } catch {
    // Missing/forbidden thumbnails stay hidden; the text body still renders.
  } finally {
    thumbLoading.delete(loadingKey)
  }
}

async function ensureImage(imageId: string) {
  if (!imageId || messageImageUrls.value[imageId]) return
  const epoch = thumbEpoch
  const loadingKey = `${epoch}:image:${imageId}`
  if (imageLoading.has(loadingKey)) return
  imageLoading.add(loadingKey)
  try {
    const blob = await loadAgentImage(imageId)
    if (!blob) return
    const url = URL.createObjectURL(blob)
    if (unmounted || epoch !== thumbEpoch) {
      URL.revokeObjectURL(url)
      return
    }
    messageImageUrls.value = { ...messageImageUrls.value, [imageId]: url }
  } catch {
    // Cache miss (another device or cleared storage): omit the image, keep text.
  } finally {
    imageLoading.delete(loadingKey)
  }
}

function scanMessageThumbs(list: AiMessage[]) {
  for (const message of list) {
    if (message.role !== 'user') continue
    const content = userContentOf(message)
    for (const oid of content.oids) void ensureThumb(oid)
    for (const image of content.images) void ensureImage(image.id)
  }
}

watch(historyMessages, scanMessageThumbs, { immediate: true })

/** Camera/gallery pickers are local-only (no attachment library password). */
function openImagePicker(kind: 'camera' | 'gallery') {
  if (!canAttachImages.value) return
  imageError.value = ''
  const input = kind === 'camera' ? cameraInput.value : galleryInput.value
  input?.click()
}

async function onImagesPicked(event: Event) {
  const target = event.target as HTMLInputElement
  const files = Array.from(target.files ?? [])
  target.value = ''
  if (!files.length) return
  imageError.value = ''
  if (pendingImageIds.value.length + files.length > MAX_AGENT_IMAGES) {
    imageError.value = `一次最多上传 ${MAX_AGENT_IMAGES} 张图片。`
    return
  }
  for (const file of files) {
    if (!AGENT_IMAGE_MIMES.includes(file.type)) {
      imageError.value = '仅支持 jpeg、png、webp 图片。'
      return
    }
    if (file.size > MAX_AGENT_IMAGE_INPUT_BYTES) {
      imageError.value = '单张图片不能超过 20MB。'
      return
    }
  }

  const originOid = activeOid.value
  uploadingImages.value = true
  try {
    const targetBytes = await computeAgentImageTargetBytes().catch(() => 600 * 1024)
    for (const file of files) {
      if (unmounted || activeOid.value !== originOid) break
      const prepared = await prepareAgentImage(file, { targetBytes })
      if (!prepared.blob.size) continue
      const id = newAgentImageId()
      const mime = prepared.mime || 'image/jpeg'
      const width = prepared.width > 0 ? prepared.width : undefined
      const height = prepared.height > 0 ? prepared.height : undefined
      await storeAgentImage(id, prepared.blob, {
        mime,
        width,
        height,
        originalSize: file.size
      })
      pendingImageBlobs.set(id, { blob: prepared.blob, mime, width: width ?? 0, height: height ?? 0 })
      const preview = URL.createObjectURL(prepared.blob)
      pendingImageIds.value = [...pendingImageIds.value, id]
      pendingImagePreviews.value = { ...pendingImagePreviews.value, [id]: preview }
      pendingImageBytes.value = { ...pendingImageBytes.value, [id]: prepared.blob.size }
    }
  } catch (reason) {
    if (!unmounted && activeOid.value === originOid) {
      imageError.value = imageErrorMessage(reason, '照片处理失败，请重试。')
    }
  } finally {
    uploadingImages.value = false
  }
}

function openedDrawerFocusable(): HTMLElement[] {
  const root = drawerRef.value
  if (!root) return []
  return Array.from(
    root.querySelectorAll<HTMLElement>(
      'button:not(:disabled), a[href], input:not(:disabled), select:not(:disabled), textarea:not(:disabled), [tabindex]:not([tabindex="-1"])'
    )
  ).filter((item) => item.getClientRects().length > 0 || item === document.activeElement)
}

function lockBodyScroll() {
  previousBodyOverflow = document.body.style.overflow
  document.body.style.overflow = 'hidden'
}

function unlockBodyScroll() {
  document.body.style.overflow = previousBodyOverflow
}

function openMobileSessions() {
  if (mobileSessionsOpen.value) return
  drawerReturnFocus =
    document.activeElement instanceof HTMLElement ? document.activeElement : null
  mobileSessionsOpen.value = true
  void nextTick(() => {
    const items = openedDrawerFocusable()
    const target =
      drawerRef.value?.querySelector<HTMLElement>('.session-item.is-active') ?? items[0]
    target?.focus()
  })
}

function closeMobileSessions(restoreFocus = true) {
  if (!mobileSessionsOpen.value) return
  mobileSessionsOpen.value = false
  if (!deletingOid.value && pendingDeleteOid.value) {
    pendingDeleteOid.value = ''
    deleteError.value = ''
  }
  if (!renamingSaving.value && renamingOid.value) {
    renamingOid.value = ''
    renameTitle.value = ''
    renameError.value = ''
  }
  if (restoreFocus) {
    const target = drawerReturnFocus
    drawerReturnFocus = null
    void nextTick(() => target?.focus())
  }
}

function handleDrawerKeydown(event: KeyboardEvent) {
  if (!mobileSessionsOpen.value) return
  if (event.key === 'Escape') {
    event.preventDefault()
    closeMobileSessions()
    return
  }
  if (event.key !== 'Tab') return
  const items = openedDrawerFocusable()
  if (!items.length) return
  const first = items[0]!
  const last = items[items.length - 1]!
  const active = document.activeElement
  if (event.shiftKey && (active === first || !drawerRef.value?.contains(active))) {
    event.preventDefault()
    last.focus()
  } else if (!event.shiftKey && (active === last || !drawerRef.value?.contains(active))) {
    event.preventDefault()
    first.focus()
  }
}

function handleGlobalKeydown(event: KeyboardEvent) {
  if (event.key === 'Escape' && mobileSessionsOpen.value) {
    closeMobileSessions()
  }
}

watch(mobileSessionsOpen, (open) => {
  if (open) lockBodyScroll()
  else unlockBodyScroll()
})

let desktopMediaQuery: MediaQueryList | null = null

function handleDesktopViewportChange(event: MediaQueryListEvent) {
  // 抽屉仅用于移动布局；切换为桌面布局后必须关闭并恢复 body 滚动。
  if (event.matches && mobileSessionsOpen.value) {
    closeMobileSessions(false)
  }
}

/** Friendly copy for a status/code from either the envelope or OpenAI face. */
function errorText(reason: unknown, fallback: string): string {
  if (reason instanceof TypeError) return '网络连接失败，请稍后重试。'
  if (reason instanceof ApiError) {
    const copy = resolveProAiErrorCopy(reason.code, reason.message || fallback, reason.status)
    const suffix = reason.requestId ? `（请求编号 ${reason.requestId}）` : ''
    return `${copy.title}：${copy.hint}${suffix}`
  }
  if (reason && typeof reason === 'object' && 'message' in reason) {
    const record = reason as { message?: unknown; status?: unknown; code?: unknown; requestId?: unknown }
    const code = typeof record.code === 'string' ? record.code : ''
    const status = typeof record.status === 'number' ? record.status : 0
    const message = String(record.message ?? '')
    const copy = resolveProAiErrorCopy(code, message || fallback, status)
    const requestId = typeof record.requestId === 'string' ? record.requestId : ''
    const suffix = requestId ? `（请求编号 ${requestId}）` : ''
    return `${copy.title}：${copy.hint}${suffix}`
  }
  return fallback
}

function lastMessageSeq(): number {
  return historyMessages.value.reduce((max, message) => Math.max(max, message.seq), 0)
}

function convergePendingUser(messages: AiMessage[]) {
  if (!pendingUserOid.value) return
  if (messages.some((message) => message.oid === pendingUserOid.value)) {
    pendingUser.value = ''
    pendingUserOid.value = ''
  }
}

/** Merge two message windows by `seq`; the transcript stays ascending. */
function mergeHistoryMessages(loaded: AiMessage[], existing: AiMessage[]): AiMessage[] {
  if (!existing.length) return loaded
  const bySeq = new Map<number, AiMessage>()
  for (const message of loaded) bySeq.set(message.seq, message)
  for (const message of existing) {
    if (!bySeq.has(message.seq)) bySeq.set(message.seq, message)
  }
  return [...bySeq.values()].sort((a, b) => a.seq - b.seq)
}

/** Merge an incremental page by `seq`; the transcript stays ascending. */
function appendMessages(incoming: AiMessage[]): number {
  if (!incoming.length) return 0
  const known = new Set(historyMessages.value.map((message) => message.seq))
  const fresh = incoming.filter((message) => !known.has(message.seq))
  if (!fresh.length) {
    convergePendingUser(incoming)
    return 0
  }
  historyMessages.value = [...historyMessages.value, ...fresh].sort((a, b) => a.seq - b.seq)
  historyTotal.value = Math.max(
    historyTotal.value + fresh.length,
    historyMessages.value.length
  )
  convergePendingUser(incoming)
  return fresh.length
}

/* -------------------------------------------------------------------------- */
/* Models                                                                     */
/* -------------------------------------------------------------------------- */

async function loadModels() {
  modelsLoading.value = true
  modelsError.value = ''
  providerNotice.value = ''
  try {
    const result = await listModels()
    const list = Array.isArray(result?.data) ? result.data : []
    models.value = list
    if (adminUser.value && selectedProvider.value) {
      const reconciled = reconcileSavedProvider(selectedProvider.value, extractProviders(list))
      if (reconciled.fellBack) {
        selectedProvider.value = ''
        writeSavedProvider(currentUserId(), '')
        providerNotice.value = `上次选择的服务商「${reconciled.previousProvider}」当前不可用，已回退到自动模式。`
      }
    }
    if (list.length === 0) {
      selectedModel.value = ''
      modelsError.value = '当前没有可用的模型。'
    } else {
      const provider = adminUser.value ? selectedProvider.value : ''
      const resolved = resolveModelForProvider(list, provider, selectedModel.value)
      if (!resolved.model && provider) {
        selectedModel.value = ''
        providerNotice.value = `服务商「${provider}」下暂无兼容模型，请切换服务商或切回自动模式。`
      } else if (resolved.changed || !selectedModel.value) {
        selectedModel.value = resolved.model
      }
    }
  } catch (error) {
    models.value = []
    selectedModel.value = ''
    modelsError.value = errorText(error, '模型列表加载失败，请重试。')
  } finally {
    modelsLoading.value = false
  }
}

function onProviderChange(event: Event) {
  if (!adminUser.value) return
  const nextProvider = (event.target as HTMLSelectElement).value.trim()
  selectedProvider.value = nextProvider
  writeSavedProvider(currentUserId(), nextProvider)
  providerNotice.value = ''
  if (!nextProvider) {
    if (!selectedModel.value && models.value.length > 0) {
      selectedModel.value = models.value[0]!.id
    }
    return
  }
  const resolved = resolveModelForProvider(models.value, nextProvider, selectedModel.value)
  if (resolved.changed) {
    selectedModel.value = resolved.model
    providerNotice.value = resolved.model
      ? `已切换至服务商「${nextProvider}」，已选模型同步调整为 ${resolved.model}。`
      : `服务商「${nextProvider}」下暂无兼容模型，已清空新建模型选择。`
  }
}

function resetProviderToAuto() {
  selectedProvider.value = ''
  writeSavedProvider(currentUserId(), '')
  providerNotice.value = ''
  const resolved = resolveModelForProvider(models.value, '', selectedModel.value)
  if (!selectedModel.value) {
    selectedModel.value = resolved.model || models.value[0]?.id || ''
  }
}

/* -------------------------------------------------------------------------- */
/* Sessions                                                                   */
/* -------------------------------------------------------------------------- */

async function loadSessions() {
  const token = ++sessionsToken
  sessionsLoading.value = true
  sessionsError.value = ''
  try {
    const page = await listConversations({ status: 'active', limit: 50 })
    if (token !== sessionsToken) return
    conversations.value = page.conversations
    if (
      pendingDeleteOid.value &&
      !deletingOid.value &&
      !page.conversations.some((item) => item.oid === pendingDeleteOid.value)
    ) {
      pendingDeleteOid.value = ''
      deleteError.value = ''
    }
    if (
      renamingOid.value &&
      !renamingSaving.value &&
      !page.conversations.some((item) => item.oid === renamingOid.value)
    ) {
      renamingOid.value = ''
      renameTitle.value = ''
      renameError.value = ''
    }
    if (activeOid.value) {
      const current = page.conversations.find((item) => item.oid === activeOid.value)
      if (current) {
        activeConversation.value = current
      }
      // A first-page miss (e.g. the session is older than the 50 most recently
      // updated) is not proof of deletion. Keep the selection; a real deletion
      // surfaces as a 404 on the next history/poll request.
    }
  } catch (reason) {
    if (token !== sessionsToken) return
    sessionsError.value = errorText(reason, '会话列表读取失败，请重试。')
  } finally {
    if (token === sessionsToken) sessionsLoading.value = false
  }
}

/** Runtime-only reset; drafts and pending images survive a session switch. */
function resetRunState() {
  submitToken += 1
  unlockDialog.value?.cancel()
  adoptToken += 1
  submitting.value = false
  resuming.value = false
  composing.value = false
  pendingUser.value = ''
  pendingUserOid.value = ''
  activeRun.value = null
  runError.value = ''
  lastFailedPrompt.value = ''
  lastFailedClientMsgId.value = ''
  clearMessageThumbs()
}

/** Discard composer text and unsent images (deleting the active session). */
function clearComposerDraft() {
  input.value = ''
  composing.value = false
  clearPendingImages()
}

async function selectSession(oid: string, options: { initialActiveRun?: AiRun | null } = {}) {
  if (!oid) return
  if (pendingDeleteOid.value && !deletingOid.value) {
    pendingDeleteOid.value = ''
    deleteError.value = ''
  }
  if (renamingOid.value && !renamingSaving.value) {
    renamingOid.value = ''
    renameTitle.value = ''
    renameError.value = ''
  }
  closeMobileSessions()

  if (oid === activeOid.value) {
    // Re-selecting the current session refreshes history (and re-adopts a run),
    // but must not bump the view epoch: that would detach the live poll.
    if (!historyLoading.value) {
      const epoch = viewEpoch
      await loadHistory(oid, epoch)
      if (epoch === viewEpoch && activeOid.value === oid) {
        void adoptActiveRun(oid, epoch)
      }
    }
    return
  }

  stopPolling()
  resetRunState()
  const epoch = ++viewEpoch
  activeOid.value = oid
  activeConversation.value = conversations.value.find((item) => item.oid === oid) ?? null
  historyMessages.value = []
  historyTotal.value = 0
  historyError.value = ''
  historyLoading.value = false

  await loadHistory(oid, epoch, { sticky: false })
  if (epoch !== viewEpoch) return
  scrollToBottom({ force: true })
  if (options.initialActiveRun) {
    const run = options.initialActiveRun
    activeRun.value = run
    runError.value = ''
    startPolling(run.oid, oid, epoch, run.rounds)
    return
  }
  void adoptActiveRun(oid, epoch)
}

async function loadHistory(
  oid: string,
  epoch: number,
  options: { sticky?: boolean; includeDetail?: boolean } = {}
) {
  const token = ++historyToken
  historyLoading.value = true
  historyError.value = ''
  // 请求发起时即需记录当前滚动跟随意图：响应返回后再读取 stickToBottom 可能
  // 已被其他滚动/渲染修改，手动刷新会把上滑阅读中的视图拉回底部。
  const wasSticky = options.sticky ?? stickToBottom.value
  const previousCount = historyMessages.value.length

  const isCurrent = () =>
    token === historyToken && epoch === viewEpoch && activeOid.value === oid

  try {
    if (options.includeDetail !== false) {
      const detail = await getConversation(oid)
      if (!isCurrent()) return
      activeConversation.value = detail
      const index = conversations.value.findIndex((item) => item.oid === oid)
      if (index >= 0) conversations.value[index] = detail
    }

    const first = await listMessages(oid, { afterSeq: 0, limit: HISTORY_PAGE_SIZE })
    if (!isCurrent()) return

    let messages = first.messages
    if (first.total > first.messages.length && first.messages.length > 0) {
      const tail = await listMessages(oid, {
        afterSeq: Math.max(0, first.total - first.messages.length),
        limit: HISTORY_PAGE_SIZE
      })
      if (!isCurrent()) return
      messages = tail.messages
    }

    // Polling may have written newer rows while this request was in flight.
    // Merge by seq so a stale/short history snapshot never drops them.
    const merged = mergeHistoryMessages(messages, historyMessages.value)
    const decision = decideHistoryScroll({
      wasSticky,
      previousCount,
      nextCount: merged.length
    })
    historyMessages.value = merged
    historyTotal.value = Math.max(first.total, merged.length)
    if (options.includeDetail === false && activeConversation.value?.oid === oid) {
      activeConversation.value = {
        ...activeConversation.value,
        message_count: Math.max(activeConversation.value.message_count, first.total)
      }
    }
    if (!decision.follow) {
      newMessagesBelow.value += decision.newMessages
    }
    if (pollRunId && pollConversationOid === oid && pollEpoch === epoch) {
      // Re-align to the final merged transcript: never keep a cursor that is
      // higher than what the panel can show, otherwise the next poll skips.
      pollMessageSeq = lastMessageSeq()
    }
    convergePendingUser(merged)
    if (decision.follow) {
      scrollToBottom({ force: true })
    }
  } catch (reason) {
    if (!isCurrent()) return
    // Keep the last good transcript on a refresh failure; the error banner is
    // enough signal and wiping the bubbles would look like data loss.
    historyError.value = errorText(reason, '会话消息读取失败，请重试。')
  } finally {
    if (isCurrent()) historyLoading.value = false
  }
}

function listIsNearBottom(): boolean {
  const element = listRef.value
  if (!element) return stickToBottom.value
  return isNearBottom({
    scrollTop: element.scrollTop,
    clientHeight: element.clientHeight,
    scrollHeight: element.scrollHeight
  })
}

function retryHistory() {
  const oid = activeOid.value
  if (!oid) return
  // 手动刷新沿用点击瞬间的实际滚动位置，不把上滑阅读中的视图拉回底部。
  void loadHistory(oid, viewEpoch, { sticky: listIsNearBottom() })
  // Recover a poll paused after transient failures, then fall back to the
  // active-runs lookup for runs that started/finished elsewhere.
  if (resumePollingFromRecovery()) return
  if (!pollRunId) void adoptActiveRun(oid, viewEpoch)
}

async function createSession(): Promise<string | null> {
  if (creatingSession.value) return null
  creatingSession.value = true
  sessionsError.value = ''
  try {
    // No title: the first user message becomes the title server-side, matching
    // the main client's behavior.
    const created = await createConversation(
      'agent',
      undefined,
      selectedModel.value || undefined
    )
    sessionsToken += 1
    sessionsLoading.value = false
    conversations.value = [
      created,
      ...conversations.value.filter((item) => item.oid !== created.oid)
    ]
    await selectSession(created.oid)
    return created.oid
  } catch (reason) {
    sessionsError.value = errorText(reason, '新建会话失败，请稍后重试。')
    return null
  } finally {
    creatingSession.value = false
  }
}

/* Session renaming (users manage their own conversations) ---------------- */

function focusSessionRenameButton(oid: string) {
  void nextTick(() => {
    document.getElementById(`session-rename-${oid}`)?.focus()
  })
}

function focusSessionRenameInput(oid: string) {
  void nextTick(() => {
    const input = document.getElementById(`session-rename-input-${oid}`) as HTMLInputElement | null
    input?.focus()
    input?.select()
  })
}

async function startRenameSession(conversation: AiConversation) {
  const oid = conversation.oid
  if (!oid || renamingSaving.value || deletingOid.value) return
  if (pendingDeleteOid.value) {
    pendingDeleteOid.value = ''
    deleteError.value = ''
  }
  renamingOid.value = oid
  renameTitle.value = conversation.title || ''
  renameError.value = ''
  await nextTick()
  const input = document.getElementById(`session-rename-input-${oid}`) as HTMLInputElement | null
  input?.focus()
  input?.select()
}

function cancelRenameSession() {
  if (renamingSaving.value) return
  const oid = renamingOid.value
  renamingOid.value = ''
  renameTitle.value = ''
  renameError.value = ''
  if (oid) focusSessionRenameButton(oid)
}

async function submitRenameSession(conversation: AiConversation) {
  const oid = conversation.oid
  if (!oid || renamingSaving.value || renamingOid.value !== oid) return
  const title = renameTitle.value.trim()
  if (!title) {
    renameError.value = '会话名不能为空。'
    focusSessionRenameInput(oid)
    return
  }
  renamingSaving.value = true
  renameError.value = ''
  try {
    const updated = await updateConversation(oid, { title })
    if (renamingOid.value !== oid) return
    conversations.value = conversations.value.map((item) =>
      item.oid === oid ? updated : item
    )
    if (activeOid.value === oid) activeConversation.value = updated
    renamingOid.value = ''
    renameTitle.value = ''
    renameError.value = ''
    focusSessionRenameButton(oid)
  } catch (reason) {
    if (renamingOid.value !== oid) return
    renameError.value = errorText(reason, '重命名会话失败，请重试。')
    focusSessionRenameInput(oid)
  } finally {
    renamingSaving.value = false
  }
}

/* Session deletion (users manage their own conversations) ------------------ */

async function requestDeleteSession(conversation: AiConversation) {
  if (deletingOid.value || renamingSaving.value || !conversation.oid) return
  if (renamingOid.value) {
    renamingOid.value = ''
    renameTitle.value = ''
    renameError.value = ''
  }
  pendingDeleteOid.value = conversation.oid
  deleteError.value = ''
  await nextTick()
  drawerRef.value?.querySelector<HTMLElement>('.session-confirm__cancel')?.focus()
}

function cancelDeleteSession() {
  if (deletingOid.value) return
  const oid = pendingDeleteOid.value
  pendingDeleteOid.value = ''
  deleteError.value = ''
  if (!oid) return
  void nextTick(() => {
    document.getElementById(`session-delete-${oid}`)?.focus()
  })
}

function clearActiveConversation() {
  stopPolling()
  resetRunState()
  clearComposerDraft()
  viewEpoch += 1
  historyToken += 1
  adoptToken += 1
  activeOid.value = ''
  activeConversation.value = null
  historyMessages.value = []
  historyTotal.value = 0
  historyError.value = ''
  historyLoading.value = false
  stickToBottom.value = true
  newMessagesBelow.value = 0
}

async function confirmDeleteSession(conversation: AiConversation) {
  const oid = conversation.oid
  if (!oid || deletingOid.value || pendingDeleteOid.value !== oid) return
  deletingOid.value = oid
  deleteError.value = ''
  try {
    await deleteConversation(oid)
    conversations.value = conversations.value.filter((item) => item.oid !== oid)
    if (pendingDeleteOid.value === oid) pendingDeleteOid.value = ''
    if (activeOid.value === oid) clearActiveConversation()
  } catch (reason) {
    deleteError.value = errorText(reason, '删除会话失败，请重试。')
  } finally {
    if (deletingOid.value === oid) deletingOid.value = ''
  }
}

/* -------------------------------------------------------------------------- */
/* Run polling                                                                */
/* -------------------------------------------------------------------------- */

function isRunActive(status: AiRun['status']): boolean {
  return ACTIVE_RUN_STATUSES.has(status)
}

function isPollCurrent(runId: string, oid: string, epoch: number): boolean {
  return pollRunId === runId && activeOid.value === oid && viewEpoch === epoch
}

function nextPollDelay(): number {
  if (typeof document !== 'undefined' && document.hidden) return POLL_HIDDEN_MS
  if (pollFastTicks > 0) {
    pollFastTicks -= 1
    return POLL_FAST_MS
  }
  return POLL_INTERVAL_MS
}

function pollRetryDelay(): number {
  return Math.min(
    POLL_RETRY_MAX_MS,
    POLL_INTERVAL_MS * 2 ** Math.max(0, pollFailures - 1)
  )
}

function clearPollTimer() {
  if (pollTimer) {
    clearTimeout(pollTimer)
    pollTimer = null
  }
}

function abortPollRequest() {
  if (pollAbort) {
    pollAbort.abort()
    pollAbort = null
  }
}

function schedulePoll(delay: number) {
  clearPollTimer()
  pollTimer = setTimeout(() => {
    pollTimer = null
    void pollTick()
  }, delay)
}

function stopPolling() {
  clearPollTimer()
  abortPollRequest()
  pollRunId = ''
  pollConversationOid = ''
  pollEpoch = 0
  pollAfterRound = 0
  pollMessageSeq = 0
  pollFastTicks = 0
  pollFailures = 0
  pollRecoverable = false
}

function pausePollingForRecovery() {
  clearPollTimer()
  abortPollRequest()
  pollRecoverable = true
}

function resumePollingFromRecovery(): boolean {
  if (!pollRecoverable) return false
  if (!pollRunId || activeOid.value !== pollConversationOid || viewEpoch !== pollEpoch) {
    pollRecoverable = false
    return false
  }
  pollRecoverable = false
  pollFailures = 0
  runError.value = ''
  void pollTick()
  return true
}

function handleVisibilityChange() {
  if (typeof document !== 'undefined' && document.hidden) return
  resumePollingFromRecovery()
}

function handleOnline() {
  resumePollingFromRecovery()
}

function startPolling(runId: string, oid: string, epoch: number, afterRound = 0) {
  stopPolling()
  pollRunId = runId
  pollConversationOid = oid
  pollEpoch = epoch
  pollAfterRound = Math.max(0, afterRound)
  pollMessageSeq = lastMessageSeq()
  pollFastTicks = POLL_FAST_TICKS
  pollFailures = 0
  pollRecoverable = false
  schedulePoll(POLL_FAST_MS)
}

function errorStatusOf(reason: unknown): number {
  if (reason instanceof ApiError) return reason.status
  if (reason && typeof reason === 'object' && 'status' in reason) {
    const status = (reason as { status?: unknown }).status
    return typeof status === 'number' ? status : 0
  }
  return 0
}

function errorCodeOf(reason: unknown): string {
  if (reason instanceof ApiError) return reason.code
  if (reason && typeof reason === 'object' && 'code' in reason) {
    const code = (reason as { code?: unknown }).code
    return typeof code === 'string' ? code : ''
  }
  return ''
}

function isUserBannedError(reason: unknown): boolean {
  const status = errorStatusOf(reason)
  const code = errorCodeOf(reason).trim()
  if (code === 'USER_BANNED') return true
  if (status !== 403) return false
  if (reason instanceof Error && reason.message.trim() === 'USER_BANNED') return true
  if (reason && typeof reason === 'object' && 'message' in reason) {
    const message = (reason as { message?: unknown }).message
    return typeof message === 'string' && message.trim() === 'USER_BANNED'
  }
  return false
}

function markAccountBanned() {
  accountBanned.value = true
  clearPollTimer()
  abortPollRequest()
  pollRunId = ''
  pollConversationOid = ''
  pollEpoch = 0
  pollFailures = 0
  pollRecoverable = false
  if (activeRun.value && isRunActive(activeRun.value.status)) {
    activeRun.value = {
      ...activeRun.value,
      status: 'failed',
      error_code: 'USER_BANNED',
      error_message: 'USER_BANNED'
    }
  }
  runError.value = '当前账号已被封禁，无法继续使用智能体。'
}

function handleUnauthorizedError(reason: unknown) {
  stopPolling()
  try {
    if (localStorage.getItem('token')) localStorage.removeItem('token')
  } catch {
    // ignore storage failures
  }
  runError.value = errorText(reason, '登录状态已失效，请重新登录。')
}

async function pollTick() {
  const runId = pollRunId
  const oid = pollConversationOid
  const epoch = pollEpoch
  if (!runId) return

  const controller = new AbortController()
  abortPollRequest()
  pollAbort = controller
  try {
    const detail = await fetchRunDetail(
      runId,
      pollAfterRound,
      pollMessageSeq,
      controller.signal
    )
    if (controller.signal.aborted) return
    if (!isPollCurrent(runId, oid, epoch)) return

    activeRun.value = detail.run
    pollAfterRound = Math.max(pollAfterRound, detail.run.rounds)
    const added = appendMessages(detail.messages)
    pollMessageSeq = Math.max(pollMessageSeq, lastMessageSeq())
    pollFailures = 0
    pollRecoverable = false
    noteIncomingMessages(added)

    if (TERMINAL_RUN_STATUSES.has(detail.run.status)) {
      finishRun(detail, oid, epoch)
      return
    }
    schedulePoll(nextPollDelay())
  } catch (error) {
    if (controller.signal.aborted) return
    if (!isPollCurrent(runId, oid, epoch)) return
    const status = errorStatusOf(error)
    if (isUserBannedError(error)) {
      markAccountBanned()
      return
    }
    if (status === 401) {
      handleUnauthorizedError(error)
      return
    }
    if (status === 403) {
      stopPolling()
      runError.value = errorText(error, '无权查看该会话的执行进度。')
      return
    }
    if (status === 404) {
      stopPolling()
      runError.value = errorText(error, '这次执行记录已不存在。')
      return
    }
    pollFailures += 1
    if (pollFailures >= POLL_MAX_FAILURES) {
      pausePollingForRecovery()
      runError.value = errorText(error, '执行进度读取失败，请刷新会话重试。')
      return
    }
    schedulePoll(pollRetryDelay())
  } finally {
    if (pollAbort === controller) pollAbort = null
  }
}

function finishRun(detail: AiRunDetail, oid: string, epoch: number) {
  stopPolling()
  activeRun.value = detail.run
  pendingUser.value = ''
  pendingUserOid.value = ''
  if (detail.run.status === 'failed' || detail.run.status === 'interrupted') {
    if (detail.run.error_code) {
      const copy = resolveProAiErrorCopy(detail.run.error_code, detail.run.error_message || '', 0)
      runError.value = `${copy.title}：${copy.hint}`
    } else {
      runError.value = detail.run.error_message || '这次执行没有正常完成。'
    }
  } else if (detail.run.status === 'cancelled') {
    runError.value = ''
  }

  if (activeOid.value !== oid || viewEpoch !== epoch) return
  // Reload the tail so the final assistant/tool messages are present even if the
  // last poll raced the terminal write; also refreshes title/message_count.
  void loadHistory(oid, epoch)
  void loadSessions()
}

/** Resume an active run after selecting/reloading a conversation. */
async function adoptActiveRun(oid: string, epoch: number) {
  if (sessionIsLegacyChat.value) return
  const token = ++adoptToken
  resuming.value = true
  try {
    const runs = await fetchActiveRuns()
    if (token !== adoptToken || activeOid.value !== oid || viewEpoch !== epoch) return
    const run = runs.find(
      (item) => item.conversation_oid === oid && isRunActive(item.status)
    )
    if (!run) {
      // A previous poll may have missed the terminal write. Reload when we
      // held a running state, and also reconcile once after a fresh selection:
      // a run that finished between loadHistory and this lookup would leave
      // its final reply missing if we returned early here.
      const current = activeRun.value
      const hadActive =
        current !== null &&
        current.conversation_oid === oid &&
        isRunActive(current.status)
      if (hadActive || pollRunId) {
        stopPolling()
        if (hadActive) activeRun.value = null
        void loadHistory(oid, epoch)
      } else if (
        !historyLoading.value &&
        activeOid.value === oid &&
        viewEpoch === epoch
      ) {
        void loadHistory(oid, epoch, { includeDetail: false })
      }
      return
    }
    activeRun.value = run
    runError.value = ''
    startPolling(run.oid, oid, epoch, run.rounds)
  } catch {
    // Best-effort only: a failed resume must not block reading history.
  } finally {
    if (
      token === adoptToken &&
      activeOid.value === oid &&
      viewEpoch === epoch
    ) {
      resuming.value = false
    }
  }
}

/* -------------------------------------------------------------------------- */
/* Send                                                                       */
/* -------------------------------------------------------------------------- */

function placeholderRun(
  result: AiRunSubmitResult,
  oid: string,
  requestedProvider: string | null = null
): AiRun {
  return {
    oid: result.run_id,
    conversation_oid: oid,
    status: result.status,
    model: activeConversation.value?.model ?? null,
    requested_provider: requestedProvider,
    provider: result.provider ?? null,
    stop_reason: null,
    rounds: 0,
    error_code: null,
    error_message: null,
    result_message_oid: null,
    prompt_tokens: 0,
    completion_tokens: 0,
    total_tokens: 0,
    cancel_requested: false,
    created_at: '',
    started_at: null,
    finished_at: null
  }
}

async function send(retryOptions?: { content: string; clientMsgId: string }) {
  if (!retryOptions && !canSend.value) return
  if (accountBanned.value || providerMismatchNotice.value) return

  const oid = activeOid.value
  const text = (retryOptions ? retryOptions.content : input.value).trim()
  if (!oid || !text) return
  if (submitting.value || runActive.value || resuming.value || historyLoading.value || sessionIsLegacyChat.value) {
    return
  }
  if (uploadingImages.value) {
    imageError.value = '照片还在处理，请稍候。'
    return
  }

  const epoch = viewEpoch
  const token = ++submitToken
  const reuseSameKey =
    retryOptions?.clientMsgId ||
    (lastFailedClientMsgId.value && lastFailedPrompt.value === text ? lastFailedClientMsgId.value : '')
  const clientMsgId = reuseSameKey || newClientMsgId()

  runError.value = ''
  lastFailedPrompt.value = ''
  lastFailedClientMsgId.value = ''
  pendingUser.value = text
  pendingUserOid.value = ''
  if (!retryOptions) input.value = ''
  submitting.value = true
  scrollToBottom({ force: true })

  const activeProvider =
    adminUser.value && selectedProvider.value ? selectedProvider.value : null
  const pendingIds = [...pendingImageIds.value]
  const inlineImages: Array<{ id: string; dataUrl: string }> = []
  try {
    for (const id of pendingIds) {
      const entry = pendingImageBlobs.get(id)
      const blob = entry?.blob ?? (await loadAgentImage(id))
      if (!blob) throw new Error('图片缓存已失效，请重新选择。')
      inlineImages.push({ id, dataUrl: await blobToDataUrl(blob) })
    }
  } catch (error) {
    if (token === submitToken && epoch === viewEpoch && activeOid.value === oid) {
      pendingUser.value = ''
      pendingUserOid.value = ''
      if (!input.value) input.value = text
      lastFailedPrompt.value = text
      lastFailedClientMsgId.value = clientMsgId
      runError.value = errorText(error, '图片读取失败，请重试。')
    }
    if (token === submitToken) submitting.value = false
    return
  }
  const submit = () =>
    submitRun(oid, text, {
      clientMsgId,
      ...(inlineImages.length ? { inlineImages } : {}),
      ...(activeProvider ? { provider: activeProvider } : {})
    })

  try {
    let result: AiRunSubmitResult | null = null
    try {
      result = await submit()
    } catch (error) {
      if (!(error instanceof ApiError) || error.code !== 'AI_AGENT_UNLOCK_REQUIRED') {
        throw error
      }
      if (token !== submitToken || epoch !== viewEpoch || activeOid.value !== oid) return
      // The agent send path is password-gated server-side (30-minute window).
      const unlocked = (await unlockDialog.value?.request()) ?? false
      if (!unlocked) {
        if (token === submitToken && epoch === viewEpoch && activeOid.value === oid) {
          pendingUser.value = ''
          if (!input.value) input.value = text
          lastFailedPrompt.value = text
          lastFailedClientMsgId.value = clientMsgId
          runError.value = '发送前需要解锁智能体权限（账号密码，30 分钟有效）。'
        }
        return
      }
      if (token !== submitToken || epoch !== viewEpoch || activeOid.value !== oid) return
      // Reuse the same idempotency key: the server returns the same run/message
      // if the first attempt had actually landed before the unlock rejection.
      result = await submit()
    }

    if (!result) return
    if (token !== submitToken || epoch !== viewEpoch || activeOid.value !== oid) return

    lastFailedPrompt.value = ''
    lastFailedClientMsgId.value = ''
    resetComposerImages()
    pendingUserOid.value = result.message_oid
    const alreadyVisible = historyMessages.value.some(
      (message) => message.oid === result.message_oid
    )
    if (alreadyVisible) {
      pendingUser.value = ''
      pendingUserOid.value = ''
    }
    activeRun.value = placeholderRun(result, oid, activeProvider)
    startPolling(result.run_id, oid, epoch)
    // The first message sets the server-side title; refresh the rail for it.
    void loadSessions()
  } catch (error) {
    if (token === submitToken && epoch === viewEpoch && activeOid.value === oid) {
      pendingUser.value = ''
      pendingUserOid.value = ''
      if (!input.value) input.value = text
      lastFailedPrompt.value = text
      lastFailedClientMsgId.value = clientMsgId
      if (isUserBannedError(error)) {
        accountBanned.value = true
        runError.value = '当前账号已被封禁，无法继续使用智能体。'
      } else if (errorStatusOf(error) === 401) {
        handleUnauthorizedError(error)
      } else {
        runError.value = errorText(error, '消息发送失败，请重试。')
      }
    }
  } finally {
    if (token === submitToken) submitting.value = false
  }
}

function sendFromInput() {
  void send()
}

function retryLastSubmit() {
  const text = (lastFailedPrompt.value || input.value).trim()
  if (!text) return
  void send({
    content: text,
    clientMsgId: lastFailedClientMsgId.value || newClientMsgId()
  })
}

async function cancelCurrentRun() {
  const run = activeRun.value
  if (!run || !isRunActive(run.status)) return
  try {
    await cancelRun(run.oid)
    const current = activeRun.value
    if (current && current.oid === run.oid) {
      activeRun.value = { ...current, cancel_requested: true }
    }
  } catch (error) {
    runError.value = errorText(error, '停止失败，请稍后重试。')
  }
}

/* -------------------------------------------------------------------------- */
/* Lifecycle                                                                  */
/* -------------------------------------------------------------------------- */

function beginProgrammaticScroll() {
  programmaticScroll = true
  if (programmaticScrollTimer) clearTimeout(programmaticScrollTimer)
  // 不支持 scrollend 的浏览器的回退方案：平滑滚动一般 <500ms。
  programmaticScrollTimer = setTimeout(endProgrammaticScroll, 600)
}

function endProgrammaticScroll() {
  if (programmaticScrollTimer) {
    clearTimeout(programmaticScrollTimer)
    programmaticScrollTimer = null
  }
  programmaticScroll = false
  const element = listRef.value
  if (!element) return
  stickToBottom.value = resolveScrollStick(false, stickToBottom.value, {
    scrollTop: element.scrollTop,
    clientHeight: element.clientHeight,
    scrollHeight: element.scrollHeight
  })
  if (stickToBottom.value) newMessagesBelow.value = 0
}

function scrollToBottom(options: { force?: boolean } = {}) {
  const oid = activeOid.value
  const force = options.force === true
  if (!force && !stickToBottom.value) return
  stickToBottom.value = true
  newMessagesBelow.value = 0
  beginProgrammaticScroll()
  void nextTick(() => {
    if (oid !== activeOid.value) return
    const element = listRef.value
    if (element) element.scrollTop = element.scrollHeight
  })
}

function handleListScroll() {
  if (programmaticScroll) return
  const element = listRef.value
  if (!element) return
  const near = resolveScrollStick(false, stickToBottom.value, {
    scrollTop: element.scrollTop,
    clientHeight: element.clientHeight,
    scrollHeight: element.scrollHeight
  })
  stickToBottom.value = near
  if (near) newMessagesBelow.value = 0
}

function noteIncomingMessages(count: number) {
  if (count <= 0) return
  if (stickToBottom.value) {
    scrollToBottom()
    return
  }
  newMessagesBelow.value += count
}

function onCompositionStart() {
  composing.value = true
}

function onCompositionEnd() {
  composing.value = false
}

function handleKeydown(event: KeyboardEvent) {
  if (composing.value || event.isComposing) return
  if (event.key === 'Enter' && !event.shiftKey) {
    event.preventDefault()
    void send()
  }
}

onMounted(() => {
  window.addEventListener('keydown', handleGlobalKeydown)
  document.addEventListener('visibilitychange', handleVisibilityChange)
  window.addEventListener('online', handleOnline)
  if (typeof window.matchMedia === 'function') {
    desktopMediaQuery = window.matchMedia('(min-width: 769px)')
    desktopMediaQuery.addEventListener('change', handleDesktopViewportChange)
  }
  void loadModels()
  void loadSessions()
  void loadSystemPromptInjection()
  void resumeActiveRunOnMount()
})

/**
 * After a remount (tab switch/reload) pick up the user's in-flight run and
 * select its conversation. Without this, the run keeps going server-side but the
 * fresh panel would show no progress until the user clicks the session again.
 */
async function resumeActiveRunOnMount() {
  const epoch = viewEpoch
  try {
    const runs = await fetchActiveRuns()
    if (epoch !== viewEpoch || activeOid.value) return
    const run = runs.find((item) => isRunActive(item.status) && item.conversation_oid)
    if (!run) return
    await selectSession(run.conversation_oid, { initialActiveRun: run })
  } catch {
    // No active run / feature unavailable: stay on the empty state.
  }
}

onUnmounted(() => {
  unmounted = true
  window.removeEventListener('keydown', handleGlobalKeydown)
  document.removeEventListener('visibilitychange', handleVisibilityChange)
  window.removeEventListener('online', handleOnline)
  desktopMediaQuery?.removeEventListener('change', handleDesktopViewportChange)
  desktopMediaQuery = null
  if (programmaticScrollTimer) {
    clearTimeout(programmaticScrollTimer)
    programmaticScrollTimer = null
  }
  assistantMarkdownCache.clear()
  clearPendingImages()
  clearMessageThumbs()
  if (mobileSessionsOpen.value) {
    mobileSessionsOpen.value = false
    unlockBodyScroll()
  }
  // Invalidate/settle every in-flight load, submit, and poll before releasing.
  viewEpoch += 1
  historyToken += 1
  sessionsToken += 1
  submitToken += 1
  adoptToken += 1
  unlockDialog.value?.cancel()
  stopPolling()
})
</script>

<template>
  <div class="ai-chat-panel">
    <div
      v-if="mobileSessionsOpen"
      class="session-drawer-mask"
      aria-hidden="true"
      @click="closeMobileSessions()"
    ></div>
    <div class="chat-layout">
      <!-- Session rail (desktop sidebar / mobile collapsible drawer) -->
      <aside
        id="pro-chat-session-rail"
        ref="drawerRef"
        class="session-rail"
        :class="{ 'is-mobile-open': mobileSessionsOpen }"
        :role="mobileSessionsOpen ? 'dialog' : undefined"
        :aria-modal="mobileSessionsOpen ? 'true' : undefined"
        aria-label="持久会话"
        @keydown="handleDrawerKeydown"
      >
        <div class="session-rail__head">
          <span class="session-rail__title">持久会话</span>
          <div class="session-rail__actions">
            <button
              type="button"
              class="ghost-button ghost-button--small"
              aria-label="新建会话"
              :disabled="creatingSession"
              @click="createSession"
            >
              {{ creatingSession ? '新建中…' : '新建' }}
            </button>
            <button
              type="button"
              class="ghost-button ghost-button--small"
              aria-label="刷新会话列表"
              :disabled="sessionsLoading"
              @click="loadSessions"
            >
              {{ sessionsLoading ? '刷新中…' : '刷新' }}
            </button>
            <button
              type="button"
              class="ghost-button ghost-button--small session-drawer-close"
              aria-label="关闭会话列表"
              @click="closeMobileSessions()"
            >
              关闭
            </button>
          </div>
        </div>

        <BubbleFeedback
          v-if="sessionsError"
          class="session-note glass-feedback--error"
          role="alert"
        >
          {{ sessionsError }}
        </BubbleFeedback>

        <p v-if="sessionsLoading && !conversations.length" class="session-note">
          正在读取会话…
        </p>
        <p v-else-if="!conversations.length" class="session-note">
          还没有持久会话。新建后，发送的消息会写入服务端。
        </p>
        <ul v-else class="session-list">
          <li
            v-for="conversation in conversations"
            :key="conversation.oid"
            class="session-row"
            :class="{
              'is-active': conversation.oid === activeOid,
              'is-confirming': pendingDeleteOid === conversation.oid,
              'is-editing': renamingOid === conversation.oid
            }"
          >
            <form
              v-if="renamingOid === conversation.oid"
              class="session-rename"
              :aria-label="`重命名会话 ${conversation.title || '未命名会话'}`"
              @submit.prevent="submitRenameSession(conversation)"
            >
              <input
                :id="`session-rename-input-${conversation.oid}`"
                v-model="renameTitle"
                class="session-rename__input"
                type="text"
                :maxlength="RENAME_MAX_LENGTH"
                autocomplete="off"
                aria-label="会话名称"
                :disabled="renamingSaving"
                @keydown.enter.prevent="submitRenameSession(conversation)"
                @keydown.esc.prevent="cancelRenameSession()"
              />
              <BubbleFeedback
                v-if="renameError"
                class="glass-feedback--error session-rename__error"
                role="alert"
              >
                {{ renameError }}
              </BubbleFeedback>
              <div class="session-rename__actions">
                <button
                  type="button"
                  class="ghost-button ghost-button--small session-rename__cancel"
                  :disabled="renamingSaving"
                  @click="cancelRenameSession()"
                >
                  取消
                </button>
                <button
                  type="submit"
                  class="primary-button session-rename__save"
                  :disabled="renamingSaving"
                >
                  <span
                    v-if="renamingSaving"
                    class="spinner"
                    aria-hidden="true"
                  ></span>
                  {{ renamingSaving ? '保存中…' : '保存' }}
                </button>
              </div>
            </form>
            <div v-else class="session-row__main">
              <button
                type="button"
                class="session-item"
                :class="{ 'is-active': conversation.oid === activeOid }"
                :aria-current="conversation.oid === activeOid ? 'true' : undefined"
                @click="selectSession(conversation.oid)"
              >
                <span class="session-item__title">
                  {{ conversation.title || '未命名会话' }}
                </span>
                <span class="session-item__meta">
                  <span class="session-badge">
                    {{ conversation.mode === 'agent' ? '智能体' : '历史' }}
                  </span>
                  <span>{{ conversation.message_count }} 条</span>
                  <span>{{ formatSessionTime(conversation.updated_at) }}</span>
                </span>
              </button>
              <button
                :id="`session-rename-${conversation.oid}`"
                type="button"
                class="session-rename-button"
                :aria-label="`重命名会话 ${conversation.title || '未命名会话'}`"
                :title="`重命名会话：${conversation.title || '未命名会话'}`"
                :disabled="deletingOid !== '' || renamingSaving"
                @click="startRenameSession(conversation)"
              >
                <svg width="15" height="15" viewBox="0 0 24 24" fill="none" aria-hidden="true">
                  <path
                    d="M4 20h4l10.5-10.5a2.1 2.1 0 0 0-3-3L5 17v3zM13.5 6.5l3 3"
                    stroke="currentColor"
                    stroke-width="1.7"
                    stroke-linecap="round"
                    stroke-linejoin="round"
                  />
                </svg>
              </button>
              <button
                :id="`session-delete-${conversation.oid}`"
                type="button"
                class="session-delete"
                :aria-label="`删除会话 ${conversation.title || '未命名会话'}`"
                :title="`删除会话：${conversation.title || '未命名会话'}`"
                :disabled="deletingOid !== '' || renamingSaving"
                @click="requestDeleteSession(conversation)"
              >
                <svg width="15" height="15" viewBox="0 0 24 24" fill="none" aria-hidden="true">
                  <path
                    d="M4 7h16M9 7V4h6v3M7 7l1 13h8l1-13M10 11v5M14 11v5"
                    stroke="currentColor"
                    stroke-width="1.7"
                    stroke-linecap="round"
                    stroke-linejoin="round"
                  />
                </svg>
              </button>
            </div>
            <div
              v-if="pendingDeleteOid === conversation.oid && renamingOid !== conversation.oid"
              class="session-confirm"
              role="group"
              :aria-label="`确认删除会话 ${conversation.title || '未命名会话'}`"
            >
              <p class="session-confirm__text">
                删除「{{ conversation.title || '未命名会话' }}」？消息与运行记录会一并删除，无法恢复。
              </p>
              <BubbleFeedback
                v-if="deleteError"
                class="glass-feedback--error session-confirm__error"
                role="alert"
              >
                {{ deleteError }}
              </BubbleFeedback>
              <div class="session-confirm__actions">
                <button
                  type="button"
                  class="ghost-button ghost-button--small session-confirm__cancel"
                  :disabled="deletingOid === conversation.oid"
                  @click="cancelDeleteSession"
                >
                  取消
                </button>
                <button
                  type="button"
                  class="danger-button danger-button--solid session-confirm__danger"
                  :disabled="deletingOid === conversation.oid"
                  @click="confirmDeleteSession(conversation)"
                >
                  <span
                    v-if="deletingOid === conversation.oid"
                    class="spinner"
                    aria-hidden="true"
                  ></span>
                  {{ deletingOid === conversation.oid ? '删除中…' : '确认删除' }}
                </button>
              </div>
            </div>
          </li>
        </ul>
        <p class="session-rail__footnote">
          会话按当前账号隔离；消息与回答写入服务端，刷新后可继续。
        </p>
      </aside>

      <!-- Chat column -->
      <div class="chat-main">
        <!-- Controls -->
        <div class="chat-controls">
          <div class="control-row">
            <button
              type="button"
              class="ghost-button ghost-button--small session-drawer-toggle"
              :aria-expanded="mobileSessionsOpen"
              aria-controls="pro-chat-session-rail"
              aria-haspopup="dialog"
              :aria-label="mobileSessionsOpen ? '关闭会话列表' : '打开会话列表'"
              @click="mobileSessionsOpen ? closeMobileSessions() : openMobileSessions()"
            >
              会话（{{ conversations.length }}）
            </button>
            <label for="chat-model-select" class="control-label">
              {{ activeOid ? '新建模型' : '模型' }}
            </label>
            <select
              id="chat-model-select"
              v-model="selectedModel"
              class="model-select"
              aria-label="选择对话模型"
              :disabled="modelsLoading || !hasModels"
            >
              <option v-if="modelsLoading" value="" disabled>加载中…</option>
              <option v-else-if="!hasModels" value="" disabled>无可用模型</option>
              <option v-for="model in filteredModels" :key="model.id" :value="model.id">
                {{ model.id }}
              </option>
            </select>
            <template v-if="adminUser">
              <label for="chat-provider-select" class="control-label">服务商</label>
              <select
                id="chat-provider-select"
                :value="selectedProvider"
                class="provider-select"
                aria-label="选择服务商"
                :disabled="modelsLoading || runActive"
                @change="onProviderChange"
              >
                <option value="">自动</option>
                <option v-for="provider in providerOptions" :key="provider" :value="provider">
                  {{ provider }}
                </option>
              </select>
              <button
                type="button"
                class="ghost-button ghost-button--small system-prompt-toggle"
                :class="{ 'is-on': systemPromptInjection }"
                role="switch"
                :aria-checked="systemPromptInjection"
                aria-label="系统提示词注入"
                title="全局设置：关闭后 AI 助手会话不再注入内置系统提示词"
                :disabled="!systemPromptLoaded || systemPromptSaving"
                @click="toggleSystemPromptInjection"
              >
                {{
                  systemPromptSaving
                    ? '保存中…'
                    : `系统提示词注入：${systemPromptInjection ? '开' : '关'}`
                }}
              </button>
            </template>
            <button
              type="button"
              class="ghost-button ghost-button--small"
              aria-label="刷新模型列表"
              :disabled="modelsLoading"
              @click="loadModels"
            >
              {{ modelsLoading ? '刷新中…' : '刷新' }}
            </button>
            <span v-if="activeOid" class="control-session">
              当前会话模型 · {{ activeConversation?.model || '服务端默认' }}（锁定）
            </span>
            <span v-else class="control-session">
              新建会话将使用 {{ selectedModel || '服务端默认' }}
            </span>
          </div>

          <div class="control-row">
            <span class="control-hint">
              消息与回答会写入当前会话，刷新后仍可查看。
              <template v-if="adminUser">指定服务商仅对后续提交的运行生效。</template>
            </span>
            <button
              type="button"
              class="ghost-button ghost-button--small"
              aria-label="刷新会话消息"
              :disabled="!activeOid || historyLoading"
              @click="retryHistory"
            >
              {{ historyLoading ? '读取中…' : '刷新消息' }}
            </button>
          </div>

          <div
            v-if="
              adminUser &&
              (providerMismatchNotice ||
                providerReResolveNotice ||
                providerNotice ||
                systemPromptError ||
                systemPromptNotice)
            "
            class="provider-notice-row"
          >
            <p
              class="provider-notice"
              :class="{
                'provider-notice--error':
                  !providerMismatchNotice &&
                  !providerReResolveNotice &&
                  !providerNotice &&
                  Boolean(systemPromptError)
              }"
              role="status"
            >
              {{
                providerMismatchNotice ||
                providerReResolveNotice ||
                providerNotice ||
                systemPromptError ||
                systemPromptNotice
              }}
            </p>
            <button
              v-if="providerMismatchNotice"
              type="button"
              class="ghost-button ghost-button--small"
              @click="resetProviderToAuto"
            >
              切回自动
            </button>
          </div>
        </div>

        <!-- Model error -->
        <div v-if="modelsError && !modelsLoading" class="error-banner">
          <BubbleFeedback class="glass-feedback--error" role="alert">{{ modelsError }}</BubbleFeedback>
          <button type="button" class="ghost-button ghost-button--small" @click="loadModels">
            重试
          </button>
        </div>

        <!-- Messages -->
        <div
          ref="listRef"
          class="chat-list"
          role="log"
          aria-live="polite"
          aria-atomic="false"
          @scroll.passive="handleListScroll"
          @scrollend="endProgrammaticScroll"
        >
          <div v-if="activeOid" class="history-head">
            <span class="history-head__title">{{ activeConversationTitle }}</span>
            <span class="history-head__meta">
              <template v-if="historyLoading">正在加载消息…</template>
              <template v-else>共 {{ historyTotal }} 条消息</template>
            </span>
          </div>

          <div v-if="historyError" class="history-error" role="alert">
            <BubbleFeedback class="glass-feedback--error">
              {{ historyError }}
            </BubbleFeedback>
            <button
              type="button"
              class="ghost-button ghost-button--small"
              @click="retryHistory"
            >
              重试
            </button>
          </div>

          <div v-if="runError" class="history-error" role="alert">
            <BubbleFeedback class="glass-feedback--error">{{ runError }}</BubbleFeedback>
            <button
              v-if="lastFailedPrompt && !submitting && !runActive && !accountBanned"
              type="button"
              class="ghost-button ghost-button--small"
              aria-label="重试发送失败的消息"
              @click="retryLastSubmit"
            >
              重试
            </button>
          </div>

          <div
            v-if="historyLoading && !historyMessages.length"
            class="history-loading"
          >
            <ProLoadingIndicator label="正在读取会话消息…" />
          </div>
          <p
            v-else-if="
              activeOid &&
              !historyMessages.length &&
              !historyError &&
              !pendingUser &&
              !runActive
            "
            class="history-empty"
          >
            这个会话还没有消息。
          </p>

          <p v-if="sessionIsLegacyChat" class="history-empty">
            历史 chat 会话已下线，只能查看与整理，不能继续发送。
          </p>

          <div v-if="activeRun" class="run-status" :class="{ 'is-active': runActive }">
            <span v-if="runActive" class="spinner" aria-hidden="true"></span>
            <span class="run-status__text">{{ runStatusText }}</span>
            <span class="run-status__hint">
              请求服务商：{{ activeRun.requested_provider || '自动' }}
              · 实际服务商：{{ activeRun.provider || (runActive ? '待分配' : '—') }}
              · 模型：{{ activeRun.model || activeConversation?.model || '服务端默认' }}
            </span>
            <span v-if="runActive" class="run-status__hint">
              回答会在轮次结束时写入会话
            </span>
            <span v-else-if="runTokens > 0" class="run-status__hint">
              {{ runTokens }} tokens
            </span>
          </div>

          <div
            v-for="message in historyMessages"
            :key="`history-${message.oid || message.seq}`"
            class="chat-turn"
            :class="historyRoleClass(message)"
          >
            <div class="turn-header">
              <span class="turn-role">{{ historyRoleLabel(message) }}</span>
              <span class="turn-status">{{ formatSessionTime(message.created_at) }}</span>
            </div>
            <div class="turn-content">
              <details v-if="message.role === 'tool'" class="turn-tool">
                <summary class="turn-tool__summary">
                  {{ message.tool_name ? `查看工具结果 · ${message.tool_name}` : '查看工具结果' }}
                </summary>
                <pre class="turn-tool__body">{{ message.content || '（无输出）' }}</pre>
              </details>
              <template v-else-if="message.role === 'assistant'">
                <details v-if="message.reasoning" class="turn-reasoning">
                  <summary class="turn-reasoning__summary">思考过程</summary>
                  <pre class="turn-reasoning__body">{{ message.reasoning }}</pre>
                </details>
                <!-- eslint-disable vue/no-v-html -->
                <div
                  v-if="message.content"
                  class="turn-text turn-markdown"
                  v-html="renderAssistantMarkdown(message.content)"
                ></div>
                <!-- eslint-enable vue/no-v-html -->
                <p v-else class="turn-text">（无文本内容）</p>
              </template>
              <template v-else>
                <div
                  v-if="userContentOf(message).oids.length || userContentOf(message).images.length"
                  class="turn-images"
                >
                  <img
                    v-for="image in userContentOf(message).images"
                    v-show="messageImageUrls[image.id]"
                    :key="image.id"
                    :src="messageImageUrls[image.id]"
                    class="turn-image"
                    alt="用户上传的图片"
                    loading="lazy"
                  />
                  <img
                    v-for="oid in userContentOf(message).oids"
                    v-show="messageThumbs[oid]"
                    :key="oid"
                    :src="messageThumbs[oid]"
                    class="turn-image"
                    alt="用户上传的图片"
                    loading="lazy"
                  />
                </div>
                <p v-if="userContentOf(message).text" class="turn-text">
                  {{ userContentOf(message).text }}
                </p>
                <p
                  v-else-if="
                    !userContentOf(message).oids.length &&
                    !userContentOf(message).images.length
                  "
                  class="turn-text"
                >
                  （无文本内容）
                </p>
              </template>
            </div>
          </div>

          <div v-if="pendingUser" class="chat-turn user pending">
            <div class="turn-header">
              <span class="turn-role">我</span>
              <span class="turn-status" role="status">
                <span class="spinner" aria-hidden="true"></span>
                发送中…
              </span>
            </div>
            <div class="turn-content">
              <div v-if="pendingImageItems.length" class="turn-images">
                <img
                  v-for="item in pendingImageItems"
                  :key="`pending-${item.oid}`"
                  :src="item.preview"
                  class="turn-image"
                  alt="待发送图片"
                />
              </div>
              <p class="turn-text">{{ pendingUser }}</p>
            </div>
          </div>

          <div v-if="isEmpty" class="empty-state">
            <svg width="64" height="64" viewBox="0 0 24 24" fill="none" aria-hidden="true">
              <path
                d="M21 15a2 2 0 0 1-2 2H7l-4 4V5a2 2 0 0 1 2-2h14a2 2 0 0 1 2 2z"
                stroke="currentColor"
                stroke-width="1.5"
                stroke-linecap="round"
                stroke-linejoin="round"
                fill="none"
              />
            </svg>
            <p class="empty-hint">
              {{
                !activeOid
                  ? '新建或选择一个会话后开始对话'
                  : sessionIsLegacyChat
                    ? '历史 chat 会话只读'
                    : '输入消息开始对话；回答会写入服务端会话'
              }}
            </p>
          </div>
        </div>

        <button
          v-if="!stickToBottom"
          type="button"
          class="scroll-to-bottom"
          aria-label="回到底部"
          @click="scrollToBottom({ force: true })"
        >
          <svg width="14" height="14" viewBox="0 0 16 16" fill="none" aria-hidden="true">
            <path
              d="M8 3v10m0 0l4-4m-4 4L4 9"
              stroke="currentColor"
              stroke-width="1.6"
              stroke-linecap="round"
              stroke-linejoin="round"
            />
          </svg>
          {{ newMessagesBelow > 0 ? `${newMessagesBelow} 条新消息，回到底部` : '回到底部' }}
        </button>

        <!-- Input -->
        <div class="chat-input-area">
          <div
            v-if="pendingImageItems.length || uploadingImages"
            class="chat-pending-images"
            aria-label="待发送照片"
          >
            <div
              v-for="item in pendingImageItems"
              :key="item.oid"
              class="chat-pending-image"
            >
              <img :src="item.preview" alt="待发送图片" />
              <button
                type="button"
                class="chat-pending-image__remove"
                aria-label="移除图片"
                :disabled="uploadingImages"
                @click="removePendingImage(item.oid)"
              >
                ×
              </button>
            </div>
            <span v-if="uploadingImages" class="chat-pending-status" role="status">
              <span class="spinner" aria-hidden="true"></span>
              照片处理中…
            </span>
            <span v-else class="chat-pending-count">
              待发送 {{ pendingImageIds.length }}/{{ MAX_AGENT_IMAGES }}
            </span>
          </div>
          <BubbleFeedback
            v-if="imageError"
            class="glass-feedback--error image-error"
            role="alert"
          >
            {{ imageError }}
          </BubbleFeedback>
          <textarea
            v-model="input"
            class="chat-input"
            aria-label="输入对话消息"
            placeholder="输入消息…按 Enter 发送，Shift+Enter 换行"
            rows="3"
            maxlength="20000"
            :disabled="submitting || !activeOid || sessionIsLegacyChat || accountBanned"
            @keydown="handleKeydown"
            @compositionstart="onCompositionStart"
            @compositionend="onCompositionEnd"
          ></textarea>
          <div class="input-actions">
            <span class="input-hint">
              {{
                !activeOid
                  ? '先新建或选择一个会话'
                  : accountBanned
                    ? '当前账号已被封禁'
                    : sessionIsLegacyChat
                      ? '历史 chat 会话只读'
                      : uploadingImages
                        ? '照片处理中…'
                        : runActive
                          ? '正在生成，可停止或等待完成'
                          : submitting
                            ? '正在提交…'
                            : '首次发送需要账号密码解锁，30 分钟内有效'
              }}
            </span>
            <template v-if="adminUser">
              <input
                ref="cameraInput"
                class="chat-image-input"
                type="file"
                accept="image/jpeg,image/png,image/webp"
                capture="environment"
                @change="onImagesPicked"
              />
              <input
                ref="galleryInput"
                class="chat-image-input"
                type="file"
                accept="image/jpeg,image/png,image/webp"
                multiple
                @change="onImagesPicked"
              />
              <button
                type="button"
                class="ghost-button ghost-button--small"
                aria-label="拍照"
                title="拍照（压缩后缓存到本机）"
                :disabled="!canAttachImages"
                @click="openImagePicker('camera')"
              >
                <svg width="15" height="15" viewBox="0 0 24 24" fill="none" aria-hidden="true">
                  <path
                    d="M4 7h3l1.5-2h7L17 7h3a1 1 0 0 1 1 1v10a1 1 0 0 1-1 1H4a1 1 0 0 1-1-1V8a1 1 0 0 1 1-1z"
                    stroke="currentColor"
                    stroke-width="1.7"
                    stroke-linejoin="round"
                  />
                  <circle cx="12" cy="13" r="3.2" stroke="currentColor" stroke-width="1.7" />
                </svg>
                {{ uploadingImages ? '处理中…' : '拍照' }}
              </button>
              <button
                type="button"
                class="ghost-button ghost-button--small"
                aria-label="选择图片"
                :disabled="!canAttachImages"
                @click="openImagePicker('gallery')"
              >
                图片
              </button>
            </template>
            <button
              v-if="runActive"
              type="button"
              class="ghost-button"
              aria-label="停止当前生成"
              @click="cancelCurrentRun"
            >
              <svg width="16" height="16" viewBox="0 0 16 16" fill="currentColor" aria-hidden="true">
                <rect x="4" y="4" width="8" height="8" rx="1" />
              </svg>
              停止
            </button>
            <button
              v-else
              type="button"
              class="primary-button"
              aria-label="发送消息"
              :disabled="submitting || !canSend"
              @click="sendFromInput"
            >
              {{ submitting ? '提交中…' : '发送' }}
            </button>
          </div>
        </div>
      </div>
    </div>

    <AiChatUnlockDialog ref="unlockDialog" />
    <AdminWriteVerification ref="writeVerification" />
  </div>
</template>

<style scoped>
.ai-chat-panel {
  position: relative;
  display: flex;
  flex-direction: column;
  gap: var(--space-3);
  height: 70vh;
  height: 70dvh;
  min-height: 520px;
  min-width: 0;
}

.session-drawer-mask {
  display: none;
}

.session-drawer-toggle,
.session-drawer-close {
  display: none;
}

/* -------------------------------------------------------------------------- */
/* Layout: session rail + chat column                                          */
/* -------------------------------------------------------------------------- */

.chat-layout {
  display: grid;
  grid-template-columns: clamp(240px, 20vw, 280px) minmax(0, 1fr);
  gap: var(--space-4);
  align-items: stretch;
  flex: 1 1 auto;
  min-height: 0;
  min-width: 0;
}

.session-rail {
  display: flex;
  flex-direction: column;
  gap: var(--space-3);
  padding: var(--space-3);
  border-radius: var(--radius-lg);
  background: rgba(255, 255, 255, 0.42);
  border: 1px solid rgba(255, 255, 255, 0.68);
  min-width: 0;
  min-height: 0;
  height: 100%;
  overflow: hidden;
}

.session-rail__head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: var(--space-2);
  flex-wrap: wrap;
}

.session-rail__title {
  font-size: var(--font-size-caption);
  font-weight: 600;
  color: var(--color-text-secondary);
}

.session-rail__actions {
  display: flex;
  align-items: center;
  gap: 4px;
  flex-wrap: wrap;
}

.session-list {
  list-style: none;
  margin: 0;
  padding: 0;
  display: flex;
  flex-direction: column;
  gap: 4px;
  flex: 1 1 0;
  min-height: 0;
  overflow-y: auto;
  overscroll-behavior: contain;
}

.session-row {
  flex: none;
  display: flex;
  flex-direction: column;
  min-width: 0;
  border: 1px solid transparent;
  border-radius: var(--radius-md);
  transition:
    background var(--duration-fast) var(--ease-smooth),
    border-color var(--duration-fast) var(--ease-smooth);
}

.session-row:hover {
  background: rgba(255, 255, 255, 0.62);
}

.session-row.is-active {
  background: var(--tone-blue-bg);
  border-color: rgba(0, 113, 227, 0.24);
}

.session-row.is-confirming {
  border-color: rgba(180, 35, 24, 0.24);
}

.session-row.is-editing {
  border-color: rgba(0, 113, 227, 0.24);
  background: rgba(255, 255, 255, 0.72);
}

.session-row__main {
  display: flex;
  align-items: center;
  gap: 2px;
  min-width: 0;
}

.session-item {
  flex: 1 1 auto;
  min-width: 0;
  display: flex;
  flex-direction: column;
  gap: 4px;
  padding: 8px 10px;
  border: none;
  border-radius: var(--radius-md);
  background: transparent;
  color: inherit;
  font: inherit;
  text-align: left;
  cursor: pointer;
}

.session-item:focus-visible {
  outline: 2px solid var(--color-brand);
  outline-offset: -1px;
}

.session-rename-button,
.session-delete {
  flex: none;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 30px;
  height: 30px;
  padding: 0;
  border: 1px solid transparent;
  border-radius: var(--radius-pill);
  background: transparent;
  color: var(--color-text-tertiary);
  opacity: 0.72;
  cursor: pointer;
  transition:
    color var(--duration-fast) var(--ease-smooth),
    background var(--duration-fast) var(--ease-smooth),
    border-color var(--duration-fast) var(--ease-smooth),
    opacity var(--duration-fast) var(--ease-smooth);
}

.session-delete {
  margin-right: 4px;
}

.session-rename-button:hover:not(:disabled) {
  color: var(--color-brand);
  background: rgba(255, 255, 255, 0.72);
  border-color: rgba(0, 113, 227, 0.18);
  opacity: 1;
}

.session-rename-button:focus-visible,
.session-delete:focus-visible {
  outline: 2px solid var(--color-brand);
  outline-offset: 1px;
  opacity: 1;
}

.session-rename-button:disabled,
.session-delete:disabled {
  opacity: 0.4;
  cursor: not-allowed;
}

.session-delete:hover:not(:disabled) {
  color: #b42318;
  background: rgba(255, 255, 255, 0.72);
  border-color: rgba(180, 35, 24, 0.18);
  opacity: 1;
}

.session-rename {
  display: flex;
  flex-direction: column;
  gap: 6px;
  padding: 8px 10px 10px;
}

.session-rename__input {
  width: 100%;
  min-width: 0;
  box-sizing: border-box;
  min-height: 34px;
  padding: 6px 9px;
  border: 1px solid var(--color-border-moderate);
  border-radius: var(--radius-md);
  background: rgba(255, 255, 255, 0.9);
  color: var(--color-text-primary);
  font: inherit;
  font-size: var(--font-size-caption);
  line-height: var(--line-height-normal);
}

.session-rename__input:focus {
  outline: 2px solid var(--color-brand);
  outline-offset: 1px;
  border-color: transparent;
}

.session-rename__input:disabled {
  opacity: 0.6;
  cursor: not-allowed;
}

.session-rename__error {
  max-width: 100%;
  font-size: var(--font-size-caption);
}

.session-rename__actions {
  display: flex;
  align-items: center;
  justify-content: flex-end;
  gap: 6px;
  flex-wrap: wrap;
}

.session-rename__save {
  min-height: 32px;
  padding: 0 var(--space-3);
  font-size: var(--font-size-caption);
}

.session-rename__save .spinner {
  border-color: rgba(255, 255, 255, 0.35);
  border-top-color: #ffffff;
}

.session-confirm {
  display: flex;
  flex-direction: column;
  gap: 6px;
  padding: 8px 10px 10px;
  border-top: 1px dashed var(--color-border-hairline);
}

.session-confirm__text {
  margin: 0;
  font-size: var(--font-size-caption);
  color: var(--color-text-secondary);
  line-height: var(--line-height-normal);
  overflow-wrap: anywhere;
}

.session-confirm__error {
  max-width: 100%;
  font-size: var(--font-size-caption);
}

.session-confirm__actions {
  display: flex;
  align-items: center;
  justify-content: flex-end;
  gap: 6px;
  flex-wrap: wrap;
}

.session-confirm__danger {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  gap: 6px;
  min-height: 32px;
  padding: 0 var(--space-3);
  border-radius: var(--radius-pill);
  font-family: inherit;
  font-size: var(--font-size-caption);
  font-weight: 600;
  line-height: 1;
  white-space: nowrap;
  cursor: pointer;
}

.session-confirm__danger:disabled {
  opacity: 0.55;
  cursor: not-allowed;
}

.session-confirm__danger:focus-visible {
  outline: 2px solid var(--color-brand);
  outline-offset: 2px;
}

.session-confirm__danger .spinner {
  border-color: rgba(255, 255, 255, 0.35);
  border-top-color: #ffffff;
}

.session-item__title {
  font-size: var(--font-size-callout);
  font-weight: 600;
  color: var(--color-text-primary);
  line-height: var(--line-height-snug);
  overflow-wrap: anywhere;
}

.session-item__meta {
  display: flex;
  align-items: center;
  gap: 6px;
  flex-wrap: wrap;
  font-size: var(--font-size-caption);
  color: var(--color-text-tertiary);
}

.session-badge {
  padding: 1px 6px;
  border-radius: var(--radius-pill);
  background: var(--tone-ink-bg);
  color: var(--tone-ink);
  font-size: 11px;
  font-weight: 600;
}

.session-note {
  margin: 0;
  font-size: var(--font-size-caption);
  color: var(--color-text-tertiary);
  line-height: var(--line-height-normal);
}

.session-rail__footnote {
  margin: 0;
  font-size: 11px;
  color: var(--color-text-tertiary);
  line-height: var(--line-height-normal);
}

.chat-main {
  position: relative;
  display: flex;
  flex-direction: column;
  gap: var(--space-3);
  min-width: 0;
  min-height: 0;
  height: 100%;
  overflow: hidden;
}

.control-session {
  flex: 1 1 220px;
  min-width: 0;
  max-width: 100%;
  margin-left: auto;
  font-size: var(--font-size-caption);
  color: var(--color-text-tertiary);
  white-space: normal;
  overflow-wrap: anywhere;
  line-height: var(--line-height-normal);
}

/* -------------------------------------------------------------------------- */
/* Persisted history                                                           */
/* -------------------------------------------------------------------------- */

.history-head {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  gap: var(--space-2);
  flex-wrap: wrap;
  padding-bottom: var(--space-2);
  margin-bottom: var(--space-3);
  border-bottom: 1px solid var(--color-border-hairline);
  font-size: var(--font-size-caption);
  color: var(--color-text-secondary);
}

.history-head__title {
  font-weight: 600;
  color: var(--color-text-primary);
  overflow-wrap: anywhere;
}

.history-loading {
  display: flex;
  align-items: center;
  gap: var(--space-2);
  padding: var(--space-2) 0;
  font-size: var(--font-size-callout);
  color: var(--color-text-tertiary);
}

.history-empty {
  padding: var(--space-2) 0;
  font-size: var(--font-size-callout);
  color: var(--color-text-tertiary);
}

.history-error {
  display: flex;
  align-items: center;
  gap: var(--space-2);
  flex-wrap: wrap;
  margin-bottom: var(--space-3);
}

.history-divider {
  margin: var(--space-4) 0 var(--space-3);
  padding-top: var(--space-2);
  border-top: 1px dashed var(--color-border-hairline);
  font-size: var(--font-size-caption);
  color: var(--color-text-tertiary);
  text-align: center;
}

.run-status {
  display: flex;
  align-items: center;
  gap: var(--space-2);
  flex-wrap: wrap;
  padding: var(--space-2) var(--space-3);
  margin-bottom: var(--space-3);
  border-radius: var(--radius-md);
  border: 1px solid var(--color-border-hairline);
  background: rgba(255, 255, 255, 0.5);
  font-size: var(--font-size-caption);
  color: var(--color-text-secondary);
}

.run-status.is-active {
  border-color: rgba(0, 113, 227, 0.24);
  background: var(--tone-blue-bg);
  color: var(--color-brand);
}

.run-status__text {
  font-weight: 600;
}

.run-status__hint {
  color: var(--color-text-tertiary);
}

.run-note {
  margin-top: var(--space-3);
}

.chat-turn.pending {
  opacity: 0.72;
}

.chat-turn.tool .turn-role {
  color: var(--tone-amber);
}

.chat-turn.tool .turn-text {
  max-height: 220px;
  overflow-y: auto;
  background: var(--tone-amber-bg);
  border-color: rgba(255, 159, 10, 0.24);
  color: var(--color-text-secondary);
}

/* -------------------------------------------------------------------------- */
/* Controls                                                                    */
/* -------------------------------------------------------------------------- */

.chat-controls {
  flex: none;
  min-width: 0;
  display: flex;
  flex-direction: column;
  gap: var(--space-3);
  padding: var(--space-3) var(--space-4);
  border-radius: var(--radius-lg);
  background: rgba(255, 255, 255, 0.42);
  border: 1px solid rgba(255, 255, 255, 0.68);
}

.control-row {
  min-width: 0;
  display: flex;
  align-items: center;
  gap: var(--space-3);
  flex-wrap: wrap;
}

.control-label {
  font-size: var(--font-size-caption);
  font-weight: 600;
  color: var(--color-text-secondary);
  min-width: 64px;
}

.control-hint {
  font-size: var(--font-size-caption);
  color: var(--color-text-tertiary);
  margin-left: auto;
}

.model-select,
.provider-select {
  flex: 1 1 180px;
  min-width: 0;
  max-width: 300px;
  padding: 8px var(--space-3);
  border: 1px solid var(--color-border-moderate);
  border-radius: var(--radius-md);
  background: rgba(255, 255, 255, 0.72);
  color: var(--color-text-primary);
  font: inherit;
  font-size: var(--font-size-callout);
  line-height: var(--line-height-normal);
  cursor: pointer;
  transition: border-color var(--duration-fast) var(--ease-smooth);
}

.provider-select {
  flex: 0 1 170px;
  max-width: 200px;
}

.model-select:focus-visible,
.provider-select:focus-visible {
  outline: 2px solid var(--color-brand);
  outline-offset: 1px;
  border-color: transparent;
}

.model-select:disabled,
.provider-select:disabled {
  opacity: 0.55;
  cursor: not-allowed;
}

.provider-notice {
  margin: 0;
  font-size: var(--font-size-footnote);
  color: var(--tone-amber, #9a5b00);
}

.provider-notice--error {
  color: #b42318;
}

.system-prompt-toggle.is-on {
  border-color: rgba(0, 113, 227, 0.32);
  color: var(--color-brand);
}

.provider-notice-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: var(--space-2);
}

.scroll-to-bottom {
  position: absolute;
  left: 50%;
  bottom: 132px;
  z-index: 3;
  transform: translateX(-50%);
  display: inline-flex;
  align-items: center;
  gap: 6px;
  padding: 7px 14px;
  border-radius: var(--radius-pill);
  border: 1px solid rgba(0, 113, 227, 0.28);
  background: rgba(255, 255, 255, 0.94);
  color: var(--color-brand);
  font: inherit;
  font-size: var(--font-size-caption);
  font-weight: 600;
  cursor: pointer;
  box-shadow: 0 4px 14px rgba(18, 48, 82, 0.14);
}

.scroll-to-bottom:focus-visible {
  outline: 2px solid var(--color-brand);
  outline-offset: 2px;
}

.toggle-switch {
  position: relative;
  display: inline-block;
  width: 44px;
  height: 24px;
  cursor: pointer;
}

.toggle-switch input {
  position: absolute;
  opacity: 0;
  width: 0;
  height: 0;
}

.toggle-slider {
  position: absolute;
  inset: 0;
  background: var(--tone-ink-bg);
  border-radius: var(--radius-pill);
  transition: background var(--duration-fast) var(--ease-smooth);
}

.toggle-slider::before {
  content: '';
  position: absolute;
  left: 2px;
  top: 2px;
  width: 20px;
  height: 20px;
  background: #ffffff;
  border-radius: 50%;
  box-shadow: 0 2px 4px rgba(0, 0, 0, 0.1);
  transition: transform var(--duration-fast) var(--ease-spring);
}

.toggle-switch input:checked + .toggle-slider {
  background: var(--color-brand);
}

.toggle-switch input:checked + .toggle-slider::before {
  transform: translateX(20px);
}

.toggle-switch input:focus-visible + .toggle-slider {
  outline: 2px solid var(--color-brand);
  outline-offset: 2px;
}

.toggle-switch input:disabled + .toggle-slider {
  opacity: 0.55;
  cursor: not-allowed;
}

/* -------------------------------------------------------------------------- */
/* Error banner                                                                */
/* -------------------------------------------------------------------------- */

.error-banner {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: var(--space-3);
  flex-wrap: wrap;
}

/* -------------------------------------------------------------------------- */
/* Messages                                                                    */
/* -------------------------------------------------------------------------- */

.chat-list {
  flex: 1 1 0;
  min-height: 0;
  overflow-y: auto;
  overscroll-behavior: contain;
  padding: var(--space-4);
  border-radius: var(--radius-lg);
  background: rgba(255, 255, 255, 0.38);
  border: 1px solid rgba(255, 255, 255, 0.68);
  scroll-behavior: smooth;
}

.empty-state {
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  gap: var(--space-3);
  min-height: 280px;
  color: var(--color-text-tertiary);
}

.empty-state svg {
  opacity: 0.4;
}

.empty-hint {
  font-size: var(--font-size-callout);
  color: var(--color-text-tertiary);
  text-align: center;
}

.chat-turn {
  display: flex;
  flex-direction: column;
  gap: var(--space-2);
  margin-bottom: var(--space-4);
  animation: surface-enter-keyframes 250ms var(--ease-settle) backwards;
}

.turn-header {
  display: flex;
  align-items: center;
  gap: var(--space-2);
  font-size: var(--font-size-caption);
}

.turn-role {
  font-weight: 600;
  color: var(--color-text-secondary);
}

.chat-turn.user .turn-role {
  color: var(--color-brand);
}

.turn-status {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  font-size: var(--font-size-caption);
  color: var(--color-text-tertiary);
}

.turn-status--warn {
  color: #a86400;
}

.turn-status--error {
  color: var(--tone-rose);
}

.turn-content {
  display: flex;
  flex-direction: column;
  gap: var(--space-2);
}

.chat-turn.user .turn-content {
  align-items: flex-end;
}

.turn-text {
  max-width: 85%;
  padding: var(--space-3) var(--space-4);
  border-radius: var(--radius-lg);
  background: rgba(255, 255, 255, 0.82);
  border: 1px solid rgba(255, 255, 255, 0.92);
  color: var(--color-text-primary);
  font-size: var(--font-size-callout);
  line-height: var(--line-height-relaxed);
  white-space: pre-wrap;
  word-wrap: break-word;
  overflow-wrap: anywhere;
  box-shadow: 0 2px 8px rgba(18, 48, 82, 0.04);
}

.chat-turn.user .turn-text {
  background: linear-gradient(145deg, #eaf4fd, #d9e8f8);
  border-color: #c3d9ee;
  color: #194873;
  box-shadow: var(--glass-rim), 0 2px 8px #164b7914;
}

.turn-images {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
  max-width: 85%;
}

.chat-turn.user .turn-images {
  justify-content: flex-end;
}

.turn-image {
  display: block;
  max-width: 220px;
  max-height: 180px;
  border-radius: var(--radius-md);
  border: 1px solid rgba(255, 255, 255, 0.86);
  object-fit: cover;
  box-shadow: 0 2px 8px rgba(18, 48, 82, 0.1);
}

.turn-markdown {
  white-space: normal;
}

.turn-markdown :deep(p) {
  margin: 0 0 var(--space-2);
}

.turn-markdown :deep(p:last-child) {
  margin-bottom: 0;
}

.turn-markdown :deep(ul),
.turn-markdown :deep(ol) {
  margin: 0 0 var(--space-2);
  padding-left: var(--space-5);
}

.turn-markdown :deep(li) {
  margin-bottom: 2px;
}

.turn-markdown :deep(h1),
.turn-markdown :deep(h2),
.turn-markdown :deep(h3),
.turn-markdown :deep(h4) {
  margin: var(--space-2) 0 var(--space-1);
  font-size: var(--font-size-callout);
  font-weight: 600;
}

.turn-markdown :deep(blockquote) {
  margin: 0 0 var(--space-2);
  padding: var(--space-1) var(--space-3);
  border-left: 3px solid var(--color-border-moderate);
  color: var(--color-text-secondary);
}

.turn-markdown :deep(code) {
  font-family: 'SF Mono', 'Menlo', 'Monaco', 'Courier New', monospace;
  font-size: 0.9em;
  padding: 1px 4px;
  border-radius: var(--radius-xs);
  background: rgba(110, 110, 115, 0.1);
  overflow-wrap: anywhere;
}

.turn-markdown :deep(pre) {
  margin: var(--space-2) 0;
  padding: var(--space-3);
  max-width: 100%;
  max-height: 320px;
  overflow: auto;
  border-radius: var(--radius-md);
  background: #f2f4f8;
  border: 1px solid var(--color-border-hairline);
}

.turn-markdown :deep(pre code) {
  padding: 0;
  background: transparent;
  font-size: var(--font-size-caption);
  line-height: 1.6;
  white-space: pre-wrap;
  word-break: break-word;
}

.turn-markdown :deep(a) {
  color: var(--color-brand);
  text-decoration: underline;
  overflow-wrap: anywhere;
}

.turn-tool,
.turn-reasoning {
  max-width: 85%;
  border-radius: var(--radius-md);
  border: 1px solid var(--color-border-hairline);
  background: rgba(255, 255, 255, 0.72);
  padding: var(--space-2) var(--space-3);
  font-size: var(--font-size-caption);
}

.turn-tool {
  border-color: rgba(255, 159, 10, 0.28);
  background: var(--tone-amber-bg);
}

.turn-tool__summary,
.turn-reasoning__summary {
  cursor: pointer;
  font-weight: 600;
  color: var(--color-text-secondary);
  list-style: none;
}

.turn-tool__summary:focus-visible,
.turn-reasoning__summary:focus-visible {
  outline: 2px solid var(--color-brand);
  outline-offset: 2px;
  border-radius: var(--radius-xs);
}

.turn-tool__body,
.turn-reasoning__body {
  margin: var(--space-2) 0 0;
  padding: var(--space-2);
  max-height: 220px;
  overflow: auto;
  border-radius: var(--radius-sm);
  background: rgba(255, 255, 255, 0.76);
  font-family: 'SF Mono', 'Menlo', 'Monaco', 'Courier New', monospace;
  font-size: var(--font-size-caption);
  line-height: 1.55;
  white-space: pre-wrap;
  word-break: break-word;
  overflow-wrap: anywhere;
  color: var(--color-text-secondary);
}

.turn-placeholder {
  padding: var(--space-3) var(--space-4);
  color: var(--color-text-tertiary);
  font-size: var(--font-size-callout);
  animation: pulse 1200ms ease-in-out infinite;
}

@keyframes pulse {
  0%, 100% {
    opacity: 0.4;
  }
  50% {
    opacity: 0.8;
  }
}

.turn-error {
  max-width: 85%;
}

.error-code {
  font-family: 'SF Mono', 'Menlo', 'Monaco', 'Courier New', monospace;
  font-size: 11px;
  opacity: 0.8;
}

/* -------------------------------------------------------------------------- */
/* Input                                                                       */
/* -------------------------------------------------------------------------- */

.chat-input-area {
  flex: none;
  display: flex;
  flex-direction: column;
  gap: var(--space-2);
  padding: var(--space-3);
  border-radius: var(--radius-lg);
  background: rgba(255, 255, 255, 0.78);
  border: 1px solid rgba(255, 255, 255, 0.88);
  box-shadow: inset 0 1px 0 rgba(255, 255, 255, 0.92);
}

.chat-image-input {
  display: none;
}

.chat-pending-images {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px;
}

.chat-pending-image {
  position: relative;
  width: 64px;
  height: 64px;
  border-radius: var(--radius-md);
  overflow: hidden;
  border: 1px solid var(--color-border-hairline);
  background: #fff;
}

.chat-pending-image img {
  display: block;
  width: 100%;
  height: 100%;
  object-fit: cover;
}

.chat-pending-image__remove {
  position: absolute;
  top: 2px;
  right: 2px;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 20px;
  height: 20px;
  padding: 0;
  border: none;
  border-radius: 50%;
  background: rgba(0, 0, 0, 0.58);
  color: #fff;
  font-size: 14px;
  line-height: 1;
  cursor: pointer;
}

.chat-pending-image__remove:disabled {
  opacity: 0.5;
  cursor: not-allowed;
}

.chat-pending-status,
.chat-pending-count {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  font-size: var(--font-size-caption);
  color: var(--color-text-tertiary);
}

.image-error {
  max-width: 100%;
}

.chat-input {
  width: 100%;
  min-height: 72px;
  padding: var(--space-2) var(--space-3);
  border: 1px solid var(--color-border-moderate);
  border-radius: var(--radius-md);
  background: rgba(255, 255, 255, 0.88);
  color: var(--color-text-primary);
  font: inherit;
  font-size: var(--font-size-callout);
  line-height: var(--line-height-relaxed);
  resize: vertical;
  transition: border-color var(--duration-fast) var(--ease-smooth);
}

.chat-input:focus-visible {
  outline: 2px solid var(--color-brand);
  outline-offset: 1px;
  border-color: transparent;
}

.chat-input:disabled {
  opacity: 0.55;
  cursor: not-allowed;
}

.chat-input::placeholder {
  color: var(--color-text-tertiary);
}

.input-actions {
  display: flex;
  align-items: center;
  justify-content: flex-end;
  gap: var(--space-2);
}

.input-hint {
  margin-right: auto;
  font-size: var(--font-size-caption);
  color: var(--color-text-tertiary);
  line-height: var(--line-height-normal);
  overflow-wrap: anywhere;
}

/* -------------------------------------------------------------------------- */
/* Buttons                                                                     */
/* -------------------------------------------------------------------------- */

.ghost-button,
.primary-button {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  gap: 6px;
  min-height: 38px;
  padding: 0 var(--space-4);
  border-radius: var(--radius-pill);
  border: 1px solid rgba(255, 255, 255, 0.82);
  background: linear-gradient(
    135deg,
    rgba(255, 255, 255, 0.72) 0%,
    rgba(232, 242, 252, 0.5) 100%
  );
  color: var(--color-text-primary);
  font-family: inherit;
  font-size: var(--font-size-callout);
  font-weight: 600;
  line-height: 1;
  white-space: nowrap;
  cursor: pointer;
  box-shadow:
    inset 0 1px 0 rgba(255, 255, 255, 0.86),
    0 2px 8px rgba(18, 48, 82, 0.07);
  transition:
    transform var(--duration-fast) var(--ease-spring),
    box-shadow var(--duration-fast) var(--ease-smooth);
}

.ghost-button:hover:not(:disabled),
.primary-button:hover:not(:disabled) {
  transform: translateY(-1px);
  box-shadow:
    inset 0 1px 0 rgba(255, 255, 255, 0.94),
    0 4px 12px rgba(18, 48, 82, 0.11);
}

.ghost-button:active:not(:disabled),
.primary-button:active:not(:disabled) {
  transform: scale(0.97);
}

.ghost-button:disabled,
.primary-button:disabled {
  opacity: 0.55;
  cursor: not-allowed;
  transform: none;
}

.ghost-button:focus-visible,
.primary-button:focus-visible {
  outline: 2px solid var(--color-brand);
  outline-offset: 2px;
}

.ghost-button--small {
  min-height: 32px;
  padding: 0 var(--space-3);
  font-size: var(--font-size-caption);
}

.primary-button {
  border-color: rgba(0, 113, 227, 0.22);
  background: linear-gradient(135deg, #409cff 0%, #0071e3 100%);
  color: #ffffff;
  box-shadow:
    inset 0 1px 0 rgba(255, 255, 255, 0.34),
    0 3px 12px rgba(0, 113, 227, 0.24);
}

.primary-button:hover:not(:disabled) {
  box-shadow:
    inset 0 1px 0 rgba(255, 255, 255, 0.4),
    0 6px 18px rgba(0, 113, 227, 0.3);
}

.spinner {
  width: 12px;
  height: 12px;
  border-radius: 50%;
  border: 2px solid rgba(0, 113, 227, 0.2);
  border-top-color: var(--color-brand);
  animation: spin 700ms linear infinite;
  flex-shrink: 0;
}

@keyframes spin {
  to {
    transform: rotate(360deg);
  }
}

/* -------------------------------------------------------------------------- */
/* Responsive                                                                  */
/* -------------------------------------------------------------------------- */

/* 短视口（1024x600 等）：70dvh 会低于 520 的 min-height，将输入区挤出首屏。
   这里给工作区固定下限并允许整页滚动；消息区保留 min-height，输入区不被
   .chat-main 的 overflow 裁掉。 */
@media (max-height: 700px) and (min-width: 769px) {
  .ai-chat-panel {
    height: 480px;
    min-height: 480px;
  }

  .chat-list {
    min-height: 150px;
    padding: var(--space-3);
  }

  .chat-controls {
    gap: var(--space-2);
    padding: var(--space-2) var(--space-3);
  }

  .chat-input-area {
    gap: 4px;
    padding: var(--space-2);
  }

  .chat-input {
    min-height: 60px;
  }

  .scroll-to-bottom {
    bottom: 116px;
  }
}

@media (max-width: 768px) {
  .ai-chat-panel {
    height: auto;
    min-height: 0;
  }

  .chat-layout {
    grid-template-columns: minmax(0, 1fr);
    flex: initial;
    min-height: auto;
  }

  .session-drawer-toggle,
  .session-drawer-close {
    display: inline-flex;
  }

  .session-drawer-mask {
    display: block;
    position: fixed;
    inset: 0;
    z-index: 1040;
    background: rgba(16, 27, 50, 0.36);
    -webkit-backdrop-filter: blur(6px);
    backdrop-filter: blur(6px);
  }

  .session-rail {
    position: fixed;
    inset: 0 auto 0 0;
    z-index: 1050;
    width: min(300px, 84vw);
    height: 100dvh;
    padding: calc(var(--space-4) + env(safe-area-inset-top, 0px)) var(--space-3)
      calc(var(--space-4) + env(safe-area-inset-bottom, 0px));
    border-radius: 0 var(--radius-xl) var(--radius-xl) 0;
    background: var(--color-bg-elevated, #ffffff);
    border: 1px solid var(--color-border-subtle);
    box-shadow: var(--shadow-xl);
    transform: translateX(-105%);
    transition: transform 240ms var(--ease-settle);
  }

  .session-rail.is-mobile-open {
    transform: translateX(0);
  }

  .chat-main {
    height: auto;
    overflow: visible;
  }

  .chat-list {
    flex: initial;
    min-height: 220px;
    max-height: 56dvh;
    padding: var(--space-3);
  }

  .chat-input-area {
    position: sticky;
    bottom: env(safe-area-inset-bottom, 0px);
    z-index: 4;
    background: var(--color-bg-elevated, #ffffff);
    padding-bottom: calc(var(--space-3) + env(safe-area-inset-bottom, 0px));
    box-shadow: 0 -4px 16px rgba(18, 48, 82, 0.08);
  }

  .control-session {
    margin-left: 0;
    white-space: normal;
  }

  .turn-text,
  .turn-tool,
  .turn-reasoning,
  .turn-error,
  .turn-images {
    max-width: 94%;
  }
}

@media (max-width: 640px) {
  .chat-controls {
    padding: var(--space-3);
  }

  .control-row {
    flex-direction: column;
    align-items: flex-start;
  }

  .control-row > .model-select,
  .control-row > .provider-select {
    /* column 方向下 flex-basis 会变成高度，桌面残留的 180px/170px 必须清除 */
    flex: none;
    width: 100%;
    max-width: none;
    min-height: 44px;
    height: auto;
  }

  .control-label {
    min-width: auto;
  }

  .control-hint {
    margin-left: 0;
  }

  .model-select {
    width: 100%;
    max-width: none;
  }

  .chat-input {
    min-height: 60px;
  }

  .input-actions {
    flex-wrap: wrap;
  }

  .input-hint {
    width: 100%;
    margin-right: 0;
  }
}

@media (max-width: 320px) {
  .turn-text,
  .turn-error,
  .turn-images {
    max-width: 100%;
  }
}

/* -------------------------------------------------------------------------- */
/* Reduced motion                                                              */
/* -------------------------------------------------------------------------- */

@media (prefers-reduced-motion: reduce) {
  .chat-turn,
  .turn-placeholder,
  .ghost-button,
  .primary-button,
  .toggle-slider,
  .toggle-slider::before,
  .model-select,
  .chat-input,
  .spinner {
    animation: none;
    transition: none;
  }

  .ghost-button:hover:not(:disabled),
  .primary-button:hover:not(:disabled) {
    transform: none;
  }

  .chat-list {
    scroll-behavior: auto;
  }
}
</style>
