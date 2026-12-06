<script setup>
import { computed, nextTick, onMounted, ref } from 'vue'
import http, { errorMessage } from '../api/http'
import { useAuth } from '../stores/auth'
import ScopePicker from '../components/ScopePicker.vue'
import { shortDate, timeAgo } from '../utils/time'

const auth = useAuth()
const items = ref([])
const loading = ref(true)
const error = ref('')

const search = ref('')
const status = ref('all') // all | active | disabled | expired

const MAX_CHIPS = 3
const canCreate = computed(() => auth.can('service_clients:create'))
const canUpdate = computed(() => auth.can('service_clients:update'))
const canDelete = computed(() => auth.can('service_clients:delete'))
const showActions = computed(() => canUpdate.value || canDelete.value)
// You can only hand out permissions you hold yourself (the server enforces this too).
const grantable = computed(() => [...(auth.user?.permissions || [])].sort())

function stateOf(c) {
  if (c.expired) return 'expired'
  return c.is_active ? 'active' : 'disabled'
}
const STATE_LABEL = { active: 'Active', disabled: 'Disabled', expired: 'Expired' }

const counts = computed(() => {
  const n = { all: items.value.length, active: 0, disabled: 0, expired: 0 }
  for (const c of items.value) n[stateOf(c)]++
  return n
})

const filtered = computed(() => {
  const q = search.value.trim().toLowerCase()
  return items.value.filter((c) => {
    if (status.value !== 'all' && stateOf(c) !== status.value) return false
    if (!q) return true
    return (
      c.name.toLowerCase().includes(q) ||
      c.client_id.toLowerCase().includes(q) ||
      c.scopes.some((s) => s.includes(q))
    )
  })
})

async function load() {
  try {
    items.value = (await http.get('/service-clients')).data
  } catch (e) {
    error.value = errorMessage(e)
  } finally {
    loading.value = false
  }
}

// ---- create / edit ----
const form = ref(null)
const formError = ref('')
const saving = ref(false)
const nameInput = ref(null)
const EXPIRY = [
  { value: '', label: 'Never expires' },
  { value: 30, label: 'In 30 days' },
  { value: 90, label: 'In 90 days' },
  { value: 365, label: 'In 1 year' },
]

function openNew() {
  formError.value = ''
  form.value = { id: null, name: '', scopes: [], expires_in_days: '', clear_expiry: false, expires_at: null }
  nextTick(() => nameInput.value?.focus())
}
function openEdit(c) {
  formError.value = ''
  form.value = { id: c.id, name: c.name, scopes: [...c.scopes], expires_in_days: '', clear_expiry: false, expires_at: c.expires_at }
  nextTick(() => nameInput.value?.focus())
}

// Shown once, after create or rotate
const reveal = ref(null)
const copied = ref('')

async function save() {
  formError.value = ''
  saving.value = true
  const f = form.value
  try {
    if (f.id) {
      await http.patch(`/service-clients/${f.id}`, { name: f.name, scopes: f.scopes, clear_expiry: f.clear_expiry })
      form.value = null
    } else {
      const body = { name: f.name, scopes: f.scopes }
      if (f.expires_in_days) body.expires_in_days = Number(f.expires_in_days)
      const { data } = await http.post('/service-clients', body)
      form.value = null
      reveal.value = { title: 'Service client created', client_id: data.client_id, secret: data.client_secret }
    }
    await load()
  } catch (e) {
    formError.value = errorMessage(e)
  } finally {
    saving.value = false
  }
}

async function toggleActive(c) {
  try {
    await http.patch(`/service-clients/${c.id}`, { is_active: !c.is_active })
    await load()
  } catch (e) {
    error.value = errorMessage(e)
  }
}

// ---- rotate / delete ----
const toRotate = ref(null)
const toDelete = ref(null)
const busy = ref(false)

