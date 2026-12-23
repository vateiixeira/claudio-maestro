<script setup lang="ts">
import { RouterLink } from 'vue-router'
import { BTN_PRIMARY } from './ui/buttonStyles'

const steps = [
  'Crie um projeto escolhendo uma pasta do seu computador.',
  'Abra uma nova conversa nesse projeto.',
  'Converse com o Claude. Ele trabalha dentro da pasta do projeto.',
]
</script>

<template>
  <div data-test="first-steps" class="flex max-w-md flex-col gap-5">
    <h2 class="m-0 text-[1.75rem] leading-tight font-semibold tracking-tight">Nenhum projeto ainda</h2>
    <ol class="m-0 flex list-none flex-col gap-3 p-0 text-fg-muted">
      <li v-for="(step, index) in steps" :key="index" class="flex gap-3">
        <span class="w-3 shrink-0 text-fg-subtle tabular-nums" aria-hidden="true">{{ index + 1 }}</span>
        <span>{{ step }}</span>
      </li>
    </ol>
    <RouterLink to="/projects/new" :class="BTN_PRIMARY" class="w-fit">Criar o primeiro projeto</RouterLink>
  </div>
</template>
