import type { ActivityMember, NewActivityMember } from '@/../types/v2'
import { resolveErrorMessage } from '@/utils/errorMessage'

export interface ValidRegistration {
  row: number
  member: NewActivityMember
}

interface BatchResult {
  saved: Set<number>
  problems: Map<number, string>
}

export function registrationKey({ member, mode }: NewActivityMember): string {
  return `${member}:${mode}`
}

const alreadyRegistered = '该成员已登记此类型，请在成员名单中修改时长。'

export async function registerValidRows(
  rows: ValidRegistration[],
  readMembers: () => Promise<ActivityMember[]>,
  writeMembers: (members: NewActivityMember[]) => Promise<void>
): Promise<BatchResult> {
  const saved = new Set<number>()
  const problems = new Map<number, string>()
  let pending = rows

  function excludeExisting(records: ActivityMember[], verifyDuration = false) {
    const existing = new Map(records.map((record) => [registrationKey(record), record]))
    pending = pending.filter(({ row, member }) => {
      const record = existing.get(registrationKey(member))
      if (!record) return true
      if (verifyDuration && Math.abs(record.duration - member.duration) < 1e-6) {
        saved.add(row)
      } else {
        problems.set(row, alreadyRegistered)
      }
      return false
    })
  }

  function markPending(message: string) {
    for (const { row } of pending) problems.set(row, message)
  }

  try {
    excludeExisting(await readMembers())
  } catch (error) {
    markPending(`无法核对活动名单。${resolveErrorMessage(error)}`)
    return { saved, problems }
  }

  while (pending.length) {
    try {
      await writeMembers(pending.map(({ member }) => member))
      for (const { row } of pending) saved.add(row)
      break
    } catch (error) {
      const status = (error as { response?: { status?: number } })?.response?.status
      if (status === 409) {
        const previousCount = pending.length
        try {
          excludeExisting(await readMembers())
        } catch (readError) {
          markPending(`无法核对冲突记录。${resolveErrorMessage(readError)}`)
          break
        }
        // A retry is safe only when reconciliation removed at least one conflict.
        if (pending.length < previousCount) continue
        markPending('活动名单刚有变更，请重新提交以核对名单。')
      } else if (!status || status === 408 || status >= 500) {
        try {
          excludeExisting(await readMembers(), true)
          markPending('暂未查到登记记录，可以重试。')
        } catch {
          markPending('暂时无法确认登记结果。再次提交时会先核对名单。')
        }
      } else {
        markPending(resolveErrorMessage(error))
      }
      break
    }
  }
  return { saved, problems }
}