async function confirmRotate() {
  busy.value = true
  try {
    const { data } = await http.post(`/service-clients/${toRotate.value.id}/rotate-secret`)
    reveal.value = { title: 'New secret', client_id: data.client_id, secret: data.client_secret }
    toRotate.value = null
    await load()
  } catch (e) {
    error.value = errorMessage(e)
    toRotate.value = null
  } finally {
    busy.value = false
  }
}

async function confirmDelete() {
  busy.value = true
  try {
    await http.delete(`/service-clients/${toDelete.value.id}`)
    toDelete.value = null
    await load()
  } catch (e) {
    error.value = errorMessage(e)
    toDelete.value = null
  } finally {
    busy.value = false
  }
}

async function copy(text, key) {
  try {
    await navigator.clipboard.writeText(text)
    copied.value = key
    setTimeout(() => {
      if (copied.value === key) copied.value = ''
    }, 1500)
  } catch {
    /* clipboard can be blocked; the value is selectable in the field */
  }
}

onMounted(load)
</script>

<template>
  <div class="sc-page">
    <header class="page-head">
      <div>
        <div class="small text-muted">Dev Console</div>
        <h4 class="mb-1">Service clients</h4>
        <p class="text-muted small mb-0">
          Let other services call your APIs. Each client gets only the permissions you choose, and exchanges its
          secret for a short-lived token.
        </p>
      </div>
      <button v-if="canCreate" class="btn btn-primary text-nowrap" @click="openNew">
        <i class="bi bi-plus-lg me-1"></i>New service client
      </button>
    </header>

    <div v-if="error" class="alert alert-danger alert-dismissible py-2" role="alert">
      {{ error }}
      <button type="button" class="btn-close" aria-label="Dismiss" @click="error = ''"></button>
    </div>

    <section class="panel">
      <div class="toolbar">
        <div class="search">
          <i class="bi bi-search" aria-hidden="true"></i>
          <input v-model="search" type="search" class="form-control" placeholder="Search clients"
                 aria-label="Search service clients" />
        </div>
        <div class="seg" role="group" aria-label="Filter by status">
          <button v-for="k in [['all', 'All'], ['active', 'Active'], ['disabled', 'Disabled'], ['expired', 'Expired']]"
                  :key="k[0]" type="button" class="seg-btn" :class="{ on: status === k[0] }"
                  :aria-pressed="status === k[0]" @click="status = k[0]">
            {{ k[1] }} <span class="seg-count">{{ counts[k[0]] }}</span>
          </button>
        </div>
      </div>

      <div v-if="loading" class="p-3" aria-busy="true" aria-label="Loading service clients">
        <div v-for="n in 4" :key="n" class="skel-row">
          <span class="skel" style="width: 200px"></span>
          <span class="skel" style="width: 40%"></span>
          <span class="skel" style="width: 80px"></span>
        </div>
      </div>

      <div v-else-if="!filtered.length" class="empty">
        <i class="bi bi-hdd-network empty-icon" aria-hidden="true"></i>
        <template v-if="items.length">
          <div class="fw-semibold">No service clients match</div>
          <div class="text-muted small mb-3">Try a different search or status.</div>
          <button class="btn btn-outline-secondary btn-sm" @click="(search = ''), (status = 'all')">Clear filters</button>
        </template>
        <template v-else>
          <div class="fw-semibold">No service clients yet</div>
          <div class="text-muted small mb-3">Create one when another service needs to call your APIs.</div>
          <button v-if="canCreate" class="btn btn-primary btn-sm" @click="openNew">New service client</button>
        </template>
      </div>

      <ul v-else class="rows">
        <li v-for="c in filtered" :key="c.id" class="row-item" :class="{ 'has-actions': showActions }">
          <div class="cell-name">
            <div class="fw-semibold">{{ c.name }}</div>
            <div class="cid">
              <code>{{ c.client_id }}</code>
              <button type="button" class="icon-btn sm" :aria-label="`Copy client ID of ${c.name}`" title="Copy client ID"
                      @click="copy(c.client_id, `id-${c.id}`)">
                <i class="bi" :class="copied === `id-${c.id}` ? 'bi-check2' : 'bi-clipboard'"></i>
              </button>
            </div>
          </div>
          <div class="cell-scopes">
            <template v-if="c.scopes.length">
              <span v-for="s in c.scopes.slice(0, MAX_CHIPS)" :key="s" class="pill">{{ s }}</span>
              <span v-if="c.scopes.length > MAX_CHIPS" class="pill pill-more" :title="c.scopes.slice(MAX_CHIPS).join(', ')">
                +{{ c.scopes.length - MAX_CHIPS }}
              </span>
            </template>
            <span v-else class="unused">No permissions</span>
          </div>
          <div class="cell-state">
            <span class="tag" :class="`tag-${stateOf(c)}`">{{ STATE_LABEL[stateOf(c)] }}</span>
            <div class="small text-muted">
              {{ c.last_used_at ? `Used ${timeAgo(c.last_used_at)}` : 'Never used' }}
              <template v-if="c.expires_at"> · {{ c.expired ? 'expired' : 'expires' }} {{ shortDate(c.expires_at) }}</template>
            </div>
          </div>
          <div v-if="showActions" class="cell-actions">
            <span class="icon-slot">
              <button v-if="canUpdate" class="icon-btn" :aria-label="`Edit ${c.name}`" title="Edit" @click="openEdit(c)">
                <i class="bi bi-pencil"></i>
              </button>
            </span>
            <span class="icon-slot">
              <button v-if="canUpdate" class="icon-btn" :aria-label="`Rotate secret of ${c.name}`" title="Rotate secret"
                      @click="toRotate = c">
                <i class="bi bi-arrow-repeat"></i>
              </button>
            </span>
            <span class="icon-slot">
              <button v-if="canUpdate" class="icon-btn"
                      :aria-label="`${c.is_active ? 'Disable' : 'Enable'} ${c.name}`"
                      :title="c.is_active ? 'Disable' : 'Enable'" @click="toggleActive(c)">
                <i class="bi" :class="c.is_active ? 'bi-pause-circle' : 'bi-play-circle'"></i>
              </button>
            </span>
            <span class="icon-slot">
              <button v-if="canDelete" class="icon-btn danger" :aria-label="`Delete ${c.name}`" title="Delete"
                      @click="toDelete = c">
                <i class="bi bi-trash"></i>
              </button>
            </span>
          </div>
        </li>
      </ul>

      <div v-if="!loading && filtered.length" class="panel-foot text-muted small" aria-live="polite">
        Showing {{ filtered.length }} of {{ items.length }} service clients
      </div>
    </section>

    <!-- create / edit -->
    <div v-if="form" class="modal d-block" style="background: rgba(0, 0, 0, 0.5)" role="dialog" aria-modal="true"
         aria-labelledby="sc-form-title" @keydown.esc="form = null" @mousedown.self="form = null">
      <div class="modal-dialog modal-dialog-centered modal-dialog-scrollable">
        <form class="modal-content" @submit.prevent="save">
          <div class="modal-header">
            <h5 id="sc-form-title" class="modal-title">{{ form.id ? 'Edit service client' : 'New service client' }}</h5>
            <button type="button" class="btn-close" aria-label="Close" @click="form = null"></button>
          </div>
          <div class="modal-body">
            <div v-if="formError" class="alert alert-danger py-2" role="alert">{{ formError }}</div>
            <div class="mb-3">
              <label class="form-label" for="sc-name">Name</label>
              <input id="sc-name" ref="nameInput" v-model="form.name" class="form-control" required minlength="3"
                     maxlength="80" placeholder="orders-service" autocomplete="off" />
              <div class="form-text">The service that will use this client.</div>
            </div>
            <div class="mb-3">
              <div class="form-label">Permissions</div>
              <ScopePicker v-model="form.scopes" :available="grantable" />
              <div class="form-text">You can only grant permissions you hold yourself.</div>
            </div>
            <div v-if="!form.id" class="mb-1">
              <label class="form-label" for="sc-expiry">Expiry</label>
              <select id="sc-expiry" v-model="form.expires_in_days" class="form-select">
                <option v-for="o in EXPIRY" :key="o.value" :value="o.value">{{ o.label }}</option>
              </select>
            </div>
            <div v-else-if="form.expires_at" class="form-check">
              <input id="sc-noexp" v-model="form.clear_expiry" type="checkbox" class="form-check-input" />
              <label class="form-check-label" for="sc-noexp">
                Remove the expiry date ({{ shortDate(form.expires_at) }})
              </label>
            </div>
          </div>
          <div class="modal-footer">
            <button type="button" class="btn btn-light" @click="form = null">Cancel</button>
            <button class="btn btn-primary" :disabled="saving">
              <span v-if="saving" class="spinner-border spinner-border-sm me-2"></span>{{ form.id ? 'Save changes' : 'Create client' }}
            </button>
          </div>
        </form>
      </div>
    </div>

    <!-- secret, shown once -->
    <div v-if="reveal" class="modal d-block" style="background: rgba(0, 0, 0, 0.5)" role="alertdialog" aria-modal="true"
         aria-labelledby="sc-secret-title">
      <div class="modal-dialog modal-dialog-centered">
        <div class="modal-content">
          <div class="modal-header">
            <h5 id="sc-secret-title" class="modal-title">{{ reveal.title }}</h5>
          </div>
          <div class="modal-body">
            <div class="alert alert-warning py-2">
              <i class="bi bi-exclamation-triangle me-1"></i>
              Copy the secret now. For your security it is shown only once and cannot be recovered.
            </div>
            <label class="form-label" for="sc-cid">Client ID</label>
            <div class="input-group mb-3">
              <input id="sc-cid" class="form-control font-monospace" :value="reveal.client_id" readonly />
              <button type="button" class="btn btn-outline-secondary" aria-label="Copy client ID"
                      @click="copy(reveal.client_id, 'r-id')">
                <i class="bi" :class="copied === 'r-id' ? 'bi-check2' : 'bi-clipboard'"></i>
              </button>
            </div>
            <label class="form-label" for="sc-secret">Client secret</label>
            <div class="input-group">
              <input id="sc-secret" class="form-control font-monospace small" style="font-size: 0.8125rem" :value="reveal.secret" readonly
                     @focus="$event.target.select()" />
              <button type="button" class="btn btn-outline-secondary" aria-label="Copy client secret"
                      @click="copy(reveal.secret, 'r-secret')">
                <i class="bi" :class="copied === 'r-secret' ? 'bi-check2' : 'bi-clipboard'"></i>
              </button>
            </div>
          </div>
          <div class="modal-footer">
            <button type="button" class="btn btn-primary" @click="reveal = null">I have saved the secret</button>
          </div>
        </div>
      </div>
    </div>

    <!-- rotate -->
    <div v-if="toRotate" class="modal d-block" style="background: rgba(0, 0, 0, 0.5)" role="alertdialog" aria-modal="true"
         aria-labelledby="sc-rot-title" @keydown.esc="toRotate = null" @mousedown.self="toRotate = null">
      <div class="modal-dialog modal-dialog-centered">
        <div class="modal-content">
          <div class="modal-header">
            <h5 id="sc-rot-title" class="modal-title">Rotate secret</h5>
            <button type="button" class="btn-close" aria-label="Close" @click="toRotate = null"></button>
          </div>
          <div class="modal-body">
            Create a new secret for <strong>{{ toRotate.name }}</strong>? The current secret stops working
            immediately, so update the service right after.
          </div>
          <div class="modal-footer">
            <button type="button" class="btn btn-light" @click="toRotate = null">Cancel</button>
            <button class="btn btn-primary" :disabled="busy" @click="confirmRotate">
              <span v-if="busy" class="spinner-border spinner-border-sm me-2"></span>Rotate secret
            </button>
          </div>
        </div>
      </div>
    </div>

    <!-- delete -->
    <div v-if="toDelete" class="modal d-block" style="background: rgba(0, 0, 0, 0.5)" role="alertdialog" aria-modal="true"
         aria-labelledby="sc-del-title" @keydown.esc="toDelete = null" @mousedown.self="toDelete = null">
      <div class="modal-dialog modal-dialog-centered">
        <div class="modal-content">
          <div class="modal-header">
            <h5 id="sc-del-title" class="modal-title">Delete service client</h5>
            <button type="button" class="btn-close" aria-label="Close" @click="toDelete = null"></button>
          </div>
          <div class="modal-body">
            Delete <strong>{{ toDelete.name }}</strong>? Any service using it can no longer get new tokens. Tokens it
            already holds keep working until they expire (a few minutes).
          </div>
          <div class="modal-footer">
            <button type="button" class="btn btn-light" @click="toDelete = null">Cancel</button>
            <button class="btn btn-danger" :disabled="busy" @click="confirmDelete">
              <span v-if="busy" class="spinner-border spinner-border-sm me-2"></span>Delete client
            </button>
          </div>
        </div>
      </div>
    </div>
  </div>
