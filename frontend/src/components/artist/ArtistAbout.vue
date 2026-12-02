<template>
  <!-- The profile's bio and links, above the artist's gallery, for everyone
       who can see the artist. Editors write them in the Management tab. -->
  <section class="fc-artist-about" aria-label="About">
    <!-- bio_html is rendered on the server from plain text: it is escaped
         first and carries only <p>, <br>, <strong>, <em> and http(s) links. -->
    <div v-if="profile.bio_html" class="fc-artist-about__bio" v-html="profile.bio_html" />
    <div v-if="profile.links.length" class="fc-artist-about__links">
      <v-btn
        v-for="link in profile.links" :key="link.url" :href="link.url" target="_blank"
        rel="noopener noreferrer" size="small" variant="tonal" prepend-icon="mdi-open-in-new"
      >{{ link.label || hostOf(link.url) }}</v-btn>
    </div>
  </section>
</template>

<script setup>
defineProps({ profile: { type: Object, required: true } })

function hostOf (url) {
  try {
    return new URL(url).host.replace(/^www\./, '')
  } catch {
    return url
  }
}
</script>

<style scoped>
.fc-artist-about { margin: 0 0 16px; max-width: 820px; }
.fc-artist-about__bio { line-height: 1.6; overflow-wrap: anywhere; }
.fc-artist-about__bio :deep(p) { margin: 0 0 10px; }
.fc-artist-about__bio :deep(a) { color: rgb(var(--v-theme-accent)); }
.fc-artist-about__links { display: flex; flex-wrap: wrap; gap: 6px; }
</style>
