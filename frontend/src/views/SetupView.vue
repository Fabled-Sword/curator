<template>
  <!-- The first account. Shown while no account exists. Whoever makes
       it becomes the admin, so it can only be made for a few minutes after
       Curator starts; after that, a restart opens it again. -->
  <div class="fc-setup">
    <v-card class="fc-setup__card" elevation="2">
      <div class="fc-setup__brand">
        <img src="/favicon.svg" alt="" width="40" height="40" />
        <h1 class="fc-setup__title">Welcome to Fabled Curator</h1>
      </div>

      <template v-if="isOpen">
        <p class="text-body-2 mb-4">
          Create the first account. It becomes the admin: it can change every
          setting and invite everyone else.
          <span v-if="closesAt">Create it before {{ closesAt }}.</span>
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
          >Create the admin account</v-btn>
        </form>
      </template>

      <template v-else>
        <v-alert type="info" variant="tonal" class="mb-4">
          The time for creating the first account has passed. Restart Curator,
          then open this page within {{ windowMinutes }} minutes.
        </v-alert>
        <v-btn variant="tonal" block @click="recheck">I've restarted it</v-btn>
      </template>
    </v-card>
  </div>
</template>

<script setup>
import { computed, onMounted, ref } from 'vue'
import { useRouter } from 'vue-router'

import { FRONT_DOOR } from '../router.js'
import { useAuthStore } from '../stores/auth.js'

const auth = useAuthStore()
const router = useRouter()

const username = ref('')
const password = ref('')
const again = ref('')
const busy = ref(false)
const error = ref('')

onMounted(() => { document.title = 'Set up — Fabled Curator' })

const isOpen = computed(() => !!auth.setup?.open)
const windowMinutes = computed(() => auth.setup?.window_minutes ?? 15)
const closesAt = computed(() => {
  const at = auth.setup?.closes_at
  return at ? new Date(at).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' }) : ''
})
const mismatch = computed(() => !!again.value && again.value !== password.value)
const canSubmit = computed(() =>
  username.value.trim() && password.value.length >= 8 && password.value === again.value)

async function submit () {
  busy.value = true
  error.value = ''
  try {
    await auth.register(username.value, password.value)
    router.replace(FRONT_DOOR)
  } catch (e) {
    error.value = e?.body?.detail || e?.message || 'Could not create the account.'
    // The window may have closed, or someone else got there first.
    await auth.load()
    if (auth.account || !auth.setup?.needed) router.replace({ name: 'signin' })
  } finally {
    busy.value = false
  }
}

async function recheck () {
  await auth.load()
  if (!auth.setup?.needed) router.replace({ name: 'signin' })
}
</script>

<style scoped>
.fc-setup {
  min-height: 100vh;
  display: flex; align-items: center; justify-content: center;
  padding: 16px;
  background: rgb(var(--v-theme-background));
}
.fc-setup__card { width: 100%; max-width: 420px; padding: 28px 24px 20px; }
.fc-setup__brand {
  display: flex; align-items: center; gap: 12px; margin-bottom: 20px;
}
.fc-setup__title {
  font-family: 'Fraunces', Georgia, serif;
  font-size: 22px; font-weight: 500;
}
</style>
