<script setup lang="ts">
import { ref, toRefs } from 'vue'
import { useGroupsStore } from '@/stores/groups'
import { ZUserPosition } from '.'
import { ElButton } from 'element-plus/es/components/button/index.mjs'
import type { Group } from '@/../types'
import { useRouter } from 'vue-router'
import { useI18n } from 'vue-i18n'
import { useUserStore } from '@/stores/user'

const props = withDefaults(
  defineProps<{
    group: string
    grouping?: boolean
  }>(),
  {
    grouping: true
  }
)
const groups = useGroupsStore()
const user = useUserStore()
const router = useRouter()
const { t } = useI18n()
const { group, grouping } = toRefs(props)
const groupData = ref<Group>()
const error = ref(false)
const loading = ref(true)

groups
  .fetchGroup(group.value)
  .then((result) => {
    if (!result) {
      error.value = true
    } else {
      groupData.value = result
    }
    loading.value = false
  })
  .catch(() => {
    error.value = true
    loading.value = false
  })

function openGroup() {
  if (user.relatedGroup(groupData.value?._id ?? '')) {
    router.push(`/group/${groupData.value?._id}`)
  }
}
</script>

<template>
  <ZUserPosition
    v-if="!loading && !error"
    :position="groupData?.permissions?.length ? groupData.permissions : ['student']"
    :group="grouping"
    :text="groupData?.name"
    @dblclick="openGroup"
  />
  <ElButton v-else-if="loading" loading text bg round size="small" type="info">
    {{ t('common.loading') }}
  </ElButton>
  <ElButton v-else text bg round size="small" type="info">
    {{ t('common.unknown') }}
  </ElButton>
</template>
