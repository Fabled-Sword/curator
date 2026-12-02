<template>
  <!-- Choose who to share or release to. An editor picks from the accounts,
       the groups and (where offered) everyone signed in; an account that only
       views types a username, since it can't list the other accounts. Emits
       `pick` with {key, kind: 'account'|'group'|'everyone'|'username', id, name}. -->
  <v-autocomplete
    v-if="curates"
    v-model="model" :items="items" item-title="name" item-value="key"
    :placeholder="placeholder" :aria-label="placeholder" :loading="!directory.loaded"
    density="compact" variant="outlined" hide-details prepend-inner-icon="mdi-account-plus-outline"
    @update:model-value="onPick"
  >
    <template #item="{ props: itemProps, item }">
      <v-list-item v-bind="itemProps" :prepend-icon="item.raw.icon" :subtitle="item.raw.subtitle" />
    </template>
  </v-autocomplete>
  <v-text-field
    v-else v-model="typed" :placeholder="placeholder" :aria-label="placeholder"
    density="compact" variant="outlined" hide-details prepend-inner-icon="mdi-account-plus-outline"
    @keydown.enter.prevent="addTyped"
  >
    <template #append-inner>
      <v-btn size="small" variant="text" :disabled="!typed.trim()" @click="addTyped">Add</v-btn>
    </template>
  </v-text-field>
</template>

<script setup>
import { computed, onMounted, ref } from 'vue'

import { useAuthStore } from '../../stores/auth.js'
import { useDirectoryStore } from '../../stores/directory.js'

const props = defineProps({
  // Offer "everyone signed in" as well as accounts and groups.
  everyone: { type: Boolean, default: false },
  // Keys already chosen; not offered again.
  exclude: { type: Array, default: () => [] },
  placeholder: { type: String, default: 'Add a person or group…' },
})
const emit = defineEmits(['pick'])

const auth = useAuthStore()
const directory = useDirectoryStore()
const curates = computed(() => auth.can('curate'))
const model = ref(null)
const typed = ref('')

onMounted(() => {
  if (curates.value) directory.ensureLoaded().catch(() => {})
})

const items = computed(() => {
  const me = auth.account?.id
  const list = []
  if (props.everyone) {
    list.push({
      key: 'everyone', kind: 'everyone', name: 'Everyone signed in',
      icon: 'mdi-earth', subtitle: 'every account, viewers included',
    })
  }
  for (const g of directory.groups) {
    list.push({ key: `g${g.id}`, kind: 'group', id: g.id, name: g.name, icon: 'mdi-account-group-outline', subtitle: 'group' })
  }
  for (const a of directory.accounts) {
    if (a.id === me) continue
    list.push({ key: `a${a.id}`, kind: 'account', id: a.id, name: a.username, icon: 'mdi-account-outline', subtitle: 'account' })
  }
  return list.filter((i) => !props.exclude.includes(i.key))
})

function onPick (key) {
  const item = items.value.find((i) => i.key === key)
  model.value = null
  if (item) emit('pick', item)
}

function addTyped () {
  const name = typed.value.trim()
  if (!name) return
  typed.value = ''
  emit('pick', { key: `u:${name.toLowerCase()}`, kind: 'username', name })
}
</script>
