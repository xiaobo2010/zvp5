<script setup lang="ts">
import { computed, defineAsyncComponent } from 'vue'
import { splitVideoEmbeds } from '@/utils/videoEmbeds'
import ZNotificationVideo from './ZNotificationVideo.vue'

const ZMarkdown = defineAsyncComponent(() => import('@/components/markdown/ZMarkdown.vue'))

const props = defineProps<{
  source: string
}>()

const parts = computed(() => splitVideoEmbeds(props.source))
</script>

<template>
  <div class="z-notification-content">
    <template v-for="(part, index) in parts" :key="index">
      <ZMarkdown v-if="part.type === 'markdown'" :source="part.source" immediate />
      <ZNotificationVideo
        v-else
        :oid="part.oid"
        :src="part.src"
        :poster="part.poster"
        :title="part.alt"
      />
    </template>
  </div>
</template>

<style scoped>
.z-notification-content {
  min-width: 0;
}
</style>
