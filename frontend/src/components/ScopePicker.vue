<script setup>
import { computed } from 'vue'

// Permission checkboxes grouped by resource.
// `available`: codes the person editing may grant. `modelValue`: selected codes.
// Codes already selected but not available are shown checked and locked (kept, not editable).
const props = defineProps({
  modelValue: { type: Array, default: () => [] },
  available: { type: Array, default: () => [] },
})
const emit = defineEmits(['update:modelValue'])

const groups = computed(() => {
  const all = [...new Set([...props.available, ...props.modelValue])].sort()
  const map = new Map()
  for (const code of all) {
    const [res, ...rest] = code.split(':')
    if (!map.has(res)) map.set(res, [])
    map.get(res).push({ code, action: rest.join(':'), locked: !props.available.includes(code) })
  }
  return [...map.entries()]
})

const selected = computed(() => new Set(props.modelValue))

function toggle(code) {
  const next = new Set(selected.value)
  if (next.has(code)) next.delete(code)
  else next.add(code)
  emit('update:modelValue', [...next].sort())
}
function toggleGroup(items) {
  const free = items.filter((i) => !i.locked)
  const allOn = free.every((i) => selected.value.has(i.code))
  const next = new Set(selected.value)
  for (const i of free) {
    if (allOn) next.delete(i.code)
    else next.add(i.code)
  }
  emit('update:modelValue', [...next].sort())
}
</script>

<template>
  <div class="picker">
    <p v-if="!groups.length" class="text-muted small mb-0">You have no permissions to hand out.</p>
    <fieldset v-for="[res, items] in groups" :key="res" class="grp">
      <legend>
        <span class="res">{{ res }}</span>
        <button v-if="items.some((i) => !i.locked)" type="button" class="all" @click="toggleGroup(items)">
          {{ items.filter((i) => !i.locked).every((i) => selected.has(i.code)) ? 'Clear' : 'Select all' }}
        </button>
      </legend>
      <label v-for="i in items" :key="i.code" class="opt" :class="{ on: selected.has(i.code), locked: i.locked }">
        <input type="checkbox" class="form-check-input" :checked="selected.has(i.code)" :disabled="i.locked"
               :aria-label="i.code" @change="toggle(i.code)" />
        <span>{{ i.action }}</span>
        <i v-if="i.locked" class="bi bi-lock-fill" title="You do not hold this permission, so you cannot change it"></i>
      </label>
    </fieldset>
  </div>
</template>

<style scoped>
.picker {
  max-height: 240px;
  overflow: auto;
  border: 1px solid var(--bs-border-color);
  border-radius: 8px;
  padding: 0.25rem 0.75rem;
}
.grp {
  padding: 0.5rem 0;
  border-bottom: 1px solid var(--bs-border-color-translucent);
}
.grp:last-child {
  border-bottom: 0;
}
legend {
  float: none;
  width: auto;
  display: flex;
  align-items: center;
  gap: 0.6rem;
  margin: 0 0 0.25rem;
  font-size: 0.875rem;
  font-weight: 600;
}
.all {
  border: 0;
  background: none;
  padding: 0;
  font-size: 0.75rem;
  font-weight: 500;
  color: var(--bs-primary);
}
.opt {
  display: inline-flex;
  align-items: center;
  gap: 0.4rem;
  margin: 0 0.4rem 0.3rem 0;
  padding: 0.2rem 0.65rem 0.2rem 0.5rem;
  border: 1px solid var(--bs-border-color);
  border-radius: 999px;
  font-family: var(--bs-font-monospace);
  font-size: 0.8125rem;
  cursor: pointer;
}
.opt.on {
  background: var(--bs-primary-bg-subtle);
  border-color: var(--bs-primary-border-subtle);
}
.opt.locked {
  opacity: 0.75;
  cursor: not-allowed;
}
.opt:focus-within {
  outline: 2px solid var(--bs-primary);
  outline-offset: 1px;
}
</style>
