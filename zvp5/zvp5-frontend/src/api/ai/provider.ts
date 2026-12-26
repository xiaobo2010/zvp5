export function normalizeProvider(value: string | null | undefined): string {
  if (typeof value !== 'string') {
    return ''
  }
  return value.trim()
}

export function extractProviderFromModel(modelId: string | null | undefined): string {
  const normalized = normalizeProvider(modelId)
  const slashIndex = normalized.indexOf('/')
  if (slashIndex <= 0) {
    return ''
  }
  return normalized.slice(0, slashIndex).trim()
}

export interface InlineAgentImagePayload {
  id: string
  dataUrl: string
}

export function buildSubmitRunPayload(
  content: string,
  options: {
    clientMsgId?: string
    attachmentOids?: string[]
    inlineImages?: InlineAgentImagePayload[]
    provider?: string | null
    isAdmin?: boolean
  } = {}
): Record<string, unknown> {
  const provider = options.isAdmin === false ? '' : normalizeProvider(options.provider)
  const inlineImages = Array.isArray(options.inlineImages)
    ? options.inlineImages.filter(
        (image) =>
          image &&
          typeof image.id === 'string' &&
          image.id.trim() &&
          typeof image.dataUrl === 'string' &&
          image.dataUrl
      )
    : []
  return {
    content,
    ...(options.clientMsgId ? { client_msg_id: options.clientMsgId } : {}),
    ...(options.attachmentOids?.length ? { attachment_oids: options.attachmentOids } : {}),
    ...(inlineImages.length
      ? {
          inline_images: inlineImages.map((image) => ({
            id: image.id.trim(),
            data_url: image.dataUrl
          }))
        }
      : {}),
    ...(provider ? { provider } : {})
  }
}

export function buildStreamChatPayload<TMessage>(options: {
  model: string
  messages: TMessage[]
  provider?: string | null
  isAdmin?: boolean
}): { model: string; messages: TMessage[]; stream: true; provider?: string } {
  const provider = options.isAdmin === false ? '' : normalizeProvider(options.provider)
  return {
    model: options.model,
    messages: options.messages,
    stream: true,
    ...(provider ? { provider } : {})
  }
}
