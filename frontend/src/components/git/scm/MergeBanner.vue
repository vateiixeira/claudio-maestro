<script setup lang="ts">
import { computed } from 'vue'
import IconAlert from '../../icons/IconAlert.vue'
import { BTN_DANGER, BTN_PRIMARY } from '../../ui/buttonStyles'
import type { RepoDetails } from '../../../types/api'

const props = defineProps<{ repo: RepoDetails; busy: boolean; asking: boolean }>()
const emit = defineEmits<{ ask: []; abort: [] }>()
const left = computed(() => props.repo.state?.conflicts.length ?? 0)
const incoming = computed(() => props.repo.state?.merge_branch ?? '')
const current = computed(() => props.repo.branch ?? props.repo.head ?? '')
const files = computed(() => (left.value === 1 ? '1 arquivo' : `${left.value} arquivos`))
</script>

<template>
  <div data-test="merge-banner" class="flex flex-col gap-3 border-b border-line pb-3">
    <p v-if="left > 0" class="m-0 text-sm leading-normal text-fg"><IconAlert :size="15" class="mr-1.5 inline-block align-[-2px] text-warning-soft" />O merge de <span class="font-mono text-[0.8125rem]">{{ incoming }}</span> em <span class="font-mono text-[0.8125rem]">{{ current }}</span> parou em {{ files }} com conflito.</p>
    <p v-else class="m-0 text-sm leading-normal text-fg">Conflitos resolvidos. Revise a mensagem e conclua o merge de <span class="font-mono text-[0.8125rem]">{{ incoming }}</span> em <span class="font-mono text-[0.8125rem]">{{ current }}</span>.</p>
    <div class="flex flex-wrap gap-2">
      <button v-if="left > 0" type="button" data-test="ask-claude" :disabled="busy || asking" :class="BTN_PRIMARY" @click="emit('ask')">{{ asking ? 'Abrindo a conversa…' : 'Pedir ao Claude para resolver' }}</button>
      <button type="button" data-test="merge-abort" :disabled="busy" :class="BTN_DANGER" @click="emit('abort')">Abortar merge</button>
    </div>
  </div>
</template>
