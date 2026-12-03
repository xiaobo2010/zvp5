<script setup lang="ts">
withDefaults(
  defineProps<{
    code: string
    title?: string
    titleId?: string
    tone?: 'paper' | 'ink' | 'danger'
  }>(),
  { title: '', titleId: '', tone: 'paper' }
)
</script>

<template>
  <section class="art-panel" :data-tone="tone">
    <header class="art-panel__header">
      <span class="art-panel__code" aria-hidden="true">{{ code }}</span>
      <h2 :id="titleId || undefined" class="art-panel__title">
        <slot name="title">{{ title }}</slot>
      </h2>
      <div v-if="$slots.actions" class="art-panel__actions">
        <slot name="actions" />
      </div>
    </header>
    <div class="art-panel__body">
      <slot />
    </div>
  </section>
</template>
