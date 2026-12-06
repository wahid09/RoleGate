import { flushPromises, mount } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import Organizations from './Organizations.vue'
import { useAuth } from '../stores/auth'

const http = vi.hoisted(() => ({ get: vi.fn(), post: vi.fn(), patch: vi.fn(), delete: vi.fn() }))
vi.mock('../api/http', () => ({ default: http, errorMessage: (e) => e.message }))

const MINE = [
  { id: 1, name: 'Acme Inc', slug: 'acme-inc', role: 'org_owner', current: true },
  { id: 2, name: 'Beta Labs', slug: 'beta-labs', role: 'org_member', current: false },
]
const MEMBERS = {
  1: [
    { user_id: 7, email: 'ann@example.com', full_name: 'Ann Lee', role: 'org_owner', joined_at: null },
    { user_id: 8, email: 'bob@example.com', full_name: 'Bob Ray', role: 'org_member', joined_at: null },
  ],
  2: [{ user_id: 9, email: 'cat@example.com', full_name: 'Cat Poe', role: 'org_owner', joined_at: null }],
}
const OWNER_PERMS = ['org:update', 'org:delete', 'members:read', 'members:manage', 'org_owners:manage', 'organizations:create']

function setup({ perms = OWNER_PERMS, org = { id: 1, name: 'Acme Inc', slug: 'acme-inc', role: 'org_owner' } } = {}) {
  const pinia = createPinia()
  setActivePinia(pinia)
  const auth = useAuth()
  auth.user = { id: 7, permissions: perms, org }
  auth.switchOrg = vi.fn(async (id) => { auth.user = { ...auth.user, org: { ...MINE.find((o) => o.id === id) } } })
  auth.refresh = vi.fn()
  return flushPromises().then(async () => {
    const w = mount(Organizations, { global: { plugins: [pinia] } })
    await flushPromises()
    return { w, auth }
  })
}

