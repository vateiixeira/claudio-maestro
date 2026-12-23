<script setup lang="ts">
import { BTN, BTN_PRIMARY } from './buttonStyles'

// The bar that saves a form: it is on the screen only while there is something to save, at the end of what scrolls.
withDefaults(defineProps<{ dirty: boolean; saving?: boolean; error?: string | null; saveLabel?: string; text?: string; disabled?: boolean }>(), { saveLabel: 'Salvar', text: 'Alterações não salvas' })
defineEmits<{ save: []; discard: [] }>()
</script>

<template>
  <Transition name="save-bar">
    <div v-if="dirty || saving" data-test="save-bar" role="region" aria-label="Salvar alterações" class="save-bar sticky bottom-0 z-10 -mx-1 flex flex-wrap items-center gap-x-3 gap-y-2 border-t border-line-strong bg-surface px-1 py-3">
      <span class="min-w-0 grow text-sm" :class="error ? 'text-diff-del-fg' : 'text-fg-muted'" :role="error ? 'alert' : undefined">{{ error || text }}</span>
      <button type="button" data-test="save-discard" :class="BTN" :disabled="saving" @click="$emit('discard')">Descartar</button>
      <button type="button" data-test="save" :class="BTN_PRIMARY" :disabled="saving || disabled" @click="$emit('save')">{{ saving ? 'Salvando…' : saveLabel }}</button>
    </div>
  </Transition>
</template>

<style scoped>
.save-bar { padding-bottom: max(0.75rem, env(safe-area-inset-bottom)); }
.save-bar-enter-active, .save-bar-leave-active { transition: transform 180ms var(--ease-maestro), opacity 180ms; }
.save-bar-enter-from, .save-bar-leave-to { transform: translateY(100%); opacity: 0; }
@media (prefers-reduced-motion: reduce) { .save-bar-enter-active, .save-bar-leave-active { transition: none; } }
</style>
