<template>
  <!-- Share a collection. Its owner chooses who can see it, each from a
       date (a group first, everyone later), and who can change it (add and
       take out pictures, rename it). An editor or admin can share with groups
       and everyone signed in, and make links anyone can open without an
       account; anyone else shares with chosen accounts. Someone the owner let
       change it sees only the links, and makes and turns them off if they
       are an editor or admin. -->
  <v-dialog
    :model-value="modelValue" max-width="520" scrollable
    @update:model-value="emit('update:modelValue', $event)"
  >
    <v-card>
      <v-card-title>{{ owns ? 'Share' : 'Links to' }} “{{ collection?.name }}”</v-card-title>
      <v-card-text>
        <v-progress-linear v-if="loading" indeterminate class="mb-3" />
        <template v-else-if="!owns">
          <ShareLinks :collection-id="collection.id" />
        </template>
        <template v-else>
          <h3 class="fc-share__heading">Who can see it</h3>
          <AudienceList
            v-model="releases" dated :everyone="curates"
            empty-text="Only you, for now"
            :placeholder="curates ? 'Add a person, group or everyone…' : 'Add someone by username…'"
          />
          <h3 class="fc-share__heading mt-5">Who can change it</h3>
          <AudienceList
            v-model="editors" empty-text="Only you"
            :placeholder="curates ? 'Add a person or group…' : 'Add someone by username…'"
          />
          <template v-if="curates">
            <h3 class="fc-share__heading mt-5">Links</h3>
            <ShareLinks :collection-id="collection.id" />
          </template>
          <v-alert v-if="error" type="warning" variant="tonal" density="compact" class="mt-4">
            {{ error }}
          </v-alert>
        </template>
      </v-card-text>
      <v-card-actions>
        <v-spacer />
        <v-btn v-if="!owns" variant="text" @click="emit('update:modelValue', false)">Done</v-btn>
        <template v-else>
          <v-btn variant="text" @click="emit('update:modelValue', false)">Cancel</v-btn>
          <v-btn color="accent" variant="flat" :loading="saving" :disabled="loading" @click="save">
            Save
          </v-btn>
        </template>
      </v-card-actions>
    </v-card>
  </v-dialog>
</template>

<script setup>
import { computed, ref, watch } from 'vue'

import { useAuthStore } from '../../stores/auth.js'
import { useCollectionsStore } from '../../stores/collections.js'
import { audienceBody, releaseBody, rowFromServer } from '../../utils/releases.js'
import { toast } from '../../utils/toast.js'
import AudienceList from '../sharing/AudienceList.vue'
import ShareLinks from '../sharing/ShareLinks.vue'

const props = defineProps({
  modelValue: { type: Boolean, default: false },
  collection: { type: Object, default: null },
})
const emit = defineEmits(['update:modelValue', 'saved'])

const auth = useAuthStore()
const store = useCollectionsStore()
const curates = computed(() => auth.can('curate'))
// Who it is shared with is the owner's to see and change; its links are also
// open to the people the owner lets change it.
const owns = computed(() => props.collection?.access === 'owner')

const releases = ref([])
const editors = ref([])
const loading = ref(false)
const saving = ref(false)
const error = ref('')

watch(() => props.modelValue, async (open) => {
  if (!open || !props.collection || !owns.value) return
  error.value = ''
  loading.value = true
  try {
    const body = await store.getSharing(props.collection.id)
    releases.value = body.releases.map(rowFromServer)
    editors.value = body.editors.map(rowFromServer)
  } catch (e) {
    error.value = e?.body?.detail || e.message
  } finally {
    loading.value = false
  }
}, { immediate: true })

async function save () {
  saving.value = true
  error.value = ''
  try {
    const res = await store.putSharing(props.collection.id, {
      releases: releases.value.map(releaseBody),
      editors: editors.value.map(audienceBody),
    })
    emit('saved', res.collection)
    emit('update:modelValue', false)
    toast({ text: `Sharing saved for “${props.collection.name}”`, type: 'success' })
  } catch (e) {
    // An unknown username or a refused audience is said in the dialog.
    error.value = e?.body?.detail || e.message
  } finally {
    saving.value = false
  }
}
</script>

<style scoped>
.fc-share__heading {
  margin: 0 0 6px;
  font-size: 0.9rem;
  font-weight: 600;
}
</style>
