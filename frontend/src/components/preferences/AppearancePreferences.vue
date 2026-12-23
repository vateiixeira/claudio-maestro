<script setup lang="ts">
import PreferencePage from './PreferencePage.vue'
import PreferenceSection from './PreferenceSection.vue'
import ThemePicker from './ThemePicker.vue'
import { UI_SCALES, setUiScale, uiScale } from '../../uiScale'

const scaleLabel = (scale: number) => `${Math.floor(scale)}%`
</script>

<template>
  <PreferencePage title="Aparência" lead="As cores e o tamanho do texto. Vale só neste navegador e muda na hora.">
    <ThemePicker />

    <PreferenceSection title="Tamanho do texto" hint="Aumenta ou diminui o app inteiro. Os maiores ajudam em telas 4K." hint-id="pref-ui-scale-help">
      <div role="radiogroup" aria-label="Tamanho do texto" aria-describedby="pref-ui-scale-help" class="flex flex-wrap gap-2 pt-3">
        <label
          v-for="scale in UI_SCALES"
          :key="scale"
          data-test="ui-scale-option"
          class="flex h-10 min-w-16 cursor-pointer items-center justify-center rounded-lg border px-3 text-sm tabular-nums has-[:focus-visible]:outline-2 has-[:focus-visible]:outline-offset-2 has-[:focus-visible]:outline-primary pointer-coarse:h-11"
          :class="uiScale === scale ? 'border-primary bg-card font-medium text-fg' : 'border-line-strong text-fg-muted hover:bg-panel hover:text-fg'"
        >
          <input
            type="radio"
            name="ui-scale"
            :value="scale"
            :checked="uiScale === scale"
            class="sr-only"
            @change="setUiScale(scale)"
          />
          {{ scaleLabel(scale) }}
        </label>
      </div>
    </PreferenceSection>
  </PreferencePage>
</template>
