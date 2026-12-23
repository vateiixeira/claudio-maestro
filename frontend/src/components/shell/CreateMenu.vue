<script setup lang="ts">
import { computed, ref } from 'vue'
import IconPlus from '../icons/IconPlus.vue'
import KindMark from '../ui/KindMark.vue'
import MoreMenu, { type MoreMenuItem } from '../ui/MoreMenu.vue'
import { useCreations, type Creation } from '../../creations'

// "Criar", in the header: everything the person can start, each with its emoji and one line of what it is.
defineProps<{ compact?: boolean }>()
const creations = useCreations()
const items = computed<MoreMenuItem[]>(() => creations.value.map((c) => ({ id: c.id, label: c.name, test: c.id === 'conversation' ? 'nav-new' : `create-${c.id}` })))
const byId = (id: string): Creation => creations.value.find((c) => c.id === id)!
const root = ref<HTMLElement | null>(null)
// The menu gives the focus back to its button before this runs, so what opens can give it back there too.
function run(id: string) {
  byId(id).run(root.value?.querySelector<HTMLElement>('[data-test="create-menu"]'))
}
</script>

<template>
  <span ref="root" class="inline-flex">
    <MoreMenu
      data-test="create-menu"
      label="Criar"
      :items="items"
      :button-class="`inline-flex h-9 cursor-pointer items-center justify-center gap-1.5 rounded-lg border-0 bg-primary text-sm font-semibold text-primary-fg hover:bg-primary-soft focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-primary ${compact ? 'size-11 px-0' : 'pr-3.5 pl-2.5'}`"
      @select="run"
    >
      <template #trigger><IconPlus :size="16" /><span v-if="!compact">Criar</span></template>
      <template #item="{ item }">
        <span class="flex w-72 max-w-full items-center gap-3 py-1">
          <KindMark :identity="byId(item.id)" :size="32" />
          <span class="flex min-w-0 grow flex-col">
            <span class="font-medium">{{ item.label }}</span>
            <span class="truncate text-xs text-fg-muted">{{ byId(item.id).hint }}</span>
          </span>
          <kbd v-if="byId(item.id).shortcut" class="shrink-0 rounded border border-line-strong px-1.5 font-sans text-xs text-fg-subtle pointer-coarse:hidden">{{ byId(item.id).shortcut }}</kbd>
        </span>
      </template>
    </MoreMenu>
  </span>
</template>