</template>

<style scoped>
.sc-page {
  --radius: 12px;
  --ctl: 8px;
}
.page-head {
  display: flex;
  justify-content: space-between;
  align-items: flex-end;
  gap: 1rem;
  margin-bottom: 1.25rem;
}
.panel {
  background: var(--bs-body-bg);
  border: 1px solid var(--bs-border-color);
  border-radius: var(--radius);
  box-shadow: 0 1px 2px rgb(16 24 40 / 0.04);
  overflow: hidden;
}
.panel-foot {
  padding: 0.75rem 1rem;
  border-top: 1px solid var(--bs-border-color);
}
.toolbar {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 0.625rem;
  padding: 0.875rem 1rem;
  border-bottom: 1px solid var(--bs-border-color);
}
.search {
  position: relative;
  flex: 1 1 260px;
  max-width: 380px;
}
.search .bi {
  position: absolute;
  left: 0.8rem;
  top: 50%;
  transform: translateY(-50%);
  color: var(--bs-secondary-color);
  pointer-events: none;
}
.search .form-control {
  padding-left: 2.2rem;
  border-radius: var(--ctl);
}
.seg {
  display: inline-flex;
  padding: 3px;
  gap: 2px;
  background: var(--bs-tertiary-bg);
  border-radius: var(--ctl);
  max-width: 100%;
  overflow-x: auto;
}
.seg-btn {
  border: 0;
  background: transparent;
  padding: 0.3rem 0.8rem;
  border-radius: 6px;
  font-size: 0.875rem;
  white-space: nowrap;
  color: var(--bs-secondary-color);
  transition: background-color 0.15s, color 0.15s;
}
.seg-btn.on {
  background: var(--bs-body-bg);
  color: var(--bs-body-color);
  font-weight: 600;
  box-shadow: 0 1px 2px rgb(16 24 40 / 0.12);
}
.seg-count {
  margin-left: 0.2rem;
  font-size: 0.75rem;
  opacity: 0.7;
}

