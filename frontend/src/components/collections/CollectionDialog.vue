<template>
  <!-- Make a collection, or edit one: its name and description, and, for its
       owner, deleting it. Deleting a collection only removes the grouping; its
       pictures stay in the library. -->
  <v-dialog :model-value="modelValue" max-width="460" @update:model-value="emit('update:modelValue', $event)">
    <v-card>
      <v-card-title>{{ collection ? 'Edit collection' : 'New collection' }}</v-card-title>
      <v-card-text>
        <v-text-field
          v-model="name" label="Name" autofocus density="comfortable"
          :counter="MAX_COLLECTION_NAME" :maxlength="MAX_COLLECTION_NAME"
          :error-messages="error"
          @keydown.enter.prevent="submit"
        />
        <v-textarea
          v-model="description" label="Description (optional)"
          rows="2" auto-grow density="comfortable" counter="2000" maxlength="2000"
        />
      </v-card-text>
      <v-card-actions>
        <v-btn
          v-if="collection?.access === 'owner'" color="error" variant="text"
          :loading="busy === 'delete'" @click="remove"
        >{{ confirming ? `Delete, keeping its ${collection.count.toLocaleString()} pictures?` : 'Delete' }}</v-btn>
        <v-spacer />
        <v-btn variant="text" @click="emit('update:modelValue', false)">Cancel</v-btn>
        <v-btn
          color="accent" variant="flat" :loading="busy === 'save'"
          :disabled="!name.trim()" @click="submit"
        >{{ collection ? 'Save' : 'Create' }}</v-btn>
      </v-card-actions>
    </v-card>
  </v-dialog>
</template>

<script setup>
import { ref, watch } from 'vue'

import { MAX_COLLECTION_NAME, useCollectionsStore } from '../../stores/collections.js'
import { toast } from '../../utils/toast.js'

const props = defineProps({
  modelValue: { type: Boolean, default: false },
  // The collection to edit; null makes a new one.
  collection: { type: Object, default: null },
})
const emit = defineEmits(['update:modelValue', 'saved', 'deleted'])

const store = useCollectionsStore()
const name = ref('')
const description = ref('')
const error = ref('')
const busy = ref(null)
const confirming = ref(false)

watch(() => props.modelValue, (open) => {
  if (!open) return
  name.value = props.collection?.name || ''
  description.value = props.collection?.description || ''
  error.value = ''
  confirming.value = false
}, { immediate: true })

async function submit () {
  if (!name.value.trim() || busy.value) return
  busy.value = 'save'
  error.value = ''
  try {
    const row = props.collection
      ? await store.update(props.collection.id, { name: name.value, description: description.value })
      : await store.create(name.value, description.value || null)
    emit('saved', row)
    emit('update:modelValue', false)
  } catch (e) {
    // A taken name (409) or a refused value (400) is said beside the field.
    if (e.status === 409 || e.status === 400) error.value = e.message
    else toast({ text: `Could not save the collection: ${e.message}`, type: 'error' })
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
    await store.remove(props.collection.id)
    toast({ text: `Deleted the collection “${props.collection.name}”; its pictures are still in the library`, type: 'success' })
    emit('deleted', props.collection)
    emit('update:modelValue', false)
  } catch (e) {
    toast({ text: `Could not delete the collection: ${e.message}`, type: 'error' })
  } finally {
    busy.value = null
  }
}
</script>
