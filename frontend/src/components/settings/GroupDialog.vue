<template>
  <!-- Make a group, or change one: its name and who is in it, or delete it.
       A group is who art can be released to ahead of every viewer. -->
  <v-dialog
    :model-value="modelValue" max-width="480" scrollable
    @update:model-value="emit('update:modelValue', $event)"
  >
    <v-card>
      <v-card-title>{{ group ? group.name : 'New group' }}</v-card-title>
      <v-card-text>
        <v-text-field
          v-model="name" label="Name" autofocus density="comfortable"
          :counter="MAX_GROUP_NAME" :maxlength="MAX_GROUP_NAME" :error-messages="error"
          @keydown.enter.prevent="submit"
        />
        <v-list-subheader class="px-0">Who is in it</v-list-subheader>
        <v-list density="compact" class="fc-group-dialog__people">
          <v-list-item
            v-for="a in store.accounts" :key="a.id"
            :title="a.username" :subtitle="ROLE_LABELS[a.role]"
            @click="toggle(a.id)"
          >
            <template #prepend>
              <v-checkbox-btn
                :model-value="members.has(a.id)" density="compact" color="accent"
                :aria-label="`${a.username} is in the group`"
                @click.stop="toggle(a.id)"
              />
            </template>
          </v-list-item>
        </v-list>
      </v-card-text>
      <v-card-actions>
        <v-btn
          v-if="group" color="error" variant="text"
          :loading="busy === 'delete'" @click="remove"
        >{{ confirming ? 'Delete it?' : 'Delete' }}</v-btn>
        <v-spacer />
        <v-btn variant="text" @click="emit('update:modelValue', false)">Cancel</v-btn>
        <v-btn
          color="accent" variant="flat" :loading="busy === 'save'"
          :disabled="!name.trim()" @click="submit"
        >Save</v-btn>
      </v-card-actions>
    </v-card>
  </v-dialog>
</template>

<script setup>
import { ref, watch } from 'vue'

import { ROLE_LABELS } from '../../stores/auth.js'
import { usePeopleStore } from '../../stores/people.js'
import { toast } from '../../utils/toast.js'

// The server's limit (models/account_group.py MAX_GROUP_NAME).
const MAX_GROUP_NAME = 64

const props = defineProps({
  modelValue: { type: Boolean, default: false },
  // The group to change; null makes a new one.
  group: { type: Object, default: null },
})
const emit = defineEmits(['update:modelValue'])

const store = usePeopleStore()
const name = ref('')
const members = ref(new Set())
const error = ref('')
const busy = ref(null)
const confirming = ref(false)

watch(() => props.modelValue, (open) => {
  if (!open) return
  name.value = props.group ? props.group.name : ''
  members.value = new Set(props.group ? props.group.member_ids : [])
  error.value = ''
  confirming.value = false
}, { immediate: true })

function toggle (id) {
  const next = new Set(members.value)
  if (next.has(id)) next.delete(id)
  else next.add(id)
  members.value = next
}

async function submit () {
  if (!name.value.trim() || busy.value) return
  busy.value = 'save'
  error.value = ''
  try {
    let group = props.group
    if (!group) group = await store.createGroup(name.value)
    else if (name.value.trim() !== group.name) group = await store.renameGroup(group.id, name.value)
    await store.setGroupMembers(group.id, [...members.value])
    emit('update:modelValue', false)
  } catch (e) {
    // An empty or taken name is said beside the field.
    if (e.status === 400) error.value = e?.body?.detail || e.message
    else toast({ text: `Could not save the group: ${e.message}`, type: 'error' })
  } finally {
    busy.value = null
  }
}

async function remove () {
  if (!confirming.value) {
    confirming.value = true
    return
  }
  busy.value = 'delete'
  try {
    await store.deleteGroup(props.group.id)
    toast({ text: `Deleted “${props.group.name}”`, type: 'success' })
    emit('update:modelValue', false)
  } catch (e) {
    toast({ text: `Could not delete the group: ${e.message}`, type: 'error' })
  } finally {
    busy.value = null
  }
}
</script>

<style scoped>
.fc-group-dialog__people { max-height: 320px; overflow-y: auto; }
</style>
