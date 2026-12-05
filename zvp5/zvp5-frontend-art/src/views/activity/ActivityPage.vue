<script setup lang="ts">
import { useRoute } from 'vue-router'
import { computed } from 'vue'
import { ZActivityPage } from '@/components/activity/'
import { useUserStore } from '@/stores/user'

const route = useRoute()
const user = useUserStore()

const id = computed(() => String(route.params.id ?? ''))
const session = computed(() => typeof route.query.session === 'string' ? route.query.session : '')
</script>

<template>
  <ZActivityPage class="px-16 py-12" :key="id + ':' + user._id" :id="id" :session="session" />
</template>
