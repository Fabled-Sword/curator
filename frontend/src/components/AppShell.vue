<template>
  <slot v-if="route.meta.immersive" />
  <template v-else>
    <TopNav />
    <main class="fc-content">
      <slot />
    </main>
  </template>
</template>

<script setup>
import { useRoute } from 'vue-router'
import TopNav from './TopNav.vue'

const route = useRoute()
</script>

<style scoped>
.fc-content {
  /* The full brand mark as one large, faint backdrop behind every page,
     pinned to the viewport so content scrolls over it. Opaque surfaces
     (cards, the nav) cover it; it shows in the gutters and on bare page
     ground. The series reader is immersive and skips the shell, so reading
     is never drawn over it.

     Faded by laying the page colour over it at 94%, NOT with `opacity` on an
     overlay element: an overlay needs this element to be z-indexed above it,
     which makes all page content one stacking context under the nav and can
     trap an in-page overlay beneath it. A background changes no stacking.
     The mark is gold and parchment, close to the text colours, so it has to
     stay this faint to keep text over it readable. */
  background:
    linear-gradient(rgba(var(--v-theme-background), 0.94), rgba(var(--v-theme-background), 0.94)),
    url('/logo.svg') center / min(88vmin, 1100px) no-repeat;
  background-attachment: fixed;
  min-height: 100vh;
  /* NO padding-top: the TopNav is position:sticky, so it already reserves its
     own space in the v-app flex column — content flows directly below it. The
     old 64px padding-top was a leftover from a FIXED navbar and double-counted
     that space, leaving a large empty band at the top of EVERY view (and pushing
     the full-height calc(100vh - 64px) views down so they overflowed). Removed
     2026-07-13. Scrolled content still slides under the sticky nav as before. */
}
</style>
