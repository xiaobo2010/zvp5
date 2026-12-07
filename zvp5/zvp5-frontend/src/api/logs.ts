import type { Response } from '../../types'
import axios from '@/plugins/axios.ts'
import { ElNotification } from 'element-plus/es/components/notification/index.mjs'
import { translateKey } from '@/utils/errorMessage'
import type { Log } from '../../types/log'

export interface LogFilters {
  types?: string[]
  levels?: string[]
  time_start?: number
  time_end?: number
  log_id?: string
  user_query?: string
  client_ip?: string
  url?: string
  detail?: string
  user_agent?: string
  identity?: 'all' | 'identified' | 'anonymous'
  order?: 'desc' | 'asc'
  include_hidden?: boolean
}

export async function read(
  page: number = 1,
  perpage: number = 10,
  query: string = '',
  user: string = '',
  xuehai_id: string = '',
  options: LogFilters = {}
) {
  const result = (
    await axios('/logs', {
      params: {
        page,
        perpage,
        query,
        performer: user || undefined,
        xuehai_id: xuehai_id || undefined,
        type: options.types?.length ? options.types.join(',') : undefined,
        level: options.levels?.length ? options.levels.join(',') : undefined,
        time_start: options.time_start,
        time_end: options.time_end,
        log_id: options.log_id || undefined,
        user_query: options.user_query || undefined,
        client_ip: options.client_ip || undefined,
        url: options.url || undefined,
        detail: options.detail || undefined,
        user_agent: options.user_agent || undefined,
        identity: options.identity || undefined,
        order: options.order || undefined,
        include_hidden: options.include_hidden || undefined
      }
    })
  ).data as Response<Log[]> & {
    metadata: {
      size: number
    }
  }
  if (result.status === 'error') {
    ElNotification({
      title: translateKey('common.logListFetchFailed', { code: result.code }),
      message: result.message,
      type: 'error'
    })
    return
  }
  return {
    data: result.data,
    size: result.metadata.size
  }
}
