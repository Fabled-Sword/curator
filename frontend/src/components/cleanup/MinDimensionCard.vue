<template>
  <MaintenanceTile
    icon="mdi-image-size-select-small"
    title="Minimum dimensions"
    blurb="Delete images below the import min-width / min-height threshold."
    destructive
  >
    <p class="fc-muted text-body-2 mb-3">
      Mirrors the import-time <code>min_width</code> / <code>min_height</code>
      filter, applied retroactively to the existing library.
    </p>

    <v-row density="compact">
      <v-col cols="6">
        <v-text-field
          v-model.number="minW" label="Min width (px)" type="number"
          min="0" density="compact" hide-details
        />
      </v-col>
      <v-col cols="6">
        <v-text-field
          v-model.number="minH" label="Min height (px)" type="number"
          min="0" density="compact" hide-details
        />
      </v-col>
    </v-row>

    <div class="d-flex align-center mt-3" style="gap: 10px;">
      <v-btn
        color="accent" variant="flat" rounded="pill"
        prepend-icon="mdi-magnify"
        :loading="busy"
        @click="onPreview"
      >Preview</v-btn>

      <span v-if="preview" class="text-body-2">
        <strong>{{ preview.count }}</strong> image(s) would be deleted.
      </span>
    </div>

    <v-btn
      v-if="preview && preview.count > 0"
      class="mt-3"
      color="error" variant="flat" rounded="pill"
      prepend-icon="mdi-delete"
      @click="onDeleteClick"
    >Delete {{ preview.count }} matching...</v-btn>

    <DestructiveConfirmModal
      v-model="showModal"
      action="delete"
      kind="min-dim"
      tier="C"
      :expected-token-override="preview?.confirm_token || ''"
      :projected-counts="projectedCounts"
      :description="`Width < ${minW} OR height < ${minH}`"
      @confirm="onConfirmedDelete"
    />
  </MaintenanceTile>
</template>

<script setup>
import { toast } from '../../utils/toast.js'
import { onMounted, ref } from 'vue'

import DestructiveConfirmModal from '../modal/DestructiveConfirmModal.vue'
import { useCleanupStore } from '../../stores/cleanup.js'
import MaintenanceTile from '../common/MaintenanceTile.vue'

// Backend's preview response hands the full Tier-C confirm token back
// as `confirm_token` (e.g. `delete-min-dim-1a2b3c4d`); passed straight
// to the modal via `expected-token-override`. We previously
// reconstructed via Web Crypto's SHA-256, but `crypto.subtle` is
// Secure-Context-gated and undefined on plain-HTTP origins, so the
// Delete button silently swallowed the TypeError.

const store = useCleanupStore()
const minW = ref(0)
const minH = ref(0)
const preview = ref(null)
const busy = ref(false)
const showModal = ref(false)
const projectedCounts = ref({})

onMounted(async () => {
  await store.loadDefaults()
  minW.value = store.defaults.min_width
  minH.value = store.defaults.min_height
})

async function onPreview() {
  busy.value = true
  try {
    preview.value = await store.previewMinDim(minW.value, minH.value)
  } catch (e) {
    toast({ text: `Preview failed: ${e.message}`, type: 'error' })
  } finally {
    busy.value = false
  }
}

function onDeleteClick() {
  projectedCounts.value = { 'Images to delete': preview.value.count }
  showModal.value = true
}

async function onConfirmedDelete(token) {
  try {
    const res = await store.deleteMinDim(minW.value, minH.value, token)
    toast({
      text: `Deleted ${res.deleted} image(s)`, type: 'success',
    })
    preview.value = null
  } catch (e) {
    toast({ text: `Delete failed: ${e.message}`, type: 'error' })
  }
}
</script>
