<template>
  <!-- Marks an artist the owner set as their own work (the profile's
       "Your own work" switch). Shown wherever the artist's name is. -->
  <span class="fc-own-work" title="Own work">
    <v-icon size="12">mdi-palette-outline</v-icon>
    Own work
  </span>
</template>

<style scoped>
.fc-own-work {
  flex: 0 0 auto;
  display: inline-flex; align-items: center; gap: 3px;
  padding: 1px 7px;
  font-size: 11px; font-weight: 600; letter-spacing: 0.02em;
  white-space: nowrap;
  color: rgb(var(--v-theme-accent));
  border: 1px solid rgba(var(--v-theme-accent), 0.5);
  border-radius: 999px;
}
</style>
