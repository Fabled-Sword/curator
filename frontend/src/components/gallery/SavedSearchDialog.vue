<template>
  <!-- Save the current gallery filter under a name, or edit a saved search:
       rename it, pin or unpin it from the top of the gallery, or delete it. -->
  <v-dialog :model-value="modelValue" max-width="440" @update:model-value="emit('update:modelValue', $event)">
    <v-card>
      <v-card-title>{{ search ? 'Saved search' : 'Save this search' }}</v-card-title>
      <v-card-text>
        <v-text-field
          v-model="name" label="Name" autofocus
          :counter="MAX_SAVED_NAME" :maxlength="MAX_SAVED_NAME"
          :error-messages="error" density="comfortable"
          @keydown.enter.prevent="submit"
        />
        <v-switch
          v-model="pin" color="accent" density="compact" hide-details
          label="Pin to the top of the gallery"
        />
        <p class="fc-saved-dialog__hint">
          A saved search keeps the filter, not a list: pictures added later
          show up in it.
        </p>
      </v-card-text>
      <v-card-actions>
        <v-btn
          v-if="search" color="error" variant="text"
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

import { MAX_SAVED_NAME, useSavedSearchesStore } from '../../stores/savedSearches.js'
import { toast } from '../../utils/toast.js'

const props = defineProps({
  modelValue: { type: Boolean, default: false },
  // The saved search to edit; null saves `query` as a new one.
  search: { type: Object, default: null },
  query: { type: Object, default: null },
  suggested: { type: String, default: '' },
})
const emit = defineEmits(['update:modelValue'])

const saved = useSavedSearchesStore()
const name = ref('')
const pin = ref(true)
const error = ref('')
const busy = ref(null)
const confirming = ref(false)

watch(() => props.modelValue, (open) => {
  if (!open) return
  name.value = props.search ? props.search.name : props.suggested
  pin.value = props.search ? props.search.pinned : true
  error.value = ''
  confirming.value = false
}, { immediate: true })

async function submit () {
  if (!name.value.trim() || busy.value) return
  busy.value = 'save'
  error.value = ''
  try {
    if (props.search) {
      await saved.update(props.search.id, { name: name.value.trim(), pinned: pin.value })
    } else {
      await saved.save(name.value.trim(), props.query, pin.value)
      toast({ text: `Saved “${name.value.trim()}”`, type: 'success' })
    }
    emit('update:modelValue', false)
  } catch (e) {
    // A taken name (409) or a refused filter (400) is said beside the field.
    if (e.status === 409 || e.status === 400) error.value = e.message
    else toast({ text: `Could not save the search: ${e.message}`, type: 'error' })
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
    await saved.remove(props.search.id)
    toast({ text: `Deleted “${props.search.name}”`, type: 'success' })
    emit('update:modelValue', false)
  } catch (e) {
    toast({ text: `Could not delete the search: ${e.message}`, type: 'error' })
  } finally {
    busy.value = null
  }
}
</script>

<style scoped>
.fc-saved-dialog__hint {
  margin: 12px 0 0;
  font-size: 13px;
  color: rgb(var(--v-theme-on-surface-variant));
}
</style>
