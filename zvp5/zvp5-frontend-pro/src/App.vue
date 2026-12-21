<script setup lang="ts">
import { RouterView } from 'vue-router'
import AmbientCanvas from '@/components/AmbientCanvas.vue'
import SiteNav from '@/components/SiteNav.vue'
import DeviceUnlockDialog from '@/components/DeviceUnlockDialog.vue'
import ProLoadingIndicator from '@/components/ProLoadingIndicator.vue'
import { useAmbientPalette } from '@/composables/appearance'
import { routeLoading } from '@/composables/pageTransition'

const palette = useAmbientPalette()
</script>

<template>
  <div class="pro-app" :class="`palette-${palette}`">
    <AmbientCanvas :phase="palette" />
    <SiteNav />
    <DeviceUnlockDialog />
    <main id="main" data-page-surface :aria-busy="routeLoading ? 'true' : undefined">
      <RouterView />
    </main>
    <Transition name="route-loading">
      <div
        v-if="routeLoading"
        class="pro-route-loading"
      >
        <ProLoadingIndicator label="正在加载页面…" />
      </div>
    </Transition>
  </div>
</template>

<style>
/* The shared Canary guide mounts under body, outside Pro's palette scope. */
dialog.zvms-theme-dialog[data-theme-app='canary-pro'] {
  --picker-hover: var(--color-bg-sunken, Canvas);
  margin: auto;
}
</style>
