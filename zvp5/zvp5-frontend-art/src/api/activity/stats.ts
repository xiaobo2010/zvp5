import axios from '@/plugins/axios'
import type { ActivityStatistics } from '@/../types'

async function getActivityAnalysis(
  aid: string,
  options: { includeRosters?: boolean } = {}
): Promise<ActivityStatistics> {
  const response = await axios({
    url: `/v1/statistics/activities/${aid}/analysis`,
    method: 'get',
    params:
      options.includeRosters === undefined
        ? undefined
        : { include_rosters: options.includeRosters }
  })

  return response.data as ActivityStatistics
}

export { getActivityAnalysis as analysis }
