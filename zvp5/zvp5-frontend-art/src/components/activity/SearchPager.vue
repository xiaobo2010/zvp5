<script setup lang="ts">
import { useI18n } from 'vue-i18n'

defineProps<{ page: number; hasNext: boolean; disabled?: boolean; label: string }>()
defineEmits<{ change: [page: number] }>()
const { t } = useI18n()
</script>

<template>
  <nav v-if="page > 1 || hasNext" class="search-pager" :aria-label="label">
    <button
      type="button"
      class="yg-btn yg-btn--ghost"
      :disabled="disabled || page === 1"
      @click="$emit('change', page - 1)"
    >
      {{ t('common.pagination.previous') }}
    </button>
    <span role="status">{{ t('common.pagination.pageAria', { page }) }}</span>
    <button
      type="button"
      class="yg-btn yg-btn--ghost"
      :disabled="disabled || !hasNext"
      @click="$emit('change', page + 1)"
    >
      {{ t('common.pagination.next') }}
    </button>
  </nav>
</template>

<style scoped>
.search-pager {
  display: flex;
  align-items: center;
  justify-content: center;
  flex-wrap: wrap;
  gap: 0.75rem;
  padding-top: 0.75rem;
  font-variant-numeric: tabular-nums;
}
</style>
