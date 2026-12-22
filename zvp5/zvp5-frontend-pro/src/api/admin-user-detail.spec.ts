import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { ADMIN_EDITABLE_ROLES, resetUserPassword } from './admin-user-detail'

const OID = '64b7f0c2e1a3b4c5d6e7b010'

beforeEach(() => {
  localStorage.setItem('token', 'long-session-token')
})

afterEach(() => {
  localStorage.clear()
  vi.unstubAllGlobals()
  vi.restoreAllMocks()
})

describe('ADMIN_EDITABLE_ROLES', () => {
  it('管理员角色不在前端可编辑白名单内', () => {
    expect(ADMIN_EDITABLE_ROLES).toEqual(['student', 'secretary', 'department'])
    expect(ADMIN_EDITABLE_ROLES).not.toContain('admin')
  })
})

describe('resetUserPassword', () => {
  it('DELETE /v1/users/{oid}/password 使用临时验证令牌并解包一次性初始密码', async () => {
    const fetchMock = vi.fn(async () =>
      new Response(
        JSON.stringify({
          status: 'ok',
          code: 200,
          data: { initial_password: 'fixture-pw' }
        }),
        { status: 200 }
      )
    )
    vi.stubGlobal('fetch', fetchMock)

    const result = await resetUserPassword(OID, 'verify-proof')

    expect(result).toEqual({ initial_password: 'fixture-pw' })
    const [url, init] = fetchMock.mock.calls[0] as unknown as [string, RequestInit]
    expect(url).toContain(`/v1/users/${OID}/password`)
    expect(init.method).toBe('DELETE')
    expect(init.body).toBeUndefined()
    const headers = new Headers(init.headers)
    // The reset endpoint reads the short verify token from Authorization, not
    // the long-lived session token.
    expect(headers.get('Authorization')).toBe('Bearer verify-proof')
    expect(headers.get('Authorization')).not.toContain('long-session-token')
  })

  it('验证令牌 401 不清除本地长期登录令牌', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(async () =>
        new Response(JSON.stringify({ detail: 'Could not validate credentials' }), {
          status: 401
        })
      )
    )

    await expect(resetUserPassword(OID, 'expired-proof')).rejects.toMatchObject({
      status: 401
    })
    expect(localStorage.getItem('token')).toBe('long-session-token')
  })

  it('把后端 403 detail 暴露为可读错误', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(async () =>
        new Response(JSON.stringify({ detail: '权限不足' }), { status: 403 })
      )
    )

    await expect(resetUserPassword(OID, 'verify-proof')).rejects.toMatchObject({
      status: 403,
      message: '权限不足'
    })
  })
})
