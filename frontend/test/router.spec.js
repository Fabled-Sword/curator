import { describe, it, expect } from 'vitest'
import router, { FRONT_DOOR, VIEWER_HOME, frontDoorFor, scrollBehavior } from '../src/router.js'
import { MOVED_SETTINGS_TABS, SETTINGS_TABS } from '../src/settingsTabs.js'

describe('router', () => {
  it('FRONT_DOOR is the gallery', () => {
    // Asserted on the constant so moving the door is a deliberate edit to a
    // failing test, not a quiet change.
    expect(FRONT_DOOR).toBe('/gallery')
  })

  it('/latest bookmarks land on the gallery', async () => {
    await router.push('/latest')
    expect(router.currentRoute.value.name).toBe('gallery')
  })

  it('showcase is demoted, not removed — still reachable and still in the nav', () => {
    const r = router.resolve('/showcase')
    expect(r.name).toBe('showcase')
    expect(r.meta.title).toBe('Showcase')
  })

  it('/ redirects to FRONT_DOOR', async () => {
    // resolve() does not follow redirects (they apply on navigation), so
    // actually navigate and assert the resulting route.
    await router.push('/')
    expect(router.currentRoute.value.path).toBe(FRONT_DOOR)
  })

  it('a viewer\'s front door is Home, which the nav leaves out for curators', () => {
    const r = router.resolve(VIEWER_HOME)
    expect(r.name).toBe('home')
    expect(r.meta.hideFor).toBe('curate')
    expect(frontDoorFor({ capabilities: ['view', 'curate'] })).toBe(FRONT_DOOR)
    expect(frontDoorFor({ capabilities: ['view'] })).toBe(VIEWER_HOME)
  })

  it('a share link opens its own page, for anyone', () => {
    const r = router.resolve('/s/some-token')
    expect(r.name).toBe('shared')
    expect(r.params.token).toBe('some-token')
    expect(r.meta.open).toBe(true)
  })

  it('gallery is reachable at /gallery', () => {
    expect(router.resolve('/gallery').name).toBe('gallery')
  })

  it('showcase, artist resolve to named routes', () => {
    expect(router.resolve('/showcase').name).toBe('showcase')
    expect(router.resolve('/artist/some-slug').name).toBe('artist')
    expect(router.resolve('/artist/some-slug').params.slug).toBe('some-slug')
  })

  it('browse hub is reachable and old axis paths redirect into its tabs', async () => {
    expect(router.resolve('/browse').name).toBe('browse')

    await router.push('/tags')
    expect(router.currentRoute.value.name).toBe('browse')
    expect(router.currentRoute.value.query.tab).toBe('tags')

    await router.push('/artists')
    expect(router.currentRoute.value.query.tab).toBe('artists')

    // A post link opens the gallery filtered to that post.
    await router.push({ path: '/posts', query: { post_id: '7' } })
    expect(router.currentRoute.value.name).toBe('gallery')
    expect(router.currentRoute.value.query.post_id).toBe('7')
  })

  it('posts: the list is a nav entry, a post reads at /posts/N, and editing needs curate', async () => {
    await router.push('/posts')
    expect(router.currentRoute.value.name).toBe('posts')
    expect(router.currentRoute.value.meta.title).toBe('Posts')
    expect(router.resolve('/posts/12').name).toBe('post')
    const edit = router.resolve('/posts/12/edit')
    expect(edit.name).toBe('post-edit')
    expect(edit.meta.needs).toBe('curate')
    // A viewer sent to the editor reads the post instead.
    expect(edit.meta.otherwise(edit)).toEqual({ name: 'post', params: { id: '12' } })
  })

  it('/system redirects into Settings → Status', async () => {
    // It shipped as a standalone page for one build; the health dot and any
    // bookmark from it must still land on the surface, which is now a tab.
    await router.push('/system')
    expect(router.currentRoute.value.name).toBe('settings')
    expect(router.currentRoute.value.query.tab).toBe('status')
  })

  it('a link to a tab Settings used to have lands on the tab that holds it now', async () => {
    for (const [old, now] of Object.entries(MOVED_SETTINGS_TABS)) {
      await router.push('/')
      await router.push({ path: '/settings', query: { tab: old, keep: '1' } })
      expect(router.currentRoute.value.query.tab, old).toBe(now)
      expect(router.currentRoute.value.query.keep).toBe('1')
    }
  })

  it('every moved tab points at a tab that exists, and no current tab is moved', () => {
    const current = SETTINGS_TABS.map((t) => t.value)
    for (const now of Object.values(MOVED_SETTINGS_TABS)) expect(current).toContain(now)
    for (const old of Object.keys(MOVED_SETTINGS_TABS)) expect(current).not.toContain(old)
  })

  it('series-read is an immersive route', () => {
    const r = router.resolve('/series/5/read')
    expect(r.name).toBe('series-read')
    expect(r.meta.immersive).toBe(true)
  })

  describe('scrollBehavior', () => {
    const at = (path) => ({ path, hash: '', matched: [{}] })

    it('opens a new view at its top, not at the last view\'s offset', () => {
      expect(scrollBehavior(at('/settings'), at('/latest'), null)).toEqual({ top: 0 })
    })

    it('back and forward return to where the entry was left', () => {
      const saved = { left: 0, top: 1234 }
      expect(scrollBehavior(at('/latest'), at('/settings'), saved)).toBe(saved)
    })

    it('a new query on the same view keeps its place', () => {
      expect(scrollBehavior(at('/gallery'), at('/gallery'), null)).toBe(false)
    })

    it('the first navigation of a page load opens at the top', () => {
      const initial = { path: '/', hash: '', matched: [] }
      expect(scrollBehavior(at('/latest'), initial, null)).toEqual({ top: 0 })
    })
  })
})
