<template>
  <!-- Opening an invite link: make the account an admin invited you
       to make. The role comes from the invite. -->
  <div class="fc-join">
    <v-card class="fc-join__card" elevation="2">
      <div class="fc-join__brand">
        <img src="/favicon.svg" alt="" width="40" height="40" />
        <h1 class="fc-join__title">Join Fabled Curator</h1>
      </div>

      <v-progress-linear v-if="checking" indeterminate class="mb-4" />

      <template v-else-if="invite">
        <p class="text-body-2 mb-4">
          You've been invited as {{ article }} <strong>{{ roleLabel }}</strong>.
          Choose a username and password for your account.
        </p>
        <form @submit.prevent="submit">
          <v-text-field
            v-model="username" label="Username" autocomplete="username"
            variant="outlined" density="comfortable" autofocus :disabled="busy"
          />
          <v-text-field
            v-model="password" label="Password" type="password"
            autocomplete="new-password" variant="outlined" density="comfortable"
            hint="At least 8 characters" persistent-hint class="mb-2" :disabled="busy"
          />
          <v-text-field
            v-model="again" label="Password again" type="password"
            autocomplete="new-password" variant="outlined" density="comfortable"
            :error-messages="mismatch ? ['The passwords differ.'] : []" :disabled="busy"
          />
          <v-alert
            v-if="error" type="warning" variant="tonal" density="compact" class="mb-4"
            role="alert"
          >{{ error }}</v-alert>
          <v-btn
            type="submit" color="accent" variant="flat" block size="large"
            :loading="busy" :disabled="!canSubmit"
          >Create my account</v-btn>
        </form>
      </template>

      <template v-else>
        <v-alert type="info" variant="tonal" class="mb-4">{{ unusable }}</v-alert>
        <v-btn variant="tonal" block :to="{ name: 'signin' }">Go to sign in</v-btn>
      </template>
    </v-card>
  </div>
</template>

<script setup>
import { computed, onMounted, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'

import { useApi } from '../composables/useApi.js'
import { frontDoorFor } from '../router.js'
import { ROLE_LABELS, useAuthStore } from '../stores/auth.js'

const auth = useAuthStore()
const api = useApi()
const route = useRoute()
const router = useRouter()

const token = computed(() => String(route.query.invite || ''))
const invite = ref(null)
const checking = ref(true)
const unusable = ref('')
const username = ref('')
const password = ref('')
const again = ref('')
const busy = ref(false)
const error = ref('')

const roleLabel = computed(() => ROLE_LABELS[invite.value?.role] || '')
const article = computed(() => (invite.value?.role === 'admin' || invite.value?.role === 'editor' ? 'an' : 'a'))
const mismatch = computed(() => !!again.value && again.value !== password.value)
const canSubmit = computed(() =>
  username.value.trim() && password.value.length >= 8 && password.value === again.value)

onMounted(async () => {
  document.title = 'Join — Fabled Curator'
  try {
    invite.value = token.value
      ? await api.get('/api/auth/invite', { params: { token: token.value } })
      : null
    if (!invite.value) unusable.value = 'This link has no invite in it. Ask for a new one.'
  } catch (e) {
    unusable.value = e?.body?.detail || 'This invite has been used or has expired. Ask for a new one.'
  } finally {
    checking.value = false
  }
})

async function submit () {
  busy.value = true
  error.value = ''
  try {
    await auth.join(token.value, username.value, password.value)
    router.replace(frontDoorFor(auth.account))
  } catch (e) {
    error.value = e?.body?.detail || e?.message || 'Could not create the account.'
  } finally {
    busy.value = false
  }
}
</script>

<style scoped>
.fc-join {
  min-height: 100vh;
  display: flex; align-items: center; justify-content: center;
  padding: 16px;
  background: rgb(var(--v-theme-background));
}
.fc-join__card { width: 100%; max-width: 420px; padding: 28px 24px 20px; }
.fc-join__brand {
  display: flex; align-items: center; gap: 12px; margin-bottom: 20px;
}
.fc-join__title {
  font-family: 'Fraunces', Georgia, serif;
  font-size: 22px; font-weight: 500;
}
</style>
