export interface VideoEmbedPart {
  type: 'video'
  oid: string
  alt: string
}

export interface MarkdownPart {
  type: 'markdown'
  source: string
}

export type NotificationContentPart = MarkdownPart | VideoEmbedPart

/**
 * 通知正文里的视频嵌入语法：`![描述](attachment://<24位附件 oid>)`。
 *
 * 只在通知正文这类小文本里解析；不进入通用 markdown 渲染器，避免普通页面的
 * 图片语法被误判成视频。
 */
const VIDEO_EMBED_RE = /!\[([^\]]*)\]\(\s*attachment:\/\/([0-9a-fA-F]{24})\s*\)/g

export function splitVideoEmbeds(source: string): NotificationContentPart[] {
  if (!source) {
    return []
  }
  const parts: NotificationContentPart[] = []
  let cursor = 0
  VIDEO_EMBED_RE.lastIndex = 0
  for (let match = VIDEO_EMBED_RE.exec(source); match; match = VIDEO_EMBED_RE.exec(source)) {
    const index = match.index
    if (index > cursor) {
      parts.push({ type: 'markdown', source: source.slice(cursor, index) })
    }
    parts.push({
      type: 'video',
      oid: match[2]!.toLowerCase(),
      alt: (match[1] ?? '').trim()
    })
    cursor = index + match[0].length
  }
  if (cursor < source.length) {
    parts.push({ type: 'markdown', source: source.slice(cursor) })
  }
  return parts
}
