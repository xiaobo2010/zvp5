import { describe, expect, it } from 'vitest'
import { STATIC_INTRO_POSTER, STATIC_INTRO_SRC, splitVideoEmbeds } from './videoEmbeds'

const OID = '64b7f0c2e1a3b4c5d6e7b010'

describe('splitVideoEmbeds', () => {
  it('splits notification markdown around attachment video embeds', () => {
    const parts = splitVideoEmbeds(
      `发布宣传片\n\n![ZVP5 宣传片](attachment://${OID})\n\n欢迎观看`
    )

    expect(parts).toEqual([
      { type: 'markdown', source: '发布宣传片\n\n' },
      { type: 'video', oid: OID, alt: 'ZVP5 宣传片' },
      { type: 'markdown', source: '\n\n欢迎观看' }
    ])
  })

  it('normalizes uppercase attachment ids and trims alt text', () => {
    expect(splitVideoEmbeds(`![ 宣传片 ]( attachment://${OID.toUpperCase()} )`)).toEqual([
      { type: 'video', oid: OID, alt: '宣传片' }
    ])
  })

  it('returns a single markdown part when there is no embed', () => {
    expect(splitVideoEmbeds('普通通知')).toEqual([{ type: 'markdown', source: '普通通知' }])
    expect(splitVideoEmbeds('')).toEqual([])
  })

  it('ignores every other image syntax and non-24-hex ids', () => {
    const source = '![图](https://example.com/a.png) ![x](attachment://short)'
    expect(splitVideoEmbeds(source)).toEqual([{ type: 'markdown', source }])
  })

  it('rejects attachment ids that are not exactly 24 hex chars', () => {
    for (const oid of [
      '64b7f0c2e1a3b4c5d6e7b01',
      '64b7f0c2e1a3b4c5d6e7b0100',
      '64b7f0c2e1a3b4c5d6e7b01g'
    ]) {
      const source = `![x](attachment://${oid})`
      expect(splitVideoEmbeds(source)).toEqual([{ type: 'markdown', source }])
    }
  })

  it('recognizes whitelisted direct intro video references', () => {
    const targets = [
      'zvp5-intro.mp4',
      '/media/zvp5-intro.mp4',
      'media/zvp5-intro.mp4',
      './zvp5-intro.mp4',
      './media/zvp5-intro.mp4',
      '/MEDIA/ZVP5-INTRO.MP4'
    ]
    for (const target of targets) {
      expect(splitVideoEmbeds(`![宣传片](${target})`)).toEqual([
        {
          type: 'video',
          src: STATIC_INTRO_SRC,
          poster: STATIC_INTRO_POSTER,
          alt: '宣传片'
        }
      ])
    }
  })

  it('keeps order when attachment and direct references are mixed', () => {
    const source = `前 ![A](attachment://${OID}) 中 ![B](zvp5-intro.mp4) 后 ![C](/media/zvp5-intro.mp4)`
    expect(splitVideoEmbeds(source)).toEqual([
      { type: 'markdown', source: '前 ' },
      { type: 'video', oid: OID, alt: 'A' },
      { type: 'markdown', source: ' 中 ' },
      { type: 'video', src: STATIC_INTRO_SRC, poster: STATIC_INTRO_POSTER, alt: 'B' },
      { type: 'markdown', source: ' 后 ' },
      { type: 'video', src: STATIC_INTRO_SRC, poster: STATIC_INTRO_POSTER, alt: 'C' }
    ])
  })

  it('rejects external urls, traversal and other file names', () => {
    const sources = [
      '![x](https://example.com/zvp5-intro.mp4)',
      '![x](//example.com/zvp5-intro.mp4)',
      '![x](../media/zvp5-intro.mp4)',
      '![x](.//media/zvp5-intro.mp4)',
      '![x](/media/other.mp4)',
      '![x](zvp5-intro-poster.jpg)',
      '![x](/media/zvp5-intro.mp4?x=1)'
    ]
    for (const source of sources) {
      expect(splitVideoEmbeds(source)).toEqual([{ type: 'markdown', source }])
    }
  })
})
