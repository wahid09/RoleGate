<script setup>
import { computed, nextTick, onMounted, ref, watch } from 'vue'
import http, { errorMessage } from '../api/http'
import { useAuth } from '../stores/auth'
import { shortDate } from '../utils/time'

const auth = useAuth()

const ROLES = [
  { value: 'org_owner', label: 'Owner', hint: 'Everything, including deleting the organization and appointing owners' },
  { value: 'org_admin', label: 'Admin', hint: 'Rename it, add people, change roles' },
  { value: 'org_member', label: 'Member', hint: 'Can see who is in the organization' },
]
const roleLabel = (v) => ROLES.find((r) => r.value === v)?.label || v || 'No role'

const scope = ref('mine') // mine | all
const orgs = ref([])
const loading = ref(true)
const error = ref('')
const selectedId = ref(null)

const members = ref([])
const membersLoading = ref(false)
const membersError = ref('')

const canCreate = computed(() => auth.can('organizations:create'))
const canSeeAll = computed(() => auth.can('organizations:read'))
const platform = computed(() => auth.can('organizations:manage'))

const selected = computed(() => orgs.value.find((o) => o.id === selectedId.value) || null)
const currentId = computed(() => auth.user?.org?.id ?? null)
const isCurrent = computed(() => !!selected.value && selected.value.id === currentId.value)
// Permissions from a role only apply in the ACTIVE organization, so that is where the controls appear.
// The server checks everything again.
const can = (code) => platform.value || (isCurrent.value && auth.can(code))
const canRename = computed(() => can('org:update'))
const canDelete = computed(() => can('org:delete'))
const canManage = computed(() => can('members:manage'))
const canOwners = computed(() => can('org_owners:manage'))
const needsSwitch = computed(() => !!selected.value && !isCurrent.value && !platform.value && selected.value.role !== undefined)

function roleOptionsFor(member) {
  return ROLES.map((r) => ({
    ...r,
    disabled: r.value === 'org_owner' && !canOwners.value && member?.role !== 'org_owner',
  }))
}
const locked = (m) => m.role === 'org_owner' && !canOwners.value

async function load(keep = true) {
  loading.value = true
  error.value = ''
  try {
    const { data } = await http.get(scope.value === 'all' ? '/orgs' : '/orgs/mine')
    orgs.value = data
    const still = keep && data.some((o) => o.id === selectedId.value)
    selectedId.value = still ? selectedId.value : (data.find((o) => o.current)?.id ?? data[0]?.id ?? null)
  } catch (e) {
    error.value = errorMessage(e)
  } finally {
    loading.value = false
  }
}

async function loadMembers() {
  members.value = []
  membersError.value = ''
  if (!selectedId.value) return
  membersLoading.value = true
  const id = selectedId.value
  try {
    const { data } = await http.get(`/orgs/${id}/members`)
    if (id === selectedId.value) members.value = data
  } catch (e) {
    if (id === selectedId.value) {
      membersError.value = e?.response?.status === 403
        ? 'You do not have access to the member list of this organization.'
        : errorMessage(e)
    }
  } finally {
    if (id === selectedId.value) membersLoading.value = false
  }
}

onMounted(() => load(false))
watch(selectedId, loadMembers, { immediate: true })
watch(scope, () => load(false))

// ---- switching ------------------------------------------------------------------------------------
const switching = ref(false)
async function switchTo() {
  switching.value = true
  error.value = ''
  try {
    await auth.switchOrg(selected.value.id)
    await load()
  } catch (e) {
    error.value = errorMessage(e)
  } finally {
    switching.value = false
  }
}

// ---- create ---------------------------------------------------------------------------------------
const form = ref(null)
const formError = ref('')
const saving = ref(false)
const nameInput = ref(null)
const slugPreview = computed(() =>
  (form.value?.slug || form.value?.name || '').toLowerCase().replace(/[^a-z0-9]+/g, '-').replace(/^-+|-+$/g, '').slice(0, 50))

