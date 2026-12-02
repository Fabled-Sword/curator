<template>
  <v-dialog :model-value="modelValue" max-width="520" @update:model-value="$emit('update:modelValue', $event)">
    <v-card>
      <v-card-title class="text-body-1">One creator, two artists</v-card-title>
      <v-card-text>
        <p class="text-body-2 mb-2">Keep which name?</p>
        <v-btn-toggle v-model="keepId" mandatory density="compact" color="accent" class="mb-4">
          <v-btn v-for="s in sides" :key="s.id" :value="s.id" size="small">{{ s.name }}</v-btn>
        </v-btn-toggle>

        <div v-if="loading" class="d-flex align-center ga-2">
          <v-progress-circular indeterminate size="18" width="2" color="accent" />
          <span class="text-body-2 fc-muted">Counting what would move…</span>
        </div>
        <v-alert v-else-if="error" type="error" variant="tonal" density="compact">{{ error }}</v-alert>
        <ul v-else-if="preview" class="fc-amerge__list text-body-2">
          <li>
            <strong>{{ preview.pictures }}</strong> pictures and
            <strong>{{ preview.posts }}</strong> posts move to
            <strong>{{ preview.keep.name }}</strong>.
          </li>
          <li v-if="preview.shared_posts">
            {{ preview.shared_posts }} of those posts are already under
            {{ preview.keep.name }} and become one post each.
          </li>
          <li v-if="preview.sources">
            {{ preview.sources }} source{{ preview.sources === 1 ? '' : 's' }} move<template
              v-if="preview.shared_sources">, {{ preview.shared_sources }} already
              held by both</template>.
          </li>
          <li>
            “{{ preview.gone.name }}” becomes another name for {{ preview.keep.name }},
            so later imports under that name land there.
          </li>
          <li class="fc-muted">Files stay where they are on disk.</li>
        </ul>
      </v-card-text>
      <v-card-actions>
        <v-spacer />
        <v-btn variant="text" :disabled="merging" @click="$emit('update:modelValue', false)">Cancel</v-btn>
        <v-btn
          color="accent" variant="flat" rounded="pill"
          :disabled="!preview" :loading="merging" @click="confirm"
        >Merge into {{ preview?.keep.name || '…' }}</v-btn>
      </v-card-actions>
    </v-card>
  </v-dialog>
</template>

<script setup>
import { computed, ref, watch } from 'vue'
import { useApi } from '../../composables/useApi.js'
import { toast } from '../../utils/toast.js'

// Merges two artists that are one creator. Either side can be kept; the other
// is folded into it and its name kept as an alias.
const props = defineProps({
  modelValue: { type: Boolean, default: false },
  a: { type: Object, default: null },
  b: { type: Object, default: null },
  // Which side is kept unless the operator switches it.
  defaultKeepId: { type: Number, default: null }
})
const emit = defineEmits(['update:modelValue', 'merged'])
const api = useApi()

const sides = computed(() => [props.a, props.b].filter(Boolean))
const keepId = ref(null)
const preview = ref(null)
const loading = ref(false)
const error = ref(null)
const merging = ref(false)

const goneId = computed(() => sides.value.find(s => s.id !== keepId.value)?.id ?? null)

async function load() {
  preview.value = null
  error.value = null
  if (!keepId.value || !goneId.value) return
  loading.value = true
  const want = keepId.value
  try {
    const body = await api.get(`/api/artists/${goneId.value}/merge-preview`, {
      params: { into: keepId.value }
    })
    if (want === keepId.value) preview.value = body
  } catch (e) {
    error.value = e.message
  } finally {
    loading.value = false
  }
}

watch(() => [props.modelValue, props.a?.id, props.b?.id], ([open]) => {
  if (!open) return
  keepId.value = props.defaultKeepId ?? props.a?.id ?? null
  load()
}, { immediate: true })
watch(keepId, () => { if (props.modelValue) load() })

async function confirm() {
  if (!preview.value) return
  merging.value = true
  try {
    const out = await api.post(`/api/artists/${goneId.value}/merge`, {
      body: { into: keepId.value }
    })
    toast({ text: `Merged ${out.gone.name} into ${out.keep.name}`, type: 'success' })
    emit('update:modelValue', false)
    emit('merged', out)
  } catch (e) {
    toast({ text: `Merge failed: ${e.message}`, type: 'error' })
  } finally {
    merging.value = false
  }
}
</script>

<style scoped>
.fc-amerge__list { padding-left: 18px; margin: 0; display: flex; flex-direction: column; gap: 4px; }
</style>
