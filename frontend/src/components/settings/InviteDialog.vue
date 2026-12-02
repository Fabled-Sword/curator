<template>
  <!-- Making an invite: choose the role, any groups the new account joins,
       and how long the link works, then copy the link. It is shown this once; the server keeps only a hash. -->
  <v-dialog
    :model-value="modelValue" max-width="480"
    @update:model-value="$emit('update:modelValue', $event)"
  >
    <v-card>
      <v-card-title>Invite someone</v-card-title>
      <v-card-text>
        <template v-if="!link">
          <v-select
            v-model="role" :items="roleItems" label="Their role" variant="outlined"
            density="comfortable" :hint="ROLE_HINTS[role]" persistent-hint class="mb-4"
          />
          <v-select
            v-if="store.groups.length" v-model="groupIds" :items="store.groups"
            item-title="name" item-value="id" label="Groups they join" variant="outlined"
            density="comfortable" multiple chips closable-chips hide-details class="mb-4"
          />
          <v-select
            v-model="days" :items="dayItems" label="The link works for" variant="outlined"
            density="comfortable" hide-details class="mb-4"
          />
          <v-alert v-if="error" type="warning" variant="tonal" density="compact" class="mb-3">
            {{ error }}
          </v-alert>
          <div class="d-flex justify-end" style="gap: 8px;">
            <v-btn variant="text" @click="close">Cancel</v-btn>
            <v-btn color="accent" variant="flat" :loading="busy" @click="make">Make the link</v-btn>
          </div>
        </template>
        <template v-else>
          <p class="text-body-2 mb-3">
            Send this link to the person you're inviting. It makes one account, and
            this is the only time it is shown.
          </p>
          <v-text-field
            :model-value="link" readonly variant="outlined" density="comfortable"
            hide-details class="mb-4" aria-label="Invite link" @focus="$event.target.select()"
          >
            <template #append-inner>
              <v-btn
                icon="mdi-content-copy" size="small" variant="text" aria-label="Copy the link"
                @click="copy"
              />
            </template>
          </v-text-field>
          <div class="d-flex justify-end">
            <v-btn color="accent" variant="flat" @click="close">Done</v-btn>
          </div>
        </template>
      </v-card-text>
    </v-card>
  </v-dialog>
</template>

<script setup>
import { computed, ref, watch } from 'vue'

import { ROLE_LABELS } from '../../stores/auth.js'
import { usePeopleStore } from '../../stores/people.js'
import { copyText } from '../../utils/clipboard.js'
import { toast } from '../../utils/toast.js'

defineProps({ modelValue: { type: Boolean, default: false } })
const emit = defineEmits(['update:modelValue'])

const store = usePeopleStore()

const ROLE_HINTS = {
  viewer: 'Browses the library and saves pictures for sharing',
  editor: 'Also tags, arranges and deletes',
  admin: 'Also changes settings and manages people',
}
const roleItems = Object.entries(ROLE_LABELS).map(([value, title]) => ({ value, title }))
const dayItems = computed(() => store.inviteDays.map((d) => ({
  value: d, title: d === 1 ? '1 day' : `${d} days`,
})))

const role = ref('viewer')
const days = ref(7)
const groupIds = ref([])
const link = ref('')
const busy = ref(false)
const error = ref('')

watch(() => store.inviteDays, (list) => {
  if (!list.includes(days.value)) days.value = list[Math.floor(list.length / 2)]
}, { immediate: true })

function close () {
  emit('update:modelValue', false)
  link.value = ''
  error.value = ''
  groupIds.value = []
}

async function make () {
  busy.value = true
  error.value = ''
  try {
    const token = await store.createInvite(role.value, days.value, groupIds.value)
    link.value = `${window.location.origin}/join?invite=${encodeURIComponent(token)}`
  } catch (e) {
    error.value = e?.body?.detail || e?.message || 'Could not make the invite.'
  } finally {
    busy.value = false
  }
}

async function copy () {
  try {
    await copyText(link.value)
    toast({ text: 'Link copied', type: 'success' })
  } catch {
    toast({ text: 'Copy failed — select the link and copy it', type: 'warning' })
  }
}
</script>
