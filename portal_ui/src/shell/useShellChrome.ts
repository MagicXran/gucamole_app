import { readonly, ref } from 'vue'

const paletteOpen = ref(false)
const mobileNavOpen = ref(false)

export function openCommandPalette() {
  paletteOpen.value = true
}

export function closeCommandPalette() {
  paletteOpen.value = false
}

export function toggleCommandPalette() {
  paletteOpen.value = !paletteOpen.value
}

export function openMobileNav() {
  mobileNavOpen.value = true
}

export function closeMobileNav() {
  mobileNavOpen.value = false
}

export function toggleMobileNav() {
  mobileNavOpen.value = !mobileNavOpen.value
}

export function useShellChrome() {
  return {
    paletteOpen: readonly(paletteOpen),
    mobileNavOpen: readonly(mobileNavOpen),
    openCommandPalette,
    closeCommandPalette,
    toggleCommandPalette,
    openMobileNav,
    closeMobileNav,
    toggleMobileNav,
  }
}
