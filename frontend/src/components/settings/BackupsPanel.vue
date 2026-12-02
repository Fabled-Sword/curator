<template>
  <!-- Settings → Backups: where backups are sent off this server, and the
       database and picture backups themselves, with restore. -->
  <div>
    <SettingsSection title="Destination" hint="Where backups go when they leave this server.">
      <BackupDestinationCard />
    </SettingsSection>
    <SettingsSection title="Backups" hint="Database and picture backups, and restore.">
      <BackupCard />
    </SettingsSection>
  </div>
</template>

<script setup>
import BackupCard from './BackupCard.vue'
import BackupDestinationCard from './BackupDestinationCard.vue'
import SettingsSection from './SettingsSection.vue'
</script>
