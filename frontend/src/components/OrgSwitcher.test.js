import { flushPromises, mount } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import OrgSwitcher from './OrgSwitcher.vue'
import { useAuth } from '../stores/auth'

const http = vi.hoisted(() => ({ get: vi.fn() }))
vi.mock('../api/http', () => ({ default: http, errorMessage: (e) => e.message }))

const MINE = [
  { id: 1, name: 'Acme Inc', slug: 'acme', role: 'org_owner', current: true },
  { id: 2, name: 'Beta Labs', slug: 'beta', role: 'org_member', current: false },
]

function setup(org = { id: 1, name: 'Acme Inc' }) {
  const pinia = createPinia()
  setActivePinia(pinia)
  const auth = useAuth()
  auth.user = { id: 7, permissions: [], org }
  auth.switchOrg = vi.fn().mockResolvedValue()
  const w = mount(OrgSwitcher, {
    attachTo: document.body,
    global: { plugins: [pinia], stubs: { 'router-link': { template: '<a class="item"><slot /></a>' } } },
  })
  return { w, auth }
}

describe('OrgSwitcher', () => {
  beforeEach(() => {
    http.get.mockReset()
    http.get.mockResolvedValue({ data: MINE })
    document.body.innerHTML = ''
  })

  it('shows the active organization, or says there is none', () => {
    expect(setup().w.find('.trigger').text()).toContain('Acme Inc')
    expect(setup(null).w.find('.trigger').text()).toContain('No organization')
  })

  it('loads the list when opened and marks the current one', async () => {
    const { w } = setup()
    await w.find('.trigger').trigger('click')
    await flushPromises()
    expect(w.find('.trigger').attributes('aria-expanded')).toBe('true')
    const items = w.findAll('[role=menuitem]')
    expect(items.map((i) => i.text())).toEqual(expect.arrayContaining([expect.stringContaining('Acme Inc'), expect.stringContaining('Beta Labs')]))
    expect(items[0].find('.bi-check2').exists()).toBe(true)
    expect(items[1].find('.bi-check2').exists()).toBe(false)
  })

  it('switches, closes and tells the parent', async () => {
    const { w, auth } = setup()
    await w.find('.trigger').trigger('click')
    await flushPromises()
    await w.findAll('[role=menuitem]')[1].trigger('click')
    await flushPromises()
    expect(auth.switchOrg).toHaveBeenCalledWith(2)
    expect(w.emitted('switched')[0][0].id).toBe(2)
    expect(w.find('.menu').exists()).toBe(false)
  })

  it('choosing the current organization does nothing', async () => {
    const { w, auth } = setup()
    await w.find('.trigger').trigger('click')
    await flushPromises()
    await w.findAll('[role=menuitem]')[0].trigger('click')
    expect(auth.switchOrg).not.toHaveBeenCalled()
    expect(w.emitted('switched')).toBeUndefined()
  })

  it('stays open and shows the error if switching fails', async () => {
    const { w, auth } = setup()
    auth.switchOrg.mockRejectedValue(new Error('You are not a member of this organization'))
    await w.find('.trigger').trigger('click')
    await flushPromises()
    await w.findAll('[role=menuitem]')[1].trigger('click')
    await flushPromises()
    expect(w.find('.menu').text()).toContain('You are not a member')
    expect(w.emitted('switched')).toBeUndefined()
  })

  it('closes on Escape and on a click outside', async () => {
    const { w } = setup()
    await w.find('.trigger').trigger('click')
    await flushPromises()
    await w.find('.switcher').trigger('keydown.esc')
    expect(w.find('.menu').exists()).toBe(false)
    await w.find('.trigger').trigger('click')
    await flushPromises()
    document.body.dispatchEvent(new MouseEvent('mousedown', { bubbles: true }))
    await flushPromises()
    expect(w.find('.menu').exists()).toBe(false)
  })

  it('offers a way to create or join when you have no organizations', async () => {
    http.get.mockResolvedValue({ data: [] })
    const { w } = setup(null)
    await w.find('.trigger').trigger('click')
    await flushPromises()
    expect(w.find('.menu').text()).toContain('You are not in an organization yet')
    expect(w.find('.menu').text()).toContain('Manage organizations')
  })
})
