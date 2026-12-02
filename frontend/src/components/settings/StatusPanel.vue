<template>
  <!-- Settings → Status: is everything running, and what is it doing. The
       library's totals, then every moving part and whether it is checking in,
       then the queues, the GPU agent and recent failures. -->
  <div>
    <SettingsSection title="Library" hint="What the library holds.">
      <SystemStatsCards :stats="system.stats" />
    </SettingsSection>
    <SettingsSection title="Running parts" hint="Whether each part is checking in, and how many workers it may use.">
      <SystemHealthTab />
    </SettingsSection>
    <SettingsSection title="Activity" hint="Queues, the GPU agent, failures and every recent task.">
      <SystemActivityTab @open-models="$emit('open-models')" />
    </SettingsSection>
  </div>
</template>

<script setup>
import { useSystemStore } from '../../stores/system.js'
import SettingsSection from './SettingsSection.vue'
import SystemActivityTab from './SystemActivityTab.vue'
import SystemHealthTab from './SystemHealthTab.vue'
import SystemStatsCards from './SystemStatsCards.vue'

defineEmits(['open-models'])

const system = useSystemStore()
</script>
