<script setup lang="ts">
import SaveBar from '../ui/SaveBar.vue'
import IconCheck from '../icons/IconCheck.vue'
import { ERROR } from '../ui/buttonStyles'

// The end of a form with a save button: the bar while something changed, and the confirmation in its place afterwards.
withDefaults(defineProps<{ dirty: boolean; saving: boolean; saved: boolean; error: string | null; savedText?: string; savedTest?: string }>(), { savedText: 'Preferências salvas', savedTest: 'saved' })
defineEmits<{ save: []; discard: [] }>()
</script>

<template>
  <!-- Without a visible submit button Enter would not send a form with more than one field. -->
  <button type="submit" hidden tabindex="-1" aria-hidden="true" />
  <SaveBar :dirty="dirty" :saving="saving" :error="error" @save="$emit('save')" @discard="$emit('discard')" />
  <p v-if="error && !dirty && !saving" role="alert" :class="ERROR">{{ error }}</p>
  <p v-if="saved && !dirty" :data-test="savedTest" role="status" class="sticky bottom-0 m-0 flex items-center gap-1.5 bg-surface py-3 text-sm text-ok-soft"><IconCheck :size="14" />{{ savedText }}</p>
</template>
