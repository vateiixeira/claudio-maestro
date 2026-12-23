<script setup lang="ts">
import ToggleSwitch from '../ui/ToggleSwitch.vue'
import { BTN } from '../ui/buttonStyles'
import IconCheck from '../icons/IconCheck.vue'
import IconFermata from '../icons/IconFermata.vue'
import PreferencePage from './PreferencePage.vue'
import PreferenceRow from './PreferenceRow.vue'
import PreferenceSection from './PreferenceSection.vue'
import { setNotificationPref, notificationPrefs, type NotificationPrefs } from '../../notificationPrefs'
import {
  notificationPermission,
  playAlertSound,
  refreshNotificationPermission,
  requestNotificationPermission,
  sendTestNotification,
} from '../../notifications'

type Option = { key: keyof NotificationPrefs; title: string; hint: string; label: string }
type Group = { id: 'needs-you' | 'follow' | 'how'; title: string; options: Option[] }

// No "Subagente falhou" here: the session list does not say when a subagent fails (only the open conversation
// does), so nothing would trigger it. Put it back when that information reaches the notifier.
const GROUPS: Group[] = [
  {
    id: 'needs-you',
    title: 'Precisa de você',
    options: [
      { key: 'permission', title: 'Pedido de permissão', hint: 'O Claude quer rodar um comando ou editar um arquivo.', label: 'Avisar em pedido de permissão' },
      { key: 'question', title: 'Pergunta', hint: 'O Claude parou para perguntar algo.', label: 'Avisar em pergunta' },
      { key: 'plan', title: 'Plano para aprovar', hint: 'Um plano espera a sua aprovação.', label: 'Avisar em plano para aprovar' },
    ],
  },
  {
    id: 'follow',
    title: 'Para acompanhar',
    options: [
      { key: 'finished', title: 'Turno concluído', hint: 'A conversa terminou o que estava fazendo.', label: 'Avisar em turno concluído' },
    ],
  },
  {
    id: 'how',
    title: 'Como avisar',
    options: [
      { key: 'onlyWhenHidden', title: 'Só quando o Maestro não estiver em foco', hint: 'Com a aba à vista, o aviso fica só na tela.', label: 'Só quando o Maestro não estiver em foco' },
      { key: 'sound', title: 'Tocar som', hint: 'Bipe curto e baixo, só para permissão, pergunta e plano.', label: 'Tocar som' },
    ],
  },
]

const noticeClass = 'flex flex-wrap items-center gap-x-3 gap-y-3 rounded-xl border border-secondary/50 bg-secondary-tint px-3.5 py-3 text-sm leading-relaxed text-fg'

// The permission can change in the browser's own settings while this screen stays closed.
refreshNotificationPermission()

function ask() {
  void requestNotificationPermission()
}
</script>

<template>
  <PreferencePage title="Notificações" lead="Os avisos do sistema para quando você não está olhando. As escolhas valem na hora e só neste navegador." role="group" aria-label="Preferências de notificações">
    <p v-if="notificationPermission === 'unsupported'" data-test="notif-unsupported" class="m-0 text-sm text-fg-muted">
      Este navegador não oferece notificações do sistema.
    </p>

    <div v-else-if="notificationPermission === 'default'" data-test="notif-notice" :class="noticeClass">
      <IconFermata :size="18" class="shrink-0 text-secondary" />
      <p class="m-0 min-w-0 flex-1 basis-60">
        <strong class="font-semibold text-secondary-soft">Ainda não ativadas neste navegador.</strong>
        As escolhas abaixo só passam a valer depois de ativar; o navegador vai pedir a sua confirmação.
      </p>
      <button
        type="button"
        data-test="notif-enable"
        class="h-9 cursor-pointer rounded-lg border-0 bg-secondary px-3.5 text-sm font-semibold whitespace-nowrap text-secondary-fg hover:bg-secondary-soft focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-secondary pointer-coarse:h-11 max-sm:w-full"
        @click="ask"
      >Ativar notificações</button>
    </div>

    <div v-else-if="notificationPermission === 'denied'" data-test="notif-denied" role="status" :class="noticeClass">
      <IconFermata :size="18" class="shrink-0 text-secondary" />
      <p class="m-0 min-w-0 flex-1">
        As notificações deste site estão bloqueadas no navegador. Para liberar, abra as configurações do site
        (o ícone ao lado do endereço), permita as notificações e volte aqui.
      </p>
    </div>

    <p v-else data-test="notif-granted" role="status" class="m-0 flex items-center gap-1.5 text-sm text-ok-soft">
      <IconCheck :size="14" />
      Notificações ativas neste navegador
    </p>

    <div class="@container min-w-0">
      <div class="grid items-start gap-x-10 gap-y-9 @2xl:grid-cols-[minmax(0,1fr)_16rem]">
        <div class="flex min-w-0 flex-col gap-8">
          <PreferenceSection v-for="group in GROUPS" :key="group.id" data-test="notif-group" :data-group="group.id" role="group" :title="group.title">
            <PreferenceRow v-for="option in group.options" :key="option.key" :label="option.title" :hint="option.hint">
              <button v-if="option.key === 'sound'" type="button" data-test="notif-sound-test" :class="BTN" @click="playAlertSound">Ouvir</button>
              <ToggleSwitch
                :data-test="`notif-pref-${option.key}`"
                :model-value="notificationPrefs[option.key]"
                :label="option.label"
                @update:model-value="setNotificationPref(option.key, $event)"
              />
            </PreferenceRow>
          </PreferenceSection>
        </div>

        <PreferenceSection title="Como vai aparecer">
          <div
            data-test="notif-preview"
            role="group"
            aria-label="Exemplo de aviso"
            class="mt-3 flex flex-col gap-1 rounded-xl border border-line-strong bg-card px-3.5 py-3 shadow-lg"
          >
            <div class="flex items-center gap-1.5 text-xs text-fg-muted">
              <IconFermata :size="13" class="text-secondary" />
              Cláudio Maestro
              <span class="flex-1" />
              agora
            </div>
            <div class="text-sm font-semibold text-fg">Ajustar a busca de projetos</div>
            <div class="text-[0.8125rem] leading-normal text-fg-muted">Pede permissão para rodar um comando.</div>
          </div>
          <p class="m-0 py-3 text-[0.8125rem] leading-relaxed text-fg-muted">O título é o da conversa e o texto diz o motivo. Clicar abre a conversa.</p>
          <button type="button" data-test="notif-test" :disabled="notificationPermission !== 'granted'" aria-describedby="notif-test-hint" :class="BTN" class="w-fit" @click="sendTestNotification">Enviar um teste</button>
          <p id="notif-test-hint" class="m-0 pt-2 text-[0.8125rem] leading-relaxed text-fg-muted">
            <template v-if="notificationPermission === 'default' || notificationPermission === 'denied'">O teste fica disponível depois de ativar. </template>Estas escolhas valem só neste navegador.
          </p>
        </PreferenceSection>
      </div>
    </div>
  </PreferencePage>
</template>
