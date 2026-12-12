<template>
  <MaintenanceTile
    icon="mdi-image-size-select-large"
    title="Smaller copies"
    blurb="Keep the largest copy of a picture the library holds twice."
    destructive
    :open="busyStatus"
  >
    <p class="fc-muted text-body-2 mb-3">
      Finds pictures stored more than once at different sizes, and pairs each
      smaller copy with the largest. A page and its translation are not copies.
      Review the pairs, keep any you want, then merge. The larger copy takes
      each smaller one's place in its posts, series, collections and tags.
    </p>

    <v-btn
      v-if="!busyStatus"
      color="accent" variant="flat" rounded="pill"
      prepend-icon="mdi-magnify-scan"
      :loading="starting"
      @click="onStart"
    >Find smaller copies</v-btn>

    <div v-if="audit?.status === 'running'" class="mt-3">
      <v-progress-linear indeterminate color="accent" />
      <div class="text-body-2 mt-2 d-flex align-center ga-2">
        <span>
          Comparing… {{ audit.scanned_count }} groups checked,
          {{ audit.matched_count }} smaller copies found
        </span>
        <v-btn variant="text" size="small" color="warning" rounded="pill" @click="onCancel">
          Cancel
        </v-btn>
      </div>
    </div>

    <div v-if="audit?.status === 'ready'" class="mt-3">
      <p v-if="audit.matched_count === 0" class="text-body-2">
        No smaller copies found.
      </p>
      <template v-else>
        <p class="text-body-2 mb-2">
          <strong>{{ audit.matched_count }}</strong> smaller copies found.
          <template v-if="counts">
            {{ counts.to_merge }} to merge ({{ humanBytes(counts.bytes) }}),
            {{ counts.kept }} kept.
          </template>
        </p>
        <div class="d-flex flex-wrap ga-2">
          <v-btn
            variant="tonal" rounded="pill" prepend-icon="mdi-compare"
            @click="openReview"
          >Review pairs</v-btn>
          <v-btn
            color="error" variant="flat" rounded="pill" prepend-icon="mdi-merge"
            :disabled="!counts || counts.to_merge === 0"
            @click="onApplyClick"
          >Merge {{ counts?.to_merge ?? '' }}…</v-btn>
        </div>
      </template>
    </div>

    <div v-if="audit?.status === 'applying'" class="mt-3">
      <v-progress-linear indeterminate color="error" />
      <div class="text-body-2 mt-2">
        Merging… {{ result.merged }} merged so far.
      </div>
    </div>

    <v-alert
      v-if="audit?.status === 'applied'"
      type="success" variant="tonal" density="compact" class="mt-3"
    >
      Merged {{ result.merged }} smaller copies, freeing {{ humanBytes(result.freed_bytes) }}.
      <template v-if="result.skipped">
        {{ result.skipped }} skipped: a file had gone missing since the scan.
      </template>
    </v-alert>

    <v-alert
      v-if="audit?.status === 'error'"
      type="error" variant="tonal" density="compact" class="mt-3"
    >Failed: {{ audit.error }}</v-alert>

    <v-dialog v-model="reviewing" max-width="1100" scrollable>
      <v-card>
        <v-card-title class="d-flex align-center ga-2">
          <span>Smaller copies</span>
          <v-spacer />
          <span v-if="counts" class="text-body-2 fc-muted">
            {{ counts.to_merge }} to merge · {{ counts.kept }} kept
          </span>
        </v-card-title>
        <v-card-subtitle class="pb-2">
          The least alike pairs come first. Open either picture full size to
          compare. A kept copy stays in the library.
        </v-card-subtitle>
        <v-divider />
        <v-card-text>
          <div v-if="loadingPairs" class="d-flex justify-center pa-6">
            <v-progress-circular indeterminate color="accent" />
          </div>
          <p v-else-if="pairs.length === 0" class="text-body-2 fc-muted pa-4">
            No pairs on this page.
          </p>
          <div v-else class="fc-pairs">
            <div v-for="pair in pairs" :key="pair.copy.id" class="fc-pair" :class="{ kept: pair.keep }">
              <PairSide :side="pair.copy" label="Smaller copy" />
              <PairSide :side="pair.keeper" label="Takes its place" />
              <div class="fc-pair-foot">
                <span class="text-caption fc-muted" title="Most different 32 px square, 0–255">
                  Difference {{ pair.detail }}
                </span>
                <v-switch
                  :model-value="pair.keep" color="accent" density="compact" hide-details inset
                  label="Keep this copy"
                  @update:model-value="(v) => setKeep(pair, v)"
                />
              </div>
            </div>
          </div>
        </v-card-text>
        <v-divider />
        <v-card-actions class="flex-wrap ga-2">
          <v-btn variant="text" rounded="pill" @click="keepAll(true)">Keep all</v-btn>
          <v-btn variant="text" rounded="pill" @click="keepAll(false)">Keep none</v-btn>
          <v-spacer />
          <v-pagination
            v-if="pageCount > 1"
            v-model="page" :length="pageCount" density="compact" total-visible="7"
          />
          <v-btn variant="flat" color="accent" rounded="pill" @click="reviewing = false">Done</v-btn>
        </v-card-actions>
      </v-card>
    </v-dialog>

    <DestructiveConfirmModal
      v-if="audit"
      v-model="showModal"
      action="delete"
      kind="audit"
      :run-id="audit.id"
      tier="C"
      :projected-counts="projectedCounts"
      description="Deletes each smaller copy not marked keep, after its larger copy takes its place in posts, series, collections and tags."
      @confirm="onConfirmedApply"
    />
  </MaintenanceTile>