.rows {
  list-style: none;
  margin: 0;
  padding: 0;
}
.row-item {
  display: grid;
  grid-template-columns: minmax(200px, 1.1fr) minmax(0, 1.5fr) minmax(170px, 1fr);
  align-items: center;
  gap: 0.5rem 1rem;
  padding: 0.8rem 1rem;
  border-bottom: 1px solid var(--bs-border-color-translucent);
}
.row-item.has-actions {
  grid-template-columns: minmax(200px, 1.1fr) minmax(0, 1.5fr) minmax(170px, 1fr) auto;
}
.rows .row-item:last-child {
  border-bottom: 0;
}
.row-item:hover {
  background: var(--bs-tertiary-bg);
}
.cid {
  display: flex;
  align-items: center;
  gap: 0.25rem;
  font-size: 0.8125rem;
  color: var(--bs-secondary-color);
}
.cid code {
  color: inherit;
  word-break: break-all;
}
.pill {
  display: inline-block;
  margin: 0 0.25rem 0.125rem 0;
  padding: 0.15rem 0.6rem;
  font-family: var(--bs-font-monospace);
  font-size: 0.75rem;
  border-radius: 999px;
  background: var(--bs-secondary-bg);
  color: var(--bs-body-color);
  white-space: nowrap;
}
.pill-more {
  color: var(--bs-secondary-color);
}
.unused {
  color: var(--bs-secondary-color);
  font-style: italic;
  font-size: 0.8125rem;
}
.tag {
  display: inline-block;
  margin-bottom: 0.15rem;
  padding: 0.1rem 0.55rem;
  font-size: 0.75rem;
  font-weight: 600;
  border-radius: 999px;
}
.tag-active {
  background: var(--bs-success-bg-subtle);
  color: var(--bs-success-text-emphasis);
}
.tag-disabled {
  background: var(--bs-secondary-bg);
  color: var(--bs-secondary-color);
}
.tag-expired {
  background: var(--bs-warning-bg-subtle);
  color: var(--bs-warning-text-emphasis);
}
.cell-actions {
  display: flex;
  gap: 0.125rem;
  justify-content: flex-end;
}
.icon-slot {
  display: inline-block;
  width: 32px;
  height: 32px;
}
.icon-btn {
  width: 32px;
  height: 32px;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  border: 0;
  border-radius: 8px;
  background: transparent;
  color: var(--bs-secondary-color);
  transition: background-color 0.15s, color 0.15s;
}
.icon-btn.sm {
  width: 24px;
  height: 24px;
  font-size: 0.75rem;
}
.icon-btn:hover,
.icon-btn:focus-visible {
  background: var(--bs-secondary-bg);
  color: var(--bs-body-color);
}
.icon-btn.danger:hover,
.icon-btn.danger:focus-visible {
  background: var(--bs-danger-bg-subtle);
  color: var(--bs-danger-text-emphasis);
}
.skel-row {
  display: flex;
  align-items: center;
  gap: 1.5rem;
  padding: 0.85rem 0;
}
.skel {
  display: block;
  height: 14px;
  border-radius: 6px;
  background: var(--bs-secondary-bg);
  animation: pulse 1.2s ease-in-out infinite;
}
@keyframes pulse {
  50% {
    opacity: 0.45;
  }
}
.empty {
  padding: 3rem 1rem;
  text-align: center;
}
.empty-icon {
  display: block;
  font-size: 2rem;
  color: var(--bs-secondary-color);
  margin-bottom: 0.5rem;
}

@media (max-width: 767.98px) {
  .page-head {
    flex-direction: column;
    align-items: stretch;
  }
  .search {
    max-width: none;
  }
  .row-item,
  .row-item.has-actions {
    grid-template-columns: 1fr auto;
    grid-template-areas:
      'name actions'
      'scopes scopes'
      'state state';
  }
  .cell-name {
    grid-area: name;
    min-width: 0;
  }
  .cell-scopes {
    grid-area: scopes;
  }
  .cell-state {
    grid-area: state;
  }
  .cell-actions {
    grid-area: actions;
    align-self: start;
  }
  .row-item:not(.has-actions) {
    grid-template-columns: 1fr;
    grid-template-areas: 'name' 'scopes' 'state';
  }
}
@media (prefers-reduced-motion: reduce) {
  .skel {
    animation: none;
  }
}
</style>
