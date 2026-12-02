<template>
  <!-- One titled group of tiles on a Settings page: an accent heading, one
       short line saying what the group is for, then its tiles. `grid` lays
       compact tiles side by side; without it they stack full width, for tiles
       whose open state needs the room. `danger` fences the group off in red,
       for whole-instance resets that must not read as routine upkeep. -->
  <section class="fc-section" :class="{ 'fc-section--danger': danger }">
    <h3 class="fc-section__title">{{ title }}</h3>
    <p v-if="hint" class="fc-section__hint">{{ hint }}</p>
    <div :class="grid ? 'fc-tile-grid' : 'fc-tile-stack'">
      <slot />
    </div>
  </section>
</template>

<script setup>
defineProps({
  title: { type: String, required: true },
  hint: { type: String, default: '' },
  grid: { type: Boolean, default: false },
  danger: { type: Boolean, default: false },
})
</script>

<style scoped>
.fc-section { margin-bottom: 28px; }
.fc-section__title {
  font-size: 0.78rem;
  font-weight: 700;
  letter-spacing: 0.06em;
  text-transform: uppercase;
  color: rgb(var(--v-theme-accent));
  margin-bottom: 2px;
}
.fc-section__hint {
  font-size: 0.8rem;
  color: rgb(var(--v-theme-on-surface-variant));
  margin-bottom: 12px;
}
.fc-tile-grid {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(300px, 1fr));
  gap: 14px;
  align-items: start;
}
.fc-tile-stack {
  display: flex;
  flex-direction: column;
  gap: 12px;
}
.fc-section--danger {
  border-top: 1px solid rgba(var(--v-theme-error), 0.45);
  padding-top: 18px;
  margin-top: 36px;
}
.fc-section--danger .fc-section__title { color: rgb(var(--v-theme-error)); }
</style>