</template>

<script setup>
import { computed, defineComponent, h, onMounted, onUnmounted, ref, watch } from 'vue'

import DestructiveConfirmModal from '../modal/DestructiveConfirmModal.vue'
import MaintenanceTile from '../common/MaintenanceTile.vue'
import { useCleanupStore } from '../../stores/cleanup.js'
import { humanBytes } from '../../utils/bytes.js'
import { toast } from '../../utils/toast.js'

const RULE = 'smaller_copies'
const PAGE_SIZE = 24
const POLL_MS = 5000

const store = useCleanupStore()
const audit = ref(null)
const counts = ref(null)
const starting = ref(false)
const showModal = ref(false)
const projectedCounts = ref({})
const reviewing = ref(false)
const pairs = ref([])
const page = ref(1)
const loadingPairs = ref(false)
let pollTimer = null

const busyStatus = computed(() => ['running', 'applying'].includes(audit.value?.status))
const result = computed(() => audit.value?.params?.result || { merged: 0, skipped: 0, freed_bytes: 0 })
const pageCount = computed(() => {
  const total = (counts.value?.to_merge || 0) + (counts.value?.kept || 0)
  return Math.max(1, Math.ceil(total / PAGE_SIZE))
})

// One side of a pair: its thumbnail, opening the full picture in a new tab.
const PairSide = defineComponent({
  props: { side: { type: Object, required: true }, label: { type: String, required: true } },
  setup (props) {
    return () => h('a', {
      class: 'fc-pair-side', href: props.side.image_url, target: '_blank', rel: 'noopener',
    }, [
      h('img', { src: props.side.thumbnail_url, alt: props.label, loading: 'lazy' }),
      h('div', { class: 'text-caption' }, `${props.label} · ${props.side.width}×${props.side.height} · ${humanBytes(props.side.size_bytes)}`),
    ])
  },
})

onMounted(async () => {
  // Reconnect to the latest run, so a scan or merge started before leaving
  // the page keeps showing its progress and result here.
  try {
    const latest = await store.latestAuditForRule(RULE)
    if (latest) await show(latest)
  } catch { /* the card still starts a fresh scan */ }
})

onUnmounted(stopPoll)

watch(page, loadPairs)

async function show (run) {
  audit.value = run
  if (run.status === 'ready' && run.matched_count > 0) await loadCounts()
  if (['running', 'applying'].includes(run.status)) schedulePoll()
}

