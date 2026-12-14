import { describe, expect, it, vi } from 'vitest'
import {
  classifyProposalFailure,
  errorCodeOf,
  markDualAuthCached,
  normalizeProProposals,
  proposalMinutesLeft,
  withUnlockRetry,
  type ProProposalCard
} from './ai-proposals'

const TOKENS = Date.parse('2026-12-14T12:00:00')

describe('提案归一化与有效期', () => {
  it('只保留有 oid 的记录并补齐默认字段', () => {
    const cards = normalizeProProposals([
      {
        oid: 'p1',
        tool_name: 'fs_write',
        args_summary: 'path=/tmp/a',
        requires_dual_auth: true,
        dual_auth_cached: false,
        expires_at: '2026-12-14 12:10:00',
        preview: { kind: 'args', args: { path: '/tmp/a' } }
      },
      { oid: '', tool_name: 'x' },
      null,
      'bad'
    ])

    expect(cards).toHaveLength(1)
    expect(cards[0]).toMatchObject({
      oid: 'p1',
      toolName: 'fs_write',
      argsSummary: 'path=/tmp/a',
      requiresDualAuth: true,
      dualAuthCached: false,
      expiresAt: '2026-12-14 12:10:00',
      state: 'pending'
    })
    expect(cards[0]?.preview).toEqual({ kind: 'args', args: { path: '/tmp/a' } })
  })

  it('非数组输入返回空列表', () => {
    expect(normalizeProProposals(undefined)).toEqual([])
    expect(normalizeProProposals({ oid: 'p1' })).toEqual([])
  })

  it('按服务端时间计算剩余分钟，过期归零', () => {
    expect(proposalMinutesLeft('2026-12-14 12:10:00', TOKENS)).toBe(10)
    expect(proposalMinutesLeft('2026-12-14 12:00:30', TOKENS)).toBe(1)
    expect(proposalMinutesLeft('2026-12-14 12:00:00', TOKENS)).toBe(0)
    expect(proposalMinutesLeft('2026-12-14T12:00:00', TOKENS)).toBe(0)
    expect(proposalMinutesLeft('not-a-date', TOKENS)).toBeNull()
  })

  it('双人授权缓存只标记待确认的运维写操作', () => {
    const base: ProProposalCard = {
      oid: 'p',
      toolName: 'fs_write',
      argsSummary: '',
      preview: null,
      requiresDualAuth: true,
      dualAuthCached: false,
      expiresAt: '',
      state: 'pending'
    }
    const cards: ProProposalCard[] = [
      { ...base, oid: 'write' },
      { ...base, oid: 'read-tool', toolName: 'db_rows' },
      { ...base, oid: 'done', state: 'confirmed' }
    ]

    markDualAuthCached(cards)

    expect(cards[0]?.dualAuthCached).toBe(true)
    expect(cards[1]?.dualAuthCached).toBe(false)
    expect(cards[2]?.dualAuthCached).toBe(false)
  })
})

describe('提案失败分类', () => {
  it('410 归为过期，不再让用户重复点击', () => {
    const failure = classifyProposalFailure({
      status: 410,
      code: 'AI_AGENT_PROPOSAL_EXPIRED',
      message: 'expired',
      requestId: 'req-410'
    })
    expect(failure.state).toBe('expired')
    expect(failure.errorTitle).toBe('提案已过期')
    expect(failure.requestId).toBe('req-410')
  })

  it('409 归为已处理冲突，并给出刷新提示', () => {
    const failure = classifyProposalFailure({
      status: 409,
      code: 'AI_AGENT_PROPOSAL_CONFLICT',
      message: 'conflict'
    })
    expect(failure.state).toBe('error')
    expect(failure.errorCode).toBe('AI_AGENT_PROPOSAL_CONFLICT')
    expect(failure.errorTitle).toBe('提案已被处理')
    expect(failure.errorHint).toContain('刷新')
  })

  it('没有 code 时按状态码兜底', () => {
    expect(classifyProposalFailure({ status: 410 }).state).toBe('expired')
    expect(classifyProposalFailure({ status: 409 }).errorCode).toBe(
      'AI_AGENT_PROPOSAL_CONFLICT'
    )
    const unknown = classifyProposalFailure({ status: 500, message: 'boom' })
    expect(unknown.state).toBe('error')
    expect(unknown.errorHint).toContain('请求编号')
  })

  it('明确 code 优先于 409 兜底，TOTP_USED / TAMPERED 不误报“已被处理”', () => {
    const used = classifyProposalFailure({
      status: 409,
      code: 'AI_AGENT_TOTP_USED',
      message: 'used'
    })
    expect(used.errorCode).toBe('AI_AGENT_TOTP_USED')
    expect(used.errorTitle).not.toContain('已被处理')

    const tampered = classifyProposalFailure({
      status: 409,
      code: 'AI_AGENT_PROPOSAL_TAMPERED',
      message: 'tampered'
    })
    expect(tampered.errorCode).toBe('AI_AGENT_PROPOSAL_TAMPERED')
    expect(tampered.errorTitle).not.toContain('已被处理')
  })
})

describe('解锁后同参数重试', () => {
  it('命中 AI_AGENT_UNLOCK_REQUIRED 时先解锁再原样重试一次', async () => {
    const run = vi
      .fn()
      .mockRejectedValueOnce({ code: 'AI_AGENT_UNLOCK_REQUIRED' })
      .mockResolvedValueOnce('ok')
    const unlock = vi.fn(async () => true)

    await expect(withUnlockRetry(run, unlock)).resolves.toBe('ok')
    expect(unlock).toHaveBeenCalledTimes(1)
    expect(run).toHaveBeenCalledTimes(2)
  })

  it('取消解锁抛出明确错误且不重试', async () => {
    const run = vi.fn().mockRejectedValue({
      code: 'AI_AGENT_UNLOCK_REQUIRED'
    })
    const unlock = vi.fn(async () => false)

    await expect(withUnlockRetry(run, unlock)).rejects.toThrow('已取消密码解锁')
    expect(run).toHaveBeenCalledTimes(1)
  })

  it('其他错误不弹解锁，直接冒泡', async () => {
    const run = vi.fn().mockRejectedValue({
      code: 'AI_AGENT_TOTP_INVALID'
    })
    const unlock = vi.fn(async () => true)

    await expect(withUnlockRetry(run, unlock)).rejects.toMatchObject({
      code: 'AI_AGENT_TOTP_INVALID'
    })
    expect(unlock).not.toHaveBeenCalled()
  })

  it('errorCodeOf 对非对象输入返回空串', () => {
    expect(errorCodeOf(null)).toBe('')
    expect(errorCodeOf('AI_AGENT_UNLOCK_REQUIRED')).toBe('')
  })
})
