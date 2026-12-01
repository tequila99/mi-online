import { inject, type InjectionKey } from 'vue'

import { platform, type Platform } from '@/platform'

export const PLATFORM_KEY: InjectionKey<Platform> = Symbol('platform')

export function usePlatform(): Platform {
  return inject(PLATFORM_KEY, platform)
}
