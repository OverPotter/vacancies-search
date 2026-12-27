<script setup lang="ts">
import { nextTick, onMounted, shallowRef, watch } from 'vue'
import OperationProgress from './OperationProgress.vue'

interface Profile { name: string; username: string; phone_tail: string }
interface Connection { profile: Profile | null; ready: boolean; detail: string }
type Step = 'closed' | 'credentials' | 'code' | 'password'

const props = defineProps<{ deliveryReady?: boolean }>()
const emit = defineEmits<{ connected: [] }>()
const connection = shallowRef<Connection | null>(null)
const step = shallowRef<Step>('closed')
const field = shallowRef<HTMLInputElement | null>(null)
const phone = shallowRef('')
const code = shallowRef('')
const password = shallowRef('')
const ticket = shallowRef('')
const busy = shallowRef(false)
const error = shallowRef('')

async function refresh() {
  try {
    const response = await fetch('/api/telegram/auth', { cache: 'no-store' })
    if (!response.ok) throw new Error()
    connection.value = await response.json()
  } catch {
    error.value = 'Не удалось прочитать состояние Telegram.'
  }
}

async function changeStep(value: Step) {
  step.value = value
  error.value = ''
  await nextTick()
  field.value?.focus({ preventScroll: true })
}

function close() {
  ticket.value = ''
  phone.value = ''
  code.value = ''
  password.value = ''
  void changeStep('closed')
}

async function send() {
  if (busy.value || step.value === 'closed') return
  const routes = {
    credentials: { url: 'request-code', body: { phone: phone.value.trim() } },
    code: { url: 'verify-code', body: { code: code.value.trim(), ticket: ticket.value } },
    password: { url: 'verify-password', body: { password: password.value, ticket: ticket.value } },
  }
  const route = routes[step.value]
  busy.value = true
  error.value = ''
  try {
    const response = await fetch('/api/telegram/auth/' + route.url, {
      method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(route.body),
    })
    const result = await response.json()
    if (!response.ok) {
      throw new Error(typeof result.detail === 'string' ? result.detail : 'Не удалось подключить Telegram.')
    }
    code.value = ''
    password.value = ''
    if (result.stage === 'connected') {
      close()
      await refresh()
      emit('connected')
      return
    }
    ticket.value = result.ticket
    await changeStep(result.stage)
  } catch (reason) {
    error.value = reason instanceof Error && !(reason instanceof TypeError)
      ? reason.message : 'Не удалось подключить Telegram. Проверьте соединение.'
  } finally {
    busy.value = false
  }
}

async function disconnect() {
  if (busy.value) return
  busy.value = true
  try {
    const response = await fetch('/api/telegram/auth/disconnect', { method: 'POST' })
    if (!response.ok) throw new Error('Не удалось отключить Telegram.')
    await refresh()
  } catch (reason) {
    error.value = reason instanceof Error ? reason.message : 'Не удалось отключить Telegram.'
  } finally {
    busy.value = false
  }
}

onMounted(refresh)
watch(() => props.deliveryReady, () => { void refresh() })
</script>

<template>
  <div class="telegram-connection" aria-label="Личный аккаунт Telegram">
    <div class="telegram-connection-header mail-actions">
      <div>
        <strong>Личный Telegram</strong>
        <p v-if="connection?.profile" :class="connection.ready ? 'telegram-profile' : 'telegram-profile telegram-profile-invalid'" role="status">
          {{ connection.ready ? 'Подключён' : 'Сессия недействительна' }}
          <span v-if="connection.profile.name"> · {{ connection.profile.name }}</span>
          <span v-if="connection.profile.username"> · @{{ connection.profile.username }}</span>
          <span v-if="!connection.profile.username"> · номер •••• {{ connection.profile.phone_tail }}</span>
        </p>
        <p v-else-if="connection">Аккаунт не подключён</p>
        <p v-if="connection?.profile && !connection.ready" class="telegram-warning" role="status">{{ connection.detail }}</p>
      </div>
      <div v-if="step === 'closed'" class="telegram-connection-actions">
        <button v-if="!connection?.profile || !connection.ready" class="button" type="button"
          @click="changeStep('credentials')">{{ connection?.profile ? 'Переподключить Telegram' : 'Подключить Telegram' }}</button>
        <button v-if="connection?.profile" class="button telegram-disconnect" type="button" :disabled="busy"
          @click="disconnect">Отключить сессию</button>
      </div>
    </div>

    <form v-if="step !== 'closed'" class="mail-form telegram-connection-form" @submit.prevent="send">
      <template v-if="step === 'credentials'">
        <p>API ID и API Hash берутся из env. Укажите номер телефона, чтобы получить код входа.</p>
        <label>Номер телефона
          <input ref="field" v-model="phone" type="tel" autocomplete="tel" placeholder="+375…"
            minlength="8" maxlength="16" required />
        </label>
      </template>
      <label v-else-if="step === 'code'">Код из Telegram
        <input ref="field" v-model="code" inputmode="numeric" autocomplete="one-time-code"
          pattern="[0-9]{4,12}" maxlength="12" required />
      </label>
      <label v-else>Пароль двухэтапной проверки
        <input ref="field" v-model="password" type="password" autocomplete="off" maxlength="256" required />
      </label>
      <div class="mail-actions">
        <button class="button primary" type="submit" :disabled="busy">
          {{ busy ? 'Подключаем…' : step === 'credentials' ? 'Получить код' : 'Подтвердить вход' }}
        </button>
        <button class="text-button" type="button" :disabled="busy" @click="close">Закрыть</button>
      </div>
      <OperationProgress v-if="busy" label="Подключаем Telegram…" />
    </form>
    <p v-if="error" class="journal-message application-error" role="alert">{{ error }}</p>
  </div>
</template>
