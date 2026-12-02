<template>
  <!-- Links to one collection or post that anyone can open, read-only and
       without an account (backend api/share_links.py). Make one with a name
       and how long it works, copy it (it is shown once, when made), change
       how long it works, or turn it off. -->
  <div class="fc-links">
    <div class="fc-links__make">
      <v-text-field
        v-model="label" label="Name (optional)" placeholder="Where it’s going"
        density="compact" variant="outlined" hide-details :maxlength="MAX_LABEL"
        @keydown.enter.prevent="make"
      />
      <v-select
        v-model="lasts" :items="LASTS" label="Works for" density="compact" variant="outlined"
        hide-details class="fc-links__lasts"
      />
      <v-btn color="accent" variant="tonal" prepend-icon="mdi-link-plus" :loading="making" @click="make">
        Make link
      </v-btn>
    </div>

    <v-alert v-if="made" type="success" variant="tonal" density="compact" class="mt-3">
      <div class="fc-links__made">
        <input
          :value="made" readonly class="fc-links__url" aria-label="The new link"
          @focus="$event.target.select()"
        />
        <v-btn size="small" variant="flat" color="accent" prepend-icon="mdi-content-copy" @click="copy(made)">
          Copy
        </v-btn>
      </div>
      <div class="text-caption mt-1">Copy it now: it isn’t shown again.</div>
    </v-alert>

    <v-alert v-if="error" type="warning" variant="tonal" density="compact" class="mt-3">{{ error }}</v-alert>

    <v-progress-linear v-if="loading" indeterminate class="mt-3" />
    <v-list v-else-if="links.length" density="compact" class="py-0 mt-2">
      <v-list-item
        v-for="link in links" :key="link.id" :title="link.label || 'Link'"
        :subtitle="lineFor(link)" :class="{ 'fc-links__expired': link.expired }"
        prepend-icon="mdi-link-variant"
      >
        <template #append>
          <KebabMenu :label="`More for ${link.label || 'this link'}`">
            <v-list-subheader>Works for</v-list-subheader>
            <v-list-item
              v-for="o in LASTS" :key="o.value" :title="o.title"
              @click="extend(link, o.value)"
            />
            <v-divider />
            <v-list-item
              prepend-icon="mdi-link-variant-off" title="Turn it off" base-color="error"
              @click="revoking = link"
            />
          </KebabMenu>
        </template>
      </v-list-item>
    </v-list>
    <p v-else class="fc-links__none">No links. Anyone with a link sees this without an account.</p>

    <v-dialog :model-value="!!revoking" max-width="400" @update:model-value="(v) => { if (!v) revoking = null }">
      <v-card>
        <v-card-title>Turn off “{{ revoking?.label || 'this link' }}”?</v-card-title>
        <v-card-text>Anyone holding it can’t open it any more. A link can’t be turned back on.</v-card-text>
        <v-card-actions>
          <v-spacer />
          <v-btn variant="text" @click="revoking = null">Cancel</v-btn>
          <v-btn color="error" variant="flat" :loading="busyRevoke" @click="revoke(revoking)">Turn off</v-btn>
        </v-card-actions>
      </v-card>
    </v-dialog>
  </div>
</template>

<script setup>
import { ref, watch } from 'vue'

import { useApi } from '../../composables/useApi.js'
import { copyText } from '../../utils/clipboard.js'
import { formatLocalDate } from '../../utils/date.js'
import { toast } from '../../utils/toast.js'
import KebabMenu from '../common/KebabMenu.vue'

// backend models/share_link.py MAX_LINK_LABEL
const MAX_LABEL = 80
const DAY = 24 * 60 * 60 * 1000
// How long a link works, from now. 0: until it is turned off.
const LASTS = [
  { value: 0, title: 'Until turned off' },
  { value: 1, title: '1 day' },
  { value: 7, title: '1 week' },
  { value: 30, title: '30 days' },
  { value: 90, title: '90 days' },
]

