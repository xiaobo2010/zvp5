import { describe, expect, it } from 'vitest'
import { splitVideoEmbeds } from './videoEmbeds'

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

  it('returns a single markdown part when there is no embed', () => {
    expect(splitVideoEmbeds('普通通知')).toEqual([{ type: 'markdown', source: '普通通知' }])
  })

  it('ignores every other image syntax and non-24-hex ids', () => {
    const source = '![图](https://example.com/a.png) ![x](attachment://short)'
    expect(splitVideoEmbeds(source)).toEqual([{ type: 'markdown', source }])
  })
})
