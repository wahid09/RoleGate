import { flushPromises, mount } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import ServiceClients from './ServiceClients.vue'
import { useAuth } from '../stores/auth'

const http = vi.hoisted(() => ({ get: vi.fn(), post: vi.fn(), patch: vi.fn(), delete: vi.fn() }))
vi.mock('../api/http', () => ({ default: http, errorMessage: (e) => e.message }))

const iso = (ms) => new Date(Date.now() + ms).toISOString()
const ROWS = [
  { id: 1, name: 'orders-service', client_id: 'svc_aaaa', scopes: ['orders:read', 'orders:update'], is_active: true,
    secret_hint: 'abcd', expires_at: null, expired: false, last_used_at: iso(-120000), created_at: iso(-1e9) },
  { id: 2, name: 'billing', client_id: 'svc_bbbb', scopes: [], is_active: false,
    secret_hint: 'wxyz', expires_at: null, expired: false, last_used_at: null, created_at: iso(-1e9) },
  { id: 3, name: 'old-reports', client_id: 'svc_cccc', scopes: ['reports:read', 'a:b', 'c:d', 'e:f'], is_active: true,
    secret_hint: '1234', expires_at: iso(-86400000), expired: true, last_used_at: null, created_at: iso(-1e9) },
]
const ALL = ['service_clients:read', 'service_clients:create', 'service_clients:update', 'service_clients:delete']
const MINE = ['orders:read', 'orders:update', 'reports:read']

function setup(perms = [...ALL, ...MINE]) {
  const pinia = createPinia()
  setActivePinia(pinia)
  useAuth().user = { id: 1, permissions: perms }
  const w = mount(ServiceClients, { global: { plugins: [pinia] } })
  return flushPromises().then(() => w)
}

describe('ServiceClients view', () => {
  beforeEach(() => {
    Object.values(http).forEach((f) => f.mockReset())
    http.get.mockResolvedValue({ data: ROWS })
  })

  it('lists clients with state and last use', async () => {
    const w = await setup()
    const rows = w.findAll('.row-item')
    expect(rows).toHaveLength(3)
    expect(rows[0].text()).toContain('Active')
    expect(rows[0].text()).toContain('2 minutes ago')
    expect(rows[1].text()).toContain('Disabled')
    expect(rows[1].text()).toContain('Never used')
    expect(rows[2].text()).toContain('Expired')
    expect(rows[2].text()).toContain('+1')
  })

  it('filters by status and search', async () => {
    const w = await setup()
    await w.findAll('.seg-btn')[2].trigger('click') // Disabled
    expect(w.findAll('.row-item')).toHaveLength(1)
    await w.findAll('.seg-btn')[0].trigger('click')
    await w.find('input[type=search]').setValue('reports')
    expect(w.findAll('.row-item')).toHaveLength(1)
    await w.find('input[type=search]').setValue('zzz')
    expect(w.text()).toContain('No service clients match')
  })

  it('creates a client and shows the secret once', async () => {
    http.post.mockResolvedValue({ data: { client_id: 'svc_new', client_secret: 'rgs_secretvalue' } })
    const w = await setup()
    await w.find('.page-head .btn-primary').trigger('click')
    await w.find('#sc-name').setValue('shipping')
    await w.find('input[aria-label="orders:read"]').setValue(true)
    await w.find('#sc-expiry').setValue('90')
    await w.find('form').trigger('submit')
    await flushPromises()
    expect(http.post).toHaveBeenCalledWith('/service-clients', { name: 'shipping', scopes: ['orders:read'], expires_in_days: 90 })
    expect(w.find('#sc-secret').element.value).toBe('rgs_secretvalue')
    await w.find('[role=alertdialog] .btn-primary').trigger('click')
    expect(w.find('#sc-secret').exists()).toBe(false)
  })

  it('only offers permissions the person holds, and locks inherited ones', async () => {
    const w = await setup([...ALL, 'orders:read'])
    await w.find('[aria-label="Edit old-reports"]').trigger('click')
    expect(w.find('input[aria-label="orders:update"]').exists()).toBe(false)
    const locked = w.find('input[aria-label="reports:read"]')
    expect(locked.element.checked).toBe(true)
    expect(locked.element.disabled).toBe(true)
  })

  it('saves edits and can remove an expiry', async () => {
    http.patch.mockResolvedValue({ data: {} })
    const w = await setup()
    await w.find('[aria-label="Edit old-reports"]').trigger('click')
    await w.find('#sc-noexp').setValue(true)
    await w.find('form').trigger('submit')
    await flushPromises()
    expect(http.patch).toHaveBeenCalledWith('/service-clients/3', {
      name: 'old-reports', scopes: ['reports:read', 'a:b', 'c:d', 'e:f'], clear_expiry: true,
    })
  })

  it('disables and enables from the row', async () => {
    http.patch.mockResolvedValue({ data: {} })
    const w = await setup()
    await w.find('[aria-label="Disable orders-service"]').trigger('click')
    expect(http.patch).toHaveBeenCalledWith('/service-clients/1', { is_active: false })
    await w.find('[aria-label="Enable billing"]').trigger('click')
    expect(http.patch).toHaveBeenCalledWith('/service-clients/2', { is_active: true })
  })

  it('confirms before rotating and reveals the new secret', async () => {
    http.post.mockResolvedValue({ data: { client_id: 'svc_aaaa', client_secret: 'rgs_rotated' } })
    const w = await setup()
    await w.find('[aria-label="Rotate secret of orders-service"]').trigger('click')
    expect(http.post).not.toHaveBeenCalled()
    await w.find('[role=alertdialog] .btn-primary').trigger('click')
    await flushPromises()
    expect(http.post).toHaveBeenCalledWith('/service-clients/1/rotate-secret')
    expect(w.find('#sc-secret').element.value).toBe('rgs_rotated')
  })

  it('confirms before deleting', async () => {
    http.delete.mockResolvedValue({})
    const w = await setup()
    await w.find('[aria-label="Delete billing"]').trigger('click')
    expect(http.delete).not.toHaveBeenCalled()
    await w.find('.btn-danger').trigger('click')
    await flushPromises()
    expect(http.delete).toHaveBeenCalledWith('/service-clients/2')
  })

  it('hides actions without permissions', async () => {
    const w = await setup(['service_clients:read'])
    expect(w.find('.cell-actions').exists()).toBe(false)
    expect(w.find('.page-head .btn-primary').exists()).toBe(false)
  })

  it('shows a server error from the form', async () => {
    http.post.mockRejectedValue(new Error('You cannot grant permissions you do not have: orders:delete'))
    const w = await setup()
    await w.find('.page-head .btn-primary').trigger('click')
    await w.find('#sc-name').setValue('shipping')
    await w.find('form').trigger('submit')
    await flushPromises()
    expect(w.find('[role=alert]').text()).toContain('cannot grant')
  })
})
