<script setup lang="ts">
import { computed, ref } from 'vue'
import { THEMES, setTheme, theme, type ThemeId } from '../../theme'
import ThemePreview from './ThemePreview.vue'

// The preview follows the card under the mouse, then the one with keyboard focus, then the active theme.
const hovered = ref<ThemeId | null>(null)
const focused = ref<ThemeId | null>(null)
const previewId = computed<ThemeId>(() => hovered.value ?? focused.value ?? theme.value)
const previewLabel = computed(() => THEMES.find((t) => t.id === previewId.value)?.label ?? '')

// Background, fields, action, what waits for you, links and error: the colors read from the card's own theme.
const SWATCH_TOKENS = ['bg', 'elevated', 'primary', 'secondary', 'info', 'diff-del-fg'] as const
</script>

<template>
  <fieldset class="@container m-0 flex min-w-0 flex-col gap-3 border-0 p-0" aria-describedby="pref-theme-help">
    <legend class="mb-3 flex min-h-10 w-full items-center border-b border-line-strong p-0 pb-1 text-[0.9375rem] font-semibold text-fg">Tema</legend>
    <div class="grid grid-cols-1 gap-2.5 @xs:grid-cols-2 @3xl:grid-cols-4">
      <!-- Each card is painted with its own theme (data-theme scopes the variables to the card). -->
      <label
        v-for="item in THEMES"
        :key="item.id"
        data-test="theme-option"
        :data-theme="item.id"
        class="flex min-w-0 cursor-pointer flex-col gap-2.5 rounded-xl border bg-panel px-3 py-2.5 text-fg has-[:focus-visible]:outline-2 has-[:focus-visible]:outline-offset-2 has-[:focus-visible]:outline-primary"
        :class="theme === item.id ? 'border-primary ring-1 ring-primary' : 'border-line hover:border-line-strong'"
        @mouseenter="hovered = item.id"
        @mouseleave="hovered = null"
        @focusin="focused = item.id"
        @focusout="focused = null"
      >
        <input
          type="radio"
          name="theme"
          :value="item.id"
          :checked="theme === item.id"
          class="sr-only"
          @change="setTheme(item.id)"
        />
        <span class="flex flex-wrap items-center gap-x-2 gap-y-1">
          <span data-test="theme-name" class="max-w-full text-sm font-medium [overflow-wrap:anywhere]">{{ item.label }}</span>
          <span
            v-if="theme === item.id"
            data-test="theme-active"
            class="shrink-0 rounded-full bg-primary px-2 py-px text-xs font-semibold text-primary-fg"
          >Ativo</span>
        </span>
        <span class="flex gap-1.5" aria-hidden="true">
          <span
            v-for="token in SWATCH_TOKENS"
            :key="token"
            data-test="theme-swatch"
            :data-token="token"
            class="size-4 rounded-full inset-ring inset-ring-white/15"
            :style="{ background: `var(--color-${token})` }"
          />
        </span>
      </label>
    </div>
    <div class="mt-1 flex flex-col gap-2">
      <p data-test="theme-preview-caption" class="m-0 text-sm font-medium text-fg">Prévia: {{ previewLabel }}</p>
      <ThemePreview :theme-id="previewId" />
    </div>
    <p id="pref-theme-help" class="m-0 max-w-[68ch] text-[0.8125rem] leading-relaxed text-fg-muted">
      <span class="pointer-coarse:hidden">Passe o mouse ou use as setas para ver cada tema na prévia. </span>As amostras são, na ordem: fundo, campos, ação, o que espera você, links e erro.
    </p>
  </fieldset>
</template>