async function openNew() {
  form.value = { name: '', slug: '' }
  formError.value = ''
  await nextTick()
  nameInput.value?.focus()
}
async function create() {
  saving.value = true
  formError.value = ''
  try {
    const { data } = await http.post('/orgs', { name: form.value.name.trim(), slug: form.value.slug.trim() || null })
    form.value = null
    scope.value = 'mine'
    await load()
    selectedId.value = data.id
  } catch (e) {
    formError.value = errorMessage(e)
  } finally {
    saving.value = false
  }
}

// ---- rename / delete ---------------------------------------------------------------------------------
const renaming = ref(null)
async function rename() {
  const name = renaming.value.trim()
  if (name.length < 2 || name === selected.value.name) { renaming.value = null; return }
  try {
    await http.patch(`/orgs/${selected.value.id}`, { name })
    renaming.value = null
    await load()
  } catch (e) {
    error.value = errorMessage(e)
  }
}
async function toggleActive() {
  try {
    await http.patch(`/orgs/${selected.value.id}`, { is_active: !selected.value.is_active })
    await load()
  } catch (e) {
    error.value = errorMessage(e)
  }
}
const confirm = ref(null) // { kind: 'delete-org' | 'remove', member? }
const working = ref(false)
async function runConfirm() {
  working.value = true
  try {
    if (confirm.value.kind === 'delete-org') {
      await http.delete(`/orgs/${selected.value.id}`)
      selectedId.value = null
      await load(false)
      await auth.refresh?.()
    } else {
      const m = confirm.value.member
      await http.delete(`/orgs/${selected.value.id}/members/${m.user_id}`)
      if (m.user_id === auth.user?.id) { await load(false); await auth.refresh?.() } else { await loadMembers(); await load() }
    }
    confirm.value = null
  } catch (e) {
    error.value = errorMessage(e)
    confirm.value = null
  } finally {
    working.value = false
  }
}

// ---- members ----------------------------------------------------------------------------------------------
const add = ref({ email: '', role: 'org_member' })
const adding = ref(false)
const addError = ref('')
async function addMember() {
  adding.value = true
  addError.value = ''
  try {
    await http.post(`/orgs/${selected.value.id}/members`, { email: add.value.email.trim(), role: add.value.role })
    add.value = { email: '', role: 'org_member' }
    await loadMembers()
    await load()
  } catch (e) {
    addError.value = errorMessage(e)
  } finally {
    adding.value = false
  }
}
async function changeRole(m, role) {
  const before = m.role
  m.role = role
  try {
    await http.patch(`/orgs/${selected.value.id}/members/${m.user_id}`, { role })
  } catch (e) {
    m.role = before
    error.value = errorMessage(e)
  }
}
const initials = (name) => name.split(/\s+/).map((w) => w[0]).slice(0, 2).join('').toUpperCase()
</script>

