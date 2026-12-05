import axios from '@/plugins/axios'
import type { Activity } from '@/../types/v2'
import type { ErrorResponseInstance } from '@/../types'
import dayjs from 'dayjs'

export async function createActivity(activity: Activity) {
  const { _id, ...data } = activity
  const result = (
    await axios('/v1/activities', {
      method: 'post',
      data: { ...data, date: dayjs(data.date).toISOString() }
    })
  ).data as { id: string } | ErrorResponseInstance
  if ('status' in result) {
    return result
  }
  return result.id
}

export default createActivity
