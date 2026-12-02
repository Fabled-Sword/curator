import { describe, expect, it } from 'vitest'

import { decide } from '../src/authGuard.js'
import { FRONT_DOOR, VIEWER_HOME } from '../src/router.js'

const page = (name, fullPath = `/${name}`, meta = {}) => ({ name, fullPath, meta })
const signin = page('signin', '/signin', { public: true })
const setupPage = page('setup', '/setup', { public: true })
const someone = { username: 'mira', role: 'editor', capabilities: ['view', 'curate'] }

describe('authGuard.decide', () => {
  it('lets a signed-in account through, and off the sign-in pages', () => {
    expect(decide(page('gallery'), { account: someone })).toBe(true)
    expect(decide(signin, { account: someone })).toBe(FRONT_DOOR)
    expect(decide(setupPage, { account: someone })).toBe(FRONT_DOOR)
  })

  it('sends a visitor to sign in, remembering where they were going', () => {
    const to = page('artist', '/artist/some-slug?tab=management')
    expect(decide(to, { account: null, setup: { needed: false } }))
      .toEqual({ name: 'signin', query: { next: '/artist/some-slug?tab=management' } })
    expect(decide(signin, { account: null, setup: { needed: false } })).toBe(true)
  })

  it('while no account exists, every page leads to making the first one', () => {
    const state = { account: null, setup: { needed: true, open: true } }
    expect(decide(page('gallery'), state)).toEqual({ name: 'setup' })
    expect(decide(signin, state)).toEqual({ name: 'setup' })
    expect(decide(setupPage, state)).toBe(true)
  })

  it('a visitor with no answer from the server still gets the sign-in page', () => {
    expect(decide(page('gallery'), { account: null, setup: null }).name).toBe('signin')
  })

  it("sends an account away from a page it can't use", () => {
    const settings = page('settings', '/settings', { needs: 'admin' })
    const viewer = { username: 'mira', capabilities: ['view', 'share'] }
    const admin = { username: 'ada', capabilities: ['view', 'admin'] }
    expect(decide(settings, { account: viewer })).toBe(VIEWER_HOME)
    expect(decide(settings, { account: admin })).toBe(true)

    const manage = {
      name: 'series-manage', fullPath: '/series/7', params: { tagId: '7' },
      meta: { needs: 'curate', otherwise: (to) => ({ name: 'series-read', params: to.params }) },
    }
    expect(decide(manage, { account: viewer }))
      .toEqual({ name: 'series-read', params: { tagId: '7' } })
  })

  it('an invite link opens without an account, and a signed-in account passes it by', () => {
    const join = page('join', '/join?invite=abc', { public: true })
    expect(decide(join, { account: null, setup: { needed: false } })).toBe(true)
    expect(decide(join, { account: someone })).toBe(FRONT_DOOR)
  })

  it('brings an admin to the guided setup until it is done, leaving Settings open', () => {
    const admin = { username: 'ada', capabilities: ['view', 'admin'] }
    const pending = { account: admin, setup: { guide_pending: true } }
    expect(decide(page('gallery'), pending)).toEqual({ name: 'welcome' })
    expect(decide(page('welcome', '/welcome', { needs: 'admin' }), pending)).toBe(true)
    expect(decide(page('settings', '/settings', { needs: 'admin' }), pending)).toBe(true)
    expect(decide(page('gallery'), { account: admin, setup: { guide_pending: false } })).toBe(true)
  })

  it('opens `/` on the account\'s own front door: the gallery, or Home for a viewer', () => {
    const viewer = { username: 'mira', capabilities: ['view', 'share'] }
    const fromRoot = { ...page('gallery', FRONT_DOOR), path: FRONT_DOOR, redirectedFrom: { path: '/' } }
    expect(decide(fromRoot, { account: viewer })).toBe(VIEWER_HOME)
    expect(decide(fromRoot, { account: someone })).toBe(true)
    // A viewer may still open the gallery itself, and an editor Home.
    expect(decide({ ...page('gallery', FRONT_DOOR), path: FRONT_DOOR }, { account: viewer })).toBe(true)
    expect(decide({ ...page('home', VIEWER_HOME), path: VIEWER_HOME }, { account: someone })).toBe(true)
    expect(decide(signin, { account: viewer })).toBe(VIEWER_HOME)
  })

  it('opens a share link\'s page to anyone, signed in or not', () => {
    const shared = page('shared', '/s/abc', { open: true, immersive: true })
    expect(decide(shared, { account: null, setup: { needed: false } })).toBe(true)
    expect(decide(shared, { account: null, setup: { needed: true } })).toBe(true)
    expect(decide(shared, { account: someone })).toBe(true)
  })
})
