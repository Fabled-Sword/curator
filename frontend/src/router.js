import { createRouter, createWebHistory, createMemoryHistory } from 'vue-router'
import SettingsView from './views/SettingsView.vue'
import GalleryView from './views/GalleryView.vue'
import ShowcaseView from './views/ShowcaseView.vue'
import ExploreView from './views/ExploreView.vue'
import BrowseView from './views/BrowseView.vue'
import ArtistView from './views/ArtistView.vue'
import CharacterView from './views/CharacterView.vue'
import SeriesView from './views/SeriesView.vue'
import SeriesManageView from './views/SeriesManageView.vue'
import SeriesReaderView from './views/SeriesReaderView.vue'
import SignInView from './views/SignInView.vue'
import SetupView from './views/SetupView.vue'
import JoinView from './views/JoinView.vue'
import WelcomeView from './views/WelcomeView.vue'
import PostsView from './views/PostsView.vue'
import PostView from './views/PostView.vue'
import PostEditorView from './views/PostEditorView.vue'
import HomeView from './views/HomeView.vue'
import SharedView from './views/SharedView.vue'
import { movedSettingsTab } from './settingsTabs.js'

// The application's front door. `/` redirects here. The gallery, newest first,
// answers both "what arrived?" and "show me my library".
export const FRONT_DOOR = '/gallery'

// Where an account that doesn't curate lands instead (authGuard.js sends `/`
// there): the posts released to it and what newly opened to it.
export const VIEWER_HOME = '/home'

// The front door for this account: the gallery for editors and admins, Home
// for everyone else.
export function frontDoorFor (account) {
  return (account?.capabilities || []).includes('curate') ? FRONT_DOOR : VIEWER_HOME
}

