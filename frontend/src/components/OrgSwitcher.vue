<script setup>
// A small dropdown for the top bar: shows the active organization and lets you change it.
// After a switch the access token changes, so the parent should reload tenant data (see @switched).
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import http, { errorMessage } from '../api/http'
import { useAuth } from '../stores/auth'

const emit = defineEmits(['switched'])
const auth = useAuth()

const open = ref(false)
const orgs = ref([])
const loaded = ref(false)
const error = ref('')
const busyId = ref(null)
const root = ref(null)

const current = computed(() => auth.user?.org || null)
const label = computed(() => current.value?.name || 'No organization')
const initial = computed(() => (current.value?.name || '?').trim()[0]?.toUpperCase())

async function load() {
  error.value = ''
  try {
    const { data } = await http.get('/orgs/mine')
    orgs.value = data
  } catch (e) {
    error.value = errorMessage(e)
  } finally {
    loaded.value = true
  }
}

async function toggle() {
  open.value = !open.value
  if (open.value) await load()
}

async function pick(o) {
  if (o.id === current.value?.id) { open.value = false; return }
  busyId.value = o.id
  error.value = ''
  try {
    await auth.switchOrg(o.id)
    open.value = false
    emit('switched', o)
  } catch (e) {
    error.value = errorMessage(e)
  } finally {
    busyId.value = null
  }
}

const onDoc = (e) => { if (open.value && root.value && !root.value.contains(e.target)) open.value = false }
onMounted(() => document.addEventListener('mousedown', onDoc))
onBeforeUnmount(() => document.removeEventListener('mousedown', onDoc))
</script>

<template>
  <div ref="root" class="switcher" @keydown.esc="open = false">
    <button type="button" class="trigger" :aria-expanded="open" aria-haspopup="true" aria-label="Switch organization" @click="toggle">
      <span class="badge-av" aria-hidden="true">{{ initial }}</span>
      <span class="name text-truncate">{{ label }}</span>
      <i class="bi bi-chevron-expand small text-muted" aria-hidden="true"></i>
    </button>
    <div v-if="open" class="menu" role="menu">
      <div v-if="error" class="px-3 py-2 small text-danger" role="alert">{{ error }}</div>
      <div v-if="!loaded" class="px-3 py-2 small text-muted">Loading…</div>
      <template v-else>
        <button v-for="o in orgs" :key="o.id" type="button" class="item" role="menuitem" :disabled="busyId !== null" @click="pick(o)">
          <span class="badge-av sm" aria-hidden="true">{{ o.name[0].toUpperCase() }}</span>
          <span class="flex-fill text-truncate">{{ o.name }}</span>
          <i v-if="o.id === current?.id" class="bi bi-check2" aria-label="Current organization"></i>
          <span v-else-if="busyId === o.id" class="small text-muted">Switching…</span>
        </button>
        <div v-if="!orgs.length" class="px-3 py-2 small text-muted">You are not in an organization yet.</div>
        <hr class="my-1" />
        <router-link class="item" role="menuitem" to="/organizations" @click="open = false">
          <i class="bi bi-gear" aria-hidden="true"></i><span>Manage organizations</span>
        </router-link>
      </template>
    </div>
  </div>
</template>

<style scoped>
.switcher { position: relative; }
.trigger { display: flex; align-items: center; gap: 0.5rem; max-width: 240px; padding: 0.3rem 0.6rem 0.3rem 0.35rem; border: 1px solid var(--bs-border-color); border-radius: 10px; background: var(--bs-body-bg); color: var(--bs-body-color); }
.trigger:hover, .trigger:focus-visible { background: var(--bs-tertiary-bg); }
.name { font-size: 0.875rem; font-weight: 600; }
.badge-av { flex: none; width: 26px; height: 26px; display: inline-flex; align-items: center; justify-content: center; border-radius: 7px; background: var(--bs-primary); color: #fff; font-size: 0.75rem; font-weight: 700; }
.badge-av.sm { width: 22px; height: 22px; font-size: 0.6875rem; background: var(--bs-secondary-bg); color: var(--bs-body-color); }
.menu { position: absolute; right: 0; top: calc(100% + 6px); z-index: 1050; min-width: 240px; max-width: 320px; padding: 0.375rem; background: var(--bs-body-bg); border: 1px solid var(--bs-border-color); border-radius: 12px; box-shadow: 0 8px 24px rgb(16 24 40 / 0.14); }
.item { display: flex; align-items: center; gap: 0.6rem; width: 100%; padding: 0.45rem 0.6rem; border: 0; border-radius: 8px; background: transparent; color: var(--bs-body-color); text-align: left; text-decoration: none; font-size: 0.875rem; }
.item:hover, .item:focus-visible { background: var(--bs-tertiary-bg); }
.item:disabled { opacity: 0.6; }
</style>
