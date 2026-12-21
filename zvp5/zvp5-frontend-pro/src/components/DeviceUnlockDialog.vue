<script setup lang="ts">
import { onBeforeUnmount, onMounted, ref } from 'vue'
import { DEVICE_UNLOCK_REASON, registerDeviceUnlockPrompt } from '@/utils/deviceUnlock'

const dialog = ref<HTMLDialogElement>()
const password = ref('')
const reason = ref(DEVICE_UNLOCK_REASON)
let finish: ((value: string | null) => void) | undefined
let unregister: (() => void) | undefined

function settle(value: string | null) {
  password.value = ''
  if (dialog.value?.open) dialog.value.close()
  const resolve = finish
  finish = undefined
  resolve?.(value)
}

function prompt(message: string): Promise<string | null> {
  const target = dialog.value
  if (!target) return Promise.resolve(null)
  if (finish) settle(null)
  reason.value = message || DEVICE_UNLOCK_REASON
  password.value = ''
  if (!target.open) target.showModal()
  return new Promise((resolve) => {
    finish = resolve
  })
}

function submit() {
  const value = password.value
  if (!value) return
  settle(value)
}

onMounted(() => {
  unregister = registerDeviceUnlockPrompt(prompt)
})

onBeforeUnmount(() => {
  unregister?.()
  if (finish) settle(null)
})
</script>

<template>
  <dialog
    ref="dialog"
    class="device-unlock"
    aria-labelledby="device-unlock-title"
    @cancel.prevent="settle(null)"
  >
    <form class="device-unlock__form" @submit.prevent="submit">
      <h2 id="device-unlock-title" class="device-unlock__title">验证设备密码</h2>
      <p class="device-unlock__reason">{{ reason }}</p>
      <label class="device-unlock__label" for="device-unlock-password">当前账号密码</label>
      <input
        id="device-unlock-password"
        v-model="password"
        class="device-unlock__input"
        type="password"
        autocomplete="current-password"
        required
      />
      <div class="device-unlock__actions">
        <button type="button" class="device-unlock__cancel" @click="settle(null)">取消</button>
        <button type="submit" class="device-unlock__submit" :disabled="!password">确认</button>
      </div>
    </form>
  </dialog>
</template>

<style scoped>
.device-unlock {
  width: min(420px, calc(100% - 32px));
  margin: auto;
  padding: var(--space-5);
  border: 1px solid var(--glass-border);
  border-radius: var(--radius-xl);
  background: var(--surface-matte);
  color: var(--color-text-primary);
  box-shadow: var(--glass-floating-shadow);
}

.device-unlock::backdrop {
  background: rgb(16 27 50 / 42%);
}

.device-unlock__form {
  display: grid;
  gap: var(--space-3);
}

.device-unlock__title {
  margin: 0;
  font-size: var(--font-size-headline);
}

.device-unlock__reason,
.device-unlock__label {
  margin: 0;
  font-size: var(--font-size-callout);
}

.device-unlock__input,
.device-unlock__cancel,
.device-unlock__submit {
  min-height: 44px;
  padding: var(--space-2) var(--space-3);
  border: 1px solid var(--color-border-moderate);
  border-radius: var(--radius-sm);
  background: white;
  color: inherit;
  font: inherit;
}

.device-unlock__actions {
  display: flex;
  flex-wrap: wrap;
  justify-content: flex-end;
  gap: var(--space-2);
}

.device-unlock__submit {
  background: var(--accent-ink);
  color: white;
}

.device-unlock__submit:disabled {
  opacity: 0.5;
}
</style>