const props = defineProps({
  collectionId: { type: Number, default: null },
  postId: { type: Number, default: null },
})

const api = useApi()
const links = ref([])
const loading = ref(false)
const making = ref(false)
const error = ref('')
const label = ref('')
const lasts = ref(30)
// The newest link's address, shown until the item changes.
const made = ref('')
// The link waiting for "Turn off" to be confirmed.
const revoking = ref(null)
const busyRevoke = ref(false)

const item = () => (props.collectionId != null
  ? { collection_id: props.collectionId } : { post_id: props.postId })

const expiry = (days) => (days ? new Date(Date.now() + days * DAY).toISOString() : null)

function lineFor (link) {
  const parts = [`Made ${formatLocalDate(link.created_at)}`]
  if (link.created_by) parts.push(`by ${link.created_by}`)
  if (link.expired) parts.push('expired')
  else parts.push(link.expires_at ? `works until ${formatLocalDate(link.expires_at)}` : 'no end date')
  return parts.join(' · ')
}

async function load () {
  if (props.collectionId == null && props.postId == null) return
  loading.value = true
  error.value = ''
  try {
    links.value = (await api.get('/api/share-links', { params: item() })).links
  } catch (e) {
    error.value = e?.body?.error || e.message
  } finally {
    loading.value = false
  }
}

async function copy (url) {
  try {
    await copyText(url)
    toast({ text: 'Link copied', type: 'success' })
  } catch {
    toast({ text: 'Could not copy; select the link and copy it yourself.', type: 'warning' })
  }
}

async function make () {
  making.value = true
  error.value = ''
  try {
    const body = await api.post('/api/share-links', {
      body: { ...item(), label: label.value, expires_at: expiry(lasts.value) },
    })
    made.value = `${window.location.origin}/s/${body.token}`
    links.value = [body.link, ...links.value]
    label.value = ''
    await copy(made.value)
  } catch (e) {
    error.value = e?.body?.error || e.message
  } finally {
    making.value = false
  }
}

async function extend (link, days) {
  try {
    const body = await api.patch(`/api/share-links/${link.id}`, { body: { expires_at: expiry(days) } })
    links.value = links.value.map((l) => (l.id === link.id ? { ...l, ...body.link } : l))
  } catch (e) {
    toast({ text: `Could not change the link: ${e?.body?.error || e.message}`, type: 'warning' })
  }
}

async function revoke (link) {
  busyRevoke.value = true
  try {
    await api.delete(`/api/share-links/${link.id}`)
    links.value = links.value.filter((l) => l.id !== link.id)
    toast({ text: 'The link is turned off', type: 'success' })
  } catch (e) {
    toast({ text: `Could not turn the link off: ${e?.body?.error || e.message}`, type: 'warning' })
  } finally {
    busyRevoke.value = false
    revoking.value = null
  }
}

watch(() => [props.collectionId, props.postId], () => {
  made.value = ''
  load()
}, { immediate: true })
</script>

<style scoped>
.fc-links__make { display: flex; flex-wrap: wrap; gap: 8px; align-items: center; }
.fc-links__make > :first-child { flex: 1 1 180px; }
.fc-links__lasts { flex: 0 0 160px; }
.fc-links__made { display: flex; gap: 8px; align-items: center; }
.fc-links__url {
  flex: 1;
  min-width: 0;
  padding: 4px 8px;
  border-radius: 4px;
  font-family: monospace;
  font-size: 0.85rem;
  color: inherit;
  background: rgba(var(--v-theme-on-surface), 0.06);
  border: 0;
}
.fc-links__url:focus-visible { outline: 2px solid rgb(var(--v-theme-accent)); }
.fc-links__expired { opacity: 0.6; }
.fc-links__none { margin: 8px 0 0; font-size: 0.85rem; color: rgb(var(--v-theme-on-surface-variant)); }
</style>