<template>
  <div class="org-page">
    <header class="page-head">
      <div>
        <div class="small text-muted">Workspace</div>
        <h4 class="mb-1">Organizations</h4>
        <p class="text-muted small mb-0">
          Each organization keeps its own people and data. Roles you hold in one organization do not apply in another.
        </p>
      </div>
      <button v-if="canCreate" class="btn btn-primary text-nowrap" @click="openNew">
        <i class="bi bi-plus-lg me-1"></i>New organization
      </button>
    </header>

    <div v-if="error" class="alert alert-danger alert-dismissible py-2" role="alert">
      {{ error }}
      <button type="button" class="btn-close" aria-label="Dismiss" @click="error = ''"></button>
    </div>

    <div class="layout">
      <!-- list -->
      <section class="panel list-panel">
        <div v-if="canSeeAll" class="toolbar">
          <div class="seg" role="group" aria-label="Which organizations">
            <button type="button" class="seg-btn" :class="{ on: scope === 'mine' }" :aria-pressed="scope === 'mine'"
                    @click="scope = 'mine'">Mine</button>
            <button type="button" class="seg-btn" :class="{ on: scope === 'all' }" :aria-pressed="scope === 'all'"
                    @click="scope = 'all'">All organizations</button>
          </div>
        </div>
        <div v-if="loading" class="p-3" aria-busy="true" aria-label="Loading organizations">
          <div v-for="n in 3" :key="n" class="skel-row"><span class="skel" style="width: 36px; height: 36px"></span><span class="skel" style="width: 55%"></span></div>
        </div>
        <div v-else-if="!orgs.length" class="empty">
          <i class="bi bi-buildings empty-icon" aria-hidden="true"></i>
          <div class="fw-semibold">{{ scope === 'all' ? 'No organizations yet' : 'You are not in an organization yet' }}</div>
          <div class="text-muted small mb-3">
            {{ canCreate ? 'Create one to start inviting people.' : 'Ask an owner to add you.' }}
          </div>
          <button v-if="canCreate" class="btn btn-primary btn-sm" @click="openNew">New organization</button>
        </div>
        <ul v-else class="org-list" aria-label="Organizations">
          <li v-for="o in orgs" :key="o.id">
            <button type="button" class="org-item" :class="{ on: o.id === selectedId }" :aria-current="o.id === selectedId ? 'true' : undefined"
                    @click="selectedId = o.id">
              <span class="avatar" aria-hidden="true">{{ initials(o.name) }}</span>
              <span class="org-text">
                <span class="fw-semibold d-block text-truncate">{{ o.name }}</span>
                <span class="small text-muted d-block text-truncate">
                  <template v-if="o.role !== undefined">{{ roleLabel(o.role) }}</template>
                  <template v-else>{{ o.member_count }} {{ o.member_count === 1 ? 'person' : 'people' }}</template>
                </span>
              </span>
              <span v-if="o.id === currentId" class="tag tag-active">Current</span>
              <span v-else-if="o.is_active === false" class="tag tag-disabled">Disabled</span>
            </button>
          </li>
        </ul>
      </section>

      <!-- detail -->
      <section class="panel detail-panel" aria-live="polite">
        <div v-if="!selected && !loading" class="empty">
          <i class="bi bi-arrow-left-circle empty-icon" aria-hidden="true"></i>
          <div class="text-muted small">Choose an organization to see who is in it.</div>
        </div>
        <template v-else-if="selected">
          <div class="detail-head">
            <div class="min-w-0">
              <form v-if="renaming !== null" class="d-flex gap-2" @submit.prevent="rename" @keydown.esc="renaming = null">
                <input v-model="renaming" class="form-control form-control-sm" aria-label="Organization name" minlength="2" maxlength="80" required autofocus />
                <button class="btn btn-primary btn-sm">Save</button>
                <button type="button" class="btn btn-outline-secondary btn-sm" @click="renaming = null">Cancel</button>
              </form>
              <template v-else>
                <h5 class="mb-0 text-truncate">{{ selected.name }}</h5>
                <div class="small text-muted"><code>{{ selected.slug }}</code>
                  <template v-if="selected.created_at"> · created {{ shortDate(selected.created_at) }}</template>
                </div>
              </template>
            </div>
            <div class="head-actions">
              <button v-if="!isCurrent && selected.is_active !== false" class="btn btn-primary btn-sm" :disabled="switching" @click="switchTo">
                {{ switching ? 'Switching…' : 'Switch to this organization' }}
              </button>
              <span v-else-if="isCurrent" class="tag tag-active">Current organization</span>
              <button v-if="canRename && renaming === null" class="icon-btn" aria-label="Rename organization" title="Rename"
                      @click="renaming = selected.name"><i class="bi bi-pencil"></i></button>
              <button v-if="platform" class="icon-btn" :aria-label="selected.is_active === false ? 'Enable organization' : 'Disable organization'"
                      :title="selected.is_active === false ? 'Enable' : 'Disable'" @click="toggleActive">
                <i class="bi" :class="selected.is_active === false ? 'bi-play-circle' : 'bi-pause-circle'"></i>
              </button>
              <button v-if="canDelete" class="icon-btn danger" aria-label="Delete organization" title="Delete"
                      @click="confirm = { kind: 'delete-org' }"><i class="bi bi-trash"></i></button>
            </div>
          </div>

          <p v-if="needsSwitch" class="note">
            <i class="bi bi-info-circle me-1" aria-hidden="true"></i>
            Switch to this organization to manage it. Your role here only applies once it is the current one.
          </p>

          <div class="section-title">People <span v-if="members.length" class="text-muted fw-normal">({{ members.length }})</span></div>

          <div v-if="membersLoading" class="px-3 pb-3" aria-busy="true"><div v-for="n in 3" :key="n" class="skel-row"><span class="skel" style="width: 30%"></span><span class="skel" style="width: 20%"></span></div></div>
          <div v-else-if="membersError" class="note mx-3 mb-3">{{ membersError }}</div>
          <ul v-else class="members">
            <li v-for="m in members" :key="m.user_id" class="member">
              <span class="avatar sm" aria-hidden="true">{{ initials(m.full_name || m.email) }}</span>
              <span class="member-text">
                <span class="fw-semibold d-block text-truncate">{{ m.full_name }}
                  <span v-if="m.user_id === auth.user?.id" class="text-muted fw-normal">(you)</span></span>
                <span class="small text-muted d-block text-truncate">{{ m.email }}</span>
              </span>
              <select v-if="canManage && !locked(m)" class="form-select form-select-sm role-select" :value="m.role"
                      :aria-label="`Role of ${m.full_name}`" @change="changeRole(m, $event.target.value)">
                <option v-for="r in roleOptionsFor(m)" :key="r.value" :value="r.value" :disabled="r.disabled">{{ r.label }}</option>
              </select>
              <span v-else class="pill">{{ roleLabel(m.role) }}</span>
              <span class="icon-slot">
                <button v-if="(canManage && !locked(m)) || m.user_id === auth.user?.id" class="icon-btn danger"
                        :aria-label="m.user_id === auth.user?.id ? 'Leave organization' : `Remove ${m.full_name}`"
                        :title="m.user_id === auth.user?.id ? 'Leave' : 'Remove'" @click="confirm = { kind: 'remove', member: m }">
                  <i class="bi" :class="m.user_id === auth.user?.id ? 'bi-box-arrow-right' : 'bi-person-dash'"></i>
                </button>
              </span>
            </li>
          </ul>

          <form v-if="canManage" class="add" @submit.prevent="addMember">
            <div class="section-title px-0 pt-0">Add a person</div>
            <div v-if="addError" class="alert alert-danger py-2" role="alert">{{ addError }}</div>
            <div class="add-row">
              <input v-model="add.email" type="email" class="form-control" placeholder="name@company.com" aria-label="Email address" required />
              <select v-model="add.role" class="form-select" aria-label="Role">
                <option v-for="r in roleOptionsFor(null)" :key="r.value" :value="r.value" :disabled="r.disabled">{{ r.label }}</option>
              </select>
              <button class="btn btn-primary text-nowrap" :disabled="adding || !add.email">{{ adding ? 'Adding…' : 'Add' }}</button>
            </div>
            <div class="form-text">{{ ROLES.find((r) => r.value === add.role)?.hint }}. The person must already have an account.</div>
          </form>
        </template>
      </section>
    </div>

    <!-- create -->
    <div v-if="form" class="modal d-block" style="background: rgba(0, 0, 0, 0.5)" role="dialog" aria-modal="true"
         aria-labelledby="org-form-title" @keydown.esc="form = null" @mousedown.self="form = null">
      <div class="modal-dialog modal-dialog-centered">
        <form class="modal-content" @submit.prevent="create">
          <div class="modal-header">
            <h5 id="org-form-title" class="modal-title">New organization</h5>
            <button type="button" class="btn-close" aria-label="Close" @click="form = null"></button>
          </div>
          <div class="modal-body">
            <div v-if="formError" class="alert alert-danger py-2" role="alert">{{ formError }}</div>
            <div class="mb-3">
              <label class="form-label" for="org-name">Name</label>
              <input id="org-name" ref="nameInput" v-model="form.name" class="form-control" required minlength="2" maxlength="80" placeholder="Acme Inc" autocomplete="off" />
            </div>
            <div class="mb-1">
              <label class="form-label" for="org-slug">Short name <span class="text-muted fw-normal">(optional)</span></label>
              <input id="org-slug" v-model="form.slug" class="form-control" maxlength="50" placeholder="acme" autocomplete="off" />
              <div class="form-text">Used in links and by other services. {{ slugPreview ? `Will be “${slugPreview}”.` : '' }} It cannot be changed later.</div>
            </div>
          </div>
          <div class="modal-footer">
            <button type="button" class="btn btn-outline-secondary" @click="form = null">Cancel</button>
            <button class="btn btn-primary" :disabled="saving || form.name.trim().length < 2">{{ saving ? 'Creating…' : 'Create organization' }}</button>
          </div>
        </form>
      </div>
    </div>

    <!-- confirm -->
    <div v-if="confirm" class="modal d-block" style="background: rgba(0, 0, 0, 0.5)" role="alertdialog" aria-modal="true"
         aria-labelledby="org-confirm-title" @keydown.esc="confirm = null" @mousedown.self="confirm = null">
      <div class="modal-dialog modal-dialog-centered">
        <div class="modal-content">
          <div class="modal-header">
            <h5 id="org-confirm-title" class="modal-title">
              {{ confirm.kind === 'delete-org' ? 'Delete organization?' : confirm.member.user_id === auth.user?.id ? 'Leave organization?' : 'Remove person?' }}
            </h5>
          </div>
          <div class="modal-body">
            <template v-if="confirm.kind === 'delete-org'">
              <strong>{{ selected?.name }}</strong> and its memberships will be deleted. People keep their accounts.
              Data that other services stored for this organization is not removed automatically.
            </template>
            <template v-else-if="confirm.member.user_id === auth.user?.id">
              You will lose access to <strong>{{ selected?.name }}</strong>.
            </template>
            <template v-else>
              <strong>{{ confirm.member.full_name }}</strong> will lose access to <strong>{{ selected?.name }}</strong>.
            </template>
          </div>
          <div class="modal-footer">
            <button class="btn btn-outline-secondary" @click="confirm = null">Cancel</button>
            <button class="btn btn-danger" :disabled="working" @click="runConfirm">
              {{ confirm.kind === 'delete-org' ? 'Delete organization' : confirm.member.user_id === auth.user?.id ? 'Leave' : 'Remove' }}
            </button>
          </div>
        </div>
      </div>
    </div>
  </div>
