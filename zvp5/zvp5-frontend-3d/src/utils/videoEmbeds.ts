export interface VideoEmbedPart {
  type: 'video'
  oid?: string
  src?: string
  poster?: string
  alt: string
}

export interface MarkdownPart {
  type: 'markdown'
  source: string
}

export type NotificationContentPart = MarkdownPart | VideoEmbedPart

const STATIC_INTRO_SRC = '/media/zvp5-intro.mp4'
const STATIC_INTRO_POSTER = '/media/zvp5-intro-poster.jpg'

/**
 * 通知正文里的视频嵌入语法（与主站 `zvp5-frontend/src/utils/videoEmbeds.ts` 一致）：
 * - 附件：`![描述](attachment://<24位附件 oid>)`
 * - 内置宣传片：`![描述](zvp5-intro.mp4)`、`/media/zvp5-intro.mp4`、`media/zvp5-intro.mp4`
 *   （大小写不敏感，可带 `./`）
 *
 * 只在通知正文这类小文本里解析；不进入通用 markdown 渲染器，避免普通页面的
 * 图片语法被误判成视频。直接引用只放行内置宣传片，不接受任意 URL 或路径。
 */
const VIDEO_EMBED_RE =
  /!\[([^\]]*)\]\(\s*(?:attachment:\/\/([0-9a-fA-F]{24})|(?:zvp5-intro\.mp4|\.\/zvp5-intro\.mp4|\/media\/zvp5-intro\.mp4|media\/zvp5-intro\.mp4|\.\/media\/zvp5-intro\.mp4))\s*\)/gi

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
    const alt = (match[1] ?? '').trim()
    const oid = match[2]
    if (oid) {
      parts.push({
        type: 'video',
        oid: oid.toLowerCase(),
        alt
      })
    } else {
      parts.push({
        type: 'video',
        src: STATIC_INTRO_SRC,
        poster: STATIC_INTRO_POSTER,
        alt
      })
    }
    cursor = index + match[0].length
  }
  if (cursor < source.length) {
    parts.push({ type: 'markdown', source: source.slice(cursor) })
  }
  return parts
}
