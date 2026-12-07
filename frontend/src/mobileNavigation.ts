import type { InjectionKey, Ref } from 'vue'

/** The sidebar drawer of narrow screens: `App.vue` provides it, the pages that carry a menu button use it. */
export interface MobileNavigation {
  enabled: Ref<boolean>
  open: Ref<boolean>
  toggle: (trigger: HTMLElement) => void
}
export const MOBILE_NAVIGATION_KEY: InjectionKey<MobileNavigation> = Symbol('mobile-navigation')