</template>

<style scoped>
.org-page { --radius: 12px; --ctl: 8px; }
.page-head { display: flex; justify-content: space-between; align-items: flex-end; gap: 1rem; margin-bottom: 1.25rem; }
.layout { display: grid; grid-template-columns: minmax(240px, 320px) minmax(0, 1fr); gap: 1rem; align-items: start; }
.panel { background: var(--bs-body-bg); border: 1px solid var(--bs-border-color); border-radius: var(--radius); box-shadow: 0 1px 2px rgb(16 24 40 / 0.04); overflow: hidden; }
.toolbar { padding: 0.75rem; border-bottom: 1px solid var(--bs-border-color); }
.seg { display: flex; padding: 3px; gap: 2px; background: var(--bs-tertiary-bg); border-radius: var(--ctl); }
.seg-btn { flex: 1; border: 0; background: transparent; padding: 0.3rem 0.6rem; border-radius: 6px; font-size: 0.875rem; white-space: nowrap; color: var(--bs-secondary-color); }
.seg-btn.on { background: var(--bs-body-bg); color: var(--bs-body-color); font-weight: 600; box-shadow: 0 1px 2px rgb(16 24 40 / 0.12); }
.org-list { list-style: none; margin: 0; padding: 0.375rem; }
.org-item { width: 100%; display: flex; align-items: center; gap: 0.75rem; padding: 0.6rem 0.625rem; border: 0; border-radius: 10px; background: transparent; text-align: left; color: inherit; }
.org-item:hover, .org-item:focus-visible { background: var(--bs-tertiary-bg); }
.org-item.on { background: var(--bs-primary-bg-subtle); }
.org-text, .member-text { flex: 1; min-width: 0; }
.avatar { flex: none; width: 36px; height: 36px; display: inline-flex; align-items: center; justify-content: center; border-radius: 10px; background: var(--bs-secondary-bg); font-weight: 700; font-size: 0.8125rem; color: var(--bs-body-color); }
.avatar.sm { width: 32px; height: 32px; border-radius: 50%; font-size: 0.75rem; }
.org-item.on .avatar { background: var(--bs-primary); color: #fff; }
.detail-head { display: flex; justify-content: space-between; align-items: center; gap: 1rem; padding: 1rem; border-bottom: 1px solid var(--bs-border-color); flex-wrap: wrap; }
.min-w-0 { min-width: 0; flex: 1 1 220px; }
.head-actions { display: flex; align-items: center; gap: 0.25rem; }
.section-title { padding: 0.9rem 1rem 0.4rem; font-weight: 600; font-size: 0.9375rem; }
.note { margin: 0.75rem 1rem 0; padding: 0.55rem 0.75rem; border-radius: var(--ctl); background: var(--bs-info-bg-subtle); color: var(--bs-info-text-emphasis); font-size: 0.8125rem; }
.members { list-style: none; margin: 0; padding: 0; }
.member { display: flex; align-items: center; gap: 0.75rem; padding: 0.6rem 1rem; border-top: 1px solid var(--bs-border-color-translucent); }
.member:hover { background: var(--bs-tertiary-bg); }
.role-select { width: 130px; flex: none; }
.pill { display: inline-block; padding: 0.15rem 0.7rem; font-size: 0.75rem; border-radius: 999px; background: var(--bs-secondary-bg); white-space: nowrap; }
.add { padding: 1rem; border-top: 1px solid var(--bs-border-color); background: var(--bs-tertiary-bg); }
.add-row { display: grid; grid-template-columns: minmax(0, 1fr) 140px auto; gap: 0.5rem; }
.tag { display: inline-block; padding: 0.1rem 0.55rem; font-size: 0.75rem; font-weight: 600; border-radius: 999px; white-space: nowrap; }
.tag-active { background: var(--bs-success-bg-subtle); color: var(--bs-success-text-emphasis); }
.tag-disabled { background: var(--bs-secondary-bg); color: var(--bs-secondary-color); }
.icon-slot { display: inline-block; width: 32px; height: 32px; flex: none; }
.icon-btn { width: 32px; height: 32px; display: inline-flex; align-items: center; justify-content: center; border: 0; border-radius: 8px; background: transparent; color: var(--bs-secondary-color); }
.icon-btn:hover, .icon-btn:focus-visible { background: var(--bs-secondary-bg); color: var(--bs-body-color); }
.icon-btn.danger:hover, .icon-btn.danger:focus-visible { background: var(--bs-danger-bg-subtle); color: var(--bs-danger-text-emphasis); }
.empty { text-align: center; padding: 2.5rem 1rem; }
.empty-icon { font-size: 2rem; color: var(--bs-secondary-color); display: block; margin-bottom: 0.5rem; }
.skel-row { display: flex; align-items: center; gap: 1rem; padding: 0.6rem 0; }
.skel { display: block; height: 14px; border-radius: 6px; background: var(--bs-secondary-bg); animation: pulse 1.2s ease-in-out infinite; }
@keyframes pulse { 50% { opacity: 0.45; } }
@media (prefers-reduced-motion: reduce) { .skel { animation: none; } }
@media (max-width: 767.98px) {
  .layout { grid-template-columns: minmax(0, 1fr); }
  .page-head { flex-direction: column; align-items: stretch; }
  .add-row { grid-template-columns: minmax(0, 1fr); }
  .member { flex-wrap: wrap; row-gap: 0.4rem; }
  .member-text { flex: 1 1 calc(100% - 44px); }
  .role-select, .member > .pill { margin-left: 44px; }
  .role-select { width: auto; flex: 1 1 0; }
  .member > .pill { margin-right: auto; }
}
</style>
