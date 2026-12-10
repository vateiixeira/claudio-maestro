<script setup lang="ts">
import type { NoticeItem } from '../../types/conversation'
import ItemNoteLine from './ItemNoteLine.vue'
import MemoryCard from './MemoryCard.vue'

defineProps<{ item: NoticeItem }>()
</script>

<template>
  <MemoryCard v-if="item.memory" :memory="item.memory" />
  <ItemNoteLine v-else-if="item.item_note" :item="item" />
  <div
    v-else
    :data-level="item.level"
    :role="item.level === 'error' ? 'alert' : undefined"
    class="py-[3px] text-[0.84375rem] leading-[1.6] whitespace-pre-wrap [overflow-wrap:anywhere]"
    :class="{
      'text-fg-muted': item.level === 'info',
      'text-secondary-soft': item.level === 'warning',
      'text-diff-del-fg': item.level === 'error',
    }"
  >{{ item.text }}</div>
</template>
