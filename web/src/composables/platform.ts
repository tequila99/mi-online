import type { InjectionKey } from 'vue'

import type { Platform } from '@/platform'

export const PLATFORM_KEY: InjectionKey<Platform> = Symbol('platform')
