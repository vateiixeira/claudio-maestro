<script setup lang="ts">
import { computed } from 'vue'
import { useRouter } from 'vue-router'
import { sessionRoute } from '../../bots/routes'
import IconFermata from '../icons/IconFermata.vue'
import { needsYouQueue, nextNeedsYou } from '../../nextNeedsYou'
import { useSessionsStore } from '../../stores/sessions'

const props = defineProps<{ currentId: string }>()

const sessions = useSessionsStore()
const router = useRouter()

// The same queue as the Inbox's "Espera você" tab, bots included, without the open conversation; the click walks it in order.
const queue = computed(() => needsYouQueue(sessions.withBots, props.currentId))

function goNext() {
  const next = nextNeedsYou(sessions.withBots, props.currentId)
  if (next) void router.push(sessionRoute(next))
}
</script>

<template>
  <button
    v-if="queue.length > 0"
    type="button"
    data-test="next-needs-you"
    :title="`Abrir a próxima conversa que espera você, sem contar esta (n). Outras esperando: ${queue.length}`"
    :aria-label="`Próxima conversa que espera você, ${queue.length} ${queue.length === 1 ? 'outra' : 'outras'}`"
    aria-keyshortcuts="n"
    class="inline-flex h-9 shrink-0 items-center gap-1.5 rounded-lg px-2.5 text-sm font-medium whitespace-nowrap text-secondary-soft hover:bg-card focus-visible:outline-2 focus-visible:outline-primary pointer-coarse:h-11"
    @click="goNext"
  >
    <IconFermata :size="16" />
    <span class="max-md:sr-only">Próxima</span>
    <span data-test="next-count" class="tabular-nums">{{ queue.length }}</span>
  </button>
</template>
