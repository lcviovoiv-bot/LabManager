import { computed, onScopeDispose, ref } from 'vue'

const STORAGE_KEY = 'lm-color-scheme'
const META_SELECTOR = 'meta[name="color-scheme"]'

type SchemeOverride = 'light' | 'dark' | null

function readStoredOverride(): SchemeOverride {
  try {
    const val = localStorage.getItem(STORAGE_KEY)
    return val === 'light' || val === 'dark' ? val : null
  } catch {
    return null
  }
}

function writeMeta(override: SchemeOverride) {
  const meta = document.querySelector<HTMLMetaElement>(META_SELECTOR)
  if (meta) {
    meta.content = override ?? 'light dark'
  }
}

const storedOverride = ref<SchemeOverride>(
  typeof window !== 'undefined' ? readStoredOverride() : null
)
const systemPrefersDark = ref<boolean>(
  typeof window !== 'undefined' && typeof window.matchMedia === 'function'
    ? window.matchMedia('(prefers-color-scheme: dark)').matches
    : false
)

let listenersBound = false
let refCount = 0
let mediaQuery: MediaQueryList | null = null

function onSystemChange(e: MediaQueryListEvent) {
  systemPrefersDark.value = e.matches
}

function onStorageChange(e: StorageEvent) {
  if (e.key === STORAGE_KEY) {
    const next = readStoredOverride()
    storedOverride.value = next
    writeMeta(next)
  }
}

function bindGlobalListeners() {
  if (listenersBound || typeof window === 'undefined') return
  listenersBound = true
  writeMeta(storedOverride.value)
  if (typeof window.matchMedia === 'function') {
    mediaQuery = window.matchMedia('(prefers-color-scheme: dark)')
    mediaQuery.addEventListener('change', onSystemChange)
  }
  window.addEventListener('storage', onStorageChange)
}

function releaseGlobalListeners() {
  if (!listenersBound || typeof window === 'undefined') return
  listenersBound = false
  mediaQuery?.removeEventListener('change', onSystemChange)
  mediaQuery = null
  window.removeEventListener('storage', onStorageChange)
}

export function useTheme() {
  refCount += 1
  bindGlobalListeners()

  onScopeDispose(() => {
    refCount = Math.max(0, refCount - 1)
    if (refCount === 0) {
      releaseGlobalListeners()
    }
  })

  const isDark = computed<boolean>(() =>
    storedOverride.value ? storedOverride.value === 'dark' : systemPrefersDark.value
  )

  const themeLabel = computed<string>(() =>
    isDark.value ? '切换浅色面板' : '切换深色控制台'
  )

  function toggleTheme() {
    const target: 'light' | 'dark' = isDark.value ? 'light' : 'dark'
    const osScheme: 'light' | 'dark' = systemPrefersDark.value ? 'dark' : 'light'

    if (target === osScheme) {
      storedOverride.value = null
      try {
        localStorage.removeItem(STORAGE_KEY)
      } catch {
        // Ignore storage write errors in restricted browsing modes
      }
      writeMeta(null)
    } else {
      storedOverride.value = target
      try {
        localStorage.setItem(STORAGE_KEY, target)
      } catch {
        // Ignore storage write errors in restricted browsing modes
      }
      writeMeta(target)
    }
  }

  return {
    isDark,
    themeLabel,
    storedOverride,
    toggleTheme
  }
}
