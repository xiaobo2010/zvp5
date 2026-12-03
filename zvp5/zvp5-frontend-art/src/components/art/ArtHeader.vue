<script setup lang="ts">
withDefaults(
  defineProps<{
    catalogue: string
    eyebrow: string
    title?: string
    lead?: string
  }>(),
  { title: '', lead: '' }
)
</script>

<template>
  <header class="art-header">
    <div class="art-header__copy">
      <p class="art-eyebrow">{{ eyebrow }}</p>
      <h1 class="art-title">
        <slot name="title">{{ title }}</slot>
      </h1>
      <p v-if="lead || $slots.lead" class="art-lead">
        <slot name="lead">{{ lead }}</slot>
      </p>
    </div>
    <span class="art-catalogue" aria-hidden="true">{{ catalogue }}</span>
    <span class="art-header__brush" aria-hidden="true"></span>
  </header>
</template>
