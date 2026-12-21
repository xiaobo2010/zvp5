<script setup lang="ts">
import { computed } from 'vue'
import { splitVideoEmbeds } from '@/utils/videoEmbeds'
import { renderMarkdown } from '@/utils/markdown'
import NotificationVideo from '@/components/NotificationVideo.vue'

const props = defineProps<{
  source: string
}>()

const parts = computed(() => splitVideoEmbeds(props.source))
</script>

<template>
  <div class="notification-content">
    <template v-for="(part, index) in parts" :key="index">
      <div
        v-if="part.type === 'markdown'"
        class="notification-content__markdown"
        v-html="renderMarkdown(part.source)"
      ></div>
      <NotificationVideo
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
.notification-content {
  min-width: 0;
  overflow-wrap: anywhere;
}
</style>
