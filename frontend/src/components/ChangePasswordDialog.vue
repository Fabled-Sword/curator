<template>
  <!-- A new password. Without `accountId` it is the signed-in account's own
       (asks for the current one, keeps this browser signed in); with one it
       is an admin setting someone else's, which signs them out everywhere. -->
  <v-dialog
    :model-value="modelValue" max-width="420"
    @update:model-value="$emit('update:modelValue', $event)"
  >
    <v-card>
      <v-card-title>{{ title }}</v-card-title>
      <v-card-text>
        <form @submit.prevent="submit">
          <v-text-field
            v-if="!forOther" v-model="current" label="Current password" type="password"
            autocomplete="current-password" variant="outlined" density="comfortable"
            autofocus :disabled="busy"
          />
          <v-text-field
            v-model="password" label="New password" type="password"
            autocomplete="new-password" variant="outlined" density="comfortable"
            hint="At least 8 characters" persistent-hint class="mb-2"
            :autofocus="forOther" :disabled="busy"
          />
          <v-text-field
            v-model="again" label="New password again" type="password"
            autocomplete="new-password" variant="outlined" density="comfortable"
            :error-messages="mismatch ? ['The passwords differ.'] : []" :disabled="busy"
          />
          <p class="text-caption fc-muted mb-3">{{ consequence }}</p>
          <v-alert
            v-if="error" type="warning" variant="tonal" density="compact" class="mb-3"
            role="alert"
          >{{ error }}</v-alert>
          <div class="d-flex justify-end" style="gap: 8px;">
            <v-btn variant="text" :disabled="busy" @click="close">Cancel</v-btn>
            <v-btn
              type="submit" color="accent" variant="flat" :loading="busy" :disabled="!canSubmit"
            >Change password</v-btn>
          </div>
        </form>
      </v-card-text>
    </v-card>
  </v-dialog>
</template>

<script setup>
import { computed, ref, watch } from 'vue'

import { useAuthStore } from '../stores/auth.js'
import { usePeopleStore } from '../stores/people.js'
import { toast } from '../utils/toast.js'

const props = defineProps({
  modelValue: { type: Boolean, default: false },
  // Someone else's account, for an admin's reset; omitted for your own.
  accountId: { type: Number, default: null },
  username: { type: String, default: '' },
})
const emit = defineEmits(['update:modelValue'])

const auth = useAuthStore()
const people = usePeopleStore()

const current = ref('')
const password = ref('')
const again = ref('')
const busy = ref(false)
const error = ref('')

const forOther = computed(() => props.accountId != null)
const title = computed(() => (forOther.value ? `New password for ${props.username}` : 'Change your password'))
const consequence = computed(() => (forOther.value
  ? `${props.username} is signed out everywhere and signs in with the new password.`
  : "You stay signed in here. Anywhere else you're signed in is signed out."))
const mismatch = computed(() => !!again.value && again.value !== password.value)
const canSubmit = computed(() =>
  (forOther.value || current.value) && password.value.length >= 8 && password.value === again.value)

watch(() => props.modelValue, (open) => {
  if (!open) return
  current.value = ''
  password.value = ''
  again.value = ''
  error.value = ''
})

function close () { emit('update:modelValue', false) }

async function submit () {
  busy.value = true
  error.value = ''
  try {
    if (forOther.value) await people.resetPassword(props.accountId, password.value)
    else await auth.changePassword(current.value, password.value)
    toast({ text: 'Password changed', type: 'success' })
    close()
  } catch (e) {
    error.value = e?.body?.detail || e?.message || 'Could not change the password.'
  } finally {
    busy.value = false
  }
}
</script>
