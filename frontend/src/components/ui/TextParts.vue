<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { renderMarkdown } from '../../conversation/markdown'
import { replacePart, splitParts } from '../../textParts'
import IconChevron from '../icons/IconChevron.vue'
import { BTN, BTN_PRIMARY } from './buttonStyles'
import TextField from './TextField.vue'

// A long text (a soul, a memory, instructions) by its parts: each opens from its title and a preview, is read formatted,
// and is edited alone. `save` receives the whole text with that part changed, and answers when it is stored.
const props = defineProps<{
  text: string
  /** Without it the text is only read. */
  save?: (text: string) => Promise<unknown>
  /** What the part before the first heading is called. */
  introTitle?: string
  max?: number
}>()
const emit = defineEmits<{ editing: [open: boolean]; dirty: [changed: boolean] }>()

const parts = computed(() => splitParts(props.text))
// A text of one part has nothing to choose from: it opens at once.
const open = ref(new Set<number>())
const isOpen = (index: number) => parts.value.length === 1 || open.value.has(index)
function toggle(index: number) {
  const next = new Set(open.value)
  if (!next.delete(index)) next.add(index)
  open.value = next
}

const editing = ref<number | null>(null)
const draft = ref('')
const saving = ref(false)
const error = ref<string | null>(null)
watch(editing, (index) => emit('editing', index !== null))
const dirty = computed(() => editing.value !== null && draft.value !== (parts.value[editing.value]?.source ?? '').trim())
watch(dirty, (changed) => emit('dirty', changed))
function edit(index: number) {
  draft.value = parts.value[index]!.source.trim()
  error.value = null
  editing.value = index
  if (!isOpen(index)) toggle(index)
}
async function commit() {
  const index = editing.value
  if (index === null || !props.save) return
  saving.value = true
  error.value = null
  try {
    await props.save(replacePart(props.text, index, draft.value))
    editing.value = null
  } catch (e) {
    error.value = e instanceof Error ? e.message : 'Não foi possível salvar.'
  } finally {
    saving.value = false
  }
}
const html = (source: string) => renderMarkdown(source.trim())
const title = (index: number) => parts.value[index]!.title || props.introTitle || 'Abertura'
</script>

<template>
  <div data-test="text-parts" class="flex min-w-0 flex-col border-t border-line">
    <section v-for="(part, index) in parts" :key="index" data-test="text-part" class="min-w-0 border-b border-line" :style="{ paddingLeft: part.level > 2 ? `${(part.level - 2) * 14}px` : undefined }">
      <form v-if="editing === index" class="flex flex-col gap-3 py-3" @submit.prevent="commit">
        <TextField v-model="draft" multiline mono :rows="6" :max-rows="28" :label="`Editar ${title(index)}`" :max="max" :error="error" test="part-field" />
        <div class="flex justify-end gap-2">
          <button type="button" data-test="part-cancel" :class="BTN" :disabled="saving" @click="editing = null">Cancelar</button>
          <button type="submit" data-test="part-save" :class="BTN_PRIMARY" :disabled="saving || !dirty">{{ saving ? 'Salvando…' : 'Salvar trecho' }}</button>
        </div>
      </form>
      <template v-else>
        <div class="flex min-w-0 items-start gap-2">
          <button v-if="parts.length > 1" type="button" data-test="part-toggle" :aria-expanded="isOpen(index)" class="flex min-h-12 min-w-0 grow cursor-pointer items-start gap-2.5 border-0 bg-transparent py-3 text-left text-fg hover:bg-panel focus-visible:outline-2 focus-visible:-outline-offset-2 focus-visible:outline-primary" @click="toggle(index)">
            <IconChevron :size="14" :open="isOpen(index)" class="mt-1 shrink-0 text-fg-subtle" />
            <span class="flex min-w-0 flex-col gap-0.5">
              <span class="text-sm font-semibold">{{ title(index) }}</span>
              <span v-if="!isOpen(index) && part.preview" data-test="part-preview" class="line-clamp-2 text-[0.8125rem] text-fg-muted">{{ part.preview }}</span>
            </span>
          </button>
          <span v-else class="grow" />
          <button v-if="save && editing === null" type="button" data-test="part-edit" :aria-label="`Editar ${title(index)}`" class="mt-1.5 h-9 shrink-0 cursor-pointer rounded-md border-0 bg-transparent px-2.5 text-[0.8125rem] text-fg-muted hover:bg-card hover:text-fg focus-visible:outline-2 focus-visible:outline-primary pointer-coarse:h-11" @click="edit(index)">Editar</button>
        </div>
        <!-- The title is already written above the open part. -->
        <!-- eslint-disable-next-line vue/no-v-html -->
        <div v-if="isOpen(index)" data-test="part-body" class="markdown max-w-[72ch] pb-4" :class="{ 'pl-6 part-titled': parts.length > 1 && part.level }"><div v-html="html(part.source)" /></div>
      </template>
    </section>
    <p v-if="!parts.length" class="m-0 py-5 text-sm text-fg-muted"><slot name="empty">Ainda não há nada escrito.</slot></p>
  </div>
</template>

<style scoped>
.part-titled :deep(> div > :is(h1, h2, h3, h4, h5, h6):first-child) { display: none; }
</style>