const routes = [
  // Root is a redirect only — no meta.title so it stays out of the nav.
  { path: '/', redirect: FRONT_DOOR },

  // A bookmark to /latest lands on the gallery.
  { path: '/latest', redirect: FRONT_DOOR },

  // A viewer's home. `hideFor`: the nav leaves it out for accounts
  // with that capability, whose front door is the gallery.
  { path: '/home', name: 'home', component: HomeView, meta: { title: 'Home', navOrder: 5, hideFor: 'curate' } },

  // Image backbone
  { path: '/showcase', name: 'showcase', component: ShowcaseView, meta: { title: 'Showcase', navOrder: 10 } },
  { path: '/gallery',  name: 'gallery',  component: GalleryView,  meta: { title: 'Gallery', navOrder: 20, stickyChrome: true } },
  // Explore: a 3-pane tagging workspace — walk an image's visual neighbours
  // (left) while tagging the focused image (center viewer + modal-parity tag
  // rail). Optional anchor param — the bare /explore nav entry SEEDS a random
  // image so the tab kick-starts a rabbit hole. navOrder pins it after Gallery.
  { path: '/explore/:imageId?', name: 'explore', component: ExploreView, meta: { title: 'Explore', navOrder: 25 } },
  // Browse hub (operator-asked 2026-06-09): Posts / Artists / Tags as tabs —
  // the three "browse the library by an axis" surfaces. One nav entry; the old
  // standalone paths redirect into the matching tab (below).
  { path: '/browse', name: 'browse', component: BrowseView, meta: { title: 'Browse', navOrder: 30, stickyChrome: true } },
  // Posts an editor writes and releases (api/release_posts.py): editors see
  // and write every post, anyone else reads the ones released to them. An
  // older link, /posts?post_id=N, names a post imported from a platform and
  // still opens the gallery filtered to it.
  { path: '/posts', name: 'posts', component: PostsView, meta: { title: 'Posts', navOrder: 35 },
    beforeEnter: (to) => (to.query.post_id
      ? { name: 'gallery', query: { post_id: to.query.post_id } } : true) },
  { path: '/posts/:id(\\d+)', name: 'post', component: PostView },
  { path: '/posts/:id(\\d+)/edit', name: 'post-edit', component: PostEditorView,
    meta: { needs: 'curate', otherwise: (to) => ({ name: 'post', params: to.params }) } },
  // Artist detail — no meta.title (reached by clicking an artist, not nav).
  { path: '/artist/:slug', name: 'artist', component: ArtistView },
  // A character's page — reached from a character tag, not the nav.
  { path: '/character/:id(\\d+)', name: 'character', component: CharacterView },
  // Series browse — a nav entry (meta.title).
  { path: '/series', name: 'series', component: SeriesView, meta: { title: 'Series', navOrder: 40, stickyChrome: true } },
  // Series management — no meta.title (reached from a series card/tag).
  { path: '/series/:tagId', name: 'series-manage', component: SeriesManageView,
    meta: { needs: 'curate', otherwise: (to) => ({ name: 'series-read', params: to.params }) } },
  // Series reader — immersive (no top nav, no meta.title).
  { path: '/series/:tagId/read', name: 'series-read', component: SeriesReaderView, meta: { immersive: true } },

  // Settings — config, pinned to the right of the nav (TopNav special-cases it).
  // Sign-in, the first account and invite links. `public`: reachable without an
  // account (authGuard.js); `immersive`: no top bar. No meta.title, which would
  // put them in the nav; each view sets its own tab title.
  { path: '/signin', name: 'signin', component: SignInView, meta: { public: true, immersive: true } },
  { path: '/setup', name: 'setup', component: SetupView, meta: { public: true, immersive: true } },
  // A share link: one collection or post, read-only, for anyone
  // holding the link. `open`: shown whether or not someone is signed in.
  { path: '/s/:token', name: 'shared', component: SharedView, meta: { open: true, immersive: true } },
  // An invite link: makes the account an admin invited someone to make.
  { path: '/join', name: 'join', component: JoinView, meta: { public: true, immersive: true } },
  // The guided setup after the first account. An admin is brought
  // here until it is finished or skipped (authGuard.js).
  { path: '/welcome', name: 'welcome', component: WelcomeView, meta: { needs: 'admin' } },
  // `needs`: the capability the page is for (authGuard.js); the nav leaves
  // out what the account can't open.
  // A link to one of the tabs Settings used to have lands on the tab that holds
  // its contents now (settingsTabs.js).
  { path: '/settings', name: 'settings', component: SettingsView, beforeEnter: movedSettingsTab, meta: { title: 'Settings', stickyChrome: true, needs: 'admin' } },
  // System health lives in Settings → Status. /system was once a page of its
  // own; it redirects so old links and bookmarks still land there.
  { path: '/system', name: 'system', redirect: () => ({ name: 'settings', query: { tab: 'status' } }) },

  // The old standalone paths redirect into the Browse hub, keeping any query.
  { path: '/artists', name: 'artists', redirect: (to) => ({ name: 'browse', query: { ...to.query, tab: 'artists' } }) },
  { path: '/tags',    name: 'tags',    redirect: (to) => ({ name: 'browse', query: { ...to.query, tab: 'tags' } }) }
]

// Browser uses HTML5 history; non-browser (Vitest/SSR) falls back to memory
// history so the module is importable without `window`.
const history =
  typeof window !== 'undefined' ? createWebHistory() : createMemoryHistory()

// Where the window lands after a navigation. Without this the router keeps the
// window's scroll offset, so a view entered from halfway down another one opened
// halfway down itself, its heading and tab strip under the nav (Settings entered from a
// scrolled feed, say).
//   - back/forward returns to where that entry was left;
//   - the SAME view with a new query (a gallery filter, a Browse or
//     Subscriptions tab) keeps its place — that is not a new page;
//   - a new view opens at its top.
export function scrollBehavior(to, from, savedPosition) {
  if (savedPosition) return savedPosition
  if (from.matched.length && to.path === from.path) return false
  if (to.hash) return { el: to.hash }
  return { top: 0 }
}

const router = createRouter({
  history,
  routes,
  scrollBehavior
})

const DEFAULT_TITLE = 'Fabled Curator'

// Keep the tab title in sync with the route on EVERY navigation. List routes set
// it from meta.title; detail routes (artist, series) have no meta.title, so they
// reset to the default here and then overwrite it with their own dynamic title
// (e.g. ArtistView sets "<artist> — Fabled Curator"). Without this reset the
// previous view's dynamic title stuck around — an artist name showing on the
// Showcase tab,
router.afterEach((to) => {
  if (typeof document === 'undefined') return
  document.title = to.meta?.title
    ? `${to.meta.title} — ${DEFAULT_TITLE}`
    : DEFAULT_TITLE
})

export default router
