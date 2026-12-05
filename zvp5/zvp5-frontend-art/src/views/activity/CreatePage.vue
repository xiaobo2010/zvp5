<script lang="ts" setup>
import { useRoute, useRouter } from 'vue-router'
import { ElResult } from 'element-plus/es/components/result/index.mjs'
import { ElCard } from 'element-plus/es/components/card/index.mjs'
import { onMounted, ref } from 'vue'
import { useI18n } from 'vue-i18n'
import type { CreateActivityType } from '@/../types'
import { ZActivityCreate, ZUploadFile } from '@/components'
import { useHeaderStore } from '@/stores/header'
import { ensureRegisterAccess } from './registerAccess'

const route = useRoute()
const router = useRouter()
const { t } = useI18n()
const header = useHeaderStore()

header.setHeader(t('nav.register'))

const type = (route.params?.type as CreateActivityType) ?? 'normal'

const effective = ref(false)
const allowed = ref(false)

onMounted(async () => {
  allowed.value = await ensureRegisterAccess(router)
})

if (typeof type === 'string' && ['normal', 'upload'].includes(type as string)) {
  effective.value = true
}
</script>

<template>
  <div v-if="allowed">
    <ElCard v-if="!effective" class="m-4">
      <ElResult
        icon="error"
        :title="t('nav.pages.NotFound.title')"
        :status="404"
        :sub-title="t('nav.pages.NotFound.description')"
      />
    </ElCard>
    <ZUploadFile v-else-if="type === 'upload'" />
    <ZActivityCreate v-else :type="type" />
  </div>
</template>
