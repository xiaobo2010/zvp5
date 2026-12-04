<template>
  <div class="pro-loading-indicator" role="status" aria-live="polite">
    <div class="pro-loading-indicator__bars" aria-hidden="true">
      <div
        v-for="index in 6"
        :key="index"
        class="pro-loading-indicator__bar"
        :style="{ '--bar-index': index - 1 }"
      />
    </div>
    <span class="pro-loading-indicator__label">{{ label }}</span>
  </div>
</template>

<script setup lang="ts">
interface Props {
  label?: string
}

withDefaults(defineProps<Props>(), {
  label: '加载中…'
})
</script>

<style scoped>
.pro-loading-indicator {
  display: inline-flex;
  flex-direction: column;
  align-items: center;
  gap: var(--space-3);
}

.pro-loading-indicator__bars {
  display: flex;
  align-items: center;
  gap: var(--space-2);
  /* reserve fixed height so surrounding layout doesn't shift during animation */
  height: var(--space-6);
}

.pro-loading-indicator__bar {
  width: var(--space-1);
  height: var(--space-3);
  background: var(--accent-ink);
  transform: skewX(-15deg);
  transform-origin: center;
  animation: bar-pulse 1.8s ease-in-out infinite backwards;
  animation-delay: calc(var(--bar-index) * 0.15s);
}

@keyframes bar-pulse {
  0%, 100% {
    transform: skewX(-15deg) scaleY(1);
    opacity: 0.35;
  }
  50% {
    transform: skewX(-15deg) scaleY(2.5);
    opacity: 1;
  }
}

.pro-loading-indicator__label {
  font-size: var(--font-size-caption);
  color: var(--color-text-secondary);
}

/* Respect reduced-motion: show static mid-height bars with no animation */
@media (prefers-reduced-motion: reduce) {
  .pro-loading-indicator__bar {
    animation: none;
    opacity: 0.6;
    transform: skewX(-15deg) scaleY(1.5);
  }
}
</style>