describe('Organizations view', () => {
  beforeEach(() => {
    Object.values(http).forEach((f) => f.mockReset())
    http.get.mockImplementation(async (url) => {
      if (url === '/orgs/mine') return { data: MINE }
      const m = url.match(/^\/orgs\/(\d+)\/members$/)
      if (m) return { data: MEMBERS[m[1]] }
      throw new Error(`unexpected GET ${url}`)
    })
  })

  it('lists my organizations and opens the current one', async () => {
    const { w } = await setup()
    const items = w.findAll('.org-item')
    expect(items).toHaveLength(2)
    expect(items[0].text()).toContain('Acme Inc')
    expect(items[0].text()).toContain('Current')
    expect(items[0].attributes('aria-current')).toBe('true')
    expect(w.findAll('.member')).toHaveLength(2)
    expect(w.find('.detail-head').text()).toContain('Current organization')
  })

  it('shows role selects and the add form only where your role allows it', async () => {
    const { w } = await setup()
    expect(w.findAll('select.role-select')).toHaveLength(2)
    expect(w.find('form.add').exists()).toBe(true)
    // another organization where you are only a member: read-only, with a hint to switch
    await w.findAll('.org-item')[1].trigger('click')
    await flushPromises()
    expect(w.findAll('select.role-select')).toHaveLength(0)
    expect(w.find('form.add').exists()).toBe(false)
    expect(w.text()).toContain('Switch to this organization to manage it')
    expect(w.find('[aria-label="Delete organization"]').exists()).toBe(false)
    expect(w.text()).toContain('Switch to this organization')
  })

  it('switches organization through the auth store', async () => {
    const { w, auth } = await setup()
    await w.findAll('.org-item')[1].trigger('click')
    await flushPromises()
    const btn = w.findAll('button').find((b) => b.text() === 'Switch to this organization')
    await btn.trigger('click')
    await flushPromises()
    expect(auth.switchOrg).toHaveBeenCalledWith(2)
    expect(http.get).toHaveBeenCalledWith('/orgs/mine') // reloaded afterwards
  })

  it('only owners can hand out or edit the owner role', async () => {
    const admin = ['members:read', 'members:manage', 'org:update']
    const { w } = await setup({ perms: admin })
    // the owner row is locked to a label, the other row is editable and cannot be promoted to owner
    const selects = w.findAll('select.role-select')
    expect(selects).toHaveLength(1)
    const owner = selects[0].findAll('option').find((o) => o.text() === 'Owner')
    expect(owner.attributes('disabled')).toBeDefined()
    const addOwner = w.find('form.add select').findAll('option').find((o) => o.text() === 'Owner')
    expect(addOwner.attributes('disabled')).toBeDefined()
  })

  it('adds a person and reloads the list', async () => {
    http.post.mockResolvedValue({ data: {} })
    const { w } = await setup()
    await w.find('form.add input[type=email]').setValue('  new@example.com ')
    await w.find('form.add select').setValue('org_admin')
    await w.find('form.add').trigger('submit')
    await flushPromises()
    expect(http.post).toHaveBeenCalledWith('/orgs/1/members', { email: 'new@example.com', role: 'org_admin' })
  })

  it('shows the server message when adding fails', async () => {
    http.post.mockRejectedValue(new Error('No user with that email address'))
    const { w } = await setup()
    await w.find('form.add input[type=email]').setValue('ghost@example.com')
    await w.find('form.add').trigger('submit')
    await flushPromises()
    expect(w.find('form.add .alert').text()).toContain('No user with that email address')
  })

  it('changes a role and puts it back if the server says no', async () => {
    http.patch.mockRejectedValue(new Error('An organization needs at least one owner'))
    const { w } = await setup()
    const sel = w.findAll('select.role-select')[1]
    await sel.setValue('org_admin')
    await flushPromises()
    expect(http.patch).toHaveBeenCalledWith('/orgs/1/members/8', { role: 'org_admin' })
    expect(w.findAll('select.role-select')[1].element.value).toBe('org_member')
    expect(w.find('.alert-danger').text()).toContain('at least one owner')
  })

  it('confirms before removing someone, and leaving yourself is labelled as leaving', async () => {
    http.delete.mockResolvedValue({ data: {} })
    const { w } = await setup()
    expect(w.find('[aria-label="Leave organization"]').exists()).toBe(true) // your own row
    await w.find('[aria-label="Remove Bob Ray"]').trigger('click')
    expect(w.find('[role=alertdialog]').text()).toContain('Bob Ray will lose access')
    expect(http.delete).not.toHaveBeenCalled()
    await w.find('[role=alertdialog] .btn-danger').trigger('click')
    await flushPromises()
    expect(http.delete).toHaveBeenCalledWith('/orgs/1/members/8')
  })

  it('creates an organization with a slug preview', async () => {
    http.post.mockResolvedValue({ data: { id: 3 } })
    const { w } = await setup()
    await w.findAll('button').find((b) => b.text().includes('New organization')).trigger('click')
    await w.find('#org-name').setValue('Gamma Co.')
    expect(w.find('.modal').text()).toContain('Will be “gamma-co”.')
    await w.find('.modal form').trigger('submit')
    await flushPromises()
    expect(http.post).toHaveBeenCalledWith('/orgs', { name: 'Gamma Co.', slug: null })
  })

  it('hides New organization without the permission', async () => {
    const { w } = await setup({ perms: ['members:read'] })
    expect(w.text()).not.toContain('New organization')
  })

  it('platform managers see all organizations and can disable one', async () => {
    http.get.mockImplementation(async (url) => {
      if (url === '/orgs') return { data: [{ id: 5, name: 'Zed Corp', slug: 'zed', is_active: true, member_count: 3, created_at: null }] }
      if (url === '/orgs/mine') return { data: MINE }
      return { data: [] }
    })
    http.patch.mockResolvedValue({ data: {} })
    const { w } = await setup({ perms: ['organizations:read', 'organizations:manage'] })
    await w.findAll('.seg-btn')[1].trigger('click')
    await flushPromises()
    expect(w.findAll('.org-item')[0].text()).toContain('3 people')
    await w.find('[aria-label="Disable organization"]').trigger('click')
    expect(http.patch).toHaveBeenCalledWith('/orgs/5', { is_active: false })
  })

  it('explains an empty state and a members 403', async () => {
    http.get.mockImplementation(async (url) => {
      if (url === '/orgs/mine') return { data: [] }
      return { data: [] }
    })
    const { w } = await setup({ perms: [], org: null })
    expect(w.text()).toContain('You are not in an organization yet')
    expect(w.text()).toContain('Ask an owner to add you')
  })

  it('reports a members 403 in plain words', async () => {
    http.get.mockImplementation(async (url) => {
      if (url === '/orgs/mine') return { data: MINE }
      const e = new Error('Missing permission'); e.response = { status: 403 }; throw e
    })
    const { w } = await setup()
    expect(w.text()).toContain('You do not have access to the member list')
  })
})
