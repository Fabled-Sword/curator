<template>
  <!-- The database dumps in the off-site bucket, newest first, each with one
       action: restore it, or test it. -->
  <v-dialog :model-value="modelValue" max-width="560" @update:model-value="$emit('update:modelValue', $event)">
    <v-card>
      <v-card-title>Dumps in {{ bucket }}</v-card-title>
      <v-card-text>
        <v-alert
          v-if="error" type="warning" variant="tonal" density="compact" class="mb-3"
        >{{ error }}</v-alert>
        <template v-else>
          <v-table density="compact">
            <thead>
              <tr><th>Taken</th><th class="text-right">Size</th><th /></tr>
            </thead>
            <tbody>
              <tr v-for="d in dumps" :key="d.key">
                <td :title="d.key">
                  {{ formatDumpTime(d.ts) }}
                  <v-icon
                    v-if="d.counted" size="x-small" class="ml-1" color="success"
                    title="Its row counts were recorded, so a test checks every table exactly"
                  >mdi-check-decagram-outline</v-icon>
                </td>
                <td class="text-right fc-tabular">{{ humanBytes(d.size_bytes) }}</td>
                <td class="text-right">
                  <v-btn
                    size="small" variant="text" :color="action === 'restore' ? 'warning' : 'accent'"
                    @click="$emit('pick', d)"
                  >{{ action === 'restore' ? 'Restore…' : 'Test' }}</v-btn>
                </td>
              </tr>
              <tr v-if="!dumps.length">
                <td colspan="3" class="text-center fc-muted py-4">
                  The bucket holds no database dumps yet.
                </td>
              </tr>
            </tbody>
          </v-table>
          <p v-if="action === 'test' && dumps.some((d) => d.counted)" class="fc-muted text-caption mt-2">
            <v-icon size="x-small" color="success">mdi-check-decagram-outline</v-icon>
            marks a dump whose row counts were recorded as it was taken. A dump
            without them is compared with the live database instead.
          </p>
        </template>
      </v-card-text>
      <v-card-actions>
        <v-spacer />
        <v-btn variant="text" @click="$emit('update:modelValue', false)">Close</v-btn>
      </v-card-actions>
    </v-card>
  </v-dialog>
</template>

<script setup>
import { humanBytes } from '../../utils/bytes.js'
import { formatDumpTime } from '../../utils/date.js'

defineProps({
  modelValue: { type: Boolean, default: false },
  bucket: { type: String, default: '' },
  dumps: { type: Array, default: () => [] },
  error: { type: String, default: '' },
  // 'restore' or 'test': what choosing a dump does.
  action: { type: String, default: 'restore' },
})
defineEmits(['update:modelValue', 'pick'])
</script>

<style scoped>
.fc-tabular { font-variant-numeric: tabular-nums; }
</style>
