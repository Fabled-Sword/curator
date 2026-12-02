<template>
  <div class="fc-signin">
    <v-card class="fc-signin__card" elevation="2">
      <div class="fc-signin__brand">
        <img src="/favicon.svg" alt="" width="40" height="40" />
        <h1 class="fc-signin__title">Fabled Curator</h1>
      </div>
      <form @submit.prevent="submit">
        <v-text-field
          v-model="username" label="Username" autocomplete="username"
          variant="outlined" density="comfortable" autofocus
          :disabled="busy"
        />
        <v-text-field
          v-model="password" label="Password" type="password"
          autocomplete="current-password" variant="outlined" density="comfortable"
          :disabled="busy"
        />
        <v-alert
          v-if="error" type="warning" variant="tonal" density="compact" class="mb-4"
          role="alert"
        >{{ error }}</v-alert>
        <v-btn
          type="submit" color="accent" variant="flat" block size="large"
          :loading="busy" :disabled="!username || !password"
        >Sign in</v-btn>
      </form>
      <p class="fc-signin__hint text-caption">
        No account? Ask whoever runs this Curator for an invite.
      </p>
    </v-card>
  </div>
</template>

<script setup>
import { onMounted, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'

import { frontDoorFor } from '../router.js'
import { useAuthStore } from '../stores/auth.js'

const auth = useAuthStore()
const route = useRoute()
const router = useRouter()

const username = ref('')
const password = ref('')
const busy = ref(false)
const error = ref('')

onMounted(() => { document.title = 'Sign in — Fabled Curator' })

// Only a path inside this app: a crafted ?next=https://elsewhere must not
// carry someone off the site after they sign in.
function nextPath () {
  const next = route.query.next
  // A backslash counts too: browsers read "/\\elsewhere" as "//elsewhere".
  return typeof next === 'string' && /^\/(?![/\\])/.test(next) ? next : frontDoorFor(auth.account)
}

async function submit () {
  busy.value = true
  error.value = ''
  try {
    await auth.signIn(username.value, password.value)
    router.replace(nextPath())
  } catch (e) {
    error.value = e?.body?.detail || e?.message || 'Could not sign in.'
    password.value = ''
  } finally {
    busy.value = false
  }
}
</script>

<style scoped>
.fc-signin {
  min-height: 100vh;
  display: flex; align-items: center; justify-content: center;
  padding: 16px;
  background: rgb(var(--v-theme-background));
}
.fc-signin__card { width: 100%; max-width: 380px; padding: 28px 24px 20px; }
.fc-signin__brand {
  display: flex; align-items: center; gap: 12px; margin-bottom: 24px;
}
.fc-signin__title {
  font-family: 'Fraunces', Georgia, serif;
  font-size: 24px; font-weight: 500;
}
.fc-signin__hint {
  margin-top: 16px; text-align: center;
  color: rgb(var(--v-theme-on-surface-variant));
}
</style>