async function loadCounts () {
  const body = await store.auditPairs(audit.value.id, 0, 1)
  counts.value = body.counts
}

function schedulePoll () {
  stopPoll()
  pollTimer = setTimeout(async () => {
    let fresh = null
    try {
      fresh = await store.getAudit(audit.value.id)
      audit.value = fresh
      if (fresh.status === 'ready' && fresh.matched_count > 0) await loadCounts()
    } catch (e) {
      toast({ text: `Couldn't read the run: ${e.message}`, type: 'error' })
    } finally {
      // Re-armed whatever this tick did, until the run stops working.
      if (!fresh || ['running', 'applying'].includes(fresh.status)) schedulePoll()
    }
  }, POLL_MS)
}

function stopPoll () {
  if (pollTimer) { clearTimeout(pollTimer); pollTimer = null }
}

async function onStart () {
  starting.value = true
  try {
    const res = await store.startAudit(RULE, {})
    counts.value = null
    await show(await store.getAudit(res.audit_id))
  } catch (e) {
    toast({ text: `Couldn't start the scan: ${e.message}`, type: 'error' })
  } finally {
    starting.value = false
  }
}

async function onCancel () {
  try {
    await store.cancelAudit(audit.value.id)
    stopPoll()
    audit.value = await store.getAudit(audit.value.id)
  } catch (e) {
    toast({ text: `Cancel failed: ${e.message}`, type: 'error' })
  }
}

async function openReview () {
  reviewing.value = true
  page.value = 1
  await loadPairs()
}

async function loadPairs () {
  loadingPairs.value = true
  try {
    const body = await store.auditPairs(audit.value.id, (page.value - 1) * PAGE_SIZE, PAGE_SIZE)
    pairs.value = body.pairs
    counts.value = body.counts
  } catch (e) {
    toast({ text: `Couldn't load the pairs: ${e.message}`, type: 'error' })
  } finally {
    loadingPairs.value = false
  }
}

async function setKeep (pair, keep) {
  const was = pair.keep
  pair.keep = keep
  try {
    const res = await store.keepAuditPairs(audit.value.id, keep, [pair.copy.id])
    counts.value = res.counts
  } catch (e) {
    pair.keep = was
    toast({ text: `Couldn't save: ${e.message}`, type: 'error' })
  }
}

async function keepAll (keep) {
  try {
    const res = await store.keepAuditPairs(audit.value.id, keep)
    counts.value = res.counts
    pairs.value.forEach((p) => { p.keep = keep })
  } catch (e) {
    toast({ text: `Couldn't save: ${e.message}`, type: 'error' })
  }
}

function onApplyClick () {
  projectedCounts.value = {
    'Smaller copies to delete': counts.value.to_merge,
    'Space freed': humanBytes(counts.value.bytes),
    'Kept': counts.value.kept,
  }
  showModal.value = true
}

async function onConfirmedApply (token) {
  try {
    await store.applyAudit(audit.value.id, token)
    await show(await store.getAudit(audit.value.id))
  } catch (e) {
    toast({ text: `Merge failed: ${e.message}`, type: 'error' })
  }
}
</script>

<style scoped>
.fc-pairs {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(min(420px, 100%), 1fr));
  gap: 16px;
}
.fc-pair {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 8px;
  padding: 8px;
  border: 1px solid rgba(var(--v-border-color), var(--v-border-opacity));
  border-radius: 8px;
}
.fc-pair.kept {
  opacity: 0.6;
}
.fc-pair-foot {
  grid-column: 1 / -1;
  display: flex;
  align-items: center;
  justify-content: space-between;
}
.fc-pair :deep(.fc-pair-side) {
  color: inherit;
  text-decoration: none;
  border-radius: 4px;
}
.fc-pair :deep(.fc-pair-side:focus-visible) {
  outline: 2px solid rgb(var(--v-theme-accent));
  outline-offset: 2px;
}
.fc-pair :deep(.fc-pair-side img) {
  width: 100%;
  height: 220px;
  object-fit: contain;
  background: rgba(var(--v-theme-on-surface), 0.04);
  border-radius: 4px;
}
</style>
